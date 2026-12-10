"""Replay a night file (e.g. Night_Watch_Night_0.json) like the grader does and diff the answers.

  python tests/replay.py                      # in-process (no server needed)
  python tests/replay.py --url https://your-app.example.com
"""
import argparse, asyncio, json, os, sys, uuid
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import httpx

GRADED = ["decision", "reason_codes", "matched_rules", "actions", "balance_after"]


def diff(expected_status, expected, status, got):
    errs = []
    if status != expected_status:
        errs.append(f"status {status} != {expected_status}")
    if "error" in expected:
        if got.get("error") != expected["error"]:
            errs.append(f"error {got.get('error')} != {expected['error']}")
        return errs
    for k in GRADED:
        if k in expected and got.get(k) != expected.get(k):
            errs.append(f"{k}: {got.get(k)!r} != {expected.get(k)!r}")
    for k, v in (expected.get("facts") or {}).items():
        gv = (got.get("facts") or {}).get(k, "<absent>")
        if gv != v or type(gv) is not type(v):
            errs.append(f"facts[{k}]: {gv!r} != {v!r}")
    return errs


async def run(path, url):
    night = json.load(open(path))
    sid = f"T-{uuid.uuid4().hex[:8]}"
    if url:
        client = httpx.AsyncClient(base_url=url, timeout=10)
    else:
        from app.main import app
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=10)
    r = await client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}, r.text
    dels = night["deliveries"]
    orders = night.get("waves", [])
    results = [None] * len(dels)

    async def send(i, delay=0.0):
        await asyncio.sleep(delay)
        ev = dict(dels[i]["event"], session_id=sid)
        r = await client.post("/decide", content=json.dumps(ev))
        try:
            body = r.json()
        except Exception:
            body = {"_raw": r.text}
        results[i] = (r.status_code, body)

    i = 0
    while i < len(dels):
        d = dels[i]
        if d.get("wave") == "ooo":
            blk = d.get("block", 0)
            idxs = [j for j in range(i, len(dels)) if dels[j].get("wave") == "ooo" and dels[j].get("block") == blk]
            order = orders[blk]["order"] if blk < len(orders) else [dels[j]["event"]["seq"] for j in idxs]
            by_seq = {dels[j]["event"]["seq"]: j for j in idxs}
            await asyncio.gather(*(send(by_seq[s], k * 0.05) for k, s in enumerate(order) if s in by_seq))
            i = max(idxs) + 1
        else:
            await send(i)
            i += 1
    bad = 0
    for d, (st, body) in zip(dels, results):
        e = diff(d["status"], d["body"], st, body)
        seq = d["event"]["seq"]
        print(f"seq {seq:>3} {d['event']['type']:<15} {'OK ' if not e else 'BAD'} {st} {json.dumps(body)[:160]}")
        for x in e:
            print("        ", x)
        bad += bool(e)
    print(f"\n{len(dels) - bad}/{len(dels)} deliveries fully correct")
    await client.aclose()
    return bad


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("night", nargs="?", default=os.path.join(os.path.dirname(__file__), "fixtures", "Night_Watch_Night_0.json"))
    ap.add_argument("--url")
    a = ap.parse_args()
    sys.exit(1 if asyncio.run(run(a.night, a.url)) else 0)
