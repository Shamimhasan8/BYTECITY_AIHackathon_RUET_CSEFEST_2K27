"""Natural-language policy compiler (Rule Language §1.7).

English rule text → validated AST (condition, outcome, stop). The desk's
conventions give us a deterministic local parser; we never eval generated
code. On any structure we cannot resolve, we raise CompilationError so the
caller answers 422 COMPILATION_FAILED — we reject rather than invent.
"""
from __future__ import annotations

import re
from typing import Any

from .rules import (CompiledRule, validate_condition)

MAX_DEPTH = 5


class CompilationError(Exception):
    pass


# ---------------------------------------------------------------------------
# Glossary: plain-name phrases → keyword (Rule Language §2, mirrored from
# the wording the desk is specified to use in §1.7).
# ---------------------------------------------------------------------------

# Ordered (longest first) so e.g. "counterparty.first_seen" wins over shorter.
FACT_PATTERNS: list[tuple[str, str]] = [
    # --- built-in facts ---
    (r"\bthe (?:customer'?s? )?available balance\b|account\.balance",
     "account.balance"),
    (r"\bthe (?:hour|clock hour)(?: a clock in Dhaka showed| in Dhaka)? "
     r"(?:when|at which) (?:the event )?happened\b|txn\.hour", "txn.hour"),
    (r"\bthe (?:place|geo|location) (?:is|was) (?:exactly )?the customer'?s?"
     r" (?:usual|home) (?:city or district|place)\b|txn\.geo_is_home",
     "txn.geo_is_home"),
    (r"\bthe amount as a percentage of the customer'?s? average monthly "
     r"outgoing amount\b|txn\.amount_pct_of_monthly_avg",
     "txn.amount_pct_of_monthly_avg"),
    (r"\bthe payee (?:is|was) new\b|a payee (?:this customer )?has never "
     r"paid before|counterparty\.is_new", "counterparty.is_new"),
    (r"\bhow many days ago the customer first paid this payee\b|"
     r"\bdays? since the customer first paid this payee\b|"
     r"counterparty\.first_seen_days", "counterparty.first_seen_days"),
    (r"\b(?:the )?(?:payee|counterparty) (?:has been |was )?confirmed (?:as )?"
     r"(?:a )?fraudster\b|the analysts (?:have )?confirmed (?:this )?payee\b|"
     r"counterparty\.confirmed_fraud", "counterparty.confirmed_fraud"),
    (r"\bminutes? (?:that had passed|since) .{0,40}?beneficiar(?:y|ies)\b|"
     r"counterparty\.mins_since_beneficiary_add",
     "counterparty.mins_since_beneficiary_add"),
]

# --- features: window-aggregated ---
_WINDOW_RE = re.compile(
    r"(?P<wording>[a-z0-9 ,'\-()]*?)\b(?:in|within) the "
    r"(?P<n>\d+) minutes? before (?:this|the) (?:event|one|payment|transfer)"
    r"(?:\s*\(both ends of the window included\))?",
    re.IGNORECASE,
)

# Grouping names for the four money-out kinds (§1.7 Names row).
OUT_KINDS = ("transfers", "MFS cash-outs", "card payments", "bill payments")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


