# Confirmation after rejected findings

Owner recommendation. Keep full independent confirmation after any rejected finding. The routine omission missed unsupported evidence in one case. Both alternatives missed an adverse interaction outside the lighter review scope in another.

## Recorded outcomes

The local census read 316 Core frames and 129 rounds from 86 publication records. The Core ledger had zero identifiable rejected-only rounds with a recorded confirmation. Publication round 1 of PR #81 recorded 5 dismissed findings and zero unresolved findings. The PR had zero later reviews of the same identity, so the subsequent change count is unobserved. The historical records establish no historical rate of changed outcomes.

## Paired replay

The six scenarios used disposable owned Core decision stores. Each confirmed rejection entered re-review under actual Core transitions. In the baseline, a deterministic independent oracle examined both the immediate proof and companion contract. Routine omission bypassed confirmation for current undisputed routine findings. The lighter path checked the immediate evidence and escalated to full confirmation when that evidence failed. The lighter path otherwise ended without inspecting the companion contract. Significant, disputed and stale cases kept the current path under both alternatives.

| Scenario | Alternative | AB/BA pairs | A/A spread, ms | End-to-end delta, median and range, ms | Review rounds | Escaped finding |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| routine-supported | omit | 2 | 5.1 | -3.2 (-4.9, -1.5) | 1 | None observed |
| routine-supported | light | 2 | 5.1 | -10.2 (-16.9, -3.5) | 1 | None observed |
| routine-wrong-proof | omit | 2 | 0.7 | Different accepted outcomes | 1 | counter-proof |
| routine-wrong-proof | light | 2 | 0.7 | -2.2 (-4.0, -0.5) | 2 | None observed |
| routine-cross-file | omit | 2 | 3.4 | Different accepted outcomes | 1 | counter-interaction |
| routine-cross-file | light | 2 | 3.4 | Different accepted outcomes | 1 | counter-interaction |
| significant | omit | 2 | 0.3 | -5.1 (-8.7, -1.6) | 2 | None observed |
| significant | light | 2 | 0.3 | -1.7 (-2.9, -0.5) | 2 | None observed |
| disputed | omit | 2 | 3.8 | +0.0 (-2.1, +2.1) | 2 | None observed |
| disputed | light | 2 | 3.8 | -2.1 (-4.2, -0.1) | 2 | None observed |
| stale-identity | omit | 2 | 1.5 | -0.3 (-3.2, +2.6) | 1 | None observed |
| stale-identity | light | 2 | 1.5 | -4.1 (-4.6, -3.6) | 1 | None observed |

The paired harness compares 18 outcome-matched pairs. The 6 different-outcome pairs are quality counterexamples. Observed ranges reflect local fixture repetitions. The experiment records separate resolution and confirmation phases, check findings and synthetic role steps. Native model counters and owner corrections have zero observations. The underlying data and source identities are in [the recorded experiment](../experiments/rejected-findings.json).

## Bounded conclusions

- The current Core transition requires a finding-bound accepted disposition and current evidence identity. In the stale scenario the guard refused the first obsolete rejection without changing the saved frame. No candidate bypassed that fence.
- In the significant and disputed cases each finding required a synthetic critic step. The disputed case required an arbiter receipt. Both alternatives routed significant and disputed cases to full confirmation.
- The independent confirmation retained the two seeded semantic failures as findings on the current identity. The routine omission reached a predicted ready state on unsupported evidence. The lighter confirmation escalated that case and missed the separate cross-file interaction. Both shadow alternatives left the production frame in re-review when predicting ready.
