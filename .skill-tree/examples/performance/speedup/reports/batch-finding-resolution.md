# Batch finding decisions

Keep the existing per-finding receipt policy. Batching reduced the number of input packets in the prototype. Both routes still needed every applicable finding receipt, the same checks and the same independent review rounds.

The owner confirmed the pinned 14-finding oracle across PR #39, PR #81 and PR #88. The two similarly worded evidence defects in PR #39 remained individually bound by ID and digest. The five rejections in PR #81 retained separate source-bound evidence and received current confirmation. Both replays kept `edit-acceptance-bypass` open in the PR #88 fixture and could not finish.

| Recorded review | A/B pairs | Packets, single / batch | Core receipts per arm | Review rounds per arm | Batch minus single wall ms, median and range | A/A p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| #39 | 4 | 4 / 1 | 4 | 2 | -3.7 (-21.9, +1.3) | 12.3 |
| #81 | 2 | 5 / 1 | 5 | 2 | +5.3 (+3.0, +7.5) | 8.7 |
| #88 | 4 | 5 / 1 | 4 | 1 | -1.9 (-6.9, +1.3) | 12.0 |

The twelve A/A pairs per case determined the balanced run counts. Each arm covered all 14 distinct findings across the three cases, with zero merged, missed or escaped oracle items. The recorded phase timings cover packet verification, finding resolution and checks with review. Native role token use and runtime owner corrections have zero observations in the deterministic replay. The actual owner decision supplied only the acceptance oracle. [Recorded experiment](../experiments/batch-finding-resolution.json)

## Bounded checks

- The batch envelope rejected duplicates, missing rows, stale review identity and swapped finding digests before its proposed state effects.
- Five owned Core tests confirmed current finding and receipt binding, review identity, complete checks, evidenced rejection and open-finding retention.
- The controlled third case tested one withheld blocker. Both variants retained accepted fix obligations and the authoritative Core refused an empty re-review that erased the blocker.
- The prototype preserved one separate Core receipt per settled finding. The timings cover that compatible route and establish no savings for a replacement decision model.
