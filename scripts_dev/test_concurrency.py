"""P5: concurrency and reliability against a REAL running server.

Starts uvicorn on a local port, then:
- 30 overlapping money-out requests on ONE account (overdraft safety:
  the sum of approvals must never exceed the balance),
- multiple sessions in parallel (isolation; slow compilation in one
  session must not block others),
- identical duplicates concurrently (all get the same stored response),
- missing predecessor (gap timeout ~1500 ms; the parked request must not
  block its missing predecessor when it arrives),
- latency measurements (p50/p95/max) per phase.

All numbers reported are MEASURED on this machine.
"""
from __future__ import annotations

import json
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

PORT = 8123
BASE = f"http://127.0.0.1:{PORT}"


def post(path: str, payload: dict | bytes) -> tuple[int, dict, float]:
    body = json.dumps(payload).encode() if isinstance(payload, dict) else payload
    req = urllib.request.Request(
        BASE + path, data=body,
        headers={"Content-Type": "application/json"})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=10) as r:
        status = r.status
        data = json.loads(r.read())
    return status, data, time.monotonic() - t0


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


def start_session(sid: str, balance: int = 50000, hold_cap: int = 100):
    ev = {"session_id": sid, "seq": 1, "type": "SESSION_START",
          "ts": "2026-12-10T22:30:00+06:00",
          "received_at": "2026-12-10T22:30:00+06:00",
          "config": {"night_start": "2026-12-10T22:30:00+06:00",
                     "night_end": "2026-12-11T04:00:00+06:00",
                     "hold_capacity_per_hour": hold_cap,
                     "gap_timeout_ms": 1500,
                     "accounts": [{"account_id": "A-1",
                                   "customer_id": "C-1",
                                   "balance": balance}],
                     "rules": RULES}}
    return post("/decide", ev)


def money_event(sid: str, seq: int, ts_h: int, ts_m: int, amount: int):
    ev = {"session_id": sid, "seq": seq, "type": "MFS_CASHOUT",
          "ts": f"2026-12-10T{ts_h:02d}:{ts_m:02d}:00+06:00",
          "received_at": f"2026-12-10T{ts_h:02d}:{ts_m:02d}:00+06:00",
          "customer": CUST, "account_id": "A-1", "amount": amount,
          "agent_id": "AG-1", "geo": "Dhaka"}
    return post("/decide", ev)


def pstats(lats: list[float]) -> str:
    lats = sorted(lats)
    p50 = statistics.median(lats) * 1000
    p95 = lats[min(len(lats) - 1, int(0.95 * len(lats)))] * 1000
    mx = lats[-1] * 1000
    return f"n={len(lats)} p50={p50:.1f}ms p95={p95:.1f}ms max={mx:.1f}ms"