class Compiler:
    """Deterministic English → AST compiler following §1.7."""

    def __init__(self) -> None:
        self._rule_cache: dict[str, CompiledRule] = {}

    # -- public entry ------------------------------------------------------

    def compile_ruleset(self, ruleset: dict) -> list[CompiledRule]:
        """Compile every rule of a ruleset; raises CompilationError."""
        out: list[CompiledRule] = []
        for r in ruleset.get("rules", []):
            out.append(self.compile_rule(r))
        return out

    def compile_rule(self, r: dict) -> CompiledRule:
        text = _norm(r["text"])
        cache_key = f"{r['id']}|{r['priority']}|{r['enabled']}|{text}"
        cached = self._rule_cache.get(cache_key)
        if cached is not None:
            return cached
        compiled = self._compile_text(r, text)
        self._rule_cache[cache_key] = compiled
        return compiled

    def _compile_text(self, r: dict, text: str) -> CompiledRule:
        outcome = self._parse_outcome(text)
        when = self._parse_condition(outcome["rest"])
        if not validate_condition(when):
            raise CompilationError(
                f"condition tree invalid for rule {r['id']}")
        then = {
            "decision": outcome["decision"],
            "reason": outcome["reason"],
            "freeze": outcome["freeze"],
        }
        return CompiledRule(r["id"], r["priority"], r["enabled"], when, then,
                           outcome["stop"])

    # -- outcome parsing (§1.7 outcome words) -------------------------------

    _OUTCOME_RE = re.compile(
        r"(?P<dec>approve|hold(?: it)?(?: for the analysts)?|decline)"
        r"\s+(?:it\s+)?" r"(?:as|with)?" r"\s*", re.IGNORECASE)

    _REASON_WORDS = [
        ("account takeover", "ACCOUNT_TAKEOVER"),
        ("mule activity", "MULE_ACTIVITY"),
        ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
        ("card testing", "CARD_TESTING"),
        ("dormant reactivation", "DORMANT_REACTIVATION"),
        ("no fraud reason", "NONE"),
    ]

    _STOP_TRUE = re.compile(
        r"(?:and\s+)?don'?t check any further rules", re.IGNORECASE)
    _STOP_FALSE = re.compile(
        r"(?:and\s+)?keep checking the rest", re.IGNORECASE)

    def _parse_outcome(self, text: str) -> dict:
        """Split the text into condition part and outcome part, in either
        order (outcome first or last), and parse the outcome."""
        stop = False
        stop_true_m = self._STOP_TRUE.search(text)
        stop_false_m = self._STOP_FALSE.search(text)
        if stop_true_m and stop_false_m:
            raise CompilationError("both stop words present")
        if stop_true_m:
            stop = True
            text = text[:stop_true_m.start()] + text[stop_true_m.end():]
        elif stop_false_m:
            text = text[:stop_false_m.start()] + text[stop_false_m.end():]
        freeze = False
        freeze_m = re.search(r"(?:and\s+)?freeze the account",
                             text, re.IGNORECASE)
        if freeze_m:
            freeze = True
            text = text[:freeze_m.start()] + text[freeze_m.end():]

        decision = None
        reason = "NONE"
        for word, code in self._REASON_WORDS:
            m = re.search(rf"\bas\s+(?:an?\s+)?{re.escape(word)}\b"
                          rf"|with\s+{re.escape(word)}", text, re.IGNORECASE)
            if m:
                reason = code
                text = text[:m.start()] + text[m.end():]
                break

        # Decision word: said as a verb.
        dec_m = None
        for verb in ("decline", "hold", "approve"):
            m = re.search(rf"\b{verb}\b", text, re.IGNORECASE)
            if m:
                dec_m = m
                break
        if dec_m is None:
            raise CompilationError("no decision word")
        decision = {"approve": "APPROVE", "hold": "HOLD",
                    "decline": "DECLINE"}[dec_m.group(0).lower()]
        # Remove the decision clause around the verb: “decline it”, “hold it
        # for the analysts”, “approve it”.
        clause_re = re.compile(
            rf"{dec_m.group(0).lower()}\s+(?:it|this|the payment|the event)"
            rf"(?:\s+for the analysts)?", re.IGNORECASE)
        clause_m = clause_re.search(text)
        if clause_m:
            text = text[:clause_m.start()] + text[clause_m.end():]
        else:
            text = text[:dec_m.start()] + text[dec_m.end():]
        rest = _norm(text).strip(" .,;")
        return {"decision": decision, "reason": reason, "freeze": freeze,
                "stop": stop, "rest": rest}

    # -- condition parsing (§1.7 groupings) ---------------------------------

    def _parse_condition(self, text: str) -> dict:
        text = _norm(text).strip(" .,;")
        if not text:
            raise CompilationError("empty condition")
        # Strip leading connectors: "If ...", "When ...", "where ...",
        # "once ...".
        m = re.match(r"^(?:if|when|where|once|whether)\b[\s,]*",
                     text, re.IGNORECASE)
        if m:
            text = text[m.end():].strip()
        return self._parse_group(text)

    def _parse_group(self, text: str) -> dict:
        """Parse a Boolean group: nested all/any/not with spoken groupings."""
        text = text.strip()
        # Spoken list form: "three things come together: ...", "all of
        # these: ...", "any one of these: ..."
        m = re.match(
            r"^(?:both|all of these|any one of these|three things|four things|"
            r"five things|six things|two things|the following things)"
            r"(?:\s+come together)?\s*:", text, re.IGNORECASE)
        if m:
            inner = text[m.end():].strip()
            kind = "all" if not re.match(r"^any", m.group(0),
                                        re.IGNORECASE) else "any"
            children = self._split_commas_and_and(inner)
            return {kind: [self._parse_group(c) for c in children]}
        return self._parse_bool_expr(text)

    def _split_commas_and_and(self, text: str) -> list[str]:
        """Split a spoken list at commas and top-level 'and' (conjunction)."""
        parts = self._split_top(text, r"\band\b")
        # Merge: split by commas too, then rejoin handling 'either...or'.
        out: list[str] = []
        for chunk in parts:
            for sub in self._split_top(chunk, r","):
                sub = sub.strip(" ,")
                if sub:
                    out.append(sub)
        return out

    def _split_top(self, text: str, pattern: str) -> list[str]:
        """Split text at top-level occurrences of pattern (outside quotes
        and parentheses)."""
        parts: list[str] = []
        depth = 0
        cur: list[str] = []
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == '"':
                j = i + 1
                while j < len(text) and text[j] != '"':
                    j += 1
                cur.append(text[i:j + 1])
                i = j + 1
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0:
                m = re.match(pattern, text[i:], re.IGNORECASE)
                if m:
                    parts.append("".join(cur))
                    cur = []
                    i += m.end()
                    continue
            cur.append(ch)
            i += 1
        parts.append("".join(cur))
        return [p.strip(" ,") for p in parts if p.strip(" ,")]

    def _parse_bool_expr(self, text: str) -> dict:
        """Parse “A and B”, “A or B”, “not …”, “either … or …”, “both … and
        …” at the top level."""
        # not: "it is not the case that ..." over the whole group it covers.
        m = re.match(r"^it is not the case that\b", text, re.IGNORECASE)
        if m:
            inner = text[m.end():].strip(" ,.")
            return {"not": self._parse_group(inner)}
        m = re.match(r"^not\b", text, re.IGNORECASE)
        if m:
            inner = text[m.end():].strip(" ,.")
            return {"not": self._parse_group(inner)}

        # either X or Y
        m = re.match(r"^either\b", text, re.IGNORECASE)
        if m:
            rest = text[m.end():].strip()
            parts = self._split_top(rest, r"or\b")
            if len(parts) > 1:
                return {"any": [self._parse_group(p) for p in parts]}
        # both X and Y
        m = re.match(r"^both\b", text, re.IGNORECASE)
        if m:
            rest = text[m.end():].strip()
            parts = self._split_top(rest, r"and\b")
            if len(parts) > 1:
                return {"all": [self._parse_group(p) for p in parts]}
        # A or B / A and B
        or_parts = self._split_top(text, r"\bor\b")
        if len(or_parts) > 1:
            return {"any": [self._parse_group(p) for p in or_parts]}
        and_parts = self._split_top(text, r"\band\b")
        if len(and_parts) > 1:
            return {"all": [self._parse_group(p) for p in and_parts]}
        # One leaf (possibly parenthesised).
        return self._parse_leaf(text)

    def _parse_leaf(self, text: str) -> dict:
        text = text.strip()
        if text.startswith("(") and text.endswith(")"):
            inner = text[1:-1].strip()
            # Balanced single outer parens only.
            depth = 0
            for idx, ch in enumerate(inner):
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
            if depth == 0:
                return self._parse_group(inner)
        return self._parse_comparison(text)


    # -- leaf comparison parsing (§1.7 boundaries and comparisons) --------

    def _parse_comparison(self, text: str) -> dict:
        text = _norm(text).strip(" .,;")
        if not text:
            raise CompilationError("empty leaf")
        # 1) “is missing or null” → is_missing on the preceding fact phrase.
        m = re.search(r"\bis missing or null\b", text, re.IGNORECASE)
        if m:
            fact_phrase = text[:m.start()].strip(" ,.")
            fact = self._resolve_fact_keyword(fact_phrase)
            return {"fact": fact, "op": "is_missing", "value": None}
        # 2) contains_any: “contains any of these, ignoring case: "X", "Y"”
        m = re.search(r"\bcontains any of these,? ignoring case:\s*",
                      text, re.IGNORECASE)
        if m:
            fact_phrase = text[:m.start()].strip(" ,.")
            fact = self._resolve_fact_keyword(fact_phrase)
            items = self._quoted_list(text[m.end():])
            return {"fact": fact, "op": "contains_any", "value": items}
        # 3) “is one of” / “is none of” (+ 'these:' list of quoted strings).
        m = re.search(r"\bis (?:one|none) of (?:these:?\s*)?", text,
                      re.IGNORECASE)
        if m:
            negate = "none" in m.group(0).lower()
            fact_phrase = text[:m.start()].strip(" ,.")
            fact = self._resolve_fact_keyword(fact_phrase)
            items = self._value_list(text[m.end():].strip(" ,."))
            return {"fact": fact,
                    "op": "not_in" if negate else "in",
                    "value": items}
        # 4) “is not equal to” / “is something other than” → neq.
        m = re.search(r"\bis not equal to\b|\bis something other than\b",
                      text, re.IGNORECASE)
        if m:
            fact_phrase = text[:m.start()].strip(" ,.")
            fact = self._resolve_fact_keyword(fact_phrase)
            value = self._scalar_value(text[m.end():].strip(" ,."))
            return {"fact": fact, "op": "neq", "value": value}
        # 5) “equals” / “is” / “is equal to” → eq with typed value.
        m = re.search(r"\bis equal to\b|\bequals?\b", text, re.IGNORECASE)
        if m is None:
            m = re.search(r"\bis\b", text, re.IGNORECASE)
        if m:
            fact_phrase = text[:m.start()].strip(" ,.")
            fact = self._resolve_fact_keyword(fact_phrase)
            value = self._scalar_value(text[m.end():].strip(" ,."))
            return {"fact": fact, "op": "eq", "value": value}
        # 6) Numeric boundaries (§1.7): “X or more”, “at least X” …
        for pat, op in _BOUNDARY_TABLE:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                v = int(m.group("v"))
                fact_phrase = (text[:m.start()] + " " +
                               text[m.end():]).strip(" ,.")
                fact = self._resolve_fact_keyword(fact_phrase)
                return {"fact": fact, "op": op, "value": v}
        raise CompilationError(f"unrecognised leaf: {text!r}")

    # -- fact keyword resolution -------------------------------------------

    def _resolve_fact_keyword(self, phrase: str) -> str:
        phrase = _norm(phrase).strip(" ,.;:'\"")
        if not phrase:
            raise CompilationError("empty fact phrase")
        phrase_l = phrase.lower()
        # Direct keyword match (texts “never use code names”, but a robust
        # compiler accepts them defensively).
        kw = KEYWORD_BY_LOWER.get(phrase_l)
        if kw:
            return kw
        # Longest-first lexicon match.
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
        m = re.fullmatch(r'-?\d+', text)
        if m:
            return int(text)
        if re.fullmatch(r'"[^"]*"', text):
            return text[1:-1]
        if text.lower() == "true":
            return True
        if text.lower() == "false":
            return False
        if text.lower() == "null":
            return None
        m = re.fullmatch(r'the (?:number )?(-?\d+)', text, re.IGNORECASE)
        if m:
            return int(m.group(1))
        m = re.fullmatch(r'the string "([^"]*)"', text, re.IGNORECASE)
        if m:
            return m.group(1)
        raise CompilationError(f"unrecognised value: {text!r}")

    def _quoted_list(self, text: str) -> list[str]:
        return re.findall(r'"([^"]*)"', text)

    def _value_list(self, text: str) -> list[Any]:
        text = text.strip(" ,.;")
        if not text:
            return []
        # Empty list is “said as one”, e.g. “an empty list of values, which
        # is never true”.
        if re.search(r"empty list", text, re.IGNORECASE):
            return []
        out: list[Any] = []
        for part in re.split(r",\s*|\bor\b", text):
            part = part.strip(" ,.")
            if part:
                out.append(self._scalar_value(part))
        return out


