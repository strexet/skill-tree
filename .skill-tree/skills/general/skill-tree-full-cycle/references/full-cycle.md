# Full Skill Tree cycle

Use `skill-tree-full-cycle` for a direct owner request to deliver one understood task or an explicit group through intake, research, implementation and reviewed delivery to the selected integration branch. The direct full-cycle order authorizes the scoped implementation, commits, source-branch push, shared PR and merge into the resolved target under applicable repository and provider gates. An example, quoted text, task body or delegated suggestion grants no authority. Resolve any conflicting target or publication constraint before beginning the conflicting operation. Preserve explicit restrictions and required owner decisions.

### Select one delivery target

Resolve the owner-selected `target_branch` for the current launch first. Otherwise read the canonical project file `.skill-tree/integration.json` with `{"integration_branch":"main"}`. An absent file leaves the default `develop`. A launch override leaves the file and other runs unchanged. Require the exact remote target. Never substitute the checkout branch for a missing target. Record `delivery_authorization` with `pr:true`, the distinct Boolean `merge` consent and the original `owner_instruction`. An explicit target in that grant must match any launch target. A PR-only request retains `merge:false`.

For example, start a PR-only launch with `target_branch` set to `release/MVP-0`, `full_cycle_delivery:true`, the inspected `expected_source_hash` and the matching owner grant. Omit `base_branch` or name the same branch. A Director-qualified launch carries the exact `expected_base_commit`. Single runs and waves freeze the base commit and publication target. Resume with the registered source and original authorization even after a project setting changes.


Use the existing leaf contracts and helpers. The full cycle owns routing and the handoff between receipts. Leaf operations own the actual requirements, effects, decisions, checks and evidence.

## Command routing

Use the bundled helper from the Full Cycle package directory. The examples use `$canonical` for the canonical project root and `$worktree` for the exact registered checkout. Run only the commands required at the current stage.

Start the `before` hook with `kind: "request"` and the original `instruction`. Keep any P-IDs in the instruction text and omit `pending_ids` from the request context. For Pending processing, use `kind: "pending"` with the distinct selected `pending_ids`. The `during` and `after` hooks use the admitted controller context with the run ID and selected `task_ids`.

Hook commands use the invocation chain. Omit `--standalone` on both commands.

```sh
python3 scripts/workflow-state.py hook-start "$canonical" --input before.json
```

Example input for `before.json`. Replace the queue digest, original instruction, identities, decision limits and evidence with verified values from the actual invocation. Each new event requires a distinct `event.id`. A retry preserves the event ID. The example grants no real authority.

```json
{
  "request_id": "example-cycle-before",
  "context": {"kind":"request","id":"example-cycle","instruction":"Run Full Cycle for the selected group."},
  "event": {"id":"example-before","operation":"skill-tree-full-cycle","anchor":"before"},
  "executor": {"id":"controller","context_id":"example-session"},
  "mode": "auto",
  "authority": {
    "id":"example-order","revision":1,"context_id":"example-cycle",
    "allowed_kinds":["technical","specification-acceptance"],
    "constraints":["Only the selected group and the approved target."],
    "evidence":{"kind":"owner-message","reference":"Example request for the selected group."}
  },
  "expected_source_hash": "0000000000000000000000000000000000000000000000000000000000000000"
}
```

A completed `noop` needs no follow-up. For a recorded chain, supply the returned chain ID as `chain_id` in `next.json` and follow the current action before continuing.

```sh
python3 scripts/workflow-state.py hook-next "$canonical" --input next.json
```

For a linked controller use the installed helper even when the worktree lacks a local skills directory. From the canonical Full Cycle package directory save the absolute helper path before changing directories. Pass the registered checkout as the project argument to both controller hooks. Use the same checkout for any matching `hook-next` calls.

```sh
helper="$PWD/scripts/workflow-state.py"
python3 "$helper" hook-start "$worktree" --run-id "$run_id" --input during.json
# After finish, before retiring the checkout
python3 "$helper" hook-start "$worktree" --run-id "$run_id" --input after.json
```

