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


# ---------------------------------------------------------------------------
# Boundary phrases ("X or less") must never be split as disjunctions.
# ---------------------------------------------------------------------------
_OR_BOUNDARY = re.compile(r"\bor\s+(?:less|more|fewer|equal)\b",
                          re.IGNORECASE)


def _split_top(text: str, pattern: str) -> list[str]:
    """Split at top-level occurrences of pattern, outside quotes and
    parentheses, and never inside boundary phrases."""
    stash: list[str] = []

    def _blank(m: re.Match) -> str:
        stash.append(m.group(0))
        return f"\x00{len(stash) - 1}\x00"

    guarded = _OR_BOUNDARY.sub(_blank, text)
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


_leaf(
    r"(?:(?:this|that|the)\s+)?(?:account|customer)\s+"
    r"(?:(?:already|previously)\s+)?"
    r"(?:(?:has\s+)?(?:made|sent|did)\s+)?"
    r"(?:(?:at least|more than)\s+)?(?P<n>\d+)\s*(?:or more\s+)?"
    r"(?:outgoing\s+)?payments?\s*(?:\([^)]*\))?"
    r"(?:\s+(?:of|from)\s+the same account)?"
    r"(?:\s*,?\s*whose time is)?\s+in the (?P<w>\d+) minutes? before"
    r"(?:\s+this|\s+the)?(?:\s+event|\s+one|\s+payment)?"
    r"(?:\s*\(both ends of the window included\))?"
    r"(?:\s*\.\s*(?:[Oo]nce that matches|then)[^,]*)?",
    _b_out_count)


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
_BOUNDARY_TABLE: list[tuple[str, str]] = [
    (r"\bat least\s+(?P<v>\d+)", "gte"),
    (r"(?P<v>\d+)\s+or more", "gte"),
    (r"\bat most\s+(?P<v>\d+)", "lte"),
    (r"(?P<v>\d+)\s+or less", "lte"),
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
]


def _try_isnew(text: str) -> dict | None:
    for pat in _ISNEW:
        if re.fullmatch(pat, text, re.IGNORECASE):
            return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    return None


# ---------------------------------------------------------------------------
# The generic leaf path: fact phrase resolution + comparison grammar.
# ---------------------------------------------------------------------------
FACT_PHRASES: list[tuple[str, str]] = [
    # built-in facts
    (r"\bavailable balance\b", "account.balance"),
    (r"\b(?:geo|place|location)\s+(?:is|was)\s+(?:exactly\s+)?(?:the\s+)?"
     r"(?:customer'?s?\s+)?(?:home|usual)\s+(?:city or district|place|geo)",
     "txn.geo_is_home"),
    (r"\b(?:the\s+)?amount\s+as a percentage of the (?:customer'?s?\s+)?"
     r"average monthly outgoing\b", "txn.amount_pct_of_monthly_avg"),
    (r"\bhow many days ago\b.*\bpayee\b", "counterparty.first_seen_days"),
    (r"\bdays (?:ago )?since the customer first paid this payee\b",
     "counterparty.first_seen_days"),
    (r"\b(?:payee|counterparty|this payee)\s+(?:is |was )?(?:confirmed|"
     r"known|flagged)\s+(?:as\s+)?(?:a\s+)?fraudster\b",
     "counterparty.confirmed_fraud"),
    (r"\bconfirmed (?:as )?(?:a )?fraudster\b",
     "counterparty.confirmed_fraud"),
    (r"\bminutes? (?:since|that had passed|which had passed)\b"
     r".{0,80}\bbeneficiar\w+\b",
     "counterparty.mins_since_beneficiary_add"),
    # minutes-since features
    (r"\bminutes? since .{0,40}\b(?:latest |last )?SIM swap\b",
     "f.mins_since_sim_swap"),
    (r"\bminutes? since .{0,40}device change\b",
     "f.mins_since_device_change"),
    (r"\bminutes? since .{0,40}(?:last |latest )failed login\b",
     "f.mins_since_fail"),
    (r"\bminutes? since .{0,40}(?:last |latest )successful login\b",
     "f.mins_since_login"),
    (r"\bminutes? since .{0,40}(?:last |latest )logged in\b",
     "f.mins_since_login"),
    (r"\bminutes? since .{0,40}last outgoing payment\b", "f.mins_since_out"),
    (r"\bminutes? since .{0,40}password reset\b", "f.mins_since_reset"),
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
        """A spoken list: split at commas and 'and' at the top level."""
        parts = _split_top(text, r"\band\b")
        out: list[str] = []
        for chunk in parts:
            for sub in _split_top(chunk, r","):
                sub = sub.strip(" ,")
                if sub:
                    out.append(sub)
        return out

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
        leaf = _try_amount_leaf(text)
        if leaf is not None:
            return leaf
        # is_missing
        m = re.search(r"\bis missing or null\b", text, re.IGNORECASE)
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
        # in / not_in
        m = re.search(r"\bis (?:one|none) of (?:these:?\s*)?", text,
                      re.IGNORECASE)
        if m:
            negate = "none" in m.group(0).lower()
            fact = self._resolve_fact_keyword(text[:m.start()].strip(" ,."))
            items = self._value_list(text[m.end():])
            return {"fact": fact, "op": "not_in" if negate else "in",
                    "value": items}
        # neq
        m = re.search(r"\bis not equal to\b|\bis something other than\b",
                      text, re.IGNORECASE)
        if m:
            fact = self._resolve_fact_keyword(text[:m.start()].strip(" ,."))
            value = self._scalar_value(text[m.end():].strip(" ,."))
            return {"fact": fact, "op": "neq", "value": value}
        # eq (typed)
        m = (re.search(r"\bis equal to\b|\bequals?\b", text, re.IGNORECASE)
             or re.search(r"\bis\b", text, re.IGNORECASE))
        if m:
            fact = self._resolve_fact_keyword(text[:m.start()].strip(" ,."))
            value = self._scalar_value(text[m.end():].strip(" ,."))
            return {"fact": fact, "op": "eq", "value": value}
        # numeric boundary on a resolved fact
        for pat, op in _BOUNDARY_TABLE:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                v = int(m.group("v"))
                phrase = (text[:m.start()] + " " +
                          text[m.end():]).strip(" ,.")
                fact = self._resolve_fact_keyword(phrase)
                return {"fact": fact, "op": op, "value": v}
        raise CompilationError(f"unrecognised leaf: {text!r}")

    def _resolve_fact_keyword(self, phrase: str) -> str:
        phrase = _norm(phrase).strip(" ,.;:'\"")
        if not phrase:
            raise CompilationError("empty fact phrase")
        kw = KEYWORD_BY_LOWER.get(phrase.lower())
        if kw:
            return kw
        best: tuple[int, str] | None = None
        for pat, kw2 in FACT_PHRASES:
            m = re.search(pat, phrase, re.IGNORECASE)
            if m and (best is None or len(m.group(0)) > best[0]):
                best = (len(m.group(0)), kw2)
        if best:
            return best[1]
        raise CompilationError(f"unrecognised fact phrase: {phrase!r}")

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