# ---------------------------------------------------------------------------
# Numeric boundary table (§1.7 Boundaries row).
# ---------------------------------------------------------------------------
_BOUNDARY_TABLE = [
    (r"\bat least\s+(?P<v>\d+)", "gte"),
    (r"(?P<v>\d+)\s+or more", "gte"),
    (r"\bat most\s+(?P<v>\d+)", "lte"),
    (r"(?P<v>\d+)\s+or less", "lte"),
    (r"\bmore than\s+(?P<v>\d+)", "gt"),
    (r"\bless than\s+(?P<v>\d+)", "lt"),
]

# ---------------------------------------------------------------------------
# Fact phrase lexicon: every keyword of Rule Language §2, keyed by the
# plain meaning the desk names it by. Longest-first matching.
# ---------------------------------------------------------------------------
FACT_PHRASES: list[tuple[str, str]] = [
    # --- built-in facts ---
    (r"\bavailable balance\b", "account.balance"),
    (r"\bthe balance (?:of|in) the account\b", "account.balance"),
    (r"\bhour (?:a clock in Dhaka showed|shown in Dhaka|in Dhaka)\b",
     "txn.hour"),
    (r"\b(?:geo|place|location) (?:is|was) (?:exactly )?(?:the )?"
     r"(?:customer'?s? )?(?:home|usual) (?:city or district|place|geo)\b",
     "txn.geo_is_home"),
    (r"\b(?:amount )?as a percentage of the (?:customer'?s? )?average "
     r"monthly outgoing\b", "txn.amount_pct_of_monthly_avg"),
    (r"\bthe amount as a percentage of\b", "txn.amount_pct_of_monthly_avg"),
    (r"\bpayee (?:this customer )?(?:has|had) never paid before\b",
     "counterparty.is_new"),
    (r"\b(?:a|the) payee (?:this customer )?has never paid before\b",
     "counterparty.is_new"),
    (r"\bpayee (?:is|was) new\b", "counterparty.is_new"),
    (r"\bnever paid before\b", "counterparty.is_new"),
    (r"\bdays? (?:ago )?since the customer first paid this payee\b",
     "counterparty.first_seen_days"),
    (r"\bhow many days ago .{0,30}first paid this payee\b",
     "counterparty.first_seen_days"),
    (r"\b(?:payee|counterparty) (?:is |was )?(?:confirmed|known) "
     r"(?:as )?(?:a )?fraudster\b", "counterparty.confirmed_fraud"),
    (r"\bconfirmed (?:as )?(?:a )?fraudster\b", "counterparty.confirmed_fraud"),
    (r"\bminutes? since .{0,60}?added .{0,40}beneficiar\w+\b",
     "counterparty.mins_since_beneficiary_add"),
    (r"\bminutes? (?:that|which) (?:had passed|passed)\b.{0,80}"
     r"beneficiar\w+", "counterparty.mins_since_beneficiary_add"),
]

