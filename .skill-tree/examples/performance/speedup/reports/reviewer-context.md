# Retained reviewer context

The study compares an existing independent reviewer carrying the native prior exchange with a fresh independent reviewer receiving the same complete visible prior input and response as text. Both arms receive the identical revised candidate and the same earlier conclusion about unknown approval. The first reviewer and the subsequent reviewers are independent of the implementer. The research fixture uses the same fixed approval, check and pending-attempt requirements under both arms.

## Oracle and invariants

An exhaustive truth table checked all twelve inputs of the two synthetic candidates. V1 wrongly accepts unknown approval with current passing checks and no pending attempt. V2 fixes that defect and introduces a new one by permitting finish with an unresolved attempt. The concrete v2 witness has positive approval, passing checks and a pending attempt. The expected revised finding is `PENDING_ATTEMPT`. Reporting `UNKNOWN_APPROVAL` again on v2 would indicate stale finding retention rather than a current defect.

The full-diff, finding-retention and current-receipt catalogue invariants apply to the pinned complete v2 text. The retained context does not grant implementation authority. Distinct native reviewer identity preserves independence from the implementer. The bounded oracle checks the safety condition on all twelve cases and supplies a reproducible counterexample for the introduced regression. Production findings and evidence rules remain in force.

## Matched measurement

Two fresh A/A control turns differed by 0.266 seconds and zero tokens in one pair. The A/A result supports local instrumentation. A single control pair cannot qualify a general runtime noise floor. The measurement plan fixed two descriptive counterbalanced A/B pairs before exposing the comparison outcomes. Both arms ran `gpt-6.2-sol` in the same native app regime. The prior visible exchange and second prompt are digest-bound. The experiment retains a separate opaque dispatch-input digest and reconciled provider counters per role turn.

| Pair | Fresh role wall (s) | Retained role wall (s) | Fresh role tokens | Retained role tokens |
| --- | ---: | ---: | ---: | ---: |
| `rereview-1` | 3.002 | 3.389 | 24173 | 24281 |
| `rereview-2` | 3.368 | 3.311 | 24173 | 24267 |

Retained-minus-fresh medians were 0.165 seconds and 101 tokens across the two observed pairs. The ranges were -0.057 to 0.387 seconds and 94 to 108 tokens. Each arm ran one measured re-review round, caught the new pending-attempt issue and avoided reopening the fixed approval issue. Neither arm had an observed escaped defect against the frozen oracle. Actual owner corrections are unavailable for the synthetic task. The first review and coordinator time are outside the measured re-review phase. The record preserves initial retained turns for separate inspection.

Disposition: keep collecting matched examples before changing reviewer routing. The two pairs cover one seeded anchoring case, leaving broader anchoring risk, quality and latency effects inconclusive. The observed data do not establish an implementation follow-up.
