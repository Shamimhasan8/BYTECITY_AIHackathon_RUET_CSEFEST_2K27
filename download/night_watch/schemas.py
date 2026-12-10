"""Strict request validation (Problem Statement §7, error codes §8.4).

Validation is pure: it only raises ApiError, never mutates state. Invalid
events must not mutate state, enter history, occupy an idempotency entry or
consume a sequence number, so validation runs before any coordination.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Iterable

from .errors import (
    ApiError, invalid_field, missing_field, unknown_account, unknown_type,
)

# ---------------------------------------------------------------------------
# Primitive checks (JSON types are strict; booleans are not numbers).
# ---------------------------------------------------------------------------

def _is_str(v: Any) -> bool:
    return isinstance(v, str)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_bool(v: Any) -> bool:
    return isinstance(v, bool)


def _parse_ts(value: str) -> datetime | None:
    """Parse an exact 'YYYY-MM-DDTHH:MM:SS+06:00' timestamp."""
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S+06:00")
    except (ValueError, TypeError):
        return None


def _valid_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Block validators. Each returns a checker or validates in place.
# ---------------------------------------------------------------------------

def _check_customer(ev: dict) -> None:
    customer = ev.get("customer")
    if customer is None or "customer" not in ev:
        raise missing_field("customer")
    if not isinstance(customer, dict):
        raise invalid_field()
    specs: list[tuple[str, Callable[[Any], bool]]] = [
        ("id", _is_str), ("home_geo", _is_str),
    ]
    for name, ok in specs:
        if name not in customer or customer[name] is None:
            raise missing_field(name)
        if not ok(customer[name]):
            raise invalid_field()
    enums = {
        "segment": {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY",
                    "EXPAT_FAMILY", "GENERAL"},
        "age_band": {"18-25", "26-35", "36-45", "46-59", "60+"},
    }
    for name, allowed in enums.items():
        if name not in customer or customer[name] is None:
            raise missing_field(name)
        if not _is_str(customer[name]) or customer[name] not in allowed:
            raise invalid_field()
    ints = ("account_age_days", "last_active_days", "avg_monthly_out")
    for name in ints:
        if name not in customer or customer[name] is None:
            raise missing_field(name)
        if not _is_int(customer[name]):
            raise invalid_field()


def _check_counterparty(ev: dict) -> None:
    cp = ev.get("counterparty")
    if cp is None or "counterparty" not in ev:
        raise missing_field("counterparty")
    if not isinstance(cp, dict):
        raise invalid_field()
    for name in ("account_id", "bank", "name"):
        if name not in cp or cp[name] is None:
            raise missing_field(name)
        if not _is_str(cp[name]):
            raise invalid_field()
    # first_seen: the key itself is required; null means never paid.
    if "first_seen" not in cp:
        raise missing_field("first_seen")
    fs = cp["first_seen"]
    if fs is not None and not (_is_str(fs) and _valid_date(fs)):
        raise invalid_field()


def _check_beneficiary(ev: dict) -> None:
    b = ev.get("beneficiary")
    if b is None or "beneficiary" not in ev:
        raise missing_field("beneficiary")
    if not isinstance(b, dict):
        raise invalid_field()
    for name in ("account_id", "bank", "name"):
        if name not in b or b[name] is None:
            raise missing_field(name)
        if not _is_str(b[name]):
            raise invalid_field()


def _check_merchant(ev: dict) -> None:
    m = ev.get("merchant")
    if m is None or "merchant" not in ev:
        raise missing_field("merchant")
    if not isinstance(m, dict):
        raise invalid_field()
    for name in ("id", "category", "country"):
        if name not in m or m[name] is None:
            raise missing_field(name)
        if not _is_str(m[name]):
            raise invalid_field()


def _check_amount(ev: dict) -> None:
    if "amount" not in ev or ev["amount"] is None:
        raise missing_field("amount")
    if not _is_int(ev["amount"]) or ev["amount"] <= 0:
        raise invalid_field()


def _check_str(field: str) -> Callable[[dict], None]:
    def check(ev: dict) -> None:
        if field not in ev or ev[field] is None:
            raise missing_field(field)
        if not _is_str(ev[field]):
            raise invalid_field()
    return check


def _check_enum(field: str, allowed: Iterable[str]) -> Callable[[dict], None]:
    allowed = frozenset(allowed)

    def check(ev: dict) -> None:
        if field not in ev or ev[field] is None:
            raise missing_field(field)
        if not _is_str(ev[field]) or ev[field] not in allowed:
            raise invalid_field()
    return check


def _check_memo_optional(ev: dict) -> None:
    """memo may be absent or null; if present it must be a string."""
    if "memo" in ev and ev["memo"] is not None and not _is_str(ev["memo"]):
        raise invalid_field()


def _check_money(ev: dict, account_ids: frozenset[str] | None) -> None:
    """Common money-event checks: account_id string + membership."""
    acct = ev.get("account_id")
    if acct is None or "account_id" not in ev:
        raise missing_field("account_id")
    if not _is_str(acct):
        raise invalid_field()
    if account_ids is not None and acct not in account_ids:
        raise unknown_account()
    _check_amount(ev)


# ---------------------------------------------------------------------------
# Per-type validators.
# ---------------------------------------------------------------------------

def _v_login(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_str("device_id")(ev)
    _check_str("geo")(ev)
    if "success" not in ev or ev["success"] is None:
        raise missing_field("success")
    if not _is_bool(ev["success"]):
        raise invalid_field()


def _v_transfer(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_money(ev, accounts)
    _check_enum("rail", {"NPSB", "BEFTN", "RTGS", "INTERNAL"})(ev)
    _check_str("device_id")(ev)
    _check_str("geo")(ev)
    _check_counterparty(ev)
    _check_memo_optional(ev)
    if ev["rail"] == "INTERNAL" and accounts is not None:
        cp_id = ev["counterparty"]["account_id"]
        if cp_id not in accounts:
            raise unknown_account()


def _v_card_txn(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_money(ev, accounts)
    _check_str("card_id")(ev)
    _check_merchant(ev)
    _check_enum("entry_mode", {"ONLINE", "POS"})(ev)


def _v_bill_pay(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_money(ev, accounts)
    _check_str("biller_category")(ev)


def _v_mfs_cashout(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_money(ev, accounts)
    _check_str("agent_id")(ev)
    _check_str("geo")(ev)
    _check_memo_optional(ev)


def _v_salary(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_money(ev, accounts)
    _check_str("source")(ev)


def _v_remittance(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_money(ev, accounts)
    _check_str("source_country")(ev)


def _v_device_change(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_str("old_device_id")(ev)
    _check_str("new_device_id")(ev)


def _v_password_reset(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_str("device_id")(ev)
    _check_str("method")(ev)


def _v_sim_swap(ev: dict, accounts) -> None:
    _check_customer(ev)


def _v_beneficiary_add(ev: dict, accounts) -> None:
    _check_customer(ev)
    _check_beneficiary(ev)


def _v_analyst_verdict(ev: dict, accounts) -> None:
    if "ref_seq" not in ev or ev["ref_seq"] is None:
        raise missing_field("ref_seq")
    if not _is_int(ev["ref_seq"]) or ev["ref_seq"] < 1:
        raise invalid_field()
    _check_enum("verdict", {"FRAUD", "LEGIT"})(ev)


def _v_session_end(ev: dict, accounts) -> None:
    return None


def _v_rules_update(ev: dict, accounts) -> None:
    from .rules import validate_ruleset_shape
    rules = ev.get("rules")
    if rules is None or "rules" not in ev:
        raise missing_field("rules")
    if not isinstance(rules, dict):
        raise invalid_field()
    validate_ruleset_shape(rules)


def _v_session_start(ev: dict, accounts) -> None:
    config = ev.get("config")
    if config is None or "config" not in ev:
        raise missing_field("config")
    if not isinstance(config, dict):
        raise invalid_field()
    for name in ("night_start", "night_end"):
        if name not in config or config[name] is None:
            raise missing_field(name)
        if not _is_str(config[name]) or _parse_ts(config[name]) is None:
            raise invalid_field()
    for name in ("hold_capacity_per_hour", "gap_timeout_ms"):
        if name not in config or config[name] is None:
            raise missing_field(name)
        if not _is_int(config[name]) or config[name] < 0:
            raise invalid_field()
    accts = config.get("accounts")
    if accts is None or "accounts" not in config:
        raise missing_field("accounts")
    if not isinstance(accts, list):
        raise invalid_field()
    for a in accts:
        if not isinstance(a, dict):
            raise invalid_field()
        for name in ("account_id", "customer_id"):
            if name not in a or a[name] is None:
                raise missing_field(name)
            if not _is_str(a[name]):
                raise invalid_field()
        if "balance" not in a or a["balance"] is None:
            raise missing_field("balance")
        if not _is_int(a["balance"]) or a["balance"] < 0:
            raise invalid_field()
    rules = config.get("rules")
    if rules is None or "rules" not in config:
        raise missing_field("rules")
    if not isinstance(rules, dict):
        raise invalid_field()
    from .rules import validate_ruleset_shape
    validate_ruleset_shape(rules)


TYPE_VALIDATORS = {
    "LOGIN": _v_login,
    "TRANSFER": _v_transfer,
    "CARD_TXN": _v_card_txn,
    "BILL_PAY": _v_bill_pay,
    "MFS_CASHOUT": _v_mfs_cashout,
    "SALARY_CREDIT": _v_salary,
    "REMITTANCE_IN": _v_remittance,
    "DEVICE_CHANGE": _v_device_change,
    "PASSWORD_RESET": _v_password_reset,
    "SIM_SWAP": _v_sim_swap,
    "BENEFICIARY_ADD": _v_beneficiary_add,
    "ANALYST_VERDICT": _v_analyst_verdict,
    "SESSION_END": _v_session_end,
    "RULES_UPDATE": _v_rules_update,
    "SESSION_START": _v_session_start,
}

EVENT_TYPES = frozenset(TYPE_VALIDATORS)


# ---------------------------------------------------------------------------
# Entry point.
# ---------------------------------------------------------------------------

def validate_envelope(ev: dict) -> None:
    """Validate the shared envelope (Problem Statement §7.2)."""
    if not isinstance(ev, dict):
        raise ApiError(400, "MALFORMED_JSON")
    if "session_id" not in ev or ev["session_id"] is None:
        raise missing_field("session_id")
    if not _is_str(ev["session_id"]):
        raise invalid_field()
    if "seq" not in ev or ev["seq"] is None:
        raise missing_field("seq")
    if not _is_int(ev["seq"]) or ev["seq"] < 1:
        raise invalid_field()
    if "type" not in ev or ev["type"] is None:
        raise missing_field("type")
    if not _is_str(ev["type"]):
        raise invalid_field()
    if ev["type"] not in EVENT_TYPES:
        raise unknown_type()
    ts = ev.get("ts")
    if "ts" not in ev or ts is None:
        raise missing_field("ts")
    if not _is_str(ts) or _parse_ts(ts) is None:
        raise invalid_field()
    ra = ev.get("received_at")
    if "received_at" not in ev or ra is None:
        raise missing_field("received_at")
    if not _is_str(ra) or _parse_ts(ra) is None:
        raise invalid_field()
    # received_at is never earlier than ts (§7.2); earlier is impossible.
    if _parse_ts(ra) < _parse_ts(ts):
        raise invalid_field()


def validate_event(ev: dict, account_ids: frozenset[str] | None) -> None:
    """Envelope + type-specific validation. account_ids is None for
    SESSION_START (its own config defines the accounts)."""
    validate_envelope(ev)
    TYPE_VALIDATORS[ev["type"]](ev, account_ids)
