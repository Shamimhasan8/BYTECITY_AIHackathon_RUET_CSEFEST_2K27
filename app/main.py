"""Night Watch: real-time rule engine API. GET /health, POST /decide."""
import asyncio
import json
import logging
import os
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .session import Session
from .validate import Invalid, validate_body, validate_envelope

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("nightwatch")

def _reject_constant(tok):
    # NaN / Infinity / -Infinity are not valid JSON (RFC 8259) -> MALFORMED_JSON
    raise ValueError(f"invalid JSON constant {tok}")


app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)
SESSIONS: dict[str, Session] = {}
SESSION_TTL_S = 6 * 3600
MAX_SESSIONS = 5000
MAX_BODY = 1_000_000


def reply(status, body):
    return JSONResponse(status_code=status, content=body)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/")
async def root():
    return {"service": "night-watch", "endpoints": ["GET /health", "POST /decide"]}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return reply(413, {"error": "PAYLOAD_TOO_LARGE"})
    try:
        ev = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return reply(400, {"error": "MALFORMED_JSON"})
    if not isinstance(ev, dict):
        return reply(400, {"error": "MALFORMED_JSON"})
    try:
        validate_envelope(ev)
        sid = ev["session_id"]
        sess = SESSIONS.get(sid)
        if ev["type"] == "SESSION_START":
            validate_body(ev, None)
            if sess is None:
                if len(SESSIONS) >= MAX_SESSIONS:  # evict the least recently used night
                    SESSIONS.pop(min(SESSIONS, key=lambda k: SESSIONS[k].touched), None)
                sess = Session(ev)
                SESSIONS[sid] = sess
        else:
            if sess is None:
                raise Invalid("UNKNOWN_SESSION")
            validate_body(ev, sess.accounts)
    except Invalid as e:
        return reply(400, {"error": e.code})
    try:
        status, body = await asyncio.wait_for(sess.submit(ev), timeout=7.5)
    except asyncio.TimeoutError:
        # NEVER report a false ACK: the event's processing did not
        # complete, so an honest 504 is the truthful answer (the official
        # limit is 8 s; we time out at 7.5 s to stay inside it).
        log.error("timeout session=%s seq=%s", ev.get("session_id"), ev.get("seq"))
        return reply(504, {"error": "PROCESSING_TIMEOUT"})
    except Exception:
        # unexpected processing failure: report honestly, never ACK
        log.exception("processing failed session=%s seq=%s",
                      ev.get("session_id"), ev.get("seq"))
        return reply(500, {"error": "INTERNAL_ERROR"})
    return reply(status, body)


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    log.exception("unhandled error")
    return reply(500, {"error": "INTERNAL_ERROR"})


async def _janitor():
    while True:
        await asyncio.sleep(600)
        now = time.monotonic()
        for sid in [s for s, v in SESSIONS.items() if now - v.touched > SESSION_TTL_S]:
            SESSIONS.pop(sid, None)


@app.on_event("startup")
async def _start():
    asyncio.ensure_future(_janitor())
