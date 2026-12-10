"""Complete official fact and feature registry (Rule Language §2).

Every built-in fact and every feature of the keyword table, implemented from
its official definition. Features read the session's history: every valid,
non-duplicate event already processed in this night, in seq order, whatever
decision it got (Rule Language §1.6 item 1).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Field extraction helpers on stored history events.
# History events are stored as the exact validated payloads, plus __ts
# (parsed datetime) and __seq injected by the ledger.
# ---------------------------------------------------------------------------

def _get(ev: dict, path: str) -> Any:
    """Nested get; returns None when any segment is absent."""
    cur: Any = ev
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _ts(ev: dict) -> datetime:
    return ev["__ts"]


def _distinct(values: list[Any]) -> int:
    """Distinct values, strict types: 1 and True differ, 'a' and 'a' equal."""
    seen: list[Any] = []
    for v in values:
        for s in seen:
            if type(v) is type(s) and v == s:
                break
        else:
            seen.append(v)
    return len(seen)


class Feature:
    """One feature of the keyword table."""
    __slots__ = ("keyword", "compute", "events", "key", "window_min",
                 "include_current", "agg")

    def __init__(self, keyword: str, compute: Callable, events: tuple[str, ...],
                 key: str, window_min: int | None, include_current: bool,
                 agg: str) -> None:
        self.keyword = keyword
        self.compute = compute
        self.events = events
        self.key = key
        self.window_min = window_min
        self.include_current = include_current
        self.agg = agg


# The current event dict + history list + fact context are passed to compute.
CTX = dict  # {'event', 'history', 'confirmed_fraud', 'beneficiary_adds'}


def _sel(history: list[dict], current: dict, types: tuple[str, ...],
         key_path: str, window_min: int | None, include_current: bool
         ) -> list[dict]:
    """Select history events matching the feature's definition.

    Rule Language §1.6 item 3: a past event counts only if it has the same
    value at the key as the current event; if the current event has no value
    there, the feature is missing (the caller decides).
    """
    cur_key = _get(current, key_path)
    if cur_key is None:
        return []  # caller treats as missing
    out = []
    t_now = _ts(current)
    for ev in history:
        if ev.get("type") not in types:
            continue
        if _get(ev, key_path) != cur_key or _get(ev, key_path) is None:
            continue
        if window_min is not None:
            dt = (t_now - _ts(ev)).total_seconds() / 60.0
            if dt < 0 or dt > window_min:
                continue  # window [t-W, t], both ends included
        out.append(ev)
    if include_current:
        if current.get("type") in types and _get(current, key_path) == cur_key:
            if window_min is not None:
                pass  # current event is at t exactly: inside every window
            out.append(current)
    return out


def _missing(CTXd) -> None:
    raise _Missing()


class _Missing(Exception):
    pass


# ---------------------------------------------------------------------------
# Feature builders (one per concrete keyword in Rule Language §2).
# ---------------------------------------------------------------------------

def _count(keyword: str, types: tuple[str, ...], key: str, window: int,
           include_current: bool, empty_value: Any = 0) -> Feature:
    def compute(ctx: CTX) -> Any:
        ev, hist = ctx["event"], ctx["history"]
        cur_key = _get(ev, key)
        if cur_key is None:
            return None  # missing: current event has no value at the key
        sel = _sel(hist, ev, types, key, window, include_current)
        return len(sel)
    return Feature(keyword, compute, types, key, window, include_current,
                   "count")


def _distinct_feature(keyword: str, types: tuple[str, ...], key: str,
                      distinct_path: str, window: int,
                      include_current: bool) -> Feature:
    def compute(ctx: CTX) -> Any:
        ev, hist = ctx["event"], ctx["history"]
        cur_key = _get(ev, key)
        if cur_key is None:
            return None
        sel = _sel(hist, ev, types, key, window, include_current)
        vals = [_get(e, distinct_path) for e in sel]
        vals = [v for v in vals if v is not None]
        return _distinct(vals)
    return Feature(keyword, compute, types, key, window, include_current,
                   "distinct")


def _sum_feature(keyword: str, types: tuple[str, ...], key: str, window: int,
                 include_current: bool, extra_filter=None) -> Feature:
    def compute(ctx: CTX) -> Any:
        ev, hist = ctx["event"], ctx["history"]
        cur_key = _get(ev, key)
        if cur_key is None:
            return None
        sel = _sel(hist, ev, types, key, window, include_current)
        total = 0
        for e in sel:
            if extra_filter is not None and not extra_filter(e):
                continue
            amt = _get(e, "amount")
            if amt is None:
                continue  # events without event.amount are skipped
            total += amt
        return total
    return Feature(keyword, compute, types, key, window, include_current,
                   "sum")


def _max_feature(keyword: str, types: tuple[str, ...], key: str, window: int,
                 include_current: bool, threshold=None, at_least=None
                 ) -> Feature:
    def compute(ctx: CTX) -> Any:
        ev, hist = ctx["event"], ctx["history"]
        cur_key = _get(ev, key)
        if cur_key is None:
            return None
        sel = _sel(hist, ev, types, key, window, include_current)
        if threshold is not None:
            sel = [e for e in sel
                   if (_get(e, "amount") is not None
                       and _get(e, "amount") <= threshold)]
        if at_least is not None:
            sel = [e for e in sel
                   if (_get(e, "amount") is not None
                       and _get(e, "amount") >= at_least)]
        amts = [_get(e, "amount") for e in sel]
        amts = [a for a in amts if a is not None]
        if not amts:
            return None  # Missing if none
        return max(amts)
    return Feature(keyword, compute, types, key, window, include_current,
                   "max")


def _mins_since(keyword: str, types: tuple[str, ...], key: str,
                extra_filter=None) -> Feature:
    """Whole minutes, rounded down, from the latest earlier qualifying
    event to this event. Missing if there is none."""
    def compute(ctx: CTX) -> Any:
        ev, hist = ctx["event"], ctx["history"]
        cur_key = _get(ev, key)
        if cur_key is None:
            return None
        best = None
        for e in hist:
            if e.get("type") not in types:
                continue
            if _get(e, key) != cur_key or _get(e, key) is None:
                continue
            if extra_filter is not None and not extra_filter(e):
                continue
            best = e  # history is in seq order; ts is strictly increasing
        if best is None:
            return None
        delta = (_ts(ev) - _ts(best)).total_seconds() / 60.0
        return int(delta // 1) if delta >= 0 else None
    return Feature(keyword, compute, types, key, None, False, "mins_since")


def _latest_field(keyword: str, types: tuple[str, ...], key: str,
                  field_path: str) -> Feature:
    """The field of the latest earlier qualifying event; missing if none or
    the event has no such field."""
    def compute(ctx: CTX) -> Any:
        ev, hist = ctx["event"], ctx["history"]
        cur_key = _get(ev, key)
        if cur_key is None:
            return None
        best = None
        for e in hist:
            if e.get("type") not in types:
                continue
            if _get(e, key) != cur_key or _get(e, key) is None:
                continue
            best = e
        if best is None:
            return None
        v = _get(best, field_path)
        return v  # None → missing (no field, or absent/null there)
    return Feature(keyword, compute, types, key, None, False, "latest")


# ---------------------------------------------------------------------------
# The registry: every concrete keyword of Rule Language §2.
# ---------------------------------------------------------------------------

OUT_EVENT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

FEATURES: list[Feature] = [
    # f.agents_90m — distinct agent ids among earlier MFS cash-outs of the
    # same account, 90 min; current counts if it qualifies. 0 if none.
    _distinct_feature("f.agents_90m", ("MFS_CASHOUT",), "account_id",
                      "agent_id", 90, True),
    # f.bills_20m — earlier bill payments of same account, 20 min, 0 if none.
    _count("f.bills_20m", ("BILL_PAY",), "account_id", 20, False),
    # f.card_30m — earlier card payments of same card, 30 min.
    _count("f.card_30m", ("CARD_TXN",), "card_id", 30, False),
    # f.card_cnt_5m
    _count("f.card_cnt_5m", ("CARD_TXN",), "card_id", 5, False),
    # f.card_count_10m
    _count("f.card_count_10m", ("CARD_TXN",), "card_id", 10, False),
    # f.card_max_120m — max amount, current counts if it qualifies.
    _max_feature("f.card_max_120m", ("CARD_TXN",), "card_id", 120, True),
    # f.card_max_30m — max amount, current does not count. Missing if none.
    _max_feature("f.card_max_30m", ("CARD_TXN",), "card_id", 30, False),
    # f.card_txn_15m
    _count("f.card_txn_15m", ("CARD_TXN",), "card_id", 15, False),
    # f.cash_count_60m — MFS cash-outs of same *customer*, 60 min.
    _count("f.cash_count_60m", ("MFS_CASHOUT",), "customer.id", 60, False),
    # f.cash_max_45m — max amount among MFS cash-outs of same account.
    _max_feature("f.cash_max_45m", ("MFS_CASHOUT",), "account_id", 45,
                 False),
    # f.cashouts_10m
    _count("f.cashouts_10m", ("MFS_CASHOUT",), "account_id", 10, False),
    # f.cp_senders_30m — distinct event.account_id among earlier transfers
    # of the same payee account; current counts if it qualifies. 0 if none.
    _distinct_feature("f.cp_senders_30m", ("TRANSFER",),
                      "counterparty.account_id", "account_id", 30, True),
    # f.cust_amt_60m — sum of amount over earlier transfers or logins of the
    # same customer; events without amount are skipped. 0 if none.
    _sum_feature("f.cust_amt_60m", ("TRANSFER", "LOGIN"), "customer.id", 60,
                 False),
    # f.dev_big_60m — transfers or MFS cash-outs of same device with
    # amount >= 10000, 60 min.
    Feature("f.dev_big_60m", None, ("TRANSFER", "MFS_CASHOUT"), "device_id",
            60, False, "count_filter"),
    # f.dev_fail_30m — earlier logins of same device with success == false.
    Feature("f.dev_fail_30m", None, ("LOGIN",), "device_id", 30, False,
            "count_filter"),
    # f.dev_people_60m — distinct customer ids among earlier logins or
    # transfers of the same device. 0 if none.
    _distinct_feature("f.dev_people_60m", ("LOGIN", "TRANSFER"), "device_id",
                      "customer.id", 60, False),
    # f.devices_60m — distinct device ids among earlier logins of same
    # customer. 0 if none.
    _distinct_feature("f.devices_60m", ("LOGIN",), "customer.id", "device_id",
                      60, False),
    # f.failed_25m — earlier logins of same customer with success == false.
    Feature("f.failed_25m", None, ("LOGIN",), "customer.id", 25, False,
            "count_filter"),
]

# f.failed_logins_{N}m — N in 20, 30, 45, 60; no other window is defined.
for _n in (20, 30, 45, 60):
    FEATURES.append(
        Feature(f"f.failed_logins_{_n}m", None, ("LOGIN",), "customer.id",
                _n, False, "count_filter"))

# f.out_count_{N}m — N in 10, 15, 20, 25 or 30; no other window defined.
for _n in (10, 15, 20, 25, 30):
    FEATURES.append(_count(f"f.out_count_{_n}m", OUT_EVENT_TYPES, "account_id",
                           _n, False))

# f.out_sum_{N}m — N in 15, 30, 60 or 90; no other window is defined.
for _n in (15, 30, 60, 90):
    FEATURES.append(_sum_feature(f"f.out_sum_{_n}m", OUT_EVENT_TYPES,
                                 "account_id", _n, False))

FEATURES.extend([
    # f.last_memo — memo of the latest earlier transfer of the same account.
    _latest_field("f.last_memo", ("TRANSFER",), "account_id", "memo"),
    # f.last_out_memo — memo of latest earlier transfer or MFS cash-out.
    _latest_field("f.last_out_memo", ("TRANSFER", "MFS_CASHOUT"), "account_id",
                   "memo"),
    # f.last_reset_method — method of latest earlier password reset.
    _latest_field("f.last_reset_method", ("PASSWORD_RESET",), "customer.id",
                   "method"),
    # f.mins_since_device_change
    _mins_since("f.mins_since_device_change", ("DEVICE_CHANGE",),
                "customer.id"),
    # f.mins_since_fail — latest earlier failed login of same customer.
    _mins_since("f.mins_since_fail", ("LOGIN",), "customer.id",
                extra_filter=lambda e: e.get("success") is False),
    # f.mins_since_login — latest earlier *successful* login.
    _mins_since("f.mins_since_login", ("LOGIN",), "customer.id",
                extra_filter=lambda e: e.get("success") is True),
    # f.mins_since_out — latest earlier outgoing payment of same account.
    _mins_since("f.mins_since_out", OUT_EVENT_TYPES, "account_id"),
    # f.mins_since_reset
    _mins_since("f.mins_since_reset", ("PASSWORD_RESET",), "customer.id"),
    # f.mins_since_sim_swap
    _mins_since("f.mins_since_sim_swap", ("SIM_SWAP",), "customer.id"),
    # f.new_device — new_device_id of the latest earlier device change.
    _latest_field("f.new_device", ("DEVICE_CHANGE",), "customer.id",
                   "new_device_id"),
    # f.out_cnt_60m
    _count("f.out_cnt_60m", OUT_EVENT_TYPES, "account_id", 60, False),
    # f.out_new_sum_90m — sum of amount over earlier transfers of the same
    # account whose counterparty.first_seen is missing or null.
    _sum_feature("f.out_new_sum_90m", ("TRANSFER",), "account_id", 90, False,
                 extra_filter=lambda e: _get(e, "counterparty.first_seen")
                 is None),
    # f.out_sum_30m_inc — sum, current event also counts if it qualifies.
    _sum_feature("f.out_sum_30m_inc", OUT_EVENT_TYPES, "account_id", 30,
                 True),
    # f.payers_60m — distinct event.account_id among earlier transfers of
    # the same payee account; current does NOT count. 0 if none.
    _distinct_feature("f.payers_60m", ("TRANSFER",),
                      "counterparty.account_id", "account_id", 60, False),
    # f.senders_15m — distinct senders among earlier transfers to same payee;
    # current counts if it qualifies. 0 if none.
    _distinct_feature("f.senders_15m", ("TRANSFER",),
                      "counterparty.account_id", "account_id", 15, True),
    # f.senders_to_cp_60m — distinct senders among earlier transfers to same
    # payee; current counts if it qualifies. 0 if none.
    _distinct_feature("f.senders_to_cp_60m", ("TRANSFER",),
                      "counterparty.account_id", "account_id", 60, True),
    # f.small_card_10m — card payments of same card with amount at most 100.
    Feature("f.small_card_10m", None, ("CARD_TXN",), "card_id", 10, False,
            "count_filter"),
    # f.tr_max_60m — max amount among earlier transfers of same account.
    _max_feature("f.tr_max_60m", ("TRANSFER",), "account_id", 60, False),
])


# ---------------------------------------------------------------------------
# Filters with amounts/success for features built with plain Feature().
# ---------------------------------------------------------------------------

def _feature_filter(keyword: str) -> tuple[tuple[str, ...], str, int | None,
                                            Any, Callable | None]:
    m = {
        "f.dev_big_60m": (("TRANSFER", "MFS_CASHOUT"), "device_id", 60,
                          lambda e: isinstance(e.get("amount"), int)
                          and not isinstance(e.get("amount"), bool)
                          and e.get("amount") >= 10000, False),
        "f.dev_fail_30m": (("LOGIN",), "device_id", 30,
                            lambda e: e.get("success") is False, False),
        "f.failed_25m": (("LOGIN",), "customer.id", 25,
                          lambda e: e.get("success") is False, False),
        "f.small_card_10m": (("CARD_TXN",), "card_id", 10,
                              lambda e: isinstance(e.get("amount"), int)
                              and not isinstance(e.get("amount"), bool)
                              and e.get("amount") <= 100, False),
    }
    if keyword.startswith("f.failed_logins_"):
        n = int(keyword[len("f.failed_logins_"):-1])
        return (("LOGIN",), "customer.id", n,
                lambda e: e.get("success") is False, False)
    return m[keyword]


def _compute_filtered(ctx: CTX, types: tuple[str, ...], key: str,
                      window: int | None, pred: Callable) -> Any:
    ev, hist = ctx["event"], ctx["history"]
    cur_key = _get(ev, key)
    if cur_key is None:
        return None
    sel = _sel(hist, ev, types, key, window, False)
    return sum(1 for e in sel if pred(e))


for _f in FEATURES:
    if _f.compute is None:
        _types, _key, _win, _pred, _inc = _feature_filter(_f.keyword)
        _f.compute = (lambda t, k, w, p:
                      (lambda ctx: _compute_filtered(ctx, t, k, w, p)))(
            _types, _key, _win, _pred)

FEATURE_INDEX: dict[str, Feature] = {f.keyword: f for f in FEATURES}
