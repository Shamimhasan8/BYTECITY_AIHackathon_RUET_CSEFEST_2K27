"""Independent reference oracle for Night Watch, written from the spec only.
Rules are given pre-compiled: rule text -> {"when","then","stop"} via a lookup dict."""
import unicodedata
from datetime import datetime, date

MONEY_OUT = {"TRANSFER", "CARD_TXN", "MFS_CASHOUT", "BILL_PAY"}
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
OUT4 = MONEY_OUT
SEV = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}

BUILTINS = {"account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
            "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
            "counterparty.mins_since_beneficiary_add"}

MISSING = object()


def ts_of(s):
    return datetime.fromisoformat(s)


def get_path(ev, path):
    cur = ev
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return MISSING
    return MISSING if cur is None else cur


def acct_key(e):
    return get_path(e, "account_id")


def cust_key(e):
    return get_path(e, "customer.id")


def card_key(e):
    return get_path(e, "card_id")


def dev_key(e):
    return get_path(e, "device_id")


def payee_key(e):
    return get_path(e, "counterparty.account_id")


def tkey(v):
    """Distinct-by-JSON-type key."""
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, (int, float)):
        return ("n", v)
    if isinstance(v, str):
        return ("s", v)
    return ("o", repr(v))


def same(a, b):
    return a is not MISSING and b is not MISSING and tkey(a) == tkey(b)


# feature spec: (types, keyfn, window, include_current, kind, extra)
#   kind: count | sum | max | distinct:<path> | last:<path> | since
def _feat_table():
    T = {}
    T["f.agents_90m"] = ({"MFS_CASHOUT"}, acct_key, 90, True, "distinct:agent_id", None)
    T["f.bills_20m"] = ({"BILL_PAY"}, acct_key, 20, False, "count", None)
    T["f.card_30m"] = ({"CARD_TXN"}, card_key, 30, False, "count", None)
    T["f.card_cnt_5m"] = ({"CARD_TXN"}, card_key, 5, False, "count", None)
    T["f.card_count_10m"] = ({"CARD_TXN"}, card_key, 10, False, "count", None)
    T["f.card_max_120m"] = ({"CARD_TXN"}, card_key, 120, True, "max", None)
    T["f.card_max_30m"] = ({"CARD_TXN"}, card_key, 30, False, "max", None)
    T["f.card_txn_15m"] = ({"CARD_TXN"}, card_key, 15, False, "count", None)
    T["f.cash_count_60m"] = ({"MFS_CASHOUT"}, cust_key, 60, False, "count", None)
    T["f.cash_max_45m"] = ({"MFS_CASHOUT"}, acct_key, 45, False, "max", None)
    T["f.cashouts_10m"] = ({"MFS_CASHOUT"}, acct_key, 10, False, "count", None)
    T["f.cp_senders_30m"] = ({"TRANSFER"}, payee_key, 30, True, "distinct:account_id", None)
    T["f.cust_amt_60m"] = ({"TRANSFER", "LOGIN"}, cust_key, 60, False, "sum", None)
    T["f.dev_big_60m"] = ({"TRANSFER", "MFS_CASHOUT"}, dev_key, 60, False, "count",
                          lambda e: isinstance(get_path(e, "amount"), int) and not isinstance(get_path(e, "amount"), bool) and get_path(e, "amount") >= 10000)
    T["f.dev_fail_30m"] = ({"LOGIN"}, dev_key, 30, False, "count", lambda e: get_path(e, "success") is False)
    T["f.dev_people_60m"] = ({"LOGIN", "TRANSFER"}, dev_key, 60, False, "distinct:customer.id", None)
    T["f.devices_60m"] = ({"LOGIN"}, cust_key, 60, False, "distinct:device_id", None)
    T["f.failed_25m"] = ({"LOGIN"}, cust_key, 25, False, "count", lambda e: get_path(e, "success") is False)
    for n in (20, 30, 45, 60):
        T[f"f.failed_logins_{n}m"] = ({"LOGIN"}, cust_key, n, False, "count", lambda e: get_path(e, "success") is False)
    T["f.last_memo"] = ({"TRANSFER"}, acct_key, None, False, "last:memo", None)
    T["f.last_out_memo"] = ({"TRANSFER", "MFS_CASHOUT"}, acct_key, None, False, "last:memo", None)
    T["f.last_reset_method"] = ({"PASSWORD_RESET"}, cust_key, None, False, "last:method", None)
    T["f.mins_since_device_change"] = ({"DEVICE_CHANGE"}, cust_key, None, False, "since", None)
    T["f.mins_since_fail"] = ({"LOGIN"}, cust_key, None, False, "since", lambda e: get_path(e, "success") is False)
    T["f.mins_since_login"] = ({"LOGIN"}, cust_key, None, False, "since", lambda e: get_path(e, "success") is True)
    T["f.mins_since_out"] = (OUT4, acct_key, None, False, "since", None)
    T["f.mins_since_reset"] = ({"PASSWORD_RESET"}, cust_key, None, False, "since", None)
    T["f.mins_since_sim_swap"] = ({"SIM_SWAP"}, cust_key, None, False, "since", None)
    T["f.new_device"] = ({"DEVICE_CHANGE"}, cust_key, None, False, "last:new_device_id", None)
    T["f.out_cnt_60m"] = (OUT4, acct_key, 60, False, "count", None)
    for n in (10, 15, 20, 25, 30):
        T[f"f.out_count_{n}m"] = (OUT4, acct_key, n, False, "count", None)
    T["f.out_new_sum_90m"] = ({"TRANSFER"}, acct_key, 90, False, "sum",
                              lambda e: get_path(e, "counterparty.first_seen") is MISSING)
    T["f.out_sum_30m_inc"] = (OUT4, acct_key, 30, True, "sum", None)
    for n in (15, 30, 60, 90):
        T[f"f.out_sum_{n}m"] = (OUT4, acct_key, n, False, "sum", None)
    T["f.payers_60m"] = ({"TRANSFER"}, payee_key, 60, False, "distinct:account_id", None)
    T["f.senders_15m"] = ({"TRANSFER"}, payee_key, 15, True, "distinct:account_id", None)
    T["f.senders_to_cp_60m"] = ({"TRANSFER"}, payee_key, 60, True, "distinct:account_id", None)
    T["f.small_card_10m"] = ({"CARD_TXN"}, card_key, 10, False, "count",
                             lambda e: isinstance(get_path(e, "amount"), int) and get_path(e, "amount") <= 100)
    T["f.tr_max_60m"] = ({"TRANSFER"}, acct_key, 60, False, "max", None)
    return T


