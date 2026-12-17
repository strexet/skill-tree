# Snapshot delivery

The desktop uses one [observer](updates.py) per authorized [project](access.md). Opening a view, selecting a project or explicitly requesting a refresh reads the selected source. Switching between runs in one snapshot needs no new read. No periodic network request, agent request, telemetry or watcher starts automatically. Multiple runs share one observation regardless of provider. The monitor never writes to the project or takes a workflow lock.

`Observer(project).snapshot()` returns a complete response for an explicit request. The loopback server serializes reads. The browser coalesces pending refresh requests and ignores responses for obsolete selections. A hidden panel derives no new observations. Resume with an explicit refresh. An unavailable source has no usable data. A stale response keeps prior labels without active signals. Close cancels pending work, releases an experimental subscription and suppresses late results.

## Local notification trial

Only the separate experiment calls `connect()`. A single serial event loop owns the observer. On systems with kqueue the observer subscribes to the parent directory of the index before reading a fresh snapshot. Atomic replacements invalidate the observation. Signals are hints. The project reader rechecks file generations and publication markers. Directory watches can miss in-place file writes. Unsupported platforms, detected loss and directory replacement require explicit resync. Keep manual refresh available even after a successful trial.

The first invalidation sets a deadline 500 ms ahead. Later changes leave the deadline fixed. A read clears the pending batch before entering the reader. Changes during a read remain queued for the next batch. A matching generation with unchanged freshness needs no second publication. A stale result and a later successful read of the same version are distinct updates. No background thread, polling fallback or long-lived timer is required. Hiding or closing releases the directory descriptor and the event queue.

Run from the repository root with Python 3.

```sh
python3 -B .skill-tree/tests/test-monitor-updates.py
python3 -B .skill-tree/monitor/measure-updates.py --blocks 8 --steps 5 --gap-ms 25
```

The [trial](measure-updates.py) rotates two controls without observation, immediate notification reads and fixed batching. Each arm uses eight bursts of five atomic replacements of a temporary 100-task index. The test verifies the last publication of every burst. Writer and observer run serially to isolate the delivery policy. Replacement times exclude payload preparation. Observer CPU includes waiting and projecting the changed queue. Timing starts immediately before replacement and ends when the observer returns a coherent snapshot.

On macOS with Python 3.15.2, immediate delivery read 40 snapshots per case. Batching read eight. All times are milliseconds. CPU covers the full set of bursts. The p95 columns measure the oldest and newest changes represented by a delivered batch.

| Runs | Immediate / batched CPU | Immediate p95 | Batched oldest p95 | Batched newest p95 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 53.39 / 15.32 | 1.87 | 505.28 | 387.81 |
| 2 | 53.40 / 19.95 | 1.84 | 514.60 | 392.05 |
| 4 | 54.60 / 14.62 | 1.80 | 502.91 | 388.00 |
| 6 | 53.97 / 13.83 | 1.70 | 502.76 | 390.51 |

The reduction applies to the tested bursts. The experiment excludes transport, browser rendering, a busy writer and slow storage. The small number of bursts limits tail estimates. Continuous delivery remains disabled. Require p95 below one second from the oldest unseen change through rendering, no missed final state and all [impact and quality gates](../examples/monitor/baseline.md) before enablement. Report newest snapshot lag separately.
