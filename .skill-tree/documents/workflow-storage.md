# Workflow storage qualification

The field cohort contains 6,229 run events from 92 runs. The benchmark copied the queue and journal to a temporary directory, checked each event against the frozen SHA-256 manifest and invoked the production storage APIs. The baseline uses commit `2ba2b2f9`. The report retains the event cohort and four queue input digests.

## Queue writer

The same transaction increments a local receipt under the canonical writer. Each cell reports the median of seven trials in milliseconds.

| Unrelated events | Baseline | Scoped writer |
| ---: | ---: | ---: |
| 0 | 6.92 | 7.20 |
| 64 | 13.87 | 7.44 |
| 512 | 58.48 | 7.25 |
| 6,229 | 685.76 | 7.94 |

The full journal produced an 86.4-fold reduction in writer duration. The empty journal incurred a 0.28 ms increase. Independent edits to an observed input, an expected-absent file or a destination prevent a conflicting commit or recovery. Controlled failures before each replacement preserved edits made by a second operator.

An integration test paused the remote fetch after the durable run, task claims and remote revision existed. Another canonical writer admitted an unrelated task during the pause. The regression also covers overlapping path and branch claims, transport failure, changed remote identity or branch, lost Git response and a foreign owner marker.

## Archive

Archive size was 150,031,926 bytes including 148 chunks and 1,435,929 bytes of event references. The original size was 595,384,189 bytes. All 6,229 original byte strings passed SHA-256 verification. Building the archive took 17.52 seconds on the measured host. Each event has an independently compressed member and a bounded offset lookup.

| Identical sample of 64 scattered events | Legacy JSON | Archive |
| --- | ---: | ---: |
| Fresh process, verified reads | 12.39 ms | 71.91 ms |
| Fresh process, including interpreter startup | 175.80 ms | 248.43 ms |
| Repeated verified sample | 13.54 ms | 32.80 ms |

Five fresh Python processes started with empty application caches. The in-process medians cover seven measurements. The operating system retained the file cache. A repeated archive lookup for one event took 0.273 ms, compared with 0.594 ms after clearing the application caches. Whole-chunk validation for the sampled 195,820-byte file took 0.215 ms. The reader retains up to 256 checked file generations and two decoded members. The 3.97-fold storage reduction benefits retained history. On the measured scattered sample, verified historical reads cost 2.42 times as much after warmup and 5.81 times as much on the first read in a fresh process. The archive and restore commands select an exact run so operators can retain hot histories in the current event format.

## Outcome ledger

The measured queue contained 423 outcomes and 421 completed task IDs. Both readers produced equal full state and completed identities. Seven-trial medians were 36.97 ms and 16.87 ms for baseline and candidate full-state loads. Parsing the ordinary ledger took 20.63 ms. Building the index took 21.75 ms, a generation hit took 0.109 ms, validating a byte-identical file replacement including the replacement took 4.72 ms, and the full-content fallback took 3.09 ms. Regression cases cover replay, append, replacement, truncation, independent result mutation and an equal-length rewrite with restored mtime.

The executable comparison is `.skill-tree/tests/benchmark-store-history.py PROJECT COHORT --baseline-scripts BASE_SCRIPTS --output RESULT`. The measured values and generation digests are recorded in `.skill-tree/tests/fixtures/store-history/measured.json`.
