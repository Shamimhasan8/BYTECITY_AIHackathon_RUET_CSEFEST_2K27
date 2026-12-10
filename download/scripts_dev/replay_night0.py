"""Night 0 replay: drive the coordinator directly with the official JSON.

The ooo wave (order [4, 3]) delivers seq 4 BEFORE seq 3 — the coordinator
must park 4, wait the gap timeout, and resolve in a deterministic way that
still produces the graded answers.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

from night_watch.coordinator import Coordinator

NIGHT0 = "/tmp/nightwatch-extract/problem_set/Night_Watch_Night_0.json"


def add_ts(ev: dict) -> dict:
    ev = dict(ev)
    ev["__ts"] = datetime.strptime(ev["ts"], "%Y-%m-%dT%H:%M:%S+06:00")
    return ev


def main() -> int:
    data = json.load(open(NIGHT0))
    coordinator = Coordinator()
    failures: list[str] = []
    order = [d for d in data["deliveries"]]
    # ooo wave: deliveries[2] is seq 3 and deliveries[3] is seq 4, but the
    # wave order [4, 3] means 4 is delivered first.
    seq_index = {d["event"]["seq"]: i for i, d in enumerate(order)}
    wave = data["waves"][0]
    if wave["kind"] == "ooo":
        # reorder deliveries 3 and 4 per wave order
        delivery_order = []
        for i, d in enumerate(order):
            delivery_order.append(i)
        # build explicit list: for the two ooo indices, deliver per order
        ooo_positions = [i for i, d in enumerate(order)
                         if d.get("wave") == "ooo"]
        seqs_in_ooo = [order[i]["event"]["seq"] for i in ooo_positions]
        # map wave order to positions
        seq_to_pos = {order[i]["event"]["seq"]: i
                      for i in ooo_positions}
        new_order: list[int] = []
        consumed = set()
        for i, d in enumerate(order):
            if i in ooo_positions:
                continue
            new_order.append(i)
            consumed.add(i)
        # insert the ooo block, wave-ordered, at the position of the first
        # ooo delivery
        first_pos = min(ooo_positions)
        head = [i for i in new_order if i < first_pos]
        tail = [i for i in new_order if i > first_pos]
        ooo_block = [seq_to_pos[s] for s in wave["order"]]
        delivery_order = head + ooo_block + tail
        ordered = [order[i] for i in delivery_order]
    else:
        ordered = order

    # Deliver the ooo wave with a 100 ms stagger in parallel threads —
    # the grader's §6.2 timing — so the later seq parks and the earlier
    # one fills the hole within the 1500 ms gap timeout.
    import threading

    results: dict[int, dict] = {}

    def deliver(seq_ev: dict) -> None:
        try:
            results[seq_ev["seq"]] = coordinator.submit(seq_ev)
        except Exception as e:  # noqa: BLE001
            results[seq_ev["seq"]] = {"__error__":
                                       f"{type(e).__name__}: {e}"}

    i = 0
    while i < len(ordered):
        d = ordered[i]
        wave_members = [d] + [o for o in ordered[i + 1:]
                              if o.get("wave") == "ooo"] \
            if d.get("wave") == "ooo" else [d]
        wave_members = wave_members[:1] if d.get("wave") != "ooo" \
            else [x for x in ordered[i:i + len(wave_members)]
                  if x.get("wave") == "ooo"] or wave_members
        if d.get("wave") == "ooo":
            # collect the whole contiguous ooo block
            block = [d]
            j = i + 1
            while j < len(ordered) and ordered[j].get("wave") == "ooo":
                block.append(ordered[j])
                j += 1
            threads = []
            for k, member in enumerate(block):
                ev = add_ts(member["event"])
                t = threading.Timer(
                    0.1 * k,
                    lambda e=ev: deliver(e))
                t.start()
                threads.append(t)
            for t in threads:
                t.join()
            i = j
            continue
        ev = add_ts(d["event"])
        deliver(ev)
        i += 1

    for d in ordered:
        ev = d["event"]
        response = results.get(ev["seq"], {"__error__": "missing"})
        expected = d["body"]
        ok = _compare(response, expected, d["status"])
        tag = "OK " if ok else "FAIL"
        print(f"{tag} seq={ev['seq']:3d} {ev['type']:14s}")
        if not ok:
            failures.append(ev["seq"])
            print("   expected:", json.dumps(expected, sort_keys=True))
            print("   got     :", json.dumps(response, sort_keys=True,
                                             default=str))
    print()
    print("failures:", failures if failures else "none")
    return 1 if failures else 0


def _compare(got: dict, expected: dict, status: int) -> bool:
    if "__error__" in got:
        return False
    for key in ("decision",):
        if got.get(key) != expected.get(key):
            return False
    if "reason_codes" in expected:
        if got.get("reason_codes") != expected["reason_codes"]:
            return False
    if "matched_rules" in expected:
        if got.get("matched_rules") != expected["matched_rules"]:
            return False
    if "balance_after" in expected:
        if got.get("balance_after") != expected["balance_after"]:
            return False
    if "facts" in expected:
        if got.get("facts") != expected["facts"]:
            return False
    return True


if __name__ == "__main__":
    sys.exit(main())
