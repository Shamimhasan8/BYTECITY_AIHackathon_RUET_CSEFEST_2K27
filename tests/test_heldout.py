"""184 held-out (four independent rounds: 30 + 54 + 50 + 50) rule texts written independently from the spec, not by the parser's author,
compiled by the deterministic parser and compared exactly with hand-written expected rules."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.compiler import normalize
from app.compiler.parser import parse_rule
from app.keywords import KNOWN_FACTS

def same(e, g):
    if isinstance(e, dict) and ("all" in e or "any" in e):
        k = "all" if "all" in e else "any"
        if not isinstance(g, dict) or k not in g or len(g[k]) != len(e[k]):
            return False
        left = list(g[k])
        for c in e[k]:
            hit = next((x for x in left if same(c, x)), None)
            if hit is None:
                return False
            left.remove(hit)
        return True
    if isinstance(e, dict) and "not" in e:
        return isinstance(g, dict) and "not" in g and same(e["not"], g["not"])
    if e.get("fact") == "UNDEFINED":
        return g.get("fact") not in KNOWN_FACTS and not str(g.get("fact")).startswith("event.") and g.get("op") == e["op"]
    if g.get("fact") != e["fact"] or g.get("op") != e["op"]:
        return False
    if e["op"] == "is_missing":
        return True
    return json.dumps(g.get("value"), sort_keys=True) == json.dumps(e["value"], sort_keys=True)

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
cases = json.load(open(os.path.join(FIX, "heldout_rules.json"))) + json.load(open(os.path.join(FIX, "heldout_rules_2.json"))) \
    + json.load(open(os.path.join(FIX, "heldout_rules_3.json"))) \
    + json.load(open(os.path.join(FIX, "heldout_rules_4.json")))
ok = 0
for i, c in enumerate(cases, 1):
    e = c["expected"]
    try:
        g = normalize(parse_rule(c["text"]))
        good = same(e["when"], g["when"]) and g["then"]["decision"] == e["then"]["decision"] \
            and g["then"]["reason"] == e["then"]["reason"] and bool(g["then"]["freeze"]) == bool(e["then"]["freeze"]) \
            and g["stop"] == e["stop"]
    except Exception as ex:
        g, good = repr(ex), False
    ok += good
    if not good:
        print(f"FAIL #{i}: {c['text']}\n  got {g}")
print(f"held-out {ok}/{len(cases)}")
sys.exit(0 if ok == len(cases) else 1)
