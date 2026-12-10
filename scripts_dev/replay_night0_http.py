"""HTTP-level Night 0 replay through the real FastAPI app (TestClient).

Verifies the full stack: JSON parsing, validation, coordinator, pipeline,
and the exact response bodies — through POST /events, as the grader does.
"""
from __future__ import annotations

import json
import sys

from fastapi.testclient import TestClient

from night_watch.main import app

NIGHT0 = "/tmp/nightwatch-extract/problem_set/Night_Watch_Night_0.json"


def main() -> int:
    data = json.load(open(NIGHT0))
    order = data["deliveries"]
    wave = data["waves"][0]
    if wave["kind"] == "ooo":
        ooo_positions = [i for i, d in enumerate(order)
                         if d.get("wave") == "ooo"]
        first_pos = min(ooo_positions)
        seq_to_pos = {order[i]["event"]["seq"]: i
                      for i in ooo_positions}
        seq_positions = [i for i in range(len(order))
                         if i not in ooo_positions]
        head = [i for i in seq_positions if i < first_pos]
        tail = [i for i in seq_positions if i > first_pos]
        delivery_order = head + [seq_to_pos[s] for s in wave["order"]] + tail
        ordered = [order[i] for i in delivery_order]
    else:
        ordered = order

    client = TestClient(app)
    failures = []
    for d in ordered:
        ev = d["event"]
        r = client.post("/events", json=ev)
        if r.status_code != d["status"]:
            failures.append((ev["seq"], f"status {r.status_code}"))
            print(f"FAIL seq={ev['seq']:3d} status={r.status_code} "
                  f"expected {d['status']}: {r.text[:200]}")
            continue
        body = r.json()
        ok = _compare(body, d["body"])
        tag = "OK " if ok else "FAIL"
        print(f"{tag} seq={ev['seq']:3d} {ev['type']:14s} "
              f"-> {body.get('decision')}")
        if not ok:
            failures.append((ev["seq"], "body"))
            print("   expected:", json.dumps(d["body"], sort_keys=True))
            print("   got     :", json.dumps(body, sort_keys=True))
    print()
    print("failures:", failures if failures else "none")
    return 1 if failures else 0


def _compare(got: dict, expected: dict) -> bool:
    for key in ("decision", "reason_codes", "matched_rules", "actions"):
        if key in expected and got.get(key) != expected[key]:
            return False
    if "balance_after" in expected and got.get("balance_after") \
            != expected["balance_after"]:
        return False
    if "facts" in expected and got.get("facts") != expected["facts"]:
        return False
    return True


if __name__ == "__main__":
    sys.exit(main())
