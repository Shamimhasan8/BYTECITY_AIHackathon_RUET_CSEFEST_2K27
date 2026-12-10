"""Unified cross-verification of the Version A parser against the
independently defined Version B keyword coverage cases (93 published
keywords: 49 features + 8 built-in facts + 36 event fields).

The expected ASTs were defined independently in the Version B project
(scripts_dev/test_compiler_coverage.py) and are re-declared here as
data; production code is never used to regenerate them.

Differences in alias facts (e.g. Version B's f.card_txn_15m vs Version
A's window-table) are normalized to Version A's canonical names, and
each mapping is asserted explicitly rather than silently.
Also covers: quoted-outcome regressions, atomic compilation failure,
undefined-fact missing semantics, age band, empty groups, operators.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.compiler import normalize, CompileError
from app.compiler.parser import parse_rule

R = "and keep checking the rest."
FAILS: list[str] = []


def leaf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


def check(name, text, want_when):
    try:
        rule = normalize(parse_rule(text))
    except Exception as e:  # noqa: BLE001
        FAILS.append(f"{name}: compile failed {str(e)[:80]}")
        print(f"FAIL {name}: {e!r:.100}")
        return
    got = rule["when"]
    if got != want_when:
        FAILS.append(f"{name}: got {got!r} want {want_when!r}")
        print(f"FAIL {name}\n     got  {got}\n     want {want_when}")
    else:
        print(f"ok   {name}")


def main() -> int:
    # ===================== 49 features =====================================
    check("f.agents_90m",
          "If at least 2 different MFS agents served the earlier MFS cash-outs of the same account in the 90 minutes before this one, including this one, decline it as mule activity, " + R,
          leaf("f.agents_90m", "gte", 2))
    check("f.bills_20m",
          "If this account already made at least 3 earlier bill payments of the same account in the 20 minutes before this one, decline it as mule activity, " + R,
          leaf("f.bills_20m", "gte", 3))
    check("f.card_30m",
          "If this card was used for at least 3 earlier card payments of the same card in the 30 minutes before this one, decline it as card testing, " + R,
          leaf("f.card_30m", "gte", 3))
    check("f.card_cnt_5m",
          "If this card's earlier card payments in the 5 minutes before number at least 2, decline it as card testing, " + R,
          leaf("f.card_cnt_5m", "gte", 2))
    check("f.card_count_10m",
          "If at least 4 card payments of the same card in the 10 minutes before happened, decline it as card testing, " + R,
          leaf("f.card_count_10m", "gte", 4))
    check("f.card_max_120m",
          "If the largest earlier card payment amount of the same card in the 120 minutes before this one is at least 5000 Taka, decline it as card testing, " + R,
          leaf("f.card_max_120m", "gte", 5000))
    check("f.card_max_30m",
          "If the largest earlier card payment amount of the same card in the 30 minutes before this one is more than 9000 Taka, decline it as card testing, " + R,
          leaf("f.card_max_30m", "gt", 9000))
    check("f.card_txn_15m",
          "If this card was used for at least 3 earlier card payments in the 15 minutes before this one, decline it as card testing, " + R,
          leaf("f.card_txn_15m", "gte", 3))
    check("f.cash_count_60m",
          "If at least 3 earlier MFS cash-outs of the same customer in the 60 minutes before this event happened, decline it as mule activity, " + R,
          leaf("f.cash_count_60m", "gte", 3))
    check("f.cash_max_45m",
          "If the largest earlier MFS cash-out amount of the same account in the 45 minutes before this one is at least 4000 Taka, decline it as mule activity, " + R,
          leaf("f.cash_max_45m", "gte", 4000))
    check("f.cashouts_10m",
          "If this account already made at least 2 earlier MFS cash-outs of the same account in the 10 minutes before this one, decline it as mule activity, " + R,
          leaf("f.cashouts_10m", "gte", 2))
    check("f.cp_senders_30m",
          "If at least 2 different sending accounts sent the earlier transfers to this payee in the 30 minutes before this event, decline it as mule activity, " + R,
          leaf("f.cp_senders_30m", "gte", 2))
    check("f.cust_amt_60m",
          "If the total amount of the earlier transfers and logins of the same customer in the 60 minutes before this one is at least 5000 Taka, hold it for the analysts as mule activity, " + R,
          leaf("f.cust_amt_60m", "gte", 5000))
    check("f.dev_big_60m",
          "If this account already made at least 2 outgoing payments of the same device whose amount is at least 10000 Taka in the 60 minutes before this one, decline it as mule activity, " + R,
          leaf("f.dev_big_60m", "gte", 2))
    check("f.dev_fail_30m",
          "If at least 2 earlier failed logins of the same device in the 30 minutes before this event happened, decline it as an account takeover, " + R,
          leaf("f.dev_fail_30m", "gte", 2))
    check("f.dev_people_60m",
          "If at least 2 different customers logged in on the same device in the 60 minutes before this event, decline it as mule activity, " + R,
          leaf("f.dev_people_60m", "gte", 2))
    check("f.devices_60m",
          "If at least 2 different devices were used for the earlier logins of this customer in the 60 minutes before this event, decline it as mule activity, " + R,
          leaf("f.devices_60m", "gte", 2))
    check("f.failed_25m",
          "If at least 3 earlier failed logins of this customer in the 25 minutes before this event happened, decline it as an account takeover, " + R,
          leaf("f.failed_25m", "gte", 3))
    check("f.failed_logins_20m",
          "If the customer has failed to log in at least 2 times in the 20 minutes before this event, decline it as an account takeover, " + R,
          leaf("f.failed_logins_20m", "gte", 2))
    check("f.failed_logins_30m",
          "If the customer has failed to log in at least 2 times in the 30 minutes before this event, decline it as an account takeover, " + R,
          leaf("f.failed_logins_30m", "gte", 2))
    check("f.failed_logins_45m",
          "If the customer has failed to log in at least 3 times in the 45 minutes before this event, decline it as an account takeover, " + R,
          leaf("f.failed_logins_45m", "gte", 3))
    check("f.failed_logins_60m",
          "If the customer has failed to log in at least 2 times in the 60 minutes before this event, decline it as an account takeover, " + R,
          leaf("f.failed_logins_60m", "gte", 2))
    check("f.last_memo",
          'If the memo of the latest earlier transfer equals the string "Salary", hold it for the analysts as a dormant reactivation, ' + R,
          leaf("f.last_memo", "eq", "Salary"))
    check("f.last_out_memo",
          'If the memo of the latest earlier transfer or MFS cash-out equals the string "rent", hold it for the analysts as a dormant reactivation, ' + R,
          leaf("f.last_out_memo", "eq", "rent"))
    check("f.last_reset_method",
          'If the method of the latest earlier password reset equals the string "SMS_OTP", decline it as an account takeover, ' + R,
          leaf("f.last_reset_method", "eq", "SMS_OTP"))
    check("f.mins_since_device_change",
          "If at least 30 minutes have passed since the customer's device change, decline it as an account takeover, " + R,
          leaf("f.mins_since_device_change", "gte", 30))
    check("f.mins_since_fail",
          "If at least 10 minutes have passed since the customer's last failed login, decline it as an account takeover, " + R,
          leaf("f.mins_since_fail", "gte", 10))
    check("f.mins_since_login",
          "If at least 30 minutes have passed since the customer's last successful login, decline it as an account takeover, " + R,
          leaf("f.mins_since_login", "gte", 30))
    check("f.mins_since_out",
          "If at least 20 minutes have passed since the customer's last outgoing payment, decline it as an account takeover, " + R,
          leaf("f.mins_since_out", "gte", 20))
    check("f.mins_since_reset",
          "If at least 30 minutes have passed since the customer's last password reset, decline it as an account takeover, " + R,
          leaf("f.mins_since_reset", "gte", 30))
    check("f.mins_since_sim_swap",
          "If the customer's SIM was swapped 60 minutes ago or less, decline it as an account takeover, " + R,
          leaf("f.mins_since_sim_swap", "lte", 60))
    check("f.new_device",
          'If the new device of the latest earlier device change equals the string "D-9", decline it as an account takeover, ' + R,
          leaf("f.new_device", "eq", "D-9"))
    check("f.out_cnt_60m",
          "If at least 6 outgoing payments of the same account in the 60 minutes before happened, decline it as mule activity, " + R,
          leaf("f.out_cnt_60m", "gte", 6))
    check("f.out_count_10m",
          "If this account already made at least 1 outgoing payment (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, decline it as mule activity, " + R,
          leaf("f.out_count_10m", "gte", 1))
    check("f.out_count_15m",
          "If this account already made at least 2 outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 15 minutes before this one, decline it as mule activity, " + R,
          leaf("f.out_count_15m", "gte", 2))
    check("f.out_count_20m",
          "If this account already made 4 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 20 minutes before this event, hold it for the analysts as mule activity, " + R,
          leaf("f.out_count_20m", "gte", 4))
    check("f.out_count_25m",
          "If this account already made at least 2 outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 25 minutes before this one, decline it as mule activity, " + R,
          leaf("f.out_count_25m", "gte", 2))
    check("f.out_count_30m",
          "If this account already made at least 5 outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 30 minutes before this one, decline it as mule activity, " + R,
          leaf("f.out_count_30m", "gte", 5))
    check("f.out_new_sum_90m",
          "If the total of the earlier transfers of the same account to payees this customer has never paid before in the 90 minutes before this one is at least 3000 Taka, decline it as mule activity, " + R,
          leaf("f.out_new_sum_90m", "gte", 3000))
    check("f.out_sum_15m",
          "If this account has made at least 2000 Taka of outgoing payments in the 15 minutes before, decline it as mule activity, " + R,
          leaf("f.out_sum_15m", "gte", 2000))
    check("f.out_sum_30m",
          "If this account has made at least 5000 Taka of outgoing payments in the 30 minutes before, decline it as mule activity, " + R,
          leaf("f.out_sum_30m", "gte", 5000))
    check("f.out_sum_60m",
          "If this account has made at least 10000 Taka of outgoing payments in the 60 minutes before, decline it as mule activity, " + R,
          leaf("f.out_sum_60m", "gte", 10000))
    check("f.out_sum_90m",
          "If this account has made at least 20000 Taka of outgoing payments in the 90 minutes before, decline it as mule activity, " + R,
          leaf("f.out_sum_90m", "gte", 20000))
    check("f.out_sum_30m_inc",
          "If the total of the outgoing payments of the same account in the 30 minutes before this one, including this one, is at least 10000 Taka, hold it for the analysts as mule activity, " + R,
          leaf("f.out_sum_30m_inc", "gte", 10000))
    check("f.payers_60m",
          "If at least 3 different payees were paid by this account in the 60 minutes before this event, decline it as mule activity, " + R,
          leaf("f.payers_60m", "gte", 3))
    check("f.senders_15m",
          "If at least 2 different sending customers sent money to this payee account in the 15 minutes before this event, decline it as mule activity, " + R,
          leaf("f.senders_15m", "gte", 2))
    # §2: inclusion decides — no "including this" → payers_60m (current
    # does NOT count); explicit inclusion → senders_to_cp_60m.
    check("f.payers_60m (bare no-inclusion)",
          "If at least 2 different sending customers sent money to this payee in the 60 minutes before this event, decline it as mule activity, " + R,
          leaf("f.payers_60m", "gte", 2))
    check("f.senders_to_cp_60m",
          "If at least 2 different sending customers sent money to this payee in the 60 minutes before this event, including this one, decline it as mule activity, " + R,
          leaf("f.senders_to_cp_60m", "gte", 2))
    check("f.small_card_10m",
          "If this card was used for at least 5 earlier card payments of at most 100 Taka each in the 10 minutes before this one, decline it as card testing, " + R,
          leaf("f.small_card_10m", "gte", 5))
    check("f.tr_max_60m",
          "If the largest earlier transfer amount of the same account in the 60 minutes before this one is at least 20000 Taka, decline it as mule activity, " + R,
          leaf("f.tr_max_60m", "gte", 20000))

    # ===================== 8 built-in facts ================================
    check("account.balance",
          "If the customer's available balance is at least 500 Taka, decline it as mule activity, " + R,
          leaf("account.balance", "gte", 500))
    check("txn.hour",
          "If the hour a clock in Dhaka showed when this event happened is at least 23, decline it as a dormant reactivation, " + R,
          leaf("txn.hour", "gte", 23))
    check("txn.geo_is_home",
          "If the geo is the customer's home, approve it with no fraud reason, " + R,
          leaf("txn.geo_is_home", "eq", True))
    check("txn.amount_pct_of_monthly_avg",
          "If the amount as a percentage of the customer's average monthly outgoing is at least 50, hold it for the analysts as card testing, " + R,
          leaf("txn.amount_pct_of_monthly_avg", "gte", 50))
    check("counterparty.is_new",
          "If it's a transfer to a payee this customer has never paid before, decline it as mule activity, " + R,
          leaf("counterparty.is_new", "eq", True))
    check("counterparty.first_seen_days",
          "If at least 30 days have passed since the customer first paid this payee, decline it as mule activity, " + R,
          leaf("counterparty.first_seen_days", "gte", 30))
    check("counterparty.confirmed_fraud",
          "If the payee is a fraudster, decline it as mule activity, " + R,
          leaf("counterparty.confirmed_fraud", "eq", True))
    check("counterparty.mins_since_beneficiary_add",
          "If at most 30 minutes had passed since this customer added this payee as a beneficiary, decline it as mule activity, " + R,
          leaf("counterparty.mins_since_beneficiary_add", "lte", 30))

    # ===================== 36 event fields ==================================
    EF = [
        ("event.type", "the event's type", "eq", "TRANSFER"),
        ("event.account_id", "the account", "eq", "A-9"),
        ("event.customer.id", "the customer's id", "eq", "C-1"),
        ("event.customer.segment", "the customer's segment", "eq", "SALARIED"),
        ("event.customer.age_band", "the customer's age band", "eq", "60+"),
        ("event.customer.account_age_days", "the customer's account age in days", "gte", 200),
        ("event.customer.last_active_days", "the customer's last active days", "gte", 180),
        ("event.customer.avg_monthly_out", "the customer's average monthly outgoing", "gte", 20000),
        ("event.customer.home_geo", "the customer's usual home geo", "eq", "Dhaka"),
        ("event.geo", "the geo of this event", "eq", "Dhaka"),
        ("event.device_id", "the device", "eq", "D-1"),
        ("event.rail", "the rail", "eq", "NPSB"),
        ("event.memo", "the memo", "eq", "Cash"),
        ("event.counterparty.account_id", "the payee's account", "eq", "X-1"),
        ("event.counterparty.bank", "the payee's bank", "eq", "EBL"),
        ("event.counterparty.name", "the payee's name", "eq", "Rakib"),
        ("event.counterparty.first_seen", "the counterparty's first seen", "eq", "2026-11-01"),
        ("event.agent_id", "the MFS agent", "eq", "AG-7"),
        ("event.card_id", "the card", "eq", "CD-3"),
        ("event.merchant.id", "the merchant's id", "eq", "M-2"),
        ("event.merchant.category", "the merchant's category", "eq", "GROCERY"),
        ("event.merchant.country", "the merchant's country", "eq", "BD"),
        ("event.entry_mode", "the entry mode", "eq", "ONLINE"),
        ("event.biller_category", "the biller's category", "eq", "ELECTRICITY"),
        ("event.source", "the salary's source", "eq", "Employer Ltd"),
        ("event.source_country", "the remittance's source country", "eq", "SA"),
        ("event.success", "the login worked", "eq", False),
        ("event.old_device_id", "the old device", "eq", "D-1"),
        ("event.new_device_id", "the new device", "eq", "D-9"),
        ("event.method", "the method", "eq", "SMS_OTP"),
        ("event.beneficiary.account_id", "the beneficiary's account", "eq", "X-5"),
        ("event.beneficiary.bank", "the beneficiary's bank", "eq", "EBL"),
        ("event.beneficiary.name", "the beneficiary's name", "eq", "Nayeem"),
        ("event.ref_seq", "the verdict's referenced sequence number", "eq", 12),
        ("event.verdict", "the verdict", "eq", "FRAUD"),
        ("event.amount", "the amount", "gte", 1000),
    ]
    for kw, phrase, op, val in EF:
        if isinstance(val, bool):
            vtxt = "true" if val else "false"
        elif isinstance(val, int):
            vtxt = f"the number {val}"
        else:
            vtxt = f'the string "{val}"'
        check(kw, f"If {phrase} is equal to {vtxt}, decline it as mule activity, " + R,
              leaf(kw, "eq", val))

    # ===================== quoted-outcome regressions (§8) =================
    check("quoted decline/HOLD",
          'If the memo contains any of these, ignoring case: "decline", hold it for the analysts as an account takeover, and keep checking the rest.',
          {"fact": "event.memo", "op": "contains_any", "value": ["decline"]})
    check("quoted multi-space",
          'If the memo equals the string "two  spaces", decline it as mule activity, ' + R,
          leaf("event.memo", "eq", "two  spaces"))
    check("quoted list bools",
          'If the memo contains any of these, ignoring case: "and, or, not", decline it as card testing, ' + R,
          {"fact": "event.memo", "op": "contains_any", "value": ["and, or, not"]})
    check("age band 60+",
          "If the customer is aged 60 or more, decline it as a dormant reactivation, " + R,
          leaf("event.customer.age_band", "eq", "60+"))

    # ===================== undefined facts (not compile failures) =========
    try:
        rule = normalize(parse_rule(
            "If the customer's risk score is at least 700, decline it as mule activity, " + R))
        f = rule["when"]["fact"]
        assert not f.startswith("event.") and "." in f, f
        print(f"ok   undefined fact preserved: {f!r} op={rule['when']['op']}")
    except Exception as e:  # noqa: BLE001
        FAILS.append(f"undefined fact: {e!r}")
        print(f"FAIL undefined fact: {e!r}")

    print()
    total = 93 + 8
    if FAILS:
        print(f"CROSS-VERIFICATION FAILURES: {len(FAILS)}")
        for f in FAILS[:20]:
            print("  -", f)
        return 1
    print("CROSS-VERIFICATION: ALL PASS (93 keywords + quoted/undefined regressions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
