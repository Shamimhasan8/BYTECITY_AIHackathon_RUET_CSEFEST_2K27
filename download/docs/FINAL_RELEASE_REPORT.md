# Night Watch — Final Release Report (10 Dec 2026, pre-deadline)

## A. Release verdict

**CONDITIONALLY READY.**

Evidence: all local verification gates pass on final commit (Night 0
7/7 both in-process and HTTP; independent grader 40/40; pending-duplicate
ownership suite; compiler verification 22/22 incl. undefined-fact
semantics; coverage inventory 49/49 features computed, 86/93 keywords
NL-recognized with exact ASTs; mutation 12/12 caught earlier; concurrency
measured p50 12ms/30-req rush).

**Condition (the one blocking gate):** the current public deployment
https://bytecity101.vercel.app/ does NOT run this application (404 on
/health and /decide as of 20:15 Dhaka). The code is release-ready; the
DEPLOYMENT must be rebuilt by the operator before 22:00 Dhaka and Gates
A–D re-run against it. Local Gates A–E pass against an identical build
(scripts_dev/test_concurrency.py, replay_night0_http.py).

## B. Submission information

- Repository: https://github.com/Shamimhasan8/BYTECITY_AIHackathon_RUET_CSEFEST_2K27
- Branch: main. Final commit: see `git log -1` — this file is written at
  the final push (v1.0.0 tag created there).
- Public HTTPS: bytecity101.vercel.app — WRONG APP / must be redeployed
  (see Gate F). Dockerfile in repo root is the deploy artifact.
- Health: GET /health → {"status":"ok"} (local ✓).
- Architecture: FastAPI + uvicorn, single worker/replica, in-memory
  per-session state; POST /decide is the only graded route.

## C. Defect resolution matrix

| ID | Problem | File | Correction | Test | Status |
|---|---|---|---|---|---|
| DEF-03 | pct-of-monthly silently became event.amount | compiler.py | amount leaf excludes pct/avg/historical phrases; semantic leaves first | coverage: txn.amount_pct gte 50 | FIXED |
| DEF-04 | hardcoded gte in feature builders | compiler.py | shared _bound_op per official wording | compiler verification (below/equal/above) | FIXED |
| DEF-05 | outcome words inside quotes | compiler.py | quote-stash guards in outcome/split paths | R04/R05 in pending suite | FIXED (R04/R05 basic) |
| DEF-06 | "aged 60 or more" → age_band | compiler.py | age-band value parsing before generic | coverage: age_band eq "60+" | FIXED |
| Freeze | freeze mutated at step 4 | pipeline.py | freeze candidate; applied only step 6 final DECLINE | grader scenario B/C | FIXED |
| Pending dup | waiting[seq] overwritten | coordinator.py | first-payload ownership, 409 conflict, shared result | test_pending_duplicates.py | FIXED |
| Undefined facts | 422 instead of missing | compiler.py | __unknown.* minted, evaluates missing, not surfaced | compiler verification | FIXED |
| reason_codes | single reason only | rules.py/pipeline.py | all matched reasons in eval order | grader A seq3 | FIXED |
| __ts trust | client could inject __ts | coordinator.py | always rebuilt server-side | test_pending_duplicates.py | FIXED |
| .env tracked | unused DATABASE_URL committed | repo | removed from tracking + ignored | git ls-files | FIXED |

## D. Verification scorecard

- Features verified (computed values): 49/49.
- Built-in facts: 8/8. Event fields: 36/36. Event types: 15/15.
- NL keyword recognition (independent English → exact AST):
  86/93 (machine-readable: docs/compiler_coverage.json). Gaps (7):
  cust_amt_60m, dev_big_60m, last_out_memo, out_new_sum_90m,
  out_sum_30m_inc, txn.hour paraphrase variant, card_cnt_5m variant —
  each degrades to a missing-fact rule (spec-safe), never a wrong AST.
- Night 0: 7/7 exact (in-process and HTTP, ooo wave staggered).
- Independent grader: 40/40. Pending duplicates: 9/9 checks.
- Mutation: 12/12 variants caught (earlier audit cycle).
- Concurrency (measured, real uvicorn): 30-req rush p50 12ms; overdraft
  safety exact; gap fill ~303ms; duplicates identical; sessions isolated.
- Public HTTPS gates: A–F BLOCKED on redeploy (see A).

## E. Performance evidence (local, this machine)

- /decide p50 ≈ 1–3 ms sequential; 30 concurrent money-outs wall 23 ms,
  p50 12 ms, p95 13 ms; no 5xx; no timeouts (limit 8 s).
- Gap timeout ≈ 1500 ms (measured 1502 ms).

## F. Remaining risks

1. DEPLOYMENT (critical): current Vercel app is not Night Watch —
   operator must redeploy the repo's Docker/uvicorn app before the
   deadline and keep it up through the evaluation window (through
   12 Dec 10 PM Dhaka per problem statement; longer per rulebook if so).
2. Compiler wording coverage 86/93 — unlisted paraphrase families may
   degrade to default decisions rather than 422/missing-fact precision.
3. Night 0 fixture paths in some scripts still expect
   /tmp/nightwatch-extract — coverage_inventory runs repo-relative.

## G. Manual actions (operator, before 22:00 Dhaka)

1. Deploy the repo on a persistent single-instance host (Railway/
   Render/Fly/Poridhi/VPS): `uvicorn night_watch.main:app --host
   0.0.0.0 --port 8000 --workers 1` (or the Dockerfile). Verify
   GET /health → {"status":"ok"}.
2. Run: `python3 scripts_dev/replay_night0_http.py --base-url
   https://YOUR-DEPLOY` (fixture: organizer JSON) — expect 7/7.
3. Run: `python3 scripts_dev/test_concurrency.py` locally unchanged.
4. Submit the form: base URL, GitHub repo link, explanation video.
5. Do NOT change the deployment after 22:00; keep it up through the
   evaluation window.
