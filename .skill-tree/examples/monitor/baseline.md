# Activity monitor baseline

**Start with read-only project snapshots, local change notifications and history on demand.** Keep observation outside the workflow process. Reuse the [approved offline example](index.html) for interaction design. Never send prompts, request extra progress reports or parse provider conversations for the dashboard.

The [measurements](baseline.json) combine one local aggregate census with controlled trials on disposable data. Source revision `a482e8f1f`. No live monitor, browser, model session or provider billing was exercised. The experiment changes no execution path.

## What the views can show

| View | Existing evidence | Display rule |
| --- | --- | --- |
| Project and queue | [Core](../../common/scripts/workflow-state.py) `task_index`, `Store.save`, `group_selection`, [workspaces](../../common/scripts/run-workspaces.py) `persist` | Resolve the canonical queue across linked checkouts. Use `future.json` headers for full IDs, priorities, prerequisites, topics, batches and promotion parents. Retrieve a body only against matching `future.md` bytes and `source_hash`. A progress-only update can leave the Markdown hash unchanged. |
| Session and task jump | `run_registry.claims`, `runs`, `task_progress`, `begin_task` and `completion_refs` | Ready survives reservation. A claim can cover a whole admitted set. Resolve the current run again on click. Prefer verified current pickup, then session with peers, then task detail. Keep selection for copying only. Reconcile retries, releases and completed tasks by exact references. |
| Director and areas | [Objective intent](../../common/scripts/director-objectives.py), [plan](../../common/scripts/director-plans.py) `compile_plan` and [Director](../../common/scripts/director-run.py) `_view` | Use the pinned objective title and permitted description, area and dispatch receipts for intake, promotion and child start. Never infer the original chat. Without Director, offer the available Core queue and runs. |
| Agent map | `_supervised_parent`, `_supervision_view`, `_supervised_transition` and `_supervised_submission` | Use the current unit generation and explicit `parent_unit_id` only. The supervised path supports one non-writing supervisor and up to two concurrent workers at depth one. Distinguish assignment, pickup, observed progress, wait, stale state and verified completion. Heartbeat alone proves no progress. Animate confirmed activity only. Count checks only with a real denominator. |
| Three event scopes | `_event`, `_supervision_view`, `Store.record_run_event`, `read_run_event`, `run_timing_timeline` | Director scope needs the authorized full run timeline. The supervision view filters out dispatch and question events. Agent scope follows exact unit attempts and confirmed children. Task scope joins applied changes, checks, questions and outcomes by task and verified links across transfers. Keep source sequence and actor, mark missing times or cross-stream ambiguity. |
| History | `task-outcomes.jsonl`, `timeline_interval` and `run_latency_clocks` | Show disposition, checks, limitations and timestamps when present. Run acceptance and check intervals stay separate. Task duration needs one ordered begin and a matching completion. Include waiting once. Never add child durations or copy a run clock onto each task. |
| Provider and comparison | [Decisions](../../common/scripts/decision-orchestration.py), Director `usage-scope` and [usage](../../common/scripts/workflow-usage.py) `measure` | A decision actor label describes one role. Keep an unproven worker provider unknown, including Gemini CLI and other hosts. Compare only covered records in the visible project sample. Hide unavailable metrics. |

### Local coverage

- The observed queue held 97 tasks, 93 Pending and 4 Ready. One Ready task had both a claim and matching progress. Only 45 had a topic and 45 had a batch. Keep ungrouped rows visible.
- The registry contained 148 runs. The selected root had zero Director run files. Director availability above rests on source inspection. No empirical claim about live worker topology follows.
- Of 545 outcomes, 545 carried a recording time, 531 had a run field, 523 had a nonempty run ID and zero had a direct start, provider or usage field. Of 543 completed tasks, 539 had nonempty check results and 523 matched a registered completion reference. A stored result alone gives no current validation guarantee.
- The audit matched 9,791 applied events, 9,790 with sequence and 6,896 with time. Only 147 runs had complete sequence coverage. A unique transition from absent progress to implementing, a later event for the exact outcome, a matching completion reference and valid nonnegative UTC interval gave **319 of 543** candidate durations (58.7%). Median 523.376 s and p95 3,799.523 s describe only the covered subset. The other 224 remain unknown. Elapsed time can include pauses. Missing data can bias comparisons.
- In 396 task decision frames, 608 of 625 attempts carried delegated provider evidence. Resolver, critic and arbiter work cannot identify the implementation provider. Zero of 545 outcomes carried direct counters. Separate reconciled summaries may exist elsewhere. The audit never searched provider homes or private transcripts.

### Counterexamples

The synthetic reconciliation test gives Codex 820 input including 600 cached reads and 20 cache writes, plus 180 output. Claude reports 200 fresh, 600 reads, 20 writes and 180 output separately. Both yield 1,000 tokens. Identical repeated response IDs count once. Missing counters or actors, conflicting duplicates and failed checks invalidate totals. A valid 1,000-token operation covering two tasks still gives **no individual total**. Require a pre-existing, closed, task-exclusive summary with all actor attempts, independent host reconciliation, accepted receipts and matching checks. No split, estimated price or new collection.