FEATURES = _feat_table()
KNOWN = BUILTINS | set(FEATURES)


def is_num(v):
    return isinstance(v, int) and not isinstance(v, bool)


def compute_feature(name, ev, history):
    types, keyfn, W, inc, kind, filt = FEATURES[name]
    k = keyfn(ev)
    if k is MISSING:
        return MISSING
    t = ts_of(ev["ts"])
    cands = [h for h in history if h["type"] in types and same(keyfn(h), k)
             and (filt is None or filt(h))]
    if W is not None:
        cands = [h for h in cands if 0 <= (t - ts_of(h["ts"])).total_seconds() <= W * 60]
    if inc and ev["type"] in types and (filt is None or filt(ev)):
        cands = cands + [ev]
    if kind == "count":
        return len(cands)
    if kind == "sum":
        return sum(get_path(h, "amount") for h in cands if is_num(get_path(h, "amount")))
    if kind == "max":
        vals = [get_path(h, "amount") for h in cands if is_num(get_path(h, "amount"))]
        return max(vals) if vals else MISSING
    if kind.startswith("distinct:"):
        p = kind.split(":", 1)[1]
        return len({tkey(get_path(h, p)) for h in cands if get_path(h, p) is not MISSING})
    if kind.startswith("last:"):
        if not cands:
            return MISSING
        return get_path(cands[-1], kind.split(":", 1)[1])
    if kind == "since":
        if not cands:
            return MISSING
        return int((t - ts_of(cands[-1]["ts"])).total_seconds() // 60)
    raise ValueError(kind)


def leaf(fv, op, val):
    if op == "is_missing":
        return fv is MISSING
    if fv is MISSING:
        return False
    if op in ("eq", "neq"):
        if val is None or isinstance(val, (list, dict)) or isinstance(fv, (list, dict)):
            return False
        if tkey(fv)[0] != tkey(val)[0]:
            return False
        return (fv == val) if op == "eq" else (fv != val)
    if op in ("gt", "gte", "lt", "lte"):
        if not is_num(fv) or not is_num(val):
            return False
        return {"gt": fv > val, "gte": fv >= val, "lt": fv < val, "lte": fv <= val}[op]
    if op in ("in", "not_in"):
        if not isinstance(val, list) or isinstance(fv, (list, dict)):
            return False
        hit = any(not isinstance(x, (list, dict)) and x is not None and tkey(x) == tkey(fv) for x in val)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fv, str) or not isinstance(val, list):
            return False
        s = unicodedata.normalize("NFC", fv).lower()
        return any(isinstance(x, str) and unicodedata.normalize("NFC", x).lower() in s for x in val)
    return False


