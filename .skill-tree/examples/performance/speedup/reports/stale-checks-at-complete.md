# Completed check reporting and reruns

Keep the existing revalidation schedule. In the two-edit fixture, the early prototype reported the first stale check sooner and executed two reruns while the current schedule ran one. Both reached the same final source and passed the authoritative finish gate. A reporting-only change would need a separate trial.

## Measurement

Each trial used three admitted Core tasks and a fresh temporary project. The primary check completed before the two later tasks. Baseline discovery used the first normal advance or finish result. The early arm additionally inspected the supported completed-check state after each later task completed, then prepared, recorded and accepted the same Core check. Detection latency starts at the first fixture edit or pending attempt. The end-to-end clock covers both later tasks and the finish gate. Source comparison against the original research revision found Pending processing changes. The examined functions and two fixture test files matched between that revision and the admitted baseline `8c2e0c5f3`.

| Fixture | AB/BA pairs | A/A spread, ms | Early minus baseline detection, ms | Early minus baseline end to end, median and range, ms | Reruns, baseline / early |
| --- | ---: | ---: | ---: | ---: | ---: |
| unrelated | 2 | 7.2 | +0.0 | -15.7 (-24.3, -7.1) | 0 / 0 |
| one-edit | 2 | 28.1 | -586.1 | +24.8 (+18.9, +30.6) | 1 / 1 |
| two-edits | 2 | 38.7 | -596.1 | +29.2 (+21.6, +36.7) | 1 / 2 |
| evidence-drift | 2 | 5.7 | -605.3 | -15.0 (-19.6, -10.5) | 1 / 1 |
| pending-attempt | 2 | 8.5 | -634.1 | -73.5 (-163.9, +16.8) | 1 / 1 |

Observed ranges describe the repeated local fixture. The experiment contains separate completion, discovery, revalidation, finish-selection and finish timings. A missing stale finding has no latency and is shown as zero for the unrelated case. Every seeded stale or pending condition was caught in both arms. The matched trials used zero model calls and workflow review rounds. Owner correction cases and production workloads were outside the fixture. The pair records and three independent Core controls are in [the recorded experiment](../experiments/stale-checks-at-complete.json).

## Bounded invariants

- Fresh check evidence. Two later writes forced the early arm to bind two distinct attempts. The normal boundary bound one attempt to the final write. Mutating only the check artifact also required a new attempt in both arms.
- Unrelated inputs. An edit outside the prior check inputs preserved the original result and caused zero additional controls. Each trial kept the original completion ledger intact across revalidation and finish.
- Attempt ownership. Both arms refused a replacement while the original attempt remained open. Each used the exact inspected identity and cancellation receipt before preparing a distinct current attempt.
- Final acceptance. Every pair had equal final source and evidence digests, no open run and three unchanged completion records. The separate owned finish tests refused stale evidence and unfinished revalidation.
