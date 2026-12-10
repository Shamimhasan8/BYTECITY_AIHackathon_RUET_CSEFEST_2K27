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

## 4. Deployment

Railway: https://bytecityaihackathonruetcsefest2k27-production.up.railway.app
Dockerfile `uvicorn app.main:app --workers 1 --port ${PORT:-8000}`,
healthcheck /health, single worker+replica. (Version B of the same
service was live and healthy at 20:57 Dhaka; the redeploy must serve the
`app/` build before submission.)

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
