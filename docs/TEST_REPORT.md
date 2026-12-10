# Night Watch — Test Report (measured on the build machine)

All suites: `python3 scripts_dev/<suite>.py` (PYTHONPATH=.)

| Suite | Scope | Result |
|---|---|---|
| replay_night0.py | Official Night 0 (ooo wave threaded, 100 ms stagger) | 7/7 PASS |
| replay_night0_http.py | Night 0 through POST /decide (TestClient) | 7/7 PASS |
| coverage_inventory.py | 49/49 features, 8/8 built-in facts, 36/36 event fields, 15/15 types, 10 operator rows, 3 boolean forms | COMPLETE |
| test_feature_semantics.py | 40+ feature-value checks (windows, keys, inclusion, missing, latest) | ALL PASS |
| test_rule_semantics.py | operators, strict types, stop/ties/disabled/default, >32-bit | ALL PASS |
| test_builtin_facts.py | 8 built-in facts incl. money-out-only, TRANSFER-only, calendar days | ALL PASS |
| test_compiler_verification.py | 22 §1.7 paraphrases + 4 rejections (422 path) | ALL PASS |
| test_independent_grader.py | 12 scenarios / 40 checks (6 fraud families, verdicts, capacity, freeze, errors) | ALL PASS |
| mutation_testing.py | 12 deliberate bug variants on isolated copies | 12/12 CAUGHT |
| test_concurrency.py | real uvicorn server | ALL PASS |

Measured latency (real server, this machine):
- 30 overlapping money-outs on one account: wall 23 ms, p50 12 ms,
  p95 13 ms; decisions exactly 16 HOLD + 14 INSUFFICIENT_FUNDS (overdraft
  safety verified).
- 6 parallel session starts: p50 3.2 ms.
- 8 concurrent identical duplicates: one unique response for all.
- Gap fill (parked event, hole filled 300 ms later): parked request
  returns at ~303 ms (not the 1500 ms timeout).
- Slow compile in one session: other sessions answer at p50 1.3 ms.
- Gap timeout verified ~1500 ms; HTTP request limit 8 s per spec.
