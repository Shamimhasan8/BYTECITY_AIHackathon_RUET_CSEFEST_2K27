# Night Watch — Assumptions and Interpretations

Each row is a place where the official documents allowed more than one
reading; the one this service implements, with its source.

1. **Multiple matching rules (no stop)**: the first matching rule in
   (priority, id) order supplies decision+reason; later matches append
   their ids to matched_rules (Rule Language §1.2, Problem Statement §8.2
   "rule ids in evaluation order"). Night 0 shows only single matches.
2. **Surfaced facts**: every feature/built-in read by ENABLED rules with
   null for missing, event.* fields not echoed, disabled rules' facts not
   computed (§8.2 facts paragraph). Verified exactly against Night 0
   (event.amount absent though R-ATO-02 reads it).
3. **Hold capacity hour**: the Dhaka clock hour of the held event's ts;
   conversion at step 5 keeps matched_rules and debits like an APPROVE
   (§10.2 step 5, verified vs Night 0 wording).
4. **Gap timeout semantics**: a parked event waits gap_timeout_ms for the
   hole; on timeout the hole is given up (skipped_up_to), the parked
   events apply in seq order, and a later arrival of the given-up seq is
   409 STALE_SEQ (§6.2, §8.4). The lock is released during the wait so
   the wave's stagger (≤100 ms) fills the hole (Night 0 ooo wave).
5. **Invalid events and ordering**: validation (envelope + type) runs
   before ordering gates, so an invalid event consumes neither a
   gap-skip nor its seq's turn (§8.4 "changes no state, is not stored,
   does not take its seq's turn").
6. **422 storage**: a failed SESSION_START/RULES_UPDATE stores its 422
   response under the seq; an identical duplicate replays the same 422
   (Rule Language §1.8 "a duplicate of it gets the same 422").
7. **Money-in events**: step 1 answers APPROVE ["NONE"] with no rule
   consultation; facts may be omitted (§8.2 "responses that did not reach
   the rule engine may omit facts").
8. **first_seen_days**: calendar-day difference in Dhaka between the
   event date and the first_seen date.
9. **Compiler coverage**: the deterministic parser recognises the §1.7
   conventions; anything untranslatable raises CompilationError (422),
   never a guess.

## Final-sprint clarifications (this audit cycle)

10. **Undefined facts** (Rule Language §1.6 item 5): compile to internal
    missing-fact identifiers; 422 is reserved for untranslatable rule
    STRUCTURE (no decision word, gibberish). A "risk score" rule compiles
    and simply never matches.
11. **Pending duplicates**: the first payload to arrive for a pending seq
    owns it; identical later copies wait and share the owner's stored
    response; conflicting ones get 409 PAYLOAD_MISMATCH (§6/§8.4 read).
12. **FREEZE candidate**: freeze flags only take effect when the FINAL
    decision is DECLINE (§10.2 step 6) — a freeze rule that matches when
    the decision converts to APPROVE (capacity) or is HOLD does not freeze.
13. **reason_codes**: every matched rule contributes its reason in
    evaluation order; duplicates removed; ["NONE"] when nothing to report.
    The spec fixes order, not dedup — dedup is our documented reading.
14. **Untrusted metadata**: a client extra field named __ts is ignored;
    internal timestamps are always rebuilt from the envelope.
