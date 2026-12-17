# Resolve monitor identities

Use [the snapshot reader](README.md) once per explicit request. Pass the resulting frame to [normalize](identity.py) in the same process. The projection receives no paths and never reads storage, requests provider data, opens a chat or writes progress. Core and Director have no dependency on the monitor.

From the source checkout, start Python in `.skill-tree/monitor` with a trusted project path in `PROJECT`.

```python
import os
from snapshot import Reader
from identity import normalize

reader = Reader([os.environ["PROJECT"]])
frame = reader.refresh()
view = normalize(frame)
if view.status == "current":
    for run in sorted(view.runs, key=lambda r: (r.queue_id, r.run_id)):
        print(run.queue_id, run.run_id, view.providers.get(run))
```

## What identifies a session

- `Run(queue_id, run_id)` represents one open Core workflow. One project can have zero, one or several simultaneous runs. The count follows the selected snapshot, including runs without any provider evidence. Multiple worktree aliases share the canonical queue. The reader rejects competing roots for one queue. Names, processes, branch labels and provider labels have no part in matching.
- `Task(run, task_id)` represents a reservation. The task list remains in the frame. A reservation alone cannot prove pickup or execution. A fresh call rebuilds the set, so a transfer cannot inherit an old run label. Stale frames retain only the last known runs and reservations with stale status. Unavailable frames have no rows.
- `repositories` maps a queue to a repository ID only with consistent selected evidence. A plain Core queue can lack a repository ID. A `Director` key includes the repository, queue, Director ID and Director run ID. A request spanning multiple projects can have a separate key in each queue. Two requests to the same Director stay separate even with matching assignment, worker and role names.
- A Director assignment joins a recorded start to a selected child receipt through the dispatch identity, receipt digest, semantic digest, plan, repository, child run and claimed root task. A missing start, mismatched digest or ambiguous ownership leaves the child run visible without the disputed link. A Director request without a verified child start needs separate discovery.
- Each `Attempt` carries the assignment, unit ID, generation, actor ID and role. A true value in `attempts` means the exact current generation. A stopped or completed unit can still have a current generation. Retired attempts never take over for an invalid current attempt.

## Selected evidence

Supply only already authorized, coherent local records from the same observation. The caller owns selection, freshness and queue membership. The projection checks cross-references and digests. A digest cannot authenticate the record producer. Avoid collecting every decision or rereading the ledger for an overview.

```python
view = normalize(
    frame,
    directors=[director_state],
    receipts={queue_id: [child_start_receipt]},
    decisions={queue_id: [task_or_controller_frame]},
)
for actor in view.decisions:
    print(actor.subject, actor.role, view.providers.get(actor))
```

Use a stored [Director run](../common/scripts/director-run.py) with assignment dispatches and supervision units, the canonical child start receipt, and selected [orchestration frames](../common/scripts/decision-orchestration.py) with sealed actor requests. Each optional input can be omitted. For example, a Claude Code critic and a Codex resolver can work on a task whose implementation provider remains unknown. The decision key keeps the exact subject, orchestration, decision, attempt, role and actor context. No decision label propagates to a worker, task or session.

Only a trusted host adapter with an explicit implementation record may supply `HostEvidence(subject, reference, provider=...)` for a task or worker attempt. Use the complete key from the selection. Session providers and HTTPS chat links require separate direct evidence for the exact run or Director key. Pass evidence through `hosts`. Missing entries mean unknown. Conflicting explicit records remove the subject's labels and links and mark the subject in `conflicts`. Providers can include Codex, Claude Code, Gemini CLI and custom identifiers. No generic host adapter, transcript search, inferred chat link or provider call runs here.

## Reproduce the measurements

The `monitor-identity` check covers `identity.py`, `identity.md`, `measure-identity.py` and [the identity tests](../tests/test-monitor-identity.py). The tests invoke the benchmark from a temporary working directory. Three blocks rotate both reader controls and the projection through every position. The smoke run checks the six workload combinations and both levels of detail. Use the longer trials below for timing comparisons.

### Revalidating a renamed input

An accepted check binds both the path and the file contents. A byte-identical copy under another name cannot satisfy a missing input. For the benchmark rename, the replacement task keeps the reader prerequisite, original criteria and test command. The source list names the reviewed hyphenated path. Keep historical outcomes unchanged.

For a future rename, verify the old and new files against the reviewed diff. While the replacement task is still Pending, use `pending-revise` to redirect only the affected references. Preserve all other prerequisites. Confirm the projected dependencies, run the full replacement check and verify the accepted source fingerprints before starting a dependent task. A missing source blocks validation. Changed contents require a fresh check.

### Commands

Run from the source root. The [harness](measure-identity.py) uses disposable projects and [synthetic collisions](../tests/test-monitor-identity.py). The tests also exercise a native Director start with a real Core child in a disposable project. A Python audit hook checks for file, process and socket activity during normalization.

```sh
python3 -B .skill-tree/tests/test-monitor-identity.py
python3 -B .skill-tree/monitor/measure-identity.py
python3 -B .skill-tree/monitor/measure-identity.py --blocks 36 --steps 18
```

On macOS with Python 3.15.2, the repeat used 648 calls per arm. Each block rotated two reader controls and one reader plus projection. Cached trials reused one reader. Fresh trials created a reader per call with a warm filesystem cache. All arms required equal frames. Each delta below gives the median of per-block median differences against the control midpoint. The gap gives the median absolute difference between the two control medians. Wall times in microseconds.

| Runs | Index | Projection p50 / p95 | Cached delta / gap | Fresh delta / gap |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 189 kB | 2.58 / 2.75 | +3.96 / 7.62 | −2.08 / 20.10 |
| 2 | 189 kB | 3.33 / 3.58 | +7.12 / 4.22 | −0.26 / 48.57 |
| 4 | 190 kB | 4.79 / 5.17 | +8.11 / 5.84 | +10.85 / 16.58 |
| 1 | 4.28 MB | 2.62 / 2.92 | +3.31 / 4.38 | +67.53 / 161.46 |
| 2 | 4.28 MB | 3.75 / 4.04 | +2.98 / 10.61 | +19.70 / 111.68 |
| 4 | 4.28 MB | 4.62 / 4.83 | +6.39 / 6.54 | −4.90 / 120.89 |

Four short selected records per category, with two worker attempts per run, took 142 / 167 µs p50 / p95 in memory. Adding 64 KiB of synthetic text to each sealed request raised the pair to 589 / 700 µs. Median CPU rose from 141 to 588 µs. Digest verification scales with selected bytes. Keep details on demand.

The first 144-sample series gave a cached four-run long-history p95 of 418 µs against a 350 µs control midpoint. The repeat gave 354 against 343 µs. In the small four-run case the repeat gave 391 against 370 µs. Control variation and occasional tail increases preclude a general overhead bound. Negative differences inside control noise provide no evidence of a speedup. The [baseline](../examples/monitor/baseline.md) writer, rendering, idle, memory and end-to-end gates require independent qualification. The trials exclude live provider calls, evidence retrieval and concurrent writes. No polling, watcher or automatic refresh is enabled.