## Reproduction

Run from the repository root with Python 3 and Node. The full command reads only the explicitly selected local project for coverage. Run on a quiet trusted checkout with the canonical queue. The census rejects queue or ledger drift and uses the existing decoder for plain, compressed and chunked event records. Decision file counts form a separate observation. No project paths, task text or operational IDs appear in the report.

```sh
python3 -B .skill-tree/examples/monitor/baseline.py --smoke
python3 -B .skill-tree/examples/monitor/baseline.py --project "$PWD" > /tmp/monitor-study.json
node --test .skill-tree/tests/test-activity-monitor-baseline.js
```

Omit `--project` for the full synthetic experiment alone. Smoke runs use one step per scenario without a census. The recorded environment was Darwin 27.0.0, arm64, Python 3.15.2. The notification probes require `kqueue`. Other hosts retain the disabled controls and require independent notification qualification. The full trial performs substantial temporary disk activity. Keep full trials out of normal checks and refresh paths.

### Experiment

[The harness](baseline.py) runs eight balanced blocks per scenario. Each block rotates two disabled controls (A and B), an immediate local directory watcher and a 500 ms coalescing watcher. Use the same startup and fresh temporary storage per arm. Watchers start before writers. A fixed window begins on a changed file identity and never extends with each notification. Readers fetch only the latest state. The stop signal never forces a final read.

Each process performs five synthetic updates. The parallel case synchronizes two processes at each step. The writer uses native `Store.lock`, `Store.commit`, journal recovery, atomic replacement and `observe_writer` with prebuilt ASCII snapshots. The synthetic document, state and ledger approximate payload sizes. Only the state changes. Timing excludes startup, task planning, model work, validation and UI rendering. The harness checks final bytes, matching input digests and constant synthetic outcome and check markers. Production acceptance equivalence still requires an end-to-end comparison.

Wall and CPU times are per write. p50 uses the median and p95 the nearest rank. Lock wait covers acquisition probes and sleep. RSS is the per-process peak including imports. Byte counts cover logical file payloads, including journal traffic for the writer, excluding lock metadata, filesystem cache behavior and physical device traffic. Read-only observer guards reject mutation or writer lock opens. Lag starts at replacement return and ends after decoding. Oldest lag includes superseded changes since the last visible snapshot. Intermediate snapshots can collapse. Durable event history remains necessary for milestones.

## Measurements

The census took 9.190 s. Events alone occupied 393,184,164 bytes on disk and 860,448,730 decoded bytes. Twenty warm decodes after one warm-up gave median/p95 of 14.369/14.810 ms for the 4,489,181-byte real state and 21.206/21.790 ms for the 7,181,056-byte ledger. A 256 KiB suffix retained 15 whole rows (258,391 bytes), taking 0.638/0.715 ms. Decode timings exclude file access. Page by bounded bytes. Drop a partial leading record, handle an oversized row explicitly and invalidate cursors on replacement. Core completion can replace the whole ledger.

Writer wall times in ms. Each cell gives p50 / p95. Counts apply per arm.

| Scenario | Writes | Disabled A | Disabled B | Immediate | 500 ms batch |
| --- | ---: | ---: | ---: | ---: | ---: |
| Normal | 40 | 6.739 / 7.551 | 6.475 / 7.572 | 6.585 / 7.465 | 6.576 / 7.201 |
| Two synchronized writers | 80 | 80.437 / 117.973 | 69.592 / 121.741 | 65.371 / 117.932 | 78.896 / 121.024 |
| Long history | 40 | 71.384 / 75.064 | 71.448 / 74.314 | 72.880 / 79.312 | 72.053 / 78.378 |

- Disabled idle controls had no monitor, no writes and zero payload reads. During eight one-second windows each, immediate and batched readers spent 2.243 and 1.779 ms of CPU with zero payload reads. Peak reader RSS was 28.48 and 28.42 MiB. Short idle trials exclude launch and cannot establish sustained behavior.
- Every parallel arm recorded 40 additional acquisition probes, matching 40 deliberate races. The native lock retries after up to 100 ms. Wait p95 was 105.394 / 105.498 / 105.334 / 105.478 ms in table order. Single-writer arms had zero retries and wait p95 below 0.2 ms. Comparing only the parallel median would conceal the bimodal distribution.
- Writer payload traffic stayed identical across arms. Each normal or parallel write read 5,049,326 bytes and wrote 371,806. A long-history write read 74,405,418 and wrote 8,594,058. Repeated integrity reads, journal and state replacement dominate the synthetic path. Peak writer RSS ranged from 114.55 to 116.89 MiB on small states and 152.27 to 153.47 MiB on large states.
- Median absolute differences between A and B block medians were 0.461, 2.044 and 1.165 ms in table order. The median signed batch difference against the mean of both controls per block was −0.180, +0.990 and +0.029 ms. Small central changes inside control noise do not establish equivalence. Long-history p95 increased about 4.9% over the control midpoint with batching and 6.2% with immediate reads.

