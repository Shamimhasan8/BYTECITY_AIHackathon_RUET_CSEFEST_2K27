"""P1: semantic feature tests — every definition, hand-computed expectations.

Tests, per the official table text:
- current-event inclusion differences (agents_90m/cp_senders_30m/
  senders_15m/senders_to_cp_60m/card_max_120m/out_sum_30m_inc count the
  current event; everything else does not)
- grouping keys (account vs customer vs card vs device vs payee account)
- inclusive window boundaries [t-W, t]
- strict types in distinct counts
- latest-event semantics for *_memo, new_device, last_reset_method
- missing-if-current-has-no-key semantics
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta

from night_watch.features import FEATURE_INDEX
from night_watch.ledger import SessionState

T0 = datetime(2026, 12, 10, 23, 0, 0)
FAILURES: list[str] = []


def ev(seq: int, minutes: float, t: str, **kw) -> dict:
    return {"seq": seq, "type": t, "__ts": T0 + timedelta(minutes=minutes),
            "__seq": seq, **kw}


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "avg_monthly_out": 20000, "home_geo": "Dhaka",
        "account_age_days": 100, "last_active_days": 5}


def ctx(history: list, current: dict) -> dict:
    return {"event": current, "history": history}


def expect(name: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name} = {got!r}")


def run() -> None:
    # ---- f.agents_90m: distinct agent ids among earlier MFS_CASHOUT of
    # same account; CURRENT COUNTS if it qualifies; 0 if none.
    hist = [
        ev(2, -50, "MFS_CASHOUT", account_id="A-1", agent_id="AG-1",
           amount=500),
        ev(3, -40, "MFS_CASHOUT", account_id="A-1", agent_id="AG-2",
           amount=600),
        ev(4, -30, "MFS_CASHOUT", account_id="A-2", agent_id="AG-3",
           amount=700),  # different account: never counts
        ev(5, -200, "MFS_CASHOUT", account_id="A-1", agent_id="AG-9",
           amount=100),  # outside 90m
    ]
    cur = ev(6, 0, "MFS_CASHOUT", account_id="A-1", agent_id="AG-1",
             amount=800)
    expect("f.agents_90m (earlier, current counts)",
           FEATURE_INDEX["f.agents_90m"].compute(ctx(hist, cur)), 2)
    cur_noagent = ev(6, 0, "TRANSFER", account_id="A-1", amount=800)
    # transfer has no agent_id -> key mismatch? key is account_id; current
    # qualifies as MFS_CASHOUT? No: current type must be in events tuple.
    expect("f.agents_90m (current is TRANSFER: only earlier)",
           FEATURE_INDEX["f.agents_90m"].compute(ctx(hist, cur_noagent)), 2)
    cur_other = ev(6, 0, "MFS_CASHOUT", account_id="A-9", agent_id="AG-1",
                   amount=800)
    expect("f.agents_90m (current other account: current still counts: 1)",
           FEATURE_INDEX["f.agents_90m"].compute(ctx(hist, cur_other)), 1)

    # ---- window boundary: t-W included, t-1s beyond excluded
    hist = [ev(2, -90, "BILL_PAY", account_id="A-1", amount=100)]
    cur = ev(3, 0, "BILL_PAY", account_id="A-1", amount=100)
    expect("f.bills_20m at exact boundary excluded (20m window, event 90m)",
           FEATURE_INDEX["f.bills_20m"].compute(ctx(hist, cur)), 0)
    hist = [ev(2, -20, "BILL_PAY", account_id="A-1", amount=100)]
    cur = ev(3, 0, "BILL_PAY", account_id="A-1", amount=100)
    expect("f.bills_20m at exact boundary INCLUDED ([t-20, t])",
           FEATURE_INDEX["f.bills_20m"].compute(ctx(hist, cur)), 1)
    hist = [ev(2, -20.0001, "BILL_PAY", account_id="A-1", amount=100)]
    expect("f.bills_20m just outside (20m + 6ms)",
           FEATURE_INDEX["f.bills_20m"].compute(ctx(hist, cur)), 0)

    # ---- f.card_max_120m: CURRENT COUNTS; missing if none
    hist = [ev(2, -110, "CARD_TXN", card_id="CD-1", amount=900)]
    cur = ev(3, 0, "CARD_TXN", card_id="CD-1", amount=1500)
    expect("f.card_max_120m (current counts: max 1500)",
           FEATURE_INDEX["f.card_max_120m"].compute(ctx(hist, cur)), 1500)
    hist = [ev(2, -130, "CARD_TXN", card_id="CD-1", amount=9000)]
    expect("f.card_max_120m (all outside: current still counts)",
           FEATURE_INDEX["f.card_max_120m"].compute(ctx(hist, cur)), 1500)
    cur_nl = ev(3, 0, "LOGIN", device_id="D-1")
    expect("f.card_max_120m (current no card_id: missing)",
           FEATURE_INDEX["f.card_max_120m"].compute(ctx(hist, cur_nl)),
           None)
    # ---- f.card_max_30m: current does NOT count; missing if none
    hist = [ev(2, -10, "CARD_TXN", card_id="CD-1", amount=900)]
    cur = ev(3, 0, "CARD_TXN", card_id="CD-1", amount=1500)
    expect("f.card_max_30m (earlier only: 900)",
           FEATURE_INDEX["f.card_max_30m"].compute(ctx(hist, cur)), 900)
    hist = []
    expect("f.card_max_30m (no history: missing)",
           FEATURE_INDEX["f.card_max_30m"].compute(ctx(hist, cur)), None)

    # ---- f.cash_count_60m: key = customer.id (NOT account)
    cust = dict(CUST, id="C-1")
    hist = [ev(2, -30, "MFS_CASHOUT", customer=cust, account_id="A-1",
               agent_id="AG-1", amount=500)]
    cur = ev(3, 0, "MFS_CASHOUT", customer=cust, account_id="A-9",
             agent_id="AG-2", amount=500)
    expect("f.cash_count_60m (key=customer.id: 1 across accounts)",
           FEATURE_INDEX["f.cash_count_60m"].compute(ctx(hist, cur)), 1)

    # ---- f.cash_max_45m: key = account_id, current does NOT count
    hist = [ev(2, -44, "MFS_CASHOUT", account_id="A-1", agent_id="AG-1",
               amount=5000)]
    cur = ev(3, 0, "MFS_CASHOUT", account_id="A-1", agent_id="AG-1",
             amount=9000)
    expect("f.cash_max_45m (earlier only)",
           FEATURE_INDEX["f.cash_max_45m"].compute(ctx(hist, cur)), 5000)

    # ---- f.cp_senders_30m: distinct event.account_id among earlier
    # transfers with same counterparty.account_id; CURRENT COUNTS
    hist = [
        ev(2, -20, "TRANSFER", account_id="A-1", amount=100,
           counterparty={"account_id": "X-1"}),
        ev(3, -15, "TRANSFER", account_id="A-2", amount=100,
           counterparty={"account_id": "X-1"}),
        ev(4, -10, "TRANSFER", account_id="A-1", amount=100,
           counterparty={"account_id": "X-9"}),
    ]
    cur = ev(5, 0, "TRANSFER", account_id="A-3", amount=100,
             counterparty={"account_id": "X-1"})
    expect("f.cp_senders_30m (A-1, A-2 + current A-3 = 3)",
           FEATURE_INDEX["f.cp_senders_30m"].compute(ctx(hist, cur)), 3)

    # ---- f.payers_60m: current does NOT count
    cur = ev(5, 0, "TRANSFER", account_id="A-3", amount=100,
             counterparty={"account_id": "X-1"})
    hist = [
        ev(2, -50, "TRANSFER", account_id="A-1", amount=100,
           counterparty={"account_id": "X-1"}),
        ev(3, -45, "TRANSFER", account_id="A-1", amount=100,
           counterparty={"account_id": "X-1"}),
    ]
    expect("f.payers_60m (distinct senders, no current: 1)",
           FEATURE_INDEX["f.payers_60m"].compute(ctx(hist, cur)), 1)

    # ---- f.cust_amt_60m: sum over TRANSFER|LOGIN of same customer.id;
    # events without amount skipped; 0 if none
    cust = dict(CUST)
    hist = [
        ev(2, -30, "TRANSFER", customer=cust, account_id="A-1",
           amount=1000),
        ev(3, -20, "LOGIN", customer=cust, device_id="D-1", geo="Dhaka",
           success=False),  # no amount: skipped
    ]
    cur = ev(4, 0, "TRANSFER", customer=cust, account_id="A-1",
             amount=500)
    expect("f.cust_amt_60m (1000 only; current not counted)",
           FEATURE_INDEX["f.cust_amt_60m"].compute(ctx(hist, cur)), 1000)

    # ---- f.dev_big_60m: TRANSFER|MFS_CASHOUT same device, amount>=10000
    hist = [
        ev(2, -30, "TRANSFER", device_id="D-1", account_id="A-1",
           amount=10000),
        ev(3, -20, "TRANSFER", device_id="D-1", account_id="A-1",
           amount=9999),
        ev(4, -10, "MFS_CASHOUT", device_id="D-1", account_id="A-1",
           amount=20000),
    ]
    cur = ev(5, 0, "TRANSFER", device_id="D-1", account_id="A-1",
             amount=50)
    expect("f.dev_big_60m (10000 and 20000; 9999 no)",
           FEATURE_INDEX["f.dev_big_60m"].compute(ctx(hist, cur)), 2)

    # ---- f.dev_fail_30m: earlier LOGIN same device success=false
    hist = [
        ev(2, -25, "LOGIN", device_id="D-1", customer=CUST, geo="Dhaka",
           success=False),
        ev(3, -10, "LOGIN", device_id="D-1", customer=CUST, geo="Dhaka",
           success=True),
    ]
    cur = ev(4, 0, "LOGIN", device_id="D-1", customer=CUST, geo="Dhaka",
             success=True)
    expect("f.dev_fail_30m (1 failed)",
           FEATURE_INDEX["f.dev_fail_30m"].compute(ctx(hist, cur)), 1)

    # ---- f.dev_people_60m: distinct customer.id among LOGIN|TRANSFER
    # of same device
    c1, c2, c3 = dict(CUST, id="C-1"), dict(CUST, id="C-2"), \
        dict(CUST, id="C-1")
    hist = [
        ev(2, -30, "LOGIN", device_id="D-1", customer=c1, geo="D",
           success=True),
        ev(3, -20, "TRANSFER", device_id="D-1", customer=c2,
           account_id="A-2", amount=10),
        ev(4, -10, "TRANSFER", device_id="D-1", customer=c3,
           account_id="A-2", amount=10),
    ]
    cur = ev(5, 0, "LOGIN", device_id="D-1", customer=c1, geo="D",
             success=True)
    expect("f.dev_people_60m (C-1, C-2)",
           FEATURE_INDEX["f.dev_people_60m"].compute(ctx(hist, cur)), 2)

    # ---- f.devices_60m: distinct device_id among LOGIN of same customer
    hist = [
        ev(2, -30, "LOGIN", customer=CUST, device_id="D-1", geo="D",
           success=True),
        ev(3, -20, "LOGIN", customer=CUST, device_id="D-2", geo="D",
           success=True),
        ev(4, -10, "LOGIN", customer=dict(CUST, id="C-9"),
           device_id="D-3", geo="D", success=True),
    ]
    cur = ev(5, 0, "LOGIN", customer=CUST, device_id="D-1", geo="D",
             success=True)
    expect("f.devices_60m (D-1, D-2)",
           FEATURE_INDEX["f.devices_60m"].compute(ctx(hist, cur)), 2)

    # ---- f.failed_logins_45m: same customer, success=false
    hist = [
        ev(2, -44, "LOGIN", customer=CUST, device_id="D-1", geo="D",
           success=False),
        ev(3, -40, "LOGIN", customer=CUST, device_id="D-2", geo="D",
           success=False),
        ev(4, -30, "LOGIN", customer=CUST, device_id="D-3", geo="D",
           success=True),
    ]
    cur = ev(5, 0, "TRANSFER", customer=CUST, account_id="A-1",
             amount=10)
    expect("f.failed_logins_45m (2)",
           FEATURE_INDEX["f.failed_logins_45m"].compute(ctx(hist, cur)), 2)

    # ---- f.last_memo / f.last_out_memo / f.last_reset_method: latest
    hist = [
        ev(2, -30, "TRANSFER", account_id="A-1", amount=10,
           memo="first"),
        ev(3, -20, "TRANSFER", account_id="A-1", amount=10,
           memo="second"),
        ev(4, -10, "MFS_CASHOUT", account_id="A-1", amount=10,
           agent_id="AG", memo="third"),
    ]
    cur = ev(5, 0, "TRANSFER", account_id="A-1", amount=10)
    expect("f.last_memo (latest TRANSFER: second)",
           FEATURE_INDEX["f.last_memo"].compute(ctx(hist, cur)), "second")
    expect("f.last_out_memo (latest TRANSFER|MFS: third)",
           FEATURE_INDEX["f.last_out_memo"].compute(ctx(hist, cur)),
           "third")
    hist2 = [
        ev(2, -30, "PASSWORD_RESET", customer=CUST, device_id="D-1",
           method="SMS_OTP"),
        ev(3, -10, "PASSWORD_RESET", customer=CUST, device_id="D-1",
           method="CALL_CENTER"),
    ]
    cur3 = ev(4, 0, "TRANSFER", customer=CUST, account_id="A-1",
              amount=10)
    expect("f.last_reset_method (CALL_CENTER)",
           FEATURE_INDEX["f.last_reset_method"].compute(ctx(hist2, cur3)),
           "CALL_CENTER")

    # ---- mins_since_*: whole minutes rounded down; missing if none
    hist = [ev(2, -15.5, "SIM_SWAP", customer=CUST)]
    cur = ev(3, 0, "TRANSFER", customer=CUST, account_id="A-1",
             amount=10)
    expect("f.mins_since_sim_swap (15.5 -> 15)",
           FEATURE_INDEX["f.mins_since_sim_swap"].compute(
               ctx(hist, cur)), 15)
    hist = [ev(2, -0.4, "SIM_SWAP", customer=CUST)]
    expect("f.mins_since_sim_swap (0.4 -> 0)",
           FEATURE_INDEX["f.mins_since_sim_swap"].compute(
               ctx(hist, cur)), 0)
    expect("f.mins_since_sim_swap (none: missing)",
           FEATURE_INDEX["f.mins_since_sim_swap"].compute(
               ctx([], cur)), None)
    hist = [ev(2, -60, "LOGIN", customer=CUST, device_id="D", geo="D",
               success=False)]
    expect("f.mins_since_fail (latest FAILED login: 60)",
           FEATURE_INDEX["f.mins_since_fail"].compute(ctx(hist, cur)), 60)
    hist = [ev(2, -60, "LOGIN", customer=CUST, device_id="D", geo="D",
               success=True)]
    expect("f.mins_since_fail (successful login not counted: missing)",
           FEATURE_INDEX["f.mins_since_fail"].compute(ctx(hist, cur)),
           None)
    hist = [ev(2, -60, "LOGIN", customer=CUST, device_id="D", geo="D",
               success=True)]
    expect("f.mins_since_login (60)",
           FEATURE_INDEX["f.mins_since_login"].compute(ctx(hist, cur)),
           60)

    # ---- f.out_new_sum_90m: TRANSFER same account with first_seen
    # missing/null
    hist = [
        ev(2, -80, "TRANSFER", account_id="A-1", amount=500,
           counterparty={"account_id": "X-1", "first_seen": None}),
        ev(3, -70, "TRANSFER", account_id="A-1", amount=300,
           counterparty={"account_id": "X-2",
                         "first_seen": "2026-11-01"}),
    ]
    cur = ev(4, 0, "TRANSFER", account_id="A-1", amount=100,
             counterparty={"account_id": "X-3", "first_seen": None})
    expect("f.out_new_sum_90m (500 only: 300 has first_seen)",
           FEATURE_INDEX["f.out_new_sum_90m"].compute(ctx(hist, cur)),
           500)

    # ---- f.out_sum_30m_inc: current counts
    hist = [ev(2, -20, "CARD_TXN", account_id="A-1", amount=700,
               card_id="CD")]
    cur = ev(3, 0, "CARD_TXN", account_id="A-1", amount=300, card_id="CD")
    expect("f.out_sum_30m_inc (700 + current 300)",
           FEATURE_INDEX["f.out_sum_30m_inc"].compute(ctx(hist, cur)),
           1000)

    # ---- f.small_card_10m: amount at most 100
    hist = [
        ev(2, -9, "CARD_TXN", card_id="CD", account_id="A-1", amount=100),
        ev(3, -5, "CARD_TXN", card_id="CD", account_id="A-1", amount=101),
    ]
    cur = ev(4, 0, "CARD_TXN", card_id="CD", account_id="A-1",
             amount=50)
    expect("f.small_card_10m (100 inclusive, 101 no: 1)",
           FEATURE_INDEX["f.small_card_10m"].compute(ctx(hist, cur)), 1)

    # ---- f.tr_max_60m: current does NOT count; missing if none
    hist = [ev(2, -59, "TRANSFER", account_id="A-1", amount=5000)]
    cur = ev(3, 0, "TRANSFER", account_id="A-1", amount=99999)
    expect("f.tr_max_60m (5000)",
           FEATURE_INDEX["f.tr_max_60m"].compute(ctx(hist, cur)), 5000)

    # ---- strict types in distinct counts: 1 vs True differ
    hist = [ev(2, -10, "TRANSFER", account_id="A-1", amount=10,
               counterparty={"account_id": "X-1"})]
    # (agent/device distinct with mixed types is exotic; verify the
    # _distinct helper directly)
    from night_watch.features import _distinct
    expect("_distinct strict types", _distinct([1, True, "1", 1]), 3)

    # ---- out kinds: transfers + cashouts + card + bill for out_count
    hist = [
        ev(2, -5, "TRANSFER", account_id="A-1", amount=10),
        ev(3, -4, "MFS_CASHOUT", account_id="A-1", amount=10,
           agent_id="AG"),
        ev(4, -3, "CARD_TXN", account_id="A-1", amount=10, card_id="CD"),
        ev(5, -2, "BILL_PAY", account_id="A-1", amount=10),
        ev(6, -1, "SALARY_CREDIT", account_id="A-1", amount=10),  # in
    ]
    cur = ev(7, 0, "CARD_TXN", account_id="A-1", amount=10, card_id="CD")
    expect("f.out_count_10m (4 money-out kinds; salary no)",
           FEATURE_INDEX["f.out_count_10m"].compute(ctx(hist, cur)), 4)

    # ---- history across RULES_UPDATE: features see everything tonight.
    # (Covered at pipeline level in the scenario tests.)


run()
print()
if FAILURES:
    print(f"SEMANTIC FAILURES: {len(FAILURES)}")
    for f in FAILURES:
        print("  -", f)
    sys.exit(1)
print("SEMANTIC FEATURE TESTS: ALL PASS")
sys.exit(0)
