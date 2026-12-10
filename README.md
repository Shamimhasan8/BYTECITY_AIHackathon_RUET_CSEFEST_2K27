# Night Watch — BYTE CITY AI Hackathon, RUET CSE Fest 2K27 (Mission 01)

Deterministic banking **policy enforcement engine**: the grader streams
simulated banking nights; fraud rules arrive as **plain English** (and can
change mid-night); events arrive **out of order, duplicated, or get
dropped**. We must answer every event with the one correct response within
eight seconds. AI-style interpretation happens only at rule compilation;
money movement is 100% deterministic software.

**Production deployment (Railway):**
https://bytecityaihackathonruetcsefest2k27-production.up.railway.app

- `GET /health` -> `{"status":"ok"}`
- `POST /decide` -> the graded endpoint
- Healthcheck `/health`, one worker, one replica, sleeping disabled
- Commit deployed: see `docs/FINAL_RELEASE_REPORT.md`

## Architecture (final: the `app/` implementation)

| Stage | Component |
|---|---|
| HTTP | FastAPI `app/main.py` (strict JSON validation, honest 504/500/422 errors) |
| Ordering | `app/session.py` - asyncio coordinator: per-session locks, futures for pending events, monotonic gap timers (1500 ms), first-payload duplicate ownership (409 on conflict), STALE_SEQ, TTL janitor |
| Compilation | `app/compiler/` - deterministic English->AST parser (`parser.py`) + **optional** bounded LLM translation (`llm.py`, off unless configured) |
| Facts | `app/engine.py` + `app/keywords.py` - 49 historical features, 8 built-in facts, strict keyword table; undefined facts read as missing |
| Money | integer ledger inside `session.py`: credit/debit/hold-reserve/freeze, analyst verdicts, confirmed-fraud payee knowledge |

Pipeline per money event (official section 10.2): money-in credit ->
frozen sender DECLINE -> insufficient funds DECLINE -> **pure** rule
evaluation -> hourly HOLD capacity -> FREEZE only on final DECLINE -> apply
effects, store response (idempotent replay by seq).

## Verification (all measured, no claims about hidden tests)

| Gate | Result |
|---|---|
| Official parser examples | 7/7 |
| Held-out rule texts (4 independent rounds) | 184/184 |
| Official Night 0 (local, in-process AND real HTTP server) | 7/7 |
| Differential oracle (independent reference implementation) | 49 nights, 2666 events, **0 mismatching nights** |
| Cross-verification against the second team implementation independently defined 93-keyword ASTs | 93/93 |
| Quoted-literal regressions (decision/reason/freeze/stop/wording) | 8/8 |
| P0 regression suite (atomic 422, idempotent failure replay, ruleset retention, gap budget under 8 s) | 12/12 |
| Mock LLM integration incl. slow-LLM deadline behavior | PASS |

## Run locally

```bash
pip install -r requirements.txt          # pinned: fastapi 0.166, uvicorn 0.54, httpx 0.29
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

## Test

```bash
COMPILER_MODE=parser bash tests/run_all.sh             # every suite above
python tests/replay.py --url http://127.0.0.1:8000    # Night 0 vs a live server
```

Public HTTPS replay (fixture = organizer JSON):

```bash
python tests/replay.py --url https://bytecityaihackathonruetcsefest2k27-production.up.railway.app
```

## Deployment requirements

- **One** uvicorn worker, **one** replica (state is in-memory), no
  serverless sleeping, `/health` healthcheck, service kept up through the
  judging window (problem statement: Dec 12 22:00 Dhaka; the rulebook may
  extend to Dec 14 22:00 - follow the longer requirement).
- Dockerfile uses `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
  --workers 1`; ensure no Railway start-command override.

## Runtime compiler configuration

`COMPILER_MODE=parser` in production (deterministic). The optional LLM
path (`COMPILER_MODE=auto` + `LLM_PROVIDER/LLM_API_KEY`) is tested with
mocks only; it was **not** enabled for the submission because no real
provider was measured to beat the parser. Never send customer data to
external inference unnecessarily.

## Multi-rule aggregation (documented assumption)

The spec does not fully specify conflicting matched-decision aggregation.
This implementation: rules evaluate in `(priority, id)` order; matched
rules contribute reasons and IDs in evaluation order; the
highest-priority (first in evaluation order) matching rule decides the
decision. Isolated in `run_rules` (`app/engine.py`), documented in
`docs/ASSUMPTIONS.md`.

## Known limitations

- Runtime LLM translation exists but is mock-verified only; the
  submitted build runs the deterministic parser.
- Multi-rule conflicting-decision aggregation is a documented provisional
  reading (above).
- `night_watch/` is retained as the reference/rollback implementation of
  the earlier sprint; it is not deployed.

## Contributor attribution & AI-tool disclosure

- The `app/` implementation and its 184 held-out texts + differential
  oracle were authored by a registered teammate during the competition.
- The earlier `night_watch/` implementation, its 93-keyword coverage
  inventory, and this final integration (quoted-literal fix, atomic
  compilation, truthful errors, parser recognition repairs,
  cross-verification suite, release engineering) were produced with AI
  agent assistance (z.ai agent mode + ChatGPT independent review), under
  human direction and verification.
