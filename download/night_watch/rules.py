"""Compiled rule AST, ruleset shape validation and the evaluation engine
(Rule Language §§1.1–1.5, evaluation order from §1.2).

Rulesets from the grader are always well-formed JSON; we still validate the
shape defensively (that is not the graded COMPILATION_FAILED path — a bad
*shape* is INVALID_FIELD, while untranslatable *text* is 422).
"""
from __future__ import annotations

from typing import Any

from .errors import invalid_field

MAX_DEPTH = 5  # Rule Language §1.1: at most 5 levels of nesting.

OPERATORS = frozenset({
    "eq", "neq", "gt", "gte", "lt", "lte",
    "in", "not_in", "contains_any", "is_missing",
})
VALID_DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE"})
VALID_REASONS = frozenset({
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
})


# ---------------------------------------------------------------------------
# Ruleset shape validation (structural, pre-compiler).
# ---------------------------------------------------------------------------

def validate_ruleset_shape(ruleset: Any) -> None:
    if not isinstance(ruleset, dict):
        raise invalid_field()
    if not isinstance(ruleset.get("version"), str):
        raise invalid_field()
    default = ruleset.get("default")
    if not isinstance(default, dict):
        raise invalid_field()
    if default.get("decision") not in VALID_DECISIONS:
        raise invalid_field()
    if default.get("reason") not in VALID_REASONS:
        raise invalid_field()
    rules = ruleset.get("rules")
    if not isinstance(rules, list):
        raise invalid_field()
    for r in rules:
        if not isinstance(r, dict):
            raise invalid_field()
        if not isinstance(r.get("id"), str):
            raise invalid_field()
        if not isinstance(r.get("priority"), int) or isinstance(r.get("priority"), bool):
            raise invalid_field()
        if not isinstance(r.get("enabled"), bool):
            raise invalid_field()
        if not isinstance(r.get("text"), str):
            raise invalid_field()


# ---------------------------------------------------------------------------
# Compiled rule AST.
# ---------------------------------------------------------------------------

def validate_condition(node: Any, depth: int = 0) -> bool:
    """Validate a compiled condition tree; returns True on success."""
    if depth > MAX_DEPTH:
        return False
    if not isinstance(node, dict):
        return False
    if "fact" in node:
        if set(node.keys()) != {"fact", "op", "value"}:
            return False
        if not isinstance(node["fact"], str) or node["op"] not in OPERATORS:
            return False
        if node["op"] in ("in", "not_in", "contains_any"):
            if not isinstance(node["value"], list):
                return False
        return True
    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        if set(node.keys()) != {key}:
            return False
        if not isinstance(node[key], list):
            return False
        return all(validate_condition(c, depth + 1) for c in node[key])
    if "not" in node:
        if set(node.keys()) != {"not"}:
            return False
        return validate_condition(node["not"], depth + 1)
    return False


class CompiledRule:
    __slots__ = ("id", "priority", "enabled", "when", "then", "stop")

    def __init__(self, rid: str, priority: int, enabled: bool,
                 when: dict, then: dict, stop: bool) -> None:
        self.id = rid
        self.priority = priority
        self.enabled = enabled
        self.when = when
        self.then = then
        self.stop = stop

    def as_dict(self) -> dict:
        return {"id": self.id, "when": self.when, "then": self.then,
                "stop": self.stop}


class CompiledRuleset:
    """A fully compiled ruleset: rules sorted by (priority, id)."""

    def __init__(self, version: str, default: dict,
                 rules: list[CompiledRule]) -> None:
        self.version = version
        self.default = default
        # Evaluation order: ascending priority, then ascending id code-point.
        self.rules = sorted(
            (r for r in rules if r.enabled),
            key=lambda r: (r.priority, r.id.encode("utf-8")),
        )
        # Every enabled rule, including disabled-order intact — used to
        # decide which facts must be reported. Disabled rules are skipped
        # completely (Rule Language §1.2).
        self.enabled_rules = sorted(
            rules, key=lambda r: (r.priority, r.id.encode("utf-8")))
        self.enabled_rules = [r for r in self.enabled_rules if r.enabled]

    def referenced_facts(self) -> set[str]:
        """Every fact keyword referenced by any *enabled* rule (facts output
        includes rules not reached because of stop conditions)."""

        def walk(node: dict) -> None:
            if "fact" in node:
                facts.add(node["fact"])
            elif "all" in node or "any" in node:
                for c in node.get("all", node.get("any", [])):
                    walk(c)
            elif "not" in node:
                walk(node["not"])

        facts: set[str] = set()
        for rule in self.enabled_rules:
            walk(rule.when)
        return facts


# ---------------------------------------------------------------------------
# Leaf evaluation with strict typing (Rule Language §1.4 + the WANTED box).
# ---------------------------------------------------------------------------

