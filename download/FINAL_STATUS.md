# Night Watch — FINAL STATUS (10 Dec 2026, ~21:40 Dhaka)

## SUBMISSION READY

- Final implementation: Version A (teammate's app/), repaired — 6 P0 defects fixed across the sprint
- Final commit: **fc6dfc2** on main (includes the two final verified fixes below)
- Production: https://bytecityaihackathonruetcsefest2k27-production.up.railway.app — LIVE, healthy, serving fc6dfc2 lineage
- Runtime: COMPILER_MODE=parser (deterministic), 1 worker, 1 replica

## Final two fixes (this pass, all publicly verified)

1. **Event-field applicability** (engine.py): a fact that does not apply to the
   event type is MISSING (Rule Language §1.4 — "the merchant's category on a
   TRANSFER is missing"). Stray payload properties (merchant/biller/entry_mode/
   ... on a TRANSFER) can no longer change decisions, facts or balances.
   Verified LIVE: polluted TRANSER → APPROVE (was DECLINE); CARD_TXN still
   matches merchant rules; f.cust_amt_60m / f.dev_big_60m semantics preserved.
2. **False ACK** (session.py drain): unexpected processing exceptions return
   500 {"error":"INTERNAL_ERROR"}, never a 200 ACK; failed seq pinned so
   replays return the same truthful error without re-running partial money
   effects; the night keeps processing.

## Verification matrix (final)

| Gate | Result |
|---|---|
| Official parser examples | 7/7 |
| Held-out rules | 184/184 |
| Cross-verification (93 independent keyword ASTs) | 93/93 |
| P0 regression suite | 12/12 |
| Bugfix regression suite | 13/13 |
| Night 0 — local AND public Railway | 7/7 |
| Oracle | 49 nights / 2666 events / 0 mismatch |
| Duplicate replay / conflict | 200 idempotent / 409 |
| Public latency | max 0.31 s (limit 8 s) |

## Manual submission steps (before 22:00 Dhaka)

1. Submit the Railway base URL (above).
2. Submit repo https://github.com/Shamimhasan8/BYTECITY_AIHackathon_RUET_CSEFEST_2K27 and commit SHA fc6dfc2.
3. Submit the explanation video (script: docs/EXPLANATION_VIDEO_SCRIPT.md).
4. Freeze after submission; keep the service up through the judging window
   (Dec 12 22:00 Dhaka per problem statement; Dec 14 22:00 if the rulebook
   window governs — follow the longer).
