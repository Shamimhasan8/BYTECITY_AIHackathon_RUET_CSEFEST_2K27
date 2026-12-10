"""Session coordinator (Problem Statement §§5, 9, 10.2).

Per-session locking and sequencing rules:
- session_id lookup: first event creates it (SESSION_START); later events
  referencing an unknown session answer 400 UNKNOWN_SESSION.
- strictly increasing seq per session; duplicates replay the stored
  response (idempotency), skipping a seq never blocks later seqs.
- gap timeout: when seq > next_expected, park the event in a waiting map;
  a timer resolves it after gap_timeout_ms if the hole was never filled.
- everything happens under the session's lock, so concurrent requests of
  the same session serialise in arrival order.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Callable

from .errors import ApiError, stale_seq, unknown_session
from .schemas import validate_event
from .ledger import SessionState


class Coordinator:
    """Global coordinator: maps session_id → guarded SessionState."""

    def __init__(self, gap_resolver: Callable | None = None) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, _GuardedSession] = {}
        self._gap_resolver = gap_resolver

    def get_or_create(self, session_id: str) -> "_GuardedSession":
        with self._lock:
            gs = self._sessions.get(session_id)
            if gs is None:
                gs = _GuardedSession(session_id)
                self._sessions[session_id] = gs
            return gs

    def lookup(self, session_id: str) -> "_GuardedSession | None":
        with self._lock:
            return self._sessions.get(session_id)

    def submit(self, ev: dict) -> dict:
        """Process one validated event under its session lock.

        Attaches the parsed event time (__ts) once; every downstream stage
        (features, facts, history) relies on it.
        """
        session_id = ev["session_id"]
        gs = self.get_or_create(session_id)
        with gs.lock:
            if "__ts" not in ev:
                ev["__ts"] = _parse_ts(ev.get("ts"))
            return self._process(gs, ev)

    # -- internal ---------------------------------------------------------

    def _process(self, gs: "_GuardedSession", ev: dict) -> dict:
        seq = ev["seq"]
        state = gs.state

        # SESSION_START: allowed only for a session with no state yet.
        if ev["type"] == "SESSION_START":
            if gs.started:
                # already started: same seq → idempotent replay
                if seq in state.responses:
                    return state.responses[seq]
                raise ApiError(400, "PAYLOAD_MISMATCH")
            return gs.handle_session_start(ev)

        # Any other event for an unstarted session is unknown.
        if not gs.started:
            raise unknown_session()

        # Duplicate seq: replay stored response (idempotency).
        if seq in state.responses:
            stored_payload = state.stored_payloads.get(seq)
            if stored_payload is not None and _payload_of(ev) != stored_payload:
                raise ApiError(409, "PAYLOAD_MISMATCH")
            return state.responses[seq]

        # Ordering: a seq we have already applied or given up on is stale,
        # unless the hole was skipped by the gap timeout (then the late
        # event still applies — its hole was already marked).
        if seq < state.next_expected_seq and seq <= state.skipped_up_to:
            # The hole for this seq was skipped: apply now, out of order.
            return gs.apply(ev)
        if seq < state.next_expected_seq or seq < gs.highest_applied:
            raise stale_seq()

        # Gap: park and wait up to gap_timeout_ms for the missing seq.
        if seq > state.next_expected_seq:
            return self._handle_gap(gs, ev)

        return gs.apply(ev)

    def _handle_gap(self, gs: "_GuardedSession", ev: dict) -> dict:
        """A hole exists at next_expected_seq; ev (a later seq) is parked.

        Wait up to gap_timeout_ms. If the missing event is delivered from
        another thread, its own submit() call cannot take the lock (we hold
        it), so we poll the waiting map for it. On timeout, give up on the
        hole: mark it skipped, advance next_expected, then apply parked
        events in seq order — the parked event of THIS call last.
        """
        state = gs.state
        gap_ms = max(0, state.gap_timeout_ms)
        gs.waiting[ev["seq"]] = ev
        deadline = time.monotonic() + gap_ms / 1000.0
        while True:
            missing = state.next_expected_seq
            # Hole at `missing`: a skipped hole advances without applying.
            if missing <= state.skipped_up_to:
                state.next_expected_seq = missing + 1
                continue
            if missing in gs.waiting:
                ready = gs.waiting.pop(missing)
                gs.apply(ready)
                state.next_expected_seq = missing + 1
                if missing == ev["seq"]:
                    return state.responses[ev["seq"]]
                continue
            if time.monotonic() >= deadline:
                # Give up on the hole; parked events apply from now on.
                state.skipped_up_to = max(state.skipped_up_to, missing)
                state.next_expected_seq = missing + 1
                continue
            time.sleep(0.005)
        # unreachable: the loop returns when this event's turn comes


def seq_filled(gs: "_GuardedSession", seq: int) -> bool:
    return seq in gs.waiting or seq <= gs.state.skipped_up_to


def _payload_of(ev: dict) -> str:
    import json
    body = {k: v for k, v in ev.items()
            if k != "received_at" and not k.startswith("__")}
    return json.dumps(body, sort_keys=True, separators=(",", ":"),
                      default=str)


def _parse_ts(value) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S+06:00")


class _GuardedSession:
    """One session + its lock. apply() is called under the lock only."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.lock = threading.Lock()
        self.started = False
        self.state: SessionState | None = None
        self.waiting: dict[int, dict] = {}
        self.highest_applied = 0

    def handle_session_start(self, ev: dict) -> dict:
        from .pipeline import process_session_start
        validate_event(ev, account_ids=None)
        response, state = process_session_start(ev)
        self.state = state
        self.started = True
        self.highest_applied = ev["seq"]
        return response

    def apply(self, ev: dict) -> dict:
        from .pipeline import process_event
        # Type-specific validation needs the configured accounts.
        validate_event(ev, account_ids=frozenset(self.state.accounts))
        response = process_event(ev, self.state)
        self.highest_applied = max(self.highest_applied, ev["seq"])
        return response
