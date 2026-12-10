"""Natural-language policy compiler (Rule Language §1.7).

English rule text → validated AST (condition, outcome, stop). Deterministic
local parser; never evals generated code. Untranslatable text raises
CompilationError → caller answers 422 COMPILATION_FAILED.

Design: three passes.
1. Outcome split — peel decision/reason/freeze/stop words off the sentence.
2. Condition tree — recursive descent over spoken groupings (all/any/not),
   honouring §1.7: never a bare "A and B or C", boundaries ("X or less")
   are never Boolean disjunctions.
3. Leaf translation — one table of grammar-driven recognisers mapping the
   desk's phrasings to exact keyword leaves; unknown phrasings raise.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from .rules import CompiledRule, validate_condition

MAX_DEPTH = 5


class CompilationError(Exception):
    pass


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


# Undefined facts minted by the compiler (Rule Language §1.6 item 5).
# They evaluate as missing; never surface in response facts.
UNKNOWN_FACTS: dict[str, str] = {}


# ---------------------------------------------------------------------------
# Boundary phrases ("X or less", "is missing or null") must never be split
# as disjunctions.
# ---------------------------------------------------------------------------
_OR_BOUNDARY = re.compile(
    r"\bor\s+(?:less|more|fewer|equal|null|missing)\b",
    re.IGNORECASE)


def _split_top(text: str, pattern: str) -> list[str]:
    """Split at top-level occurrences of pattern, outside quotes and
    parentheses, and never inside boundary phrases. Boundary fragments are
    stashed and restored, so the SPLITTED parts keep them intact.

    The match is anchored with a left-word-boundary context check so that
    slicing at position i cannot create a false boundary inside a word
    ("f|or" must not match \\bor\\b). Non-word patterns like "," are
    exempt: they carry their own boundaries."""
    stash: list[str] = []

    def _blank(m: re.Match) -> str:
        stash.append(m.group(0))
        return f"\x00{len(stash) - 1}\x00"

    guarded = _OR_BOUNDARY.sub(_blank, text)
    # word_pattern: does the pattern itself start with a word-boundary?
    word_pattern = re.compile(pattern).pattern.startswith("\\b")
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    i = 0
    while i < len(guarded):
        ch = guarded[i]
        if ch == '"':
            j = guarded.find('"', i + 1)
            if j == -1:
                j = len(guarded) - 1
            cur.append(guarded[i:j + 1])
            i = j + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0:
            if (not word_pattern
                    or i == 0
                    or not (guarded[i - 1].isalnum()
                            or guarded[i - 1] == "_")):
                m = re.match(pattern, guarded[i:], re.IGNORECASE)
                if m:
                    parts.append("".join(cur))
                    cur = []
                    i += m.end()
                    continue
        cur.append(ch)
        i += 1
    parts.append("".join(cur))

    def _restore(s: str) -> str:
        return re.sub(r"\x00(\d+)\x00",
                      lambda m: stash[int(m.group(1))], s)

    return [_restore(p).strip(" ,") for p in parts if _restore(p).strip(" ,")]


# ---------------------------------------------------------------------------
# Leaf recognisers: (compiled regex, builder). Each builder receives the
# match and returns {"fact", "op", "value"} or raises CompilationError.
# ---------------------------------------------------------------------------

_LEAF_RULES: list[tuple[re.Pattern, Callable[[re.Match], dict]]] = []


def _leaf(pattern: str, builder: Callable[[re.Match], dict]) -> None:
    _LEAF_RULES.append((re.compile(pattern, re.IGNORECASE), builder))


# --- SIM-swap recency: f.mins_since_sim_swap ------------------------------
def _b_sim_swap(m: re.Match) -> dict:
    d = m.groupdict()
    n = int(next(v for v in d.values() if v))
    bound = (d.get("bound") or "or less").lower()
    op = "lte" if bound in ("or less", "or fewer") else "gte"
    return {"fact": "f.mins_since_sim_swap", "op": op, "value": n}


_leaf(
    r"(?:(?:the customer'?s?|their|his|her)\s+)?"
    r"(?:latest\s+|last\s+|most recent\s+)?"
    r"SIM\s+(?:swap|card)\s*"
    r"(?:was\s+swapped|was|happened|occurred|took place)?\s*"
    r"(?P<n>\d+)\s*minutes?\s+ago\s+(?P<bound>or less|or more|or fewer)",
    _b_sim_swap)
_leaf(
    r"(?:(?:the customer'?s?|their)\s+)?SIM\s+(?:was\s+swapped|swap)\s*"
    r"(?P<n>\d+)\s*minutes?\s+ago\s+or less",
    _b_sim_swap)


# --- failed logins: f.failed_logins_{N}m ----------------------------------
def _b_failed_logins(m: re.Match) -> dict:
    n, w = int(m.group("n")), int(m.group("w"))
    if w not in (20, 30, 45, 60):
        raise CompilationError(f"failed_logins window {w} undefined")
    return {"fact": f"f.failed_logins_{w}m", "op": "gte", "value": n}


_leaf(
    r"(?:the\s+)?(?:customer|account holder)\s+(?:has\s+)?"
    r"failed to log in\s+(?:at least\s+)?(?P<n>\d+)\s*(?:or more)?\s*"
    r"(?:times?\s+)?in the (?P<w>\d+) minutes? before"
    r"(?:\s+this|\s+the)?(?:\s+event|\s+one)?",
    _b_failed_logins)
_leaf(
    r"(?:the\s+)?(?:customer|account holder)'?s?\s+failed log-?ins\s+"
    r"(?:are|were|number)\s+(?:at least\s+)?(?P<n>\d+)\s*(?:or more)?\s*"
    r"in the (?P<w>\d+) minutes? before",
    _b_failed_logins)


# --- out-count: f.out_count_{N}m ------------------------------------------
def _b_out_count(m: re.Match) -> dict:
    n, w = int(m.group("n")), int(m.group("w"))
    if w not in (10, 15, 20, 25, 30):
        raise CompilationError(f"out_count window {w} undefined")
    return {"fact": f"f.out_count_{w}m", "op": "gte", "value": n}


# Word order variants of the counted phrasing: "the account has already
# made 4 or more outgoing payments...", "this account already made at
# least 1 outgoing payment..." — has/already/made in any order.
_OUTCOUNT_HEAD = (
    r"(?:(?:this|that|the)\s+)?(?:account|customer)\s*"
    r"(?:(?:has\s+|have\s+|already\s+|previously\s+|already\s+)*"
    r"(?:made|sent|did)\s+)*"
    r"(?:(?:has\s+|have\s+|already\s+|previously\s+|already\s+)*)"
    r"(?:(?:at least|more than|no more than|fewer than)\s+)?"
)
_OUTCOUNT_TAIL = (
    r"(?:outgoing\s+)?payments?\s*(?:\([^)]*\))?"
    r"(?:\s+(?:of|from)\s+the same account)?"
    r"(?:\s*,?\s*whose time is)?\s+in the (?P<w>\d+) minutes? before"
    r"(?:\s+this|\s+the)?(?:\s+event|\s+one|\s+payment)?"
    r"(?:\s*\(both ends of the window included\))?"
    r"(?:\s*\.\s*(?:[Oo]nce that matches|then)[^,]*)?"
)

_leaf(
    _OUTCOUNT_HEAD
    + r"(?P<n>\d+)\s*(?:or more\s+)?" + _OUTCOUNT_TAIL,
    _b_out_count)
_leaf(
    _OUTCOUNT_HEAD
    + r"(?:(?:at least\s+)?(?P<n>\d+)\s+)"
    + _OUTCOUNT_TAIL.replace(r"(?:\s+(?:of|from)\s+the same account)?",
                              r"(?:\s+(?:of|from)\s+the same account)?"),
    _b_out_count)
# "this card was used for at least 3 earlier card payments in the 15
# minutes before this one" → f.card_txn_{w}m gte 3 (same-card count).
def _b_card_txn(m: re.Match) -> dict:
    n, w = int(m.group("n")), int(m.group("w"))
    from night_watch.features import FEATURE_INDEX
    kw = f"f.card_txn_{w}m"
    if kw not in FEATURE_INDEX:
        raise CompilationError(f"card window {w} undefined")
    return {"fact": kw, "op": "gte", "value": n}


_leaf(
    r"(?:this|that|the)\s+card\s+(?:was|has been)\s+used\s+(?:for\s+)?"
    r"(?:at least\s+)?(?P<n>\d+)\s*(?:or more\s+)?"
    r"(?:earlier\s+|previous\s+)?card payments?\s+in the (?P<w>\d+) "
    r"minutes? before(?:\s+this|\s+the)?(?:\s+one|\s+event)?",
    _b_card_txn)


# --- generic counted-feature phrasing: "<kind phrase> ... in the N minutes
#     before" — used for card/bills/cashouts/devices counts ---------------
# --- generic counted-feature phrasing: refined per-feature recognisers
# are registered via _leaf() below.


def _try_counted_leaf(text: str) -> dict | None:
    """Placeholder kept for API compatibility; per-feature recognisers are
    registered through _leaf()."""
    return None


# --- out-sum: f.out_sum_{N}m ----------------------------------------------
def _b_out_sum(m: re.Match) -> dict:
    n, w = int(m.group("n")), int(m.group("w"))
    if w not in (15, 30, 60, 90):
        raise CompilationError(f"out_sum window {w} undefined")
    return {"fact": f"f.out_sum_{w}m", "op": "gte", "value": n}


_leaf(
    r"(?:(?:the\s+)?(?:account|customer)\s+)?"
    r"(?:(?:has\s+)?(?:made|sent)\s+)?"
    r"(?:(?:at least|more than)\s+)?(?P<n>\d+)\s*(?:or more\s+)?Taka"
    r"(?:\s+(?:of|in)\s+(?:outgoing\s+)?payments?[^,.]*)?"
    r"(?:\s+in\s+the)\s+(?P<w>\d+)\s*minutes?\s+before",
    _b_out_sum)


# --- amount boundary on event.amount --------------------------------------
# Order matters: "X or more" with an optional unit word between number and
# bound ("5000 Taka or more", "60 minutes or less") is checked first.
_BOUNDARY_TABLE: list[tuple[str, str]] = [
    (r"\bat least\s+(?P<v>\d+)", "gte"),
    (r"\bno more than\s+(?P<v>\d+)", "lte"),
    (r"(?P<v>\d+)\s+(?:Taka|taka|minutes?|hours?|days?|times?)?\s*or more",
     "gte"),
    (r"\bat most\s+(?P<v>\d+)", "lte"),
    (r"(?P<v>\d+)\s+(?:Taka|taka|minutes?|hours?|days?|times?)?\s*or less",
     "lte"),
    (r"\bmore than\s+(?P<v>\d+)", "gt"),
    (r"\bless than\s+(?P<v>\d+)", "lt"),
]


def _b_amount(m: re.Match) -> dict:
    return {"fact": "event.amount", "op": m.op, "value": m.v}


def _try_amount_leaf(text: str) -> dict | None:
    if not re.search(r"\bamount\b", text, re.IGNORECASE):
        return None
    for pat, op in _BOUNDARY_TABLE:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            v = int(m.group("v"))
            if re.search(r"\bamount\b", text[:m.start()], re.IGNORECASE):
                return {"fact": "event.amount", "op": op, "value": v}
    return None


# --- is_new ----------------------------------------------------------------
_ISNEW = [
    r"(?:it'?s\s+|this is\s+|the transfer is\s+|we'?re talking about\s+)?"
    r"a transfer to a payee (?:this customer |they |the customer )?"
    r"(?:has |have |had )?never (?:been )?paid before",
    r"a payee (?:this customer |they |the customer )?"
    r"(?:has |have )?never paid before",
    r"(?:the\s+)?payee (?:is|was) new",
    r"the payee (?:is|was) new to (?:this|the) customer",
    r"the payee(?:'?s?)? being new",
    r"the payee (?:is|was) one never paid before",
]


def _try_isnew(text: str) -> dict | None:
    for pat in _ISNEW:
        if re.fullmatch(pat, text, re.IGNORECASE):
            return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    return None


# --- confirmed fraudster (whole-leaf idiom, before the eq-path) -------------
_FRAUDSTER = re.compile(
    r"(?:the\s+)?(?:payee|counterparty|payee account)\s+(?:is|was|has been)\s+"
    r"(?:confirmed\s+as\s+|known\s+as\s+|flagged\s+as\s+)?(?:a\s+)?"
    r"fraudster\b", re.IGNORECASE)


def _try_fraudster(text: str) -> dict | None:
    if _FRAUDSTER.fullmatch(text):
        return {"fact": "counterparty.confirmed_fraud", "op": "eq",
                "value": True}
    return None


# --- enum verb phrases: "the transfer was sent by RTGS" ---------------------
_ENUM_VALUE_WORDS = {
    "NPSB": "NPSB", "BEFTN": "BEFTN", "RTGS": "RTGS", "INTERNAL":
        "INTERNAL", "ONLINE": "ONLINE", "POS": "POS",
    "SMS_OTP": "SMS_OTP", "CALL_CENTER": "CALL_CENTER",
}
_ENUM_PLAIN = {
    "npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal":
        "INTERNAL", "online": "ONLINE", "pos": "POS",
    "sms_otp": "SMS_OTP", "call_center": "CALL_CENTER", "call center":
        "CALL_CENTER",
    "elderly": "ELDERLY", "elderly customers": "ELDERLY",
    "an elderly customer": "ELDERLY", "student": "STUDENT",
    "students": "STUDENT", "salaried": "SALARIED",
    "business": "BUSINESS", "expat family": "EXPAT_FAMILY",
    "expat families": "EXPAT_FAMILY", "general": "GENERAL",
    "fraud": "FRAUD", "legit": "LEGIT",
}


def _try_enum_leaf(text: str) -> dict | None:
    m = re.fullmatch(
        r"(?:the\s+)?(?:transfer|payment|event|remittance)\s+(?:was\s+|is\s+)?"
        r"(?:sent|made|done)\s+(?:by\s+|through\s+|over\s+|using\s+)?"
        r"(?P<word>[A-Za-z_ ]+?)\s*",
        text, re.IGNORECASE)
    if m:
        w = m.group("word").strip().lower()
        if w in _ENUM_PLAIN:
            # only rail/entry words make sense on a transfer verb phrase
            if _ENUM_PLAIN[w] in ("NPSB", "BEFTN", "RTGS", "INTERNAL"):
                return {"fact": "event.rail", "op": "eq",
                        "value": _ENUM_PLAIN[w]}
    return None


# ---------------------------------------------------------------------------
# The generic leaf path: fact phrase resolution + comparison grammar.
# ---------------------------------------------------------------------------
FACT_PHRASES: list[tuple[str, str]] = [
    # ---- built-in facts ----------------------------------------------------
    (r"\bavailable balance\b", "account.balance"),
    (r"\bthe (?:customer'?s? )?balance (?:of|in) the account\b",
     "account.balance"),
    (r"\b(?:geo|place|location)\s+(?:is|was)\s+(?:exactly\s+)?(?:the\s+)?"
     r"(?:customer'?s?\s+)?(?:home|usual)\s+(?:city or district|place|geo)",
     "txn.geo_is_home"),
    (r"\b(?:geo|place|location) (?:is|was) (?:the )?customer'?s? home\b",
     "txn.geo_is_home"),
    (r"\b(?:the\s+)?(?:geo|place|location)\s+(?:is|was)\s+the\s+"
     r"customer'?s?\s+usual\s+(?:city|district)\b", "txn.geo_is_home"),
    (r"\b(?:the\s+)?amount\s+as a percentage of the (?:customer'?s?\s+)?"
     r"average monthly outgoing\b", "txn.amount_pct_of_monthly_avg"),
    (r"\b(?:the\s+)?(?:amount|payment)\s+as a percentage of\b",
     "txn.amount_pct_of_monthly_avg"),
    (r"\bhour (?:a clock in Dhaka showed|shown in Dhaka|in Dhaka)"
     r"(?:\s+when|\s+at which)?(?:\s+the\s+event)?\s+happened\b",
     "txn.hour"),
    (r"\bthe hour in Dhaka\b", "txn.hour"),
    (r"\bhour of the (?:event|night)\b", "txn.hour"),
    (r"\bhow many days ago\b.{0,40}\bpayee\b",
     "counterparty.first_seen_days"),
    (r"\bdays? (?:ago )?since the customer first paid this payee\b",
     "counterparty.first_seen_days"),
    (r"\bdays? since the customer first paid\b.{0,30}\bpayee\b",
     "counterparty.first_seen_days"),
    (r"\b(?:the\s+)?payee (?:is|was) new\b", "counterparty.is_new"),
    (r"\b(?:payee|counterparty|this payee)\s+(?:is |was )?(?:confirmed|"
     r"known|flagged)\s+(?:as\s+)?(?:a\s+)?fraudster\b",
     "counterparty.confirmed_fraud"),
    (r"\bconfirmed (?:as )?(?:a )?fraudster\b",
     "counterparty.confirmed_fraud"),
    (r"\b(?:the\s+)?(?:payee|counterparty)\s+(?:is|was)\s+(?:a\s+)?"
     r"fraudster\b", "counterparty.confirmed_fraud"),
    (r"\bminutes? (?:since|that had passed|which had passed|that "
     r"passed)\b.{0,100}\bbeneficiar\w+\b",
     "counterparty.mins_since_beneficiary_add"),
    (r"\bminutes? .{0,80}added .{0,60}beneficiar\w+\b",
     "counterparty.mins_since_beneficiary_add"),

    # ---- minutes-since features (loose tails) ------------------------------
    (r"\bminutes? since .{0,40}\b(?:latest |last )?SIM swap\b",
     "f.mins_since_sim_swap"),
    (r"\bminutes? (?:had passed|passed) since .{0,60}SIM swap\b",
     "f.mins_since_sim_swap"),
    (r"\b(?:the\s+)?SIM swap was .{0,30}\bminutes? ago\b",
     "f.mins_since_sim_swap"),
    (r"\bminutes? since .{0,40}device change\b",
     "f.mins_since_device_change"),
    (r"\bminutes? since .{0,40}(?:last |latest )failed login\b",
     "f.mins_since_fail"),
    (r"\bminutes? since .{0,40}(?:the )?customer .{0,30}failed to log in\b",
     "f.mins_since_fail"),
    (r"\bminutes? since .{0,40}(?:last |latest )successful login\b",
     "f.mins_since_login"),
    (r"\bminutes? since .{0,40}(?:last |latest )logged in\b",
     "f.mins_since_login"),
    (r"\bminutes? since .{0,40}last outgoing payment\b", "f.mins_since_out"),
    (r"\bminutes? since .{0,40}last (?:payment|purchase|outgoing)\b",
     "f.mins_since_out"),
    (r"\bminutes? since .{0,40}password reset\b", "f.mins_since_reset"),
    (r"\bminutes? .{0,40}since .{0,30}password reset\b",
     "f.mins_since_reset"),
    (r"\bminutes? (?:had passed|passed) since .{0,40}password reset\b",
     "f.mins_since_reset"),
    (r"\bminutes? have passed since .{0,60}\b",
     None),  # resolved by the specific tail below (never a generic hit)

    # ---- latest-field features --------------------------------------------
    (r"\bmemo of the latest earlier transfer\b", "f.last_memo"),
    (r"\b(?:the )?memo of the (?:latest|last) (?:earlier )?transfer\b",
     "f.last_memo"),
    (r"\b(?:the )?memo of the (?:latest|last) (?:earlier )?(?:transfer|"
     r"MFS cash-?out|outgoing)\b", "f.last_out_memo"),
    (r"\b(?:the )?method of the (?:latest|last) (?:earlier )?password "
     r"reset\b", "f.last_reset_method"),
    (r"\b(?:the )?last reset method\b", "f.last_reset_method"),
    (r"\b(?:the )?new device of the (?:latest|last) (?:earlier )?device "
     r"change\b", "f.new_device"),

    # ---- event-field plain names (the desk's names from §2) ----------------
    (r"\bthe payee (?:is|was) new\b", "counterparty.is_new"),
    (r"\bthe payee being new\b", "counterparty.is_new"),
    (r"\bthe (?:amount|payment amount)\b", "event.amount"),
    (r"\bthe amount\b", "event.amount"),
    (r"\bthe (?:customer'?s? )?memo\b", "event.memo"),
    (r"\bthe (?:transfer'?s? )?memo\b", "event.memo"),
    (r"\bthe merchant'?s? (?:category|country)\b", None),  # resolved below
    (r"\bthe merchant'?s? country\b", "event.merchant.country"),
    (r"\bthe merchant'?s? category\b", "event.merchant.category"),
    (r"\bthe (?:rail|transfer rail)\b", "event.rail"),
    (r"\bthe (?:geo|place|location) (?:of|for) this event\b", "event.geo"),
    (r"\bthe (?:device|device id)\b", "event.device_id"),
    (r"\bthe (?:card|card id)\b", "event.card_id"),
    (r"\bthe (?:agent|MFS agent)\b", "event.agent_id"),
    (r"\bthe biller'?s? category\b", "event.biller_category"),
    (r"\bthe (?:salary'?s? )?source\b", "event.source"),
    (r"\bthe remittance'?s? source country\b", "event.source_country"),
    (r"\bthe (?:login'?s? )?(?:geo|place|location)\b", "event.geo"),
    (r"\bthe login worked\b", "event.success"),
    (r"\bthe payee'?s? account\b", "event.counterparty.account_id"),
    (r"\bthe payee'?s? bank\b", "event.counterparty.bank"),
    (r"\bthe payee'?s? name\b", "event.counterparty.name"),
    (r"\bthe customer'?s? (?:segment|kind of customer)\b",
     "event.customer.segment"),
    (r"\bthe customer'?s? age band\b", "event.customer.age_band"),
    (r"\bthe customer'?s? age\b", "event.customer.age_band"),
    (r"\bthe customer'?s? account age\b", "event.customer.account_age_days"),
    (r"\b(?:days|the days) since the account was opened\b",
     "event.customer.account_age_days"),
    (r"\bthe customer'?s? last active days\b",
     "event.customer.last_active_days"),
    (r"\bthe customer'?s? average monthly (?:outgoing|out)\b",
     "event.customer.avg_monthly_out"),
    (r"\bthe customer'?s? (?:usual )?(?:city|district|home geo|home)\b",
     "event.customer.home_geo"),
    (r"\bthe customer\b(?!'.*s )", "event.customer.id"),
]

KEYWORDS_ALL = [
    "account.balance", "txn.hour", "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
    "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
    "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m",
    "f.card_count_10m", "f.card_max_120m", "f.card_max_30m",
    "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m",
    "f.cashouts_10m", "f.cp_senders_30m", "f.cust_amt_60m",
    "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
    "f.devices_60m", "f.failed_25m", "f.last_memo", "f.last_out_memo",
    "f.last_reset_method", "f.mins_since_device_change",
    "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
    "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device",
    "f.out_cnt_60m", "f.out_new_sum_90m", "f.out_sum_30m_inc",
    "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m",
    "f.small_card_10m", "f.tr_max_60m",
    "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m",
    "f.failed_logins_60m", "f.out_count_10m", "f.out_count_15m",
    "f.out_count_20m", "f.out_count_25m", "f.out_count_30m",
    "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_60m", "f.out_sum_90m",
]
KEYWORD_BY_LOWER = {k.lower(): k for k in KEYWORDS_ALL}


class Compiler:
    """Deterministic English → AST compiler following §1.7."""

    def __init__(self) -> None:
        self._rule_cache: dict[str, CompiledRule] = {}

    # -- public ------------------------------------------------------------

    def compile_ruleset(self, ruleset: dict) -> list[CompiledRule]:
        out: list[CompiledRule] = []
        for r in ruleset.get("rules", []):
            out.append(self.compile_rule(r))
        return out

    def compile_rule(self, r: dict) -> CompiledRule:
        text = _norm(r["text"])
        key = f"{r['id']}|{r['priority']}|{r['enabled']}|{text}"
        cached = self._rule_cache.get(key)
        if cached is not None:
            return cached
        compiled = self._compile_text(r, text)
        self._rule_cache[key] = compiled
        return compiled

    def _compile_text(self, r: dict, text: str) -> CompiledRule:
        outcome = self._parse_outcome(text)
        when = self._parse_condition(outcome["rest"])
        if not validate_condition(when):
            raise CompilationError(f"condition tree invalid: {r['id']}")
        then = {"decision": outcome["decision"], "reason": outcome["reason"],
                "freeze": outcome["freeze"]}
        return CompiledRule(r["id"], r["priority"], r["enabled"], when, then,
                            outcome["stop"])

    # -- outcome ------------------------------------------------------------

    _STOP_TRUE = re.compile(
        r"(?:[Oo]nce that matches,?\s*|\b[Aa]nd\s+)?"
        r"don'?t check any further rules", re.IGNORECASE)
    _STOP_FALSE = re.compile(r"(?:and\s+)?keep checking the rest",
                             re.IGNORECASE)
    _REASON_WORDS = [
        ("account takeover", "ACCOUNT_TAKEOVER"),
        ("mule activity", "MULE_ACTIVITY"),
        ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
        ("card testing", "CARD_TESTING"),
        ("dormant reactivation", "DORMANT_REACTIVATION"),
        ("no fraud reason", "NONE"),
    ]

    def _parse_outcome(self, text: str) -> dict:
        # Strip trailing connective sentences first: "Then decline it ..."
        # and "Once that matches, ..." — the leading connective would
        # otherwise glue onto the condition residue.
        text = re.sub(r"[.,]?\s*then\s+(?=decline|hold|approve)",
                      " ", text, flags=re.IGNORECASE)
        text = re.sub(r"[.;]\s*Then\s+(?=decline|hold|approve)",
                      ". ", text, flags=re.IGNORECASE)
        text = re.sub(r"[.;]\s*Once that matches,?\s+",
                      ". ", text, flags=re.IGNORECASE)
        stop = False
        m = self._STOP_TRUE.search(text)
        if m:
            stop = True
            text = text[:m.start()] + " " + text[m.end():]
        m = self._STOP_FALSE.search(text)
        if m:
            text = text[:m.start()] + " " + text[m.end():]
        freeze = False
        m = re.search(r"(?:and\s+)?freeze the account", text, re.IGNORECASE)
        if m:
            freeze = True
            text = text[:m.start()] + " " + text[m.end():]
        reason = "NONE"
        for word, code in self._REASON_WORDS:
            m = re.search(rf"\bas\s+(?:an?\s+)?{re.escape(word)}\b"
                          rf"|\bwith\s+{re.escape(word)}\b", text,
                          re.IGNORECASE)
            if m:
                reason = code
                text = text[:m.start()] + " " + text[m.end():]
                break
        dec_m = None
        for verb in ("decline", "hold", "approve"):
            dm = re.search(rf"\b{verb}\b", text, re.IGNORECASE)
            if dm:
                dec_m = dm
                break
        if dec_m is None:
            raise CompilationError("no decision word")
        decision = {"approve": "APPROVE", "hold": "HOLD",
                    "decline": "DECLINE"}[dec_m.group(0).lower()]
        # Remove the decision object that directly followed the verb:
        # "decline it", "hold it for the analysts", "approve this payment".
        tail = text[dec_m.end():]
        tail = re.sub(
            r"^\s*(?:it|this|the payment|the event|the transfer)"
            r"(?:\s+for the analysts)?\s*[,.]?",
            " ", tail, count=1, flags=re.IGNORECASE)
        # Reassemble WITHOUT the decision verb itself.
        text = text[:dec_m.start()] + " " + tail
        rest = _norm(re.sub(r"^[,\s]+", "", text)).strip(" .,;:")
        return {"decision": decision, "reason": reason, "freeze": freeze,
                "stop": stop, "rest": rest}

    # -- condition ------------------------------------------------------------

    def _parse_condition(self, text: str) -> dict:
        text = _norm(text).strip(" .,;")
        if not text:
            raise CompilationError("empty condition")
        m = re.match(r"^(?:if|when|where|once|whether)\b[\s,]*", text,
                     re.IGNORECASE)
        if m:
            text = text[m.end():].strip()
        return self._parse_group(text)

    def _parse_group(self, text: str) -> dict:
        text = text.strip(" ,.;")
        m = re.match(
            r"^(?:all of these|any one of these|both|three things|four "
            r"things|five things|two things|six things|the following things)"
            r"(?:\s+come together)?\s*:", text, re.IGNORECASE)
        if m:
            inner = text[m.end():].strip()
            kind = ("any" if re.match(r"^any", m.group(0), re.IGNORECASE)
                    else "all")
            children = self._split_list(inner)
            return {kind: [self._parse_group(c) for c in children]}
        return self._parse_bool_expr(text)

    def _split_list(self, text: str) -> list[str]:
        """A spoken list: split at commas and 'and' at the top level.

        A quoted list after "these:" ("one of these: \"A\", \"B\"") is
        atomic: its commas are not list commas, and the "one of these:"
        marker must survive in the child leaf. The and-split also runs on
        the guarded text so a quoted "and" never splits."""
        stash: list[str] = []
        pattern = re.compile(
            r"(?P<marker>(?:(?:one|none) of these:|these:))\s+"
            r"(?P<tail>\"[^\"]*\"(?:\s*,\s*\"[^\"]*\")*)", re.IGNORECASE)

        def _blank(m: re.Match) -> str:
            stash.append(m.group("tail"))
            return f"{m.group('marker')} \x00Q{len(stash) - 1}\x00"

        guarded = pattern.sub(_blank, text)
        parts = _split_top(guarded, r"\band\b")
        out: list[str] = []
        for chunk in parts:
            for sub in _split_top(chunk, r","):
                sub = self._restore_quoted(sub, stash).strip(" ,")
                if sub:
                    out.append(sub)
        return out

    @staticmethod
    def _restore_quoted(s: str, stash: list[str]) -> str:
        return re.sub(r"\x00Q(\d+)\x00",
                      lambda m: stash[int(m.group(1))], s)

    def _parse_bool_expr(self, text: str) -> dict:
        m = re.match(r"^it is not the case that\b", text, re.IGNORECASE)
        if m:
            return {"not": self._parse_group(text[m.end():].strip(" ,."))}
        m = re.match(r"^not\b", text, re.IGNORECASE)
        if m:
            return {"not": self._parse_group(text[m.end():].strip(" ,."))}
        m = re.match(r"^either\b", text, re.IGNORECASE)
        if m:
            parts = _split_top(text[m.end():].strip(), r"\bor\b")
            if len(parts) > 1:
                return {"any": [self._parse_group(p) for p in parts]}
        m = re.match(r"^both\b", text, re.IGNORECASE)
        if m:
            parts = _split_top(text[m.end():].strip(), r"\band\b")
            if len(parts) > 1:
                return {"all": [self._parse_group(p) for p in parts]}
        or_parts = _split_top(text, r"\bor\b")
        if len(or_parts) > 1:
            return {"any": [self._parse_group(p) for p in or_parts]}
        and_parts = _split_top(text, r"\band\b")
        if len(and_parts) > 1:
            return {"all": [self._parse_group(p) for p in and_parts]}
        return self._parse_leaf(text)

    def _parse_leaf(self, text: str) -> dict:
        text = text.strip()
        if text.startswith("(") and text.endswith(")"):
            inner = text[1:-1].strip()
            depth = 0
            ok = True
            for ch in inner:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth < 0:
                        ok = False
                        break
            if ok and depth == 0:
                return self._parse_group(inner)
        return self._parse_comparison(_norm(text).strip(" .,;"))

    # -- leaves ----------------------------------------------------------------

    def _parse_comparison(self, text: str) -> dict:
        text = _norm(text).strip(" .,;")
        if not text:
            raise CompilationError("empty leaf")
        # specialist table first (they may consume whole leaves)
        for rx, builder in _LEAF_RULES:
            m = rx.fullmatch(text)
            if m:
                return builder(m)
        leaf = _try_isnew(text)
        if leaf is not None:
            return leaf
        leaf = _try_fraudster(text)
        if leaf is not None:
            return leaf
        leaf = _try_enum_leaf(text)
        if leaf is not None:
            return leaf
        leaf = _try_amount_leaf(text)
        if leaf is not None:
            return leaf
        # is_missing — BEFORE the generic "is" path, and accept the
        # residual "is missing"/"is null" on its own too.
        m = re.search(r"\bis missing or null\b|\bis missing\b|\bis null\b",
                       text, re.IGNORECASE)
        if m:
            fact = self._resolve_fact_keyword(
                text[:m.start()].strip(" ,."))
            return {"fact": fact, "op": "is_missing", "value": None}
        # contains_any
        m = re.search(r"\bcontains any of these,?\s*ignoring case:\s*",
                       text, re.IGNORECASE)
        if m:
            fact = self._resolve_fact_keyword(
                text[:m.start()].strip(" ,."))
            items = re.findall(r'"([^"]*)"', text[m.end():])
            return {"fact": fact, "op": "contains_any", "value": items}
        # in / not_in — the desk always says "these:" before the list.
        m = re.search(r"\bis (?:one|none) of (?:these\b:?|these:)?\s*",
                      text, re.IGNORECASE)
        if m and ("these" in m.group(0).lower()
                  or '"' in text[m.end():]):
            negate = "none" in m.group(0).lower()
            fact = self._resolve_fact_keyword(text[:m.start()].strip(" ,."))
            items = self._value_list(text[m.end():])
            return {"fact": fact, "op": "not_in" if negate else "in",
                    "value": items}
        # numeric boundary BEFORE the eq-path: "the amount is 5000 Taka
        # or more" is gte, not eq("5000 Taka or more").
        for pat, op in _BOUNDARY_TABLE:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                v = int(m.group("v"))
                phrase = (text[:m.start()] + " " +
                          text[m.end():]).strip(" ,.")
                # strip a trailing "Taka" left in the phrase
                phrase = re.sub(r"\bTaka\b", " ", phrase,
                                flags=re.IGNORECASE)
                fact = self._resolve_fact_keyword(phrase)
                return {"fact": fact, "op": op, "value": v}
        # neq
        m = re.search(r"\bis not equal to\b|\bis something other than\b",
                      text, re.IGNORECASE)
        if m:
            fact = self._resolve_fact_keyword(text[:m.start()].strip(" ,."))
            value = self._scalar_value(text[m.end():].strip(" ,."))
            return {"fact": fact, "op": "neq", "value": value}
        # eq (typed) — "is one of the elderly customers" as a whole: the
        # eq-value may carry "one of the ... words", meaning a plain enum.
        m = (re.search(r"\bis equal to\b|\bequals?\b", text, re.IGNORECASE)
             or re.search(r"\bis\b", text, re.IGNORECASE))
        if m:
            fact = self._resolve_fact_keyword(text[:m.start()].strip(" ,."))
            value = self._scalar_value(
                text[m.end():].strip(" ,."))
            # Value-aware re-pointing: a segment value on "the customer"
            # means the segment field ("the customer" alone is too weak a
            # phrase to carry a segment; the value disambiguates).
            if fact == "event.customer.id" and isinstance(value, str) \
                    and value in ("STUDENT", "SALARIED", "BUSINESS",
                                  "ELDERLY", "EXPAT_FAMILY", "GENERAL"):
                fact = "event.customer.segment"
            return {"fact": fact, "op": "eq", "value": value}
        raise CompilationError(f"unrecognised leaf: {text!r}")

    def _resolve_fact_keyword(self, phrase: str) -> str:
        """Resolve a fact phrase to its keyword.

        An unknown fact is NOT a compilation failure (Rule Language
        §1.6 item 5: "Anything the keyword table does not define counts
        as missing"). We mint an internal identifier that evaluates as
        a missing fact but preserves the leaf's structure."""
        phrase = _norm(phrase).strip(" ,.;:'\"")
        if not phrase:
            raise CompilationError("empty fact phrase")
        kw = KEYWORD_BY_LOWER.get(phrase.lower())
        if kw:
            return kw
        # Longest match wins; None-keyword rows are placeholders that
        # never win (they let longer real rows take precedence).
        best: tuple[int, str] | None = None
        for pat, kw2 in FACT_PHRASES:
            m = re.search(pat, phrase, re.IGNORECASE)
            if m and kw2 is not None and (
                    best is None or len(m.group(0)) > best[0]):
                best = (len(m.group(0)), kw2)
        if best:
            return best[1]
        # Unknown fact: internal identifier, evaluates as missing.
        # Strip trailing copulas left by the boundary split ("... is").
        clean = re.sub(r"\s+(?:is|was|are|were|has|have|had|equals?)$",
                       "", phrase, flags=re.IGNORECASE).strip() or phrase
        key = f"__unknown.{clean.lower()}"
        UNKNOWN_FACTS.setdefault(key, phrase)
        return key

    def _scalar_value(self, text: str) -> Any:
        text = text.strip(" ,.;:")
        if not text:
            raise CompilationError("missing comparison value")
        if re.fullmatch(r"-?\d+", text):
            return int(text)
        if re.fullmatch(r'"[^"]*"', text):
            return text[1:-1]
        if text.lower() == "true":
            return True
        if text.lower() == "false":
            return False
        if text.lower() == "null":
            return None
        m = re.fullmatch(r"the (?:number )?(-?\d+)", text, re.IGNORECASE)
        if m:
            return int(m.group(1))
        m = re.fullmatch(r'the string "([^"]*)"', text, re.IGNORECASE)
        if m:
            return m.group(1)
        # Enum values said in plain words: "the elderly customers",
        # "elderly customers", "one of the elderly customers",
        # "aged 60 or more" → 60+.
        m = re.fullmatch(
            r"(?:one of the\s+|the\s+)?([A-Za-z][A-Za-z_ ]*)", text)
        if m:
            words = m.group(1).strip().lower()
            if words in _ENUM_PLAIN:
                return _ENUM_PLAIN[words]
            if words.rstrip("s") in _ENUM_PLAIN:
                return _ENUM_PLAIN[words.rstrip("s")]
        m = re.fullmatch(r"aged (\d+) or more", text, re.IGNORECASE)
        if m:
            band = f"{m.group(1)}+"
            if band in ("60+",):
                return "60+"
        # Age bands said directly: "60+", "18-25", "26-35" ...
        if re.fullmatch(r"\d{2}\+|\d{2}-\d{2}", text):
            return text
        raise CompilationError(f"unrecognised value: {text!r}")

    def _value_list(self, text: str) -> list[Any]:
        text = text.strip(" ,.;")
        if not text:
            return []
        if re.search(r"empty list", text, re.IGNORECASE):
            return []
        out: list[Any] = []
        for part in re.split(r",\s*|\bor\b", text):
            part = part.strip(" ,.")
            if part:
                out.append(self._scalar_value(part))
        return out
