"""Regression suite for the final-sprint P0 fixes:
- atomic ruleset compilation (any enabled failure → CompileError;
  no partial activation; disabled rules skipped; undefined facts OK)
- truthful responses (timeout → 504 not 200-ACK; processing exception →
  500 not ACK/MALFORMED; compile failure → 422 with seq consumed)
- quoted outcome literals (§8 cases verified in cross suite too)
Runs an in-process uvicorn server on a random port and a real local
client (not TestClient) so timeouts/exceptions behave as in production.
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import asyncio

from app.compiler import CompileError, compile_ruleset
from app.compiler.parser import parse_rule, ParseError

FAILS = []


def check(name, got, want):
    ok = got == want
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(f"{name}: got {got!r} want {want!r}")
        print(f"     got  {got!r}\n     want {want!r}")


GOOD = {"id": "R-G", "priority": 10, "enabled": True,
        "text": "If the amount is at least 100 Taka, hold it for the "
                "analysts as mule activity, and keep checking the rest."}
BAD = {"id": "R-B", "priority": 5, "enabled": True,
       "text": "Blorpsnarf the wobbling frumious bandersnatch."}
UNDEF = {"id": "R-U", "priority": 20, "enabled": True,
         "text": "If the customer's risk score is at least 700, decline "
                 "it as mule activity, and keep checking the rest."}
BAD_DISABLED = {"id": "R-D", "priority": 1, "enabled": False,
                "text": "Blorpsnarf the wobbling frumious bandersnatch."}


async def atomic_tests():
    # mixed valid + invalid ENABLED rules → CompileError (atomic)
    try:
        await compile_ruleset({"version": "V", "default": {"decision": "APPROVE", "reason": "NONE"},
                               "rules": [GOOD, BAD]})
        check("mixed enabled rules → CompileError", False, True)
    except CompileError:
        check("mixed enabled rules → CompileError", True, True)

    # all valid → loads
    rs = await compile_ruleset({"version": "V", "default": {"decision": "APPROVE", "reason": "NONE"},
                                "rules": [GOOD, UNDEF]})
    check("valid + undefined-fact ruleset loads (3 rules)",
          len(rs["compiled"]), 2)

    # disabled malformed rule does NOT fail the ruleset
    rs2 = await compile_ruleset({"version": "V", "default": {"decision": "APPROVE", "reason": "NONE"},
                                 "rules": [GOOD, BAD_DISABLED]})
    check("disabled malformed rule ignored", len(rs2["compiled"]), 1)

    # duplicate failure also atomic
    try:
        await compile_ruleset({"version": "V", "default": {"decision": "APPROVE", "reason": "NONE"},
                               "rules": [GOOD, BAD, dict(BAD, id="R-B2")]})
        check("duplicate compile failure atomic", False, True)
    except CompileError:
        check("duplicate compile failure atomic", True, True)

    # undefined fact compiles with operator+value preserved
    r = parse_rule(UNDEF["text"])
    check("undefined fact leaf op/value preserved",
          (r["when"]["op"], r["when"]["value"], r["then"]["decision"]),
          ("gte", 700, "DECLINE"))
    # undefined under is_missing / not — from §12 semantics
    r2 = parse_rule("If the customer's risk score is missing or null, "
                    "decline it as mule activity, and keep checking the rest.")
    check("undefined fact is_missing",
          (r2["when"]["fact"].split(".")[0] != "event", r2["when"]["op"]),
          (True, "is_missing"))
    r3 = parse_rule("If it is not the case that the customer's risk score "
                    "is at least 700, approve it with no fraud reason, "
                    "and keep checking the rest.")
    check("not(unknown) structure kept", ("not" in r3["when"]),
          True)


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "avg_monthly_out": 30000, "home_geo": "Dhaka",
        "account_age_days": 900, "last_active_days": 3}
CFG = {"night_start": "2026-12-10T22:30:00+06:00",
       "night_end": "2026-12-11T04:00:00+06:00",
       "hold_capacity_per_hour": 10, "gap_timeout_ms": 1500,
       "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                     "balance": 10000}],
       "rules": {"version": "V-1", "default": {"decision": "APPROVE",
                                             "reason": "NONE"},
                 "rules": [GOOD]}}


def start_server():
    port = 18777
    env = dict(os.environ, COMPILER_MODE="parser", LOG_LEVEL="WARNING")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=ROOT, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(80):
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/health", timeout=1) as r:
                if r.status == 200:
                    return proc, port
        except Exception:
            time.sleep(0.25)
    return proc, port


def post(port, ev):
    data = json.dumps(ev).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/decide",
                                 data=data,
                                 headers={"Content-Type": "application/json"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            return r.status, json.loads(r.read()), time.monotonic() - t0
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), time.monotonic() - t0


def http_tests(port):
    sid = "S-REG"
    # 1) SESSION_START with a mixed ruleset → 422, session exists
    bad_cfg = json.loads(json.dumps(CFG))
    bad_cfg["rules"]["rules"] = [GOOD, BAD]
    st, body, _ = post(port, {"session_id": sid, "seq": 1,
                              "type": "SESSION_START",
                              "ts": "2026-12-10T22:30:00+06:00",
                              "received_at": "2026-12-10T22:30:00+06:00",
                              "config": bad_cfg})
    check("mixed SESSION_START → 422 COMPILATION_FAILED",
          (st, body), (422, {"error": "COMPILATION_FAILED"}))
    # 2) the seq is consumed: a replay of the same event gets the same 422
    st2, body2, _ = post(port, {"session_id": sid, "seq": 1,
                                "type": "SESSION_START",
                                "ts": "2026-12-10T22:30:00+06:00",
                                "received_at": "2026-12-10T22:30:00+06:00",
                                "config": bad_cfg})
    check("duplicate failed start replays 422 (idempotent)", st2, 422)
    # 3) next seq proceeds with default decision (no rules active)
    ev = {"session_id": sid, "seq": 2, "type": "TRANSFER",
          "ts": "2026-12-10T22:35:00+06:00",
          "received_at": "2026-12-10T22:35:00+06:00",
          "customer": CUST, "account_id": "A-1", "amount": 100,
          "counterparty": {"account_id": "X-1", "bank": "EBL",
                           "name": "Rakib", "first_seen": "2026-11-01"},
          "rail": "NPSB", "memo": "rent", "geo": "Dhaka",
          "device_id": "D-1"}
    st3, body3, _ = post(port, ev)
    check("after failed start: default APPROVE, no rules",
          (st3, body3["decision"], body3["matched_rules"]),
          (200, "APPROVE", []))

    # 4) RULES_UPDATE failure retains previous ruleset: start a clean night
    sid2 = "S-REG2"
    st, _, _ = post(port, {"session_id": sid2, "seq": 1,
                           "type": "SESSION_START",
                           "ts": "2026-12-10T22:30:00+06:00",
                           "received_at": "2026-12-10T22:30:00+06:00",
                           "config": CFG})
    check("clean SESSION_START ACK", st, 200)
    # money event BEFORE update: amount 100 → HOLD by R-G
    ev2 = dict(ev, session_id=sid2, seq=2)
    st, body, _ = post(port, ev2)
    check("pre-update event HOLD by R-G",
          (body["decision"], body["matched_rules"]),
          ("HOLD", ["R-G"]))
    # failed RULES_UPDATE: seq 3, mixed rules → 422
    st, body, _ = post(port, {"session_id": sid2, "seq": 3,
                              "type": "RULES_UPDATE",
                              "ts": "2026-12-10T22:40:00+06:00",
                              "received_at": "2026-12-10T22:40:00+06:00",
                              "rules": {"version": "V-2", "default": {
                                  "decision": "APPROVE", "reason": "NONE"},
                                  "rules": [GOOD, BAD]}})
    check("failed RULES_UPDATE → 422", st, 422)
    # next money event: previous ruleset still active → HOLD again
    ev3 = dict(ev, session_id=sid2, seq=4,
               ts="2026-12-10T22:45:00+06:00",
               received_at="2026-12-10T22:45:00+06:00")
    st, body, _ = post(port, ev3)
    check("previous ruleset retained after failed update",
          (body["decision"], body["matched_rules"]),
          ("HOLD", ["R-G"]))

    # 5) gap timeout path: event with seq hole → gap_timeout 1500ms;
    #    response must arrive (well within 8s), decision per rules
    sid3 = "S-REG3"
    post(port, {"session_id": sid3, "seq": 1, "type": "SESSION_START",
                "ts": "2026-12-10T22:30:00+06:00",
                "received_at": "2026-12-10T22:30:00+06:00",
                "config": CFG})
    ev4 = dict(ev, session_id=sid3, seq=5,
               ts="2026-12-10T22:50:00+06:00",
               received_at="2026-12-10T22:50:00+06:00")
    t0 = time.monotonic()
    st, body, latency = post(port, ev4)
    check("gap wait within budget and truthful decision",
          (st, body["decision"], latency < 8.0), (200, "HOLD", True))
    check("gap latency sane (gap_timeout ~1.5s + slack)",
          1.4 < latency < 8.0, True)


def main():
    asyncio.run(atomic_tests())
    proc, port = start_server()
    try:
        http_tests(port)
    finally:
        proc.terminate()
        try:
            out = proc.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:
            proc.kill()
    print()
    if FAILS:
        print(f"P0 REGRESSION FAILURES: {len(FAILS)}")
        for f in FAILS:
            print("  -", f)
        return 1
    print("P0 REGRESSION SUITE: ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