Reader CPU totals and oldest-change p95 in ms. Pairs give immediate / batched values.

| Scenario | Refreshes | Logical bytes | CPU | Peak RSS (MiB) | Oldest p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Normal | 40 / 8 | 7,334,240 / 1,466,848 | 23.118 / 24.747 | 28.77 / 28.94 | 0.779 / 507.471 |
| Parallel | 80 / 16 | 14,668,480 / 2,933,696 | 54.230 / 24.313 | 28.95 / 28.92 | 1.448 / 508.815 |
| Long history | 40 / 8 | 170,574,000 / 34,114,800 | 296.278 / 89.210 | 41.44 / 41.36 | 7.690 / 515.275 |

Both readers saw all final states across 24 active blocks each. Batching cut read volume by 80% in the tested bursts. Reader CPU fell about 70% on large states but increased slightly on small single-writer states. The oldest change waited up to 515.275 ms at p95 even though the latest large snapshot was only 217.590 ms old at p95. Measure both. The batch probe took a longer drain interval. No watcher accelerated the writer by design.

### Independent long-history repeat

Run `python3 -B .skill-tree/examples/monitor/baseline.py --repeat-long`. The `repeat` key in the evidence contains the separate output. Sixteen fresh blocks provided 80 writes per arm. Disabled p95 was **73.980 / 74.299 ms**, immediate **74.774 ms**, batched **79.912 ms**. Batching again reduced reader bytes (341,148,000 to 68,229,600) and CPU (587.119 to 171.553 ms), with 16/16 final snapshots and oldest p95 518.134 ms.

Batched writer p95 exceeded the disabled midpoint by 7.8% despite a median paired block difference of only +0.335 ms. Immediate p95 rose by 0.9%, compared with 6.2% in the main experiment. Neither variant establishes consistently low impact. Sampling noise, scheduling and storage load remain plausible. The batch decode can even fall after the last write of a short burst. No causal slowdown estimate or production pass follows from the observed tails.

## Proposed acceptance gates

**Keep continuous refresh opt-in and disabled until qualified.** Start with a snapshot on open, change of selection or explicit refresh. Evaluate local invalidation only during active viewing. Keep one read in flight, coalesce bursts without extending the deadline and retain changes arriving during a read. A directory event signals possible change. Recheck all bound files and visible transaction state before publishing. Mark stale on lost signals, inconsistent sources or failure. Stop on close. No polling, writer recovery or monitor locks.

The limits below are proposed engineering targets. Both the actual monitor and renderer still need paired qualification on each supported platform.

| Area | Target and basis |
| --- | --- |
| Disabled and idle | Disabled leaves zero processes, timers, subscriptions or reads. Warm idle permits no recurring payload reads and at most 0.1% of one CPU core over five minutes. The short probe used under 0.03%. |
| Writer and contention | Against matched controls, cap median elapsed and CPU growth at 2% and p95 growth at 5%, both in the writer and end-to-end operation. Keep lock hold p95 within 5%, acquisition p95 within +0.5 ms and no extra retries or failures. A single extra retry can cost 100 ms. Small central changes warrant a strict target. The long-history tail misses the target in the repeat. |
| Observer and memory | Target at most 1% of one core averaged over a representative active minute and 48 MiB reader peak RSS at the measured scale. Batched reader CPU was 89.210 ms over 10.532 s of long-history windows, including drain time. Reader peak stayed below 42 MiB. Keep writer peak growth within 2%. Measure renderer cost separately and include incremental CPU in the active limit. Test sustained growth and hidden views. |
| Disk | Zero monitor writes to project data and zero new workflow writes. Require unchanged logical writer payloads. At most one state read per distinct published batch, no more than two automatic reads per second, zero background ledger or event replay. Start history at 256 KiB per requested page. Measure physical reads and writes separately under warm and cold caches. Reject sustained background disk growth. |
| Freshness | Visible latest state within 1 s p95 from the oldest unseen change, with no silent final-state loss. The probe consumed up to 519 ms of the budget at p95 before rendering. Keep stale or unsupported states explicit. Never drop durable milestones to satisfy freshness. |
| Quality and tokens | Require zero additional model requests and zero additional prompt tokens, unchanged checks and equivalent accepted outcomes, including evidence and limitations. No weaker validation, changed prompts, agent reporting or extra heartbeats. Compare existing independent receipts only. Unknown attribution stays unverified. |

Use matched inputs, workload order balancing, repeated disabled controls, slow storage, bursts, restarts, concurrent work and browser rendering. Include cold start and shutdown outside the warm interval. Report paired uncertainty across independent blocks. If control noise or uncertainty crosses a limit, collect more samples or keep the feature off. Gate usage, event expansion and automatic refresh independently. Preserve manual snapshots when optional features fail.
