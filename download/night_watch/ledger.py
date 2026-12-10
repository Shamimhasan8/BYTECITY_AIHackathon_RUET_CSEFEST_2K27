"""Deterministic banking ledger (Problem Statement §10).

Integer arithmetic only. One SessionState per session; all money effects
flow through the atomic operations here. Holds are tracked against their
original sequence: capture (LEGIT) and release (FRAUD) each apply exactly
once, guarded by resolved markers.
"""
from __future__ import annotations

from typing import Any


class Hold:
    __slots__ = ("seq", "account_id", "amount", "rail", "counterparty_id",
                 "resolved", "outcome")

    def __init__(self, seq: int, account_id: str, amount: int, rail: str | None,
                 counterparty_id: str | None) -> None:
        self.seq = seq
        self.account_id = account_id
        self.amount = amount
        self.rail = rail
        self.counterparty_id = counterparty_id
        self.resolved = False
        self.outcome: str | None = None


class SessionState:
    """All mutable state of one session (one night). Not thread-safe by
    itself: the session coordinator serializes access per session."""

    def __init__(self, config: dict) -> None:
        self.config = config
        self.accounts: dict[str, dict] = {}
        for a in config.get("accounts", []):
            self.accounts[a["account_id"]] = {
                "customer_id": a["customer_id"],
                "balance": int(a["balance"]),  # available balance
                "frozen": False,
            }
        self.hold_capacity_per_hour: int = config.get(
            "hold_capacity_per_hour", 5)
        self.gap_timeout_ms: int = config.get("gap_timeout_ms", 1500)
        self.holds: dict[int, Hold] = {}          # seq -> open/resolved hold
        self.hold_usage: dict[int, int] = {}       # Dhaka hour -> final HOLDs
        self.confirmed_fraud: dict[str, datetime] = {}  # cp id -> when
        self.beneficiary_adds: dict[tuple[str, str], Any] = {}  # (cust, cp)
        self.history: list[dict] = []              # processed valid events
        self.ruleset: Any = None                   # CompiledRuleset | None
        self.responses: dict[int, Any] = {}        # seq -> stored response
        self.stored_payloads: dict[int, str] = {}  # seq -> canonical payload
        self.next_expected_seq: int = 2            # after SESSION_START
        self.skipped_up_to: int = 1                 # seqs given up on
        self.session_ended = False
        self.compiled_ok = True

    # -- balance -----------------------------------------------------------

    def available_balance(self, account_id: str) -> int | None:
        acct = self.accounts.get(account_id)
        return acct["balance"] if acct else None

    def credit(self, account_id: str, amount: int) -> None:
        self.accounts[account_id]["balance"] += amount

    def debit(self, account_id: str, amount: int) -> None:
        self.accounts[account_id]["balance"] -= amount

    def freeze(self, account_id: str) -> None:
        self.accounts[account_id]["frozen"] = True

    def is_frozen(self, account_id: str) -> bool:
        return self.accounts.get(account_id, {}).get("frozen", False)

    # -- holds -------------------------------------------------------------

    def add_hold(self, seq: int, account_id: str, amount: int,
                 rail: str | None, counterparty_id: str | None) -> Hold:
        hold = Hold(seq, account_id, amount, rail, counterparty_id)
        self.holds[seq] = hold
        return hold

    def open_hold(self, seq: int) -> Hold | None:
        h = self.holds.get(seq)
        if h is not None and not h.resolved:
            return h
        return None

    def resolve_hold(self, seq: int, outcome: str) -> Hold | None:
        """Resolve an open hold; returns it if this call resolved it."""
        h = self.holds.get(seq)
        if h is None or h.resolved:
            return None
        h.resolved = True
        h.outcome = outcome
        if outcome == "FRAUD":
            self.credit(h.account_id, h.amount)  # release
        else:  # LEGIT: capture — reservation becomes final debit
            if h.rail == "INTERNAL" and h.counterparty_id in self.accounts:
                self.credit(h.counterparty_id, h.amount)
        return h

    # -- hold capacity -----------------------------------------------------

    def hold_capacity_for(self, hour: int) -> int:
        return self.hold_usage.get(hour, 0)

    def consume_hold_capacity(self, hour: int) -> None:
        self.hold_usage[hour] = self.hold_usage.get(hour, 0) + 1

    # -- confirmed fraud ---------------------------------------------------

    def confirm_fraud(self, counterparty_id: str | None) -> None:
        if counterparty_id:
            self.confirmed_fraud[counterparty_id] = True

    def is_confirmed_fraud(self, counterparty_id: str | None) -> bool | None:
        if counterparty_id is None:
            return None
        return counterparty_id in self.confirmed_fraud

    # -- beneficiary adds ----------------------------------------------------

    def record_beneficiary_add(self, customer_id: str | None,
                               beneficiary_account_id: str | None,
                               ts) -> None:
        if customer_id and beneficiary_account_id:
            self.beneficiary_adds[(customer_id, beneficiary_account_id)] = ts

    def last_beneficiary_add(self, customer_id: str | None,
                             cp_account_id: str | None):
        if not customer_id or not cp_account_id:
            return None
        return self.beneficiary_adds.get((customer_id, cp_account_id))
