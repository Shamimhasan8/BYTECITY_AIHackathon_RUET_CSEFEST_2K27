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
        (features, facts, history) relies on it. The lock is held only
        for state transitions; a gap wait RELEASES it (cond.wait) so the
        missing event's own request can enter meanwhile.

        __ts is ALWAYS rebuilt from the envelope's ts — a client-supplied
        extra field named __ts is untrusted metadata (§7.2: unlisted
        fields are ignored) and must never influence internal state.
        """
        session_id = ev["session_id"]
        gs = self.get_or_create(session_id)
        ev.pop("__ts", None)
        with gs.lock:
            ev["__ts"] = _parse_ts(ev.get("ts"))
            return self._process(gs, ev)

    # -- internal ---------------------------------------------------------

    def _process(self, gs: "_GuardedSession", ev: dict) -> dict:
        seq = ev["seq"]
        state = gs.state

        # SESSION_START: allowed only for a session with no state yet.
        if ev["type"] == "SESSION_START":
            if gs.started:
                # already started: same seq + same payload → idempotent
                # replay; a different payload is a 409.
                if seq in state.responses:
                    stored = state.stored_payloads.get(seq)
                    if stored is not None and _payload_of(ev) != stored:
                        raise ApiError(409, "PAYLOAD_MISMATCH")
                    return state.responses[seq]
                raise ApiError(409, "PAYLOAD_MISMATCH")
            return gs.handle_session_start(ev)

        # Any other event for an unstarted session is unknown.
        if not gs.started:
            raise unknown_session()

        # Type-specific validation BEFORE the ordering gates: an invalid
        # event changes no state and does not take its seq's turn (§8.4),
        # so it must not consume a gap-skip or advance the ordering.
        validate_event(ev, account_ids=frozenset(state.accounts))

        # Duplicate seq: replay stored response (idempotency).
        if seq in state.responses:
            stored_payload = state.stored_payloads.get(seq)
            if stored_payload is not None and _payload_of(ev) != stored_payload:
                raise ApiError(409, "PAYLOAD_MISMATCH")
            return state.responses[seq]

        # Ordering: an event that arrives after the night has already
        # moved past its seq (applied OR given up on) is stale (§8.4).
        if seq < state.next_expected_seq or seq < gs.highest_applied:
            raise stale_seq()

        # Pending duplicate ownership: first payload to claim a pending
        # seq owns it. Identical payload → this caller waits and shares
        # the owner's result; conflicting payload → 409. The owner's
        # buffered event is never replaced.
        if seq in gs.waiting:
            owner = gs.waiting[seq]
            if _payload_of(ev) != _payload_of(owner):
                raise ApiError(409, "PAYLOAD_MISMATCH")
            # identical: wait for the owner's application, then replay
            return self._await_pending(gs, ev)

        # Gap: park and wait up to gap_timeout_ms for the missing seq.
        if seq > state.next_expected_seq:
            return self._handle_gap(gs, ev)

        # Our turn: apply, then wake every parked waiter. gs.cond shares
        # gs.lock, which we already hold — notify without re-acquiring.
        response = gs.apply(ev)
        state.next_expected_seq = seq + 1
        gs.cond.notify_all()
        return response

    def _await_pending(self, gs: "_GuardedSession", ev: dict) -> dict:
        """An identical duplicate of a PENDING (parked) event: wait for the
        owner's application and share its stored response. The owner's
        application notifies gs.cond; the gap logic below the owner also
        applies parked events in seq order. Timeout = gap_timeout_ms: after
        that the owner was applied or the hole given up; if the response is
        somehow still missing, fall through to normal processing."""
        state = gs.state
        seq = ev["seq"]
        deadline = time.monotonic() + max(0, state.gap_timeout_ms) / 1000.0
        while seq not in state.responses and time.monotonic() < deadline:
            gs.cond.wait(max(0.001, deadline - time.monotonic()))
        if seq in state.responses:
            return state.responses[seq]
        # Owner not applied within the gap window: process normally
        # (identical payload, so it is safe to take over the turn).
        return self._process_after_pending_wait(gs, ev)

    def _process_after_pending_wait(self, gs: "_GuardedSession",
                                     ev: dict) -> dict:
        seq = ev["seq"]
        state = gs.state
        if seq < state.next_expected_seq or seq < gs.highest_applied:
            raise stale_seq()
        if seq > state.next_expected_seq:
            return self._handle_gap(gs, ev)
        response = gs.apply(ev)
        state.next_expected_seq = seq + 1
        gs.cond.notify_all()
        return response

    def _handle_gap(self, gs: "_GuardedSession", ev: dict) -> dict:
        """A hole exists at next_expected_seq; ev (a later seq) is parked.

        Called under gs.lock; gs.cond shares that lock, so cond.wait
        RELEASES the lock while we wait (§6.2: a wave is staggered up to
        100 ms; the missing event's own request must be able to enter and
        take its turn). We wake whenever the ordering advances, until our
        turn comes — or the gap timeout gives up on the hole and every
        parked event applies in seq order.
        """
        state = gs.state
        gap_s = max(0, state.gap_timeout_ms) / 1000.0
        gs.waiting[ev["seq"]] = ev
        deadline = time.monotonic() + gap_s
        while True:
            while (state.next_expected_seq < ev["seq"]
                   and time.monotonic() < deadline):
                gs.cond.wait(max(0.001, deadline - time.monotonic()))
            missing = state.next_expected_seq
            if missing == ev["seq"]:
                # Our turn (the hole was filled or skipped below us).
                ready = gs.waiting.pop(missing, None)
                if ready is None:
                    # Someone else applied it for us.
                    return state.responses[ev["seq"]]
                gs.apply(ready)
                state.next_expected_seq = missing + 1
                gs.cond.notify_all()
                return state.responses[ev["seq"]]
            if missing > ev["seq"]:
                # Another waiter applied us; our response is stored.
                if ev["seq"] in state.responses:
                    return state.responses[ev["seq"]]
                raise stale_seq()
            # missing < ev['seq'] and the deadline has passed: give up on
            # the hole, apply every parked event whose turn has come.
            state.skipped_up_to = max(state.skipped_up_to, missing)
            state.next_expected_seq = missing + 1
            gs.cond.notify_all()
            while state.next_expected_seq <= ev["seq"]:
                cur = state.next_expected_seq
                ready = gs.waiting.pop(cur, None)
                if ready is not None:
                    gs.apply(ready)
                state.next_expected_seq = cur + 1
                if cur == ev["seq"]:
                    gs.cond.notify_all()
                    return state.responses[ev["seq"]]
            gs.cond.notify_all()
            return state.responses[ev["seq"]]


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
        # cond shares gs.lock: cond.wait() releases the session lock while
        # a gap-waiter sleeps, letting the missing event's own submit run.
        self.cond = threading.Condition(self.lock)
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
        # Type-specific validation already ran in _process (pre-gate).
        from .pipeline import process_event
        response = process_event(ev, self.state)
        self.highest_applied = max(self.highest_applied, ev["seq"])
        return response
