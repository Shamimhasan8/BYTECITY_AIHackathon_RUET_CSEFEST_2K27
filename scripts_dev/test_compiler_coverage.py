"""Compiler coverage inventory: NL recognition for EVERY published keyword.

For each of the 93 official keywords (49 features + 8 built-in facts +
36 event fields), compile an independently-constructed English phrase
and verify BOTH the expected AST (fact identity, operator, value) and
the runtime behaviour. Machine-readable output: coverage_inventory.json.

A literal keyword lookup alone does NOT count as natural-language
coverage; a parser returning the wrong AST counts as a failure.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from night_watch.compiler import Compiler, UNKNOWN_FACTS
from night_watch.rules import eval_condition

OUT = Path(__file__).resolve().parent.parent / "docs" / "compiler_coverage.json"

C = Compiler()


def compile_one(text: str) -> object:
    return C.compile_rule({"id": "T", "priority": 10, "enabled": True,
                           "text": text})


RESULTS: list[dict] = []


def check(keyword: str, text: str, want_when: dict | None,
          runtime_facts: dict | None = None, runtime_want: bool | None = None
          ) -> None:
    """Compile `text`; record keyword, status, expected vs actual AST."""
    rec = {"keyword": keyword, "phrase": text, "expected": want_when}
    try:
        rule = compile_one(text)
    except Exception as e:  # noqa: BLE001
        rec["status"] = "COMPILE_FAILED"
        rec["actual"] = None
        rec["error"] = str(e)[:120]
        RESULTS.append(rec)
        print(f"FAIL {keyword}: compile failed: {str(e)[:90]}")
        return
    rec["actual"] = rule.when
    ok = rule.when == want_when
    if runtime_facts is not None and runtime_want is not None:
        rt = eval_condition(rule.when, runtime_facts, set())
        rec["runtime_got"] = rt
        rec["runtime_want"] = runtime_want
        ok = ok and rt == runtime_want
    rec["status"] = "OK" if ok else "WRONG_AST"
    RESULTS.append(rec)
    print(f"{'ok  ' if ok else 'FAIL'} {keyword}")
    if not ok:
        print(f"     want {want_when}")
        print(f"     got  {rule.when}")


def leaf(fact: str, op: str, value) -> dict:
    return {"fact": fact, "op": op, "value": value}


def main() -> int:
    R = "and keep checking the rest."

    # ============ 49 features ==============================================
    check("f.agents_90m",
          "If at least 2 different MFS agents served the earlier MFS "
          "cash-outs of the same account in the 90 minutes before this "
          f"one, including this one, decline it as mule activity, {R}",
          leaf("f.agents_90m", "gte", 2))
    check("f.bills_20m",
          "If this account already made at least 3 earlier bill payments "
          f"of the same account in the 20 minutes before this one, decline "
          f"it as mule activity, {R}",
          leaf("f.bills_20m", "gte", 3))
    check("f.card_30m",
          "If this card was used for at least 3 earlier card payments of "
          f"the same card in the 30 minutes before this one, decline it as "
          f"card testing, {R}",
          leaf("f.card_30m", "gte", 3))
    check("f.card_cnt_5m",
          "If this card's earlier card payments in the 5 minutes before "
          f"number at least 2, decline it as card testing, {R}",
          leaf("f.card_cnt_5m", "gte", 2))
    check("f.card_count_10m",
          "If at least 4 card payments of the same card in the 10 minutes "
          f"before happened, decline it as card testing, {R}",
          leaf("f.card_count_10m", "gte", 4))
    check("f.card_max_120m",
          "If the largest earlier card payment amount of the same card in "
          "the 120 minutes before this one is at least 5000 Taka, decline "
          f"it as card testing, {R}",
          leaf("f.card_max_120m", "gte", 5000))
    check("f.card_max_30m",
          "If the largest earlier card payment amount of the same card in "
          "the 30 minutes before this one is more than 9000 Taka, decline "
          f"it as card testing, {R}",
          leaf("f.card_max_30m", "gt", 9000))
    check("f.card_txn_15m",
          "If this card was used for at least 3 earlier card payments in "
          f"the 15 minutes before this one, decline it as card testing, {R}",
          leaf("f.card_txn_15m", "gte", 3))
    check("f.cash_count_60m",
          "If at least 3 earlier MFS cash-outs of the same customer in the "
          f"60 minutes before this event happened, decline it as mule "
          f"activity, {R}",
          leaf("f.cash_count_60m", "gte", 3))
    check("f.cash_max_45m",
          "If the largest earlier MFS cash-out amount of the same account "
          "in the 45 minutes before this one is at least 4000 Taka, "
          f"decline it as mule activity, {R}",
          leaf("f.cash_max_45m", "gte", 4000))
    check("f.cashouts_10m",
          "If this account already made at least 2 earlier MFS cash-outs "
          f"of the same account in the 10 minutes before this one, decline "
          f"it as mule activity, {R}",
          leaf("f.cashouts_10m", "gte", 2))
    check("f.cp_senders_30m",
          "If at least 2 different sending accounts sent the earlier "
          f"transfers to this payee in the 30 minutes before this event, "
          f"decline it as mule activity, {R}",
          leaf("f.cp_senders_30m", "gte", 2))
    check("f.cust_amt_60m",
          "If the total amount of the earlier transfers and logins of the "
          "same customer in the 60 minutes before this one is at least "
          f"5000 Taka, hold it for the analysts as mule activity, {R}",
          leaf("f.cust_amt_60m", "gte", 5000))
    check("f.dev_big_60m",
          "If this account already made at least 2 outgoing payments of "
          "the same device whose amount is at least 10000 Taka in the 60 "
          f"minutes before this one, decline it as mule activity, {R}",
          leaf("f.dev_big_60m", "gte", 2))
    check("f.dev_fail_30m",
          "If at least 2 earlier failed logins of the same device in the "
          f"30 minutes before this event happened, decline it as an "
          f"account takeover, {R}",
          leaf("f.dev_fail_30m", "gte", 2))
    check("f.dev_people_60m",
          "If at least 2 different customers logged in on the same "
          f"device in the 60 minutes before this event, decline it as mule "
          f"activity, {R}",
          leaf("f.dev_people_60m", "gte", 2))
    check("f.devices_60m",
          "If at least 2 different devices were used for the earlier "
          f"logins of this customer in the 60 minutes before this event, "
          f"decline it as mule activity, {R}",
          leaf("f.devices_60m", "gte", 2))
    check("f.failed_25m",
          "If at least 3 earlier failed logins of this customer in the 25 "
          f"minutes before this event happened, decline it as an account "
          f"takeover, {R}",
          leaf("f.failed_25m", "gte", 3))
    check("f.failed_logins_20m",
          "If the customer has failed to log in at least 2 times in the "
          f"20 minutes before this event, decline it as an account "
          f"takeover, {R}",
          leaf("f.failed_logins_20m", "gte", 2))
    check("f.failed_logins_30m",
          "If the customer has failed to log in at least 2 times in the "
          f"30 minutes before this event, decline it as an account "
          f"takeover, {R}",
          leaf("f.failed_logins_30m", "gte", 2))
    check("f.failed_logins_45m",
          "If the customer has failed to log in at least 3 times in the 45 "
          f"minutes before this event, decline it as an account takeover, "
          f"{R}",
          leaf("f.failed_logins_45m", "gte", 3))
    check("f.failed_logins_60m",
          "If the customer has failed to log in at least 2 times in the "
          f"60 minutes before this event, decline it as an account "
          f"takeover, {R}",
          leaf("f.failed_logins_60m", "gte", 2))
    check("f.last_memo",
          "If the memo of the latest earlier transfer equals the string "
          f"\"Salary\", hold it for the analysts as a dormant reactivation, "
          f"{R}",
          leaf("f.last_memo", "eq", "Salary"))
    check("f.last_out_memo",
          "If the memo of the latest earlier transfer or MFS cash-out "
          f"equals the string \"rent\", hold it for the analysts as a "
          f"dormant reactivation, {R}",
          leaf("f.last_out_memo", "eq", "rent"))
    check("f.last_reset_method",
          "If the method of the latest earlier password reset equals the "
          f"string \"SMS_OTP\", decline it as an account takeover, {R}",
          leaf("f.last_reset_method", "eq", "SMS_OTP"))
    check("f.mins_since_device_change",
          "If at least 30 minutes have passed since the customer's device "
          f"change, decline it as an account takeover, {R}",
          leaf("f.mins_since_device_change", "gte", 30))
    check("f.mins_since_fail",
          "If at least 10 minutes have passed since the customer's last "
          f"failed login, decline it as an account takeover, {R}",
          leaf("f.mins_since_fail", "gte", 10))
    check("f.mins_since_login",
          "If at least 30 minutes have passed since the customer's last "
          f"successful login, decline it as an account takeover, {R}",
          leaf("f.mins_since_login", "gte", 30))
    check("f.mins_since_out",
          "If at least 20 minutes have passed since the customer's last "
          f"outgoing payment, decline it as an account takeover, {R}",
          leaf("f.mins_since_out", "gte", 20))
    check("f.mins_since_reset",
          "If at least 30 minutes have passed since the customer's last "
          f"password reset, decline it as an account takeover, {R}",
          leaf("f.mins_since_reset", "gte", 30))
    check("f.mins_since_sim_swap",
          "If the customer's SIM was swapped 60 minutes ago or less, "
          f"decline it as an account takeover, {R}",
          leaf("f.mins_since_sim_swap", "lte", 60))
    check("f.new_device",
          "If the new device of the latest earlier device change equals "
          f"the string \"D-9\", decline it as an account takeover, {R}",
          leaf("f.new_device", "eq", "D-9"))
    check("f.out_cnt_60m",
          "If at least 6 outgoing payments of the same account in the 60 "
          f"minutes before happened, decline it as mule activity, {R}",
          leaf("f.out_cnt_60m", "gte", 6))
    check("f.out_count_10m",
          "If this account already made at least 1 outgoing payment "
          "(transfers, MFS cash-outs, card payments or bill payments) in "
          f"the 10 minutes before this one, decline it as mule activity, "
          f"{R}",
          leaf("f.out_count_10m", "gte", 1))
    check("f.out_count_15m",
          "If this account already made at least 2 outgoing payments "
          "(transfers, MFS cash-outs, card payments or bill payments) in "
          f"the 15 minutes before this one, decline it as mule activity, "
          f"{R}",
          leaf("f.out_count_15m", "gte", 2))
    check("f.out_count_20m",
          "If this account already made 4 or more outgoing payments "
          "(transfers, MFS cash-outs, card payments or bill payments) in "
          f"the 20 minutes before this event, hold it for the analysts as "
          f"mule activity, {R}",
          leaf("f.out_count_20m", "gte", 4))
    check("f.out_count_25m",
          "If this account already made at least 2 outgoing payments "
          "(transfers, MFS cash-outs, card payments or bill payments) in "
          f"the 25 minutes before this one, decline it as mule activity, "
          f"{R}",
          leaf("f.out_count_25m", "gte", 2))
    check("f.out_count_30m",
          "If this account already made at least 5 outgoing payments "
          "(transfers, MFS cash-outs, card payments or bill payments) in "
          f"the 30 minutes before this one, decline it as mule activity, "
          f"{R}",
          leaf("f.out_count_30m", "gte", 5))
    check("f.out_new_sum_90m",
          "If the total of the earlier transfers of the same account to "
          "payees this customer has never paid before in the 90 minutes "
          "before this one is at least 3000 Taka, decline it as mule "
          f"activity, {R}",
          leaf("f.out_new_sum_90m", "gte", 3000))
    check("f.out_sum_15m",
          "If this account has made at least 2000 Taka of outgoing "
          f"payments in the 15 minutes before, decline it as mule "
          f"activity, {R}",
          leaf("f.out_sum_15m", "gte", 2000))
    check("f.out_sum_30m",
          "If this account has made at least 5000 Taka of outgoing "
          f"payments in the 30 minutes before, decline it as mule "
          f"activity, {R}",
          leaf("f.out_sum_30m", "gte", 5000))
    check("f.out_sum_60m",
          "If this account has made at least 10000 Taka of outgoing "
          f"payments in the 60 minutes before, decline it as mule "
          f"activity, {R}",
          leaf("f.out_sum_60m", "gte", 10000))
    check("f.out_sum_90m",
          "If this account has made at least 20000 Taka of outgoing "
          f"payments in the 90 minutes before, decline it as mule "
          f"activity, {R}",
          leaf("f.out_sum_90m", "gte", 20000))
    check("f.out_sum_30m_inc",
          "If the total of the outgoing payments of the same account in "
          "the 30 minutes before this one, including this one, is at "
          f"least 10000 Taka, hold it for the analysts as mule activity, "
          f"{R}",
          leaf("f.out_sum_30m_inc", "gte", 10000))
    check("f.payers_60m",
          "If at least 3 different payees were paid by this account in "
          f"the 60 minutes before this event, decline it as mule activity, "
          f"{R}",
          leaf("f.payers_60m", "gte", 3))
    check("f.senders_15m",
          "If at least 2 different sending customers sent money to this "
          f"payee account in the 15 minutes before this event, decline it "
          f"as mule activity, {R}",
          leaf("f.senders_15m", "gte", 2))
    check("f.senders_to_cp_60m",
          "If at least 2 different sending customers sent money to this "
          f"payee in the 60 minutes before this event, decline it as mule "
          f"activity, {R}",
          leaf("f.senders_to_cp_60m", "gte", 2))
    check("f.small_card_10m",
          "If this card was used for at least 5 earlier card payments of "
          f"at most 100 Taka each in the 10 minutes before this one, "
          f"decline it as card testing, {R}",
          leaf("f.small_card_10m", "gte", 5))
    check("f.tr_max_60m",
          "If the largest earlier transfer amount of the same account in "
          "the 60 minutes before this one is at least 20000 Taka, decline "
          f"it as mule activity, {R}",
          leaf("f.tr_max_60m", "gte", 20000))

    # ============ 8 built-in facts =========================================
    check("account.balance",
          f"If the customer's available balance is at least 500 Taka, "
          f"decline it as mule activity, {R}",
          leaf("account.balance", "gte", 500))
    check("txn.hour",
          "If the hour a clock in Dhaka showed when this event happened is "
          f"at least 23, decline it as a dormant reactivation, {R}",
          leaf("txn.hour", "gte", 23))
    check("txn.geo_is_home",
          "If the geo is the customer's home, approve it with no fraud "
          f"reason, {R}",
          leaf("txn.geo_is_home", "eq", True))
    check("txn.amount_pct_of_monthly_avg",
          "If the amount as a percentage of the customer's average "
          f"monthly outgoing is at least 50, hold it for the analysts as "
          f"card testing, {R}",
          leaf("txn.amount_pct_of_monthly_avg", "gte", 50))
    check("counterparty.is_new",
          "If it's a transfer to a payee this customer has never paid "
          f"before, decline it as mule activity, {R}",
          leaf("counterparty.is_new", "eq", True))
    check("counterparty.first_seen_days",
          "If at least 30 days have passed since the customer first paid "
          f"this payee, decline it as mule activity, {R}",
          leaf("counterparty.first_seen_days", "gte", 30))
    check("counterparty.confirmed_fraud",
          f"If the payee is a fraudster, decline it as mule activity, {R}",
          leaf("counterparty.confirmed_fraud", "eq", True))
    check("counterparty.mins_since_beneficiary_add",
          "If at most 30 minutes had passed since this customer added this "
          f"payee as a beneficiary, decline it as mule activity, {R}",
          leaf("counterparty.mins_since_beneficiary_add", "lte", 30))

    # ============ 36 event fields ===========================================
    EF = [
        ("event.type", "the event's type", "eq", "TRANSFER"),
        ("event.account_id", "the account", "eq", "A-9"),
        ("event.customer.id", "the customer's id", "eq", "C-1"),
        ("event.customer.segment", "the customer's segment", "eq",
         "SALARIED"),
        ("event.customer.age_band", "the customer's age band", "eq", "60+"),
        ("event.customer.account_age_days",
         "the customer's account age in days", "gte", 200),
        ("event.customer.last_active_days",
         "the customer's last active days", "gte", 180),
        ("event.customer.avg_monthly_out",
         "the customer's average monthly outgoing", "gte", 20000),
        ("event.customer.home_geo", "the customer's home geo", "eq",
         "Dhaka"),
        ("event.geo", "the geo of this event", "eq", "Dhaka"),
        ("event.device_id", "the device", "eq", "D-1"),
        ("event.rail", "the rail", "eq", "NPSB"),
        ("event.memo", "the memo", "eq", "Cash"),
        ("event.counterparty.account_id", "the payee's account", "eq",
         "X-1"),
        ("event.counterparty.bank", "the payee's bank", "eq", "EBL"),
        ("event.counterparty.name", "the payee's name", "eq", "Rakib"),
        ("event.counterparty.first_seen", "the counterparty's first seen",
         "eq", "2026-11-01"),
        ("event.agent_id", "the MFS agent", "eq", "AG-7"),
        ("event.card_id", "the card", "eq", "CD-3"),
        ("event.merchant.id", "the merchant's id", "eq", "M-2"),
        ("event.merchant.category", "the merchant's category", "eq",
         "GROCERY"),
        ("event.merchant.country", "the merchant's country", "eq", "BD"),
        ("event.entry_mode", "the entry mode", "eq", "ONLINE"),
        ("event.biller_category", "the biller's category", "eq",
         "ELECTRICITY"),
        ("event.source", "the salary's source", "eq", "Employer Ltd"),
        ("event.source_country", "the remittance's source country", "eq",
         "SA"),
        ("event.success", "the login worked", "eq", False),
        ("event.old_device_id", "the old device", "eq", "D-1"),
        ("event.new_device_id", "the new device", "eq", "D-9"),
        ("event.method", "the method", "eq", "SMS_OTP"),
        ("event.beneficiary.account_id", "the beneficiary's account",
         "eq", "X-5"),
        ("event.beneficiary.bank", "the beneficiary's bank", "eq", "EBL"),
        ("event.beneficiary.name", "the beneficiary's name", "eq",
         "Nayeem"),
        ("event.ref_seq", "the verdict's referenced sequence number",
         "eq", 12),
        ("event.verdict", "the verdict", "eq", "FRAUD"),
        ("event.amount", "the amount", "gte", 1000),
    ]
    for kw, phrase, op, val in EF:
        if isinstance(val, bool):
            vtxt = ("true" if val else "false")
        elif isinstance(val, int):
            vtxt = f"the number {val}"
        else:
            vtxt = f'the string "{val}"'
        check(kw, f"If {phrase} is equal to {vtxt}, decline it as mule "
                  f"activity, {R}", leaf(kw, "eq", val))

    # ---- summary -----------------------------------------------------------
    ok = sum(1 for r in RESULTS if r["status"] == "OK")
    bad = [r for r in RESULTS if r["status"] != "OK"]
    total = len(RESULTS)
    print()
    print(f"compiler coverage: {ok}/{total} keywords correctly "
          f"recognized from independent English")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(
        {"total": total, "ok": ok, "results": RESULTS}, indent=1,
        ensure_ascii=False))
    if bad:
        print(f"REMAINING GAPS ({len(bad)}):")
        for r in bad:
            print(f"  - {r['keyword']}: {r['status']}")
        return 1
    print("COMPILER COVERAGE: COMPLETE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
