"""Keyword table (Rule Language §2): event types, built-in facts and features.

Every feature is described as data so the engine computes them generically.
"""

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT
OUT4 = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}

EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE",
    "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE",
    "SALARY_CREDIT", "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}

BUILTIN_FACTS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

# Event-field keywords defined in the table (any event.<path> is readable anyway).
EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band", "event.customer.account_age_days",
    "event.customer.last_active_days", "event.customer.avg_monthly_out",
    "event.customer.home_geo", "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
}


def _f(types, key, agg, window=None, inc=False, flt=None, empty=0, field=None):
    return {"types": set(types), "key": key, "agg": agg, "window": window,
            "inc": inc, "filter": flt, "empty": empty, "field": field}


_fail = lambda e: e.get("success") is False  # noqa: E731
_ok = lambda e: e.get("success") is True  # noqa: E731

FEATURES = {
    "f.agents_90m": _f({"MFS_CASHOUT"}, "account_id", "distinct", 90, True, field="agent_id"),
    "f.bills_20m": _f({"BILL_PAY"}, "account_id", "count", 20),
    "f.card_30m": _f({"CARD_TXN"}, "card_id", "count", 30),
    "f.card_cnt_5m": _f({"CARD_TXN"}, "card_id", "count", 5),
    "f.card_count_10m": _f({"CARD_TXN"}, "card_id", "count", 10),
    "f.card_max_120m": _f({"CARD_TXN"}, "card_id", "max", 120, True, empty=None, field="amount"),
    "f.card_max_30m": _f({"CARD_TXN"}, "card_id", "max", 30, empty=None, field="amount"),
    "f.card_txn_15m": _f({"CARD_TXN"}, "card_id", "count", 15),
    "f.cash_count_60m": _f({"MFS_CASHOUT"}, "customer.id", "count", 60),
    "f.cash_max_45m": _f({"MFS_CASHOUT"}, "account_id", "max", 45, empty=None, field="amount"),
    "f.cashouts_10m": _f({"MFS_CASHOUT"}, "account_id", "count", 10),
    "f.cp_senders_30m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", 30, True, field="account_id"),
    "f.cust_amt_60m": _f({"TRANSFER", "LOGIN"}, "customer.id", "sum", 60, field="amount"),
    "f.dev_big_60m": _f({"TRANSFER", "MFS_CASHOUT"}, "device_id", "count", 60,
                        flt=lambda e: _isint(e.get("amount")) and e["amount"] >= 10000),
    "f.dev_fail_30m": _f({"LOGIN"}, "device_id", "count", 30, flt=_fail),
    "f.dev_people_60m": _f({"LOGIN", "TRANSFER"}, "device_id", "distinct", 60, field="customer.id"),
    "f.devices_60m": _f({"LOGIN"}, "customer.id", "distinct", 60, field="device_id"),
    "f.failed_25m": _f({"LOGIN"}, "customer.id", "count", 25, flt=_fail),
    "f.last_memo": _f({"TRANSFER"}, "account_id", "last", empty=None, field="memo"),
    "f.last_out_memo": _f({"TRANSFER", "MFS_CASHOUT"}, "account_id", "last", empty=None, field="memo"),
    "f.last_reset_method": _f({"PASSWORD_RESET"}, "customer.id", "last", empty=None, field="method"),
    "f.mins_since_device_change": _f({"DEVICE_CHANGE"}, "customer.id", "since", empty=None),
    "f.mins_since_fail": _f({"LOGIN"}, "customer.id", "since", flt=_fail, empty=None),
    "f.mins_since_login": _f({"LOGIN"}, "customer.id", "since", flt=_ok, empty=None),
    "f.mins_since_out": _f(OUT4, "account_id", "since", empty=None),
    "f.mins_since_reset": _f({"PASSWORD_RESET"}, "customer.id", "since", empty=None),
    "f.mins_since_sim_swap": _f({"SIM_SWAP"}, "customer.id", "since", empty=None),
    "f.new_device": _f({"DEVICE_CHANGE"}, "customer.id", "last", empty=None, field="new_device_id"),
    "f.out_cnt_60m": _f(OUT4, "account_id", "count", 60),
    "f.out_new_sum_90m": _f({"TRANSFER"}, "account_id", "sum", 90, field="amount",
                            flt=lambda e: (e.get("counterparty") or {}).get("first_seen") is None),
    "f.out_sum_30m_inc": _f(OUT4, "account_id", "sum", 30, True, field="amount"),
    "f.payers_60m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", 60, field="account_id"),
    "f.senders_15m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", 15, True, field="account_id"),
    "f.senders_to_cp_60m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", 60, True, field="account_id"),
    "f.small_card_10m": _f({"CARD_TXN"}, "card_id", "count", 10,
                           flt=lambda e: _isint(e.get("amount")) and e["amount"] <= 100),
    "f.tr_max_60m": _f({"TRANSFER"}, "account_id", "max", 60, empty=None, field="amount"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = _f({"LOGIN"}, "customer.id", "count", _n, flt=_fail)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = _f(OUT4, "account_id", "count", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = _f(OUT4, "account_id", "sum", _n, field="amount")

KNOWN_FACTS = set(FEATURES) | BUILTIN_FACTS  # graded in `facts`


def _isint(x):
    return type(x) is int


DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
