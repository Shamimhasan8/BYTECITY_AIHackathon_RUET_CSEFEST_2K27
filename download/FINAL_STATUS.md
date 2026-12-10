# Night Watch — Final Status (10 Dec 2026)

Target repo: https://github.com/Shamimhasan8/BYTECITY_AIHackathon_RUET_CSEFEST_2K27
Final commit: 064a813 (pushed)

## Completion report (per the directive's 11 points)

1. **Official requirement coverage**: complete keyword inventory —
   49/49 features, 8/8 built-in facts, 36/36 event-field keywords,
   15/15 event types, 9 comparison operators (+ is_missing), 3 boolean
   forms — all implemented and verified against the official definitions
   (scripts_dev/coverage_inventory.py).
2. **Concrete feature coverage: 49/49**.
3. **Built-in fact coverage: 8/8**.
4. **Night 0 results: 7/7 graded answers exact** — both in-process and
   through POST /decide, including the ooo wave (seq 4 before 3, gap
   timeout, threaded 100 ms stagger per §6.2).
5. **Independent scenario tests**: 12 scenarios / 40 checks, expected
   answers hand-derived from the spec — ALL PASS (6 fraud families,
   money-in, frozen, funds, hold-capacity conversion, analyst verdicts
   LEGIT-capture/INTERNAL-credit and FRAUD-release/confirmed_fraud,
   duplicates, dropped events, ruleset replacement, 422 path, all 8
   error codes).
6. **Mutation testing: 12/12 variants caught** on isolated copies
   (production code never modified, mutants never committed).
7. **Concurrency (measured, real uvicorn server)**: 30 overlapping
   money-outs on one account — wall 23 ms, p50 12 ms; decisions exactly
   16 HOLD + 14 INSUFFICIENT_FUNDS (overdraft safety verified); 6
   parallel sessions p50 3 ms; 8 concurrent duplicates → one identical
   response; gap fill returns parked request at ~303 ms; slow compile in
   one session leaves others at p50 1.3 ms; gap timeout verified 1500 ms;
   8 s request limit respected (no request exceeded it).
8. **Known specification ambiguities**: documented in
   download/docs/ASSUMPTIONS.md (multi-match aggregation, facts
   surfacing, capacity hour, gap/stale semantics, invalid-event
   ordering, 422 storage, money-in facts, first_seen_days).
9. **Final GitHub commit SHA**: 064a813 (main, pushed).
10. **Public HTTPS endpoint**: NOT deployed — this sandbox cannot
    publish a public URL; deploy Dockerfile per README on any host
    (Render/Fly/Railway) and submit that base URL before 10 PM Dhaka.
11. **Remaining submission blockers**: (a) deployment to a public HTTPS
    URL + submitting the form (base URL, repo, video) before the
    10:00 PM Dhaka lock — no redeploys/commits after; (b) keep the
    service up for the 48-hour evaluation window; (c) optional
    explanation video.

Not done: runtime-LLM compilation was evaluated and deliberately
NOT used — the deterministic parser passes all 22 paraphrase checks and
the 422 path; LLM use is not required for grading correctness.
Hidden-test performance is NOT claimed — only measured local results.
