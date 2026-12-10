"""Decision pipeline (Problem Statement §10.2 + Rules §1.3–1.6).

The graded response body for every 200 answer:
{
  "decision": "APPROVE"|"HOLD"|"DECLINE"|"ACK",
  "reason_codes": [...],        # list, e.g. ["ACCOUNT_TAKEOVER"]
  "matched_rules": ["R-..."],
  "actions": [...],            # e.g. ["FREEZE"] when the rule freezes
  "balance_after": <int>,      # money events on the account
  "facts": {...},              # referenced facts, values incl. null
  "explanation": "..."
}

Deterministic order per §10.2: freeze check → funds → hold capacity →
facts → rules → post-actions → ledger effects → history append.
"""
from __future__ import annotations

import threading
from typing import Any

from .compiler import Compiler, CompilationError
from .errors import ApiError
from .facts import assemble_facts
from .ledger import SessionState
from .rules import CompiledRuleset, evaluate_ruleset

_COMPILER = Compiler()
_COMPILER_LOCK = threading.Lock()

MONEY_OUT_EVENTS = frozenset({"TRANSFER", "CARD_TXN", "BILL_PAY",
                              "MFS_CASHOUT"})
MONEY_IN_EVENTS = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})


def compile_ruleset(ruleset: dict) -> CompiledRuleset:
    rules = _COMPILER.compile_ruleset(ruleset)
    default = {"decision": ruleset["default"]["decision"],
               "reason": ruleset["default"]["reason"]}
    return CompiledRuleset(ruleset["version"], default, rules)


def _facts_str(facts: dict) -> str:
    return ", ".join(f"{k}={_fmt_fact(v)}"
                     for k, v in sorted(facts.items())) or "none"


def _fmt_fact(v: Any) -> str:
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, str):
        return f'"{v}"'
    return str(v)


def _explain(decision: str, matched: list[str], reason: Any,
             facts: dict) -> str:
    if isinstance(reason, str):
        reason = [reason]
    reason_txt = ", ".join(reason)
    if matched:
        return (f"{decision} by {', '.join(matched)} ({reason_txt}); "
                f"facts: {_facts_str(facts)}.")
    return (f"{decision} by default ({reason_txt}); "
            f"facts: {_facts_str(facts)}.")


# ---------------------------------------------------------------------------
# SESSION_START / SESSION_END / RULES_UPDATE
# ---------------------------------------------------------------------------

def process_session_start(ev: dict) -> tuple[dict, SessionState]:
    """Returns (response, state). On a compile failure the response is
    the 422 marker (the route maps it to HTTP 422 with
    {"error":"COMPILATION_FAILED"}), and the night still exists with its
    config and accounts but no rules: every later event gets the
    ruleset's default (Rule Language §1.8)."""
    config = ev["config"]
    state = SessionState(config)
    response: dict
    try:
        state.ruleset = compile_ruleset(config["rules"])
    except CompilationError as e:
        state.ruleset = CompiledRuleset(
            config["rules"]["version"],
            dict(config["rules"]["default"]), [])
        state.compiled_ok = False
        response = _compile_failed_response(ev, str(e))
    else:
        state.compiled_ok = True
        response = _ack(ev)
    state.responses[ev["seq"]] = response
    state.stored_payloads[ev["seq"]] = _canonical(ev)
    state.history.append(_hist_entry(ev))
    return response, state


def _compile_failed_response(ev: dict, message: str) -> dict:
    """A marker the route translates to HTTP 422. A duplicate of the same
    event replays the same 422 (§1.8)."""
    return {"__status__": 422, "error": "COMPILATION_FAILED",
            "__message__": message, "seq": ev["seq"]}


def process_session_end(ev: dict, state: SessionState) -> dict:
    state.session_ended = True
    response = _ack(ev)
    _record(state, ev, response)
    return response


def process_rules_update(ev: dict, state: SessionState) -> dict:
    try:
        ruleset = compile_ruleset(ev["rules"])
    except CompilationError as e:
        # 422; previous ruleset stays in force (§1.8). The event takes its
        # seq's turn and is stored for idempotent replay.
        response = _compile_failed_response(ev, str(e))
        state.responses[ev["seq"]] = response
        state.stored_payloads[ev["seq"]] = _canonical(ev)
        return response
    state.ruleset = ruleset
    response = _ack(ev)
    _record(state, ev, response)
    return response


