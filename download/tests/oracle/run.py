"""Independent differential test: oracle.py was written from the spec only (without reading app/). Usage: python3 tests/oracle/run.py <seed0> <seed1>"""
import asyncio, json, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import httpx, logging
logging.getLogger("httpx").setLevel(logging.WARNING)
from app.main import app
from app import compiler
import oracle, gen


def tj(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


async def run_app(c, events, compiled):
    compiler._CACHE.update(compiled)
    out = []
    for e in events:
        r = await c.post("/decide", content=json.dumps(e))
        out.append((r.status_code, r.json()))
    return out


def compare(events, exp, got):
    diffs = []
    for e, x, (st, g) in zip(events, exp, got):
        s = e["seq"]
        if st != 200:
            diffs.append((s, e["type"], "status", 200, (st, g)))
            continue
        for k in ("decision", "reason_codes", "matched_rules", "actions"):
            if tj(x[k]) != tj(g.get(k)):
                diffs.append((s, e["type"], k, x[k], g.get(k)))
        if "balance_after" in x:
            if tj(x["balance_after"]) != tj(g.get("balance_after")):
                diffs.append((s, e["type"], "balance_after", x["balance_after"], g.get("balance_after")))
        elif g.get("balance_after") is not None:
            diffs.append((s, e["type"], "balance_after(nonmoney)", None, g.get("balance_after")))
        if "facts" in x:
            gf = g.get("facts") or {}
            for fk, fv in x["facts"].items():
                if fk not in gf or tj(gf[fk]) != tj(fv):
                    diffs.append((s, e["type"], "facts." + fk, fv, gf.get(fk, "<absent>")))
            for fk in gf:
                if fk.startswith("event."):
                    diffs.append((s, e["type"], "facts-echo", None, fk))
    return diffs


async def main(n0, n1, verbose):
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30)
    nights = evs = 0
    bad = {}
    for seed in range(n0, n1):
        events, compiled = gen.gen_night(seed)
        exp = oracle.run_night(events, compiled)
        got = await run_app(c, events, compiled)
        nights += 1
        evs += len(events)
        d = compare(events, exp, got)
        if d:
            bad[seed] = d
            if verbose:
                print("SEED", seed)
                for x in d[:6]:
                    print("  ", x)
    print(f"nights={nights} events={evs} mismatching_nights={len(bad)}")
    from collections import Counter
    cnt = Counter(x[2].split(".")[0] if not x[2].startswith("facts.") else x[2] for v in bad.values() for x in v)
    print(cnt.most_common(30))
    return bad


if __name__ == "__main__":
    a, b = int(sys.argv[1]), int(sys.argv[2])
    sys.exit(1 if asyncio.run(main(a, b, len(sys.argv) > 3)) else 0)
