# Night Watch — Mission 01 (BYTE CITY AI Hackathon, RUET CSE Fest 2K27)

Deterministic financial event-processing engine with a natural-language
policy compiler: AI-grade rule interpretation, deterministic money.

## Run
```
pip install -r requirements.txt
uvicorn night_watch.main:app --host 0.0.0.0 --port 8000
# or: docker build -t night-watch . && docker run -p 8000:8000 night-watch
```
- `POST /decide` — one event per request (the graded endpoint)
- `GET /health` — {"status":"ok"}

## Layout
- `night_watch/schemas.py` — strict validation, all 15 event types (§7)
- `night_watch/rules.py` — compiled AST, operators, (priority,id) order (§1)
- `night_watch/features.py` — all 49 features of the keyword table (§2)
- `night_watch/facts.py` — 8 built-in facts + fact assembly
- `night_watch/compiler.py` — English → AST (§1.7), 422 on failure (§1.8)
- `night_watch/ledger.py` — balances, holds, capacity, fraud flags (§10)
- `night_watch/coordinator.py` — ordering, gap timeout, idempotency (§5,§6)
- `night_watch/pipeline.py` — the 7-step decision pipeline (§10.2)
- `night_watch/main.py` — FastAPI app, error contract (§8.4)
- `scripts_dev/` — full verification battery (see docs/TEST_REPORT.md)
- `docs/` — assumptions, test report

Single process, single worker: in-memory per-session state must not fork.
