# Resolver and critic overlap

Keep final critique ordered after the actual resolver answer. A speculative role can prepare common input independently. The final critic still reads and critiques the sealed resolver rationale before agreement or escalation. The local timing covers that reconciliation and excludes model inference.

The test used two matched significant decisions on the admitted source. Independent short-lived compute processes handled resolver preparation and critic preflight. The candidate overlapped the preparation processes. Both paths forwarded the actual resolver answer and rationale through the owned sealed critic input, registered an independent critic, and recorded an arbiter for the disputed stale rationale. The recorded controls preserve native model and owner correction coverage at zero.

| Rationale | A/B pairs | A/A p95 ms | Candidate worker overlap, median ms | Candidate minus baseline elapsed ms, median and range | Arbiter per arm |
| --- | ---: | ---: | ---: | ---: | ---: |
| current | 2 | 5.5 | 18.9 | -56.6 (-58.9, -54.3) | 0 |
| stale | 2 | 8.7 | 18.3 | -53.3 (-55.7, -50.9) | 1 |

The twelve A/A pairs per rationale determined the balanced run counts. The practical bound was the larger of 10 ms and the case-specific A/A p95. Each variant completed one final critique. Both found the stale rationale and produced the same decisions with zero escaped oracle cases. The evidence records preparation and reconciliation separately. [Measurement and Core controls](../experiments/resolver-critic-overlap.json)

In the counterexample, the candidate initially had the same common inputs but the actual resolver relied on the previous candidate's suite. A positive preliminary result would bypass the required correction and arbiter. The actual sealed critic input carried the stale rationale and required arbitration. The three owned controls check critic receipt ordering, exact predecessor contents and distinct executor and actor identities. The bounds cover two rationale values under the same plan, distinct independent actors, one dispute and one arbiter. A local preparation gain cannot establish a deployment gain without real workload measurements or authorize a change to the final reviewer role.
