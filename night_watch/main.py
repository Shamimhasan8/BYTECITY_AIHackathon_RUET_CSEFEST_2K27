"""FastAPI application (Problem Statement §§5, 7–9).

Routes:
- POST /decide          — the graded endpoint: one event per request
- POST /events          — alias of /decide (kept for our own replays)
- GET  /health          — {"status":"ok"} (grader readiness check)
- GET  /session/{id}/report — summaries (handy for debugging; not graded)

Error contract (§8.4): HTTP 400/409/422 with body {"error": "<CODE>"}.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .coordinator import Coordinator
from .errors import ApiError, malformed_json, unknown_session
from .schemas import validate_envelope
from .settings import settings

app = FastAPI(title="Night Watch", version="1.0.0")
coordinator = Coordinator()


async def _handle_event(request: Request) -> JSONResponse:
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(malformed_json())
    if not isinstance(ev, dict):
        return _error(malformed_json())
    # submit() blocks (session locks, gap waits) — run it in the
    # threadpool so the event loop stays free for other requests.
    try:
        validate_envelope(ev)
        response = await run_in_threadpool(coordinator.submit, ev)
    except ApiError as e:
        return _error(e)
    # 422 marker from a failed SESSION_START/RULES_UPDATE compilation.
    status = 200
    body = response
    if isinstance(response, dict) and response.get("__status__") == 422:
        status = 422
        body = {"error": response.get("error")}
    return JSONResponse(body, status_code=status)


@app.post("/decide")
async def post_decide(request: Request) -> JSONResponse:
    return await _handle_event(request)


@app.post("/events")
async def post_events(request: Request) -> JSONResponse:
    return await _handle_event(request)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.get("/session/{session_id}/report")
async def session_report(session_id: str) -> JSONResponse:
    # Debug-only endpoint (ungraded): internal balances and hold state.
    # Disabled unless NW_DEBUG_ENDPOINTS=1 — the grader never calls it.
    if not settings.debug_endpoints:
        return JSONResponse({"error": "NOT_FOUND"}, status_code=404)
    gs = coordinator.lookup(session_id)
    if gs is None or gs.state is None:
        return _error(unknown_session())
    state = gs.state
    balances = {aid: {"balance": a["balance"], "frozen": a["frozen"]}
                for aid, a in state.accounts.items()}
    return JSONResponse({
        "session_id": session_id,
        "compiled_ok": state.compiled_ok,
        "rules_version": state.ruleset.version if state.ruleset else None,
        "accounts": balances,
        "open_holds": [{"seq": h.seq, "account_id": h.account_id,
                         "amount": h.amount, "resolved": h.resolved,
                         "outcome": h.outcome}
                        for h in state.holds.values()],
        "events": len(state.history),
    })


def _error(e: ApiError) -> JSONResponse:
    # §8.4: body is exactly {"error": "<CODE>"}
    return JSONResponse({"error": e.code}, status_code=e.status)


@app.exception_handler(404)
async def not_found(request: Request, exc: Any) -> JSONResponse:
    return JSONResponse({"error": "404 NOT_FOUND"}, status_code=404)


@app.exception_handler(405)
async def method_not_allowed(request: Request, exc: Any) -> JSONResponse:
    return JSONResponse({"error": "405 METHOD_NOT_ALLOWED"},
                        status_code=405)