# --- features: minutes-since phrasings ---
FACT_PHRASES += [
    (r"\b(?:minutes?|whole minutes?)? ?(?:since|after) .{0,40}?"
     r"latest SIM swap\b", "f.mins_since_sim_swap"),
    (r"\b(?:the )?customer'?s? (?:latest |last )?SIM swap was "
     r"(?P<n>\d+) minutes? ago\b", "f.mins_since_sim_swap"),
    (r"\bSIM swap .{0,20}\d+ minutes? ago\b", "f.mins_since_sim_swap"),
    (r"\bminutes? since .{0,30}device change\b",
     "f.mins_since_device_change"),
    (r"\bminutes? since .{0,30}(?:last|latest) failed login\b",
     "f.mins_since_fail"),
    (r"\bminutes? since .{0,30}(?:last|latest) successful login\b",
     "f.mins_since_login"),
    (r"\bminutes? since .{0,60}last logged in\b", "f.mins_since_login"),
    (r"\bminutes? since .{0,40}last (?:outgoing payment|outgoing|"
     r"payment)\b", "f.mins_since_out"),
    (r"\bminutes? since .{0,40}password reset\b", "f.mins_since_reset"),
]

# --- features: the four out-kinds phrase (§1.7 Names) ---
_OUT_KINDS = (r"(?:transfers?,? |MFS cash-?outs?,? |card payments?,? |"
              r"bill payments?,?)+")

