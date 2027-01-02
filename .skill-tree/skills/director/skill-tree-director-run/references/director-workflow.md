# Director Workflow

For a routine run read, call `director-entry.py run-status <director> --input <selection.json> --compact-receipts <directory>` with the exact `director_run_id` and an existing local receipt directory. The summary carries the parent digest, phase, assignment and wait counts, and dispatch counts by operation and disposition. Each recorded count checks the original immutable dispatch receipt in the registered child queue. Pending disposition counts cover the individual decisions in verified processing receipts. An in-flight disposition counts only the parent intent. A child receipt attests the original dispatch even after the child run finishes.

To inspect an assignment, pass `assignment_id` and the summary's `run_sha256` as `expected_run_sha256` to `run-status`. Add the assignment's `dispatch_receipt_sha256` selector using a recorded dispatch's `receipt_sha256` to read that exact child receipt. To inspect the entire historical status after live state moves, use `director-entry.py receipt-read <director> --input <compact.json>`. The command verifies and prints the retained bytes. The ordinary full `run-status` response remains available without the compact option.

A missing workflow reader blocks setup and rebind. Refresh the named package using the owned installer, verify the installation and repeat the original preview. Keep the existing binding until verification succeeds.

Project setup verifies the coordinator Git owner, Core locator and owned installation before preparing maintenance sources or changing a child. A moved coordinator reports the verified queue and the applicable recovery command. After a move, recover the matching locator before rebinding the installed profile. Pass the reported recovery input with `--input` and supply exact paths for any listed retained worktrees. Recovery preserves existing workflow receipts and installation evidence. Retry the original setup after both checks pass.

Coordinator setup protects machine-local maintenance checkouts in `sources/skill-tree/` and `sources/projects/`, plus `.skill-tree/artifacts/director/local-bindings.json`, through the coordinator Git local exclude file. The portable Director registry remains visible to Git. Tracked conflicts and higher-precedence ignore rules report the affected storage boundary.

New canonical maintenance clones use a filtered Git clone and a source-only checkout. The source checkout keeps the authored source, generated distributions, documentation, tests and history. The checkout omits the tracked profile and verified duplicate deployment files. The checkout verifies every tracked file in an omitted provider package against the deployment receipt. Git retains the original installation object identities. The source owner recovers the machine-local locator from compatible portable state. The registered per-project worktree keeps every tracked path and the original profile bytes for the ordinary reviewed source and PR route.

Checkout materialization uses the verified upstream. A server that ignores filtering can transfer the full object set. During a transport outage, an already verified ready project can return the exact retained local source with `source_sync: retained-local`. A new registration requires the original upstream and source evidence.

Director coordinates exact assignments across registered Skill Tree areas from Codex. Each child keeps ownership of the canonical queue, child work, acceptance and delivery.

Run the installed `scripts/director-entry.py` with an operation, exact Director project root and `--input <request.json>`. Setup prepares the approved coordinator and projects, registers exact canonical areas and readies explicit rebinds. Intake owns versioned objectives. Plan owns reviewed immutable scope. Run and decide require current separate authority. Status projects read-only state. Review verifies independent producer and consumer evidence with review-preview. Use review-apply for the exact accepted review, review-read for a retained record, impact-preview for two exact revisions and amend-apply for the reviewed scope change.

