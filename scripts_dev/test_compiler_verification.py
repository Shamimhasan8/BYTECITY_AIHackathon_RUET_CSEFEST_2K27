"""P2: semantic policy-compiler verification (§1.7 conventions).

Every test compiles an independent paraphrase (not the Night 0 texts) and
compares the AST with a hand-written expected AST:
- condition-first AND outcome-first rules
- thresholds gte/gt/lte/lt ("or more", "at least", "or less",
  "no more than", "more than", "less than") — each verified at runtime
  below/equal/above
- quoted strings with case, spacing and Bangla kept
- enums in plain words ("sent by RTGS", "elderly customers")
- neq / not / is_missing / lists / contains_any wordings
- nested groups: both...and, either...or, spoken lists, it-is-not-the-case
- outcomes: all reasons, freeze, stop true/false
- unknown facts / untranslatable text -> CompilationError (the 422 path)
"""
from __future__ import annotations

import sys

from night_watch.compiler import Compiler, CompilationError
from night_watch.rules import eval_condition

FAILURES: list[str] = []


def compile_text(text: str, rid="T-1", prio=10, enabled=True):
    c = Compiler()
    return c.compile_rule({"id": rid, "priority": prio, "enabled": enabled,
                           "text": text})


def expect_ast(name: str, text: str, want_when: dict, want_then: dict,
               want_stop: bool) -> None:
    try:
        got = compile_text(text)
    except Exception as e:  # noqa: BLE001
        FAILURES.append(f"{name}: raised {e!r}")
        print(f"FAIL {name}: raised {e!r}")
        return
    ok_when = got.when == want_when
    ok_then = (got.then["decision"] == want_then["decision"]
               and got.then["reason"] == want_then["reason"]
               and got.then.get("freeze", False) ==
               want_then.get("freeze", False))
    ok_stop = got.stop == want_stop
    if ok_when and ok_then and ok_stop:
        print(f"ok   {name}")
    else:
        FAILURES.append(f"{name}")
        print(f"FAIL {name}")
        print(f"     when got: {got.when}")
        print(f"     when want:{want_when}")
        print(f"     then: {got.then} stop: {got.stop} "
              f"(want {want_then} {want_stop})")


