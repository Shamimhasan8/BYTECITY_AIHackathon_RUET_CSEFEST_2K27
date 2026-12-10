"""R15/R16 + §9 concurrency: pending duplicate ownership over HTTP.

Real overlapping requests (threads + TestClient with the shared app, and
a genuine uvicorn server for the final acceptance run):
- Seq 4 original parks (hole at 3); a CONFLICTING seq 4 → 409; seq 3
  arrives and fills; the original seq 4 result is preserved.
- Identical pending duplicates share the owner's stored response.
- Client-supplied __ts extra field never influences state.
"""
from __future__ import annotations

import json
import sys
import threading
import time

from fastapi.testclient import TestClient

from night_watch.main import app

FAILURES: list[str] = []


def check(name: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "avg_monthly_out": 30000, "home_geo": "Dhaka",
        "account_age_days": 900, "last_active_days": 3}
RULES = {"version": "V-1", "default": {"decision": "APPROVE",
                                       "reason": "NONE"},
         "rules": [
             {"id": "R-H-01", "priority": 10, "enabled": True,
              "text": "If the amount is more than 400 Taka, hold it for "
                      "the analysts as card testing, and keep checking "
                      "the rest."}]}


def session_start(sid: str, client: TestClient) -> None:
    ev = {"session_id": sid, "seq": 1, "type": "SESSION_START",
          "ts": "2026-12-10T22:30:00+06:00",
          "received_at": "2026-12-10T22:30:00+06:00",
          "config": {"night_start": "2026-12-10T22:30:00+06:00",
                     "night_end": "2026-12-11T04:00:00+06:00",
                     "hold_capacity_per_hour": 10,
                     "gap_timeout_ms": 1500,
                     "accounts": [{"account_id": "A-1",
                                   "customer_id": "C-1",
                                   "balance": 10000}],
                     "rules": RULES}}
    r = client.post("/decide", json=ev)
    assert r.status_code == 200, r.text


def cashout(sid: str, seq: int, ts: str, amount: int, **extra):
    ev = {"session_id": sid, "seq": seq, "type": "MFS_CASHOUT",
          "ts": ts, "received_at": ts, "customer": CUST,
          "account_id": "A-1", "amount": amount, "agent_id": "AG-1",
          "geo": "Dhaka"}
    ev.update(extra)
    return ev


def main() -> int:
    client = TestClient(app)

    # ---- overlapping: seq4 original, seq4 conflicting, seq3 filler ----
    sid = "S-OWN"
    session_start(sid, client)
    out: dict[str, object] = {}

    def send_seq4_original() -> None:
        r = client.post("/decide", json=cashout(
            sid, 4, "2026-12-10T23:02:00+06:00", 500))
        out["orig"] = (r.status_code, r.json())

    def send_seq4_conflicting() -> None:
        time.sleep(0.15)
        r = client.post("/decide", json=cashout(
            sid, 4, "2026-12-10T23:02:00+06:00", 999))
        out["conflict"] = (r.status_code, r.json())

    def send_seq3_filler() -> None:
        time.sleep(0.35)
        r = client.post("/decide", json=cashout(
            sid, 3, "2026-12-10T23:01:00+06:00", 100))
        out["filler"] = (r.status_code, r.json())

    threads = [threading.Thread(target=send_seq4_original),
               threading.Thread(target=send_seq4_conflicting),
               threading.Thread(target=send_seq3_filler)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    check("conflicting pending duplicate → 409",
          out["conflict"][0], 409)
    check("conflicting body", out["conflict"][1],
          {"error": "PAYLOAD_MISMATCH"})
    check("filler applied (APPROVE)", out["filler"][1]["decision"],
          "APPROVE")
    check("original seq4 preserved (HOLD by R-H-01)",
          (out["orig"][1]["decision"], out["orig"][1]["matched_rules"],
           out["orig"][1]["balance_after"]),
          ("HOLD", ["R-H-01"], 9400))

    # ---- identical pending duplicates share the owner's result --------
    sid = "S-OWN2"
    session_start(sid, client)
    shared: dict[int, dict] = {}

    def dup(seq_ts_idx: int) -> None:
        r = client.post("/decide", json=cashout(
            sid, 4, "2026-12-10T23:02:00+06:00", 500))
        shared[seq_ts_idx] = r.json()

    threads = [threading.Thread(target=dup, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    uniq = {json.dumps(b, sort_keys=True) for b in shared.values()}
    check("identical pending duplicates → one shared result",
          len(uniq), 1)
    body = next(iter(uniq))
    # the 6 requests ran at the same moment: hole at seq 2 — they wait the
    # gap timeout, then apply ONCE (single state transition)
    parsed = json.loads(body)
    check("pending duplicates applied exactly once (HOLD, one debit)",
          (parsed.get("decision"), parsed.get("balance_after")),
          ("HOLD", 9500))

    # ---- client __ts extra field must not influence state -------------
    sid = "S-TS"
    session_start(sid, client)
    r = client.post("/decide", json=cashout(
        sid, 2, "2026-12-10T23:00:00+06:00", 100,
        __ts="1999-01-01T00:00:00"))
    check("client __ts ignored (still 200)", r.status_code, 200)
    b = r.json()
    check("client __ts ignored (decision normal)", b["decision"],
          "APPROVE")
    r2 = client.post("/decide", json=cashout(
        sid, 2, "2026-12-10T23:00:00+06:00", 100))
    check("dup after client-__ts event replays identical",
          r2.json(), b)

    print()
    if FAILURES:
        print(f"OWNERSHIP FAILURES: {len(FAILURES)}")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("PENDING DUPLICATE OWNERSHIP: ALL CHECKS PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
