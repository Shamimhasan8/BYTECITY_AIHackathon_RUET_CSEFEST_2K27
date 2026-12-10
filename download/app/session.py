"""Per-night state: re-ordering, idempotency, ledger and decision pipeline (Problem Statement §6, §10)."""
import asyncio
import json
import logging
import time

from .compiler import CompileError, compile_ruleset
from .engine import FactContext, parse_ts, run_rules
from .keywords import MONEY_IN, MONEY_OUT

log = logging.getLogger("nightwatch")

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def canon(ev):
    """Payload identity for duplicate detection. received_at is network metadata, so it is ignored."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)


class Entry:
    __slots__ = ("ev", "canon", "fut", "arrived")

    def __init__(self, ev):
        self.ev = ev
        self.canon = canon(ev)
        self.fut = asyncio.get_running_loop().create_future()
        self.arrived = time.monotonic()


class Session:
    def __init__(self, start_event):
        cfg = start_event["config"]
        self.id = start_event["session_id"]
        self.cfg = cfg
        self.accounts = {a["account_id"]: a for a in cfg["accounts"]}
        self.balance = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.gap_s = cfg["gap_timeout_ms"] / 1000.0
        self.hold_cap = cfg["hold_capacity_per_hour"]
        self.ruleset = None            # compiled live ruleset
        self.frozen = set()
        self.fraud_payees = set()
        self.holds_used = {}           # (date, hour) -> count
        self.open_holds = {}           # seq -> event
        self.history = []              # processed valid events, seq order
        self.by_seq = {}               # seq -> processed event
        self.done = {}                 # seq -> (canon, status, body)
        self.pending = {}              # seq -> Entry (arrived, waiting for its turn)
        self.inflight = {}             # seq -> Entry (being processed)
        self.next_seq = 1
        self.lock = asyncio.Lock()
        self.timer = None
        self.touched = time.monotonic()

    # ------------------------------------------------------------ arrival
    async def submit(self, ev):
        self.touched = time.monotonic()
        seq = ev["seq"]
        c = canon(ev)
        if seq in self.done:
            dc, status, body = self.done[seq]
            if dc != c:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return status, body
        for table in (self.pending, self.inflight):
            if seq in table:
                if table[seq].canon != c:
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                return await asyncio.shield(table[seq].fut)
        if seq < self.next_seq:
            return 409, {"error": "STALE_SEQ"}
        entry = Entry(ev)
        self.pending[seq] = entry
        asyncio.ensure_future(self.drain())
        return await asyncio.shield(entry.fut)

    # ------------------------------------------------------------ ordering
    async def drain(self):
        if self.lock.locked():
            return  # the running drainer will pick it up
        async with self.lock:
            while True:
                while self.next_seq in self.pending:
                    seq = self.next_seq
                    entry = self.pending.pop(seq)
                    self.inflight[seq] = entry
                    self.next_seq = seq + 1
                    try:
                        status, body = await self.process(entry.ev)
                    except Exception:  # never let one event kill the night
                        # Truthful internal-error reporting (§10 audit): the
                        # event's processing did NOT complete, so never
                        # answer a false 200 ACK. The failed seq IS pinned
                        # (idempotent replay of the same truthful 500), and
                        # because the response is an error, no money
                        # effect is claimed — replays never re-run partial
                        # processing.
                        log.exception("process failed seq=%s", seq)
                        status, body = 500, {"error": "INTERNAL_ERROR"}
                    self.done[seq] = (entry.canon, status, body)
                    del self.inflight[seq]
                    if not entry.fut.done():
                        entry.fut.set_result((status, body))
                if not self.pending:
                    return
                # gap: wait for missing seq(s) at most gap_timeout since the
                # earliest waiting event arrived, then give the slot(s) up.
                waited = time.monotonic() - min(e.arrived for e in self.pending.values())
                remaining = self.gap_s - waited
                if remaining > 0:
                    self._arm_timer(remaining)
                    return
                first = min(self.pending)
                log.info("session %s gave up seq %s..%s", self.id, self.next_seq, first - 1)
                self.next_seq = first

    def _arm_timer(self, delay):
        if self.timer and not self.timer.done():
            self.timer.cancel()

        async def fire():
            await asyncio.sleep(delay + 0.005)
            await self.drain()
        self.timer = asyncio.ensure_future(fire())

    # ------------------------------------------------------------ processing
    async def process(self, ev):
        typ = ev["type"]
        if typ == "SESSION_START":
            try:
                self.ruleset = await compile_ruleset(ev["config"]["rules"])
                res = (200, dict(ACK))
            except CompileError as e:
                log.warning("SESSION_START compile failed: %s", e)
                # night exists with no rules: default applies
                self.ruleset = {"default": ev["config"]["rules"].get("default"), "compiled": []}
                res = (422, {"error": "COMPILATION_FAILED"})
            self._remember(ev)
            return res
        if typ == "RULES_UPDATE":
            try:
                self.ruleset = await compile_ruleset(ev["rules"])
                res = (200, dict(ACK))
            except CompileError as e:
                log.warning("RULES_UPDATE compile failed: %s", e)
                res = (422, {"error": "COMPILATION_FAILED"})
            self._remember(ev)
            return res
        if typ == "ANALYST_VERDICT":
            self._verdict(ev)
            self._remember(ev)
            return 200, dict(ACK)
        if typ in MONEY_IN:
            acc = ev["account_id"]
            self.balance[acc] += ev["amount"]
            self._remember(ev)
            return 200, self._money_body("APPROVE", ["NONE"], [], [], acc, None,
                                         f"APPROVE: incoming {typ} of {ev['amount']} credited.")
        if typ in MONEY_OUT:
            body = self._money_out(ev)
            self._remember(ev)
            return 200, body
        self._remember(ev)
        return 200, dict(ACK)

    def _remember(self, ev):
        self.history.append(ev)
        self.by_seq[ev["seq"]] = ev

    def _money_body(self, decision, reasons, matched, actions, acc, facts, expl):
        body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
                "actions": actions, "balance_after": self.balance[acc], "explanation": expl}
        if facts is not None:
            body["facts"] = facts
        return body

    def _money_out(self, ev):
        acc, amt = ev["account_id"], ev["amount"]
        if acc in self.frozen:
            return self._money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], acc, None,
                                    f"DECLINE: account {acc} is frozen.")
        if self.balance[acc] < amt:
            return self._money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], acc, None,
                                    f"DECLINE: available balance {self.balance[acc]} is lower than {amt}.")
        ctx = FactContext(self, ev)
        decision, reasons, matched, freeze, facts = run_rules(self.ruleset, ctx)
        rule_decision = decision
        t = parse_ts(ev["ts"])
        hour_key = (t.date().isoformat(), t.hour)
        if decision == "HOLD":
            if self.holds_used.get(hour_key, 0) >= self.hold_cap:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.holds_used[hour_key] = self.holds_used.get(hour_key, 0) + 1
        actions = []
        if decision == "DECLINE" and freeze:
            actions = [{"type": "FREEZE", "account_id": acc}]
            self.frozen.add(acc)
        # apply money effect
        if decision == "APPROVE":
            self.balance[acc] -= amt
            if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
                self.balance[ev["counterparty"]["account_id"]] += amt
        elif decision == "HOLD":
            self.balance[acc] -= amt
            self.open_holds[ev["seq"]] = ev
        fact_txt = ", ".join(f"{k}={json.dumps(v)}" for k, v in facts.items())
        if matched:
            expl = f"{decision} by {', '.join(matched)} ({', '.join(reasons)})"
            if decision != rule_decision:
                expl += f"; rules said {rule_decision} but this hour's analyst capacity is used up"
        else:
            expl = f"{decision}: no rule matched, ruleset default"
        expl += f"; facts: {fact_txt}." if fact_txt else "."
        return self._money_body(decision, reasons, matched, actions, acc, facts, expl)

    def _verdict(self, ev):
        ref = ev["ref_seq"]
        target = self.by_seq.get(ref)
        if target is None:
            return  # never processed, given up, or still in the future
        if ref in self.open_holds:
            held = self.open_holds.pop(ref)
            if ev["verdict"] == "FRAUD":
                self.balance[held["account_id"]] += held["amount"]
            elif held["type"] == "TRANSFER" and held["rail"] == "INTERNAL":
                self.balance[held["counterparty"]["account_id"]] += held["amount"]
        if ev["verdict"] == "FRAUD" and target["type"] == "TRANSFER":
            self.fraud_payees.add(target["counterparty"]["account_id"])