# --- window feature builder: generic “kind phrase + window + key” → keyword
def _feature_phrases() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    # f.out_count_{N}m: “outgoing payments ... in the N minutes before”
    for n in (10, 15, 20, 25, 30):
        out.append((
            rf"(?:\d+ or more|at least \d+|the number of)? ?"
            rf"(?:outgoing payments?|payments?)\s*{_OUT_KINDS}"
            rf"(?:\s+\([^)]*\))?(?:,? (?:of|from) the same account)?"
            rf"(?:,? whose time is)? in the {n} minutes? before"
            rf"(?: this| the) (?:event|one|payment)?"
            rf"(?: \(both ends of the window included\))?",
            f"f.out_count_{n}m"))
    for n in (15, 30, 60, 90):
        out.append((
            rf"(?:the )?(?:sum|total) of .{{0,40}}in the {n} minutes? before",
            f"f.out_sum_{n}m"))
    return out

FACT_PHRASES += _feature_phrases()

# --- failed logins: “failed to log in 2 or more times in the 45 minutes
#     before this event” → f.failed_logins_{N}m gte 2 -----------------------
_FAILED_LOGINS_RE = re.compile(
    r"(?:the )?customer (?:has )?failed to log in\s+(?P<n>\d+) or more "
    r"times\s+in the (?P<w>\d+) minutes? before(?: this| the)? "
    r"(?:event|one)?", re.IGNORECASE)

