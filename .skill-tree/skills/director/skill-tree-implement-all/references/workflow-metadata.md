# Workflow Metadata

## Ownership and locations

For an ordinary refresh handoff, run `workflow-state.py refresh <repository> --compact-receipts <directory>` with the usual source guard and run selection. Choose an existing local directory for the complete receipts. The compact result carries the queue ID, source hash, selected run ID, phase and stop reason. A legacy queue can have a null queue ID. An idle queue has a null run ID and phase.

The `receipt` reference names a private file containing the exact UTF-8 bytes of the complete command output and the SHA-256 of the file. Save the compact JSON and use `workflow-state.py receipt-read <repository> --input <compact.json>` to verify and print the original bytes, including after the queue changes. Keep the receipt directory for as long as a consumer needs the referenced bytes. Callers that need the complete JSON immediately can use the existing command without the compact option.

`.skill-tree/skill-tree.json` indexes current repository paths, ownership, catalog, generation relationships, validation commands, policy references and audit freshness. Portable paths are repository-relative. Policy references never grant authorization.

`.skill-tree/documents/future.md` owns task definitions. Queue order: Pending Queue, Prioritized Next Changes, Backlog. Each task uses a level-three heading followed immediately by a fenced yaml block containing the fixed fields below. JSON-compatible scalar/list values keep parsing deterministic.

```yaml
id: T-<uuid>
priority: 100
status: Ready
parent_pending_ids: ["P-<uuid>"]
processing_run_id: PR-<uuid>
root_task_id: T-<uuid>
related_task_id: null
relation: main
depends_on: []
```

Pending identities use P- and status Pending; Prioritized identities use T- and status Ready or Blocked pending answers; Backlog identities use B- and status Backlog. UUID values remain stable. Promotion creates T- identities with originating Pending IDs. Relations: main, blocker, subtask, followup. Related work records root and direct-parent T- identities. Required dependencies reside in depends_on.

Higher integer priority wins; ties follow document order. No fixed maximum. Ordinary intake defaults to 100; explicitly low defaults to 25; required work defaults to highest open priority plus one; nonblocking findings default to root priority minus one. Semantically classified defect intake defaults to the highest open Pending/Prioritized/Backlog priority plus one, with an empty-queue baseline of 100. Explicit owner numeric, relative or low priority wins over the defect default. The [intake contract](pending-task-intake.md) owns classification and override details. Relative placement requests become a suitable numeric priority; clarify competing placement instructions. Insert before equal-priority peers without reordering existing tasks.

Full Cycle implementation responses from `next`, `advance` and `begin` include `worker_brief` for the current task. Each row names the check, timing, scope, lane and required evidence, or an exact prerequisite. Only worker-owned entries carry directly runnable argument vectors. The coordinator records evidence through the existing check receipt workflow. Briefs describe a current handoff and remain outside stored acceptance evidence. A retained run without an exact profile fingerprint can record the current profile through ordinary verified `admit`. Use `orchestration-drive --run-id` for a single admitted task with matching accepted check IDs. The full `orchestration-next` inspection remains available.

## Current index and run

Web pnpm source fingerprints use the [validation policy](validation-policy.md) for generated dependency directories. Scoped task completion and local controller review use the same proven directory boundaries for ignored, untracked Git inputs. Direct source selections and resolved aliases into a dependency directory retain the normal Git input checks. Tracked and staged paths remain in scope.

`future.json` separates generated tasks/source_hash from authoritative controller checkpoints. Explicit workspace setup creates index schema 3 with a schema-1 run_registry. The registry owns multiple runs, claims and resources; persisted active_run remains null while helpers project the selected registry entry. The [run workspace contract](run-workspaces.md) defines explicit adoption, canonical queue routing, portable events and recovery. Schema-2 checkpoints retain the single-run interface. Older helpers reject schema 3 before mutation. The checkpoint contains identities, initial snapshot, required/deferred work, captured Pending IDs, processing results, phase, partial work, completion evidence, stop reason and next action. Refresh preserves checkpoints. Successful task mutations also refresh the derived navigation manifest. Recoverable queue writer and installation contention identifies the original command. Retry the same guarded request after the active owner releases the lock. Coherent Director heartbeat, progress and submission use bounded queue writer acquisition. Protected operations retain immediate refusal. Operation deadlines, active controller time, tool wall time, prerequisite waiting and retry/repair/reload counters remain evidence during resumption. Classify operations as executed controls, prerequisite waits, transport uncertainties or host-policy rejections; only executed controls contribute to an unchanged-failure circuit breaker. Recorded counters do not expire standing authorization. A cumulative root time pool is not part of workflow state. An optional total budget belongs only to the selected task when the task contract supplies a concrete cost or irreversible-risk rationale and defines charged time.

Atomic transactions, source-hash guards and an exclusive writer lock protect mutation. An interrupted transaction replays only when every source matches the recorded old or new hash. Verify PID/host before explicit stale-lock removal; never remove an active lock. Corrupt or unsupported state stops execution. Reinstallation/setup is explicit; no automatic conversion is supported.

## Task grouping fields

Pending headers can carry the optional `pending_depends_on` list of exact P-IDs. Pending task views and group previews report `outside_pending_dependencies` for open prerequisite IDs outside the inspected scope. The same views report missing promotion proof in `unresolved_pending_dependencies` and include exact non-completed T-IDs in `blocking_pending_promotions`. Intake receipts preserve the accepted Pending metadata. Processing resolves required T-IDs from complete promotion provenance.

Canonical task headers can carry optional `topic` and `intake_batch_ids`. A topic is a lowercase kebab-case key. The batch list contains unique canonical `IB-<uuid>` identities and is nonempty when present. A Pending entry carries at most one original batch. Prioritized and Backlog entries can retain multiple batch identities. Absent fields on legacy entries remain absent in the derived index. The grouping fields do not change task identity, dependencies, priority, validation contracts or clarification semantics. Full queue guards still detect grouping edits.

## Selected grouping migration

Use `task-grouping-preview` with `expected_source_hash` and `assignments`. The assignment map keys are exact P, T or B IDs and the values contain the optional grouping fields to add. Preview reports selected IDs, existing and requested values, missing IDs, conflicts, supporting batch receipts, verified profiles, stopped run evidence and `preview_sha256`. Preview requires no queue write. A conflicting existing grouping value remains authoritative. A missing historical receipt prevents adding the corresponding batch identity.