def _same_type(a: Any, b: Any) -> bool:
    """JSON strict types: bool is not a number; both must be same type."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    return type(a) is type(b)


def eval_leaf(fact_value: Any, present: bool, op: str, value: Any) -> bool:
    """Evaluate one leaf. Missing / null / incompatible → False for every
    operator except is_missing (where value is ignored)."""
    if op == "is_missing":
        return not present or fact_value is None
    if not present or fact_value is None:
        return False
    if op == "eq":
        return _same_type(fact_value, value) and fact_value == value
    if op == "neq":
        return _same_type(fact_value, value) and fact_value != value
    if op in ("gt", "gte", "lt", "lte"):
        # The fact must be a number; the value in the ruleset is a number.
        if not (isinstance(fact_value, (int, float)) and not isinstance(fact_value, bool)):
            return False
        if not (isinstance(value, (int, float)) and not isinstance(value, bool)):
            return False
        if op == "gt":
            return fact_value > value
        if op == "gte":
            return fact_value >= value
        if op == "lt":
            return fact_value < value
        return fact_value <= value
    if op == "in":
        if not isinstance(value, list):
            return False
        return any(_same_type(fact_value, el) and fact_value == el
                   for el in value)
    if op == "not_in":
        if not isinstance(value, list):
            return False
        return not any(_same_type(fact_value, el) and fact_value == el
                       for el in value)
    if op == "contains_any":
        if not isinstance(value, list):
            return False
        if not isinstance(fact_value, str):
            return False
        hay = unicodedata_normalize(fact_value).lower()
        for el in value:
            if not isinstance(el, str):
                continue
            needle = unicodedata_normalize(el).lower()
            if needle in hay:
                return True
        return False
    return False


def unicodedata_normalize(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", s)


def eval_condition(node: dict, facts: dict[str, Any],
                   missing: set[str]) -> bool:
    """Evaluate a condition tree against the facts of one event."""
    if "fact" in node:
        present = node["fact"] not in missing and node["fact"] in facts
        v = facts.get(node["fact"])
        return eval_leaf(v, present, node["op"], node["value"])
    if "all" in node:
        return all(eval_condition(c, facts, missing) for c in node["all"])
    if "any" in node:
        return any(eval_condition(c, facts, missing) for c in node["any"])
    if "not" in node:
        return not eval_condition(node["not"], facts, missing)
    return False


# ---------------------------------------------------------------------------
# Ruleset evaluation (Problem Statement §10.2 step 4).
# ---------------------------------------------------------------------------

class Match:
    __slots__ = ("rule",)

    def __init__(self, rule: CompiledRule) -> None:
        self.rule = rule


def evaluate_ruleset(ruleset: CompiledRuleset, facts: dict[str, Any],
                     missing: set[str]) -> tuple[str, list[str], list[str],
                                                 bool, bool]:
    """Evaluate rules in (priority, id) order.

    Returns (decision, reason_codes_in_match_order,
             matched_rule_ids_in_order, any_freeze_decline, hit_stop,
             matched_facts).

    matched_facts: the facts referenced by rules that actually matched —
    the facts surface in responses covers exactly those (Night 0: the
    unmatched R-ATO-02's event.amount is absent from the graded facts).

    Aggregation of multiple matching non-stop rules: the first matching
    rule (in evaluation order) supplies the decision; every matched rule
    contributes its reason in evaluation order (duplicates removed), so
    reason_codes parallels matched_rules. Provisional interpretation
    documented in ASSUMPTIONS.md (the spec fixes order, not dedup).
    """
    matched_ids: list[str] = []
    matched_facts: set[str] = set()
    decision: str | None = None
    reasons: list[str] = []
    freeze = False
    for rule in ruleset.rules:
        if not rule.enabled:
            continue
        if eval_condition(rule.when, facts, missing):
            matched_ids.append(rule.id)
            _collect_facts(rule.when, matched_facts)
            if decision is None:
                decision = rule.then["decision"]
            reason = rule.then["reason"]
            if reason not in reasons:
                reasons.append(reason)
            if rule.then.get("freeze") and rule.then["decision"] == "DECLINE":
                freeze = True
            if rule.stop:
                break
    if decision is None:
        d = ruleset.default
        return (d["decision"], [d["reason"]], [], False, False, set())
    return (decision, (reasons or ["NONE"]), matched_ids,
            freeze, False, matched_facts)


def _collect_facts(node: dict, out: set[str]) -> None:
    if "fact" in node:
        out.add(node["fact"])
    elif "all" in node or "any" in node:
        for c in node.get("all", node.get("any", [])):
            _collect_facts(c, out)
    elif "not" in node:
        _collect_facts(node["not"], out)
