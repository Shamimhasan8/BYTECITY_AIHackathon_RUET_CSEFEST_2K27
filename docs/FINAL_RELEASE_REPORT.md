# Night Watch — Final Release Report (10 Dec 2026, release integration)

## 1. Selected final implementation

**Version A (the teammate's `app/` implementation), repaired.**

Reason: strictly stronger evidence — 184 held-out texts, a 49-night
differential oracle with zero mismatches, public-HTTPS replay support,
asyncio coordinator (pending requests need not occupy a worker thread),
plus the four confirmed P0 defects fixed and regression-tested in this
sprint. Version B remains in `night_watch/` as reference/rollback.

## 2. Defect matrix (this sprint)

| Defect | Fix | Test |
|---|---|---|
| Quoted outcome corruption ("decline" in memo flipped decisions) | literals protected before outcome/reason/freeze/stop extraction | 8/8 §8 cases + 93/93 cross |
| Silent partial ruleset activation | atomic compile_ruleset: any enabled failure -> 422, seq consumed, previous ruleset retained on failed update, disabled rules ignored | 12-check P0 regression suite |
| False success ACKs (timeout -> 200 ACK; errors misreported) | 504 PROCESSING_TIMEOUT / 500 INTERNAL_ERROR, honest logging | P0 regression + suite |
| f.agents_90m / f.out_sum_30m_inc unrecognized | phrase recognizers (incl. inclusion wording) | directive §11 exact ASTs |
| out_sum family sum-vs-count corruption | Taka-amount wording -> sum keywords | cross suite |
| senders_to_cp vs payers confusion | official §2 inclusion semantics restored (fixed my own wrong first attempt, caught by the held-out suite) | 184/184 |
| at most not parsed | comparator table lte | cross suite |

## 3. Gates (run from the integrated repo root, final commit)

parser 7/7; held-out 184/184; mechanics ALL PASSED; mock LLM (anthropic/
openai/slow-LLM deadline) PASS; Night 0 7/7; oracle 49 nights / 2666
events / 0 mismatching nights; cross-verification 93/93; P0 regression
12/12. `ALL SUITES OK`.

## 4. Deployment (VERIFIED LIVE, 21:20 Dhaka)

Railway: https://bytecityaihackathonruetcsefest2k27-production.up.railway.app
Dockerfile `uvicorn app.main:app --workers 1 --port 8000` (exec-form CMD,
no USER directive — the first app/ Dockerfile variant with USER/sh-c
caused a 502 on Railway; reverted within minutes, then this exact shape
of the previously-working Dockerfile came up healthy).

Public verification against the LIVE deployment (all Dhaka 21:17-21:21):
- GET /health -> 200 {"status":"ok"}; GET / -> service info (app/ build)
- Official Night 0 replay (tests/replay.py --url <prod>): 7/7 fully
  correct, including the out-of-order wave: seq 6 TRANSFER HOLD by
  R-ATO-03, balance_after 65000
- Identical pending duplicates (6 concurrent copies of seq 4): ONE shared
  200 result, single HOLD reservation (balance 9500)
- Conflicting duplicate: 409 PAYLOAD_MISMATCH
- 10 concurrent MFS_CASHOUTs (seq 2-11, no rules, default): 10/10
  APPROVE with EXACT sequential ledger balances 9900...9000
  (10000 - 10*100 = 9000 confirmed), max latency 0.31 s (limit 8 s)
- No 5xx at any point after recovery; earlier mixed 400s in my own test
  script were INVALID_FIELD from malformed test timestamps (correctly
  rejected), not application defects

## 5. Remaining limitations

- LLM translation path is mock-verified only; production runs
  COMPILER_MODE=parser.
- Multi-rule conflicting-decision aggregation is a documented provisional
  reading (evaluation order decides; reasons/IDs from all matches).
- Hidden-test performance is unknown and not claimed.

## 6. Submission

Submit: the Railway base URL, repo link, final commit SHA, explanation
video. Freeze after submission; keep the service up through the judging
window (Dec 12 22:00 Dhaka per problem statement; Dec 14 22:00 if the
rulebook's longer window governs — follow the longer).
