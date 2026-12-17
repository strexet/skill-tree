# Director sessions and supervised work

Use [project](sessions.py) once per manual observation. Pass one coherent [reader frame](README.md) and selected local records from the same observation. Core-only projects need just the frame. The monitor has no dependency on a specific provider. Core, Director and provider adapters have no dependency on the projection.

From a trusted checkout, start Python in `.skill-tree/monitor` and supply the selected project in `PROJECT`.

```python
import os
from datetime import datetime, timezone
from snapshot import Reader
from sessions import project

reader = Reader([os.environ["PROJECT"]])
frame = reader.refresh()
view = project(frame)
if view.queue.status == "current":
    for run in view.core:
        print(run.queue_id, run.run_id, view.queue.identities.providers.get(run))
```

For Director work, supply the already selected records in memory. The caller owns authorization, selection and freshness. A digest checks consistency and cannot authenticate a producer. Use one current state per Director run and one ledger per objective. Include paused runs and outstanding waits even after a child leaves the queue. A missing input says nothing about completion. A stale frame has only stale queue evidence. An unavailable frame has no sessions.

```python
view = project(frame, directors=run_states, objectives=objective_ledgers,
               receipts=receipts_by_queue, hosts=direct_host_evidence,
               observed_at=datetime.now(timezone.utc))
for key, session in view.sessions.items():
    if session.active:
        print(key.director_run_id, session.phase, session.objective)
        for aid, work in session.assignments.items():
            print(aid, work.area_id, work.task_ids, work.waits)
            for agent in work.agents.values():
                print(agent.attempt, agent.state, agent.parent, agent.wait, agent.timeout)
```

## Navigation and evidence

- `view.queue` retains the [assignment projection](assignments.md), including exact claims and normalized identities. Optional `previous` accepts the prior session view for claim departures. Pass selected `evidence` and `decisions` as for the queue. A reservation alone cannot prove execution.
- `view.sessions` uses [Director keys](identity.md) with repository, queue, Director and run IDs. One plan across projects can produce a separate view per project. Run counts follow the input with no fixed ceiling. Only recorded `completed` and `cancelled` phases end a session. A pending question, paused run or finished worker cannot close the parent.
- Follow a claim through `view.by_run.get(claim.subject.run)` to the exact Director key and assignment ID. Look up `work.child` for the reverse link. `view.core` contains runs without a confirmed active session link, including ambiguous launches. Keep the remaining runs flat. The queue can independently confirm a start even when the session lacks a matching plan or generated task receipt. Use only the session links for grouping.
- Supply [Director run states](../common/scripts/director-run.py) and [objective ledgers](../common/scripts/director-objectives.py). The run must match the [frozen plan](../common/scripts/director-plan-adapters.py) by identity, revision and compact digest. The projection checks the pinned area against selected repository and area evidence where available. Missing or conflicting pins suppress grouping. The approved title and description come from the exact numbered revision with a matching digest. Missing or changed revision data leaves the text unknown. Later revisions, task titles and conversations never supply replacements.
- Group [child receipts](../common/scripts/director-dispatch.py) by queue ID. Verify recorded intake and processing against the source identity, operation, plan, semantic digest, receipt digest and parent result. Preserve exact Pending and created task IDs, including batch order. A start also needs the matching root task and current claim. Missing or conflicting evidence can leave `work.incomplete` set. A dependency, resource, blocker, open question or child wait supplies context only. Dispatch authority stays with Director.
- Use `HostEvidence` only for a trusted direct record of the exact subject. Resolve providers through `view.queue.identities.providers`. A Director, Core run and worker can all use different providers. Missing or conflicting evidence leaves the provider unknown. Labels and names never determine membership.

## Supervision

Without supervision the assignment has no agent tree. Each unit uses the current generation for the exact assignment, task, launch and child run. A worker can name a single explicit supervisor in the same assignment. An unresolved parent suppresses the child. Previous attempts cannot replace a missing current generation.

A recorded assignment precedes actual pickup. Running activity requires the existing process birth evidence. A recorded wait carries the original reason, reference and time. Supply a timezone-aware observation time to flag overdue pickup, progress or heartbeat as `stale`. The supervisor waiting for unfinished children still needs a timely heartbeat. Without a time the view reports the recorded state only. The monitor never probes process liveness or advances recovery.

A completed worker needs the sealed submission with the candidate digest and recorded check. A completed supervisor needs the matching current child receipts. Broken completion evidence yields `unverified`. The monitor checks recorded proof without reopening a checkout, rerunning checks or declaring a task accepted.

## Measurements

Run the [session tests](../tests/test-monitor-sessions.py) and [paired trial](measure-sessions.py) from the repository root.

```sh
python3 -B .skill-tree/tests/test-monitor-sessions.py
python3 -B .skill-tree/monitor/measure-sessions.py --blocks 30 --steps 20
```

The trial rotates two assignment controls and the session view over identical synthetic queue, launch, supervision and host inputs. Each run has one claimed task and two generations of a worker. The session view adds the pinned objective and clock checks. Each long case adds 10,000 timeline entries and 100 later revisions per run. Setup and output comparisons stay outside the timed interval. An audit test guards against runtime file, process and socket access. A separate access guard rejects timeline traversal and unrelated revision reads.

On macOS with Python 3.15.2, each arm ran 600 times per case. Times are microseconds. The full view includes the queue. The wall delta uses the median of block differences against the midpoint of both control medians. The interval uses 1,000 paired block bootstrap samples. The gap measures the median absolute difference between the controls.

| Runs | History | Full wall p50 / p95 | Wall delta | 95% interval | Gap | CPU delta |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Short | 78.3 / 102.8 | 44.3 | 42.9–45.0 | 1.2 | 44.0 |
| 1 | Long | 76.1 / 95.7 | 42.7 | 41.7–43.3 | 0.9 | 42.0 |
| 2 | Short | 145.2 / 195.3 | 81.4 | 79.0–83.0 | 0.8 | 80.8 |
| 2 | Long | 143.0 / 188.5 | 78.5 | 77.6–80.9 | 1.2 | 78.3 |
| 4 | Short | 261.9 / 360.5 | 142.6 | 138.7–146.8 | 2.9 | 141.9 |
| 4 | Long | 260.9 / 332.4 | 140.6 | 139.0–145.1 | 1.6 | 140.9 |
| 6 | Short | 364.3 / 516.9 | 196.3 | 194.6–198.7 | 2.5 | 195.8 |
| 6 | Long | 368.6 / 499.1 | 197.1 | 195.3–200.7 | 5.1 | 197.1 |

The measured increment follows the amount of selected work. The trial excludes file discovery, decoding, rendering, real provider traffic and concurrent writer cost. Selected plans and receipts can grow. A larger history can increase disk and decoding cost before projection. Keep the [continuous refresh gates](../examples/monitor/baseline.md) in force. The session code adds no timer, subscription, workflow write, lock, heartbeat, model request or prompt tokens. No session work runs by default.