Derive each input from the authorized before event. Give each request and event a new ID, refresh the queue hash and set the matching anchor to `during` or `after`. Replace the context with `{"kind":"controller","id":"WR-…","run_id":"WR-…","task_ids":["T-…"]}` using the exact controller and task IDs. Bind the authority context to the same controller. Keep the original scope. A completed no-op requires no follow-up. For exclusive resources see [concurrency and publication](run-workspaces.md#concurrency-and-publication).

Use `task-status` with either one `--id` or a request file supplied via `--input`. Omit `--standalone` for `clarify-start`. After source corrections reconcile pending attempts, use `implemented` for the current candidate and resume the existing decision with `orchestration-resume` and the new identity. Follow the returned checks and review phase. Preserve prior evidence and repeat any invalidated checks.


For a new group, use `--standalone` for intake, processing and initial launch. Inspect the preflight result and obtain plan acceptance before applying the same proposal with the reviewed digest. The group launch requires the approved snapshot and delivery authorization. Reuse existing receipts on resume.

```sh
python3 scripts/workflow-state.py intake "$canonical" --standalone --input intake.json
python3 scripts/workflow-state.py process "$canonical" --standalone --preflight --input process.json
python3 scripts/workflow-state.py process "$canonical" --standalone --proposal-sha256 "$proposal_sha256" --input process.json
python3 scripts/workflow-state.py start "$canonical" --standalone --mode all --input start.json
```

After registration, use the returned `WR-` identity as `$run_id`. Run selection is case-sensitive. Copy the exact ID from `runs` instead of deriving an ID from a directory name. For the [owner update](decision-governance.md#visible-owner-handoff), name the run from the selected task or group. Read the subject of the recorded `workspace.base_commit` before mentioning the starting commit. Run profile preparation only for a pending profile handoff. Continue the same run with `advance`. Never combine `--run-id` with `--standalone`.

```sh
python3 scripts/workflow-state.py prepare-worktree-profile "$worktree" --run-id "$run_id"
python3 scripts/workflow-state.py advance "$worktree" --run-id "$run_id"
```

### Processing hook contexts

Use the installed Processing helper for `hook-start` with operation `skill-tree-process-future-pending`. Supply the event, request ID, executor, authority, mode and current queue hash as in the [plugin contract](plugin-invocation.md). Give each context a stable `id`. Invoke each hook at the corresponding boundary without `--standalone`.

The following examples show the context fields for two selected Pending items. Replace `$p1` and `$p2` with the exact selected P-IDs. The `before` example uses anchor `before`. For anchor `after`, choose one of the two remaining examples. Here `$t1` came from `$p1` and `$t2` came from `$p2`.

~~~json
{
  "before": {"kind":"pending","pending_ids":["$p1","$p2"]},
  "group": {"kind":"task-group","task_ids":["$t1","$t2"],"pending_ids":["$p1","$p2"]},
  "single": {"kind":"task","task_ids":["$t1"],"pending_ids":["$p1"]}
}
~~~

Read task IDs from the successful processing receipt's `created_ids` and `reused_ids`. Keep only actual Pending parents of the tasks selected for the event. One task can have several parents and still uses `task`. Use `task-group` for several tasks. A selection with no produced task supplies no task IDs.

For the Processing plan, derive the fingerprints of the exact selected items with the workflow helper's `actual_hook_context(store, {"id": context_id, "kind": "pending", "purpose": "processing", "pending_ids": selected_ids})`. The whole queue digest belongs in `expected_source_hash`. Bind `plan_digest` to the preflight `proposal_sha256`. Rebuild the selection and repeat preflight if the selected fingerprints change before actor dispatch or acceptance.

## Start with existing Ready tasks

For an explicit selection of Ready tasks, skip intake and processing. Run `scripts/workflow-state.py ready-cycle-preview <canonical-root> --input <selection.json>` with `{"task_ids":["T-…"],"target_branch":"release/MVP-0"}`. The branch is optional. In a Director workspace, preview `project-route` for `skill-tree-full-cycle` with the registered project and exact `task_ids`. Read the same selection from `full_cycle`. Review the queue, selected roots, required dependencies and target. Keep new intake and existing IDs in separate requests.

For a co-located Director, retain the returned `director_ready` binding to the registered project, queue and permitted effects. Use the returned `start` object unchanged and add the owner-approved `delivery_authorization`. Run `start <canonical-root> --standalone --mode next --id <selector> --input <launch.json>` for one root. For a group use `--mode all` with the supplied snapshot and omit `--id`. One isolated controller delivers the group through one publication. The preview grants no publication authority. A changed queue, task claim or selection requires a new preview. Continue with the frozen group.

## Capture and research new requests

1. Read the [intake contract](pending-task-intake.md), [future workflow](future-workflow.md), [controller contract](orchestration.md), [run workspace contract](run-workspaces.md) and [PR review cycle](pr-review-cycle.md). Resolve the canonical queue and original owner request. Establish the exact task boundaries and repository before mutation.
2. Use Add Pending for the original request. Use `scripts/workflow-state.py intake <canonical-root> --standalone --input <intake.json>` to keep the new request outside existing controllers. Capture each understood item once under one caller-held `IB-` identity, with the current queue source hash. Retain the intake identity and exact Pending IDs. Resume from the owned intake receipt after an uncertain intake result.
3. Use Process Pending with the exact outstanding Pending IDs from the intake receipt and the inspected queue hash. Research the current sources and record each disposition. Apply the researched result with `scripts/workflow-state.py process <canonical-root> --standalone --proposal-sha256 <reviewed-digest> --input <process.json>`. Retain the processing receipt, including the exact created or reused prioritized IDs, in the resumable handoff. A retained item or blocked prioritized item holds the group. Review explicit reuse of an existing task against the authorized scope before admission. Prioritized group search can help reconcile provenance, but a shared batch or topic alone cannot define the implementation scope.
4. If a processing response is missing, reconcile the actual Pending rows, prioritized provenance and any retained processing receipts. Continue only when all original dispositions and exact output identities are established. A missing Pending row gives no proof of resolution. Avoid replaying processing for already promoted or resolved items. If research verifies that the entire request is already satisfied, report the recorded dispositions and close the delivery without creating an empty PR.

### Continue a partitioned Director intake

Use the registered project route for `skill-tree-full-cycle` with an exact `full_cycle` input containing `intake_batch_id`, ordered `items` and `full_cycle_partition`. The partition contains ordered `primary` and `deferred` lists of exact item keys. Each intake item appears once. A primary item requires closure within the approved scope before processing.

Freeze the reviewed child in the Director plan and authorize the exact intake and primary process effects. The original canonical batch receipt records the ordered Pending IDs for both partitions. After the exact process acknowledgement, use `verify-intake` on the original assignment to recover the original partition and the verified `full_cycle_primary.task_ids`. Reuse the original IDs and receipts on retry or resume.

Continue at implementation with only the exact prioritized IDs produced from the verified primary Pending IDs. The existing owner requirement applies to the selected implementation and delivery scope. Later work requires a separate authorized selection of the deferred Pending IDs.

## Implement the frozen group

After a host restart, inspect the current controller, task and dependency before running another check. Use `run-check` with action `inspect` on the selected task and check. Reuse a current recorded pass. Reconcile an outstanding attempt by the original attempt ID before retrying. Wait for group departure and verify any retained result. A cancellation or a diagnostic supplies no passing verdict. After diagnosis, select only the latest failed receipt for an explicit retry. Include setup and cleanup in the inspected deadline limit.

1. Use Work Through Next with the exact prioritized ID for a single root. For several roots, use Implement All with the exact `snapshot_ids` and inspected queue hash. The recorded snapshot contains only the approved roots and the controller admits the required dependency closure. Report out-of-group required dependencies and establish authority before work that would expand the request. Defer unrelated work and preserve any existing queue or run.
2. Use one isolated registered run and one source branch from the current remote target. Use `workspace-setup` if needed under the run workspace contract, then use `start --standalone` with the exact selector or snapshot. Choose a descriptive `branch` for the whole scope using the [branch naming rule](run-workspaces.md#name-a-new-branch). Supply `full_cycle_delivery: true` on the Full Cycle remote launch. Use `implementation_operation: "work-through-next"` for one root or `"implement-all"` for a snapshot to enable reviewed Core commits. Follow the returned commit model. For the Core model, call `begin` before changes, submit exact paths to `implemented` and review the returned candidate before `complete`. Preserve the combined source commit handoff on an existing external-commit run. Both routes require final qualification.

   On a directed launch, give the selected assignment an explicit `delivery` grant at `run-start` with `full_cycle_delivery:true`. The Director binds the target, remote and separate merge permission. Never supply delivery grants in `run-dispatch` request JSON. Set `branch` under the [branch naming rule](run-workspaces.md#name-a-new-branch) for the entire change, for example `bugfix/restore-login`. Keep tool names and task identifiers out of branch prefixes. Retain the exact run ID. Record the original direct authorization for the selected repository and target in `delivery_authorization` when starting the run. On resume, verify the exact run and workspace before claiming work or creating another branch.
3. Advance the admitted controller through every scoped root and required dependency. Give the executor the current `worker_brief` from the implementation handoff. Prepare the exact worker check attempt before execution. Keep coordinator-owned boundary checks and publication suites in the declared validation phases. Use the normal leaf planning, checks, review and acceptance. Resolve required stops at the recorded checkpoint. Finish implementation only when the controller reports current acceptance for the entire admitted scope.

### Withdraw standalone work

Record the owner decision for each withdrawn task with `complete`. Supply the exact `task_id`, a nonempty `outcome` explaining the reason and the applicable disposition `cancelled`, `superseded` or `merged`. For example, a replacement request can retire an admitted task with the following payload.

```json
{"task_id":"T-<uuid>","disposition":"superseded","outcome":"The owner replaced the proposed change."}
```

Use the selected worktree for task outcomes and finish. Repeat the first command with a separate payload for each withdrawal. Inspect the checkpoint with `read` when needed.

```sh
python3 scripts/workflow-state.py complete "$worktree" --run-id "$run_id" --input withdrawal.json
python3 scripts/workflow-state.py read "$worktree" --run-id "$run_id"
python3 scripts/workflow-state.py finish "$worktree" --run-id "$run_id"
```

After a conflicting or interrupted `finish`, read the exact registered run first. Compare the original grant, target, admitted scope and completed checkpoint with `.skill-tree/history/runs/run-<lowercase-run-id>.json`. Verify one matching outcome per terminal task and released claims. Before publication, `finish` with the original `--run-id` can return the unchanged completed receipt after current checks. No replacement history or new publication authority follows. Stop on missing or conflicting evidence. Reconcile an existing publication by the original publication ID.

All roots and required descendants need terminal outcomes. A withdrawn prerequisite cannot satisfy a dependency for completion. In a mixed run, continue the ordinary implementation, source checks, acceptance and delivery for completed work. Follow the [check reconciliation steps](workflow-metadata.md#reconcile-an-interrupted-check) for a reported attempt. Recover a prepared task commit with the original `complete` request before withdrawal.

When the standalone run has no completed work or new commits, `finish` records `implementation: withdrawn`, releases claims and writes the run summary without publishing. For the withdrawn result only, leave the checkout and run cleanup from the canonical project.

```sh
python3 scripts/workflow-state.py cleanup-worktree "$canonical" --run-id "$run_id"
```

[Worktree cleanup](run-workspaces.md#withdrawn-worktree-cleanup) checks the branch against the recorded base and reports extra commits. A deferred result preserves work for inspection. The sole directed cancellation route retains the dedicated child receipt.

### Automatic selection for a direct Full Cycle

Start an exact multi-root Full Cycle normally. Core chooses a width under the queue writer. Read `parallel_decision` on the registered controller. One slot means ordinary serial work. Two or more slots activate the existing isolated worker protocol. On `advance`, dispatch the independent actors in `wave.selected` before local implementation. Use the exact supplied checkout, generation, paths and base. Give each actor the common `shared_context` once per revision plus the task definition, checks and selected inputs. Recheck the actor model and effort against the admitted context before dispatch. Stop on a mismatch. A host without isolated actors continues sequential work before making assignments. Never manufacture a worker receipt.

The trusted project file `.skill-tree/config/parallel.json` accepts the following settings. Treat changes as project policy decisions. Do not copy fixture evidence into an actual project.

- `auto_split` and `standing_approval` default to true within a direct exact Full Cycle grant. Either false disables automatic splitting. Neither grants implementation, extra tasks, remote access or publication. A specific explicit two-slot selection uses the same scheduler.
- `worker_cap` and `slots` are integers from one to eight. The smaller limit applies, with an upper bound of eight. Missing observations or fewer than three tasks leave ordinary execution unchanged.
- `context` identifies the approved workload class, project revision policy, check set, model effort, review settings and host. `model` names the active model. Change the context on material drift. `shared_inputs` lists concrete repository files containing decisions. Review the project attestation before admitting measurements. Core checks field consistency and pins the policy bytes and decision hashes. Independent provider totals and the authenticity of the project attestation remain host responsibilities.
- `observations` holds complete matched rows for the applicable context and group size. Each row carries `kind` equal to `observed`, `complete` equal to true, a unique receipt reference, a pair identifier, the base Git object ID, cohort SHA-256, context, model and `review` equal to `full`. Use keys `receipt`, `pair`, `base`, `cohort`, `context`, `model`, `tasks`, `width`, `seconds`, `tokens`, `findings`, `postmerge`, `horizon_days`, `review_seconds` and `resolution_seconds`. Each pair shares one sequential control across the compared widths. Seconds and tokens include all attempts. Unknown counters cannot qualify a width.
- `mergeable` maps an exact file path to a mapping from task ID to unique level-two heading text. Only flat LF-terminated UTF-8 sections with simple ASCII headings qualify. Keep the concrete file in Touch. Full-file check inputs, generated outputs, ambiguous headings or shared resources still conflict. The worker may edit only the body. Core reconstructs the changed body over the current coordinator tree in a private index and verifies exact integrated blobs before acceptance. Resolve same-section conflicts by rechecking and retrying against the new base. Require full validation of the combined result.

An optional `observation` on `record` has an evidence `reference` and nonnegative integer or null `tokens` and `findings`. Keep unavailable counters null. Group receipts retain width comparisons, task IDs, generations, timestamps, context digest, resolution time and reviewed tree. Confirm cleanup for each automatic worker. For a failed worker supply a concrete cause in the cleanup event and request retry. The Ready definition remains in the original guarded snapshot. Other eligible workers take priority. Failed dependencies stay held. Preserve the existing controller if shared decisions change, reconcile original attempts and restore the reviewed context or obtain fresh authorization for a replacement. No partial publication follows from retry.

Keep the full subgroup checks and reviews until comparative evidence independently qualifies lighter review. Serial incorporation uses the normal leaf acceptance. Run one final review and fix cycle on the combined head including the configured bot, then every required final suite check. Use the original target and one coordinator PR. A changed target requires fresh integration and review.

### Explicit isolated task wave

For an explicitly approved same-project wave with at least two exact Ready roots, include `"full_cycle_wave": {"slots": 2}` in the original Full Cycle Start input. Keep the exact `snapshot_ids`, queue hash and original publication authorization. The controller owns the complete scope, coordinator branch and single PR.

Use `worker-handoff` with `{"action":"wave-preview"}` from the coordinator. Create each selected worker worktree at the supplied path and base, outside the writer. Send the exact slot, generation, task, paths and shared inputs through `assign`. Launch independent host actors for the assigned scopes. Resource-owning workers require a dedicated native process group passed to `bind-worker` before work begins. Functional dependencies, overlapping paths and validation inputs, and exclusive resources hold affected tasks. Request a fresh preview when a slot becomes available.

Record each checked worker commit and artifact using `record`. After observing host cleanup, use `close-worker` to release reserved resources. Provide `cleanup_evidence` with kind `host-worker-terminated`, a traceable host event, the original worker ID, slot, generation and result digest. Resource release also verifies departure of the bound group. A genuinely unused assignment may supply `host-worker-unused` with no bound runner or result. Set `retry: true` after a failed or cancelled worker, preserve the original evidence and request a new wave preview. Review the exact worker commit, changed tree and task definition. Advance to the selected task and begin the normal leaf before `incorporate`. Supply the current coordinator head, `result_sha256` and exact worker review ID with the worker identity, slot and generation. The coordinator checks and reviews the incorporated result through the ordinary leaf acceptance and commits the accepted task. Resume an interrupted incorporation with the same request. Use `supersede-worker` with the original cleanup digest when inputs drift after cleanup and before incorporation. After acceptance, advance the wave. Finish through the original Full Cycle publication.

## Recheck prerequisites before consumer validation

Inspect the complete `implemented` response before preparing a consumer check or recording a review. When `next_action` equals `advance`, the empty checks list signals a hold. Keep the same run and checkout. Run `advance` and follow the current selection even when the due prerequisite changes. Review required source changes and the results of due checks. Use `accept-revalidation` for the selected completed task, then repeat `advance`. Resume consumer validation only after the controller selects the consumer again. Inspect current evidence before `complete`.

When a queue or publication writer remains busy after the bounded wait, keep the lock. After release inspect the checkpoint, original receipts and current selection. Resume only the outstanding transition. Preserve accepted results.

## Review and merge one PR

For a negative control, select the final fixture inputs and execution route before `prepare-check`. Run the selected control against the original behavior. Record the observed failure with `record-check` only for the matching attempt and inputs. A fixture edit or route change requires a fresh attempt and fresh evidence.

Reconcile the original attempt before retrying. Use `reconcile-check` with action `inspect` and the original task, check, attempt and run IDs. For an `unlaunched` attempt without a result, use `cancel` with the inspected key, definition, exact `observed` data and the actual cleanup reason. For a live runner, follow the original runner handoff through termination and verified cleanup. Recover a matching retained result when available. Follow the [check reconciliation contract](workflow-metadata.md) before preparing another attempt.

Run an exact eligible local task or completed-prerequisite check with installed `run-check` and the original run ID. The handoff names the due check and affected consumers. Reconcile the original attempt before retrying, and accept current completed-contract revalidation through the existing Core gate. Product and bound checks use the existing execution and evidence handoffs.

Run `completion-prose-preview` on the draft outcome and limitations before an external scoped commit. Resolve the located prose errors before creating the commit. Confirm current acceptance and evidence through `complete`.

After validation and immediately before aggregate controller review, inspect the current canonical queue and the original run. Compare the frozen task IDs, required dependencies, completion receipts and current check inputs with the reviewed scope. If only unrelated work changed, preserve the other runs and use the newly inspected `expected_source_hash` for the same controller. If any scoped input changed, reassess the affected work and repeat the required checks before review. A stale write requires another inspection. Never replace the hash blindly or restart the controller to bypass the guard.

1. Review the actual change set for the whole admitted scope and commit only scoped changes. Begin PR preflight only after implementation finishes. Bind the original direct owner grant to the exact source branch, remote and frozen target. Pass the original owner instruction as `instruction` with `instruction_origin: "owner"`, the frozen `target_branch` and approved `merge` flag to the PR helper when the original direct full-cycle order grants the full path. Preserve the matching normalized authorization in the run and on each resumed review command. Recover an existing matching publication or PR identity before any retry.
2. Use the [review round preparation](pr-review-cycle.md#start-every-review-round) before the first review and every resumed or post-fix round. Synchronize and verify the source branch when the exact remote target is missing from the PR head. Review the combined current diff and current discussions, checks and approval policy. Resolve findings in the same branch with focused regression checks. Declare the applicable committed local final suite for the original publication and bind the checks to the exact combined diff in the review. Use the [final validation phase](pr-review-cycle.md#focused-review-and-final-validation) after code review converges. If final validation fails, fix the affected behavior, re-review the current candidate and rerun the final suite. Keep the PR scope and target stable. Missing, failing or stale final evidence holds readiness and fresh merge preparation.
3. Merge through the existing guarded provider path only after current readiness, checks, required approvals and merge authorization all pass. Record the provider-confirmed merge and merge commit. Recover an uncertain provider operation against actual provider state and the original operation receipt before attempting a retry. A change of target or scope needs the appropriate direct owner instruction.

### Add work to an open Full Cycle

Use `scripts/workflow-state.py extend-cycle <source-checkout> --run-id <WR-id> --input <request.json>` on an explicit owner request. Begin with `action: "preview"`, the current queue `expected_source_hash`, the original `instruction`, `owner_evidence` containing `kind: "owner-message"` and a traceable `reference`, and one nonempty list of exact `task_ids` or `pending_ids`. Keep the original base, branch, remote and merge limit. A directed assignment has a fixed scope and needs a new Director approval before additional work.

For `processing-required`, use ordinary Process Pending for the returned selectors. Preserve the owner selection. Preview again with the original Pending IDs, updated queue hash and the exact `processing_run_id` for the promoted Ready roots. A split or disputed selection requires a new review. For an attached open PR, supply the existing `publication_id` and the current `provider_policy` from PR handoff. Inspect the returned source revision, target, task IDs and required dependencies. Confirm the same request with `action: "apply"` and `expected_extension_sha256` set to the preview digest. Repeat the exact confirmation after interruption.

Continue with `advance` on the same registered checkout and controller ID. The expanded snapshot retains prior outcomes and publication evidence. Complete and review the combined change set at the new source head. An earlier review or validation result alone cannot authorize integration. Closed or merged PRs require separate work.

### Resume an existing open publication

When the Full Cycle already has an open PR, reuse the original publication ID and exact source checkout. Prepare the review round and reconcile current Git identities before the installed [PR handoff](pr-review-cycle.md#prepare-the-handoff-for-an-existing-open-pr). Use the prepared `observe` input and resume the recorded review phase. Reconcile any prepared external operation with the original request and provider evidence before retrying. A moved head or base requires the ordinary current-provider reconciliation first.

## Bindings and stops

Use the installed [plugin invocation contract](plugin-invocation.md) for matching full-cycle bindings. Run the full-cycle `before` phase against the original request before intake, `during` against the frozen controller before source changes, and `after` against the finished controller before publication. Use the exact selected roots for the controller context. Authorized dependency additions keep the roots stable but can change the context fingerprint. Reconcile affected hooks through the guarded requalification or replacement path before controller completion. For an already-satisfied batch, run the remaining full-cycle phases against the original request and verified disposition evidence before reporting completion. Revalidate scope and acceptance after any incorporated contribution. Each leaf owns the bindings and decision frames configured for the leaf operation. Use the leaf's owned installed package for configured leaf bindings. If a required leaf package or actor is unavailable, keep the current checkpoint and report the prerequisite. A selected-only installation with empty matching leaf configuration can use the bundled core contracts and helpers.

At a stop, retain the batch and exact Pending and prioritized IDs, the established dispositions, the current run or publication identity when available, the blocker, and the next safe action. Follow the [visible owner handoff](decision-governance.md#visible-owner-handoff). Ask the exact outstanding question in the ordinary reply. An external wait names the condition and the next check. Resume the same stage and scope after resolution. A short direct continuation reply can select the one offered next action within recorded authority. Required answers still need explicit input, and external approvals still need provider confirmation.

Report the accepted task scope, validation, shared PR and confirmed merge, or the exact remaining prerequisite and checkpoint.

## Scoped observations

The optional local readers in the Full Cycle package can show the current selection, the entire frozen dependency inventory and the original evidence behind a compact result. Use task-status for one exact ID and group-work for the admitted run. Expand required task text, questions, checks and review material before a decision. Keep owner updates and independent decisions. A cached result or a model recommendation grants no permission to change scope, skip a check, publish or retry an uncertain effect.

## Read controller handoffs

The Ready preview lists open prerequisites in `required_dependency_ids` and accepted dependencies in `completed_dependency_ids`. Both sets participate in admission. Completed dependencies still require current source and validation evidence.

For a pending attempt, run `reconcile-check` with `action: inspect` and the original `task_id`, `check_id` and `attempt_id`. Recover an available result. For a verified cancellation only, pass the same identities with `action: cancel`, the returned `expected_key`, `expected_definition` and full `observed` object, plus the required `cleanup` evidence. See [check reconciliation](workflow-metadata.md). A runner with no launch requires an accurate withdrawal reason.

After the final due check, use `accept-revalidation` with the exact `task_id`, then advance. A separate `source_review` handoff requires inspection of the uncovered sources. Preserve the supplied task ID, sources and checks digest in a JSON report. Submit the exact `source_review.sources` and a `source_review.evidence` pointer containing the report path and SHA-256 through `accept-revalidation`. A successful check alone cannot substitute for acceptance. A check re-run on a finished run follows the same rule. The `revalidation` object in the `prepare-check` and `record-check` responses names the exact `accept-revalidation` command, and `cleanup-worktree` defers until acceptance. For a worktree already retired with an open revalidation, use `withdraw-retired-revalidation` from Run Workspaces and Shared Queue.

### Owner changes the receiving branch of an existing run

Use the explicit `run-retarget-preview` / `run-retarget-apply` transition in Run Workspaces and Shared Queue, not a new run or checkpoint rewrite. Retain the launch base and original authorization. Present the exact current-target evidence and impact to the owner, require a rationale and digest-bound approval, and request a separate exact new-target effect grant if publication or merge is needed. A metadata transition grants no Git or provider effect and never records delivery. Reconcile and revalidate the retained source and task evidence against the effective target before resuming the relevant delivery gate. An existing externally merged PR requires verified ancestry or equivalent task coverage, not another simulated merge.

After an approved target transition, run the exact `run-retarget-reconcile-preview` and `run-retarget-reconcile-apply` handoffs from Run Workspaces and Shared Queue. Resume a stopped implementation only after the reconciled source remains a descendant of the retained launch and accepted candidate. The selected effective target and separate grant determine PR readiness, not a mutable project default. Existing completed task evidence retains the original receipt identity and requires current verification before readiness. Reconcile the same current open PR against provider head and base, then repeat target-scoped review and required final checks rather than assigning the old review to the new target. For a moved target OID use the explicit owner-approved target refresh. Unsupported divergent, local-merge, maintenance, wave and dispatched Director cases remain blocked; preserve the source checkout and report the exact recovery requirement.

When exact accepted work is already delivered externally on the approved effective branch, use `record-external-delivery` with the current retarget receipt digest and verified actual integration commit or retained receiving publication. Do not invoke a simulated merge or reuse the original target approval as a provider merge grant. Require every accepted completed task against the independent original completion receipt and approved task evidence, with live receiving ancestry reobserved under the effective target lock before closing the original run. Follow the ordinary guarded cleanup and any original publication archive requirement; external delivery never implies a new provider effect.

### Measure before admitting a width

Run `python3 .skill-tree/scripts/measure-waves.py --history .skill-tree/history` in the source repository. History counts completed all-mode groups with no recorded wave, identical selected and completed sets and exact accepted outcome references. Elapsed time includes pauses and ends at implementation finish. A local sample of 86 groups (552 tasks) gave a median of 526.12 seconds per task across groups, ranging from 28.58 to 19,282.44. The absence of a wave receipt cannot exclude informal concurrency. The observations lack paired usage and postmerge attribution.

Four rotations of eight deterministic edits started from the same Git commit. All 16 runs produced the identical checked tree with zero conflicts. Seconds include worker checkout, execution, checks, serial cherry-picks, combined verification and cleanup. The single-worker arm also uses isolated checkouts.

| Workers | Wall median | Observed range | Integration median | Combined check median |
| --- | --- | --- | --- | --- |
| 1 | 1.531 | 1.426–1.792 | 0.192 | 0.074 |
| 2 | 1.060 | 0.958–1.133 | 0.197 | 0.073 |
| 4 | 0.866 | 0.783–0.901 | 0.191 | 0.072 |
| 8 | 0.783 | 0.737–0.958 | 0.194 | 0.074 |

The four and eight worker ranges overlap. The replay has no model, human review, conflict resolution sample or postmerge window. Token cost per task, review cost and confirmed defect rates remain unknown. No production width or lighter review qualifies from the sample.

For production, retain trusted project observations of every attempt, including failures, retries, preparation, review, conflict resolution and final checks. Rotate order across matched cold and warm runs. Reconcile disjoint request totals across coordinator and workers before marking a row complete. Divide total tokens by the identical accepted task count for per-task cost. Hold model, effort, review policy, base, ordered task definitions, checks and output obligations fixed within each pair. Deduplicate confirmed findings by underlying defect separately at final review and over an equal completed postmerge window. Unattributed usage, censored windows or missing failure records invalidate the pair. Keep raw records private.

The conservative admission rule requires at least three independent pairs, positive end-to-end savings in every pair, at most 20 percent token overhead and no increase in either finding count in any pair. Prefer the largest worst-case saving. The minimum evidence policy provides a conservative cutoff, without a statistical assurance claim. Report an overrun and obtain an explicit owner decision before changing that limit. An eight-task win establishes no break-even point at another size. Single tasks and pairs keep sequential defaults.

### Safety arguments and limits

- Intersecting every assignment with the frozen roots and recomputing eligibility inside the writer bounds the union by the grant. Two workers reading the same earlier preview can otherwise claim one task twice.
- If complete write sets are disjoint from sibling writes and reads, each transition preserves every sibling input. Swapping adjacent independent transitions preserves the result, so induction gives a serial order. The proof assumes declared effects and resource isolation. Disjoint edits can still change a schema and the corresponding reader incompatibly. A clean merge alone supplies no semantic proof.
- Generation, actor and checkout checks distinguish a retried slot. A stale completion could otherwise release a successor's resource. A lost acknowledgement after applying a patch requires comparing exact trees and recovering the prepared receipt.
- A changed shared decision invalidates every relying result even if the worker edited an unrelated file. A context summary truncated to twelve paths can miss the thirteenth changed contract.
- Classify each admitted identity once as accepted, open for retry or held. An unfinished prerequisite keeps all dependents outside the accepted set. A stopped worker alone proves neither failure cleanup nor permission to publish a subset.
- Equal timings with one unmetered worker can hide arbitrary token overhead. A shorter follow-up can hide late regressions. Neither comparison qualifies.
- The coordinator alone owns the target grant. A review of one worker cannot cover a subsequent sibling or target change. Recheck the combined candidate, head and base at publication.
