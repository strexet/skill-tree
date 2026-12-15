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

## Independent reviews after idle gaps

Four controlled pairs on `a9701de27` use the complete revised candidate and the same evidence access with `gpt-6.3-astra`. Each pair starts with an independent review of the approval defect. Arm A resumes the original reviewer. Arm B uses a separate fresh reviewer. Each arm retrieves the sealed packet once. The coordinator corrected a duplicated digest segment in the second long retained dispatch before retrieval. The corresponding arm records one extra request. The timing includes the correction and excludes the pair from latency claims. A pause runs from the first review completion to the next arm dispatch. The 300 second split separates two short and two long pairs. The split assigns no provider cache lifetime.

The table reports per-reviewer counters from native responses, reconciled against the turn totals. Seconds cover dispatch through the returned verdict accepted by the fixture oracle. Full operation acceptance time and cost remain unknown. All reviewer turns report zero cache writes. The JSON observations include the coordinator dispatch counters separately. The shared coordinator has concurrent work outside the study. A complete coordinator and delegated request inventory through final workflow acceptance remains unavailable.

| Pair | Order | Reviewer | Gap (s) | Seconds | Fresh input | Writes | Reads | Output |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| short | BA | retained | 39.584 | 9.221 | 1211 | 0 | 43914 | 193 |
| short | BA | fresh | 16.732 | 10.883 | 809 | 0 | 43914 | 245 |
| short2 | AB | retained | 12.656 | 8.347 | 1279 | 0 | 43914 | 200 |
| short2 | AB | fresh | 31.968 | 12.661 | 803 | 0 | 43914 | 243 |
| long | AB | retained | 307.428 | 10.606 | 1218 | 0 | 43914 | 205 |
| long | AB | fresh | 319.375 | 11.095 | 774 | 0 | 43914 | 254 |
| long2 | BA | retained | 314.731 | 13.371 | 2001 | 0 | 65871 | 237 |
| long2 | BA | fresh | 300.727 | 12.16 | 802 | 0 | 43914 | 236 |

All eight reviewers caught `PENDING_ATTEMPT`, kept `EVIDENCE_OPEN` and `OWNER_SIGNOFF`, and cleared the corrected `UNKNOWN_APPROVAL`. A successful review verdict means correct rejection of the candidate. Missing verified whole-operation counters and prices prevent a cost or rollout conclusion. The aggregated field audit covers a different workload. The observed 45,475,270 long-gap writes across 215 field resumes supply no estimate of recoverable tokens.

Run from the repository root. The first command verifies the exact review packet. The second replays the anonymized `idle_pairs` observations. A complete arm may supply a reconciled `token_episode` and a measured cost in a common currency. Partial observations stay separate.

```sh
python3 .skill-tree/examples/performance/speedup/measure.py review-material 796e99fe8224cc905f1e0b7627c5322c5e84f1e74e0ed4cce545d468be36b135
python3 .skill-tree/examples/performance/speedup/measure.py review-study .skill-tree/examples/performance/speedup/experiments/reviewer-context.json
```
