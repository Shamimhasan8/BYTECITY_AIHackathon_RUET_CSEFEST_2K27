"""Canonical constants, enums and error codes (Problem Statement §§7–8)."""
from __future__ import annotations

# ---------------------------------------------------------------------------
# Event types (Problem Statement §7.3) — exact published enum values.
# ---------------------------------------------------------------------------
EVENT_TYPES: frozenset[str] = frozenset({
    "SESSION_START", "SESSION_END", "RULES_UPDATE", "ANALYST_VERDICT",
    "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
    "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "SALARY_CREDIT",
    "SIM_SWAP", "TRANSFER",
})

# Money-in / money-out (Problem Statement §10.1).
MONEY_IN_EVENTS: frozenset[str] = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT_EVENTS: frozenset[str] = frozenset({
    "TRANSFER", "CARD_TXN", "BILL_PAY", "MFS_CASHOUT",
})
MONEY_EVENTS: frozenset[str] = MONEY_IN_EVENTS | MONEY_OUT_EVENTS

# Events that require the customer block (Problem Statement §7.3 + Night 0).
EVENTS_WITH_CUSTOMER: frozenset[str] = frozenset(
    EVENT_TYPES - {"SESSION_START", "SESSION_END", "RULES_UPDATE"}
)

RAILS: frozenset[str] = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
ENTRY_MODES: frozenset[str] = frozenset({"ONLINE", "POS"})
SEGMENTS: frozenset[str] = frozenset({
    "STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL",
})
AGE_BANDS: frozenset[str] = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
VERDICTS: frozenset[str] = frozenset({"FRAUD", "LEGIT"})

# Decisions and reason codes (Problem Statement §§8.2–8.3).
DECISIONS: frozenset[str] = frozenset({"APPROVE", "HOLD", "DECLINE", "ACK"})
FRAUD_FAMILIES: frozenset[str] = frozenset({
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
})
SYSTEM_CODES: frozenset[str] = frozenset({
    "ACCOUNT_FROZEN", "INSUFFICIENT_FUNDS", "HOLD_CAPACITY_EXCEEDED",
})

# Timestamps: YYYY-MM-DDTHH:MM:SS+06:00 (Problem Statement §7.2).
TS_FORMAT: str = "%Y-%m-%dT%H:%M:%S+06:00"

# ---------------------------------------------------------------------------
# Error contract (Problem Statement §8.4).
# ---------------------------------------------------------------------------
class ApiError(Exception):
    """An error with the exact graded status and code."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def malformed_json() -> ApiError:
    return ApiError(400, "MALFORMED_JSON")


def missing_field(field: str) -> ApiError:
    return ApiError(400, "MISSING_FIELD") if field else ApiError(400, "MISSING_FIELD")


def invalid_field() -> ApiError:
    return ApiError(400, "INVALID_FIELD")


def unknown_type() -> ApiError:
    return ApiError(400, "UNKNOWN_TYPE")


def unknown_session() -> ApiError:
    return ApiError(400, "UNKNOWN_SESSION")


def unknown_account() -> ApiError:
    return ApiError(400, "UNKNOWN_ACCOUNT")


def payload_mismatch() -> ApiError:
    return ApiError(409, "PAYLOAD_MISMATCH")


def stale_seq() -> ApiError:
    return ApiError(409, "STALE_SEQ")


def compilation_failed() -> ApiError:
    return ApiError(422, "COMPILATION_FAILED")
