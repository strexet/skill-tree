# Controlled updates

## Parent folders of Director workspaces

For a dedicated service in `.skill-tree/.director`, update the workspace with the service. Run the coordinator from the verified 1.0.5 release or later when upgrading from an earlier version. Older coordinators can verify individual installations while leaving the parent files unchanged.

The preview includes a `workspace` result with `planned_writes`. The update checks the registered hosts, refreshes the owned routing block in each instruction file and the matching root launcher, then verifies the whole workspace. This step also runs for a current service and a selection with no child projects. A registered Core at the parent can receive the package in the same request. The Core queue, registration and authorization remain separate from Director.

Keep the sealed journal until verification. A changed owner file, conflicting launcher or setup in progress blocks installation. Inspect the reported path before resuming the original request. A failed workspace verification restores the planned parent edits when the files still match. Cancellation during installation reverses the workspace changes before rolling back the installations. The legacy `.skill-tree-director` location retains the separate storage migration procedure.

From the workspace root, verify a Claude installation with `node <release>/.skill-tree/bin/install.js --target . --flavor director --only claude-code --verify`. Check the workspace result, the service profile and each registered recipient. The standalone command checks the full catalog. When an update preserves an older selection, the coordinator verifies every approved package and the Setup entry for each host. Request `complete` for `director` to install newly available operations.

## Installed operations

By default, `director-package-update.py update-preview` preserves the installed operations on every provider. To include every operation supported by the selected release and flavor, explicitly name each receiving project in `complete`. Use `director` for the Director service. A request can cover a subset of the projects in the release plan.

```json
{"projects":["product","pilot"],"complete":["director","product"]}
```

The example keeps the pilot selection. The preview and status show each proposed addition by provider, operation name and path. The approved operation ID and seal cover the full selection, including additions. Activation verifies the original approved selection during recovery. Rollback restores the previous owned installation. An unknown provider, unexpected path or unowned destination stops expansion. The selection grants no new provider, bridge, plugin or hidden installation.

## Inherited installation on a paused legacy worktree

A registered legacy worktree can contain a committed profile for a former location. An explicit migration binds the receiving branch, HEAD, run, queue and profile digests. The old location must be absent. The canonical registration and local checkpoint must agree on the paused owner and reservations. The updater verifies all managed bytes against the original Git tree, index and tracked composer before staging. A changed input, active process or different registration blocks the transition.

Rollback restores the exact former inactive receipt for the paused worktree. The inherited receipt grants no authority to resume. Normal updates and standalone relocation keep the usual ownership checks.

After a successful coordinated migration, omit `legacy` on later requests. Keep the original request, sealed plan, setup receipt and current native journal. The coordinator verifies the same linked registration, tracked commit, locator binding, queue, blocked checkpoint and reservations. The regular installer checks the current managed files. The migration permits maintenance of the registered worktree only. The updater acquires no cleanup rights and leaves the original pause and admission requirements in place.

Use the latest operation ID to resume or reverse a later update. A restored installation needs the recorded inverse and the original migration evidence. Reversing the initial migration removes eligibility. Missing receipts or a changed checkpoint require inspection before another update. Retain the original evidence and resolve the original binding.

## Verify installed providers

Run `node .skill-tree/bin/install.js --verify --target <path>` without provider or skill selectors to verify the operations recorded for each provider in the installed profile. A shared package is checked for every registered owner. Explicit selectors still require the requested resources. Verification leaves files unchanged. Use `--project` for direct verification of a raw Director profile.

## Inspect activity

Use `director-package-update.py update-activity <checkout> --input <empty-object.json>` with an empty JSON object. The read-only response separates active Core, Director and review participants from earlier pauses, completed work and holds. The checkpoint digest identifies the inspected records. The activity response grants no installation or publication permission.

