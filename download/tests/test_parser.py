"""Parser checks against the official compilations in Rule Language §1.7."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.compiler import normalize
from app.compiler.parser import parse_rule

ATO02 = {"when": {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True}
ATO03 = {"when": {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}

night = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "Night_Watch_Night_0.json")))
texts = [night["deliveries"][0]["event"]["config"]["rules"]["rules"][0]["text"]]
texts += [r["text"] for r in night["deliveries"][4]["event"]["rules"]["rules"]]
CASES = list(zip(texts, [ATO02, ATO02, ATO03]))

# extra phrasing variants (our own)
CASES += [
 ("If the customer is elderly and the amount is more than 20000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest.",
  {"when": {"all": [{"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}, {"fact": "event.amount", "op": "gt", "value": 20000}]},
   "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, "stop": False}),
 ("If the memo contains any of these, ignoring case: \"gift\", \"lottery\", \"পুরস্কার\", then decline it as a social engineering scam and don't check any further rules.",
  {"when": {"fact": "event.memo", "op": "contains_any", "value": ["gift", "lottery", "পুরস্কার"]},
   "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, "stop": True}),
 ("Approve it with no fraud reason and keep checking the rest when the merchant's country is none of these: \"BD\".",
  {"when": {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]},
   "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False}),
 ("If the same card made 3 or more card payments of 100 Taka or less in the 10 minutes before this one, decline it as card testing, freeze the account, and don't check any further rules.",
  {"when": {"fact": "f.small_card_10m", "op": "gte", "value": 3},
   "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True}, "stop": True}),
]

ok = 0
for text, want in CASES:
    try:
        got = normalize(parse_rule(text))
    except Exception as e:
        got = repr(e)
    if got == want:
        ok += 1
    else:
        print("FAIL:", text, "\n  got: ", got, "\n  want:", want)
print(f"parser {ok}/{len(CASES)}")
