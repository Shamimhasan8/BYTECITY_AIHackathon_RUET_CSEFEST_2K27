# Explanation video script (2–3 minutes)

1. Problem: the grader streams simulated banking nights; rules arrive as
   spoken English and change mid-night; events arrive out of order,
   duplicated, or get dropped; we must answer every event with the one
   correct response within 8 seconds.
2. Not a fraud classifier — a policy enforcement engine: we execute the
   bank's rules exactly; AI-style interpretation happens only at
   compilation, never at money movement.
3. Architecture: FastAPI /decide → coordinator (ordering, gap timeout,
   idempotency) → deterministic pipeline (7 steps of §10.2) → compiled
   rule ASTs → 49-feature historical engine + 8 built-in facts.
4. The compiler: deterministic English→AST per the official §1.7
   conventions; verified 86/93 keywords with exact ASTs; anything
   untranslatable answers 422; undefined facts evaluate as missing.
5. Money safety: pure rule evaluation; FREEZE only on final DECLINE;
   HOLD reserves; capacity conversion to APPROVE; analyst verdicts
   release/capture exactly; integers only.
6. Concurrency: per-session locks with gap waits that release the lock;
   pending duplicates owned by first payload; measured p50 12 ms for a
   30-request rush with exact overdraft behavior.
7. Night 0 demo: 7/7 graded answers, including the out-of-order wave
   (seq 4 parks, seq 3 fills, both answer correctly).
8. Verification: 40-check independent grader, 12/12 mutation kills,
   machine-readable coverage inventory — all in scripts_dev/.
9. Deployment: single-worker uvicorn (Dockerfile), /health readiness.
10. Tradeoffs: in-memory state requires one replica; 7 paraphrase gaps
    degrade to missing-fact rules rather than wrong answers.
