"""Deterministic (no-AI) parser for the desk's spoken rules (Rule Language §1.7).

Best-effort fallback used when no LLM is configured or the LLM fails. It relies on the
published conventions: exact digits, fixed boundary words, quoted open values, explicit
grouping words ("both/either/all of these/any one of these/N things"), and fixed outcome words.
"""
import re


class ParseError(Exception):
    pass


REASON_PHRASES = [
    (r"as an? account takeover", "ACCOUNT_TAKEOVER"),
    (r"as mule activity", "MULE_ACTIVITY"),
    (r"as an? social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    (r"as card testing", "CARD_TESTING"),
    (r"as an? dormant reactivation", "DORMANT_REACTIVATION"),
    (r"with no fraud reason", "NONE"),
]
STOP_RE = r"(?:don'?t|do not) check any (?:further|more|other) rules"
CONT_RE = r"keep checking the rest"

SEGMENT_WORDS = {"student": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
                 "elderly": "ELDERLY", "expat famil": "EXPAT_FAMILY", "general": "GENERAL"}
EVENT_TYPE_WORDS = [
    ("mfs cash-out", "MFS_CASHOUT"), ("cash-out", "MFS_CASHOUT"), ("card payment", "CARD_TXN"),
    ("bill payment", "BILL_PAY"), ("transfer", "TRANSFER"), ("salary credit", "SALARY_CREDIT"),
    ("incoming remittance", "REMITTANCE_IN"), ("remittance", "REMITTANCE_IN"),
    ("login", "LOGIN"), ("log-in", "LOGIN"), ("device change", "DEVICE_CHANGE"), ("sim swap", "SIM_SWAP"),
    ("password reset", "PASSWORD_RESET"), ("beneficiary add", "BENEFICIARY_ADD"),
    ("analyst verdict", "ANALYST_VERDICT"), ("analysts' verdict", "ANALYST_VERDICT"),
]
EVENT_TYPE_KEYWORDS = {v for _, v in EVENT_TYPE_WORDS} | {"CARD_TXN", "BILL_PAY"}


def _event_type_values(s, quotes):
    """Values after 'the event type is (one|none) of these:' as keywords (plain names or keywords)."""
    vals = []
    for item in re.split(r"\s*,\s*|\s+(?:or|and)\s+", s.strip(" .,;:")):
        item = re.sub(r"^(?:or|and|an?)\s+", "", item.strip(" .,;:"))
        m = re.fullmatch(r"qq(\d+)qq", item)
        if m:
            item = quotes[int(m.group(1))]
        if not item:
            continue
        if item.upper() in EVENT_TYPE_KEYWORDS:
            vals.append(item.upper())
            continue
        for w, v in EVENT_TYPE_WORDS:
            if item.lower() in (w, w + "s"):
                vals.append(v)
                break
        else:
            return None
    return vals
OUT_LIST = re.compile(
    r"\(?\s*(?:an?\s+)?transfers?,\s*(?:an?\s+)?mfs cash-outs?,\s*(?:an?\s+)?card payments?,?\s*(?:or|and)\s+"
    r"(?:an?\s+)?bill payments?\s*\)?", re.I)


# --------------------------------------------------------------------------- outcome
def _outcome(text):
    low = text.lower()
    m = re.search(r"\b(approve|hold|decline)\b", low)
    if not m:
        raise ParseError("no decision")
    decision = {"approve": "APPROVE", "hold": "HOLD", "decline": "DECLINE"}[m.group(1)]
    reason = None
    for pat, code in REASON_PHRASES:
        if re.search(pat, low):
            reason = code
            break
    if reason is None:
        raise ParseError("no reason")
    if re.search(STOP_RE, low):
        stop = True
    elif re.search(CONT_RE, low):
        stop = False
    else:
        raise ParseError("stop not said")
    freeze = "freeze the account" in low
    return {"decision": decision, "reason": reason, "freeze": freeze}, stop


def _strip_outcome(text):
    t = text
    pats = [r"(?:,?\s*(?:and|then)\s+)?(?:once that matches,\s*)?" + STOP_RE,
            r"(?:,?\s*(?:and|then)\s+)?" + CONT_RE,
            r"(?:,?\s*(?:and|then)\s+)?freeze the account",
            r"(?:,?\s*then\s+)?\b(?:approve|hold|decline) it(?: for the analysts)?",
            r"once that matches,?"]
    pats += [p for p, _ in REASON_PHRASES]
    for p in pats:
        t = re.sub(p, " ", t, flags=re.I)
    return t


# --------------------------------------------------------------------------- tokens
def _protect(text):
    """Replace quoted strings and value lists with placeholders."""
    quotes = []

    def q(m):
        quotes.append(m.group(1))
        return f" qq{len(quotes) - 1}qq "
    t = re.sub(r"[\"“”]([^\"“”]*)[\"“”]", q, text)
    t = OUT_LIST.sub(" zoutgoingz ", t)
    t = re.sub(r",\s*ignoring case", " ignoring case", t, flags=re.I)
    t = re.sub(r"((?:one|none) of(?: these)?(?: values)?:?\s*)(-?\d+(?:\s*,?\s*(?:(?:and|or)\s+)?-?\d+)+)",
               lambda m: m.group(1) + " qqn" + "_".join(re.findall(r"-?\d+", m.group(2))) + "qq ", t, flags=re.I)
    # a list of quoted values is one token, so group/list splitting never cuts it
    t = re.sub(r"qq\d+qq(?:\s*,?\s*(?:(?:and|or)\s+)?qq\d+qq)+",
               lambda m: " qqL" + "x".join(re.findall(r"qq(\d+)qq", m.group(0))) + "qq ", t)
    # "logins or transfers", "transfers or MFS cash-outs": one token, never a disjunction
    kinds = r"(?:an?\s+)?(?:transfers?|logins?|mfs cash-outs?|cash-outs?|card payments?|bill payments?)"
    t = re.sub(rf"({kinds})((?:\s*,\s*{kinds})*)\s+(or|and)\s+({kinds})\b",
               lambda m: re.sub(r"\s+", "_", (m.group(1) + m.group(2) + " or " + m.group(4)).replace(",", "")), t, flags=re.I)
    return t, quotes


def _value_list(s, quotes):
    vals = []
    m = re.search(r"qqn([-\d_]+)qq", s)
    if m:
        return [int(x) for x in m.group(1).split("_")]
    for tok in re.findall(r"qq[lL]([\dx]+)qq|qq(\d+)qq|(-?\d+)|\b(true|false|null)\b", s):
        if tok[0] != "":
            vals.extend(quotes[int(i)] for i in tok[0].split("x"))
            continue
        tok = tok[1:]
        if tok[0] != "":
            vals.append(quotes[int(tok[0])])
        elif tok[1] != "":
            vals.append(int(tok[1]))
        else:
            vals.append({"true": True, "false": False, "null": None}[tok[2]])
    return vals


# --------------------------------------------------------------------------- structure
def _split_top(t, word):
    """Split on ', <word> ' / ' <word> ' at top level (outside both/either groups)."""
    parts = re.split(rf"\s*,?\s*\b{word}\b\s+(?!(?:more|less|fewer)\b)", t)
    return [p for p in (x.strip(" ,.;") for x in parts) if p]


def _parse_cond(t, quotes, depth=0):
    t = t.strip(" ,.;:")
    if depth > 10:
        raise ParseError("too deep")
    low = t.lower()
    if re.fullmatch(r"(?:all|every one) of an empty list of conditions.*", low):
        return {"all": []}
    if re.fullmatch(r"(?:any(?: one)?|at least one) of an empty list of conditions.*", low):
        return {"any": []}
    m = re.match(r"it(?: is|'s) not the case that\s+(.*)", t, re.I)
    if m:
        return {"not": _parse_cond(m.group(1), quotes, depth + 1)}
    m = re.match(r"(?:all of these(?: conditions)?|both of these(?: conditions)?|(?:two|three|four|five|six) things(?: come together)?)\s*(?:are (?:all )?(?:true|met)|hold|apply|come together)?\s*:\s*(.*)", t, re.I)
    if m:
        return {"all": [_parse_cond(p, quotes, depth + 1) for p in _list_items(m.group(1))]}
    m = re.match(r"(?:any one of these(?: conditions)?|at least one of these(?: conditions)?)\s*(?:is true|holds|applies)?\s*:\s*(.*)", t, re.I)
    if m:
        return {"any": [_parse_cond(p, quotes, depth + 1) for p in _list_items(m.group(1))]}
    m = re.match(r"both\s+(.*)", t, re.I)
    if m:
        a, b = _split_once(m.group(1), "and")
        return {"all": [_parse_cond(a, quotes, depth + 1), _parse_cond(b, quotes, depth + 1)]}
    m = re.match(r"either\s+(.*)", t, re.I)
    if m:
        a, b = _split_once(m.group(1), "or")
        return {"any": [_parse_cond(a, quotes, depth + 1), _parse_cond(b, quotes, depth + 1)]}
    # top-level conjunction: "A, and B, and on top of both of those either C or D"
    t2 = re.sub(r"\b(?:and\s+)?on top of (?:both|all) of (?:those|these),?\s*", " and ", t, flags=re.I)
    parts = _split_conj(t2)
    if len(parts) > 1:
        return {"all": [_parse_cond(p, quotes, depth + 1) for p in parts]}
    return _leaf(t, quotes)


def _list_items(s):
    s = s.strip(" .")
    parts = re.split(r"\s*;\s*", s) if ";" in s else re.split(r"\s*,\s*", s)
    items = [re.sub(r"^(?:and|or)\s+", "", x.strip(" ,.;"), flags=re.I) for x in parts]
    items = [i for i in items if i]
    if ";" not in s and items and len(items) > 1 and not re.match(r"^(?:and|or)\s", parts[-1].strip(), re.I):
        # "A, B and C" (no comma before the joining word): split the last item at its top-level 'and'
        items = items[:-1] + _split_conj(items[-1])
    return items


def _split_once(s, word):
    """Split 'X <word> Y' where X may itself contain nested groups; choose the split whose
    left side is balanced in both/either openers."""
    toks = list(re.finditer(rf"\s*,?\s*\b{word}\b\s+(?!(?:more|less|fewer|null)\b)", s))
    for m in toks:
        left = s[:m.start()]
        opens = len(re.findall(r"\bboth\b", left, re.I)) if word == "and" else len(re.findall(r"\beither\b", left, re.I))
        if opens == 0:
            return left, s[m.end():]
    raise ParseError(f"cannot split on {word}")


def _split_conj(t):
    """Split on top-level 'and' that are not inside both/either groups (scan left to right)."""
    out, cur, i = [], "", 0
    tokens = re.split(r"(\s*,?\s*\band\b\s+|\bboth\b|\beither\b)", t)
    pending_both = 0
    pending_either = 0
    for tok in tokens:
        if tok is None:
            continue
        low = tok.strip(" ,").lower()
        if low == "both":
            pending_both += 1
            cur += tok
        elif low == "either":
            pending_either += 1
            cur += tok
        elif low == "and":
            if pending_both:
                pending_both -= 1
                cur += tok
            else:
                out.append(cur)
                cur = ""
        else:
            cur += tok
            if pending_either and re.search(r"\bor\b", tok):
                pending_either -= 1
    out.append(cur)
    return [p.strip(" ,.;") for p in out if p.strip(" ,.;")]


# --------------------------------------------------------------------------- leaves
def _window(low):
    m = re.search(r"(?:in|within|during|over) the (\d+) minutes? before", low) or re.search(r"(?:last|past) (\d+) minutes?", low)
    return int(m.group(1)) if m else None


def _comparator(low, quotes):
    """Return (op, value) from the clause with the window phrase removed."""
    if re.search(r"is missing or null|is null or missing", low):
        return "is_missing", None
    m = re.search(r"contains any of these,? ignoring case:?\s*(.*)", low)
    if m:
        return "contains_any", _value_list(m.group(1), quotes)
    if re.search(r"one of an empty list", low):
        return ("not_in", []) if re.search(r"none of an empty list|not one of an empty", low) else ("in", [])
    m = re.search(r"\bis none of(?: these)?:?\s*(.*)", low)
    if m:
        return "not_in", _value_list(m.group(1), quotes)
    m = re.search(r"\bis one of(?: these)?:?\s*(.*)", low)
    if m:
        return "in", _value_list(m.group(1), quotes)
    num = r"(-?\d+)"
    for pat, op in [(rf"{num}(?: \w+){{0,2}} or more", "gte"), (rf"at least {num}", "gte"),
                    (rf"{num}(?: \w+){{0,2}} or less", "lte"), (rf"{num}(?: \w+){{0,2}} or fewer", "lte"),
                    (rf"no more than {num}", "lte"), (rf"at most {num}", "lte"),
                    (rf"more than {num}", "gt"),
                    (rf"(?:less|fewer) than {num}", "lt")]:
        m = re.search(pat, low)
        if m:
            return op, int(m.group(1))
    neg = bool(re.search(r"is not equal to|is something other than|does not equal", low))
    op = "neq" if neg else "eq"
    m = re.search(r"the string qq(\d+)qq", low)
    if m:
        return op, quotes[int(m.group(1))]
    m = re.search(r"the number (-?\d+)", low)
    if m:
        return op, int(m.group(1))
    m = re.search(r"qq(\d+)qq", low)
    if m:
        return op, quotes[int(m.group(1))]
    if "qql" in low:
        return None, None
    m = re.search(r"\b(true|false)\b", low)
    if m:
        return op, m.group(1) == "true"
    m = re.search(r"\bnull\b", low)
    if m:
        return op, None
    m = re.search(r"(?:is|equals|equal to|exactly|of) (-?\d+)\b", low)
    if m:
        return op, int(m.group(1))
    return None, None


ENUM_LITERALS = {
    "event.customer.age_band": ["18-25", "26-35", "36-45", "46-59", "60+"],
    "event.customer.segment": ["STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"],
    "event.rail": ["NPSB", "BEFTN", "RTGS", "INTERNAL"],
    "event.entry_mode": ["ONLINE", "POS"],
    "event.verdict": ["FRAUD", "LEGIT"],
}


def _enum_literals(fact, low):
    """Bare published enum values in a clause, in order of appearance."""
    vals = ENUM_LITERALS.get(fact)
    if not vals:
        return []
    hits = []
    for v in vals:
        for m in re.finditer(r"(?<![\w-])" + re.escape(v.lower()) + r"(?![\w-])", low):
            hits.append((m.start(), v))
    return [v for _, v in sorted(hits)]


def _enum_value(low):
    for w, v in SEGMENT_WORDS.items():
        if w in low:
            return "event.customer.segment", v
    m = re.search(r"aged (\d+) or more|60\+|aged 60", low)
    if m:
        return "event.customer.age_band", "60+"
    m = re.search(r"aged (\d+)\s*(?:-|to)\s*(\d+)", low)
    if m:
        return "event.customer.age_band", f"{m.group(1)}-{m.group(2)}"
    for r in ("NPSB", "BEFTN", "RTGS", "INTERNAL"):
        if r.lower() in low and ("sent" in low or "rail" in low or "by" in low):
            return "event.rail", r
    if "online" in low and ("card" in low or "entry" in low or "used" in low):
        return "event.entry_mode", "ONLINE"
    if ("point of sale" in low or "pos" in low.split()) and ("card" in low or "entry" in low or "used" in low):
        return "event.entry_mode", "POS"
    return None, None


def _fact(low):
    """Map a clause to a keyword (most specific first)."""
    w = _window(low)
    out = "zoutgoingz" in low
    count_words = bool(re.search(r"number of|how many|times|\d+ or more|at least \d+|count|made|sent|\d+ or fewer|\d+ or less|no more than|more than|less than|fewer than", low))
    total = bool(re.search(r"\btotal\b|\bsum\b|add(?:s|ed)? up|altogether|combined", low))
    incl = bool(re.search(r"(?<!not )(?<!without )(?:including|counting) this|this (?:one|transfer|event|payment) (?:is )?included|together with this", low))
    largest = bool(re.search(r"largest|biggest|highest|maximum|max\b", low))
    distinct = bool(re.search(r"different|distinct", low))
    since = bool(re.search(r"minutes? ago|minutes? since|minutes? (?:have|has|had) passed|since the|minutes? before (?:this|the current)", low)) and not w

    if re.search(r"per ?cent|percentage|%", low) and "average" in low:
        return "txn.amount_pct_of_monthly_avg"
    # event fields named by their meaning in the keyword table
    if re.search(r"(?:seq|sequence number) of the (?:earlier )?event|event (?:that )?(?:the|this) verdict is about|\bref(?:erenced)? seq", low):
        return "event.ref_seq"
    if re.search(r"device before the change|\bold device\b|previous device(?! change)", low) and not w:
        return "event.old_device_id"
    if re.search(r"device after the change|new device'?s? id|the new device is", low) \
            and not re.search(r"latest|last|earlier|previous|most recent", low) and not w:
        return "event.new_device_id"
    if re.search(r"account saved as (?:a|the) payee|saved payee'?s? account|beneficiary'?s? account", low) and not w:
        return "event.beneficiary.account_id"
    if re.search(r"\bthe account'?s? id\b|\bthe account is (?:equal|one|none)\b|\bthe account equals\b", low) and not w:
        return "event.account_id"
    if re.search(r"(?:customer'?s|their) own account|own account at the bank|\bthe sending account is|account the money (?:is|was) sent from", low) and not w \
            and not re.search(r"number of|how many|total|sum|different", low):
        return "event.account_id"
    if re.search(r"customer'?s? id\b|customer id\b|\bthe customer is (?:one|none) of(?: these)?:? ?qq|\bthe customer is qq", low) and not w:
        return "event.customer.id"
    if re.search(r"\bdate\b", low) and re.search(r"first paid", low) and not re.search(r"\bdays\b", low):
        return "event.counterparty.first_seen"
    if re.search(r"event type|type of event|kind of event|event'?s type", low):
        return "event.type"
    if re.search(r"first seen", low) and not re.search(r"days|first paid", low):
        return "event.counterparty.first_seen"
    if re.search(r"\bmethod\b", low) and not re.search(r"password|reset|memo", low):
        return "event.method"
    if "memo" in low:
        if re.search(r"latest|last|previous|most recent|earlier", low):
            return "f.last_out_memo" if re.search(r"cash-?out", low) else "f.last_memo"
        return "event.memo"
    if re.search(r"\bonline\b|point of sale|\bpos\b|in person|entry mode", low) and not re.search(r"card.payments|\d+ or more|at least \d", low):
        return "event.entry_mode"
    if re.search(r"\bthe bill is\b|kind of bill|bill categor|biller", low):
        return "event.biller_category"
    if re.search(r"payee (?:is|was) new|new payee|never paid", low) and not total and not w:
        return "counterparty.is_new"
    if "device" in low and "10000" in low and w:
        return "f.dev_big_60m" if w == 60 else None
    if re.search(r"\baged\b|age band", low):
        return "event.customer.age_band"
    if "device" in low and distinct and re.search(r"customers|people|persons", low):
        return "f.dev_people_60m" if w == 60 else None
    if "device" in low and re.search(r"fail", low) and re.search(r"(?:same|this) device|the device", low) \
            and not re.search(r"customer's|the customer", low):
        return "f.dev_fail_30m" if w == 30 else None
    if "sim" in low and "swap" in low:
        return "f.mins_since_sim_swap"
    m = re.search(r"(?:saved payee|beneficiary)(?:'s)? (bank|name|account)", low)
    if m:
        return {"bank": "event.beneficiary.bank", "name": "event.beneficiary.name", "account": "event.beneficiary.account_id"}[m.group(1)]
    if re.search(r"login (?:worked|succeeded|was successful)|whether the login|log-?in attempt (?:worked|succeeded)", low):
        return "event.success"
    if re.search(r"\bverdict\b", low):
        return "event.verdict"
    if "beneficiary" in low or ("saved" in low and "payee" in low):
        return "counterparty.mins_since_beneficiary_add"
    if "password" in low and "reset" in low:
        if "method" in low or "how" in low or "by " in low and "qq" in low:
            if not re.search(r"latest|last|previous|most recent|earlier", low):
                return "event.method"  # this event's own reset method
            return "f.last_reset_method"
        return "f.mins_since_reset"
    if "device" in low and ("change" in low or "moved" in low or "switched" in low):
        if since:
            return "f.mins_since_device_change"
        return "f.new_device"
    if re.search(r"log(?:ged)?[- ]?in|login", low):
        failed = bool(re.search(r"fail|unsuccessful|did not work|didn't work", low))
        if distinct and "device" in low:
            return "f.devices_60m" if w in (60, None) else None
        if distinct and ("customer" in low or "people" in low):
            return "f.dev_people_60m"
        if total:
            return "f.cust_amt_60m"
        if failed:
            if re.search(r"(?:same|this) device|from the device|on the device", low) and not re.search(r"customer", low):
                return "f.dev_fail_30m" if w == 30 else None
            if since and not w:
                return "f.mins_since_fail"
            if w == 25:
                return "f.failed_25m"
            if w in (20, 30, 45, 60):
                return f"f.failed_logins_{w}m"
            return None
        if since:
            return "f.mins_since_login"
    if re.search(r"cash-?outs?", low) and not out:
        if distinct and "agent" in low:
            return "f.agents_90m" if w == 90 else None
        if largest:
            return "f.cash_max_45m" if w == 45 else None
        if count_words or w:
            if "customer" in low and w == 60:
                return "f.cash_count_60m"
            if w == 10:
                return "f.cashouts_10m" if "customer" not in low else None
            if w == 60:
                # f.cash_count_60m is keyed on the CUSTOMER; a same-account 60 min count is not defined
                return None if re.search(r"same account|this account|the account", low) else "f.cash_count_60m"
            return None
    # "different MFS agents of the same account ..." without the cash-out
    # noun: the official §2 description of f.agents_90m.
    if "agent" in low and distinct and w == 90:
        return "f.agents_90m"
    if "card payment" in low or ("card" in low and w):
        if largest:
            return {120: "f.card_max_120m", 30: "f.card_max_30m"}.get(w)
        if re.search(r"100 (?:taka )?or less|at most 100|no more than 100|small", low):
            return "f.small_card_10m" if w == 10 else None
        return {30: "f.card_30m", 5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m"}.get(w)
    if "bill payment" in low and w:
        return "f.bills_20m" if w == 20 else None
    if (distinct or "accounts" in low or "senders" in low) and ("payee" in low or "same account" in low) and w:
        if w == 30:
            return "f.cp_senders_30m"
        if w == 15:
            return "f.senders_15m"
        if w == 60:
            # §2: payers_60m (current does NOT count) vs senders_to_cp_60m
            # (current also counts) — inclusion decides, not direction.
            return "f.senders_to_cp_60m" if incl else "f.payers_60m"
    if "device" in low and "10000" in low:
        return "f.dev_big_60m" if w == 60 else None
    if "memo" in low:
        if re.search(r"latest|last|previous|most recent|earlier", low):
            return "f.last_out_memo" if "cash-out" in low else "f.last_memo"
        return "event.memo"
    if out or "outgoing payment" in low or ("transfer" in low and (total or largest) and w):
        if since and not w:
            return "f.mins_since_out"
        if largest and "transfer" in low:
            return "f.tr_max_60m" if w == 60 else None
        if total:
            if "never paid" in low or "new payee" in low:
                return "f.out_new_sum_90m" if w == 90 else None
            if w == 30 and incl:
                return "f.out_sum_30m_inc"
            if incl:
                return None  # only the 30 min total has an including-this-event keyword
            return f"f.out_sum_{w}m" if w in (15, 30, 60, 90) else None
        # "N Taka of outgoing payments" is a SUM (a money amount), never
        # a count — the count phrasings use bare counts ("N payments")
        # with no Taka/amount wording.
        if re.search(r"\d+\s*(?:taka)?\s+of\s+(?:the\s+)?(?:earlier\s+)?outgoing", low) \
                and re.search(r"taka", low):
            return f"f.out_sum_{w}m" if w in (15, 30, 60, 90) else None
        if w == 60:
            return "f.out_cnt_60m"
        return f"f.out_count_{w}m" if w in (10, 15, 20, 25, 30) else None
    if re.search(r"could still spend|available balance|\bbalance\b", low):
        return "account.balance"
    if re.search(r"\bhour\b|o'clock", low):
        return "txn.hour"
    if re.search(r"per ?cent|%|percentage", low) and "average" in low:
        return "txn.amount_pct_of_monthly_avg"
    if re.search(r"never paid|not paid .* before|new payee|first time .* pa", low):
        return "counterparty.is_new"
    if re.search(r"first paid", low):
        return "counterparty.first_seen_days"
    if re.search(r"confirmed|fraudster", low):
        return "counterparty.confirmed_fraud"
    if re.search(r"home", low) and (re.search(r"made|place|city|district|where|from", low)
                                    or re.search(r"(?:geo|event'?'s? geo|it) (?:is|was|happened in|took place in)", low)) \
            and not re.search(r"home (?:city|district) is qq", low) \
            and "home geo" not in low:
        return "txn.geo_is_home"
    if "average monthly" in low:
        return "event.customer.avg_monthly_out"
    if re.search(r"last active|inactive|since .* last activ", low):
        return "event.customer.last_active_days"
    if re.search(r"account (?:was )?opened|account is \d+|account age|days old", low) and not re.search(r"payee|beneficiar|receiv", low):
        return "event.customer.account_age_days"
    if "merchant" in low:
        if "country" in low:
            return "event.merchant.country"
        if re.search(r"categor|sells|kind", low):
            return "event.merchant.category"
        if re.search(r"merchant'?s? (?:id|rating|score|risk|fraud|rank|level|reputation|age|size)", low) and not re.search(r"merchant'?s? id\b", low):
            return None  # an attribute the table does not define -> undefined fact
        return "event.merchant.id"
    if re.search(r"biller|kind of bill|bill categor", low):
        return "event.biller_category"
    if "payee" in low and "bank" in low:
        return "event.counterparty.bank"
    if "payee" in low and "name" in low:
        return "event.counterparty.name"
    if "payee" in low and "account" in low and not re.search(r"opened|days|old|age|balance", low):
        return "event.counterparty.account_id"
    if "agent" in low:
        return "event.agent_id"
    if "source country" in low or "came from" in low or "remittance" in low and "from" in low:
        return "event.source_country"
    if "salary" in low and ("paid by" in low or "source" in low or "employer" in low):
        return "event.source"
    if "home city" in low or "usual city" in low or "home district" in low:
        return "event.customer.home_geo"
    if "segment" in low:
        return "event.customer.segment"
    if "age band" in low or re.search(r"\baged\b", low):
        return "event.customer.age_band"
    if "rail" in low:
        return "event.rail"
    if "entry mode" in low or "how the card was used" in low:
        return "event.entry_mode"
    if re.search(r"\bamount\b", low):
        return "event.amount"
    if re.search(r"\bdevice\b", low):
        return "event.device_id"
    if re.search(r"(?:customer'?s?|their|his|her) (?:usual |home )?home geo|home geo\b", low):
        return "event.customer.home_geo"
    if re.search(r"made from|made in|\bplace\b|\bgeo\b|location", low):
        return "event.geo"
    if re.search(r"\bcard\b", low):
        return "event.card_id"
    return None


def _leaf(t, quotes):
    low = t.lower().strip()
    if re.search(r"(?:all|both|any one|at least one|every one) of these(?: conditions)?[^:]*:|\bthings\b[^:]*:", low):
        raise ParseError(f"unparsed group: {t!r}")  # never silently drop a spoken list item
    low_nowin = re.sub(r"(?:in|within|during|over) the \d+ minutes? before(?: this(?: one| event| payment)?)?", " ", low)
    low_nowin = re.sub(r"(?:last|past) \d+ minutes?", " ", low_nowin)
    # "it's a transfer" style event-type checks
    m = re.fullmatch(r"(?:it(?:'s| is)|this is|the event is) (?:an? )?([a-z -]+?)", low)
    if m:
        for w, v in EVENT_TYPE_WORDS:
            if m.group(1).strip() in (w, w + "s"):
                return {"fact": "event.type", "op": "eq", "value": v}
    fact = _fact(low)
    if fact == "event.type":
        m = re.search(r"\bis (none|one) of(?: these)?:?\s*(.*)", low)
        if m:
            vals = _event_type_values(m.group(2), quotes)
            if vals:
                return {"fact": "event.type", "op": "not_in" if m.group(1) == "none" else "in", "value": vals}
        m = re.search(r"\bis (not |something other than )?(?:an? )?(.+)$", low)
        if m:
            vals = _event_type_values(m.group(2), quotes)
            if vals and len(vals) == 1:
                return {"fact": "event.type", "op": "neq" if m.group(1) else "eq", "value": vals[0]}
    if fact == "f.dev_big_60m":  # the 10000 belongs to the keyword's definition, not the comparison
        low_nowin = re.sub(r"(?:of |worth )?(?:at least 10000|10000 or more|10000\+)(?: taka)?(?: each| or more each)?", " ", low_nowin)
    if fact == "f.small_card_10m":
        low_nowin = re.sub(r"(?:of |worth )?(?:at most 100|100 or less|no more than 100)(?: taka)?(?: each)?", " ", low_nowin)
    if fact is None:
        f2, v2 = _enum_value(low)
        if f2:
            neg = bool(re.search(r"is not|isn't|something other than", low))
            return {"fact": f2, "op": "neq" if neg else "eq", "value": v2}
        # Rule Language §1.6(5): something the table does not define reads a missing fact.
        op, val = _comparator(low, quotes)
        if op is None:
            raise ParseError(f"unknown phrase: {t!r}")
        name = re.sub(r"[^a-z0-9]+", "_", low)[:40].strip("_")
        return {"fact": f"undefined.{name}", "op": op, "value": val}
    if fact in ENUM_LITERALS and fact != "event.verdict":
        f2, v2 = _enum_value(low)
        lits0 = _enum_literals(fact, low)
        if f2 == fact and not lits0 and "qq" not in low:
            neg = bool(re.search(r"is not|isn't|something other than", low))
            return {"fact": fact, "op": "neq" if neg else "eq", "value": v2}
    lits = _enum_literals(fact, low)
    if lits and "qq" not in low:
        if re.search(r"\bis none of\b", low):
            return {"fact": fact, "op": "not_in", "value": lits}
        if re.search(r"\bis one of\b", low):
            return {"fact": fact, "op": "in", "value": lits}
        neg = bool(re.search(r"is not equal to|is something other than", low))
        return {"fact": fact, "op": "neq" if neg else "eq", "value": lits[0]}
    if fact in ("counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home", "event.success") and not re.search(r"\b(true|false|null)\b|the number|the string", low):
        neg = bool(re.search(r"\bnot\b|n't|outside|away from", low)) and fact != "counterparty.is_new"
        return {"fact": fact, "op": "eq", "value": not neg}
    op, val = _comparator(low_nowin if fact.startswith("f.") else low, quotes)
    if op is None:
        # enums said in plain words
        f2, v2 = _enum_value(low)
        if f2 == fact:
            neg = bool(re.search(r"is not|isn't|something other than", low))
            return {"fact": fact, "op": "neq" if neg else "eq", "value": v2}
        raise ParseError(f"no comparator: {t!r}")
    return {"fact": fact, "op": op, "value": val}


def parse_rule(text):
    # Protect quoted literals FIRST (audit: quoted outcome corruption).
    # A memo containing "decline" must not flip the decision: outcome,
    # reason, freeze and stop extraction all run on placeholder-masked
    # text, and the original literals are restored untouched.
    masked, quotes0 = _protect(text)
    masked = re.sub(r"\s+", " ", masked)
    then, stop = _outcome(masked)
    body = _strip_outcome(masked)
    body, quotes = _protect(body)
    quotes = quotes0 + quotes
    body = re.sub(r"\s+", " ", body).strip()
    body = re.sub(r"^(?:if|when|where)\s+", "", body, flags=re.I)
    body = re.sub(r"\s+(?:when|if)\s+", " ", body, flags=re.I)
    body = re.sub(r"[,.\s]*\bthen\b[,.\s]*$", "", body, flags=re.I)
    body = re.sub(r"^[\s,.]*(?:when|if)\b", "", body, flags=re.I).strip(" ,.;")
    # sentences: join with "and" at top level
    sentences = [s for s in re.split(r"\.\s+", body) if s.strip(" ,.;")]
    conds = [_parse_cond(re.sub(r"^(?:if|when)\s+", "", s.strip(), flags=re.I), quotes) for s in sentences]
    when = conds[0] if len(conds) == 1 else {"all": conds}
    return {"when": when, "then": then, "stop": stop}
