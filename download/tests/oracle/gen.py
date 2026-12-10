"""Seeded random night generator with random pre-compiled rules."""
import random
from datetime import datetime, timedelta, timezone

TZ = timezone(timedelta(hours=6))
SEGS = ["STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"]
AGES = ["18-25", "26-35", "36-45", "46-59", "60+"]
GEOS = ["Dhaka", "Rajshahi", "Khulna", "dhaka"]
MEMOS = ["Invest BONUS", "invest bonus", "টাকা পাঠাও", "Cash ফেরত", "", "  gift ", "café bill", "CAFÉ", "rent", "OTP দিন"]
NUM_FEATS = ["f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_max_120m",
             "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m",
             "f.cp_senders_30m", "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
             "f.devices_60m", "f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m",
             "f.failed_logins_60m", "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login",
             "f.mins_since_out", "f.mins_since_reset", "f.mins_since_sim_swap", "f.out_cnt_60m", "f.out_count_10m",
             "f.out_count_15m", "f.out_count_20m", "f.out_count_25m", "f.out_count_30m", "f.out_new_sum_90m",
             "f.out_sum_30m_inc", "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_60m", "f.out_sum_90m", "f.payers_60m",
             "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m",
             "account.balance", "txn.hour", "txn.amount_pct_of_monthly_avg", "counterparty.first_seen_days",
             "counterparty.mins_since_beneficiary_add", "event.amount", "event.customer.avg_monthly_out",
             "event.customer.last_active_days", "event.customer.account_age_days"]
STR_FACTS = ["f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.new_device", "event.memo", "event.rail",
             "event.type", "event.geo", "event.customer.segment", "event.customer.age_band", "event.entry_mode",
             "event.merchant.category", "event.merchant.country", "event.counterparty.account_id", "event.device_id",
             "event.biller_category", "event.counterparty.first_seen"]
BOOL_FACTS = ["txn.geo_is_home", "counterparty.is_new", "counterparty.confirmed_fraud", "event.success"]
UNKNOWN = ["f.risk_score", "f.out_count_45m", "f.failed_logins_15m", "txn.velocity", "f.out_sum_45m"]
STR_VALS = ["NPSB", "INTERNAL", "RTGS", "TRANSFER", "CARD_TXN", "Dhaka", "dhaka", "ELDERLY", "60+", "ONLINE", "POS",
            "GROCERY", "BD", "US", "X-1", "A-2", "D-1", "D-2", "SMS_OTP", "CALL_CENTER", "invest", "BONUS", "টাকা",
            "café", "", "ELECTRICITY", "2026-12-01", "Cash"]


def num_val(f, r):
    if "mins" in f:
        return r.choice([0, 1, 5, 10, 15, 30, 60, 120])
    if "sum" in f or "max" in f or f in ("event.amount", "account.balance", "f.cust_amt_60m"):
        return r.choice([100, 101, 1000, 5000, 10000, 20000, 50000, 0])
    if f == "txn.hour":
        return r.choice([22, 23, 0, 1, 2])
    if f == "txn.amount_pct_of_monthly_avg":
        return r.choice([10, 50, 100, 200, 333])
    if "days" in f:
        return r.choice([0, 1, 7, 30, 365])
    if "avg_monthly" in f:
        return r.choice([0, 1000, 30000])
    return r.choice([0, 1, 2, 3])


def gen_leaf(r):
    if r.random() < 0.15:
        f = r.choice(NUM_FEATS + STR_FACTS + BOOL_FACTS + ["event.customer", "event.counterparty", "event.ref_seq"])
        op = r.choice(["eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"])
        v = r.choice([1, 0, 2**40, -5, True, False, "", "1", "D-1", None, [], [""], ["1", 1, True], [2**40], [None]])
        return {"fact": f, "op": op, "value": v}
    k = r.random()
    if k < 0.55:
        f = r.choice(NUM_FEATS)
        op = r.choice(["gt", "gte", "lt", "lte", "gte", "eq", "neq", "in", "not_in", "is_missing"])
        if op in ("in", "not_in"):
            v = [num_val(f, r) for _ in range(r.randint(0, 3))]
            if r.random() < 0.3:
                v.append(r.choice([True, "1", str(num_val(f, r)), None]))
        else:
            v = num_val(f, r)
            x = r.random()
            if x < 0.07:
                v = True if v else False
            elif x < 0.12:
                v = str(v)
    elif k < 0.8:
        f = r.choice(STR_FACTS)
        op = r.choice(["eq", "neq", "in", "not_in", "contains_any", "contains_any", "is_missing"])
        if op in ("in", "not_in", "contains_any"):
            v = [r.choice(STR_VALS) for _ in range(r.randint(0, 3))]
            if op != "contains_any" and r.random() < 0.2:
                v.append(r.choice([1, True]))
        else:
            v = r.choice(STR_VALS)
            if r.random() < 0.05:
                v = 1
    elif k < 0.95:
        f = r.choice(BOOL_FACTS)
        op = r.choice(["eq", "eq", "neq", "in", "not_in", "is_missing"])
        if op in ("in", "not_in"):
            v = r.choice([[True], [False], [1], [True, 0], []])
        else:
            v = r.choice([True, False, True, False, 1, 0, "true"])
    else:
        f = r.choice(UNKNOWN)
        op = r.choice(["gte", "is_missing", "eq"])
        v = 1
    return {"fact": f, "op": op, "value": v}