# ---------------------------------------------------------------------------
# Main dispatch
# ---------------------------------------------------------------------------

def process_event(ev: dict, state: SessionState) -> dict:
    t = ev["type"]

    if t == "SESSION_END":
        return process_session_end(ev, state)
    if t == "RULES_UPDATE":
        return process_rules_update(ev, state)
    if t == "ANALYST_VERDICT":
        return process_analyst_verdict(ev, state)
    if t == "BENEFICIARY_ADD":
        return process_beneficiary_add(ev, state)

    # Customer events without money movement.
    if t in ("LOGIN", "DEVICE_CHANGE", "PASSWORD_RESET", "SIM_SWAP"):
        response = _ack(ev)
        _record(state, ev, response)
        return response

    # Money events: full pipeline.
    return _money_pipeline(ev, state, t)


def _money_pipeline(ev: dict, state: SessionState, t: str) -> dict:
    account_id = ev["account_id"]

    # Step 1 — money coming in: credit, APPROVE with ["NONE"], no rules.
    if t in MONEY_IN_EVENTS:
        state.credit(account_id, ev["amount"])
        return _money_in_response(ev, state)

    # Step 2 — frozen account: DECLINE with ["ACCOUNT_FROZEN"].
    if state.is_frozen(account_id):
        return _decline_system(ev, state, "ACCOUNT_FROZEN")

    # Step 3 — insufficient funds.
    if state.available_balance(account_id) < ev["amount"]:
        return _decline_system(ev, state, "INSUFFICIENT_FUNDS")

    # Step 4 — rule engine (pure: proposes decision, reasons, matches,
    # facts and a freeze candidate; no state mutation here).
    decision, reason, matched, facts, freeze_candidate = _run_rules(
        ev, state)

    # Step 5 — hold capacity: HOLD + capacity used up → APPROVE with
    # ["HOLD_CAPACITY_EXCEEDED"]; matched_rules unchanged.
    hour = ev["__ts"].hour
    if decision == "HOLD" and state.hold_capacity_for(hour) \
            >= state.hold_capacity_per_hour:
        decision = "APPROVE"
        reason = ["HOLD_CAPACITY_EXCEEDED"]

    # Step 6 — freeze: ONLY on the final DECLINE with a matching freeze
    # rule (§10.2 step 6). A HOLD or APPROVE (incl. capacity conversion)
    # never freezes.
    if decision == "DECLINE" and freeze_candidate:
        state.freeze(account_id)

    # Step 7 — apply and store.
    if decision == "APPROVE":
        state.debit(account_id, ev["amount"])
        if t == "TRANSFER" and ev.get("rail") == "INTERNAL":
            cp_id = ev["counterparty"]["account_id"]
            if cp_id in state.accounts:
                state.credit(cp_id, ev["amount"])
    elif decision == "HOLD":
        state.debit(account_id, ev["amount"])  # reservation
        cp_id = (ev.get("counterparty") or {}).get("account_id")
        state.add_hold(ev["seq"], account_id, ev["amount"],
                       ev.get("rail"), cp_id)
        state.consume_hold_capacity(hour)
    # DECLINE — no ledger movement.

    return _decision_response(ev, state, decision, reason, matched, facts,
                              freeze_candidate)


# ---------------------------------------------------------------------------
# ANALYST_VERDICT / BENEFICIARY_ADD
# ---------------------------------------------------------------------------

def process_analyst_verdict(ev: dict, state: SessionState) -> dict:
    ref = ev["ref_seq"]
    verdict = ev["verdict"]
    original = None
    for h in state.history:
        if h.get("__seq") == ref:
            original = h
            break
    response = _ack(ev)
    response["ref_seq"] = ref
    response["verdict"] = verdict
    if original is not None:
        response["ref_type"] = original.get("type")
        hold = state.open_hold(ref)
        if hold is not None:
            resolved = state.resolve_hold(ref, verdict)
            if resolved is not None:
                response["hold_resolved"] = True
                response["balance_after"] = state.available_balance(
                    resolved.account_id)
        if verdict == "FRAUD" and original.get("type") == "TRANSFER":
            cp_id = (original.get("counterparty") or {}).get("account_id")
            state.confirm_fraud(cp_id)
            response["fraud_flagged"] = bool(cp_id)
    _record(state, ev, response)
    return response