# --- every concrete keyword, by lower-case name (for defensive direct hit)
KEYWORDS_ALL = [
    "account.balance", "txn.hour", "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
    "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
]
KEYWORDS_ALL += [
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

# ---------------------------------------------------------------------------
# Leaf pre-pass: specialised recognisers for counted/windowed phrasings that
# carry their own boundary (“failed to log in 2 or more times in the 45
# minutes before this event” = f.failed_logins_45m gte 2).
# ---------------------------------------------------------------------------
_LEAF_SPECIALISTS: list = []


def _specialist(pattern, builder):
    _LEAF_SPECIALISTS.append((re.compile(pattern, re.IGNORECASE), builder))


def _mk_failed_logins(m):
    n, w = int(m.group("n")), int(m.group("w"))
    if w not in (20, 30, 45, 60):
        raise CompilationError(f"failed_logins window {w} undefined")
    return {"fact": f"f.failed_logins_{w}m", "op": "gte", "value": n}


_specialist(_FAILED_LOGINS_RE.pattern, _mk_failed_logins)

# ---------------------------------------------------------------------------
# Concrete feature leaf table: (regex, keyword-template, op, value-fmt).
# Recognises whole leaf texts like “the customer's latest SIM swap was 60
# minutes ago or less” → f.mins_since_sim_swap lte 60.
# ---------------------------------------------------------------------------
_SIMSWAP_LEAF = re.compile(
    r"(?:the customer'?s?|their)? ?(?:latest |last )?SIM swap "
    r"(?:was|happened|occurred)? (?P<n>\d+) minutes? ago "
    r"(?P<bound>or less|or more|or fewer)", re.IGNORECASE)
_SIMSWAP_LEAF2 = re.compile(
    r"(?:the customer'?s?|their)? ?(?:latest |last )?SIM swap was "
    r"(?:less|more) than (?P<n>\d+) minutes? ago", re.IGNORECASE)

_OUTCOUNT_LEAF = re.compile(
    r"(?:this )?(?:account|customer) (?:already |has )?"
    r"(?:made|sent|made at least|sent at least) (?P<n>\d+) or more "
    r"(?:outgoing payments? \(a transfer, MFS cash-?out, card payment or "
    r"bill payment\)|outgoing payments?|payments?) "
    r"(?:\(a transfer, MFS cash-?out, card payment or bill payment\))? "
    r"in the (?P<w>\d+) minutes? before (?:this|the) (?:event|one|payment)",
    re.IGNORECASE)

_AMT_BOUND_LEAF = re.compile(
    r"(?:the )?amount (?:is|was) (?:at least (?P<gte>\d+)|(?P<gtemore>\d+) "
    r"or more|(?P<gt>\d+) or more|at most (?P<lte>\d+)|(?P<ltemore>\d+) "
    r"or less|(?P<lt>\d+) or less|(?:less|more) than (?P<ltmt>\d+) "
    r"Taka|(?P<eq>\d+) Taka|at least (?P<gte2>\d+) Taka)", re.IGNORECASE)


def _leaf_specialists(text: str) -> dict | None:
    """Return a leaf dict for whole-text specialised phrasings, else None."""
    m = _SIMSWAP_LEAF.fullmatch(text)
    if m:
        n = int(m.group("n"))
        bound = m.group("bound").lower()
        op = "lte" if bound in ("or less", "or fewer") else "gte"
        return {"fact": "f.mins_since_sim_swap", "op": op, "value": n}
    m = _SIMSWAP_LEAF2.fullmatch(text)
    if m:
        n = int(m.group("n"))
        less = "less" in text.lower()
        return {"fact": "f.mins_since_sim_swap",
                "op": "lt" if less else "gt", "value": n}
    m = _OUTCOUNT_LEAF.fullmatch(text)
    if m:
        n, w = int(m.group("n")), int(m.group("w"))
        if w not in (10, 15, 20, 25, 30):
            raise CompilationError(f"out_count window {w} undefined")
        return {"fact": f"f.out_count_{w}m", "op": "gte", "value": n}
    # “the amount is at least 50000 Taka” → event.amount gte 50000
    m = re.search(r"\bamount\b", text, re.IGNORECASE)
    if m and re.search(r"\b(?:at least|\d+ or more|\d+ or less|"
                       r"more than \d+|less than \d+)\b", text,
                       re.IGNORECASE):
        for pat, op in _BOUNDARY_TABLE:
            bm = re.search(pat, text, re.IGNORECASE)
            if bm:
                v = int(bm.group("v"))
                phrase = text[:bm.start()].strip(" ,.")
                if re.search(r"\bamount\b", phrase, re.IGNORECASE):
                    return {"fact": "event.amount", "op": op, "value": v}
    return None

# ---------------------------------------------------------------------------
# Wire the specialists into the Compiler class via a monkey-patch-free
# mixin method: replace _parse_comparison to try specialists first.
# ---------------------------------------------------------------------------
_orig_parse_comparison = None


def _pc(self, text: str) -> dict:
    text = _norm(text).strip(" .,;")
    leaf = _leaf_specialists(text)
    if leaf is not None:
        return leaf
    return _orig_parse_comparison(self, text)


def _wire():
    global _orig_parse_comparison
    _orig_parse_comparison = Compiler._parse_comparison
    Compiler._parse_comparison = _pc


_wire()

# ---------------------------------------------------------------------------
# Guard: never split “X or less / or more / or fewer / or equal” as a
# Boolean “or”. These are boundary words, not disjunctions.
# ---------------------------------------------------------------------------
_OR_BOUNDARY = re.compile(
    r"\bor\s+(?:less|more|fewer|equal)\b", re.IGNORECASE)

_ORIG_SPLIT_TOP = Compiler._split_top if hasattr(Compiler, "_split_top") else None


def _split_top_safe(self, text: str, pattern: str) -> list[str]:
    """Split at top-level pattern, but never inside boundary phrases like
    “60 minutes ago or less” (those are not disjunctions)."""
    # Blanket boundary fragments with a placeholder before splitting.
    stash: list[str] = []

    def _blank(m):
        stash.append(m.group(0))
        return f"\x00{len(stash) - 1}\x00"

    guarded = _OR_BOUNDARY.sub(_blank, text)
    parts = _ORIG_SPLIT_TOP(self, guarded, pattern)
    return [part.replace(f"\x00", "") and
            _restore(part, stash) for part in parts]


def _restore(part: str, stash: list[str]) -> str:
    def rb(m):
        return stash[int(m.group(1))]
    return re.sub(r"\x00(\d+)\x00", rb, part)


if _ORIG_SPLIT_TOP is not None:
    Compiler._split_top = _split_top_safe

# ---------------------------------------------------------------------------
# Patch _leaf_specialists: consult the specialists table first (failed
# logins etc.) and recognise “is_new” phrasings.
# ---------------------------------------------------------------------------
_ISNEW_LEAF = re.compile(
    r"(?:it'?s |this is )?a transfer to a payee (?:this customer |they )?"
    r"(?:has |have )?never paid before", re.IGNORECASE)
_ISNEW_LEAF2 = re.compile(
    r"(?:it'?s |this is )?a transfer to a payee (?:this customer |they )?"
    r"has n[o']t paid before|to a payee they have never paid before",
    re.IGNORECASE)
_ISNEW_LEAF3 = re.compile(
    r"(?:the )?payee (?:is|was) new\b", re.IGNORECASE)


def _leaf_specialists_v2(text: str) -> dict | None:
    m = _ISNEW_LEAF.fullmatch(text) or _ISNEW_LEAF2.fullmatch(text) \
        or _ISNEW_LEAF3.fullmatch(text)
    if m:
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    for rx, builder in _LEAF_SPECIALISTS:
        m = rx.fullmatch(text)
        if m:
            return builder(m)
    return _leaf_specialists(text)


_leaf_specialists_global = _leaf_specialists_v2


def _pc2(self, text: str) -> dict:
    text = _norm(text).strip(" .,;")
    leaf = _leaf_specialists_v2(text)
    if leaf is not None:
        return leaf
    return _orig_parse_comparison(self, text)


Compiler._parse_comparison = _pc2

# ---------------------------------------------------------------------------
# Robust out-count leaf: “this account already made at least 1 outgoing
# payment (a transfer, MFS cash-out, card payment or bill payment) in the
# 10 minutes before this one” → f.out_count_10m gte 1. Generic over the
# desk's free wording of the four kinds.
# ---------------------------------------------------------------------------
_OUTCOUNT_V2 = re.compile(
    r"(?P<subj>the (?:account|customer)|this account|this customer)? ?"
    r"(?P<quant>at least|more than|no more than|fewer than)? ?"
    r"(?P<n>\d+)\s*(?:or more|or less)? "
    r"(?P<what>outgoing payments?|payments?|transfers?|cash-?outs?|"
    r"card payments?|bill payments?|card payments or bill payments)"
    r"(?:\s*\([^)]*\))?"
    r"(?:\s+of the same account|\s+from this account|\s+from the same "
    r"account)?"
    r"(?:,? whose time is|,? whose ts is)? in the (?P<w>\d+) minutes? "
    r"before (?:this|the) (?:event|one|payment|transfer)?"
    r"(?: \(both ends of the window included\))?", re.IGNORECASE)

_SIMSWAP_V2 = re.compile(
    r"(?:(?:the customer'?s?|their|the customer has|has) )?"
    r"(?:latest |last |most recent )?SIM (?:swap|card) "
    r"(?:was |happened |occurred )?(?P<n>\d+) minutes? ago "
    r"(?P<bound>or less|or more|or fewer)", re.IGNORECASE)
_SIMSWAP_V2_REV = re.compile(
    r"(?:(?:the customer'?s?|their) )?(?:latest |last )?SIM swap "
    r"(?:was |happened )?(?P<n>\d+) minutes? ago or less", re.IGNORECASE)


def _leaf_specialists_v3(text: str) -> dict | None:
    m = _SIMSWAP_V2.fullmatch(text) or _SIMSWAP_V2_REV.fullmatch(text)
    if m:
        n = int(m.group("n"))
        bound = (m.groupdict().get("bound") or "or less").lower()
        op = "lte" if bound in ("or less", "or fewer") else "gte"
        return {"fact": "f.mins_since_sim_swap", "op": op, "value": n}
    m = _OUTCOUNT_V2.fullmatch(text)
    if m:
        n, w = int(m.group("n")), int(m.group("w"))
        quant = (m.group("quant") or "").lower()
        if w not in (10, 15, 20, 25, 30):
            raise CompilationError(f"out_count window {w} undefined")
        op = "gte" if (quant in ("", "at least") or not quant) else "gt"
        return {"fact": f"f.out_count_{w}m", "op": op, "value": n}
    return _leaf_specialists_v2(text)


def _pc3(self, text: str) -> dict:
    text = _norm(text).strip(" .,;")
    leaf = _leaf_specialists_v3(text)
    if leaf is not None:
        return leaf
    return _orig_parse_comparison(self, text)


Compiler._parse_comparison = _pc3

# ---------------------------------------------------------------------------
# Final leaf layer: tolerant, grammar-driven leaf matcher covering the
# §1.7 phrasings for every keyword family.
# ---------------------------------------------------------------------------
_OUTCOUNT_V3 = re.compile(
    r"(?:(?:this|that|the) (?:account|customer)\s+)?"
    r"(?:(?:already|previously)\s+)?"
    r"(?:(?:made|sent|did|has made|has sent)\s+)?"
    r"(?:(?:at least|more than)\s+)?(?P<n>\d+)\s*(?:or more\s+)?"
    r"(?:outgoing\s+)?payments?\s*(?:\([^)]*\))?"
    r"(?:\s+(?:of|from) the same account)?"
    r"(?:\s*,?\s*whose time is)?\s+in the (?P<w>\d+) minutes? before "
    r"(?:this|the) (?:event|one|payment)?"
    r"(?:\s*\(both ends of the window included\))?", re.IGNORECASE)

_SIMSWAP_V3 = re.compile(
    r"(?:(?:the customer'?s?|their|his|her)\s+)?"
    r"(?:latest\s+|last\s+|most recent\s+)?"
    r"SIM\s+(?:swap|card)?\s*"
    r"(?:was\s+swapped|was|happened|occurred)?\s*"
    r"(?:(?P<n>\d+)\s*minutes?\s+ago\s+"
    r"(?P<bound>or less|or more|or fewer))"
    r"|(?:(?P<n2>\d+)\s+minutes?\s+ago\s+or less\s+"
    r"(?:since|after)\s+(?:the\s+)?(?:customer'?s?\s+)?SIM\s+swap)"
    r"|(?:was swapped\s+(?P<n3>\d+)\s+minutes?\s+ago\s+or less)", re.IGNORECASE)

_FAILED_LOGIN_V2 = re.compile(
    r"(?:the\s+)?(?:customer|account holder)\s+(?:has\s+)?"
    r"(?:failed to log in|failed logins|failed log-ins)\s+"
    r"(?:(?P<al>at least\s+)?(?P<n>\d+)\s*(?:or more)?\s+times?\s+)?"
    r"in the (?P<w>\d+) minutes? before(?:\s+this|\s+the)?"
    r"(?:\s+event|\s+one)?", re.IGNORECASE)


def _leaf_specialists_final(text: str) -> dict | None:
    m = _SIMSWAP_V3.fullmatch(text)
    if m:
        n = int(m.group("n") or m.group("n2") or m.group("n3"))
        bound = (m.group("bound") or "or less").lower()
        op = "lte" if bound in ("or less", "or fewer") else "gte"
        return {"fact": "f.mins_since_sim_swap", "op": op, "value": n}
    m = _OUTCOUNT_V3.fullmatch(text)
    if m:
        n, w = int(m.group("n")), int(m.group("w"))
        if w not in (10, 15, 20, 25, 30):
            raise CompilationError(f"out_count window {w} undefined")
        return {"fact": f"f.out_count_{w}m", "op": "gte", "value": n}
    m = _FAILED_LOGIN_V2.fullmatch(text)
    if m:
        n = int(m.group("n")) if m.group("n") else None
        w = int(m.group("w"))
        if w not in (20, 30, 45, 60):
            raise CompilationError(f"failed_logins window {w} undefined")
        if n is None:
            raise CompilationError("failed-login count missing")
        return {"fact": f"f.failed_logins_{w}m", "op": "gte", "value": n}
    return _leaf_specialists_v3(text)


def _pc_final(self, text: str) -> dict:
    text = _norm(text).strip(" .,;")
    leaf = _leaf_specialists_final(text)
    if leaf is not None:
        return leaf
    return _orig_parse_comparison(self, text)


Compiler._parse_comparison = _pc_final
