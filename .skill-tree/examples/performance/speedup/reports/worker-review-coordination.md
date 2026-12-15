# Worker review coordination

Keep controller-owned acceptance and the current reviewer route. The worker prototype can prepare a review handoff, but the coordinator still checks the handoff input, both ref names and commits, independent reviewer, owner authority and accepted checks before accepting anything. The matched local timings do not establish a practical advantage.

| Input | A/B pairs | Handoffs, controller / worker | Independent reviews per arm | Candidate minus baseline elapsed ms, median and range | A/A p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| clean | 4 | 2 / 3 | 1 | -0.93 (-2.67, +1.02) | 3.82 |
| wrong-ref | 4 | 2 / 3 | 0 | -0.00 (-0.05, +0.01) | 0.04 |
| stale | 4 | 2 / 3 | 0 | -0.02 (-0.08, +0.01) | 0.04 |

The twelve A/A pairs per input determined the balanced run counts. Both routes held the stale head and the wrong target name at an identical base SHA. Each retained the original target and had zero escaped oracle cases. The timings cover handoff creation, exact verification and the review transition. Native role token use and owner corrections have zero measurements in the local fixture. [Matched evidence and controls](../experiments/worker-review-coordination.json)

The controls rehashed altered envelopes after swapping the source or target ref, dropping a check, changing authority, substituting the original actor as reviewer, or changing the input. All failed against the trusted observation even with a valid envelope digest. The owned rules also rejected a shared executor identity, stale check identity and extra Director effects outside owner limits. The altered-envelope cases prove the bounded predicate on one proposal, one checked candidate and the listed substitutions. Live hosted performance and cross-run scheduling remain outside the experiment.
