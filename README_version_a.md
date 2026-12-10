# Night Watch — real-time fraud rule engine

Byte City AI Hackathon · RUET CSE Fest 2K27 · Mission 01 (online preliminary).

One HTTP service that receives a simulated banking night event by event, puts the events back in
order, keeps every balance right, turns the risk desk's **spoken English rules** into exact rules,
and answers every event synchronously.

| Endpoint | Purpose |
|---|---|
| `GET /health` | `{"status":"ok"}` |
| `POST /decide` | one event in, one decision out (Problem Statement §7–8) |

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then put your LLM key in it (optional, see below)
uvicorn app.main:app --port 8000 --workers 1
```

Run the tests (no server or key needed):

```bash
bash tests/run_all.sh            # everything below in one go (exit code 0 = all good)
python tests/test_parser.py      # rule-text parser vs the official compilations (§1.7)
python tests/test_heldout.py     # 184 independently written desk-style rule texts (four rounds)
python tests/test_mechanics.py   # ordering, gaps, duplicates, validation, ledger, holds, freeze, verdicts, features, hardening
python tests/test_llm_mock.py    # LLM wiring against a mocked API
python tests/oracle/run.py 1 100 # differential test vs an oracle written from the spec only
python tests/replay.py           # replays Night 0 exactly like the grader (in-process)
python tests/replay.py --url https://<your-deployment>   # same, against the deployed service
```

## Deploy

**Run exactly one process with one worker.** All of a night's state lives in memory, so a second
worker or replica would split a night in two. The service must stay up for the whole 48-hour
evaluation window, so pick an always-on instance. A free tier that sleeps when idle will time out
on requests (8 s limit). Any of these work:

* **Docker** (any VPS, Fly.io, Railway, Koyeb...): `docker build -t night-watch . && docker run -p 8000:8000 --env-file .env night-watch`
* **Render**: `render.yaml` is included. Set `LLM_API_KEY` in the dashboard and use an always-on plan.
* **Heroku-style**: the `Procfile` is included.

Then run `python tests/replay.py --url https://<base-url>` against the live URL.

## How it works

```
POST /decide
  └─ validate (400 MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT)
  └─ Session.submit         app/session.py
       duplicate?  → replay the stored answer (409 PAYLOAD_MISMATCH if the payload differs)
       behind us?  → 409 STALE_SEQ
       otherwise   → park it until its turn; a missing seq is given up after gap_timeout_ms
  └─ Session.process (strict seq order, one at a time per night)
       SESSION_START / RULES_UPDATE → compile ruleset (app/compiler) → ACK (422 if nothing compiles)
       money in   → credit, APPROVE
       money out  → frozen? → funds? → rules (app/engine.py) → hold capacity → freeze → apply & store
       verdict    → release / capture an open hold, mark payee as confirmed fraud
```

* **Ordering.** Each night has a `next_seq` cursor. Early events wait on a future. If a seq is
  missing, the events behind it wait at most `gap_timeout_ms` (measured from when the first of
  them arrived). Then the missing seq is given up, and a late copy of it gets `409 STALE_SEQ`.
* **Idempotency.** Every answer, including 422s, is stored by seq. Duplicates get the identical
  answer back. A duplicate is compared on its payload without `received_at`, which is network
  metadata.
* **Ledger.** Available balance = opening balance − approved debits − open holds + credits.
  INTERNAL transfers credit the receiving account right away when approved, or later on a LEGIT
  verdict when held. Hold capacity is counted per Dhaka-clock hour of the event's `ts`.
* **Rule engine.** Rules run by `(priority, id)`. Leaves use strict JSON typing (a boolean is never
  a number). A missing fact makes every operator false except `is_missing`. `contains_any` compares
  after NFC normalization and lower-casing. A `stop` rule ends evaluation only when it matches.
* **Features.** All features in the keyword table are described as data in `app/keywords.py` and
  computed over the full night history. That history includes events from before the
  `RULES_UPDATE` that first reads a feature. `facts` reports every built-in fact and feature that an
  enabled rule reads, and never `event.*`.
* **Several matched rules (our assumption, because the spec does not say).** The most severe
  decision wins (DECLINE > HOLD > APPROVE). `reason_codes` holds the distinct non-NONE reasons of
  the matched rules in evaluation order, or `["NONE"]` if there are none. This is one function:
  `combine()` in `app/engine.py`.

### Translating the spoken rules (the AI part)

`app/compiler/` turns each rule text into the exact rule language. Results are cached per text.

1. **LLM translation** (`llm.py` + `prompt.py`), used when a key is configured. The prompt holds
   the full keyword table, the desk's speaking conventions (§1.7) and the official Night 0 examples.
   It runs at temperature 0 and must return JSON. The output is checked against the rule-language
   schema. It supports Anthropic and any OpenAI-compatible API (OpenAI, Gemini, Groq, OpenRouter).
   The whole compile has a 5.0 s budget (including any wait for an LLM slot), which keeps it inside the grader's 8 s limit.
2. **Deterministic parser** (`parser.py`), used as the fallback and when no key is set. It is built
   on the published conventions: exact digits, fixed boundary words, quoted values, explicit
   grouping words and fixed outcome words.
3. If one rule cannot be compiled, it is dropped and the rest of the ruleset still loads. Only if
   no rule compiles does the service answer `422 COMPILATION_FAILED`.

| env | default | meaning |
|---|---|---|
| `LLM_PROVIDER` | auto | `anthropic` or `openai` (OpenAI-compatible) |
| `LLM_API_KEY` | – | key (or `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`) |
| `LLM_MODEL` | `claude-sonnet-5-5` / `gpt-4o` | model |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | for OpenAI-compatible providers |
| `COMPILER_MODE` | `auto` | `auto` (parser draft, LLM verifies), `parser` (no AI), `llm` |
| `COMPILE_BUDGET_S` | `5.0` | time budget per rule compile (keeps every request under 8 s) |
| `LLM_MAX_CALLS` | `3000` | hard cap on paid LLM calls per process (cost safety) |
| `MULTI_MATCH` | `severity` | how several matched rules combine: `severity` or `first` (see docs/REVIEW.md) |

## Security and robustness

The review is in `docs/REVIEW.md`.

* Input limits:
  * bodies over 1 MB get 413;
  * `seq` is at most 10 000 000;
  * at most 200 rules of at most 5000 characters each;
  * at most 5000 nights are kept in memory, evicting the least recently used.
* Every error is a JSON body; there is never a plain-text 500.
* LLM calls are limited to 8 at a time, have a per-process budget, and share one call when the same rule text is compiling at the same moment.
* The API key comes only from the environment and is never logged. `.env*` is gitignored.
* There are no debug or inspection endpoints, and the docs/OpenAPI pages are disabled.
* The container runs as a non-root user with a healthcheck, and dependencies are pinned.
* **Before you push:** run `git status` and make sure no `.env` or key file is staged. Set a spend limit on the LLM provider account.

## Tech stack

Python 3.12 · FastAPI · Uvicorn · httpx · in-memory state (one asyncio event loop) · optional LLM
API for rule translation.

## AI tools used

* **Claude Code (Anthropic)**, an AI coding assistant, helped write the code, tests and this README
  during the contest window. Every team member has reviewed the code and can explain it.
* **LLM at runtime** (optional): Anthropic Claude or any OpenAI-compatible model translates the
  rule texts, as configured above.

## Credits

* Open-source libraries: FastAPI, Uvicorn, httpx (and their dependencies).
* `tests/fixtures/Night_Watch_Night_0.json` is the organisers' practice night, used only for testing.
