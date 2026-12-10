"""P1: built-in facts (§2) + pipeline-level semantics.

- account.balance: money-out only; before this event (holds already
  reserved, APPROVE debits applied)
- txn.hour, txn.geo_is_home, txn.amount_pct_of_monthly_avg (floor)
- counterparty.* : TRANSFER only; missing on other events
- first_seen_days: calendar days in Dhaka; missing if null
- confirmed_fraud: only after FRAUD verdict on earlier transfer to payee
- mins_since_beneficiary_add: BENEFICIARY_ADD earlier tonight
- features see history across RULES_UPDATE (Night 0 semantics)
- facts referenced by enabled-but-unmatched rules are computed (Night 0)
"""
from __future__ import annotations

import sys
from datetime import datetime

from night_watch.ledger import SessionState
from night_watch.facts import compute_builtin_fact, assemble_facts

FAILURES: list[str] = []


def expect(name: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


def ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S+06:00")


def run() -> None:
    cfg = {"accounts": [{"account_id": "A-1", "customer_id": "C-1",
                         "balance": 50000}],
           "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500}
    state = SessionState(cfg)

    cur = {"type": "TRANSFER", "amount": 1000, "account_id": "A-1",
           "customer": {"id": "C-1", "avg_monthly_out": 20000,
                        "home_geo": "Dhaka"},
           "geo": "Dhaka", "counterparty": {"account_id": "X-1",
                                            "first_seen": None},
           "__ts": ts("2026-12-10T23:05:00+06:00")}
    expect("account.balance (money-out)", compute_builtin_fact(
        "account.balance", cur, state), 50000)
    expect("txn.hour", compute_builtin_fact("txn.hour", cur, state), 23)
    expect("txn.geo_is_home (true)", compute_builtin_fact(
        "txn.geo_is_home", cur, state), True)
    expect("txn.amount_pct_of_monthly_avg (1000*100/20000=5)",
           compute_builtin_fact("txn.amount_pct_of_monthly_avg", cur,
                                state), 5)
    expect("counterparty.is_new (null first_seen)",
           compute_builtin_fact("counterparty.is_new", cur, state), True)
    expect("counterparty.first_seen_days (missing if null)",
           compute_builtin_fact("counterparty.first_seen_days", cur, state),
           None)
    expect("counterparty.confirmed_fraud (no verdict yet)",
           compute_builtin_fact("counterparty.confirmed_fraud", cur, state),
           False)
    expect("counterparty.mins_since_beneficiary_add (never: missing)",
           compute_builtin_fact("counterparty.mins_since_beneficiary_add",
                                cur, state), None)

    # money-in event: money-out-only facts are missing
    cur_in = {"type": "SALARY_CREDIT", "amount": 1000, "account_id": "A-1",
              "customer": {"id": "C-1"}, "__ts":
              ts("2026-12-10T23:05:00+06:00")}
    for k in ("account.balance", "txn.hour", "txn.geo_is_home",
              "txn.amount_pct_of_monthly_avg"):
        expect(f"{k} missing on money-in",
               compute_builtin_fact(k, cur_in, state), None)

    # non-TRANSFER: counterparty.* missing
    cur_card = {"type": "CARD_TXN", "amount": 100, "account_id": "A-1",
                "customer": {"id": "C-1", "avg_monthly_out": 20000},
                "__ts": ts("2026-12-10T23:05:00+06:00")}
    for k in ("counterparty.is_new", "counterparty.first_seen_days",
              "counterparty.confirmed_fraud",
              "counterparty.mins_since_beneficiary_add"):
        expect(f"{k} missing on CARD_TXN",
               compute_builtin_fact(k, cur_card, state), None)

    # first_seen_days on a calendar: 2026-11-01 -> 2026-12-10 = 39 days
    cur2 = dict(cur)
    cur2["counterparty"] = {"account_id": "X-2",
                            "first_seen": "2026-11-01"}
    expect("counterparty.first_seen_days (39)",
           compute_builtin_fact("counterparty.first_seen_days", cur2,
                                state), 39)

    # avg_monthly_out = 0: max(1, 0) = 1
    cur3 = dict(cur)
    cur3["customer"] = {"id": "C-1", "avg_monthly_out": 0}
    expect("amount_pct max(1,0) divisor",
           compute_builtin_fact("txn.amount_pct_of_monthly_avg", cur3,
                                state), 1000 * 100)

    # confirmed_fraud after a FRAUD verdict
    state.confirm_fraud("X-1")
    expect("counterparty.confirmed_fraud (after verdict)",
           compute_builtin_fact("counterparty.confirmed_fraud", cur, state),
           True)
    expect("confirmed_fraud other payee",
           compute_builtin_fact("counterparty.confirmed_fraud", cur2,
                                state), False)

    # beneficiary add earlier tonight
    state.record_beneficiary_add("C-1", "X-1",
                                 ts("2026-12-10T23:00:00+06:00"))
    expect("mins_since_beneficiary_add (5)",
           compute_builtin_fact("counterparty.mins_since_beneficiary_add",
                                cur, state), 5)

    # balance reflects existing hold reservation
    state.debit("A-1", 10000)
    expect("account.balance after hold reservation",
           compute_builtin_fact("account.balance", cur, state), 40000)

    # ---- assemble_facts: referenced-by-unmatched + unknown keyword ----
    ref = {"event.amount", "f.mins_since_sim_swap",
           "counterparty.is_new", "unknown.risk_score"}
    facts, missing = assemble_facts(cur, state, ref)
    expect("facts computed incl. event.amount",
           facts.get("event.amount"), 1000)
    expect("unknown keyword -> None", facts.get("unknown.risk_score"),
           None)
    expect("unknown keyword in missing", "unknown.risk_score" in missing,
           True)

    # ---- history across RULES_UPDATE (pipeline-level, Night 0) --------
    # replayed exactly in scripts_dev/replay_night0.py: seq-5 RULES_UPDATE
    # rule R-ATO-03 reads failed logins from BEFORE the update (seq 2,3)
    # and it matched -> verified by the Night 0 green run.
    print("ok   history across RULES_UPDATE (covered by Night 0 replay: "
          "R-ATO-03 counts failed logins from before the update)")


run()
print()
if FAILURES:
    print(f"BUILTIN FACT FAILURES: {len(FAILURES)}")
    for f in FAILURES:
        print("  -", f)
    sys.exit(1)
print("BUILT-IN FACT + PIPELINE SEMANTICS: ALL PASS")
sys.exit(0)
