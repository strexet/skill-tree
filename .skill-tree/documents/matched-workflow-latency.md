# Matched workflow latency

The December 2026 audit selected the 90 implementations with known durations from a cohort of 92 runs. The production timeline reads the exact run IDs and includes stopped or incomplete runs when selected. The local queue and GitHub observations below use the original run and PR identities.

| Measured interval | Observed / selected | Median seconds | p95 seconds | Union seconds |
| --- | ---: | ---: | ---: | ---: |
| Controller start to first executed check feedback | 89 / 90 | 671.974 | 2,389.812 | 164,153.172 |
| Controller start to accepted implementation | 90 / 90 | 1,689.114 | 21,160.304 | 1,121,142.633 |
| Controller start to matched GitHub merge | 45 / 90 | 2,066.013 | 32,896.488 | 429,866.598 |
| Check preparation to recorded result | 1,180 / 1,185 attempts | 22.052 | 695.028 | 105,754.522 |

Historical local receipts lacked the provider timestamp on all 90 selected runs. The separate GitHub cross-check matched 45 distinct PRs using the retained run and publication binding, PR number, node ID, URL, merge commit and archived provider time. Local merge observations and missing actor pickup times carry separate source labels. The reader retains the verified GitHub merge time on future publication observations.

The control run `WR-d1f53a55-7764-4c96-a676-c87bb548bb08` returned feedback after 195.348 seconds and accepted implementation after 2,178.509 seconds. Provider delivery remained unknown in the retained cohort. The six pilot decision frames carry the same implementation run ID. The twelve pilot actor requests retain the recorded role and actor identity. The separate four-revision Processing frame carries the selected Pending scope and six actor receipts. Host pickup times remain unknown when the actor receipt lacks an endpoint.

## Group-size experiment

Four disposable tasks sorted four observations, summed the values, computed the range and combined the results. One strategy promoted the entire graph in one proposal after Processing preflight. The other promoted three dependency-safe partitions. Every task executed the same normal Core begin, implementation, prepared control, actual artifact inspection, recorded check and completion. A separate verifier process checked all four values, evidence hashes, declared controls and dependency edges. An independent reviewer recomputed the results and digest across both strategies. Reviewer turnaround time falls outside the measured interval.

| Runtime | Matched pairs | One group, median seconds | Three partitions, median seconds | Paired speed ratio, median (range) |
| --- | ---: | ---: | ---: | ---: |
| Reused interpreter | 5 | 1.457 | 1.796 | 1.209 (1.200–1.256) |
| Fresh interpreter per Core command | 5 | 4.717 | 5.792 | 1.227 (1.202–1.304) |

Each timed trial began with a fresh queue after identical untimed intake. Strategy order alternated within each runtime. OS caches and competing host activity were uncontrolled. The grouped workload used 22 Core calls and the partitions used 26. All twenty trials accepted the same digest, `7b0661c519bcec905b6903edeba9c2cd8d36c30d78835cdb94efadea153e28f1`, with total 26 and range 9. On the four-task workload the median gains were about 1.2×. The five pairs per mode bound the observed range and provide limited evidence for other graphs. A thousandfold improvement remains unmeasured.

Run `python3 -B .skill-tree/scripts/measure-group-latency.py --pairs 5` from the source checkout to repeat the paired workload. To repeat the historical reader, save `production_selection` from the evidence as a JSON request and run `workflow-state.py orchestration-timeline <canonical-project> --input <request.json>`. New observations can change what the reader can establish. Inspect the retained clock endpoints and UTC merge observations for the historical comparison. [Experiment data, input hashes and selected IDs](../examples/performance/matched-latency.json)
