# Project queues and task assignments

Call [project](assignments.py) on one [reader frame](README.md) per observation. The view includes the [identity index](identity.md). Keep the frame and view read-only. Header values share the original objects. Changing the selected session or expanding a task in the same view requires no refresh.

From the source checkout, start Python in `.skill-tree/monitor` with a trusted project in `PROJECT`.

```python
import os
from assignments import project
from snapshot import Reader

reader = Reader([os.environ["PROJECT"]])
view = project(reader.refresh())
if view.status == "current":
    for queue_id, queue in view.queues.items():
        print(queue_id, len(queue.tasks))
        for tid, claim in queue.claims.items():
            run = claim.subject.run
            print(tid, queue.tasks[tid]["status"], claim.state, run.run_id)
            print(list(view.by_run[run]), queue.dependencies(tid))
            for worker in claim.workers:
                print(worker.attempt.actor_id, view.identities.providers.get(worker.attempt))
```

## Inventory and navigation

- Count the keys of `queue.tasks` once per project. The map follows document order. Each header retains priority, queue status, optional topic, batches, processing and parent IDs. A topic can span batches. An absent topic stays absent.
- `queue.claims[tid]` and `view.by_run[run][tid]` point to the same reservation. A run can have an empty selection. A task without a claim stays in the inventory. Older single-run snapshots without explicit claims have no verified assignments.
- `queue.promotions` maps each Pending parent to the open prioritized tasks derived from the parent. `queue.dependencies(tid)` expands direct prerequisites through the open promotions and returns unique targets with known owners. An absent target has no inferred outcome.
- The complete run key includes the canonical queue. Use the exact task or worker key for provider attribution. The session, implementation and decision providers can differ. The projection makes no inference from the branch, host process, task title or actor name.

## Activity evidence

A Ready claim starts as `reserved`. The current task pointer alone cannot prove pickup. The `implementing` state requires the matching implementation checkpoint and either matching task progress or a current worker with recorded pickup. A mismatched progress owner suppresses execution. Blocked work and work awaiting validation retain separate states. A paused run or an active set of workers all waiting reports `waiting`. Each worker carries a separate wait flag.

Supply selected `directors`, `receipts`, `hosts` and `decisions` as for [normalize](identity.md). Verified worker attempts join the selected launch and generation. Pickup requires the recorded running state, timestamp and process group birth evidence. A nested worker needs a matching current supervisor. The monitor never probes process liveness. A stopped worker, reviewer or supervisor cannot supply worker pickup. Provider activity outside a recorded Core workflow remains unknown.

## Selected reasons and transitions

Keep the previous view and pass verified local records only for the current queue observation. The caller owns evidence selection and freshness. A reader key binds supplied records to a generation. The key cannot authenticate the record producer. Avoid running a planner or scanning a ledger for an overview.

```python
from assignments import Evidence

frame = reader.refresh()
if frame["status"] == "current":
    key = frame["queues"][queue_id]["key"]
    extra = Evidence(key, deferred=tuple(selected_deferred), outcomes=tuple(selected_outcomes))
    current = project(frame, previous=view, evidence={queue_id: extra})
    print(current.queues[queue_id].holds, current.queues[queue_id].departures)
```

Use existing deferred rows from [parallel preview](../common/scripts/parallel-preview.py) for `selected_deferred` and selected Core task outcomes for `selected_outcomes`. Both default to empty tuples. A recorded hold links to the current reservation or the explicit open review or resource owner. Holds never create assignments.

Departures belong to the former task and run. A new owner means `transferred`. A remaining open task without a claim means `released`. A missing task requires a matching terminal outcome for the same project, run and task. Missing or conflicting results give `unknown`. Each comparison uses just two observations. Intermediate transitions can be invisible. Stale frames show last-known reservations without live workers. Unavailable frames contain no rows. Neither status reports departures.

## Reproduce the checks

```sh
python3 -B .skill-tree/tests/test-monitor-assignments.py
python3 -B .skill-tree/monitor/measure-assignments.py --blocks 60 --steps 24
```

The projection uses in-memory records only. Core and Director have no dependency on the module. No timer, subscription, disk read, writer lock, extra agent report or model request runs in the projection. The paired harness uses temporary projects and two cached reader controls with identity normalization. The third arm builds the queue including normalization on the same input. Positions rotate across blocks. Equality checks run outside the timed interval.

### Local observations

On macOS with Python 3.15.2, 60 blocks of 24 calls per arm used 100 synthetic headers, one explicit provider per run and the [reader fixtures](measure.py). Times are wall microseconds. The projection column includes identity normalization on a ready frame. The delta is the median difference between the enabled block median and the midpoint of both control medians. The gap is the median absolute difference between the two controls.

| Runs | Index | Projection p50 / p95 | Cached delta / gap | Cached p95 with queue |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 189 kB | 13.42 / 14.17 | 13.42 / 7.52 | 426.67 |
| 1 | 4.28 MB | 13.04 / 13.88 | 11.30 / 8.43 | 425.38 |
| 2 | 189 kB | 16.54 / 17.83 | 17.03 / 9.78 | 451.71 |
| 2 | 4.28 MB | 15.92 / 17.12 | 14.58 / 9.28 | 446.50 |
| 4 | 190 kB | 21.46 / 23.21 | 16.96 / 6.30 | 448.29 |
| 4 | 4.28 MB | 20.50 / 22.46 | 17.99 / 7.59 | 457.17 |

Reader caching excludes changed-index decoding. Header count and selected evidence drive in-memory work. Optional Director records, conflicts, outcomes, rendering and live provider requests are outside the paired measurements. A separate 720-call series reached 93.5 µs projection p95 with four runs on the small index. The timing variation precludes a fixed latency guarantee.

In a separate disposable stress check, the [reader race](measure.py) ran with projection after each refresh. Across 1,008 synthetic writes, writer payload sizes matched by arm and 36 final reads saw the latest publication. All 144 deliberately overlapping reads returned unavailable. The stress check mainly measures reader contention. With two writers on the small index, p95 writer CPU exceeded the control midpoint by 11.6%. On the large index, two writers made one more lock retry than either control. The [continuous refresh gates](../examples/monitor/baseline.md) remain unqualified. Keep observation on demand.