Use `task-grouping-apply` with the same assignments and source hash plus `expected_preview_sha256` from the reviewed preview. Apply requires compatible installed profiles and a stopped handoff for unfinished runs. The canonical writer rechecks inputs and changes only the selected headers and derived queue index. The operation records an immutable receipt under `.skill-tree/history/task-grouping-migrations/`. An unchanged assignment map produces no mutation. The original acknowledgement can be recovered while the resulting queue and verification inputs match the retained receipt.

## Helper interface

Run `python3 scripts/workflow-state.py <command> <repository>`. Read-only commands: index, read --id, select --id, pending --names, group-selection, recent-batches, next, history --id/--component, manifest, prune. Modifying commands: refresh, intake, process, start, advance, checkpoint, complete, finish, audit, cycle; manifest/prune modify only with --apply. Structured payloads use --input <file>. Mutations accept --expected-source-hash where applicable.

Ordinary Core metadata writes wait up to three seconds for the canonical queue writer. After acquisition, the original transaction and source guards still apply. A lock refusal preserves the current holder and returns `lock.kind` and `lock.command` alongside the existing error. Local delivery and supervised operations follow the existing acquisition policies.

Group preview uses `group-selection` with `queue: "pending"` or `queue: "prioritized"` and an exact `topic`, a nonempty unique `intake_batch_ids` list, or both filters. A list selects the union of explicit batches. A topic intersects the batch union. Preview returns `ids`, selected `tasks` including readiness, `outside_dependencies` and a `source_hash` from the inspected canonical queue. Unknown batch IDs, invalid filters and empty selections stop. `recent-batches` lists original `id`, `created_at` and `pending_ids` in reverse chronological order by recorded UTC time. An optional positive `limit` defaults to ten. Adjacent batches require explicit owner selection. The preview and list create no queue, run or worktree.

Set `view` to `"compact"` to return the same ordered IDs, source hash and outside dependency diagnostics. The response names the selected `queue`, the exact `canonical_queue` path and the registered `queue_id`, with a null ID for a legacy queue without a registry. Task rows contain IDs, titles, priorities, readiness and direct `depends_on` edges within the selection. Pending edges come from `pending_depends_on`. `"detailed"` is the default.

Intake payload: title, description, expected_behavior; optional source/context/priority/low_priority/priority_reason/root_task_id/related_task_id/relation. Owner-request intake supplies `classification: {"kind":"defect"|"other","reason":"English semantic rationale"}`. Existing programmatic callers can omit classification and retain previous defaults. `relative_priority: {"direction":"above"|"below","task_id":"P-/T-/B-uuid"}` resolves an exact open anchor to an integer and conflicts with numeric priority. Classification remains in the Pending body; the fixed metadata header remains unchanged. Each nonblank line of a description, expected behavior, context, source or priority rationale renders as a separate bullet, so a Director acceptance list keeps one bullet per criterion. Clarify understanding and duplicates before invocation.

Grouped intake supports a caller-held `intake_batch_id`, optional item `topic` and a guarded `items` envelope. Compact receipts reside under `.skill-tree/history/intake-batches/` and retain the exact original ordered Pending metadata and UTC creation time. The original batch identity supports acknowledgement recovery. Process Pending derives grouping from the actual selected Pending origins. Splits inherit source grouping. Compatible merges and explicit reuse retain original Pending IDs and an ordered deduplicated batch union. Different named topics require separate tasks. Missing legacy grouping remains absent when no source supplies a value.

Process payload: selectors; dispositions keyed by every selected P- ID with status promoted/retained/resolved and reason; tasks containing title/body/parent_pending_ids and optional key/priority/depends_on/reuse_id. Research precedes payload construction. Split outputs share Pending provenance; merges preserve every parent. Conflicting roots require clarification. A reuse_id explicitly extends provenance of a compatible existing task. Payload-local lowercase kebab-case keys identify new or reused tasks; depends_on accepts existing T- IDs and `@key` references, including forward references. Processing allocates all IDs before resolving references, adds required dependency edges, then rejects unknown keys, duplicate keys/dependencies, missing required tasks and dependency cycles before any queue/index/checkpoint write. Completed dependencies require recorded completed outcomes; cancelled outcomes never satisfy requirements. The processing receipt returns task_keys; persisted metadata contains T- IDs only.

Start uses --mode next with optional --id, or --mode all. An all-mode payload can supply `snapshot_ids`, a nonempty unique list of exact prioritized T- IDs; omission freezes the full initial Prioritized queue. Every selected root must be Ready. Selection preserves numeric priority and document tie order, includes required dependency closure and excludes unrelated roots. Invalid groups fail before state/claim/workspace creation. Mode next and --id cannot combine with `snapshot_ids`. The [run workspace contract](run-workspaces.md) supplies a start payload example. Git controllers require explicit workspace-setup and one dedicated workspace for the admitted scope. Registry commands accept --run-id for unambiguous selection; payload limits records optional task-specific budgets, operation deadlines and observed counters. Advance checkpoints the next dependency/root handoff. Checkpoint accepts phase/partial_work/stop_reason/next_action/history_refs, validation_consumed and task_budget_used_seconds. Observed retry/repair/reload counters and optional selected-task budget usage only increase. Elapsed-time and recovery-counter records provide evidence rather than authorization expiry; an explicitly justified selected-task budget remains an enforceable stop. Helpers select work and persist state; agents perform implementation and authorized validation.

Complete payload: task_id, outcome, acceptance entries with criterion/result/required/evidence, source_fingerprints, limitations, followup_ids, commits and evidence. Every recorded acceptance criterion requires pass with available matching repository-relative evidence and current stored check receipts; optional validation gaps belong in limitations. The completion writer stores successful acceptance entries in specification order. Scoped Git replay still compares the exact original request, including the supplied entry order. Scoped Git completion accepts the exact current `review_id`. The helper prepares the original commit identity before moving the branch ref and records the verified commit in the terminal outcome before task removal. Standalone Implement Next selects scoped Git completion through the `begin` operation marker. New controller starts record `implementation_operation` with the exact mode. Finish requires roots and dependencies complete and one processing pass for captured followups. Missing tasks without completion records stop execution.

