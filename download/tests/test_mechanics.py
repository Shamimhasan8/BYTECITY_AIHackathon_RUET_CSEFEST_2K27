"""Scenario tests for ordering, idempotency, validation, ledger, holds, freeze, verdicts, features.
Rules are injected pre-compiled (compiler cache) so these tests do not depend on translation."""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import httpx
from app.main import app
from app import compiler

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Rajshahi", "account_age_days": 1000, "last_active_days": 1}
CUST2 = dict(CUST, id="C-2")
FAILS = []


def rule(rid, prio, when, decision, reason="NONE", freeze=False, stop=False):
    text = f"__test__{rid}__{json.dumps(when)}{decision}{reason}{freeze}{stop}"
    compiler._CACHE[text] = {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}
    return {"id": rid, "priority": prio, "enabled": True, "text": text}


def ts(m, h=22):
    h2, m2 = h + m // 60, m % 60
    day = 10 + h2 // 24
    return f"2026-12-{day:02d}T{h2 % 24:02d}:{m2:02d}:00+06:00"


class Night:
    def __init__(self, c, sid, rules, balances=(("A-1", "C-1", 50000), ("A-2", "C-2", 10000)), cap=5):
        self.c, self.sid, self.seq = c, sid, 0
        self.rules, self.bal, self.cap = rules, balances, cap

    def ev(self, typ, m, **kw):
        self.seq += 1
        return dict({"session_id": self.sid, "seq": self.seq, "type": typ, "ts": ts(m), "received_at": ts(m)}, **kw)

    async def post(self, ev):
        r = await self.c.post("/decide", content=json.dumps(ev) if not isinstance(ev, (bytes, str)) else ev)
        return r.status_code, r.json()

    async def start(self):
        ev = self.ev("SESSION_START", 0, config={
            "night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": self.cap, "gap_timeout_ms": 300,
            "accounts": [{"account_id": a, "customer_id": c, "balance": b} for a, c, b in self.bal],
            "rules": {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": self.rules}})
        return await self.post(ev)

    def transfer(self, m, amount, acc="A-1", cust=CUST, cp="X-9", rail="NPSB", first_seen=None, memo=None, device="D-1"):
        return self.ev("TRANSFER", m, customer=cust, account_id=acc, amount=amount, rail=rail, device_id=device,
                       geo="Dhaka", counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen}, memo=memo)


def check(name, got, want):
    if got != want:
        FAILS.append(name)
        print(f"FAIL {name}: got {got!r} want {want!r}")
    else:
        print(f"ok   {name}")


async def main():
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=10)

    # ---------- validation
    n = Night(c, "V1", [])
    check("unknown session", (await n.post(n.transfer(1, 10)))[1], {"error": "UNKNOWN_SESSION"})
    n.seq = 0
    check("start", (await n.start())[0], 200)
    check("malformed", await n.post("{bad"), (400, {"error": "MALFORMED_JSON"}))
    check("not object", await n.post("[1]"), (400, {"error": "MALFORMED_JSON"}))
    e = n.transfer(1, 10); n.seq -= 1; e["type"] = "FOO"
    check("unknown type", await n.post(e), (400, {"error": "UNKNOWN_TYPE"}))
    e = n.transfer(1, -5); n.seq -= 1
    check("neg amount", await n.post(e), (400, {"error": "INVALID_FIELD"}))
    e = n.transfer(1, 10); n.seq -= 1; e["amount"] = 10.5
    check("float amount", await n.post(e), (400, {"error": "INVALID_FIELD"}))
    e = n.transfer(1, 10); n.seq -= 1; del e["device_id"]
    check("missing field", await n.post(e), (400, {"error": "MISSING_FIELD"}))
    e = n.transfer(1, 10); n.seq -= 1; e["geo"] = None
    check("null field", await n.post(e), (400, {"error": "MISSING_FIELD"}))
    e = n.transfer(1, 10); n.seq -= 1; e["rail"] = "SWIFT"
    check("bad rail", await n.post(e), (400, {"error": "INVALID_FIELD"}))
    e = n.transfer(1, 10); n.seq -= 1; e["ts"] = "2026-12-10 22:01:00"
    check("bad ts", await n.post(e), (400, {"error": "INVALID_FIELD"}))
    e = n.transfer(1, 10, acc="A-404"); n.seq -= 1
    check("unknown account", await n.post(e), (400, {"error": "UNKNOWN_ACCOUNT"}))
    e = n.transfer(1, 10, rail="INTERNAL", cp="A-404"); n.seq -= 1
    check("unknown internal cp", await n.post(e), (400, {"error": "UNKNOWN_ACCOUNT"}))
    e = n.transfer(1, 10); n.seq -= 1; del e["counterparty"]["first_seen"]
    check("first_seen key required", await n.post(e), (400, {"error": "MISSING_FIELD"}))

    # ---------- review fixes: received_at, seq cap, default enum, undefined facts, JSON-only errors
    e = n.transfer(1, 10); n.seq -= 1; e["received_at"] = "2026-12-10T21:00:00+06:00"
    check("received_at before ts", await n.post(e), (400, {"error": "INVALID_FIELD"}))
    e = n.transfer(1, 10); n.seq -= 1; e["seq"] = 10**12
    check("absurd seq", await n.post(e), (400, {"error": "INVALID_FIELD"}))
    check("deep json", await n.post("[" * 100000), (400, {"error": "MALFORMED_JSON"}))
    raw = json.dumps(n.transfer(1, 10)); n.seq -= 1
    check("NaN is not JSON", await n.post(raw.replace('"amount": 10', '"amount": NaN')), (400, {"error": "MALFORMED_JSON"}))
    u = Night(c, "U1", [{"id": "R-U", "priority": 1, "enabled": True,
                         "text": "If the customer's risk score is at least 700, decline it as mule activity, and keep checking the rest."}])
    check("undefined fact compiles (ACK, not 422)", (await u.start())[0], 200)
    s, b = await u.post(u.transfer(1, 10))
    check("undefined fact reads missing", (b["decision"], b["matched_rules"], b["facts"]), ("APPROVE", [], {}))
    bad = Night(c, "U2", [])
    ev = bad.ev("SESSION_START", 0, config={"night_start": ts(0), "night_end": ts(9), "hold_capacity_per_hour": 1,
          "gap_timeout_ms": 100, "accounts": [], "rules": {"version": "x", "default": {"decision": 5, "reason": "NONE"}, "rules": []}})
    check("bad default decision", await bad.post(ev), (400, {"error": "INVALID_FIELD"}))

    # ---------- ledger, duplicates, insufficient funds, internal transfer
    n = Night(c, "L1", [])
    await n.start()
    t1 = n.transfer(1, 20000)
    s, b = await n.post(t1)
    check("approve debit", (b["decision"], b["balance_after"]), ("APPROVE", 30000))
    check("duplicate same answer", await n.post(dict(t1, received_at=ts(5))), (s, b))
    check("payload mismatch", await n.post(dict(t1, amount=1)), (409, {"error": "PAYLOAD_MISMATCH"}))
    s, b = await n.post(n.transfer(2, 40000))
    check("insufficient", (b["decision"], b["reason_codes"], b["balance_after"]), ("DECLINE", ["INSUFFICIENT_FUNDS"], 30000))
    s, b = await n.post(n.ev("SALARY_CREDIT", 3, customer=CUST2, account_id="A-2", amount=5000, source="ACME"))
    check("credit", (b["decision"], b["reason_codes"], b["balance_after"]), ("APPROVE", ["NONE"], 15000))
    s, b = await n.post(n.transfer(4, 1000, rail="INTERNAL", cp="A-2"))
    check("internal debit", b["balance_after"], 29000)
    s, b = await n.post(n.ev("BILL_PAY", 5, customer=CUST2, account_id="A-2", amount=16000, biller_category="GAS"))
    check("internal credited receiver", (b["decision"], b["balance_after"]), ("APPROVE", 0))

    # ---------- out of order + gap timeout + stale
    n = Night(c, "O1", [])
    await n.start()
    e2, e3, e4 = n.transfer(1, 100), n.transfer(2, 100), n.transfer(3, 100)
    r = await asyncio.gather(n.post(e4), n.post(e3), n.post(e2))
    check("ooo balances", [x[1]["balance_after"] for x in r], [49700, 49800, 49900])
    e5, e6, e7 = n.transfer(4, 100), n.transfer(5, 100), n.transfer(6, 100)
    t0 = time.monotonic()
    r = await asyncio.gather(n.post(e7), n.post(e6))  # e5 lost
    waited = time.monotonic() - t0
    check("gap given up", [x[1]["balance_after"] for x in r], [49500, 49600])
    check("gap waited ~300ms", 0.25 < waited < 1.5, True)
    check("late copy stale", await n.post(e5), (409, {"error": "STALE_SEQ"}))

    # ---------- rules: hold capacity, freeze, frozen, verdicts, confirmed fraud
    rules = [
        rule("R-FRZ", 5, {"fact": "event.amount", "op": "gte", "value": 9000}, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True),
        rule("R-H", 10, {"fact": "event.amount", "op": "gte", "value": 1000}, "HOLD", "MULE_ACTIVITY"),
        rule("R-CF", 20, {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}, "DECLINE", "SOCIAL_ENGINEERING_SCAM"),
    ]
    n = Night(c, "R1", rules, cap=2)
    await n.start()
    s, b = await n.post(n.transfer(1, 1000)); h1 = n.seq
    check("hold 1", (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]), ("HOLD", ["MULE_ACTIVITY"], ["R-H"], 49000))
    check("facts", b["facts"], {"counterparty.confirmed_fraud": False})
    s, b = await n.post(n.transfer(2, 1000)); h2 = n.seq
    s, b = await n.post(n.transfer(3, 1000))
    check("hold cap", (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]), ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], 47000))
    await n.post(n.ev("ANALYST_VERDICT", 4, ref_seq=h1, verdict="FRAUD"))
    await n.post(n.ev("ANALYST_VERDICT", 5, ref_seq=h1, verdict="LEGIT"))  # already resolved: no effect
    await n.post(n.ev("ANALYST_VERDICT", 6, ref_seq=h2, verdict="LEGIT"))
    s, b = await n.post(n.transfer(7, 500))
    check("fraud released, legit captured, confirmed payee", (b["decision"], b["matched_rules"], b["balance_after"]), ("DECLINE", ["R-CF"], 48000))
    s, b = await n.post(n.transfer(8, 9000, cp="X-1"))
    check("freeze", (b["decision"], b["actions"]), ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}]))
    s, b = await n.post(n.transfer(9, 10, cp="X-1"))
    check("frozen", (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"]), ("DECLINE", ["ACCOUNT_FROZEN"], [], []))
    s, b = await n.post(n.ev("REMITTANCE_IN", 10, customer=CUST, account_id="A-1", amount=5, source_country="AE"))
    check("credit into frozen", (b["decision"], b["balance_after"]), ("APPROVE", 48005))

    # ---------- features over history incl. events before RULES_UPDATE, typed ops
    n = Night(c, "F1", [])
    await n.start()
    await n.post(n.ev("LOGIN", 1, customer=CUST, device_id="D-1", geo="Dhaka", success=False))
    await n.post(n.ev("PASSWORD_RESET", 2, customer=CUST, device_id="D-1", method="CALL_CENTER"))
    await n.post(n.ev("BENEFICIARY_ADD", 3, customer=CUST, beneficiary={"account_id": "X-7", "bank": "B", "name": "N"}))
    await n.post(n.transfer(4, 300, cp="X-7", memo="rent"))
    await n.post(n.ev("MFS_CASHOUT", 5, customer=CUST, account_id="A-1", amount=200, agent_id="AG-1", geo="Dhaka"))
    upd = [rule("R-X", 1, {"all": [
        {"fact": "f.failed_logins_20m", "op": "gte", "value": 1},
        {"fact": "f.mins_since_reset", "op": "is_missing", "value": None},
        {"fact": "f.last_reset_method", "op": "eq", "value": "CALL_CENTER"},
        {"fact": "counterparty.mins_since_beneficiary_add", "op": "eq", "value": 7},
        {"fact": "f.out_count_10m", "op": "eq", "value": 2},
        {"fact": "f.out_sum_30m_inc", "op": "eq", "value": 1500},
        {"fact": "f.last_memo", "op": "contains_any", "value": ["RENT"]},
        {"fact": "f.last_out_memo", "op": "is_missing", "value": None},
        {"fact": "txn.amount_pct_of_monthly_avg", "op": "eq", "value": 3},
        {"fact": "counterparty.is_new", "op": "eq", "value": 1},
        {"fact": "f.agents_90m", "op": "eq", "value": 1},
        {"fact": "f.card_30m", "op": "eq", "value": 0},
        {"fact": "event.amount", "op": "gt", "value": 0},
    ]}, "HOLD", "MULE_ACTIVITY")]
    await n.post(n.ev("RULES_UPDATE", 6, rules={"version": "R2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": upd}))
    s, b = await n.post(n.transfer(10, 1000, cp="X-7"))
    check("feature facts", b["facts"], {
        "f.failed_logins_20m": 1, "f.mins_since_reset": 8, "f.last_reset_method": "CALL_CENTER",
        "counterparty.mins_since_beneficiary_add": 7, "f.out_count_10m": 2, "f.out_sum_30m_inc": 1500,
        "f.last_memo": "rent", "f.last_out_memo": None, "txn.amount_pct_of_monthly_avg": 3,
        "counterparty.is_new": True, "f.agents_90m": 1, "f.card_30m": None})
    check("typed eq true vs 1 / is_missing false -> default", (b["decision"], b["matched_rules"]), ("APPROVE", []))

    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    return 1 if FAILS else 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
