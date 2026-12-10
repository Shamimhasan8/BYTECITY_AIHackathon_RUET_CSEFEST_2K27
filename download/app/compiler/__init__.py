"""Ruleset compilation: English text -> exact rules (Rule Language §1).

Strategy per rule text (results cached by text):
  1. if an LLM is configured: LLM translation (app/compiler/llm.py), validated against the schema;
  2. otherwise, or if the LLM fails/times out: deterministic parser (app/compiler/parser.py).
COMPILER_MODE env: auto (default: LLM first if configured) | parser (parser only) | llm.
A rule that neither can compile is dropped (never matches) and the rest of the ruleset still
loads; only if every enabled rule fails do we answer 422 COMPILATION_FAILED.
"""
import asyncio
import logging
import os

from ..keywords import DECISIONS, KNOWN_FACTS, OPS, REASONS
from . import llm
from .parser import ParseError, parse_rule

log = logging.getLogger("nightwatch.compiler")
_CACHE: dict[str, dict] = {}
_INFLIGHT: dict[str, "asyncio.Future"] = {}
_CACHE_MAX = 5000
_LLM_SEM = None
_LLM_CALLS = 0
_LLM_MAX_CALLS = int(os.environ.get("LLM_MAX_CALLS", "3000"))  # hard cap on paid calls per process


class CompileError(Exception):
    pass


ALIASES = {"f.out_count_60m": "f.out_cnt_60m", "f.failed_logins_25m": "f.failed_25m",
           "f.out_sum_30m_including_current": "f.out_sum_30m_inc"}


def _check_cond(c, depth=0):
    if depth > 8 or not isinstance(c, dict):
        raise CompileError("bad condition")
    if "all" in c or "any" in c:
        kids = c.get("all", c.get("any"))
        if not isinstance(kids, list):
            raise CompileError("bad group")
        return {("all" if "all" in c else "any"): [_check_cond(k, depth + 1) for k in kids]}
    if "not" in c:
        return {"not": _check_cond(c["not"], depth + 1)}
    if not isinstance(c.get("fact"), str) or c.get("op") not in OPS:
        raise CompileError(f"bad leaf {c}")
    return {"fact": ALIASES.get(c["fact"], c["fact"]), "op": c["op"], "value": c.get("value")}


def normalize(r):
    if not isinstance(r, dict) or "when" not in r or "then" not in r:
        raise CompileError("bad rule shape")
    t = r["then"]
    if t.get("decision") not in DECISIONS or t.get("reason", "NONE") not in REASONS:
        raise CompileError("bad outcome")
    if not isinstance(r.get("stop"), bool):
        raise CompileError("stop not said")
    freeze = bool(t.get("freeze")) and t["decision"] == "DECLINE"
    return {"when": _check_cond(r["when"]),
            "then": {"decision": t["decision"], "reason": t.get("reason", "NONE"), "freeze": freeze},
            "stop": r["stop"]}


def _facts(c):
    if "all" in c or "any" in c:
        return [f for k in c.get("all", c.get("any")) for f in _facts(k)]
    if "not" in c:
        return _facts(c["not"])
    return [c["fact"]]


def _all_known(rule):
    return all(f in KNOWN_FACTS or f.startswith("event.") for f in _facts(rule["when"]))


async def compile_text(text):
    if text in _CACHE:
        return _CACHE[text]
    if text in _INFLIGHT:  # identical text already compiling (e.g. many nights starting at once)
        return await asyncio.shield(_INFLIGHT[text])
    fut = asyncio.get_running_loop().create_future()
    _INFLIGHT[text] = fut
    try:
        result = await _compile_uncached(text)
        fut.set_result(result)
        return result
    except BaseException as e:
        fut.set_exception(e if isinstance(e, Exception) else CompileError("cancelled"))
        fut.exception()  # mark retrieved
        raise
    finally:
        _INFLIGHT.pop(text, None)


async def _llm_translate(text, deadline, draft=None):
    """One LLM call. `deadline` is an absolute loop time: waiting for a semaphore slot counts
    against it too, so a large ruleset can never push a request past the 8 s limit."""
    global _LLM_SEM, _LLM_CALLS
    if _LLM_CALLS >= _LLM_MAX_CALLS:
        raise RuntimeError("LLM call budget exhausted")
    if _LLM_SEM is None:
        _LLM_SEM = asyncio.Semaphore(8)
    loop = asyncio.get_running_loop()
    await asyncio.wait_for(_LLM_SEM.acquire(), timeout=max(0.0, deadline - loop.time() - 1.0))
    try:
        left = deadline - loop.time()
        if left < 1.0:
            raise TimeoutError("compile budget used up waiting for an LLM slot")
        _LLM_CALLS += 1
        return await asyncio.wait_for(llm.translate(text, draft), timeout=left)
    finally:
        _LLM_SEM.release()


async def _compile_uncached(text):
    mode = os.environ.get("COMPILER_MODE", "auto")
    result, err = None, None
    try:
        draft = normalize(parse_rule(text))
    except (ParseError, CompileError) as e:
        draft, err = None, e
    if mode != "parser" and llm.enabled():
        deadline = asyncio.get_running_loop().time() + float(os.environ.get("COMPILE_BUDGET_S", "5.0"))
        for attempt in range(2):
            left = deadline - asyncio.get_running_loop().time()
            if left < 1.0:
                break
            try:
                result = normalize(await _llm_translate(text, deadline, draft))
                if draft is not None and _all_known(draft) and not _all_known(result):
                    # the LLM invented a keyword the parser did not need: trust the parser
                    log.warning("LLM used unknown fact(s) %s; keeping parser draft", _facts(result["when"]))
                    result = draft
                break
            except Exception as e:  # noqa: BLE001
                err = e
                log.warning("LLM translate failed (attempt %d): %r", attempt + 1, e)
    if result is None:
        result = draft
    if result is None:
        raise CompileError(f"cannot compile: {err!r}")
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[text] = result
    log.info("compiled %r -> %s", text[:80], result)
    return result


async def _safe(text):
    try:
        return await compile_text(text)
    except CompileError as e:
        log.error("rule dropped: %s :: %r", str(e)[:200], text[:200])
        return None


async def compile_ruleset(rs):
    """Atomic ruleset activation (§1.8 / §8.4 audit): if ANY enabled rule
    genuinely fails to compile, the WHOLE ruleset fails — the caller
    answers 422 COMPILATION_FAILED; no partially-activated ruleset.
    Disabled rules never affect activation (they are not bank policy).

    Note: undefined FACTS are not compile failures — normalize() keeps
    any syntactically valid fact name; unknown facts simply never match
    (missing), per Rule Language §1.6 item 5."""
    rules = sorted(rs.get("rules", []), key=lambda r: (r["priority"], r["id"]))
    enabled = [r for r in rules if r.get("enabled")]
    results = await asyncio.gather(*(compile_text(r["text"]) for r in enabled),
                                   return_exceptions=True)
    for r, res in zip(enabled, results):
        if isinstance(res, BaseException):
            if not isinstance(res, CompileError):
                log.error("unexpected compile error: %r :: %r", res, r["text"][:120])
            raise CompileError(f"rule {r.get('id')} failed: {res!r}")
    compiled = [dict(c, id=r["id"], enabled=True)
                for r, c in zip(enabled, results)]
    return {"version": rs.get("version"), "default": rs.get("default"), "compiled": compiled}