Apply the [shared feature folder guidance](development-practices.md#organize-files-by-feature) within the responsible area. For example, the Director registry identifies the game area at `areas/game/` by role, scope and capabilities. The child repository map directs developers to `areas/game/src/profile/` and a local README when the profile feature needs further explanation. Keep feature dependencies with the child or shared owner. The Director registry owns area boundaries and routing.

Use the shared root profile for areas in the same repository. External areas retain the selected verified profile for each area. A recognized shared Unity root supplies static recipes from the exact supported Editor and resolved Test Framework. A matching native check and exclusive runtime resources remain required for execution.

Read the [capability pins](director-capabilities.json). Accepted Narrative snapshots and representative fixture adapters retain separate identities. Unintegrated ArtWorkshop and logs adapters remain visible prerequisites. A source or fixture observation does not admit an unverified adapter.

## Check destination registration

Before the first change in another repository, include the exact checkout as `destination` on `project-route`. Use the workspace root, a direct child or an existing registered path. A registered destination selects the canonical queue by Git common directory and repository identity. Verify the selected project and branch. A linked checkout shares registration. A separate clone needs separate registration even with identical commits.

Stop on unknown identity. For an unregistered destination, offer `project-preview` with the returned registration fields and an owner-selected project name. Apply `project-setup` only after approval. An owner can instead select direct work for one operation at the current checkout and commit. Repeat the operation and destination with `route` set to `direct` and `owner_exception` containing `kind` set to `owner-message`, actor, reference and the returned `exception_scope` as `scope`. The direct handoff grants no Director effects. Recheck after changes. Registration previews and status never install, register, publish or mutate a queue.

Use the input from `workspace-status` to read `registration`. Discovery checks local HEAD commits from the last 24 hours at the workspace root and immediate children. Hidden children, linked directory shortcuts, dependency and build folders and deeper repositories are outside coverage. The scan inspects at most 128 entries and 24 repositories within a four-second Git budget. Unavailable evidence increases the unknown count. A warning identifies a recent commit present in a separate repository. Attribution and uncommitted activity require separate evidence. Focused status skips discovery.

## Review the executor plan

Use `project-route` for `skill-tree-full-cycle` with a registered `project_id`. Add an `executor_review` object for a read-only comparison. Supply the original fresh request in `executor_review.original_request`, an exact Ready selection via `task_ids`, or the existing `resume_run_id` inside the review for continuation. The comparison returns no launch command.

Start with an empty proposal to inspect the scope digest. For a fresh or Ready route, supply `authority` with the exact `scope_sha256`, original `owner_instruction`, and separate `pr` and `merge` booleans. A direct exception also needs `direct_exception` with the same scope digest and explicit `owner_evidence`. Resume uses the current registered delivery grant. A direct resume requires separate `resume_exception` evidence bound to the current scope digest. Every authorization remains subject to Core admission, original owner intent and current provider gates.

Compare the executor's structured `plan` with `expected`. A changed queue, checkpoint, target, rules digest, project, grant or plugin binding requires a fresh comparison. The expected steps identify the actor, skill and gate. The commit step follows the installed trailer policy. A missing review, removed required trailer or unauthorized merge produces `revise` and ordered corrections. A reporting-only `note` can produce an advisory warning. A warning never waives a blocking difference.

Missing authority returns `owner-required`. An unresolved `interpretation` requires independent plan acceptance over the returned `decision_sha256`. Supply the verified `orchestration_id` from the same project. An approval flag cannot replace the decision receipt. A `go` verdict reports agreement only, without dispatching a task or authorizing publication.

## Enforce the reviewed route

Review the frozen assignment and the proposed `executor_plan` from `run-start` before dispatch. With a Full Cycle assignment, pass that exact object to `run-dispatch` in `executor_plan`. Supply the original reviewed `project-route` request, including `executor_review`, as `executor_request`. For a shared Ready launch, include `executor_request` alongside `director_ready` in the Core start options. Preserve the selected task IDs, owner instruction, PR and merge grants and target. Director repeats the comparison against the live registration. A changed proposal, missing review or unavailable permission stops execution.

Status retains the accepted revision and any advisory warning. Use `reporting_note` for a reporting difference only. A route divergence requires review of the indicated field. Replay the original dispatch after a lost acknowledgement to recover the existing receipt. Core rechecks the branch, plugin bindings, owner rules and route before guarded effects. The normal check receipts, independent review and publication gates still apply. Audit can identify external activity after an effect. Only operations through a guarded entry point can be stopped in advance.

After `run-pause`, inspect `run-status` for each remaining executor and the matching `resume_plan`. Review the current checkpoints, including launches awaiting confirmation. For `run-resume` pass the exact approved mapping of assignment IDs to reviewed proposals as `executor_plans` with the current run digest. A changed checkpoint requires a new review. A resumed executor keeps the original launch receipt. A queue-only assignment has no executor proposal. An explicit direct Core request remains separate.

## Workspace restart

For a request to stop all work before a reboot, open the workspace menu and use the installed Director Run entry. Request `workspace-pause-preview` with an empty object. Check every registered project, linked branch and HEAD, prior pause and open parent. An unavailable queue blocks confirmation. For `workspace-pause`, supply a stable `request_id`, the preview digest as `expected_scope`, owner evidence, reason, release_actor and release_condition. Retry the identical request after interruption. Preserve earlier holds.

Inspect `workspace-pause-status` with the original request_id. Resolve each pending participant through the original project acknowledgement or outstanding operation. Report only the observed branch and commit. Require fresh `checkpointed` coverage and separate confirmation of any external processes before declaring restart readiness. A note or a quiet process list provides no checkpoint. Use separate owner grants and the ordinary project and parent resume procedures after restart.

## Project pause boundaries

A project pause belongs to one canonical repository and queue. A requested generation already prevents new launches, including linked worktrees. A held generation records the queue snapshot, run checkpoints, workers, resources, blockers and publication operations. A pending acknowledgement or unresolved effect means work may still be in flight. Inspect the original receipt before reporting a confirmed checkpoint.

The project hold leaves named run pauses, installation coordination and owner decisions intact. Read-only inspection and confirmation of an original prepared effect remain available. Before every host push, PR change or merge, recheck the project hold through the original publication operation. Never repeat an unconfirmed provider effect. A local barrier cannot cancel a request already sent to a provider.

Use the installed `skill-tree-director-run/scripts/director-entry.py` with the command, Director root and `--input request.json`. Inspect the registered whole project with `project-pause-status` and an exact `project_id`. Check the returned route, queue and next generation. The selected area needs status, preview and launch authority.

1. For an explicit project stop, send the route fields, generation, reason, release_actor, release_condition and owner evidence to `project-pause`. Owner evidence contains kind `owner-message`, actor and an exact message reference. Retry an interrupted request with identical input.
2. Use `project-pause-status` to report elapsed seconds, release authority, pending participants and outstanding effects. Obtain actual safe-stop evidence from each participant. Use `project-pause-ack` with project_id, generation, participant, checkpoint, actor and reference. Never infer acknowledgement from silence.
3. For `project-resume-preview`, supply project_id, generation and observations keyed by publication ID. Use an empty object without open PRs. For each PR obtain a fresh authorized provider observation after capture, no more than five minutes old. Supply the publication checkpoint, number, pr_id, head, base, target, state, checks, observed_at in UTC and a reference. Use OPEN, CLOSED or MERGED for state and passed, pending, failed or unknown for checks. Report changes, independent work, each actor and the remaining conditions.
4. Only after the named release actor confirms the plan and the release condition, send the same preview input to `project-resume` with expected_plan_sha256, owner evidence for the release and a condition_evidence reference. Reconcile again after drift. Replay the identical release after a lost response. Elapsed time stops at release. The receipt schedules no work and confers no review or merge permission.

## Read owner status

Use `scripts/director-entry.py owner-status <director-root>` in the installed Director status package. The default covers status-enabled workspace areas. Supply `area_ids` for a narrower view. Follow `questions.operation`, `questions.command` and `questions.input` to read the same selection in the decision package. Check coverage before interpreting empty results. Keep coordinator work, route deviations and registration warnings separate from owner actions. Optional single-project `reconcile` uses existing audit scope with local or supplied evidence.

Each observed whole project shares the What’s Next recommendation and dependency frontier. A paused project retains the recorded checkpoint without a launch suggestion. Parallel entries identify active workflows, without asserting current CPU use. Duration shows the median elapsed seconds including waits from at least two completed groups in the same project with the same implementation operation and counts of roots and required tasks. Sparse history stays unknown.

For a review action supply `observations` keyed by the exact child run ID. Each entry contains an offset-aware `observed_at` and the complete current provider `snapshot` for the PR, including an explicit boolean `draft`. Observations expire after five minutes. Review requires matching local source and remote-tracking refs, a verified provider URL, open status, current review and passing required checks. Refresh missing evidence separately. A link grants no merge authority. Owner status never schedules, fetches or starts work.

## Read owner questions

Run `scripts/director-entry.py questions <director-root>` from the installed decision package. Use optional JSON input with `director_run_id` for one run or `area_ids` for visible areas. The workspace route `questions` selects the same command. Read `owner_count` with `coverage`. Missing or changed evidence needs reconciliation. Only open owner questions and pending confirmations count as owner actions. Expired attempts, paused work, approved defaults and coordinator checks stay separate. Distinguish a recorded answer awaiting delivery from a verified child release awaiting parent acknowledgement. Delivered answers appear only as totals by origin in active sessions.

On `decide-open`, optional `issue`, `sources` and `costs` fields describe the problem, short evidence references and costs by option ID. Missing costs appear as unknown. Use safe references without credentials. A proposal uses `decide-answer` with the exact question, attempt, child, assignment, parent revision and choice. Set `disposition` to `propose` and supply `coordinator` with the Director actor and reference. The proposal keeps the child on hold. The addressed owner can confirm or choose another option before expiry with an actual answer. Reading questions never delivers an answer.

## Identify the person who can release a hold

Inspect `blockers` in Director status, the assignment in `run-status` or the Core What's Next view. Check the queue and task scope, source digest, first observation, age in seconds, responsible party, eligible and excluded actors, release condition and next action. An unknown legacy hold needs investigation. A long wait never transfers responsibility to the owner.

For a new blocked Core checkpoint, optional `wait_evidence` records a `responsibility` of `coordinator` or `external`, the `source_sha256` of the observed evidence and a short `release_condition`. To release the wait, restore the recorded `prior_phase`, clear the stop reason and pass `release_wait` with the exact `actor`, `wait_sha256` and `result_sha256`. A checkpoint classification describes a wait and grants no right to change a task, release a decision or merge.

A bot request for human review can have a scoped exception. In `run-start` supply `bot_checks` keyed by assignment with the exact `project`, child `branch`, bot `request_sha256`, separate `coordinator` and `merger` identities and an explicit `owner` message reference. For `decide-open` use `key` equal to `bot-human-check` with the matching `bot_request_sha256`. Select only the approved project. Set `blocked_action` to `Check the recorded bot request` and use the exact ordered options `[{"id":"checked","label":"Bot request verified"},{"id":"pending","label":"Keep the check open"}]`. Keep the original owner recipient. The merge actor is excluded. Workspace restrictions can narrow the recipients.

For `decide-answer`, provide the ordinary owner evidence or a `coordinator` object with the named actor and evidence reference. Include `check_evidence` with the exact `question_sha256`, `request_sha256` and `result_sha256` of the check. Keep the original child, question and attempt. Only `checked` releases the specific question. Decline with a null choice to keep the check open. Manual acceptance and merge permissions remain separate.

## Read owner preferences

The owner can place one optional UTF-8 JSON file named `.skill-tree-owner.json` in the shared folder containing `.skill-tree/.director`, or in the registered standalone Director root. A linked checkout uses the verified canonical workspace. Director never creates, rewrites or executes the file. The file must be regular, at most 32 KiB and free of links and duplicate keys.

```json
{
  "schema": 1,
  "style": "compact",
  "exclude": ["bot"],
  "prohibit": ["direct"],
  "projects": {
    "game": {
      "eligible": ["owner", "coordinator"],
      "branches": {
        "develop": {"prohibit": ["merge"], "exclude": ["coordinator"]}
      }
    }
  }
}
```

Use `standard`, `compact` or `detailed` for style. Required labels and approvals always apply. Global, registered project and exact branch scopes accept `eligible`, `exclude` and `prohibit`. Use lowercase portable actor and project tokens. Prohibitions name intake, process, launch, adopt, install, commit, publish, schedule, answer, merge, direct, resume, release or pr. Child scopes intersect eligibility and accumulate exclusions and prohibitions. No preference supplies an actor, an approval or a grant. Resolve repository and host restrictions first.

Status and project route previews return `owner_rules` with a relative source, SHA-256 digest when available, and facts for the selected scope. Parent question and recovery readers must use the same projection. An absent optional file preserves the existing gates. Malformed, contradictory, unavailable or changed inputs hold decisions that depend on the rules. Pass a previous digest as `owner_rules_sha256` to status to detect an edit or removal. Read again and review the current scope before applying refreshed restrictions.

## Reconcile a project with Git and PR evidence

Select exactly one whole project with status and audit access. Add the same optional `reconcile` block to status with `area_ids` or workspace audit with `project_ids`. The resulting `reconciliation` is separate from the documentation verdict. For example, the following status request explicitly authorizes one provider refresh.

```json
{
  "area_ids": ["game"],
  "reconcile": {
    "repository": "example/game",
    "target": "develop",
    "since": "2026-12-24T00:00:00Z",
    "until": "2026-12-30T00:00:00Z",
    "provider_read": true,
    "refresh": true,
    "require_trailers": true
  }
}
```

The GitHub adapter reads the verified origin and checks the target around a maximum of five pages of 100 PRs. No request repeats on a timer. For offline comparison replace `refresh` with an authorized connector `snapshot`. Repeat the exact four scope fields and supply `complete`, `tip`, `observed_at` and `pulls`. Each pull carries a positive `number`, full `head`, `created_at`, `updated_at` and nullable `merged_at` and `merge` commit. The interval includes both ends. The snapshot must cover the end of the interval. Reconciliation compares the supplied observations and the local target, without inferring intermediate PR edits. Historical head or target changes need historical provider evidence.

Coverage is limited to intervals under 93 days, 500 first-parent commits and 1,000 local publication records. Required task trailers apply to non-merge commits. A missing provider page, unavailable credentials, shallow history or a changed target leaves the verdict unknown. Inspect each discrepancy even when coverage is partial. An external commit does not prove a reviewed PR.

Optional `routes` uses exact run IDs. Each entry supplies a `claim` and the corresponding Director digest `evidence_sha256`. Include the frozen plan `selector`, `plan_sha256`, `assignment_id`, `authority_ref`, `run_id`, ordered `task_ids`, `started_at`, `target`, private owner evidence `reference` and `decision` of `authorized`, `denied` or `exception`. The report identifies caller-supplied evidence separately from verified dispatch. The report confers no authority. A project handoff alone leaves origin unknown. No reconciliation changes refs, publications, assignments or queues.

## Observe parent progress

Workspace status includes `parents` for frozen assignments within the selected status and audit areas. Parent discovery precedes the twenty-row child limit. Use a row's `audit` object to inspect the parent timeline, including when no child was dispatched.

Supply `activity` with `threshold_seconds` (default 1800) and optionally an aware ISO 8601 `now` for a reproducible observation. Use the same options for status and audit. A running parent reaching the threshold without observed progress shows `stalled`. Missing clocks or unverified child receipts leave coverage unknown. A heartbeat can show worker activity while useful progress remains overdue.

A nonempty activity request also checks dispatch eligibility on demand. To compare observations, pass the previous row's `observation` under `activity.previous` keyed by Director run ID. The actionable signal requires matching observed eligibility over the threshold and evidence of inactive workers. A changed scope starts a new observation. Missing worker or eligibility data leaves idle time unconfirmed. Observations cannot authorize a dispatch, terminate a worker or prove what happened between samples.

## Reconcile a child assignment

Run the child Core `advance` and `begin` commands in the selected checkout before assigning edits to a worker. Verify the task ID and the successful `begin` acknowledgement. If declared task paths already contain edits, preserve the files and reconcile file ownership before retrying.

A corrected intake can encounter an assignment ID reserved by an earlier plan. A recorded child receipt identifies the original operation to replay. An uncertain receipt requires reconciliation of the original invocation. After cancellation and confirmed absence of a child receipt, use a fresh assignment ID for corrected work. `plan-preview` lists such reserved keys as `dispatch_claims` before freeze. Freeze remains available because an amendment handoff decides carried assignments; a new plan for corrected work takes a fresh assignment ID.

An unsupervised `implement-next` launch uses a reviewed Core commit. Establish the baseline with `begin`, inspect the exact candidate returned by `implemented`, then use `complete` with the matching review. A commit grants no publication permission.

Director run commands accept a JSON file with `--input request.json` or a pipe with `--input /dev/stdin`. The update check and the command use the same request. A command waiting before dispatch can reload with the original pipe contents. Leave a named file unchanged until the command returns. An update waiting for checkpoints defers new launches.

At `run-start`, optionally bind `delivery` by selected assignment ID. Example input for assignment `work` is `{"delivery":{"work":{"pr":true,"merge":false,"remote":"origin","target_branch":"release/MVP-0","owner_instruction":"Open the reviewed PR only.","full_cycle_delivery":true}}}`. Preserve the actual owner instruction. An omitted merge flag leaves merge unauthorized. An ordinary scoped assignment can receive a grant for one frozen Ready task or an exact Ready group. The Director checks the destination again and supplies `delivery_authorization` through the verified start. The child rejects grant injection in a raw dispatch. A Full Cycle grant requires the same remote base and target. An ordinary PR can retain separate implementation ancestry.

For an existing Ready selection, use `project-route` with `operation: "skill-tree-full-cycle"`, the exact registered `project_id`, a nonempty `task_ids` list and an optional `target_branch`. Review the returned `full_cycle` queue identity, roots, required dependencies and target. For multiple roots on the Director route, inspect the single returned `director_assignment`. Keep the original root order and priority snapshot separate. Review each task fingerprint, required and completed dependencies, write paths, check inputs, resources, registered identity, target and `ready_scope`. Complete the assignment with the approved objective, ID, verification, pins, prerequisites, authority reference and stop rules. Use plan-preview and plan-freeze with the exact returned child. Refresh the selection after drift or a peer conflict. Use run-start with the exact assignment, owner evidence, launch authority and delivery grant. For a group, explicitly supply both PR and merge flags, the original instruction, full_cycle_delivery set to true, a remote and the exact target. Pass the original ordered task IDs to executor review. Use run-dispatch with the approved executor_request, executor_plan and expected_source_hash. The frozen assignment supplies the snapshot. Reconcile lost responses against the same child and publication. A PR-only group stops at pr-ready. After a confirmed merge and target synchronization, use run-complete-assignment with the publication_id and the first priority root outcome_id. Director verifies every member outcome, validation result and commit before recording one group receipt. Automatic cleanup retains the checkout until Director records the group receipt. Retry cleanup-worktree after completion. For a required question, select the current child task from the frozen group, including an active dependency. Never reconstruct a direct start from the group. An explicitly selected direct project route retains the Core start contract. Managed Implement All retains one assignment per task. A single independent task can use an ordinary frozen assignment with an approved delivery grant. Fresh intake uses the separate `full_cycle` request with intake items.

For an ordinary assignment delivered through a separately recorded PR, pass the exact `publication_id` to `run-complete-assignment` alongside the outcome ID. The canonical target must be at the confirmed two-parent merge, with the reviewed child head as second parent and unchanged checked task inputs. Squash and rebase delivery need separate evidence of the original checked commits and remain held. A running unmanaged Director run moves to `completed` when `run-complete-assignment` records the last assignment; `run-resume` completes a paused run whose assignments are all complete. If the confirmed request used additional fields, supply the original request JSON in `merge_request`. Core records a terminal cancellation when the sole directed task is cancelled. Use `finish` with the original child run ID to recover an older checkpoint that still holds the cancelled task claim.

## Recover a device change

When the device number changes at the same canonical checkout path, run `rebind-preview` with the exact Director ID, area ID, checkout and `recover_device` set to true. Inspect the repository, queue, inode and device numbers. Confirm through `rebind` with the same request and the reviewed `expected_preview_sha256`. A changed Git directory inode or an active queue writer requires reconciliation before recovery.

## Run managed Implement All

Use the managed project route to identify the canonical queue, target and eligible Ready tasks. The default preview proposes the remainder outside the frozen scope of running and paused managed runs on that queue and target. The result includes active runs, exact proposed IDs and exclusion reasons. Use an exact selection to inspect a smaller scope. A blocked member holds that entire exact selection. When the proposal is empty, choose an eligible exact subset or resolve the listed hold.

Freeze an approved Director plan with one exact assignment per unfinished required task. Retain the Core dependency edges. Add deterministic sequencing edges for overlapping writes in dependency order, using the prioritized order for ties.

Pass `implement_all` to `run-start` with the inspected `expected_source_hash`, a positive `workers` limit and the exact approved `snapshot_ids` when choosing a subset. Launch rechecks the proposal, reserves the frozen task scope and records the original checked-out target. An exact replay returns the same run. Completion and cancellation release the run's Director reservations. Tasks prioritized after launch are eligible for a later run.

For a running or paused managed controller, call `run-set-workers` with `director_run_id`, the current `expected_run_sha256`, a positive integer `workers` and fresh `owner` evidence from the original owner. A change records the previous and new limits. Running children retain the original assignments. The next `run-advance-all` uses the new capacity and admits additional children only below the limit. Use the returned run digest for the next operation.

Managed launch reviews the coordinator and reviewer steps for potential delivery. Launch alone grants no publication or merge authority. Attach the exact reviewed child to a separately approved PR on the original target. Only a separate owner order covering merge can authorize a merge commit. If an older plan lacks the delivery steps, pause and inspect the fresh proposed plan before authorizing resumption.

Call `run-advance-all` with the exact Director run ID and current run digest. Execute each returned child in the recorded worktree and record the current reviewed child outcome before integration. Deliver each reviewed result through the pull request review and fix cycle. Use a provider merge commit with the verified source as the exact second parent. Review the current PR head and base after the target moves. Advance dependent assignments after confirmed provider integration and verified local target synchronization. Call `run-advance-all` again after accepting and incorporating child results or resolving a recorded hold. To confirm a resolved hold before advancing, call the full `run-status` with `recheck: true`; `observed_gate` reports the current gate, remaining tasks, holds and eligible assignments without dispatching or writing, while `implement_all.gate` keeps the saved value. After a lost batch response, read `run-status` for the exact recorded assignment. Use `run-dispatch` with that assignment and the original start request to recover the same child run and worktree. Check the existing worker and child progress before handing the recovered checkout to an actor.

The controller verifies the target's first-parent history from the recorded launch head. Each intervening merge must match an original child launch, accepted outcome and confirmed pull request delivery from a managed run on the same queue and target. A pending receipt or an unrelated target advance holds the current run. Retry the original advance after verifying the missing receipt. A run completes after all assignments from the frozen scope have checked deliveries on the original target.

## Shared workspace entry

Run the examples from the workspace root. The Claude Code examples use the installed Setup script under `.skill-tree/.director/.claude/skills`. The workspace descriptor names the default Setup entry relative to the service directory. On mixed installations another installed host may provide the default. Use the exact entry returned by the route for subsequent operations.

Run the local `skill-tree-director` launcher. The menu offers project registration before setup and objective intake, status, audit, setup and `package-update` once projects are registered. The `package-update` choice uses the returned `package_update` route. The service directory is excluded from ordinary product Git staging through a local Git rule. Existing product rules retain priority.

For an exact registered project read, pass `{"operation":"project-read","project_id":"site","include_menu":true}` to `project-route`. The response contains the ordinary `menu` and `route` objects. A single coordinator inspection and project discovery serve the request. The route retains all permission prerequisites. The combined form requires one exact available project and accepts only the three fields shown.

Six alternating pairs on a local installation with five registered projects produced identical JSON, including package update choices. Separate commands took 4.382–4.563 seconds with a median of 4.451 seconds. Combined reads took 2.197–2.333 seconds with a median of 2.240 seconds. A separate profile counted two coordinator checks and two project discoveries for separate commands and one of each for the combined request. All 29 observed queue, profile, registration and binding files retained matching digests.

For interactive selection, display `project-menu` first and request a fresh route after selection. Discard both projections after the request. Repeat routing after a change to the profile, registration, project location or policy. Every effect still requires a current operation check of permissions, ownership and source state.

Run `project-route` through the installed Director Setup entry before a project operation. Set `operation` to a registered skill identifier or a workspace action. Common actions include `discovery`, `project-read`, `status`, `workspace-status`, `audit`, `diagnose`, `setup`, `intake`, `process`, `implement-next` and `implement-all`. Discovery shows the installed operation catalog and the registered projects. Use the returned Director entry, command and input, or the exact child skill. A child-skill preview exposes requirements for scoped delegation and grants no new effect.

Pass an exact `project_id` when selection is ambiguous. Optional `task_ids` limits the inspected queue selection to exact IDs. Show the returned project, queue, dependencies and limitations before effects. Director implementation dispatch binds one exact task to each authorized frozen assignment. An explicitly chosen direct route uses `route: "direct"` for the preview and `--direct-project` for direct Core queue effects. Pipe the JSON request into the entry with `--input /dev/stdin` to preview without changing project files.

### Bounded batch intake and processing

A Director queue assignment can freeze `child.intake_batch_id` and ordered `child.items` with distinct `key` values. Each item carries a title, description and acceptance list. Optional Core metadata includes numeric priority, topic, source, context, priority rationale and Pending prerequisites. Use exact P-IDs or `@key` references for Pending prerequisites. Freeze intake and process authority for the assignment through `run-start`.

A single assignment can process an existing Pending item from an earlier Core intake. Pin the P-ID and the digest of the Pending body in `child`. For promotion, `process_spec_sha256` covers the new task specification with `parent_pending_ids` omitted. To close a superseded Pending item, freeze a process-only assignment and hash the complete proposal shown below with the actual P-ID and reason. Use Core's canonical JSON digest (UTF-8, sorted keys, two-space indentation and a final newline). Supply the current queue digest as `expected_source_hash` at dispatch. The processing receipt identifies the resolved Pending item and creates zero prioritized tasks. Partitioned intakes require the original Director partition authority.

```json
{
  "selectors": ["P-<uuid>"],
  "dispositions": {"P-<uuid>": {"status": "resolved", "reason": "The corrected request supersedes this copy."}},
  "tasks": []
}
```

For a new batch with frozen `child.items`, compute `process_spec_sha256` from the complete Core processing proposal with the frozen intake item keys in `selectors`, disposition keys and `parent_pending_ids`. Omit `expected_source_hash` from the approved proposal. Keep new Ready task keys and `depends_on` values verbatim. Send the actual P-IDs from the canonical intake receipt to `run-dispatch`, in original batch order, with the inspected queue digest. Core validates the resulting dependency graph and derives exact T-ID edges from Pending provenance. The same dispatch can be repeated after acknowledgement loss with the original request.

For single and batch promotions, compare the direct links in the processing receipt's `task_dependencies` with the refreshed queue before handoff. Assignment order controls Director effects separately from task prerequisites.

The Director records canonical intake and processing receipts as completion of the authorized queue effects. The processed Ready tasks require separate implementation authority. Existing child check requirements and any Core clarification holds remain visible on the resulting tasks.

Director status reports the first 50 tasks, total task count, and whole-project runs for each canonical queue, including direct project runs and standalone outcomes. Supply `project_work` with `area_id` and optional `run_id` for a focused view. A verified Director start links to the audit selector. Use `adopt-preview` with an exact frozen assignment and outcome to inspect an eligible completed direct run.

## Claude role policy

Setup offers the private Claude role policy through the installed Setup entry. `claude-policy-offer <project>` returns the policy path, the trusted `claude` client from `PATH`, the roles with the catalog default model and effort, the `max_usd` and `timeout` limits and a review digest. Show the offer to the owner. After the owner approves that exact offer in chat, pass `{"consent":true,"review":"<digest>"}` on stdin to `claude-policy-create <project> --input -`. Creation never replaces an existing policy and grants no MCP servers or optional tools. Director status reports `role_profiles` for each ready area: `disabled`, `invalid` or `enabled`, the effective reviewer model with the model source, and warnings for role agents whose model is missing from the catalog. Status output contains no paths.

Run `workspace-audit` through the installed Director Audit entry for an ordinary audit from the shared workspace. The audit inventories registered subprojects and requests a separate read-only child audit for each available authorized whole project. Include each returned verdict, verified scope and coverage gap in the workspace report. Pass `project_ids` in the JSON input for an explicit selection. A project run audit still uses the exact run and assignments. The child tool evidence covers repository documentation and queue integrity. Any separate implementation or native validation requires the matching operation and evidence.

For an observed area, `result.finding_codes` contains at most one `missing-agents-file` code. The code requires a verified child error for a missing `AGENTS.md` and matching file absence in the stable audit inputs. Unknown errors and warnings remain in the counts only. An empty list can accompany a failing verdict. Never infer a pass from code absence. Raw diagnostics and child paths remain private. Unverified, stale, unavailable and unsupported results supply no finding codes.

A five-area local replay covered two passes, two missing discovery files and one unmatched auditor. Both implementations invoked the four eligible child validators once each. The count-only report required two additional diagnosis calls. The code-bearing report required zero. Original verdicts, counts and stdout digests matched. A separate mixed diagnostic control used one invocation and returned one code without private text.

Run `diagnose` through the installed Director Audit entry with `area_id`, `run_id` and `attempt_id`. Diagnosis runs on request and reads the selected canonical check evidence. Coverage gaps identify unavailable results or source proofs. Arbitrary project logs require a reviewed adapter. When a structured reproduced failure matches the installed and maintenance generations and the recipe, Director shows a read-only source repair proposal. Source changes and publication follow the existing explicit authorization workflow.

Run `operation-receipt` through Director Audit with the exact installation or Director workspace root and an input file containing `operation_id`. Installation and Director setup results report an operation ID. Director `project-init` and `project-setup` accept the original operation ID in the input for an exact retry. The owned manager reports the operation ID for `--recover` and accepts `--operation-id=OP-…` for an exact retry. Receipt lookup is read-only and works before a task run exists. The receipt records the stage and status with bounded profile and journal digests. A pending record can survive an interruption. Reusing an operation ID checks the original journal identities and available evidence for consumed journals. A different pending journal requires a fresh recovery operation.

## Open the installed workspace

Open the selected workspace and invoke `skill-tree-director`. Use the installed Setup entry with `project-menu` to read the current choices. For `project-preview` and `project-setup`, pass the Director directory and `--input` with a JSON file. For example, `{"kind":"new","name":"example"}` places the project in the workspace's `example/` folder. Supply `path` for a different location. For an existing project supply `{"kind":"existing","name":"site","path":"/absolute/path"}`. Show the proposed path, profile and hosts before applying the user's choice. The registration reports the verified child queue and source maintenance branch. Repeat the original project choice to verify the registration and refresh the owned project packages if the menu reports a Core routing upgrade.

For new project maintenance work, use a short descriptive project name. For an opaque project ID, pass a readable `maintenance_subject` in preview and setup. For example, `"maintenance_subject":"payments"` selects `maintenance/repair-payments-workflows`. Repeated setup must preserve the registered branch. For directed implementation, select the change category and describe the actual correction or feature in `branch`, for example `bugfix/restore-login`. Never use a host namespace or task identifier.

For a Unity game, select the folder that contains `ProjectSettings/ProjectVersion.txt` and the supported editor version. Both `project-preview` and `project-setup` use the installed composer to validate the Unity inputs before reserving a project. For a standalone UPM package, choose `general`. Reuse the requested name after a rejected preview or setup.

After a setup failure, run `project-preview` for the same project name and checkout. The recovery details identify the preparation journal and maintenance checkout. Repeat a matching request with `project-setup`. To confirm a corrected flavor for a verified empty attempt, submit the corrected setup request with a fresh operation ID. Restore a missing maintenance worktree from the registered branch. If the Git runtime binding and the Core queue disagree, verify both files and restore the matching pair before setup. Preserve local changes and partial installations for inspection.

## Remove a project registration

Run `project-remove` through the installed Setup entry with `{"name":"pipeline"}`. Review the checkout, queue ID, revision, receipt paths, maintenance worktree and branch. The default action preserves the product installation. Request a separate preview with `"cleanup_installation":true` to include the listed package files and the Git runtime binding. Cleanup requires an unchanged, exclusive installation created during registration. Keep pre-existing installations and local configuration.

Submit the same request with `"confirm":true` and `"expected_preview_sha256"` set to the approved digest. Resolve active assignments and local changes first. After an interruption, repeat the exact confirmed request. Director retains the removal receipt and the setup history. A completed request can replay after the name returns to service.

## Preview first-time setup

Use `setup-preview <absolute-director-root> --input <request.json>` with a `workspace` object to review first-time setup. The request contains a portable `director_id`, a workspace `kind` of `new` or `existing`, an explicitly selected `source`, and the selected `areas`. A source names an absolute local Skill Tree source `checkout` and a local `revision`. The source checkout must already match the selected revision and contain the exact committed package inputs. The coordinator selects the Director flavor.

Each area declares an `id`, `role`, `capabilities`, `allowed_effects` and a `project` object. Select one existing `source-maintenance` area. The project declares `kind`, `topology` and `path`. A new project uses `placement` of `inside` or `alongside` with a relative path, or `custom` with an absolute path. An existing project uses an absolute path. An existing separate repository can include a relative `scope`. A separate repository requires an explicit `flavor` and `source` at the area level. A `shared` folder inherits the coordinator queue, package source and flavor. A `separate` repository owns an independent queue even when the checkout is nested under the coordinator.

The local review record freezes paths, scoped effects, canonical ownership proofs, package inputs, required files and setup prerequisites in `preview_sha256`. Destination overlap checks account for case and Unicode aliases. Setup preview performs read-only discovery.

### Prepare the approved workspace

After approval, run `setup-bootstrap <absolute-director-root> --input <apply.json>` from the installed Setup operation. The apply JSON contains `request` with the original guided request and `expected_preview_sha256` with the approved digest. A shared folder uses the canonical coordinator checkout. A new Git root starts on `develop` with an empty initial commit. Bootstrap preserves existing Git refs and Core state. Profile changes that would alter an unfinished run defer until that run finishes.

A `prepared` result reports the observed queue and installation identities for the coordinator and selected areas. A `deferred` result identifies the current prerequisite and the recorded completed stages. Retry with the exact approved input after resolving the prerequisite. If preparation stopped before recording a newly created coordinator directory, review a fresh preview of the empty destination. The local setup journal under `.skill-tree/artifacts/director/` keeps the original destination and intended effects so a retry can verify completed work. Use the approved preparation digest to register the exact prepared set.

### Register the prepared areas

Run the installed Setup operation `setup-preview` with `director_id` and `prepared_preview_sha256`. The preparation digest comes from the `prepared` result. Review the exact current scope, queue and installation. Run `setup-apply` with the same fields and the registration preview's `expected_preview_sha256` after approval.

Use `setup-status` with `director_id` and `prepared_preview_sha256` to inspect preparation, registration and routing verification for each area. For routing evidence, supply `routing` as a list of objects with `director_run_id` and `assignment_id`. The installed Setup operation projects a verified route after the authorized `run-dispatch` intake returns a matching canonical child receipt. The status read performs no intake. Retry dispatch with the original request to reconcile the original receipt.

## Look up project context

Request `plan-context` with an exact plan selector and `assignment_id`. Give the worker `context_search.request` with the assignment brief when the worker needs related project sources. Add a literal-term `query` to the request and call `scripts/director-entry.py context-search <director-root> --input <request.json>`.

Keep the complete supported Git environment for `context-search`. Removing only `GIT_CONFIG_COUNT` leaves numbered `GIT_CONFIG_KEY_n` and `GIT_CONFIG_VALUE_n` entries without a count. If a local example drops the count, remove the override and rerun the original request from the intact host environment. Check each source status before interpreting empty matches. Never print configuration values.

The lookup reads committed scopes under a registered read-only effect for the selected assignment and predecessor assignments. The lookup also covers exact verified fixture files pinned by the selected chain. Hits give the area, Git commit, source path, line and SHA-256. Use the pin review path when a discovered source becomes a required input.

Use exact queue, task and run identities. Keep a durable child attempt and original workspace when asking the owner. Verify the matching guarded answer before explicit continuation. Delivery requires separate authority.

Audit reads exact retained receipts. Inspect `director_timeline` for parent dispatch, recovery and decision stages. Inspect `child_status` for current holds and open checks, and `child_timeline` for exact checkpoint and check events. Follow portable event references in the owning queue. Missing events and legacy time coverage remain explicit. Private inputs and error text remain in the owning context.

### Audit a selected Unity summary

Run `python3 scripts/director-entry.py audit <director-root> --input <request.json>` from the installed Audit package. The request names the exact `director_run_id` and a `selections` array. Each child selection names the registered `assignment_id` and child `run_id`. Add `unity_receipt` to the child selection to inspect one recorded Unity attempt.

| Field in `unity_receipt` | Required content |
| --- | --- |
| `attempt_id` | Exact Core check attempt ID with prefix `C-`. |
| `path` and `sha256` | Repository-relative JSON path in the recorded child worktree and the lowercase SHA-256 of the exact bytes. The executed Core attempt must retain the same available evidence pointer. The summary limit is 256 KiB. |
| `required_cases` | One to 256 distinct lowercase case IDs. Each begins with a letter and contains at most 64 letters, digits and hyphens. |
| `capture_identity` | An object with `kind` set to `editor-session` or `player-build` and the lowercase `sha256` identifying the reviewed session or build. |
| `expected_diagnostics` | Optional array of up to 128 distinct reviewed expectations. Each object names `case_id` from `required_cases`, `severity`, `signature_sha256` and `expectation_sha256`. Review the local case-specific expectation before selecting the expectation digest. |

The producer writes a summary with integer `schema: 1`, `assignment_id`, `run_id`, `attempt_id`, the recorded `lane` and `environment_identity`, and the matching `capture_identity` object. The `capture` object contains `available` and `complete` booleans, `start_utc` and `end_utc` with UTC offsets, and the raw capture's lowercase `sha256`. The complete window starts at or after preparation, has positive duration and ends by Core recording. Use a timezone-qualified timestamp. Missing scope, incomplete capture or mismatched evidence leaves a coverage gap.

For a minimal clean case the review selects `"required_cases": ["carry"]` and the matching summary contains `"cases": {"carry": "pass"}, "message_groups": []` alongside the identity and capture fields. The `cases` object maps up to 256 case IDs to `pass`, `fail`, `skipped` or `unreached`. Each of at most 128 `message_groups` objects contains a `signature_sha256`, `severity` from `info`, `warning`, `error`, `exception` or `assertion`, a `classification` from `fresh`, `expected`, `prior-session` or `out-of-window`, a positive integer `count` of at most 1,000,000, and a `case_id` when attributed.

A group classified as `expected` also supplies `expectation_sha256`. Only a reached case and an exact match to the reviewed expectation in the selection support exclusion. A missing or mismatched expectation leaves that case open. Missing attribution leaves the selected cases open. An already established fresh error, exception or assertion still holds the affected case. The owning project retains source expectations and raw engine text. Read the case verdicts and retained Core counts in `child_status[].unity_receipt` and gaps in `coverage_gaps`.

Repair routes one reviewed failure to the source maintenance area and records the exact tested candidate. Use the install operation as `python3 scripts/director-entry.py preview --input <request.json>` with one approved target. Preview resolves the selected host against the verified installation and lists all affected destinations and co-owners. Activation verifies the candidate. Explicit same-run admission precedes replay of the original scenario.

Review also adopts existing child evidence and retains exact product milestones. A milestone records accepted story, art and game evidence and selected public results. Review current coverage before requesting separate release authority.

## Route the requested deliverable

Use the named design result to choose the acceptance path. A brief or rule goes to Game Design, an inventory or placement to Mechanics, and a tuning study to Balance. A document, asset-only request, inventory or study inside a Director objective finishes on the scoped owner's artifact and the matching criterion. A direct request can use the installed operation independently of Director.

A playable character or location uses the existing story, art and game milestone. Request the smallest missing accepted scene facts from Narrative. Request the audience, repeated activity, effective gameplay rules and explicit assumptions from Game Design. An authorized design workshop can draft from labeled assumptions. Freeze production assignments against accepted required facts and behavior. Record each exact revision, expected artifact, owner, consumer and observable check.

After plan approval and exact execution selection, art and a gameplay proxy can proceed in parallel when assignments have independent effects and resources. A producer can present the reviewed handoff to 3D manually when the ArtWorkshop adapter is unavailable. Label the proxy scope and the final replacement gate. Unity checks the intended interaction on the exact selected imported asset and rule revision. A proxy result leaves final integration open. Send Core only adopted changes with an exact deliverable, owner and observable check.

## Review the effect of a changed design input

Compare exact previous and proposed or accepted revisions with the consumed fact, placement and effective event. A wording-only change or unrelated asset edit can preserve evidence when the consumed condition and scoped dependency remain current. Review a changed whole-document pin conservatively. A material accepted change names confirmed consumers, suspected dependencies, unexamined scope and one unaffected control. A mismatch against an accepted fact, rule, marker or runtime binding returns to the corresponding implementing owner for repair.

Revise or decline an incompatible optional mechanic with the reason. Present an author decision for a consequential creative, cost or scope trade-off with options, affected evidence and a recommendation. Final review records current producer and consumer revisions, required rechecks and retained independent evidence. A later iteration uses a fresh assignment in the approved scope and preserves earlier decisions.

## Interpret one branch report

Select the exact plan revision, assignment, criterion, producer and consumer revisions, attempt and actual environment. Compare expected and observed scope and digests before interpreting the result. Separate required and supplementary checks, missing cases and later steps left unexecuted. Name the earliest evidenced divergence and the observation needed to distinguish a prerequisite from a discrepancy.

A mismatched canon pin returns to Narrative, a replaced ArtWorkshop input to 3D, and a receiver binding or effective value mismatch to Unity. Game Design owns an unresolved rule or experience choice. Request human evidence when the selected question concerns a person's response. Creative acceptance requires the actual author decision. An unavailable environment or unsupported format leaves verification open.

Match redelivery by exact observation identity and digest. Keep a distinct new attempt and earlier result. A changed digest under the same identity or expired source holds current verification. An unaffected sibling keeps matching evidence and the original acceptance remains readable.

## Present a playable decision after repair

Route an accepted-rule discrepancy to the area that owns the first mismatching fact, rule, cue, asset or runtime binding. After repair pin current revisions and rerun the affected checks and one independent control. Retain the technical lane, actual result and uncovered cases.

Use the selected supported build or scene and exact entry state for a human observation. Record the first uncoached choice and any later facilitation. Separate an unclear goal, missed route and failed control by evidence. Present the author with the playable entry point, observed result, remaining scope and one precise decision. Technical results establish observable behavior in the recorded lane. Creative acceptance requires the actual author response on the current presented revision. Reopen the affected criterion when a new technical or usability finding changes the basis.

## Measure comparable design work

Freeze the decision and eligible population before counting. Keep stable request, revision, handoff, evidence and attempt identities. Compare equivalent scope, clock and source availability. Count identical delivery once. Preserve new attempts under the original request and report excluded and unmeasured cases with reasons. An empty eligible denominator yields no estimate.

| Decision | Calculation and evidence |
| --- | --- |
| Is the GDD sufficient for independent predictions? | Accepted rule revisions with both normal and boundary outcomes predicted correctly by an independent reader divided by sampled accepted rule revisions with both known expected outcomes. Cite the accepted rule and independent check. Report missing expected outcomes separately from absent predictions against a known oracle. |
| Are the recommendations applicable? | Applicable recommendations divided by independently judged original slots within a frozen K and held-out request scope. Count identical delivery once. Count the first occurrence of a repeated suggestion and keep the original later rank as a repeat. Report no-fit, empty and unjudged results separately. Cite the ranked suggestion and independent judgement. |
| Did the atlas find affected placements? | Known affected placements omitted from the report divided by the confirmed affected set in the audited scope. Pair the exact placement record and independent audit. Keep suspected links and unexamined regions separate. |
| Does impact review reopen too much? | Confirmed unnecessary rechecks divided by all distinct proposed rechecks in the selected scope. Cite each proposed recheck and the independent verdict for the same dependency. Report unresolved verdicts alongside the count. |
| Can a Balance result be reproduced? | Studies reproduced within the declared tolerance by an independent reviewer divided by reviewed studies with sufficient matching inputs. Record the study version, selected comparison, units, assumptions and separate count of insufficient inputs. Retain retries as attempts within the study and pin the comparison evidence. |
| How well did the tuning forecast match? | Measured change minus the change predicted before observation for the same parameter, conditions, units and clock. Record matched denominators when applicable, effective setting, direction and any adverse outcome separately. Use the study and matching evidence record. An unmeasured forecast stays unscored. |
| How long until usable evidence? | Median elapsed UTC time from input readiness to first adequate evidence for comparable completed requests with both timestamps. Record incomplete work or missing timestamps, environment and author waits, wrong routes and insufficient data from the request and evidence receipts. |
| How often does a handoff return? | Distinct reviewed handoffs returned at least once for a confirmed description fault divided by all distinct reviewed handoffs in the named cohort. Keep reasons such as an unavailable environment, authorization wait or other return separate. Use the reviewed handoff and return receipts. Retain actual revisions and later attempts. |

Store compact local inputs and evidence IDs so a second reader can recompute each measure. Standalone documents may use local project identities without a Director run. Follow [compact evidence retention](history-retention.md) for locators, gaps and original outcomes.

## Compare ordinary and revised handoffs

Freeze equivalent briefs, accepted facts, available inputs, controls, and exact ordinary and revised instruction revisions. Ask two independent reviewers to reconstruct expected and consumed revisions, coverage, earliest evidenced divergence and next owner. Record reviewer disagreement and unavailable evidence. An unavailable decisive input leaves causal attribution open. Record the missing evidence and the responsible owner.

Check changed intent, effective configuration, available artifacts and author waits before assigning a recurring problem to a skill. A skill finding requires reproduction under a known instruction revision and an independently established outcome. Record adopt, revise or defer for the selected scope with residual uncertainty. Recheck the original case, an unaffected negative control and a comparable new request after an authorized fix.

### Attribute an installed resource failure

Source Repair binds each intake, processing and launch to the saved owner approval, registered source queue and retained command. A changed authorization or command stops the child write. Retry the original approved request to recover the existing receipt. A repair identifier alone cannot authorize a new public dispatch.

An executed unit check can report a verified Skill Tree resource defect. Record the installed resource and relevant fixture paths as check sources. Write the observed result to `.skill-tree/artifacts/director/<check-id>.json` and include that file in the failed check evidence. For example, a control that actually inspected a selected document count can emit:

```json
{"schema":1,"kind":"director-resource-check","assertion_id":"snapshot-count-matches-selection","installed_path":".agents/skills/skill-tree-create-documents-snapshot/scripts/create-documentation-snapshot.py","expected":"one-document","observed":"zero-documents"}
```

Use the actual installed path for the selected host. The unit check owns the meaning of the expected and observed tokens. The audit verifies the result digest against the Core receipt, maps the exact packaged bytes to the canonical source file using the verified installation resource map and retains portable input fingerprints. A missing receipt or an ambiguous mapping leaves the failure available for investigation. Repair preview also requires the registered maintenance checkout to contain the same source and fixture bytes and a resolvable unit recipe. An owner can select the resulting proposal and explicitly authorize intake, processing and launch on the project's source branch.

During source repair, repeat the same check with the reviewed source path in `installed_path`, record a red result and a passing result in distinct evidence files, and select a review reference to freeze the candidate. The checked source diff, composed operation resource, original finding and both observations bind the candidate. The built-in snapshot canary remains available for the documented snapshot scenario.

For a guided project whose original repair approval includes `integrate`, run `repair-integrate` with the exact `repair_id`, `candidate_sha256` and owner reference. The integration command commits the frozen source change on the recorded Git base and fast-forwards the matching project maintenance branch. The product repository and the queues stay independent. Use the project's maintenance checkout for the subsequent authorized PR to the upstream repository.

Use `run-supervise` action `usage-scope` to enumerate the coordinator and all assigned actor generations for a measured run. Bind the returned actor identities to observed host contexts and reconcile the complete host request streams before reporting operation totals.

## Update an installed release

Open `project-menu` in the dedicated Director service. Route the workspace operation `package-update` through `project-route`. Use the returned Setup entry with `update-preview <director-root> --input <request.json>`. With only the registered project IDs, Director resolves the official main revision and builds the release package. To select a previously approved archive, supply all three release fields together: archive, SHA-256 and full main revision. An empty project list selects the Director alone.

After explicit authorization to install, the same Setup entry accepts `update-request` with `projects` and the optional pinned release fields. Add `complete` with recipient IDs to expand existing providers to every operation. Use `director` for the service. The command signals active workers, waits for safe checkpoints, verifies the release and required registered worktrees, installs and checks all recipients, then releases only the owned pauses. Earlier pauses and unresolved questions remain. Use `update-activity` with an empty object to inspect one checkout. An active old client still needs an independently verified static checkpoint or natural completion.

The caller can supply a fresh `DU-` UUID in `operation_id` before launch. The JSON report records the ID, checkpoints, installation and recovery state. A timeout retains the original request. Use `update-inspect`, `update-resume` or `update-cancel` with the exact `operation_id` on the same entry. Cancellation during installation verifies restoration before release. After admission starts, finish continuation. Never delete an update barrier by hand.

To enable a hidden installation during an update, include a `hidden_install` map in the preview request. The following example changes only the first project.

```json
{"projects":["example","second"],"hidden_install":{"example":"maintenance/"}}
```

Only selected project IDs can receive a prefix. Omitted projects keep the existing profile setting. The installer requires a neutral change category, untracked tooling directories, effective ignore rules and no instruction bridges. The project can use `.gitignore` or `.git/info/exclude`. A Director that predates the option needs the verified release helper for preview.

Review the profile digests and each requested recipient's `hidden_install.before`, `hidden_install.after` and `hidden_install.ignore_check`. Each ignore entry identifies the path, source file, line and pattern. The seal binds the settings and effective rules. A changed rule requires a fresh preview before activation. Use the operation ID and seal for `update-apply` and `update-rollback`. Use the operation ID alone for `update-status`. Rollback restores the previous owned profile.

Use `update-reconcile` with an exact `director_run_id` for an older running record with complete assignments. The verified release helper supports preview before installation. Review the plan and terminal child receipts. Repeat with the returned digest as `expected_run_sha256` to confirm one transition. Retry the original confirmation after interruption. Managed runs, live work, unresolved questions and unverifiable receipts require separate recovery.

Preserve isolated external and verified terminal worktrees. Review registration and locator evidence. Resolve overlapping paths, claims and unknown owners before update. Apply and rollback retain the sealed topology, including proven missing terminal paths. Use `update-status` with `{"outbox":true}` to distinguish queued failures from confirmed original Pending tasks.

For a child profile changed by package update, supply the exact applied `update_operation_id` to `run-complete-assignment`. The update must bind the same child and both installation profile digests. Normal source, authority, check and integration requirements still apply.

Before `update-apply`, review each preview item: recipient path, flavor, installed version and target version, profile SHA-256 before and after activation, protected-state digest (`protected_sha256`) and planned write count, archive SHA-256, main revision, seal and the local evidence location (`evidence.journal`, `evidence.archive`). `update-status` returns the same items. Use `update-apply` with the returned operation ID and seal after that review. Inspect each recipient with `update-status`. Resume with the same operation ID and seal, or select `update-rollback` to restore owned generations. Apply and resume require the recorded recipient state exactly. Rollback accepts the same checkout, Git common directory, owner binding, queue and repository IDs and branch, a HEAD equal to or descending from the recorded HEAD, unchanged installation-owned files and business data, and a queue that only gained Pending entries. An applying or rolling-back journal blocks overlapping recipients, including a journal from a previous Director location. A journal at the current location resumes or rolls back with the original operation ID and seal; a journal from a previous Director location needs manual owner recovery. Settled and preparing journals never block, and an unreadable journal blocks until inspected. When an interrupted activation or rollback leaves the Director installation profile absent, `project-menu` and `project-route` write nothing and return the `director-package-update-recovery` prerequisite with the `update-status`, `update-apply` and `update-rollback` commands of the single proven journal. Inspect the operation with `update-status`, then resume or roll back. Several candidate journals give an ambiguous-recovery error, and a journal that fails the sealed proof is reported as unproven. `update-report` retries a retained failure occurrence against the original Skill Tree queue. When the original is unavailable, the Director retains the occurrence for later delivery. A delivered Pending includes a prompt to open in a separate session.

Obtain the release archive and the independently pinned bootstrap from the canonical `https://github.com/strexet/skill-tree.git` main release, with the approved digests from the published `SHA256SUMS`. Preview needs network access and the current main tip. The standalone bootstrap `unpack` verifies a saved archive by the approved SHA-256 and main revision; offline work covers apply, status, rollback and recovery of an approved operation. For a Director that predates the update commands, verify the bootstrap and archive digests, unpack the approved revision, and start `.skill-tree/common/scripts/director-package-update.py` from the sealed source. The verified installed Setup entry takes over after the Director is updated.

### Plan a delivery target

Use `target_branch` on an implementation route, plan assignment or managed selection to override the project integration branch for a single launch. Check the qualified ref, revision and any checkout mismatch warning in `plan-preview`. A managed launch requires the exact target checkout. Use the same frozen branch on resume. A missing target requires recovery before launch.

The independent Skill Tree maintenance clone reads the Director service setting `.skill-tree/integration.json`. All maintenance projects share that pinned upstream branch. A product override affects only the selected product launch. Release updates still use the verified upstream main revision.

## Revise and process Pending work

Preview `project-route` with `operation: pending-revise`, the selected `project_id`, one P-ID in `task_ids` and the intended `topic`. Inspect the current topic, project, queue and source hash. The preview grants no write. With explicit direct project authority, use the returned input for the selected child helper `workflow-state.py pending-revise <project> --direct-project --input <request.json>`. The original intake batch remains immutable. Any frozen processing plan still requires matching source evidence.

For existing Pending work, preview `project-route` with `operation: process`, the exact registered `project_id` and ordered, distinct P-IDs in `task_ids`. Review the selected project, queue and definitions. The returned `process_selection` describes a proposed assignment. Freeze the reviewed `child` and obtain owner approval for the proposal and process-only authority before `run-start`. Preview grants no write. Supply the reviewed `queue_sha256` as `expected_source_hash` at dispatch. Refresh the preview and review changes whenever a selected definition or queue changes.

For a single `child.task_id`, keep the exact `body_sha256` from the preview. For one promotion, include any distinct current Ready prerequisite T-IDs without external holds from the same queue in `tasks[0].depends_on`. In `run-start`, set the assignment entry in `process_spec_sha256` to the digest of the approved task object without `parent_pending_ids`. Include priority and dependencies when present. For resolution, hash the exact object containing `selectors`, `dispositions` and an empty `tasks` list. All digests use SHA-256 over UTF-8 bytes from `json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n'`.

For several existing Pending items, one process-only assignment can cover earlier intakes and individual entries in the same queue. Use the ordered `child.pending_items` pairs of `task_id` and `body_sha256`. Review the complete proposal before dispatch.

1. Copy the ordered P-IDs to `selectors` and give each P-ID exactly one disposition. For example, promote a requested fix with `promoted` and the matching task parents, close a superseded request with `resolved` and a reason, or keep an open question with `retained` and a reason. A selection with only resolutions and retentions uses `tasks: []`.
2. Compute `process_spec_sha256` for the whole approved object containing only `selectors`, `dispositions` and `tasks` using the canonical digest above. Preserve the P-IDs in task parent lists. Add `expected_source_hash` only to the dispatch request. Inspect the receipt before any further operation. Repeat the original request unchanged after an acknowledgement loss.
3. Original intake evidence for each recorded batch remains required. Partitioned intakes require the original assignment and partition authority. Implementation requires a separate grant.

For a new batch with frozen `child.items`, follow the original intake receipt through processing.

1. Preview and freeze an assignment with the approved intake and process effects, a stable `intake_batch_id`, ordered `items` and distinct symbolic item keys. Include the approved partition when applicable.
2. Before `run-start`, construct the approved processing object with only `selectors`, `dispositions` and `tasks`. Use the original item keys in order for selectors, disposition keys and task parent lists. For a partition, use only primary members. Keep task keys, dependencies and the rest of each specification unchanged. Hash the resulting object using the rule above and supply the digest for the assignment.
3. Dispatch intake. Inspect the returned Pending IDs and the recorded receipt with `run-status`. Convert the approved item keys in the three locations to the corresponding exact P-IDs. Dispatch processing with the current `expected_source_hash`. Inspect the recorded result before any further action.
4. When a batch depends on an existing Pending item in the same queue, include the process-only prerequisite assignment in both `depends_on` and `intake_before_processing` on the batch assignment. Name the original P-ID in an item’s `pending_depends_on`. Select both assignments. Dispatch the batch intake first, then process the prerequisite and finally process the batch. Other dependency and write-scope checks remain in force.

## Read project guidance and queue observations

For `project-route` with `operation: skill-tree-clarify-tasks`, select distinct prioritized `task_ids`. Inspect the child, current queue digest and `clarify-start` input before continuing under the selected authority. The preview grants no launch. An intake route lists the ordered commands and objective fields. The caller allocates the original `OB-` UUID, supplies a null current digest on creation and retains the returned objective identity for later revisions.

When a plan has no explicit target and no project integration setting, the default remains `develop` when available. Otherwise the planning adapter checks the local `refs/remotes/origin/HEAD` symbolic reference and the corresponding direct remote branch. Refresh tracking references before planning. An explicit missing target stays unavailable. Use repository-relative write paths without a trailing slash.

Inspect `queue_observation` on dispatch and in the recorded status. Compare `frozen_sha256` with the observed pre-effect `current_sha256`. Unknown historical observations cannot establish an unchanged queue. A difference requires inspection and never bypasses the selected child source guard. Use `request_sha256` for the effective request and `wrapper_sha256` for dispatch replay. An expected update preview hold identifies the recipient and the active condition. Resolve the reported condition before repeating the preview.

A general project with a single root solution and `global.json` can expose the `dotnet-test` unit recipe. The recipe uses `--no-restore` and requires existing restored dependencies. Discovery reads inputs without running project code. Several solutions require an explicit choice through a declared validation recipe. Resolve the workspace descriptor field `setup_entry` relative to the service directory `.skill-tree/.director`.

## Release downloads

The optional update-preview request field fetch_timeout_seconds overrides the Director profile setting of the same name. The default is 120 seconds per Git network step. Use an integer from 1 through 900. The sealed plan retains the value for online freshness checks. After a timeout, retry preview with an appropriate limit and verify the current main revision.

The downloader fetches a shallow filtered main tree, verifies the pinned commit, reads the verified resource map and requests only selected blob identifiers. A server ignoring the filter can transfer extra objects before Git reports the refusal. A reported filter refusal blocks publication. Local object reads disallow network protocols and lazy fetches. Missing, oversized or mismatched objects block package creation. Supplied archives still require an exact official rebuild.

### Retargeting boundary for an independently registered Core run

The Core `run-retarget-preview`, `run-retarget-apply` and `run-retarget-reconcile-*` operations act on one exact independently registered undelivered remote run. A Director dispatch and a wave assignment retain the original dispatch workspace, target, authority and ownership bindings. The Core retarget transition rejects dispatched Director runs, wave runs, reviewed local delivery and unresolved handoffs. Do not retry a blocked retarget by rewriting the assignment, replacing the launch base or supplying an ordinary project default. Invoke the owning recovery flow for any unsupported dispatch or independently approved replacement. No Director handoff acquires publication or merge authority from Core reconciliation metadata alone.

## Restore context after compaction

Run the installed What’s Next helper with `python3 -I -B scripts/whats-next.py <checkout> --compact-context`. For an external registered checkout, add `--director-root <director>`. A shared workspace marker selects the Director menu. The menu requires a verified whole project and status access. A standalone checkout uses Core. The canonical queue fingerprint distinguishes projects without exposing paths.

An open project pause comes first. The helper checks local ownership, queue snapshots, profile identity, reader digests and current branch restrictions. The response summarizes recorded responsibilities, restricted roles and release evidence. Named actors stay private. Inspect the original records before acting. A three-second worker deadline, oversized inputs, missing records or conflicting observations preserve every hold. The response fits 2048 bytes. Restored context grants no authority.

## Install compact context hooks

Preview an installation with `--dry-run` and inspect the context hook path, matcher, command and timeout. An explicit Claude Code installation uses `.claude/settings.local.json` on POSIX. Pass `--no-context-hooks` to remove the verified group and retain the opt-out. Pass `--context-hooks` on a later provider installation to enable the group again. Use provider selection with `--only`. Keep local settings private and out of version control. A dedicated Director installation manages settings at the outer workspace. A second owner of the same hook requires resolving the existing installation first.

[Claude Code](https://code.claude.com/docs/en/hooks) and [Codex](https://developers.openai.com/codex/hooks/) receive advisory plain text for `SessionStart` with source `compact`. Codex integration requires explicit `--context-hooks`, a matching [Codex CLI 0.136.0 contract](https://github.com/openai/codex/blob/rust-v0.136.0/codex-rs/core/tests/suite/hooks.rs), a trusted project and manual review of the exact entry in `.codex/hooks.json` through `/hooks`. Review again after changes. The installer leaves trust decisions to the owner. [Gemini CLI](https://geminicli.com/docs/hooks/reference/) offers an advisory event before compression. Gemini CLI and other unqualified hosts remain inactive.

The command checks the installed reader hashes before restoring local context. The worker has three seconds within a five-second host timeout. Keep every hold if a timeout, missing profile or route conflict prevents full coverage. Ordinary startup, resume, clear and unsupported events add no context. Fixture checks run the installed command with simulated input. Native execution and host trust remain unverified.

Use `--verify` to check ownership, reader hashes and the exact hook group. Restore any edited group from verified settings before retrying. Reinstalling preserves unrelated settings and the recorded opt-out. Uninstall removes only the owned entry when the last provider destination is removed. Core uses the normal installation journal and guarded rollback. Director records the transition hashes in the workspace descriptor and reconciles the exact settings on retry.

## Inspect repeated objectives

Use `run-duplicates` with the original `director_run_id`. Compare the pinned intent, queues and selected assignments. Inspect changes to validation and dependencies in the matching plans. For intentional separate work, use the new plan and supply `separate_from` on `run-start` with each matching open run ID mapped to the current run digest. Require explicit owner confirmation and retain the original dispatch protections.

For a verified idle predecessor with one later completed match, present the preview to the original owner. Only an explicit decision to cancel that predecessor allows a second `run-duplicates` call with the original ID, the owner message evidence in `owner` and the exact `expected_preview_sha256`. Repeat the same request after interruption. Preserve the completed run and all child outcomes. A changed record, pending dispatch, question or ambiguous match requires another inspection.