- Ready tasks without claims can remain queued. A blocked run waiting for a mandatory answer keeps the unresolved task and reservations. Explicit Director pauses stay paused.
- Completed deliveries require consistent terminal evidence. A retained current task reference is harmless only with a completion reference, recorded finish and no live queue entry, progress or claim. Confirmed historical merges with old preparation records remain visible without repeating external effects.
- A reviewed pull request waiting for the owner can stay open. Active review, pending validation, unknown hooks, incomplete dispatch, exclusive resources, queue writers and contradictory evidence block activation.
- A checkpoint candidate still needs a handshake or exact independent evidence. Elapsed time, a stop string and an empty claim list grant no exception.

## Cooperative checkpoints

An update places an exclusive request at the canonical queue. New launches, plugin invocations and competing installations must wait. A running command can settle the current effect. Core, review and Director helpers acknowledge a named participant at a durable boundary outside queue and publication writers. A prepared validation or provider operation must receive the original result first.

For registered Core runs, the coordinator also recognizes the transition from a recorded task outcome to the next task (`resume-parent`), a required processing step (`process-required`) and the final follow-up or finish decision (`deferred-processing`). The run must have no current task. Outcomes, reservations and the next action must agree with the queue. A separate task can retain a saved candidate. A pending check, prepared commit or conflicting reservation prevents activation.

All three transitions wait for a live acknowledgement by default. A worker can pause after recording a result or before the next selection. A quiet queue alone cannot authorize a forced update.

Two boundaries can also accept independent evidence through the existing static checkpoint request.

- At the final `resume-parent` handoff, every admitted task has a recorded outcome and no claim, partial work, pending selection or deferred step remains. The update refreshes the admission for the next command without finishing or restarting the run.
- A publication can enter `pr-review-in-progress` as soon as the pull request opens. An initial confirmed push and matching creation receipt, no merge authority and zero review rounds allow inspection. An actual review in progress still requires a worker acknowledgement. Treat the completed Core run and an independent publication as separate participants.

Inspect the exact queue, linked worktrees, Git status and locks, running clients and agents, open provider operations, pull request head and review activity. Repeat the inspection and compare the checkpoint. When the evidence independently establishes inactivity and the owner permits the exception, supply the current checkpoint, all waiting participant IDs and the evidence under the receiving project in `static`. The coordinator validates local eligibility and the checkpoint. The caller verifies live activity outside the queue. With missing, conflicting or changing evidence, keep the cooperative request or cancel the wait. A timeout never supplies evidence.

The coordinator checks the participant, command, host, operation token and checkpoint contents. The coordinator freezes the queue only after every active participant reaches a safe boundary or finishes. A second read under the freeze rejects a racing writer, changed acknowledgement or lost participant. Waiting uses local files. A timeout reports outstanding participants and confers no authority to install.

Only the original request can release the pause. A worker waiting before a step reloads the installed runtime and verifies the input bytes. A worker waiting after a step returns the earlier result without repeating the effect. Earlier pauses remain in the original records. An exited worker requires inspection of the saved checkpoint.

## Receiving worktrees

An automatic request seals the canonical queue before resolving related installations. A registered live workspace or retained branch for an open review needs a verified owner, Git registration, locator and installed profile. The release plan includes each required worktree and covers all managed changes and rollback receipts. A changed registration, dirty managed file or independent queue blocks activation.

The report lists unrelated external checkouts, historical local or merged results and proven absent terminal copies separately. A verified historical task mirror can retain earlier completed delivery evidence. The canonical queue remains authoritative. An excluded copy keeps all local files, including any outdated execution bindings. Future execution still requires the normal admission checks. No update removes worktrees, clears claims or answers a question.

An unrelated checkout can advance on the same local branch during a coordinated update. The exception applies only to excluded external worktrees without a Skill Tree owner, profile or task state. The coordinator and native installer check ancestry and reconstruct the original Git registration list. Every other byte must match the sealed digest. Existing checks still apply to receiving and historical worktrees. A branch switch, rewind, lock, missing commit or change of ownership stops the update.

For an interrupted update from 1.0.5, use the original operation ID with `update-resume` or `update-cancel` from a verified 1.0.6 or later coordinator. The older seal can prove a single external advance when exactly one of the previous 16 first parents restores the recorded list. If the evidence is incomplete, retain the journal and inspect the checkouts. Never reset a third party branch to satisfy a seal.

