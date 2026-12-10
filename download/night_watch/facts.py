"""Built-in facts (Rule Language §2) + fact assembly for one event."""
from __future__ import annotations

from datetime import datetime, timedelta

from .features import _get, _sel, FEATURE_INDEX

EVENT_PATHS = frozenset({
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band",
    "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo",
    "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen",
    "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country",
    "event.success", "event.old_device_id", "event.new_device_id",
    "event.method", "event.beneficiary.account_id", "event.beneficiary.bank",
    "event.beneficiary.name", "event.ref_seq", "event.verdict",
})

MONEY_OUT_EVENTS = frozenset({"TRANSFER", "CARD_TXN", "BILL_PAY",
                              "MFS_CASHOUT"})


def compute_builtin_fact(keyword: str, ev: dict, state) -> Any:
    """Compute one built-in fact for the current event. `state` is the
    SessionState. Returns None for missing (absent → null in facts)."""
    t: datetime = ev["__ts"]
    if keyword == "account.balance":
        if ev["type"] not in MONEY_OUT_EVENTS:
            return None
        return state.available_balance(ev["account_id"])
    if keyword == "txn.hour":
        if ev["type"] not in MONEY_OUT_EVENTS:
            return None
        return t.hour
    if keyword == "txn.geo_is_home":
        if ev["type"] not in MONEY_OUT_EVENTS or "geo" not in ev:
            return None
        return ev["geo"] == _get(ev, "customer.home_geo")
    if keyword == "txn.amount_pct_of_monthly_avg":
        if ev["type"] not in MONEY_OUT_EVENTS:
            return None
        avg = _get(ev, "customer.avg_monthly_out")
        if not isinstance(avg, int) or isinstance(avg, bool):
            return None
        return ev["amount"] * 100 // max(1, avg)
    if keyword == "counterparty.is_new":
        if ev["type"] != "TRANSFER":
            return None
        fs = _get(ev, "counterparty.first_seen")
        return fs is None
    if keyword == "counterparty.first_seen_days":
        if ev["type"] != "TRANSFER":
            return None
        fs = _get(ev, "counterparty.first_seen")
        if fs is None:
            return None
        try:
            seen = datetime.strptime(fs, "%Y-%m-%d")
        except (ValueError, TypeError):
            return None
        # Days ago on a calendar in Dhaka: the event date is the calendar
        # date of ts (already Bangladesh time).
        day = t.replace(hour=0, minute=0, second=0, microsecond=0)
        return (day - seen).days
    if keyword == "counterparty.confirmed_fraud":
        if ev["type"] != "TRANSFER":
            return None
        cp_id = _get(ev, "counterparty.account_id")
        return state.is_confirmed_fraud(cp_id)
    if keyword == "counterparty.mins_since_beneficiary_add":
        if ev["type"] != "TRANSFER":
            return None
        cp_id = _get(ev, "counterparty.account_id")
        if cp_id is None:
            return None
        cust = _get(ev, "customer.id")
        last_add = state.last_beneficiary_add(cust, cp_id)
        if last_add is None:
            return None
        delta = (t - last_add).total_seconds() / 60.0
        if delta < 0:
            return None
        return int(delta)
    return None  # unknown keyword — missing


def assemble_facts(ev: dict, state, referenced: set[str]) -> tuple[dict, set]:
    """Compute exactly the referenced facts for the current event.

    Returns (facts, missing_set). The facts dict holds values for every
    referenced keyword; missing_set marks which are missing (None/null).
    Unknown keywords remain missing (null in output) — never computed.
    """
    facts: dict = {}
    missing: set[str] = set()
    for kw in referenced:
        if kw.startswith("event."):
            v = _get(ev, kw[len("event."):])
            facts[kw] = v
            if v is None:
                missing.add(kw)
            continue
        if kw in ("account.balance", "txn.hour", "txn.geo_is_home",
                  "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
                  "counterparty.first_seen_days",
                  "counterparty.confirmed_fraud",
                  "counterparty.mins_since_beneficiary_add"):
            v = compute_builtin_fact(kw, ev, state)
            facts[kw] = v
            if v is None:
                missing.add(kw)
            continue
        feat = FEATURE_INDEX.get(kw)
        if feat is None:
            facts[kw] = None  # unknown keyword → missing
            missing.add(kw)
            continue
        ctx = {"event": ev, "history": state.history}
        v = feat.compute(ctx)
        facts[kw] = v
        if v is None:
            missing.add(kw)
    return facts, missing