Audit payload: scope, sources, findings with stable id/observation/status, checks and coverage_gaps; optional corrections/task links. Refresh manifest after metadata/audit changes. Use history queries by task identity/component; query views mark expired or changed evidence unavailable without rewriting recorded verdicts. Run cycle only after a completed orchestration iteration; unchanged task/dependency state stops further handoffs.

## Plugin invocation metadata

The [invocation contract](plugin-invocation.md#guarded-invocation-chains) owns ordered plugin execution and acceptance. Canonical schema-1 chain records reside in `.skill-tree/invocations/hc-<uuid>.json` with stable `HC-` identities, integer revisions and chain hashes. Original `HI-` attempts retain isolated actor creation, sealed public inputs, dispatch/result evidence and accepted core transitions. Chains remain separate from task definitions, clarification sessions, decision records, check receipts and controller checkpoints. Linked controllers retain chain references without widening admitted task scope.

The workflow CLI exposes `hook-start`, `hook-read`, `hook-next`, `hook-prepare`, `hook-invoke`, `hook-record`, `hook-accept`, `hook-reconcile`, `hook-resume` and `hook-pending` through the ordinary repository and structured `--input` convention. Read accepts `--id HC-<uuid>`. Existing mutations require `chain_id`, `expected_chain_hash` and `expected_chain_revision`; an existing queue also requires the inspected `expected_source_hash`. The bridge obtains trusted current proofs from the verified owned Node closure rather than caller-provided JSON proofs.

Start freezes effective configuration, occurrence order, package identities, context, mode, bounded authority and execution inputs. Preparation seals an original isolated actor attempt; invocation binds actual producer and private delivery digests. A returned result remains unaccepted until a no-change receipt or verified ordinary core incorporation/resolution advances the cursor. Each following occurrence receives the accepted current context. Chain completion supplies one readiness obligation alongside current core acceptance, checks and authorization. Source/configuration/context/policy drift, failures and unresolved originals remain visible prerequisites rather than successful results.

Explicit resume preserves frozen configuration and accepted history. Configuration adoption creates an explicitly authorized replacement chain with a guarded predecessor reference. Reconciliation remains available for original pending attempts after scope removal or revocation without recreating tasks or asserting success. Prepared, invoking and unknown attempts participate in the owned installation barrier before Future initialization. Task-free inspection and empty core-only routing create no fabricated queue or plugin obligation.

Reference-level public parameters remain separate from private resolved delivery values. Trusted in-process private provider/sink callbacks run outside the writer lock; JSON cannot install callbacks. Machine-local package/execution locators reside under `.skill-tree/local/hook-locations/` rather than portable chain metadata. Actor execution, secret resolution and owner waits remain outside writer transactions. A host supplies actual source-backed invocation evidence and sanitizes returned capture; stored state alone supplies no native Skill call, human approval or candidate-effectiveness evidence.

Current global and current-occurrence prerequisites gate business transitions before private provider callbacks and inside the writer transaction. Other-occurrence requirements remain visible without blocking valid current incorporation or rewriting accepted prefixes. Ordinary business transitions preserve the frozen configuration/watch baseline; drift requires explicit supported recovery. Associated managed operations retain live registry authority through exact project, destination and verified receipt inventory evidence. Independent standalone copies retain standalone operation, and empty optional configurations create no new hold. Completed-chain readiness still checks applicable outstanding obligations.

Completed readiness proofs use the dedicated `completed-readiness` kind and cannot substitute for ordinary business proofs. The workflow preflights exact scoped chain references outside the writer and retains an operation-local in-memory cache of current chain, locator, admitted-context and watch identities. Pure writer/commit checks reject stale or missing matching preflight without executing Node. Completed During readiness preserves accepted planning history after the draft frontier advances. Core/PR callers preserve existing selection, authority and publication gates; empty reference sets acquire no Node dependency or persistent readiness record.

## Metadata consistency checks

The repository documentation validator reads persisted manifests and indexes without refresh or checkpoint replacement. Validation checks JSON structure, repository-relative paths, canonical source-digest coverage/freshness, installed skill entrypoints/resources, task-index equality, source hashes, required dependency closure/cycles and active-run identity consistency. Invalid state requires a concrete repair; validation never resets state. A stale audit supplies a warning and never changes the recorded verdict.

Target manifests catalog repository-local installed Skill Tree packages, including provider-specific entrypoints, without consulting the source repository. Explicit manifest/queue refresh updates derived navigation while preserving active_run.

Refresh checks the persisted Future files before writing a replacement index or navigation manifest. A retained checkpoint, named state entry in the manifest, canonical run locator or workflow history establishes prior initialization. Missing expected queue or checkpoint bytes require restoration of the matching file. Refresh also stops when valid Markdown loses all previously indexed tasks without a guarded task transition. Explicit initialization and completion of the last task remain valid.

The optional `outcome_history_recorded` field in either supported checkpoint schema records the presence of outcome history. Retained run and terminal receipt completion references also establish expected history for older checkpoints. Missing or empty expected outcome history stops a refresh. The writer rechecks the queue, checkpoint, outcome ledger, manifest and consulted terminal receipts before replacement. Read-only queries remain available when surviving data permits inspection.

## Validation progress interface

`orchestration-timeline` reads exact `orchestration_ids`, exact `run_ids`, or both from a JSON payload. New orchestration events record UTC timestamps. A report can measure elapsed phase and actor handoff intervals when both endpoints are present. Preserve legacy history and label missing endpoints, host pickup, and active work as unknown. Run timing reports check intervals from applied events and exact receipts. A delivery interval spans recorded review readiness to the first verified merge event for the exact run. The matched run summary measures time from controller start to first executed check feedback, completed implementation, and a provider observation matching the same PR and merge commit. Each clock includes the measured and missing run counts, interpolated p50/p95 and the union of observed intervals. Gaps in event ordering keep initial feedback unknown. Check envelopes count distinct run, task, check and attempt identities. Orchestration rows preserve the selected context and any recorded run link.

The delegated result can include `evidence.host_timing` with `clock_id`, `dispatched_at`, `picked_up_at`, `last_progress_at`, and `finished_at`. Use only actual observed UTC milestones. Working interval overlap requires recorded pickup and finish on the same observed clock.

`orchestration-check-evidence` previews eligible check receipts for the exact `orchestration_id` and current candidate. A guarded `orchestration-checks` submission can include `reused_checks` with the review check ID, task ID, task check ID and original attempt ID. Core validates the receipt before accepting the check result. A task check may specify `fresh_review: true`, and a review frame may identify `fresh_check_ids` for review-specific freshness. Independent review and current delivery checks remain required.

Queue/index schemas 2 and 3 store `task_progress` independently of the selected controller checkpoint. Optional header fields are `validation_group_id: VG-<uuid>` and `boundary_validation: not-required|group-end|before-dependent-work`. The [validation policy](validation-policy.md) defines check ownership and timing. Minimal tasks require Goal, Touch, Validation and Acceptance; additional sections contain substantive constraints only. Validation contains one fenced JSON checks object with stable IDs and criterion mapping.

`begin` admits standalone implementation or reuses controller admission; `implemented` preserves the task and marks awaiting-validation. `prepare-check` freezes source/test, recipe, environment and group/check-set fingerprints before execution. `record-check` requires the original attempt ID, actual lane/environment, classification, matching artifacts and actual cleanup. Test lanes require nonzero expected discovery and no required skips. Static/visual lanes require matching assertions. Expected behavioral Red remains separate from a final pass. `reuse-check` deduplicates only identical compatible checks inside an admitted group. `complete` verifies stored results and matching acceptance artifacts before terminal queue/progress removal.

### Reconcile an interrupted check

Use installed `run-check <worktree> --run-id <WR> --input <request.json>` for one exact task/check. Supply `task_id`, `check_id`, and `action` as `inspect`, `run`, or `reconcile`. For `run`, supply the explicit execution `authorization`, aware `deadline_utc` and positive `cleanup_seconds`. Pass the inspected `launch_sha256` as `expected_launch_sha256` to refuse changed inputs since inspection. Reconciliation selects the exact original `attempt_id`. A deliberate retry of an unsuccessful result uses the latest `retry_attempt_id`. Core resolves the checked command from the admitted recipe. The handoff reports due checks, retained results, completed prerequisites and blocked consumers. A previously recorded acknowledgement uses the exact original attempt and returns historical evidence. Current evidence still requires the matching check, executable bytes and runner environment. Accepted receipts compare checkout-relative command paths across worktrees. Pending attempts retain the exact original native checkout and launch. The same stamp applies to task acceptance, revalidation and check reuse during review.

The launcher runs a local static or unit recipe in a dedicated process group after Core durably binds the prepared attempt. The launcher captures terminal output and retains exact evidence while the bound group is live. Core records the result after group departure. Unit success requires a recognized unittest, TAP, or Vitest JSON stdout report with nonzero discovery and all required tests passing. Browser, product, bound and other unsupported checks return the existing execution or delivery prerequisite. On an interrupted attempt, reconcile the original result or verified absence before launching again. Inspect and run responses for an attempt past the execution deadline (`deadline_utc` minus `cleanup_seconds`) report `deadline_expired`, together with the retained deadline diagnostic when the diagnostic exists. An attempt with a retained runner result reports no expiry. A cancel response and the cancel replay report the expiry only when the receipt retains a deadline diagnostic. An attempt with a verified deadline diagnostic never receives runner repair guidance. Reconcile that attempt to cancel the group; the cancelled attempt ID is never a valid `retry_attempt_id`. After cancellation, a pending newer attempt is reconciled first. Without one, the guidance names the accepted next run under a `deadline_utc` that covers the full check duration. With an earlier unsuccessful result, a run with that `retry_attempt_id` launches a fresh attempt, and a plain run replays the result while the result is still current. Without such a result, a plain run launches a fresh attempt. Each sequential check needs a separate deadline.

Use `reconcile-check <project-root> --input <request.json>` and select the original controller with `--run-id` when applicable. Every request identifies the exact `task_id`, `check_id` and prepared `attempt_id`. The read-only `inspect` action returns the original key and definition, the observed current identity and the runner binding.

When a local execution deadline expires, the runner attempts to transfer the bounded captured output during the reserved cleanup window. Group termination still runs if that transfer is incomplete. A `timed-out` runner observation carries a `deadline_diagnostic` for the exact original attempt in the canonical diagnostic directory. A deadline diagnostic supplies no check verdict. The coordinator retains a complete diagnostic that arrived before the coordinator wait expired. A verified diagnostic blocks `recover-result` for the original attempt, including a result that a helper in the group retained. After the execution deadline, only the original group leader can still call `retain-result`; a group helper is refused. Exact reconciliation still verifies group departure and records `local-execution-deadline` as the cancellation reason when the original attempt is current and the diagnostic is verified.

The launcher starts an authorized local runner in a dedicated POSIX process group. The `bind-runner` action records the launcher-reported `process_group` while the group leader is live and the prepared inputs still match. The request includes the inspected `expected_key` and `expected_definition`. The helper verifies and records the live group on the current host. A conflicting group cannot replace the binding. One local group owns at most one pending attempt.

For a local static or unit recipe with a native process binding, the terminal result uses `reconcile-check`. The bound runner or a helper in the original group calls `retain-result` when the check finishes. Include the same original key and definition, the observed `exit_code` and the executed `result` object accepted by `record-check`, with the task, check and attempt IDs supplied at the top level. The helper verifies the original group, session and leader birth, then pins the receipt and exact evidence fingerprints.

After the group exits, use `inspect` to obtain the retained `runner_result.sha256`. Use `recover-result` with the original key and definition and the retained `result_sha256`. Core checks the current inputs and evidence and records the result and reconciliation together. Replay verifies the canonical check receipt before returning the original acknowledgement. After task completion, replay requires a registered completion proof for the receipt. A live or uncertain group remains pending. Other checks retain independent progress.

The current observation can include changed recipe inputs when the retained profile inputs reproduce the original environment identity and the current key is unavailable.

After verified drift and cleanup, the `cancel` action requires the same original key and definition, exact current `observed` data and `cleanup` with a repository-relative `path` and `sha256`. The ordinary JSON artifact uses schema 1 and kind `local-process-group-cleanup`. The artifact records the task, check, attempt, run or standalone scope, original key, definition, environment identity, host, bound process group, aware `observed_at` time and `observed_live_processes` of zero. The helper checks current absence of the original group. Active groups, uncertain cleanup and unbound legacy attempts remain pending.

For a local Browser recipe without an execution binding, preparation retains the original checkout, execution session and identity-artifact fingerprints. Use attempt-specific artifact paths. An ordinary result still uses the original attempt through `record-check`. The current check and original artifact bytes must match for result recording.

When the original Browser attempt has no usable result, use `reconcile-check inspect` for the exact attempt. Send `cancel` with the original key and definition, exact current `observed` object and `cleanup` path and SHA-256. The cleanup JSON uses schema 1 and kind `browser-execution-cleanup`. Include the exact task, check, attempt, run or standalone scope, original key, definition and environment identity. Copy the inspected `browser_execution_sha256` into `execution_sha256` and record the actual aware `observed_at` time.

The cleanup `resources` object has separate `browser`, `server` and `fixture` entries. Each entry supplies a `status` of `released`, `not-started` or `not-owned`, a concrete `observation` and a nonempty `evidence` list of relative file paths and SHA-256 digests. The runtime owner records supporting artifacts as schema-1 `browser-runtime-observation` JSON with the original `attempt_id`, `execution_sha256`, aware `observed_at`, concrete `details` and `resources` mapping each observed role to the corresponding status. One observation can cover several roles. The observation follows preparation and precedes or matches the cleanup time. Original session artifacts identify execution and do not establish later cleanup. Core verifies the selected attempt and checkout, chronology, cleanup scope and artifact bytes. The runtime owner observes resource release. Registry resource claims retain the ordinary release workflow.

A valid cancellation keeps the original attempt, artifact fingerprints and exact replay receipt. Earlier results for the same check remain historical and a new explicit attempt is required. Other checks retain independent progress. Replaced or missing original identity artifacts appear as drift and prevent result recording. Cancellation can still use the retained original execution identity and independently supported cleanup. Legacy Browser attempts lacking original execution provenance, execution-bound recipes and other product lanes require the existing recovery handoff.

A native local binding also allows cancellation after verified cleanup when the original runner has no recoverable result and the check remains current. The cancellation receipt records the unavailable result. Ordinary preparation can then retry the check.

A static or unit attempt without an execution binding, `launch`, local launch, runner binding or retained runner result was never started by a Core runner. `inspect` reports `unlaunched` for that attempt. The `cancel` action then takes the original key and definition, the exact current `observed` object and `cleanup` as a nonempty text that states why no result exists. The receipt records `unlaunched-attempt-withdrawn` as the cancellation reason. The unlaunched cancellation withdraws a manually prepared check before execution, for example before an owner-approved task revision.

The owned transaction preserves the original attempt and earlier Red and result records. The distinct `cancelled-no-result` receipt closes the pending attempt and survives in `.skill-tree/history/check-reconciliations/`. Matching replay returns the original receipt. Conflicting replay and late result submission fail without changing state. Cancellation permits ordinary fresh preparation subject to the existing admission and stop rules.

`admit` explicitly rechecks profile freshness on controller resume; nested focused checks reuse the pin. `resume-task` records a resolved blocking condition and re-admits the profile without recreating the task/checkpoint or erasing observed failures. A resolution record grants no new execution authorization. `capture-foundation` retains a finding without a queue or captures/reuses one highest-open-plus-one Pending after setup. Helpers never launch a product during intake, composition or admission.

Use `admit` against the original registered worktree with the exact `--run-id` and input `{"compatible_refresh":true}` to refresh and re-admit a positively compatible stopped checkpoint. The helper prepares the exact installation generation before activating the owned transaction. An interrupted acknowledgement resumes the same recorded operation. Substantive checkpoint stops, task state and earlier check receipts remain in place. Current check identity still determines evidence reuse.

Check receipts are immutable per attempt ID. Repeated delivery recovers the original receipt; conflicting replay fails. An unresolved prepared attempt requires recovery before another control. A new Red invalidates final Green eligibility while retaining the useful Red/Green artifacts. Shared evidence validates the selected check independently of other pending obligations. Scheduler decisions require current matching immediate evidence.

Core writes the scoped task commit message as the task title and a `Skill-Tree-Task` trailer. Supply repository-required trailers such as `Co-Authored-By` in the `complete` input as `commit_trailers`, a list of up to eight distinct single-line `Token: value` entries. Core appends the entries after the `Skill-Tree-Task` trailer and refuses `Skill-Tree-Task` overrides, multi-line values and trailers for a completion without a scoped commit. A scoped task commit is created on the head recorded by `begin` as `task_git_baseline`. When another task of the same controller commits in the shared worktree first, `implemented` and `complete` refuse the moved head. Use `rebaseline-task` with the active `--run-id` and input `task_id`, `reason`, `expected_baseline_head` and `expected_head` to move the baseline. The command requires the same checkout and branch, a head that descends from the recorded baseline, no prepared task commit and no pending check attempt. The intervening commits must leave the declared `Touch` paths, recorded changed files and check sources untouched. The command records the previous head, new head, reason and intervening paths in the task progress and drops the sealed candidate. Run `implemented` again for the new review identity, then refresh stale checks and the decision frame. Full Cycle wave tasks keep the wave recovery route.

Run `completion-prose-preview` with the draft `outcome` and optional ordered `limitations` before creating an external scoped task commit. The read-only command returns `valid` and located diagnostics for the outcome field or the zero-based limitation index. Repair reported errors before committing. Core `complete` still validates the final wording and current evidence.

Product lanes require an owned execution session even when no new process launch occurs. The session supplies exact checkout, tool/build/fixture identity, identity artifacts, verified authorization/profile, operation deadline and cleanup reserve; Unity adds the pinned Editor and save/service isolation. Focused iterations reuse matching session context. Expired execution deadlines prevent new controls without invalidating already completed matching evidence. Separate observed controller, tool-wall and prerequisite-wait timings remain inside the check receipt.

`focus-maintenance` accepts an exact prioritized `task_id` and the explicit owner `instruction` for bounded infrastructure work inside an already admitted required closure. The preserved controller must remain stopped. A nested `maintenance` record owns the exact selected dependency closure, separate profile admission and static/unit-only restriction; the original run/root/current task, admission, execution stop and counters remain authoritative for the parked controller. Advance, begin, check receipts and completion operate only inside the maintenance closure. Product recipes and unrelated tasks fail closed. Finish closes only the completed maintenance scope and retains the stopped original controller. The owner instruction remains necessary; a stored scope grants no additional authorization. Intake/processing preserve an existing controller stop and capture required maintenance descendants without expanding into other roots.

`accept-revalidation` accepts current passing checks for a required completed contract selected by advance. Temporary `task_progress` entries carry `revalidation: true`; immutable terminal history owns the completed check definitions. The active run retains accepted `revalidated_checks`, without another outcome ledger or rewritten terminal record. If an older registered outcome stores acceptance in a different order, recovery requires one applied completion event for the exact queue, run, task and immutable outcome. The removed specification must match the recorded body digest, criteria, check plan and validation signature. Missing or conflicting evidence blocks revalidation. Finish rejects stale/missing required completed evidence and unresolved revalidation attempts. A blocked-task resume can clear only the execution stop owned by the same admitted task; unrelated stops remain binding. History views refresh artifact availability and source matching without changing recorded verdicts.

When completion fingerprints differ and accepted checks omit recorded paths, `next` and `advance` return a completed-contract validation handoff with an empty `checks` list and `source_review` claims. The claims contain `task_id`, the exact uncovered `sources` fingerprint map and `checks_sha256` for the accepted receipt set. Record the review as a JSON file containing the claims and any review details. A separate `accept-revalidation` call supplies `source_review` with the same `sources` and an `evidence` object containing the repository-relative `path` and inspected artifact `sha256`. Acceptance verifies the claims and hash against the same artifact bytes. The run retains the review separately from check results. Replacement check receipts clear the previous review and require current review coverage for remaining uncovered paths.

The installed `admit` command accepts `{"playwright_refresh":{"action":"preview"}}` for one exact stopped Web run selected with `--run-id` from the registered worktree. The response includes the old and new Playwright input digests, affected check IDs and `preview_sha256`.

Apply with `{"playwright_refresh":{"action":"apply","expected_preview_sha256":"<preview digest>","owner_instruction":"<direct owner approval>"}}`. Retry with the same authorization after an interrupted activation. The operation verifies the original stopped task and retains the normal revalidation frontier.

## Local delivery records

Older `pr=false`, `merge=true`, `mode=local-merge` runs retain the original implementation receipt, source and target identities, and any prepared or observed merge evidence. New target integration goes through the pull request review and fix cycle. New controller launch requires `pr: true` when `merge: true` is supplied.

Use `local-delivery-status` or `local-delivery-reconcile` with the exact run ID to inspect an original attempt. Reconciliation reads the actual target ref, exact ordered parents and expected tree. After activation from an already integrated historical target, the original target admission, retained admission, validation and completion commands remain available. An unchanged target makes the reviewed source a candidate for the PR handoff.

## Task clarification contract

The `skill-tree-clarify-tasks` operation exposes the following metadata-only interface through the bundled helper. Canonical mutable records reside in `.skill-tree/clarifications/cl-<uuid>.json` with schema 1, stable `CL-<uuid>` identity and integer revision. Records contain exact selected task IDs, source and semantic baselines, facts, rounds/questions/answers, revision evidence, confirmation, state and next action. The queue/index remain task authorities; implementation progress, run checkpoints and terminal ledgers remain separate.

Clarification commands: `clarify-start`, `clarify-read`, `clarify-round`, `clarify-answer`, `clarify-revise`, `clarify-confirm`, `clarify-resume`, `clarify-cancel` and `clarify-switch-mode`. Commands use the existing root and structured `--input` convention; read accepts `--id CL-<uuid>`. Start supplies exact unique `task_ids` and `expected_source_hash`; existing-session mutators additionally supply `session_id`, `expected_session_hash` and `expected_session_revision`. Source/session hashes are complete-content guards, not semantic identities.

Round payloads supply stable question IDs, prerequisite IDs, task/semantic-field bindings, recommendations and source facts. Answer payloads bind actual submitted Manual evidence or a validated Auto decision reference to the exact session, round, question revision and parent mode epoch. Revision payloads identify exact selected tasks, replacement content and permitted dependency changes; fixed provenance/relationship fields and optional validation metadata remain preserved. Confirmation payloads bind actual Manual owner evidence or separate Auto specification acceptance to the current exact scope and semantic fingerprints after clarity recheck. Resume reconciles drift without new selection; cancellation records the reason without asserting satisfied required interviews.

Session-only commands write only the session through the canonical writer lock. Revisions atomically update task definitions, derived index/manifest and session while preserving parked runs, claims, counters and progress. The lock snapshots session files as owned mutable inputs. Every stale/conflicting guard, invalid task/dependency or unmatched answer/confirmation rejects before mutation. Separate semantic projections cover goals, scope, exclusions, dependencies, acceptance, validation, required plugin policy and remaining substantive content; the validation signature alone supplies insufficient coverage.

## Post-processing session records

`process` freezes the inspected output proposal and current owned after-Processing configuration before the writer. The transaction publishes blocked task definitions, the task index and each matching `required-processing` CL record together. The `processing_requirements` record retains the exact configured order, scope, owned task markers, contributions, affected rechecks and registered chain identities. A matching typed task application creates the shared hold. Empty and generic-only configurations use ordinary Processing. Mixed chains preserve eligible generic occurrences in the original order. The exact source and guarded proposed output identities remain mandatory through commit.

For a new Auto processing session, `decision_authority` binds the actual selected Pending scope through `pending-scope:<comma-separated P IDs>` in selection order. The session derives the exact `task-scope:<T ID>` authority while retaining the original grant and owner-origin evidence. `decision_executor` supplies the real executor and context. Supply `codex-source-backed-context` in `capabilities` when the host can create the isolated actor, deliver the owned input and capture the actual result. Missing Auto authority or capability leaves the task visibly held. Explicit Manual retains owner answer routing.

`clarify-processing-contribute` identifies the registered `chain_id` and original `attempt_id`. The contribution uses the original `HI-` ID as `processing_contribution_id` in the `hook-accept` receipt. Registration binds the returned obligations to the shared session. Current answers and any contiguous guarded task revisions supply a verified contribution receipt for `hook-accept`. The next configured occurrence receives the actual accepted task content. Current clarity and final mode-specific acceptance remain separate from individual contribution acceptance.

`clarify-processing-recheck` names the affected `origin_binding_id`. The owned mandate binds the original configuration and current task input. Use the recorded derived event and context for the new guarded chain. `clarify-processing-adopt` uses an exact current core decision to reconcile a changed configuration while retaining the original history. All existing-session commands require the inspected queue hash, session hash and revision.

Processing of a selected required child can append the exact dependency to a parent with an exact released session. An open parent session requires completion before promotion. The same writer transaction preserves the original release receipt, appends the guarded task revision and updates the session, queue and controller admission. The parent keeps the same identity and recorded progress. Pending original invocations or checks require reconciliation before attachment. Ordinary task reuse cannot replace the parent session or provenance.

A processing confirmation decision requires the current completed obligations and clarity recheck. A new configuration or source adoption invalidates earlier Auto confirmation references. Fact-dependent Auto answer references bind the facts offered for the question. Final confirmation releases only the exact controller-owned marker and status. The release receipt binds before and after task fingerprints and the exact registered accepted chains. Earlier contribution history retains the original inputs. Current readiness verifies the accepted revision lineage and the mechanical release. Ordinary hook preparation continues to bind the live task.

## Guarded decision records

The shared `decision-governance.py` helper owns `.skill-tree/decisions/dg-<uuid>.json` records through the existing canonical writer/installation barrier. `workflow-state.py` exposes `decision-start`, `decision-read`, `decision-prepare`, `decision-record`, `decision-reconcile`, `decision-switch`, `decision-resume` and `decision-accept`. Read never creates metadata. A task-free decision creates no Future, implementation run or worktree. Existing queue mutations require the inspected `expected_source_hash`; the decision helper never loads or saves a controller.

A record freezes typed context, semantic/content identities, question/options/recommendation, mode/epoch, bounded authority, actual executor and original `DA-` attempts. Existing mutators require `decision_id`, `expected_decision_hash`, `expected_decision_revision`, `expected_mode_epoch` and `expected_context_fingerprint`. Preparation records the role and distinct actor/context. Submitted results retain actual owner or delegated origin. Significant decisions require current independent criticism; substantive disagreement retains arbitration. A new label cannot manufacture independence or erase an unsettled role.

`clarify-start` accepts separate `decision_mode`, `decision_authority` and `decision_executor` fields. Legacy sessions and the compatible state interface retain Manual defaults until separately qualified operation routing selects Auto. `clarification_decision_context` and `clarification_decision_question` derive exact parent bindings. Auto answer/confirmation payloads supply `decision_receipt: {decision_id, acceptance_digest}`. References validate live current mode, authority, purpose and semantic scope; old acceptance or a product answer cannot impersonate current specification acceptance. Explicit switching records previous policy and confirmation while preserving history. Formatting equivalence preserves semantic validity; changed semantics reopen affected acceptance.

Switching and session cancellation require original pending actors to be reconciled first. Cancelled parents reject late preparation, recording and acceptance. Original-attempt reconciliation retains exact record/attempt guards while permitting cleanup after removal of the former scope; cleanup never recreates Future or records a successful answer.

The PR adapter binds decisions to exact repository/head/base/target and review-policy identity. A decision receipt adds decision evidence without changing publication authorization, review completion, check status or external approval. State helpers validate submitted evidence; actual host delegation and automatic actor/default-mode activation require separate orchestration qualification.

## Core operation phase frames

The `decision-orchestration.py` helper owns `.skill-tree/decisions/do-<uuid>.json` frames separately from DG authority and answer records. The workflow CLI exposes `orchestration-start`, `orchestration-read`, `orchestration-next`, `orchestration-question`, actor preparation/recording/reconciliation, mode switching, decision acceptance, research, plan/accept-plan, implementation, checks, review, resolution, fixes, resume and unchanged-failure observation. The command names use the `orchestration-` prefix. Existing mutations require `orchestration_id`, `expected_orchestration_hash` and `expected_orchestration_revision`; an existing queue also requires the inspected `expected_source_hash`. Read and next-action inspection create no metadata.

Start freezes actual typed context, bounded authority, executor, mode, host capabilities and execution snapshot. New frames default to Auto; explicit Manual and stored modes remain binding. The CLI pins actual bundle/reference hashes and the owned profile digest. The owned profile is the installation profile of the worktree that the canonical run locator registers for the frame's run, or the canonical checkout profile for a frame without a registered run. A task frame without a run ID uses the one run that claims every task of the frame, or after the claims end, the run recorded on the completed outcome of every task, or else the one registered run that admitted every task. A frame whose run worktree has left the locator pins the canonical checkout profile. With a canonical run locator, the invoking root path and run selection never change the pinned profile, and implementation review verification uses the same frame-scoped profile. Without a canonical run locator, the pinned profile belongs to the invoking checkout. Changed core inputs require original-actor reconciliation and explicit resume; old plan/decision/check/review acceptance never becomes current through a source update. Phase-owned decisions bind the execution generation. Task-free frames create no queue, implementation run or worktree.

Question attachment creates one DG decision or binds an existing exact context/mode/grant/executor-owned DG identity. Actor preparation records the actual host creation event and returns `prepared_actor` with the original `attempt_id`, sealed `input`, `input_digest` and creation evidence. The host delivers the sealed input outside the writer lock, then records the matching actual returned result. A separate trusted host capture establishes actual tool observations; supplied JSON labels alone establish no native authenticity.

DG mutation and the corresponding DO frame change share one recoverable transaction. Current plans, required-check sets, source/head/base identities, review findings and individual resolutions guard phase transitions. A clean review creates no fix. A frame's ready phase never replaces actual operation validation receipts, task completion, external approval or publication authorization. Repeated unchanged obligations persist one owner question without treating new timestamps, review IDs, actor counts or repeated endorsements as progress.

## Workspace helper interface

`workspace-setup` explicitly enables the compatible run registry and optionally adopts an existing checkpoint. `runs` lists retained runs. `recover-locator` and `recover-workspace` preserve identities while resolving explicitly inspected machine-state gaps. `environment` inspects declared prerequisites without reading secrets or launching runtimes. `resource` owns exclusive runtime claims. `export-run` and `replay-events` transfer scoped semantic changes without replacing canonical queue files. The run workspace contract defines payloads and conflict behavior.


Partial Implement All closeout uses `partial-finish-preview` and `partial-finish` with an exact run ID. The partial receipt, original checkpoint, outcome references and archived progress remain historical. The live registry excludes archived runs and releases the selected task claims through the canonical writer. The exact transaction owner fences older writers during locator retirement.

## Clarification payloads

`clarify-start` accepts the exact `task_ids`, inspected `expected_source_hash` and optional `mode: explicit|required-interview`. The returned session includes `id`, integer `revision` and computed `session_hash`. `clarify-read --id CL-<uuid>` returns the current record without mutation. Every existing-session mutation supplies the following guard fields; placeholders represent exact inspected values.

```json
{
  "session_id": "CL-<uuid>",
  "expected_source_hash": "<complete-queue-sha256>",
  "expected_session_hash": "<complete-session-sha256>",
  "expected_session_revision": 1
}
```

`clarify-round` merges stable question definitions and source facts. Question IDs use lowercase kebab-case. `bindings` maps selected task IDs to semantic fields: `title`, `goal`, `scope`, `exclusions`, `dependencies`, `acceptance`, `validation`, `required_plugin_policy` or `content`. An unchanged question retains the question revision; an edited definition advances the revision and reopens affected answers. The round returns a `CR-` identity, complete independent `question_ids` frontier and matching question revisions. Dependent questions stay registered for a later round.

```json
{
  "questions": [
    {
      "id": "storage-choice",
      "text": "Which storage boundary applies?",
      "recommendation": "Keep the selected project-local boundary.",
      "prerequisites": [],
      "bindings": {"T-<uuid>": ["scope", "dependencies"]}
    },
    {
      "id": "migration-choice",
      "text": "Which migration behavior follows the storage decision?",
      "recommendation": "Preserve existing records within the selected boundary.",
      "prerequisites": ["storage-choice"],
      "bindings": {"T-<uuid>": ["acceptance", "validation"]}
    }
  ],
  "facts": [
    {
      "id": "storage-source",
      "observation": "The inspected source defines project-local storage.",
      "sources": [{"path": "src/storage.py", "sha256": "<inspected-file-sha256>"}],
      "limitations": ["Runtime behavior remains unqualified."]
    }
  ]
}
```

Source paths resolve against the caller execution checkout, independently of canonical queue routing. Stored source-origin identity and file hashes retain the inspected checkout boundary. Changed or unavailable facts block clarity/confirmation until fresh research replaces the facts. Fact `limitations` can be an empty list when supported.

`clarify-answer` requires the displayed round/question identity, exact question revision, actual submitted answer and source evidence. Evidence kind is `owner-message` or `submitted-answer`; a nonempty `reference` identifies the actual owner submission. Recommendations, defaults and elapsed waits never qualify. An exact duplicate answer returns without another session write; conflicting replay rejects mutation.

```json
{
  "round_id": "CR-<uuid>",
  "question_id": "storage-choice",
  "question_revision": 1,
  "answer": "Keep storage within the selected project.",
  "evidence": {"kind": "owner-message", "reference": "Owner message identifying the submitted storage decision."}
}
```

`clarify-revise` accepts `tasks`, a nonempty list of objects with exact selected `task_id` and optional replacement `title`, `body` or `depends_on`. Replacement `body` contains the task sections without the task heading/metadata header. Omitted fields remain preserved. Replacement dependencies are exact `T-` IDs. Fixed provenance/relationship fields and optional validation headers remain unchanged. Open prepared implementation attempts require safe recovery before revision. Invalid acceptance/check mapping, missing dependencies, cycles and unowned tasks reject the complete transaction.

A `clarify-round` payload with an empty decision frontier records the clarity rubric below. Every rubric value requires source-backed assessment; `evidence` contains concrete recheck observations. A false assessment preserves the research prerequisite. A true complete rubric with no unresolved mandatory questions permits current shared-understanding confirmation.

```json
{
  "clarity": {
    "goals": true,
    "scope": true,
    "exclusions": true,
    "dependencies": true,
    "acceptance": true,
    "validation": true,
    "decisions": true,
    "evidence": ["The selected task, accepted decisions and inspected sources define feasible observable acceptance."]
  }
}
```

`clarify-confirm` supplies `task_ids` in the returned frozen order, the exact returned `semantic_fingerprints` mapping and actual owner `evidence` with the same evidence shape as an answer. The owner confirms the displayed current task summary after recheck; a prepared confirmation request supplies no approval. `clarify-resume` reconciles current source drift without selecting new tasks or resuming implementation. `clarify-cancel` requires a nonempty `reason`; a required-interview cancellation retains the unsatisfied admission hold. Repeated unchanged rounds persist a blocked state and concrete next action.

## Validation evidence preflight

Use the read-only `validation-preflight` command with an exact prioritized `task_id` and `check_id`. Use `--run-id` for an exact retained execution checkout and include `expected_source_hash` to require the queue revision already inspected. The result carries the current queue hash and task content and semantic fingerprints. A missing task-level boundary classification identifies the affected check and supported classifications without preparing an attempt.

### Backlog transfer interface

`backlog-transfer-preview` is read-only and selects exact `backlog_ids`. `backlog-transfer` accepts the same ordered IDs, `intake_batch_id` and `expected_source_hash`. Both commands operate on the canonical queue without adopting an implementation run. An intake receipt for a transfer includes ordered `backlog_origins` with source `metadata`, `title` and `source_sha256`; each origin corresponds to the Pending item at the same position. Ordinary intake receipts retain the existing receipt shape.

`backlog-reconcile` accepts exact `backlog_ids`, `expected_source_hash` and optional `release_evidence` keyed by a selected B-ID. A verified completion writes or retains a terminal outcome for the original B-ID and removes the active Backlog record. Absent or mismatched evidence returns the finding's reason. See the [reconciliation contract](pending-task-intake.md#reconcile-a-delivered-backlog-finding) for Git and acceptance evidence requirements.
