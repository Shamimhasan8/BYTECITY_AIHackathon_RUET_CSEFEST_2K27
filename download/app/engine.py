"""Rule evaluation: fact lookup, built-in facts, features and operators (Rule Language §1.3-1.6)."""
import os
import unicodedata
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone

from .keywords import BUILTIN_FACTS, FEATURES, MONEY_OUT

DHAKA = timezone(timedelta(hours=6))
MISSING = object()


@lru_cache(maxsize=200_000)
def parse_ts(s):
    return datetime.fromisoformat(s).astimezone(DHAKA)


def get_path(obj, path):
    """Dotted path lookup. Returns MISSING if absent or null."""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def _jtype(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        return "str"
    if v is None:
        return "null"
    if isinstance(v, list):
        return "list"
    return "obj"


def _same(a, b):
    return _jtype(a) == _jtype(b) and a == b


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def apply_op(op, fact, value):
    if op == "is_missing":
        return fact is MISSING
    if fact is MISSING:
        return False
    t = _jtype(fact)
    if op in ("eq", "neq"):
        if _jtype(value) != t or t in ("list", "obj", "null"):
            return False
        return (fact == value) if op == "eq" else (fact != value)
    if op in ("gt", "gte", "lt", "lte"):
        if t != "num" or _jtype(value) != "num":
            return False
        return {"gt": fact > value, "gte": fact >= value,
                "lt": fact < value, "lte": fact <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list) or t in ("list", "obj"):
            return False
        hit = any(_same(fact, v) for v in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if t != "str" or not isinstance(value, list):
            return False
        f = _norm(fact)
        return any(isinstance(v, str) and _norm(v) in f for v in value)
    return False


class FactContext:
    """Computes facts for one money-out event against the night's history."""

    def __init__(self, session, event):
        self.s = session
        self.ev = event
        self.t = parse_ts(event["ts"])
        self.cache = {}

    def get(self, name):
        if name in self.cache:
            return self.cache[name]
        if name.startswith("event."):
            # Schema-aware access (Rule Language §1.4): a fact that does not
            # apply to this event type is MISSING, even if a stray property
            # of that name is present in the payload (e.g. merchant.category
            # on a TRANSFER). Unlisted payload properties never affect
            # official facts.
            if not self._applies(name[6:]):
                v = MISSING
            else:
                v = get_path(self.ev, name[6:])
        elif name in BUILTIN_FACTS:
            v = self._builtin(name)
        elif name in FEATURES:
            v = self._feature(name)
        else:
            v = MISSING
        self.cache[name] = v
        return v

    # ---- event-field applicability (official keyword table, §2)
    _ANY_TYPE = None  # applies to every event type

    FIELD_TYPES = {
        # "The event type" and customer block: any type
        "type": _ANY_TYPE, "customer": _ANY_TYPE,
        # money events (both directions)
        "amount": ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY",
                   "SALARY_CREDIT", "REMITTANCE_IN"),
        "account_id": ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY",
                       "SALARY_CREDIT", "REMITTANCE_IN"),
        # transfer, MFS cash-out, login
        "geo": ("TRANSFER", "MFS_CASHOUT", "LOGIN"),
        # transfer, login, password reset
        "device_id": ("TRANSFER", "LOGIN", "PASSWORD_RESET"),
        "rail": ("TRANSFER",),
        "memo": ("TRANSFER", "MFS_CASHOUT"),
        "counterparty": ("TRANSFER",),
        "agent_id": ("MFS_CASHOUT",),
        "card_id": ("CARD_TXN",),
        "merchant": ("CARD_TXN",),
        "entry_mode": ("CARD_TXN",),
        "biller_category": ("BILL_PAY",),
        "source": ("SALARY_CREDIT",),
        "source_country": ("REMITTANCE_IN",),
        "success": ("LOGIN",),
        "old_device_id": ("DEVICE_CHANGE",),
        "new_device_id": ("DEVICE_CHANGE",),
        "method": ("PASSWORD_RESET",),
        "beneficiary": ("BENEFICIARY_ADD",),
        "ref_seq": ("ANALYST_VERDICT",),
        "verdict": ("ANALYST_VERDICT",),
        "customer.id": _ANY_TYPE,
        "customer.segment": _ANY_TYPE, "customer.age_band": _ANY_TYPE,
        "customer.account_age_days": _ANY_TYPE,
        "customer.last_active_days": _ANY_TYPE,
        "customer.avg_monthly_out": _ANY_TYPE,
        "customer.home_geo": _ANY_TYPE,
    }

    def _applies(self, leaf):
        """leaf: dotted path relative to the event, e.g. 'merchant.category'."""
        top = leaf.split(".")[0]
        allowed = self.FIELD_TYPES.get(top)
        if allowed is self._ANY_TYPE:
            return True
        if allowed is None:
            # not in the official table (e.g. 'sim' on SIM_SWAP): the
            # keyword table does not define it, so it stays missing.
            return False
        return self.ev["type"] in allowed

    # ---- built-ins
    def _builtin(self, name):
        ev, typ = self.ev, self.ev["type"]
        if name == "account.balance":
            return self.s.balance.get(ev["account_id"], MISSING) if typ in MONEY_OUT else MISSING
        if name == "txn.hour":
            return self.t.hour if typ in MONEY_OUT else MISSING
        if name == "txn.geo_is_home":
            if typ not in MONEY_OUT or ev.get("geo") is None:
                return MISSING
            return ev["geo"] == ev["customer"]["home_geo"]
        if name == "txn.amount_pct_of_monthly_avg":
            if typ not in MONEY_OUT:
                return MISSING
            return (ev["amount"] * 100) // max(1, ev["customer"]["avg_monthly_out"])
        if typ != "TRANSFER":
            return MISSING
        cp = ev["counterparty"]
        if name == "counterparty.is_new":
            return cp.get("first_seen") is None
        if name == "counterparty.first_seen_days":
            fs = cp.get("first_seen")
            if fs is None:
                return MISSING
            return (self.t.date() - date.fromisoformat(fs)).days
        if name == "counterparty.confirmed_fraud":
            return cp["account_id"] in self.s.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            cid = ev["customer"]["id"]
            for h in reversed(self.s.history):
                if (h["type"] == "BENEFICIARY_ADD" and h["customer"]["id"] == cid
                        and get_path(h, "beneficiary.account_id") == cp["account_id"]):
                    return self._mins(h)
            return MISSING
        return MISSING

    def _mins(self, h):
        return int((self.t - parse_ts(h["ts"])).total_seconds() // 60)

    # ---- features
    def _feature(self, name):
        spec = FEATURES[name]
        keyv = get_path(self.ev, spec["key"])
        if keyv is MISSING:
            return MISSING
        lo = self.t - timedelta(minutes=spec["window"]) if spec["window"] is not None else None

        def qualifies(e):
            if e["type"] not in spec["types"]:
                return False
            k = get_path(e, spec["key"])
            if k is MISSING or not _same(k, keyv):
                return False
            if lo is not None and parse_ts(e["ts"]) < lo:
                return False
            if spec["filter"] and not spec["filter"](e):
                return False
            return True

        agg = spec["agg"]
        if agg in ("last", "since"):
            for h in reversed(self.s.history):
                if qualifies(h):
                    if agg == "since":
                        return self._mins(h)
                    v = get_path(h, spec["field"])
                    return v
            return MISSING

        items = [h for h in self.s.history if qualifies(h)]
        if spec["inc"] and qualifies(self.ev):
            items.append(self.ev)
        if agg == "count":
            return len(items)
        if agg == "distinct":
            seen = set()
            for h in items:
                v = get_path(h, spec["field"])
                if v is not MISSING:
                    seen.add((_jtype(v), v))
            return len(seen)
        vals = [get_path(h, spec["field"]) for h in items]
        vals = [v for v in vals if v is not MISSING and _jtype(v) == "num"]
        if agg == "sum":
            return sum(vals)
        if agg == "max":
            return max(vals) if vals else MISSING
        return MISSING


def eval_cond(cond, ctx):
    if "all" in cond:
        return all(eval_cond(c, ctx) for c in cond["all"])
    if "any" in cond:
        return any(eval_cond(c, ctx) for c in cond["any"])
    if "not" in cond:
        return not eval_cond(cond["not"], ctx)
    return apply_op(cond.get("op"), ctx.get(cond.get("fact", "")), cond.get("value"))


def cond_facts(cond, out):
    if "all" in cond or "any" in cond:
        for c in cond.get("all", cond.get("any", [])):
            cond_facts(c, out)
    elif "not" in cond:
        cond_facts(cond["not"], out)
    elif "fact" in cond:
        if cond["fact"] not in out:
            out.append(cond["fact"])
    return out


SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def run_rules(ruleset, ctx):
    """Evaluate live ruleset. Returns (decision, reasons, matched_ids, freeze, facts)."""
    rules = ruleset["compiled"] if ruleset else []
    default = (ruleset or {}).get("default") or {"decision": "APPROVE", "reason": "NONE"}
    matched = []
    for r in rules:
        if not r["enabled"]:
            continue
        if eval_cond(r["when"], ctx):
            matched.append(r)
            if r["stop"]:
                break
    # facts: every built-in/feature read by an enabled rule (never event.*)
    names = []
    for r in rules:
        if r["enabled"]:
            cond_facts(r["when"], names)
    facts = {}
    from .keywords import KNOWN_FACTS
    for n in names:
        if n in KNOWN_FACTS:
            v = ctx.get(n)
            facts[n] = None if v is MISSING else v
    decision, reasons, freeze = combine(matched, default)
    return decision, reasons, [r["id"] for r in matched], freeze, facts


def combine(matched, default):
    """How several matched rules become one answer.

    ASSUMPTION (spec is silent): the most severe decision wins
    (DECLINE > HOLD > APPROVE); reason_codes are the distinct non-NONE reasons of
    the matched rules in evaluation order ("NONE" if there are none).
    freeze: any matched DECLINE rule with freeze (applied only if final is DECLINE).
    """
    if not matched:
        return default["decision"], [default.get("reason") or "NONE"], False
    freeze = any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    if os.environ.get("MULTI_MATCH", "severity") == "first":
        # alternative reading: the first matched rule (evaluation order) decides
        first = matched[0]["then"]
        return first["decision"], [first.get("reason") or "NONE"], freeze
    decision = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY[d])
    reasons = []
    for r in matched:
        rc = r["then"].get("reason", "NONE")
        if rc != "NONE" and rc not in reasons:
            reasons.append(rc)
    freeze = any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    return decision, reasons or ["NONE"], freeze
