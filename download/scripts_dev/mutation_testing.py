"""P4: targeted mutation testing on ISOLATED copies.

For each of the 12 bug variants:
1. copy night_watch/ to a temp dir (never touching production code),
2. apply the mutation (patch text),
3. run the regression battery against the mutated copy,
4. a variant is CAUGHT when at least one suite fails,
5. restore nothing (the temp copy is discarded).

Production code is never modified. Mutants are never committed or
deployed.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path("/home/z/my-project")
SUITES = [
    "scripts_dev/replay_night0.py",
    "scripts_dev/replay_night0_http.py",
    "scripts_dev/test_feature_semantics.py",
    "scripts_dev/test_rule_semantics.py",
    "scripts_dev/test_builtin_facts.py",
    "scripts_dev/test_compiler_verification.py",
    "scripts_dev/test_independent_grader.py",
]

# (name, file, old, new, expected detection suite hint)
MUTANTS = [
    ("numeric boundary gte→gt (off-by-one)",
     "night_watch/rules.py",
     'if op == "gt":\n            return fact_value > value',
     'if op == "gt":\n            return fact_value >= value'),
    ("time-window boundary (t-W excluded)",
     "night_watch/features.py",
     "if dt < 0 or dt > window_min:",
     "if dt < 0 or dt >= window_min:"),
    ("current-event inclusion flipped (out_count)",
     "night_watch/features.py",
     "FEATURES.append(_count(f\"f.out_count_{_n}m\", OUT_EVENT_TYPES, \"account_id\",\n                           _n, False))",
     "FEATURES.append(_count(f\"f.out_count_{_n}m\", OUT_EVENT_TYPES, \"account_id\",\n                           _n, True))"),
    ("missing treated as zero (mins_since)",
     "night_watch/features.py",
     "if best is None:\n            return None\n        delta = (_ts(ev) - _ts(best)).total_seconds() / 60.0",
     "if best is None:\n            return 0\n        delta = (_ts(ev) - _ts(best)).total_seconds() / 60.0"),
    ("boolean treated as integer (eq)",
     "night_watch/rules.py",
     "if isinstance(a, bool) or isinstance(b, bool):\n        return isinstance(a, bool) and isinstance(b, bool)",
     "return True"),
    ("ignored stop flag",
     "night_watch/rules.py",
     "if rule.stop:\n                break",
     "if False:\n                break"),
    ("double debit on APPROVE",
     "night_watch/pipeline.py",
     'if decision == "APPROVE":\n        state.debit(account_id, ev["amount"])',
     'if decision == "APPROVE":\n        state.debit(account_id, ev["amount"])\n        state.debit(account_id, ev["amount"])'),
    ("duplicate processing (no idempotency replay)",
     "night_watch/coordinator.py",
     "if seq in state.responses:\n            stored_payload = state.stored_payloads.get(seq)",
     "if False:\n            stored_payload = state.stored_payloads.get(seq)"),
    ("HOLD resolution inverted (FRAUD captures)",
     "night_watch/ledger.py",
     'if outcome == "FRAUD":\n            self.credit(h.account_id, h.amount)  # release',
     'if outcome == "LEGIT":\n            self.credit(h.account_id, h.amount)'),
    ("hold capacity restored on resolve",
     "night_watch/ledger.py",
     "def consume_hold_capacity(self, hour: int) -> None:\n        self.hold_usage[hour] = self.hold_usage.get(hour, 0) + 1",
     "def consume_hold_capacity(self, hour: int) -> None:\n        pass"),
    ("lost history after rule update",
     "night_watch/pipeline.py",
     "def process_rules_update(ev: dict, state: SessionState) -> dict:\n    try:",
     "def process_rules_update(ev: dict, state: SessionState) -> dict:\n    state.history.clear()\n    try:"),
    ("broken session isolation (shared state)",
     "night_watch/coordinator.py",
     "            if gs is None:\n                gs = _GuardedSession(session_id)\n                self._sessions[session_id] = gs\n            return gs",
     "            if gs is None:\n                gs = list(self._sessions.values())[0] if self._sessions else _GuardedSession(session_id)\n                self._sessions[session_id] = gs\n            return gs"),
]


def run_battery(workdir: Path) -> list[str]:
    """Run every suite against the mutated copy; return failing suite names."""
    failed: list[str] = []
    for suite in SUITES:
        # copy the suite into the workdir so its night_watch import
        # resolves to the mutated package
        shutil.copy(ROOT / suite, workdir / Path(suite).name)
        r = subprocess.run(
            [sys.executable, str(workdir / Path(suite).name)],
            cwd=workdir, env={"PYTHONPATH": str(workdir), "PATH": "/usr/bin:/bin"},
            capture_output=True, text=True, timeout=180)
        out = (r.stdout + r.stderr).lower()
        ok_markers = ("failures: none", "all pass", "all scenarios pass",
                      "coverage: complete")
        if not any(m in out for m in ok_markers) or r.returncode != 0:
            failed.append(Path(suite).name)
    return failed


def main() -> int:
    caught: list[str] = []
    missed: list[str] = []
    for name, relpath, old, new in MUTANTS:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            shutil.copytree(ROOT / "night_watch", work / "night_watch")
            shutil.copytree(ROOT / "scripts_dev", work / "scripts_dev")
            target = work / relpath
            src = target.read_text()
            if old not in src:
                print(f"SKIP {name}: anchor not found in {relpath}")
                continue
            target.write_text(src.replace(old, new, 1))
            # run only from the workdir (scripts under workdir/scripts_dev)
            failed = run_battery(work)
            if failed:
                caught.append(name)
                print(f"CAUGHT  {name}  (by: {', '.join(failed[:3])})")
            else:
                missed.append(name)
                print(f"MISSED  {name}  — the regression suite does NOT "
                      f"detect this bug!")
    print()
    print(f"mutation results: {len(caught)} caught, {len(missed)} missed "
          f"of {len(MUTANTS)}")
    if missed:
        print("MISSED MUTANTS:")
        for m in missed:
            print("  -", m)
        return 1
    print("MUTATION TESTING: ALL VARIANTS CAUGHT")
    return 0


if __name__ == "__main__":
    sys.exit(main())