def facts_read(cond, out):
    if "all" in cond:
        for c in cond["all"]:
            facts_read(c, out)
    elif "any" in cond:
        for c in cond["any"]:
            facts_read(c, out)
    elif "not" in cond:
        facts_read(cond["not"], out)
    else:
        out.append(cond["fact"])


class Night:
    def __init__(self, start_ev, compiled):
        self.compiled = compiled  # text -> compiled
        cfg = start_ev["config"]
        self.cap = cfg["hold_capacity_per_hour"]
        self.bal = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.frozen = set()
        self.ruleset = cfg["rules"]
        self.history = [start_ev]
        self.stored = {1: ACK()}
        self.events = {1: start_ev}
        self.holds_open = {}  # seq -> (acct, amount, internal_receiver or None)
        self.hour_used = {}
        self.fraud_payees = set()

    def builtin(self, name, ev):
        typ = ev["type"]
        if name == "account.balance":
            return self.bal[ev["account_id"]] if typ in MONEY_OUT else MISSING
        if name == "txn.hour":
            return ts_of(ev["ts"]).hour if typ in MONEY_OUT else MISSING
        if name == "txn.geo_is_home":
            if typ not in MONEY_OUT or get_path(ev, "geo") is MISSING:
                return MISSING
            return ev["geo"] == get_path(ev, "customer.home_geo")
        if name == "txn.amount_pct_of_monthly_avg":
            if typ not in MONEY_OUT:
                return MISSING
            return ev["amount"] * 100 // max(1, ev["customer"]["avg_monthly_out"])
        if typ != "TRANSFER":
            return MISSING
        fs = get_path(ev, "counterparty.first_seen")
        if name == "counterparty.is_new":
            return fs is MISSING
        if name == "counterparty.first_seen_days":
            if fs is MISSING:
                return MISSING
            return (ts_of(ev["ts"]).date() - date.fromisoformat(fs)).days
        if name == "counterparty.confirmed_fraud":
            return tkey(payee_key(ev)) in self.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            p, c = payee_key(ev), cust_key(ev)
            cands = [h for h in self.history if h["type"] == "BENEFICIARY_ADD" and same(cust_key(h), c)
                     and same(get_path(h, "beneficiary.account_id"), p)]
            if not cands:
                return MISSING
            return int((ts_of(ev["ts"]) - ts_of(cands[-1]["ts"])).total_seconds() // 60)
        raise KeyError(name)

    def fact(self, name, ev, cache):
        if name in cache:
            return cache[name]
        if name.startswith("event."):
            v = get_path(ev, name[6:])
        elif name in BUILTINS:
            v = self.builtin(name, ev)
        elif name in FEATURES:
            v = compute_feature(name, ev, self.history)
        else:
            v = MISSING
        cache[name] = v
        return v

    def evalc(self, cond, ev, cache):
        if "all" in cond:
            return all([self.evalc(c, ev, cache) for c in cond["all"]])
        if "any" in cond:
            return any([self.evalc(c, ev, cache) for c in cond["any"]])
        if "not" in cond:
            return not self.evalc(cond["not"], ev, cache)
        return leaf(self.fact(cond["fact"], ev, cache), cond["op"], cond.get("value"))

    def handle(self, ev):
        typ = ev["type"]
        resp = self._handle(ev)
        self.history.append(ev)
        self.events[ev["seq"]] = ev
        self.stored[ev["seq"]] = resp
        return resp

    def _handle(self, ev):
        typ = ev["type"]
        if typ == "RULES_UPDATE":
            self.ruleset = ev["rules"]
            return ACK()
        if typ == "ANALYST_VERDICT":
            self.verdict(ev)
            return ACK()
        if typ not in MONEY_OUT and typ not in MONEY_IN:
            return ACK()
        acct, amt = ev["account_id"], ev["amount"]
        if typ in MONEY_IN:
            self.bal[acct] += amt
            return R("APPROVE", ["NONE"], [], [], self.bal[acct])
        if acct in self.frozen:
            return R("DECLINE", ["ACCOUNT_FROZEN"], [], [], self.bal[acct])
        if self.bal[acct] < amt:
            return R("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], self.bal[acct])
        # rule engine
        rs = self.ruleset
        rules = sorted([r for r in rs["rules"] if r["enabled"]], key=lambda r: (r["priority"], r["id"]))
        cache = {}
        read = []
        for r in rules:
            facts_read(self.compiled[r["text"]]["when"], read)
        facts = {}
        for n in read:
            if n in KNOWN:
                v = self.fact(n, ev, cache)
                facts[n] = None if v is MISSING else v
        matched = []
        for r in rules:
            c = self.compiled[r["text"]]
            if self.evalc(c["when"], ev, cache):
                matched.append((r, c))
                if c["stop"]:
                    break
        if matched:
            dec = max((c["then"]["decision"] for _, c in matched), key=lambda d: SEV[d])
            reasons = []
            for _, c in matched:
                rr = c["then"]["reason"]
                if rr != "NONE" and rr not in reasons:
                    reasons.append(rr)
            reasons = reasons or ["NONE"]
        else:
            dec = rs["default"]["decision"]
            reasons = [rs["default"]["reason"]]
        mids = [r["id"] for r, _ in matched]
        hour = ts_of(ev["ts"]).strftime("%Y-%m-%dT%H")
        if dec == "HOLD":
            if self.hour_used.get(hour, 0) >= self.cap:
                dec, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.hour_used[hour] = self.hour_used.get(hour, 0) + 1
        actions = []
        if dec == "DECLINE" and any(c["then"]["decision"] == "DECLINE" and c["then"].get("freeze") for _, c in matched):
            actions = [{"type": "FREEZE", "account_id": acct}]
            self.frozen.add(acct)
        internal_rcv = ev["counterparty"]["account_id"] if typ == "TRANSFER" and ev.get("rail") == "INTERNAL" else None
        if dec == "APPROVE":
            self.bal[acct] -= amt
            if internal_rcv is not None and internal_rcv in self.bal:
                self.bal[internal_rcv] += amt
        elif dec == "HOLD":
            self.bal[acct] -= amt
            self.holds_open[ev["seq"]] = (acct, amt, internal_rcv)
        out = R(dec, reasons, mids, actions, self.bal[acct])
        out["facts"] = facts
        return out

    def verdict(self, ev):
        ref = ev["ref_seq"]
        if ref in self.holds_open:
            acct, amt, rcv = self.holds_open.pop(ref)
            if ev["verdict"] == "FRAUD":
                self.bal[acct] += amt
            else:
                if rcv is not None and rcv in self.bal:
                    self.bal[rcv] += amt
        if ev["verdict"] == "FRAUD":
            tgt = self.events.get(ref)
            if tgt is not None and tgt["type"] == "TRANSFER":
                p = payee_key(tgt)
                if p is not MISSING:
                    self.fraud_payees.add(tkey(p))


def ACK():
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def R(d, rc, m, a, b):
    return {"decision": d, "reason_codes": rc, "matched_rules": m, "actions": a, "balance_after": b}


def run_night(events, compiled):
    n = Night(events[0], compiled)
    out = [ACK()]
    for e in events[1:]:
        out.append(n.handle(e))
    return out