## Request an automatic update

Use the installed Director Setup entry for a registered workspace. Open the project menu first and route `package-update` to confirm the receiving projects. Keep `update-preview` for inspection and separate approval. Only an explicit instruction to install the selected release authorizes `update-request`. The command runs in the foreground. An authorized agent can submit the same JSON as a user.

```sh
python3 -B .skill-tree/common/scripts/director-package-update.py update-request /absolute/director --input request.json
```

```json
{"projects":["product","pilot"],"complete":["director","product"],"timeout_seconds":3600}
```

The example chooses the official main release. For a pinned release, supply the absolute archive path in `package`, the Git commit in `revision` and the archive digest in `sha256` together. The coordinator rebuilds the official revision and checks the supplied bytes. Subsequent recovery uses the same verified archive. For a standalone installation, use the command from a trusted Skill Tree source or release checkout with the canonical project root and the following input.

```json
{"standalone":true,"projects":[]}
```

Add `"complete":["project"]` for every operation on the existing providers. To migrate a verified inactive tracked legacy copy include the exact run ID in the `legacy` array. Existing branches, detached commits and initial repositories without commits keep the original Git identity. Use the Director route for an installed Director.

## Monitor and recover a request

An optional caller-generated `operation_id` consists of `DU-` and a lowercase UUID. Reuse the identifier and identical scope after a lost response. The coordinator records the operation before signaling. The report includes the selection, prior pauses, waiting participants, holds, verified recipients, excluded checkouts, release digests and workers released to continue. A released worker still has to pass the normal command guards. The report does not promise future completion of a user task.

Use the same entry and root with one of the following commands. Supply a JSON object containing the exact `operation_id` via `--input`. The request receipt resides under `.skill-tree/artifacts/director/package-updates/<operation_id>/request.json`. A waiting owner also records the ID in `.skill-tree/.update-request.json`.

- `update-inspect` reads the last saved report without changing the operation. During installation and rollback the command reads the matching sealed journal without acquiring the coordinator lock. The response includes `activation_status` and the last durable step for each project and required worktree. A step marked `applying` can include writes awaiting confirmation. A step marked `applied` still requires final checks. Only the overall `completed` status confirms a successful update. An inconsistent journal requires inspection of the original evidence.
- `update-resume` continues the original wait or verifies and recovers the original installation. A timeout of zero returns immediately from an outstanding wait. The default wait lasts one hour. A timeout retains the barrier and requires an explicit retry or cancellation.
- `update-cancel` releases owned pauses before activation. During installation, cancellation first restores and verifies all affected generations. A failed restoration retains the barrier. After successful activation and the start of profile admission, finish admission with `update-resume`.

A prior pause, blocked owner question or static exception stays in the original state. Only workers waiting on a matching request can continue automatically. The coordinator verifies the old profile before activation for every unfinished Core controller that reached a checkpoint. After activation the coordinator records a valid admission to the new profile in the same workspace. A verified idle controller awaiting validation also receives an updated admission. The candidate, task and reservations remain unchanged until the next command. Admission may append run evidence.

A paused Core controller with a verified current admission keeps the pause and receives the new profile binding. The coordinator records eligibility before activation and reuses the recorded decision after interruption. Controller state, claims and stop reasons stay in place. The completed report groups outstanding run IDs by receiving owner in `admission_required`. A mismatch or refresh requirement outside the verified recovery below still requires the original admission procedure. Resolve the recorded prerequisites in the registered checkout before continuing. A completed installation grants no additional execution authority.

An existing Director assignment still needs the original plan, registered area, capability, target and native profile transition. The command returns a JSON report locally without initiating publication.

## Clients without the checkpoint protocol

Prefer natural completion. When the owner explicitly authorizes a forced update, inspect `update-activity` twice, confirm stable branches and queues, check live host and validation processes, and verify that no outstanding review, writer or external effect remains. Record independent observations. A candidate alone never proves inactivity.

