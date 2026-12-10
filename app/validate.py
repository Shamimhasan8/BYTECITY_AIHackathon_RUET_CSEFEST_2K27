"""Request validation (Problem Statement §7, §8.4). Returns an error code or None."""
import re
from datetime import date, datetime

from .keywords import EVENT_TYPES, MONEY

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}


class Invalid(Exception):
    def __init__(self, code):
        self.code = code


def is_int(x):
    return type(x) is int


def _ts_ok(v):
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        datetime.fromisoformat(v)
        return True
    except ValueError:
        return False


def _date_ok(v):
    if not isinstance(v, str) or not DATE_RE.match(v):
        return False
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


# checker kinds
def STR(v): return isinstance(v, str)
def INT(v): return is_int(v)
def NNINT(v): return is_int(v) and v >= 0
def POSINT(v): return is_int(v) and v > 0
def BOOL(v): return isinstance(v, bool)
def TS(v): return _ts_ok(v)
def enum(s): return lambda v: isinstance(v, str) and v in s
def OBJ(v): return isinstance(v, dict)
def ARR(v): return isinstance(v, list)


def need(obj, field, check, nullable=False):
    if field not in obj or (obj[field] is None and not nullable):
        raise Invalid("MISSING_FIELD")
    if obj[field] is None:
        return
    if not check(obj[field]):
        raise Invalid("INVALID_FIELD")


CUSTOMER = [("id", STR), ("segment", enum(SEGMENTS)), ("age_band", enum(AGE_BANDS)),
            ("account_age_days", NNINT), ("last_active_days", NNINT),
            ("avg_monthly_out", NNINT), ("home_geo", STR)]


def check_block(ev, name, fields):
    need(ev, name, OBJ)
    for f, c in fields:
        need(ev[name], f, c)


def check_customer(ev):
    check_block(ev, "customer", CUSTOMER)


def check_memo(ev):
    if "memo" in ev and ev["memo"] is not None and not isinstance(ev["memo"], str):
        raise Invalid("INVALID_FIELD")


MAX_SEQ = 10_000_000
MAX_RULES = 200
MAX_RULE_TEXT = 5000
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}


def check_rules(rs):
    if not isinstance(rs, dict):
        raise Invalid("INVALID_FIELD")
    need(rs, "rules", ARR)
    need(rs, "default", OBJ)
    need(rs["default"], "decision", lambda v: v in DECISIONS)
    need(rs["default"], "reason", lambda v: v in REASONS)
    if len(rs["rules"]) > MAX_RULES:
        raise Invalid("INVALID_FIELD")
    for r in rs["rules"]:
        if not isinstance(r, dict):
            raise Invalid("INVALID_FIELD")
        need(r, "id", STR)
        need(r, "priority", INT)
        need(r, "enabled", BOOL)
        need(r, "text", lambda v: isinstance(v, str) and len(v) <= MAX_RULE_TEXT)


def money_common(ev):
    check_customer(ev)
    need(ev, "account_id", STR)
    need(ev, "amount", POSINT)


def v_transfer(ev):
    money_common(ev)
    need(ev, "rail", enum(RAILS))
    need(ev, "device_id", STR)
    need(ev, "geo", STR)
    need(ev, "counterparty", OBJ)
    cp = ev["counterparty"]
    for f in ("account_id", "bank", "name"):
        need(cp, f, STR)
    if "first_seen" not in cp:
        raise Invalid("MISSING_FIELD")
    if cp["first_seen"] is not None and not _date_ok(cp["first_seen"]):
        raise Invalid("INVALID_FIELD")
    check_memo(ev)


def v_config(ev):
    need(ev, "config", OBJ)
    c = ev["config"]
    need(c, "night_start", TS)
    need(c, "night_end", TS)
    need(c, "hold_capacity_per_hour", NNINT)
    need(c, "gap_timeout_ms", NNINT)
    need(c, "accounts", lambda v: ARR(v) and len(v) <= 10000)
    for a in c["accounts"]:
        if not isinstance(a, dict):
            raise Invalid("INVALID_FIELD")
        need(a, "account_id", STR)
        need(a, "customer_id", STR)
        need(a, "balance", INT)
    need(c, "rules", OBJ)
    check_rules(c["rules"])


TYPE_CHECKS = {
    "ANALYST_VERDICT": lambda ev: (need(ev, "ref_seq", POSINT), need(ev, "verdict", enum(VERDICTS))),
    "BENEFICIARY_ADD": lambda ev: (check_customer(ev),
                                   check_block(ev, "beneficiary", [("account_id", STR), ("bank", STR), ("name", STR)])),
    "BILL_PAY": lambda ev: (money_common(ev), need(ev, "biller_category", STR)),
    "CARD_TXN": lambda ev: (money_common(ev), need(ev, "card_id", STR),
                            check_block(ev, "merchant", [("id", STR), ("category", STR), ("country", STR)]),
                            need(ev, "entry_mode", enum(ENTRY))),
    "DEVICE_CHANGE": lambda ev: (check_customer(ev), need(ev, "old_device_id", STR), need(ev, "new_device_id", STR)),
    "LOGIN": lambda ev: (check_customer(ev), need(ev, "device_id", STR), need(ev, "geo", STR), need(ev, "success", BOOL)),
    "MFS_CASHOUT": lambda ev: (money_common(ev), need(ev, "agent_id", STR), need(ev, "geo", STR), check_memo(ev)),
    "PASSWORD_RESET": lambda ev: (check_customer(ev), need(ev, "device_id", STR), need(ev, "method", STR)),
    "REMITTANCE_IN": lambda ev: (money_common(ev), need(ev, "source_country", STR)),
    "RULES_UPDATE": lambda ev: (need(ev, "rules", OBJ), check_rules(ev["rules"])),
    "SALARY_CREDIT": lambda ev: (money_common(ev), need(ev, "source", STR)),
    "SESSION_END": lambda ev: None,
    "SESSION_START": v_config,
    "SIM_SWAP": check_customer,
    "TRANSFER": v_transfer,
}


def validate_envelope(ev):
    """Envelope + type. Raises Invalid."""
    need(ev, "session_id", STR)
    need(ev, "seq", lambda v: POSINT(v) and v <= MAX_SEQ)
    need(ev, "type", STR)
    if ev["type"] not in EVENT_TYPES:
        raise Invalid("UNKNOWN_TYPE")
    need(ev, "ts", TS)
    need(ev, "received_at", TS)
    if datetime.fromisoformat(ev["received_at"]) < datetime.fromisoformat(ev["ts"]):
        raise Invalid("INVALID_FIELD")  # §7.2: received_at is never earlier than ts


def validate_body(ev, accounts):
    """Type-specific fields, then accounts. `accounts` is None for SESSION_START."""
    TYPE_CHECKS[ev["type"]](ev)
    if accounts is not None and ev["type"] in MONEY:
        if ev["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and ev["counterparty"]["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
