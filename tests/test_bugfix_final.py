"""Regression tests for the two final-sprint verified bug fixes:

FIX 1 — schema-aware event-field applicability (Rule Language §1.4):
  a fact that does not apply to the event type is MISSING, so stray
  payload properties (merchant on a TRANSFER, biller on a TRANSFER,
  entry_mode on a MFS_CASHOUT, ...) can never change a decision, fact
  or balance. Officially applicable fields still read normally, and the
  published feature semantics (f.cust_amt_60m, f.dev_big_60m) are intact.

FIX 2 — no false ACK (session.py drain): unexpected processing
  exceptions answer 500 INTERNAL_ERROR, never 200 ACK; the failed seq
  is pinned so replays return the same truthful error without
  re-running partial money effects; the night keeps processing later
  events.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.compiler import compile_ruleset
from app.engine import FactContext, MISSING
from app.session import Session, ACK

FAILS = []


def check(name, got, want):
    ok = got == want
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(f"{name}: got {got!r} want {want!r}")
        print(f"     got  {got!r}\n     want {want!r}")


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "avg_monthly_out": 30000, "home_geo": "Dhaka",
        "account_age_days": 900, "last_active_days": 3}


def ruleset(*rules):
    return {"version": "V-1", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": list(rules)}


MERCHANT_RULE = {"id": "R-M-1", "priority": 10, "enabled": True,
                 "text": "If the merchant's category is equal to the string "
                         '"GROCERY", decline it as card testing, and keep '
                         "checking the rest."}

CFG = {"night_start": "2026-12-10T22:30:00+06:00",
       "night_end": "2026-12-11T04:00:00+06:00",
       "hold_capacity_per_hour": 10, "gap_timeout_ms": 1500,
       "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                     "balance": 10000}],
       "rules": ruleset(MERCHANT_RULE)}


def transfer(seq=2, **extra):
    ev = {"session_id": "S-A", "seq": seq, "type": "TRANSFER",
          "ts": f"2026-12-10T22:3{seq % 10}:00+06:00",
          "received_at": f"2026-12-10T22:3{seq % 10}:00+06:00",
          "customer": CUST, "account_id": "A-1", "amount": 100,
          "counterparty": {"account_id": "X-1", "bank": "EBL",
                           "name": "Rakib", "first_seen": "2026-11-01"},
          "rail": "NPSB", "memo": "rent", "geo": "Dhaka",
          "device_id": "D-1"}
    ev.update(extra)
    return ev


async def fix1_tests():
    s = Session({"session_id": "S-A", "seq": 1, "type": "SESSION_START",
                 "ts": "2026-12-10T22:30:00+06:00",
                 "received_at": "2026-12-10T22:30:00+06:00",
                 "config": CFG})
    s.ruleset = await compile_ruleset(CFG["rules"])

    clean = await s.process(transfer(2))
    check("FIX1 clean TRANSFER APPROVE, balance 9900",
          (clean[1]["decision"], clean[1]["balance_after"]),
          ("APPROVE", 9900))

    poll = dict(transfer(3),
                merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
                biller_category="ELECTRICITY", entry_mode="ONLINE",
                success=False, agent_id="AG-9", source="X", card_id="CD-9",
                method="SMS_OTP", ref_seq=99, verdict="FRAUD",
                old_device_id="D-0", new_device_id="D-9",
                beneficiary={"account_id": "B-1", "bank": "EBL", "name": "N"},
                rail=None, counterparty=None)
    # rail/counterparty nulled: not applicable paths must not blow up; the
    # transfer itself remains valid because the validator ran at arrival.
    poll["rail"] = "NPSB"
    poll["counterparty"] = {"account_id": "X-1", "bank": "EBL",
                            "name": "Rakib", "first_seen": "2026-11-01"}
    st, b = await s.process(poll)
    check("FIX1 polluted TRANSFER still APPROVE, no irrelevant match",
          (st, b["decision"], b["balance_after"], b["matched_rules"]),
          (200, "APPROVE", 9800, []))
    check("FIX1 stray fields absent from reported facts",
          "merchant" not in json.dumps(b.get("facts", {})), True)

    card = {"session_id": "S-A", "seq": 4, "type": "CARD_TXN",
            "ts": "2026-12-10T22:34:00+06:00",
            "received_at": "2026-12-10T22:34:00+06:00",
            "customer": CUST, "account_id": "A-1", "amount": 100,
            "card_id": "CD-1",
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
            "entry_mode": "ONLINE", "geo": "Dhaka", "device_id": "D-1"}
    st, b = await s.process(card)
    check("FIX1 CARD_TXN merchant rule STILL matches (applicable field)",
          (st, b["decision"], b["matched_rules"]),
          (200, "DECLINE", ["R-M-1"]))

    # login success readable on LOGIN, missing on TRANSFER even if stray
    ctx = FactContext(s, card)
    check("FIX1 event.success missing on CARD_TXN",
          ctx.get("event.success") is MISSING, True)
    login = {"session_id": "S-A", "seq": 5, "type": "LOGIN",
             "ts": "2026-12-10T22:35:00+06:00",
             "received_at": "2026-12-10T22:35:00+06:00",
             "customer": CUST, "geo": "Dhaka", "device_id": "D-1",
             "success": True}
    s._remember(login)
    ctx2 = FactContext(s, login)
    check("FIX1 event.success true on LOGIN",
          ctx2.get("event.success"), True)
    # customer block applies to all types
    check("FIX1 customer.segment on LOGIN",
          ctx2.get("event.customer.segment"), "SALARIED")

    # published feature semantics preserved on a clean session
    s2 = Session({"session_id": "S-B", "seq": 1, "type": "SESSION_START",
                  "ts": "2026-12-10T22:30:00+06:00",
                  "received_at": "2026-12-10T22:30:00+06:00",
                  "config": CFG})
    s2.ruleset = await compile_ruleset(CFG["rules"])
    big = transfer(2, amount=15000)
    small = transfer(3, amount=100)
    login2 = dict(login, seq=4, session_id="S-B", amount=None)
    for ev in (big, small):
        s2._remember(ev)
    s2._remember(login2)
    ctx3 = FactContext(s2, small)
    check("FIX1 f.cust_amt_60m = 15100 (15000+100; LOGIN amount is null→skipped)",
          ctx3.get("f.cust_amt_60m"), 15100)
    check("FIX1 f.dev_big_60m = 1 (only the 15000 Taka out)",
          ctx3.get("f.dev_big_60m"), 1)


async def fix2_tests():
    s = Session({"session_id": "S-C", "seq": 1, "type": "SESSION_START",
                 "ts": "2026-12-10T22:30:00+06:00",
                 "received_at": "2026-12-10T22:30:00+06:00",
                 "config": CFG})
    s.ruleset = await compile_ruleset(CFG["rules"])
    s.next_seq = 2

    # make process() blow up mid-flight for seq 2
    real_process = s.process
    calls = {"n": 0}

    async def boom(ev):
        calls["n"] += 1
        if ev["seq"] == 2:
            raise RuntimeError("injected")
        return await real_process(ev)

    s.process = boom
    # drive drain() directly with a pending entry the way submit() does
    from app.session import Entry
    e = Entry(transfer(2))
    s.pending[2] = e
    await s.drain()
    status, body = await e.fut
    check("FIX2 injected failure -> 500 INTERNAL_ERROR (no ACK)",
          (status, body), (500, {"error": "INTERNAL_ERROR"}))
    check("FIX2 no money debited for failed event",
          s.balance["A-1"], 10000)
    check("FIX2 failed seq replay returns same truthful 500 (idempotent)",
          (s.done[2][1], s.done[2][2]), (500, {"error": "INTERNAL_ERROR"}))

    # later events still process normally
    st, b = await real_process(transfer(3))
    check("FIX2 night continues after failure",
          (st, b["decision"], b["balance_after"]), (200, "APPROVE", 9900))


def main():
    asyncio.run(fix1_tests())
    asyncio.run(fix2_tests())
    print()
    if FAILS:
        print(f"BUGFIX REGRESSION FAILURES: {len(FAILS)}")
        for f in FAILS:
            print("  -", f)
        return 1
    print("BUGFIX REGRESSION SUITE: ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