For a proven idle boundary only, supply `static` as a map from the recipient ID to an object containing the exact `checkpoint` digest, the complete list of still waiting candidate IDs in `participants` and a nonempty `evidence` description. Use `director` for the service and `project` for a standalone owner. Any drift or noncandidate blocks that exception. The coordinator checks the local records and cannot independently observe every external client. The exception grants no authority to terminate a process or to release a manual pause.

## Continue a frozen Director plan across updates

A later coordinated update keeps the preceding profile and activation journal in the sealed plan when a registered run still depends on the earlier release. Keep the original request records, update journals and native setup receipts until all dependent assignments finish. Each link must match the same queue, registered project, approved operation and frozen run plan. Verification starts at the installed profile and follows the original activations back to the assignment. A single verified transition from an earlier release remains valid.

If a later update was cancelled after a write, keep the rollback records as well. A verified restoration points to the preceding approval and grants no new authority. A missing or inconsistent link requires recovery of the original evidence. Never recreate an approval from the installed version alone. An existing pause or unanswered question retains the original continuation rules. Verification grants no permission to dispatch a task.

## Recovery of a stale owner-blocked admission

On a later coordinated update, `recovered_admissions` lists the runs whose stale profile bindings were restored. The previous completed operation must identify the same registered checkout, queue, reservations and owner pause. A claimed required task must still contain blocking questions. The planned replacement must keep the same verified environment, flavor, bridges and provider selection. An active task, resource, outstanding action, nested operation, plugin package or publication authority excludes automatic recovery.

For an ordinary linked checkout the previous sealed installation must identify the original binding in the same environment. An explicit refresh hold remains in place. A migrated checkout requires the separate original migration proof. The tracked queue must preserve the blocked checkpoint with the historical refresh marker. The first relocation alone cannot restore admission. Keep the approved migration, activation receipts and run events. Missing or contradictory migration evidence can block maintenance.

The coordinator records the decision before activation. Only the exact new binding, the proven historical refresh marker removal and one matching run event may change. The first modern write also records the presence of a verified pre-existing outcome ledger. The historical mirror stays intact. If interrupted, use `update-resume` with the original operation. A repeated request verifies the admission event against the preserved checkpoint. The run stays blocked pending the original owner answers. Recovery grants no right to publish, resume or perform cleanup.

## Project suspension during activation

A held project generation covers only participants whose current checkpoints and named acknowledgements the receiving queue can verify. An unanswered request, an unseen supervisor or an outstanding effect still blocks the update. Resolve the reported wait before starting a fresh request. An active Director and independent publication writers require separate checkpoints.

The update binds the exact project record to the update barrier. If the record changes, inspect the original request before retrying. Completion and rollback remove only the update barrier. Keep the project suspended until the project owner approves a separate resume preview. Renew participant acknowledgements if admission changes a checkpoint.

## Inspect a waiting update

Read `checkpoints` by recipient. Compare `waiting`, `holds` and `diagnostics` before retrying the original operation. A run in the active set needs evidence of a safe stop. An active record alone cannot prove that a process is running. Checkout observations show edit counts without file names. Unavailable evidence and branch conflicts prevent activation.

1. For `branch-mismatch` or `checkout-unavailable`, compare the registered checkout, actual branch and HEAD with the owner. Preserve every edit and reservation. Reconcile ownership before any checkout change.
2. For `active-implementation`, identify the worker and current task. Preserve local changes and obtain a checkpoint outside any writer. For `controller-checkpoint`, confirm the next action and outstanding reservations.
3. For `pending-delivery`, compare the original publication with the provider and target. Continue only the authorized delivery. Keep implementation results intact.
4. For `retained-revalidation`, compare the completed run and task receipts together. A single retained validation can produce both a finished-run hold and a standalone task hold. Use a separately reviewed repair after confirming the original evidence.
5. For `merged-validation`, verify the merged commit and accepted checks independently. Reconcile the original run through a reviewed repair. Never repeat the merge to clear the wait.

Recheck all participants after each repair. A clean checkout alone grants no permission to force activation, remove the barrier or release a project pause.
