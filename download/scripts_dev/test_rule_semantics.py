"""P1: rule evaluation semantics (§1.3–1.5) + built-in facts (§2).

Direct AST tests of the deterministic engine — no compiler involved:
- 9 operators with strict JSON types (bool vs number, strings exact)
- missing / null / unknown facts are false for every op except is_missing
- not around a missing-fact leaf is TRUE (spec's explicit intent)
- empty all is true; empty any is false; empty in is false, not_in true
- contains_any: NFC + lower-case substring; empty array false
- evaluation order: priority asc, tie by id code-point asc
- disabled rules skipped; stop rules end evaluation; non-matching stop
  rules have no effect
- numbers may exceed 32 bits
"""
from __future__ import annotations

import sys

from night_watch.rules import (CompiledRule, CompiledRuleset, eval_leaf,
                               eval_condition, evaluate_ruleset)

FAILURES: list[str] = []


def expect(name: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


def leaf(fact: str, op: str, value) -> dict:
    return {"fact": fact, "op": op, "value": value}


def run() -> None:
    # ---- operators, strict types -------------------------------------
    expect("eq int", eval_leaf(5, True, "eq", 5), True)
    expect("eq float-int", eval_leaf(5.0, True, "eq", 5), True)
    expect("eq bool-vs-1 (types differ)", eval_leaf(True, True, "eq", 1),
           False)
    expect("neq bool-vs-1 (types differ: false)",
           eval_leaf(True, True, "neq", 1), False)
    expect("eq string exact", eval_leaf("Cash", True, "eq", "Cash"), True)
    expect("eq string case", eval_leaf("cash", True, "eq", "Cash"), False)
    expect("neq string", eval_leaf("BDT", True, "neq", "BDT"), False)
    expect("gt number", eval_leaf(101, True, "gt", 100), True)
    expect("gt at equal", eval_leaf(100, True, "gt", 100), False)
    expect("gte at equal", eval_leaf(100, True, "gte", 100), True)
    expect("lt", eval_leaf(99, True, "lt", 100), True)
    expect("lte at equal", eval_leaf(100, True, "lte", 100), True)
    expect("gt on string fact (false)", eval_leaf("100", True, "gt", 5),
           False)
    expect("gt bool fact (false)", eval_leaf(True, True, "gt", 0), False)
    expect("numbers beyond 32 bits", eval_leaf(10**12, True, "gte",
                                               10**12), True)

    # ---- missing / null -------------------------------------------------
    expect("eq missing", eval_leaf(None, False, "eq", 5), False)
    expect("neq missing is FALSE (spec)", eval_leaf(None, False, "neq", 5),
           False)
    expect("not_in missing is FALSE", eval_leaf(None, False, "not_in",
                                                 [1]), False)
    expect("is_missing on missing", eval_leaf(None, False, "is_missing",
                                               None), True)
    expect("is_missing on null value", eval_leaf(None, True, "is_missing",
                                                  None), True)
    expect("is_missing on present", eval_leaf(5, True, "is_missing", None),
           False)
    expect("eq null value", eval_leaf(5, True, "eq", None), False)

    # not around missing leaf flips false->true (spec intent)
    cond = {"not": leaf("event.memo", "eq", "x")}
    expect("not(missing eq) is TRUE", eval_condition(cond, {}, set()),
           True)

    # ---- in / not_in ------------------------------------------------------
    expect("in", eval_leaf("BD", True, "in", ["BD", "IN"]), True)
    expect("in empty array", eval_leaf("BD", True, "in", []), False)
    expect("not_in empty array", eval_leaf("BD", True, "not_in", []),
           True)
    expect("in type-mismatched elements", eval_leaf(5, True, "in",
                                                     ["5", 6]), False)
    expect("in bool element", eval_leaf(True, True, "in", [True]), True)

    # ---- contains_any: NFC + lowercase substring -------------------------
    expect("contains_any basic", eval_leaf("Cash OUT today", True,
                                           "contains_any", ["cash"]),
           True)
    expect("contains_any NFC", eval_leaf("cafe\u0301", True,
                                          "contains_any",
                                          ["caf\u00e9"]), True)
    expect("contains_any empty array", eval_leaf("x", True,
                                                  "contains_any", []),
           False)
    expect("contains_any on non-string fact", eval_leaf(100, True,
                                                        "contains_any",
                                                        ["1"]), False)
    expect("contains_any empty-string element matches",
           eval_leaf("anything", True, "contains_any", [""]), True)

    # ---- boolean forms ----------------------------------------------------
    expect("empty all is true", eval_condition({"all": []}, {}, set()),
           True)
    expect("empty any is false", eval_condition({"any": []}, {}, set()),
           False)

    # ---- evaluation order, ties, stop, disabled ---------------------------
    def rule(rid: str, prio: int, when, then_dec="APPROVE",
             reason="NONE", enabled=True, stop=False, freeze=False):
        return CompiledRule(rid, prio, enabled, when,
                            {"decision": then_dec, "reason": reason,
                             "freeze": freeze}, stop)

    rs = CompiledRuleset("T", {"decision": "DECLINE", "reason": "NONE"},
                         [rule("B", 20, leaf("event.amount", "gte", 0),
                               "HOLD", "CARD_TESTING"),
                          rule("A", 10, leaf("event.amount", "gte", 0),
                               "APPROVE", "NONE")])
    facts = {"event.amount": 5}
    d, r, matched, _, _, _ = evaluate_ruleset(rs, facts, set())
    expect("priority order (A first; later matches append)",
           (d, matched), ("APPROVE", ["A", "B"]))

    # tie by id code-point ascending
    rs = CompiledRuleset("T", {"decision": "DECLINE", "reason": "NONE"},
                         [rule("R-b", 10, leaf("event.amount", "gte", 0),
                               "HOLD", "CARD_TESTING"),
                          rule("R-a", 10, leaf("event.amount", "gte", 0),
                               "APPROVE", "NONE")])
    d, r, matched, _, _, _ = evaluate_ruleset(rs, facts, set())
    expect("tie by id code-point (R-a < R-b)",
           (d, matched), ("APPROVE", ["R-a", "R-b"]))

    # stop ends evaluation; later rules not evaluated/matched
    rs = CompiledRuleset("T", {"decision": "DECLINE", "reason": "NONE"},
                         [rule("S", 5, leaf("event.amount", "gte", 0),
                               "DECLINE", "MULE_ACTIVITY", stop=True),
                          rule("L", 50, leaf("event.amount", "gte", 0),
                               "APPROVE", "NONE")])
    d, r, matched, _, _, _ = evaluate_ruleset(rs, facts, set())
    expect("stop rule ends evaluation",
           (d, r, matched),
           ("DECLINE", ["MULE_ACTIVITY"], ["S"]))

    # non-matching stop rule has no effect
    rs = CompiledRuleset("T", {"decision": "DECLINE", "reason": "NONE"},
                         [rule("S", 5, leaf("event.amount", "gte", 9999),
                               "DECLINE", "MULE_ACTIVITY", stop=True),
                          rule("L", 50, leaf("event.amount", "gte", 0),
                               "APPROVE", "NONE")])
    d, r, matched, _, _, _ = evaluate_ruleset(rs, facts, set())
    expect("non-matching stop has no effect", (d, matched),
           ("APPROVE", ["L"]))

    # disabled rules skipped completely
    rs = CompiledRuleset("T", {"decision": "DECLINE", "reason": "NONE"},
                         [rule("D", 1, leaf("event.amount", "gte", 0),
                               "DECLINE", "MULE_ACTIVITY", enabled=False,
                               stop=True),
                          rule("E", 2, leaf("event.amount", "gte", 0),
                               "APPROVE", "NONE")])
    d, r, matched, _, _, _ = evaluate_ruleset(rs, facts, set())
    expect("disabled rule skipped", (d, matched), ("APPROVE", ["E"]))

    # default when nothing matches
    rs = CompiledRuleset("T", {"decision": "HOLD", "reason": "NONE"},
                         [rule("X", 1, leaf("event.amount", "gte", 9999))])
    d, r, matched, _, _, _ = evaluate_ruleset(rs, facts, set())
    expect("default applies", (d, r, matched), ("HOLD", ["NONE"], []))

    # unknown fact counts as missing
    d, r, matched, _, _, _ = evaluate_ruleset(
        rs, {"event.amount": 5} | {"unknown.risk_score": 7},
        {"unknown.risk_score"})
    expect("unknown fact is missing -> false", (d, matched),
           ("HOLD", []))


run()
print()
if FAILURES:
    print(f"RULE SEMANTICS FAILURES: {len(FAILURES)}")
    for f in FAILURES:
        print("  -", f)
    sys.exit(1)
print("RULE EVALUATION SEMANTICS: ALL PASS")
sys.exit(0)