def expect(name: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


def expect_fail(name: str, text: str) -> None:
    try:
        compile_text(text)
    except CompilationError:
        print(f"ok   {name} (correctly rejected)")
        return
    except Exception as e:  # noqa: BLE001
        FAILURES.append(f"{name}: wrong error {e!r}")
        print(f"FAIL {name}: wrong error {e!r}")
        return
    FAILURES.append(f"{name}: compiled but must be rejected")
    print(f"FAIL {name}: compiled but must be rejected")


def run() -> None:
    # ---- thresholds: runtime below/equal/above ---------------------------
    def leaf_threshold(op: str, v: int):
        return lambda x: eval_condition(
            {"fact": "event.amount", "op": op, "value": v},
            {"event.amount": x}, set())

    gte = leaf_threshold("gte", 100)
    gt = leaf_threshold("gt", 100)
    lte = leaf_threshold("lte", 100)
    lt = leaf_threshold("lt", 100)
    for name, fn, below, equal, above in (
            ("gte", gte, False, True, True),
            ("gt", gt, False, False, True),
            ("lte", lte, True, True, False),
            ("lt", lt, True, False, False)):
        got = (fn(99), fn(100), fn(101))
        want = (below, equal, above)
        if got == want:
            print(f"ok   threshold {name} below/equal/above")
        else:
            FAILURES.append(f"threshold {name}")
            print(f"FAIL threshold {name}: {got} want {want}")

    # ---- condition-first, multiple conventions --------------------------
    expect_ast(
        "gte 'or more' (condition-first)",
        "When the amount is 5000 Taka or more, approve it with no fraud "
        "reason, and keep checking the rest.",
        {"fact": "event.amount", "op": "gte", "value": 5000},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    expect_ast(
        "gte 'at least' (outcome-first)",
        "Decline it as mule activity and freeze the account if the amount "
        "is at least 300 Taka. Don't check any further rules.",
        {"fact": "event.amount", "op": "gte", "value": 300},
        {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True},
        True)

    expect_ast(
        "lte 'or less'",
        "If the amount is 200 Taka or less, approve it with no fraud "
        "reason, and keep checking the rest.",
        {"fact": "event.amount", "op": "lte", "value": 200},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    expect_ast(
        "lte 'no more than'",
        "If the amount is no more than 200 Taka, approve it with no fraud "
        "reason, and keep checking the rest.",
        {"fact": "event.amount", "op": "lte", "value": 200},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    expect_ast(
        "gt 'more than'",
        "If the amount is more than 200 Taka, hold it for the analysts as "
        "a social engineering scam, and keep checking the rest.",
        {"fact": "event.amount", "op": "gt", "value": 200},
        {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM"}, False)

    expect_ast(
        "lt 'less than' (outcome-first)",
        "Approve it with no fraud reason when the amount is less than 7 "
        "Taka, and keep checking the rest.",
        {"fact": "event.amount", "op": "lt", "value": 7},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    # ---- quoted strings / eq / neq / memo ---------------------------------
    expect_ast(
        "eq string with case and Bangla kept",
        "If the memo equals the string \"টাকা পাঠান\" hold it for the "
        "analysts as a dormant reactivation, and keep checking the rest.",
        {"fact": "event.memo", "op": "eq", "value": "টাকা পাঠান"},
        {"decision": "HOLD", "reason": "DORMANT_REACTIVATION"}, False)

    expect_ast(
        "neq 'is not equal to'",
        "If the memo is not equal to the string \"Salary\" approve it with "
        "no fraud reason, and keep checking the rest.",
        {"fact": "event.memo", "op": "neq", "value": "Salary"},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    expect_ast(
        "neq 'is something other than'",
        "If the memo is something other than the string \"Rent\" hold it "
        "for the analysts as card testing, and keep checking the rest.",
        {"fact": "event.memo", "op": "neq", "value": "Rent"},
        {"decision": "HOLD", "reason": "CARD_TESTING"}, False)

    # ---- enum field, plain words ------------------------------------------
    expect_ast(
        "eq rail 'sent by RTGS'",
        "If the transfer was sent by RTGS, approve it with no fraud reason, "
        "and keep checking the rest.",
        {"fact": "event.rail", "op": "eq", "value": "RTGS"},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    expect_ast(
        "eq segment 'elderly customers'",
        "When the customer is one of the elderly customers, hold it for "
        "the analysts as an account takeover, and keep checking the rest.",
        {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"},
        {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"}, False)

    # ---- is_missing --------------------------------------------------------
    expect_ast(
        "is_missing 'is missing or null'",
        "If the memo is missing or null, decline it as mule activity, and "
        "keep checking the rest.",
        {"fact": "event.memo", "op": "is_missing", "value": None},
        {"decision": "DECLINE", "reason": "MULE_ACTIVITY"}, False)

    # ---- lists --------------------------------------------------------------
    expect_ast(
        "in 'is one of these'",
        "If the merchant's country is one of these: \"BD\", \"IN\", \"PK\", "
        "approve it with no fraud reason, and keep checking the rest.",
        {"fact": "event.merchant.country", "op": "in",
         "value": ["BD", "IN", "PK"]},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    expect_ast(
        "not_in 'is none of these' (single element)",
        "If the merchant's country is none of these: \"BD\", hold it for "
        "the analysts as card testing, and keep checking the rest.",
        {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]},
        {"decision": "HOLD", "reason": "CARD_TESTING"}, False)

    expect_ast(
        "contains_any ignoring case",
        "If the memo contains any of these, ignoring case: \"urgent\", "
        "\"OTP\", decline it as a social engineering scam, and keep "
        "checking the rest.",
        {"fact": "event.memo", "op": "contains_any",
         "value": ["urgent", "OTP"]},
        {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM"},
        False)

    # ---- nested groups -------------------------------------------------------
    expect_ast(
        "both...and group",
        "If both the amount is more than 5000 Taka and the customer's "
        "available balance is at least 10000 Taka, decline it as mule "
        "activity, and keep checking the rest.",
        {"all": [
            {"fact": "event.amount", "op": "gt", "value": 5000},
            {"fact": "account.balance", "op": "gte", "value": 10000}]},
        {"decision": "DECLINE", "reason": "MULE_ACTIVITY"}, False)

    expect_ast(
        "either...or group",
        "When either the amount is at least 1000 Taka or the memo is "
        "missing or null, hold it for the analysts as an account "
        "takeover, and keep checking the rest.",
        {"any": [
            {"fact": "event.amount", "op": "gte", "value": 1000},
            {"fact": "event.memo", "op": "is_missing", "value": None}]},
        {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"}, False)

    expect_ast(
        "spoken list 'three things'",
        "All of these come together: the amount is more than 900 Taka, "
        "the memo equals the string \"bonus\", and the merchant's category "
        "is one of these: \"GROCERY\", \"FUEL\". Then decline it as card "
        "testing and don't check any further rules.",
        {"all": [
            {"fact": "event.amount", "op": "gt", "value": 900},
            {"fact": "event.memo", "op": "eq", "value": "bonus"},
            {"fact": "event.merchant.category", "op": "in",
             "value": ["GROCERY", "FUEL"]}]},
        {"decision": "DECLINE", "reason": "CARD_TESTING"}, True)

    expect_ast(
        "not over a group",
        "If it is not the case that both the amount is at least 100 Taka "
        "and the memo equals the string \"ok\", decline it as mule "
        "activity, and keep checking the rest.",
        {"not": {"all": [
            {"fact": "event.amount", "op": "gte", "value": 100},
            {"fact": "event.memo", "op": "eq", "value": "ok"}]}},
        {"decision": "DECLINE", "reason": "MULE_ACTIVITY"}, False)

    # ---- features with windowed phrasing (independent paraphrases) -------
    expect_ast(
        "f.card_txn_15m paraphrase",
        "If this card was used for at least 3 earlier card payments in the "
        "15 minutes before this one, decline it as card testing and don't "
        "check any further rules.",
        {"fact": "f.card_txn_15m", "op": "gte", "value": 3},
        {"decision": "DECLINE", "reason": "CARD_TESTING"}, True)

    expect_ast(
        "f.out_count_20m paraphrase",
        "When the account has already made 4 or more outgoing payments "
        "(transfers, MFS cash-outs, card payments or bill payments) in the "
        "20 minutes before this event, hold it for the analysts as mule "
        "activity, and keep checking the rest.",
        {"fact": "f.out_count_20m", "op": "gte", "value": 4},
        {"decision": "HOLD", "reason": "MULE_ACTIVITY"}, False)

    expect_ast(
        "f.failed_logins_60m paraphrase",
        "If the customer has failed to log in 3 or more times in the 60 "
        "minutes before this event, hold it for the analysts as an "
        "account takeover, and keep checking the rest.",
        {"fact": "f.failed_logins_60m", "op": "gte", "value": 3},
        {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"}, False)

    expect_ast(
        "f.mins_since_reset paraphrase",
        "If at least 30 minutes have passed since the customer's last "
        "password reset, approve it with no fraud reason, and keep "
        "checking the rest.",
        {"fact": "f.mins_since_reset", "op": "gte", "value": 30},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    # ---- type mismatch declared by the desk --------------------------------
    expect_ast(
        "typed number value",
        "If the payee being new equals the number 1, decline it as mule "
        "activity, and keep checking the rest.",
        {"fact": "counterparty.is_new", "op": "eq", "value": 1},
        {"decision": "DECLINE", "reason": "MULE_ACTIVITY"}, False)

    expect_ast(
        "typed string value",
        "If the merchant's country equals the string \"7000\", hold it "
        "for the analysts as card testing, and keep checking the rest.",
        {"fact": "event.merchant.country", "op": "eq", "value": "7000"},
        {"decision": "HOLD", "reason": "CARD_TESTING"}, False)

    # ---- booleans ------------------------------------------------------------
    expect_ast(
        "boolean false value",
        "If the login worked is false, approve it with no fraud reason, "
        "and keep checking the rest.",
        {"fact": "event.success", "op": "eq", "value": False},
        {"decision": "APPROVE", "reason": "NONE"}, False)

    # ---- undefined facts: NOT compilation failures (§1.6 item 5) --------
    # An undefined risk score reads a MISSING fact: the leaf is false for
    # every operator except is_missing; a surrounding not flips it.
    expect_ast(
        "undefined fact (risk score) compiles",
        "If the customer's risk score is at least 700, decline it "
        "as mule activity, and keep checking the rest.",
        {"fact": "__unknown.the customer's risk score", "op": "gte",
         "value": 700},
        {"decision": "DECLINE", "reason": "MULE_ACTIVITY"}, False)
    # the minted unknown fact evaluates as missing
    un = compile_text(
        "If the customer's risk score is at least 700, decline it as "
        "mule activity, and keep checking the rest.")
    expect("undefined fact evaluates as missing (leaf false)",
           eval_condition(un.when, {}, set()), False)
    neg = compile_text(
        "If it is not the case that the customer's risk score is at "
        "least 700, approve it with no fraud reason, and keep checking "
        "the rest.")
    expect("not(unknown >= 700) is TRUE (missing flips via not)",
           eval_condition(neg.when, {}, set()), True)

    # ---- rejections (the genuine 422 path) ------------------------------
    expect_fail("no decision word",
                "If the amount is at least 100 Taka, then it is blocked.")
    expect_fail("gibberish",
                "Blorpsnarf the wobbling frumious bandersnatch, "
                "callooh callay.")


run()
print()
if FAILURES:
    print(f"COMPILER VERIFICATION FAILURES: {len(FAILURES)}")
    for f in FAILURES:
        print("  -", f)
    sys.exit(1)
print("COMPILER VERIFICATION: ALL PASS")
sys.exit(0)