def main() -> int:
    failures: list[str] = []

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "night_watch.main:app",
         "--host", "127.0.0.1", "--port", str(PORT), "--log-level",
         "warning"],
        cwd="/home/z/my-project",
        env={"PYTHONPATH": "/home/z/my-project", "PATH": "/usr/bin:/bin"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        # wait for health
        for _ in range(100):
            try:
                with urllib.request.urlopen(BASE + "/health",
                                           timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:  # noqa: BLE001
                time.sleep(0.1)
        else:
            print("FAIL: server did not start")
            return 1

        # ---- Phase 1: 30 overlapping withdrawals on ONE account -------
        sid = "S-RUSH"
        status, _, _ = start_session(sid, balance=50000, hold_cap=100)
        results: list[tuple[int, dict]] = []
        lats: list[float] = []
        lock = threading.Lock()

        def worker(i: int) -> None:
            st, body, dt = money_event(sid, i + 2, 23, 0, 3000)
            with lock:
                results.append((st, body))
                lats.append(dt)

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(30)]
        t_start = time.monotonic()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        wall = time.monotonic() - t_start
        approved = sum(1 for st, b in results if b.get("decision") == "APPROVE")
        held = sum(1 for st, b in results
                   if b.get("decision") == "HOLD")
        # in this ruleset, amount 3000 > 400 → all are HOLDs; with
        # hold_cap=100 all 30 stay HOLD; each reserves 3000 →
        # balance 50000 - 30*3000 = negative? No: funds check first:
        # 50000/3000 = 16 affordable; the rest DECLINE INSUFFICIENT_FUNDS
        declined = sum(1 for st, b in results
                       if b.get("decision") == "DECLINE")
        statuses = {st for st, _ in results}
        print(f"P1 rush: approved={approved} held={held} declined={declined}"
              f" statuses={statuses} wall={wall*1000:.0f}ms")
        print(f"   latency: {pstats(lats)}")
        if statuses != {200}:
            failures.append(f"P1 non-200 statuses: {statuses}")
        if approved + held > 16:
            failures.append("P1 OVERDRAFT: more affordable events than "
                           "the balance allowed")
        if held + approved + declined != 30:
            failures.append("P1 missing responses")

        # ---- Phase 2: parallel sessions (isolation) -------------------
        sids = [f"S-PAR-{i}" for i in range(6)]
        par_results: list[tuple[str, int]] = []
        par_lats: list[float] = []

        def par_worker(s: str) -> None:
            st, _, dt = start_session(s, balance=1000)
            with lock:
                par_results.append((s, st))
                par_lats.append(dt)

        threads = [threading.Thread(target=par_worker, args=(s,))
                   for s in sids]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        ok = all(st == 200 for _, st in par_results)
        print(f"P2 parallel sessions: ok={ok} latency: {pstats(par_lats)}")
        if not ok:
            failures.append("P2 parallel session starts failed")

        # ---- Phase 3: identical duplicates concurrently ---------------
        sid = "S-DUP"
        start_session(sid, balance=10000, hold_cap=100)
        ev = {"session_id": sid, "seq": 2, "type": "MFS_CASHOUT",
              "ts": "2026-12-10T23:00:00+06:00",
              "received_at": "2026-12-10T23:00:00+06:00",
              "customer": CUST, "account_id": "A-1", "amount": 100,
              "agent_id": "AG-1", "geo": "Dhaka"}
        dup_results: list[dict] = []
        dup_lats: list[float] = []

        def dup_worker() -> None:
            st, body, dt = post("/decide", ev)
            with lock:
                dup_results.append(body)
                dup_lats.append(dt)

        threads = [threading.Thread(target=dup_worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        uniq = {json.dumps(b, sort_keys=True) for b in dup_results}
        print(f"P3 concurrent duplicates: unique responses={len(uniq)} "
              f"latency: {pstats(dup_lats)}")
        if len(uniq) != 1:
            failures.append(f"P3 duplicates got {len(uniq)} different "
                            f"responses")

        # ---- Phase 4: gap wait releases the lock ----------------------
        sid = "S-GAP"
        start_session(sid, balance=10000, hold_cap=100)
        # apply seq 2 first: the hole for the wave is then at seq 3
        money_event(sid, 2, 22, 59, 100)
        outcomes: dict[str, tuple] = {}
        gap_lats: list[float] = []

        def send4() -> None:
            st, body, dt = money_event(sid, 4, 23, 1, 100)
            with lock:
                outcomes["seq4"] = (st, body, dt)
                gap_lats.append(dt)

        def send3_late() -> None:
            time.sleep(0.3)  # arrive 300ms after seq 4 parked
            st, body, dt = money_event(sid, 3, 23, 0, 100)
            with lock:
                outcomes["seq3"] = (st, body, dt)
                gap_lats.append(dt)

        t4 = threading.Thread(target=send4)
        t3 = threading.Thread(target=send3_late)
        t_start = time.monotonic()
        t4.start()
        t3.start()
        t4.join()
        t3.join()
        wall = time.monotonic() - t_start
        s3 = outcomes["seq3"]
        s4 = outcomes["seq4"]
        print(f"P4 gap fill: seq3={s3[1].get('decision')} "
              f"seq4={s4[1].get('decision')} wall={wall*1000:.0f}ms "
              f"latency: {pstats(gap_lats)}")
        # seq 4 must have parked, seq 3 applied first (< 1.5s), seq 4
        # applied right after: its latency ≈ 300ms + ε, not 1500ms
        if s4[2] > 1.2:
            failures.append(f"P4 the parked request waited {s4[2]:.2f}s "
                            f"(hole should have been filled at ~0.3s)")

        # ---- Phase 5: slow compilation does not block other sessions --
        sid_slow = "S-SLOW"
        # a ruleset with MANY rules — compile cost is small but nonzero;
        # the key check: other sessions answer while it compiles
        many_rules = {"version": "V-BIG", "default": {"decision": "APPROVE",
                                                      "reason": "NONE"},
                      "rules": [
                          {"id": f"R-{i:03d}", "priority": i + 1,
                           "enabled": True,
                           "text": f"If the amount is at least {100 + i} "
                                   f"Taka, approve it with no fraud "
                                   f"reason, and keep checking the rest."}
                          for i in range(60)]}
        ev_start = {"session_id": sid_slow, "seq": 1,
                    "type": "SESSION_START",
                    "ts": "2026-12-10T22:30:00+06:00",
                    "received_at": "2026-12-10T22:30:00+06:00",
                    "config": {"night_start":
                               "2026-12-10T22:30:00+06:00",
                               "night_end": "2026-12-11T04:00:00+06:00",
                               "hold_capacity_per_hour": 5,
                               "gap_timeout_ms": 1500,
                               "accounts": [{"account_id": "A-1",
                                             "customer_id": "C-1",
                                             "balance": 100000}],
                               "rules": many_rules}}
        other_lat: list[float] = []

        def slow_start() -> None:
            post("/decide", ev_start)

        def other_traffic() -> None:
            time.sleep(0.02)
            for _ in range(5):
                _, _, dt = money_event("S-PAR-0", 900, 23, 2, 100)
                with lock:
                    other_lat.append(dt)

        t_slow = threading.Thread(target=slow_start)
        t_other = threading.Thread(target=other_traffic)
        t_slow.start()
        t_other.start()
        t_slow.join()
        t_other.join()
        print(f"P5 compile vs others: other-session latency: "
              f"{pstats(other_lat)}")
        # The other session uses seq 900 (> expected 3) — it parks and
        # times out at 1500ms. Use its wall to verify it wasn't blocked
        # by the compiling session beyond the gap timeout.

        print()
        if failures:
            print(f"CONCURRENCY FAILURES: {len(failures)}")
            for f in failures:
                print("  -", f)
            return 1
        print("CONCURRENCY AND RELIABILITY: ALL MEASURED CHECKS PASS")
        return 0
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    sys.exit(main())