def gen_cond(r, depth=0):
    if depth >= 3 or r.random() < 0.45:
        return gen_leaf(r)
    k = r.random()
    if k < 0.45:
        return {"all": [gen_cond(r, depth + 1) for _ in range(r.randint(0, 3))]}
    if k < 0.85:
        return {"any": [gen_cond(r, depth + 1) for _ in range(r.randint(0, 3))]}
    return {"not": gen_cond(r, depth + 1)}


def gen_ruleset(r, compiled, tag):
    rules = []
    for i in range(r.randint(0, 5)):
        dec = r.choice(["APPROVE", "HOLD", "HOLD", "DECLINE", "DECLINE"])
        reason = r.choice(["ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
                           "DORMANT_REACTIVATION", "NONE"])
        c = {"when": gen_cond(r), "then": {"decision": dec, "reason": reason,
                                             "freeze": dec == "DECLINE" and r.random() < 0.2},
             "stop": r.random() < 0.3}
        text = f"__oracle__{tag}_{i}_{r.random()}"
        compiled[text] = c
        rules.append({"id": r.choice(["R-", "R-A", "R-B", "r-"]) + str(r.randint(1, 9)) + f"-{i}",
                      "priority": r.choice([10, 20, 20, 30]), "enabled": r.random() < 0.85, "text": text})
    dflt = {"decision": r.choice(["APPROVE", "APPROVE", "HOLD", "DECLINE"]),
            "reason": r.choice(["NONE", "NONE", "MULE_ACTIVITY"])}
    return {"version": tag, "default": dflt, "rules": rules}


