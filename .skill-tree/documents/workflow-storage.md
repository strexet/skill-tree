# Workflow storage qualification

The field cohort contains 6,229 run events from 92 runs. The benchmark copied the queue and journal to a temporary directory, checked each event against the frozen SHA-256 manifest and invoked the production storage APIs. The baseline uses commit `2ba2b2f9`. The report retains the event cohort and four queue input digests.

## Queue writer

The same transaction increments a local receipt under the canonical writer. Each cell reports the median of seven trials in milliseconds.

| Unrelated events | Baseline | Scoped writer |
| ---: | ---: | ---: |
| 0 | 7.09 | 7.26 |
| 64 | 13.97 | 7.28 |
| 512 | 60.73 | 7.34 |
| 6,229 | 610.43 | 7.07 |

The full journal produced an 86.4-fold reduction in receipt write duration. With an empty journal the baseline and candidate took 7.09 ms and 7.26 ms. Five separate trials per generation ran the production Pending intake, restoring identical queue bytes before every invocation. With no added events, intake took 177.26 ms and 215.74 ms. With 6,229 events, intake took 766.08 ms and 209.98 ms, a 3.65-fold reduction.

Independent edits to an observed input, an expected-absent file or a destination prevent a conflicting commit or recovery. Controlled failures before each replacement preserved edits made by a second operator. An edit during staged-file flush also stopped replacement.

An integration test paused the remote fetch after the durable run, task claims and remote revision existed. Another canonical writer admitted an unrelated task during the pause. The regression covers overlapping path and branch claims, transport failure, changed remote identity or branch, lost Git response and a foreign owner marker.

## Archive

Archive size was 150,031,926 bytes including 148 chunks and 1,435,929 bytes of event references. The original size was 595,384,189 bytes. All 6,229 original byte strings passed SHA-256 verification. Building the archive took 15.26 seconds on the measured host. Each event has an independently compressed member and a bounded offset lookup. The reader verifies the complete chunk from current bytes on every access. The decoded event ID and run ID must match the logical path, including during archive replay, restoration and portable export.

| Identical sample of 64 scattered events | Legacy JSON | Archive |
| --- | ---: | ---: |
| Fresh process, verified reads | 19.47 ms | 82.75 ms |
| Fresh process, including interpreter startup | 181.26 ms | 245.26 ms |
| Repeated verified sample | 20.24 ms | 86.19 ms |

Five fresh Python processes started with empty application caches. The in-process medians cover seven measurements. The operating system retained the file cache. A repeated archive lookup for one event took 0.379 ms, compared with 0.402 ms after clearing the application cache. Whole-chunk validation for the sampled 195,820-byte file took 0.122 ms. The reader retains up to two decoded members keyed by the exact compressed bytes.

The 3.97-fold storage reduction benefits retained history. On the measured scattered sample, verified historical reads cost 4.26 times as much after warmup and 4.25 times as much on the first read in a fresh process. The archive and restore commands select an exact run so operators can retain hot histories in the current event format.

## Outcome ledger

The measured queue contained 424 outcomes and 422 completed task IDs. Both readers produced equal full state and completed identities. Seven-trial medians were 35.10 ms and 18.29 ms for baseline and candidate full-state loads. Parsing the ordinary ledger took 19.71 ms. Building the index took 21.70 ms. A generation hit including SHA-256 over current bytes took 2.98 ms. Hash validation alone took 2.87 ms, validating a byte-identical file replacement including replacement took 4.84 ms, and returning independent full rows from an empty index took 55.98 ms. Regression cases cover replay, append, replacement, truncation, independent result mutation and different bytes under the same observed device, inode, size, mtime and ctime.

The executable comparison is `.skill-tree/tests/benchmark-store-history.py PROJECT COHORT --baseline-scripts BASE_SCRIPTS --output RESULT`. The measured values and generation digests are recorded in `.skill-tree/tests/fixtures/store-history/measured.json`.
