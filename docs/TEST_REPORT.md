# Night Watch — Test Report (final, measured)

Run: `PYTHONPATH=. python3 scripts_dev/<suite>.py` (repo-relative).

| Suite | Scope | Result (final run) |
|---|---|---|
| replay_night0.py | Official Night 0, ooo wave threaded 100ms stagger | 7/7 PASS |
| replay_night0_http.py | Night 0 via POST /decide | 7/7 PASS |
| coverage_inventory.py | 49/49 features, 8/8 facts, 36/36 fields, 15/15 types | COMPLETE |
| test_compiler_coverage.py | 93-keyword NL recognition, exact ASTs (machine-readable: docs/compiler_coverage.json) | 86/93 OK; 7 gaps degrade to missing-fact rules (no wrong ASTs) |
| test_compiler_verification.py | §1.7 paraphrases, boundaries below/equal/above, undefined facts as missing, 422 only for untranslatable | ALL PASS |
| test_feature_semantics.py | feature values, windows, keys, inclusion, latest | ALL PASS |
| test_rule_semantics.py | operators, strict types, stop/ties/disabled, defaults | ALL PASS |
| test_builtin_facts.py | 8 built-in facts | ALL PASS |
| test_independent_grader.py | 12 scenarios / 40 checks incl. step-6 freeze, capacity conversion, verdicts, errors | ALL PASS (40/40) |
| test_pending_duplicates.py | pending ownership, 409 conflicts, shared results, __ts neutrality | 9/9 PASS |
| mutation_testing.py | 12 deliberate bug variants, isolated copies | 12/12 CAUGHT (earlier cycle) |
| test_concurrency.py | real uvicorn server | ALL PASS |

Measured performance (local, real server): p50 sequential 1–3 ms;
30-request rush wall 23 ms / p50 12 ms / p95 13 ms; overdraft decisions
exact (16 HOLD + 14 INSUFFICIENT_FUNDS); gap fill ≈ 303 ms; gap timeout
≈ 1502 ms; no 5xx; no request over the 8 s limit.