def gen_night(seed):
    r = random.Random(seed)
    compiled = {}
    sid = f"ORC-{seed}"
    nacc = r.randint(2, 4)
    custs = []
    for i in range(1, nacc + 1):
        custs.append({"id": f"C-{i}", "segment": r.choice(SEGS), "age_band": r.choice(AGES),
                      "account_age_days": r.choice([5, 400, 3000]), "last_active_days": r.choice([0, 1, 400]),
                      "avg_monthly_out": r.choice([0, 1000, 30000, 7]), "home_geo": r.choice(GEOS[:3])})
    accts = [{"account_id": f"A-{i}", "customer_id": f"C-{i}", "balance": r.choice([5000, 60000, 150000, 400000, 1000000])}
             for i in range(1, nacc + 1)]
    t = datetime(2026, 12, 10, r.choice([21, 22, 23]), r.choice([0, 30, 50, 59]), 0, tzinfo=TZ)
    fmt = lambda d: d.isoformat()
    seq = [0]
    events = []

    def ev(typ, **kw):
        seq[0] += 1
        e = {"session_id": sid, "seq": seq[0], "type": typ, "ts": fmt(t), "received_at": fmt(t)}
        e.update(kw)
        events.append(e)
        return e

    ev("SESSION_START", config={"night_start": fmt(t), "night_end": fmt(t + timedelta(hours=8)),
                                "hold_capacity_per_hour": r.choice([0, 1, 2, 3, 5]), "gap_timeout_ms": 1500,
                                "accounts": accts, "rules": gen_ruleset(r, compiled, f"{seed}-0")})
    dense = seed % 2 == 1
    devs = ["D-1", "D-2", "D-3"] if not dense else ["D-1", "D-2"]
    payees = ["X-1", "X-2", "X-3"] if not dense else ["X-1"]
    n = r.randint(30, 80)
    nupd = 0
    for _ in range(n - 2):
        x = r.random()
        if dense:
            step = 60 * r.choice([1, 2, 5, 5, 10, 10, 15, 20, 25, 30, 45, 60, 90]) + r.choice([0, 0, 0, 1, -1])
        elif x < 0.5:
            step = r.choice([0, 60, 60 * 5, 60 * 10, 60 * 15, 60 * 20, 60 * 30, 1, 59, 61, 299, 300])
        else:
            step = r.randint(1, 1200)
        t = t + timedelta(seconds=max(1, step))
        i = r.randrange(nacc)
        c = custs[i]
        acc = f"A-{i + 1}"
        amt = r.choice([1, 50, 100, 101, 500, 999, 5000, 9999, 10000, 10001, 20000, 49999, 50000, 50001, 120000])
        typ = r.choices(["TRANSFER", "CARD_TXN", "MFS_CASHOUT", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN",
                         "LOGIN", "SIM_SWAP", "DEVICE_CHANGE", "PASSWORD_RESET", "BENEFICIARY_ADD",
                         "ANALYST_VERDICT", "RULES_UPDATE"],
                        [20, 8, 8, 5, 3, 3, 10, 3, 3, 3, 6, 8, 2] if not dense else [20, 8, 8, 4, 2, 2, 10, 3, 3, 3, 10, 12, 3])[0]
        if typ == "RULES_UPDATE":
            nupd += 1
            ev(typ, rules=gen_ruleset(r, compiled, f"{seed}-{nupd}"))
        elif typ == "TRANSFER":
            rail = r.choice(["NPSB", "BEFTN", "RTGS", "INTERNAL"])
            if rail == "INTERNAL":
                cp = r.choice([a["account_id"] for a in accts])
            else:
                cp = r.choice(payees)
            fs = r.choice([None, None, "2026-12-10", "2026-12-09", "2025-12-10", "2026-11-30"])
            kw = dict(customer=c, account_id=acc, amount=amt, rail=rail, device_id=r.choice(devs),
                      geo=r.choice(GEOS), counterparty={"account_id": cp, "bank": "B", "name": "Rakib",
                                                        "first_seen": fs})
            m = r.random()
            if m < 0.6:
                kw["memo"] = r.choice(MEMOS)
            elif m < 0.8:
                kw["memo"] = None
            ev(typ, **kw)
        elif typ == "CARD_TXN":
            ev(typ, customer=c, account_id=acc, amount=amt, card_id=r.choice([f"K-{i}", "K-9"]),
               merchant={"id": "M-1", "category": r.choice(["GROCERY", "grocery", "TRAVEL"]),
                         "country": r.choice(["BD", "US"])}, entry_mode=r.choice(["ONLINE", "POS"]))
        elif typ == "MFS_CASHOUT":
            kw = dict(customer=c, account_id=acc, amount=amt, agent_id=r.choice(["G-1", "G-2", "G-3"]),
                      geo=r.choice(GEOS))
            m = r.random()
            if m < 0.5:
                kw["memo"] = r.choice(MEMOS)
            elif m < 0.7:
                kw["memo"] = None
            ev(typ, **kw)
        elif typ == "BILL_PAY":
            ev(typ, customer=c, account_id=acc, amount=amt, biller_category=r.choice(["ELECTRICITY", "GAS"]))
        elif typ == "SALARY_CREDIT":
            ev(typ, customer=c, account_id=acc, amount=amt, source="ACME")
        elif typ == "REMITTANCE_IN":
            ev(typ, customer=c, account_id=acc, amount=amt, source_country="MY")
        elif typ == "LOGIN":
            ev(typ, customer=c, device_id=r.choice(devs), geo=r.choice(GEOS), success=r.random() < 0.5)
        elif typ == "SIM_SWAP":
            ev(typ, customer=c)
        elif typ == "DEVICE_CHANGE":
            ev(typ, customer=c, old_device_id=r.choice(devs), new_device_id=r.choice(devs))
        elif typ == "PASSWORD_RESET":
            ev(typ, customer=c, device_id=r.choice(devs), method=r.choice(["SMS_OTP", "CALL_CENTER"]))
        elif typ == "BENEFICIARY_ADD":
            ev(typ, customer=c, beneficiary={"account_id": r.choice(payees + ["A-1", "A-2", "A-3"]), "bank": "B",
                                             "name": "N"})
        elif typ == "ANALYST_VERDICT":
            ref = r.randint(1, seq[0] + 3) if not dense else max(1, seq[0] - r.randint(-2, 6))
            ev(typ, ref_seq=ref, verdict=r.choice(["FRAUD", "LEGIT"]))
    t = t + timedelta(minutes=1)
    ev("SESSION_END")
    return events, compiled