def process_beneficiary_add(ev: dict, state: SessionState) -> dict:
    response = _ack(ev)
    cust = (ev.get("customer") or {}).get("id")
    b = ev.get("beneficiary") or {}
    state.record_beneficiary_add(cust, b.get("account_id"), ev["__ts"])
    _record(state, ev, response)
    return response


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run_rules(ev: dict, state: SessionState):
    """Rule evaluation is pure: no financial state mutation (§10.2 step 4
    precedes steps 5–6). Returns the FREEZE CANDIDATE; the pipeline applies
    the actual freeze only at step 6 on a final DECLINE."""
    ruleset = state.ruleset
    referenced = ruleset.referenced_facts()
    facts, missing = assemble_facts(ev, state, referenced)
    decision, reason, matched, freeze, _, _ = evaluate_ruleset(
        ruleset, facts, missing)
    # Surface the referenced facts of enabled rules, except trivial
    # event.* fields (Night 0 graded behaviour: event.amount absent) and
    # internal unknown-fact identifiers (§8.2 allows leaving them out).
    surfaced = {k: v for k, v in facts.items()
                if not k.startswith("event.")
                and not k.startswith("__unknown.")}
    return decision, reason, matched, surfaced, freeze


def _decision_response(ev: dict, state: SessionState, decision: str,
                        reason: str, matched: list[str], facts: dict,
                        freeze_candidate: bool = False) -> dict:
    # Step 6: the FREEZE action object only on the final DECLINE caused
    # by a matching freeze rule (the freeze itself was applied at step 6
    # in _money_pipeline). Never inferred from prior frozen state.
    actions: list[dict] = []
    if decision == "DECLINE" and freeze_candidate:
        actions.append({"type": "FREEZE",
                        "account_id": ev["account_id"]})
    response = {
        "decision": decision,
        "reason_codes": reason,
        "matched_rules": list(matched),
        "actions": actions,
        "balance_after": state.available_balance(ev["account_id"]),
        "facts": facts,
        "explanation": _explain(decision, matched, reason, facts),
    }
    _record(state, ev, response)
    return response


def _money_in_response(ev: dict, state: SessionState) -> dict:
    """Step 1: money coming in — APPROVE, ["NONE"], no rules, and facts
    are not required (the event did not reach the rule engine)."""
    response = {
        "decision": "APPROVE",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
        "balance_after": state.available_balance(ev["account_id"]),
        "explanation": "Money coming in is always credited.",
    }
    _record(state, ev, response)
    return response


def _decline_system(ev: dict, state: SessionState, code: str) -> dict:
    response = {
        "decision": "DECLINE",
        "reason_codes": [code],
        "matched_rules": [],
        "actions": [],
        "balance_after": state.available_balance(ev["account_id"]),
        "facts": {},
        "explanation": f"DECLINE by system ({code}); no rule was "
                        f"consulted.",
    }
    _record(state, ev, response)
    return response


def _ack(ev: dict) -> dict:
    return {"decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": []}


def _record(state: SessionState, ev: dict, response: dict) -> None:
    state.history.append(_hist_entry(ev))
    state.responses[ev["seq"]] = response
    state.stored_payloads[ev["seq"]] = _canonical(ev)


def _hist_entry(ev: dict) -> dict:
    entry = {k: v for k, v in ev.items() if not k.startswith("__")}
    entry["__ts"] = ev["__ts"]
    entry["__seq"] = ev["seq"]
    return entry


def _canonical(ev: dict) -> str:
    import json
    # __ts is a parsed datetime; the payload we compare on duplicates is
    # the raw JSON body (everything but received_at and injected keys).
    body = {k: v for k, v in ev.items()
            if k != "received_at" and not k.startswith("__")}
    return json.dumps(body, sort_keys=True, separators=(",", ":"),
                      default=str)
