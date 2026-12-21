# Future Task Workflow

## Queue responsibilities

Pending Queue contains understood intake awaiting research. Prioritized Next Changes contains researched executable tasks. Backlog contains deferred issues and investigations. The agent never selects implementation work from Pending Queue or Backlog.

Add Pending preserves imperatives and conditional branches in the future task description without executing the described operations. A separate explicit owner instruction to capture, process and implement supplies the subsequent workflow scope. The [intake contract](pending-task-intake.md) owns the distinction; descriptive verbs and helper source text never independently activate a controller.

## Compact discovery before task decisions

For a multi-task comparison, run `workflow-state.py task-status <root> --input <request.json>` with `{"view":"compact","group":{"queue":"prioritized","topic":"example"}}`. Exact `selectors` or the default next task also work. Choose IDs from the returned rows. Keep document order for ties. For a known single task prefer the ordinary complete read when discovery saves no input.

Before a decision or write, repeat the same request with `expected_snapshot` from the returned `snapshot` and `expand_ids` containing the exact chosen IDs. Read the entire returned requirements, prerequisite statuses, holds, decisions and verified evidence. Resolve outstanding decisions through the owning workflow. Read required artifacts and expand any retained compact output through `receipt-read` before relying on the contents. A changed snapshot requires fresh discovery. Unavailable material requires inspection through the original full reader and blocks dependent action. The existing writer, run, decision and receipt guards remain mandatory.

Count discovery, expansion, repeated retrieval, corrections and delegated reads per accepted operation before enabling the compact route for a workload. Compare wrong selections, omissions and missed holds against the detailed route. Keep detailed reads when quality or savings remain unverified.

## Process Pending

Before requesting plan review, run `workflow-state.py process <repository> --standalone --preflight --input <proposal.json>`. Use the same exact selection and source guard intended for the writer. Resolve all reported wording, dependency, validation and recipe issues and repeat the preview. With no explicit controller, preflight and reviewed application select only the queue, even with multiple active controllers. The guarded writer uses the exact task and processing IDs from the reviewed proposal. An unreviewed invocation allocates independent IDs. The projection includes required post-processing holds and lists changes to existing parent contracts. A configured clarification uses the same marker for the preview and guarded publication.

Use a Pending orchestration context with `purpose: processing`. Submit the complete proposal as `processing_proposal` to `orchestration-plan` with the returned `proposal_sha256` as `plan_digest`. The plan admission verifies the proposal before a review actor can receive work. After acceptance, run the ordinary `process` command with the same input and `--proposal-sha256 <reviewed digest>`. The writer checks the live source, dependencies, recipes and task contracts under the canonical writer. Existing plugin, clarification and authority requirements still apply.

Inspect `pending_depends_on` before choosing a processing scope. Include an open prerequisite only within an approved selection. Processing derives Ready dependency edges from all known promotion members. Every processing pass stores the receipt under `.skill-tree/history/processing/`. A prerequisite resolved without promotion satisfies a dependent through that recorded resolution and adds no Ready edge. A resolution without a stored receipt satisfies a dependent only through a `released_pending_prerequisites` entry on the dependent's promoted disposition. The entry maps each released P-ID to a nonempty reason, and the receipt records the release. A dependent remains in Pending when an open prerequisite lacks promotion evidence or a promoted member has a terminal outcome other than completion. A proposal that would publish a Ready task with an unresolved Pending prerequisite fails before queue or receipt changes.

Resolve optional Pending IDs or exact normalized names before mutation; no input selects the Pending Queue. Absent/ambiguous selections stop without fallback. Read repository rules, document map, relevant current documentation, implementation, configuration, assets/data, tests and source history when needed. Never process from future.md alone.

For an explicit topic or intake batch group, preview the Pending queue with `group-selection`. Report exact selected identities and freeze the inspected source hash. Pass the exact nonempty P- list to Processing as `selectors`. Stop on invalid, empty or stale selections and inspect the group again before any mutation.

Verify scope, duplicates, existing behavior, dependencies, observable outcomes, failure paths and validation availability. Split excessive tasks into independently executable units; retain every originating Pending ID. Merge only compatible intent and relationship context. Clarify product choices with contextual options and recommendations. Missing mandatory context remains Pending with an explicit blocker. Promote researched work after essential intake intent is resolved. Record created, reused, retained and resolved identities. An enabled matching after-Processing obligation creates a visible blocked task through the shared clarification session. No implementation is implied.

### Task prerequisites

During processing, put each required queue dependency in the proposal for the dependent task. Use full T-IDs in `depends_on` for existing tasks and `@key` for another output of the same proposal. Include the list for a single Director promotion. A reused task keeps prior links. Processing combines the reviewed list with inherited dependencies and Pending promotion evidence before validating the graph.

Use one bullet per direct task prerequisite under `Prerequisites:`. Start the bullet with the T-ID, optionally in backticks. A short display ID such as `T-1234abcd` must identify a single prioritized or completed task. Preflight and apply check the leading ID against the final direct links of each new or reused task. A missing link requires a corrected proposal and fresh review. Other mentions, examples and prose grant no dependency or launch authority.

Before handing off, compare the processing receipt's `task_dependencies` with the refreshed task index. Report unresolved dependencies during processing. Full Cycle uses the saved graph.

### Shared policy invariants

When source research identifies a rule shared by several permission, removal or lifecycle transitions, declare the exact invariant names in `required_policy_invariants` on the Pending item or in the Process disposition. A retained disposition records the unresolved rule or decision as a blocker and preserves the declared invariant names. Ask the owner for an explicit product decision when the source leaves the rule unresolved. Processing verifies that promoted or explicitly reused contracts cover each required invariant for the original Pending ID.

Add optional `policy_invariants` to the task Validation JSON. Each invariant has an `id`, a plain `rule`, `evidence` and `transitions`. Key each transition by a stable name. Each transition maps `allowed` and `forbidden` to distinct Acceptance criteria through objects with `check_id` and `criterion`. Several cases can use the same check when the mapped criteria cover both outcomes.

Source evidence uses `kind: source`, a canonical repository-relative `path` and the file `sha256`. An unresolved owner rule uses a manual product decision with Pending context, purpose `policy-invariant`, an exact `policy_invariant_id`, and the rule as the accepted option text. Populate `pending_policy_contexts` with the selected Pending IDs and current `policy_semantic_fingerprint` values from the Pending read. Bind the accepted decision as `kind: owner-decision` using `decision_id` and `acceptance_digest`.

## Processing Result and Next Action

After researched dispositions, read the refreshed index and report created, reused, retained and resolved tasks by title with ID. Print the current Prioritized Next Changes in descending integer priority, preserving document order for ties. Each row includes title, ID, priority, a brief intended result and Ready/Blocked state; identify unmet dependencies and material decisions. Retained Pending blockers remain a separate concise summary. Empty or unchanged queues require explicit reporting, not invented implementation work.

Standalone Process Pending stops after research and reporting. Present viable next actions, including implementation of a selected task, research or clarification of retained work and stopping. Apply the [visible owner handoff contract](decision-governance.md#visible-owner-handoff). Place the marked recommendation last among the options and explain the choice after the list. Recommend the highest-ranked executable scoped task through Work Through Next with an exact ID. Report any higher-ranked blocker and explain why the recommended task can proceed. If no executable task exists, recommend the concrete missing decision or dependency research.

When the developer has not already selected the follow-on operation, end the ordinary reply by asking the developer to choose a task ID or another action. Wait for an actual answer before implementation or root-run creation. Silence, preselection, readiness and the recommendation establish no implementation instruction. An explicit order to process and implement the selected scope supplies the follow-on instruction. Presenting a task-choice handoff grants no execution or commit permission.

Process Pending invoked by an explicitly launched or explicitly resumed Work Through Next/Implement All controller returns the scoped processing receipt to the controller. The controller automatically chooses the recommended eligible next unit through checkpointed advance/next selection, without a routine next-action question. Eligible work remains restricted to the selected root's required closure or the frozen Implement All snapshot plus required descendants. Global queue recommendations cannot replace the root, expand the snapshot or implement deferred findings. Captured nonblocking findings process once at flow completion and remain deferred.

An active checkpoint alone supplies no instruction to resume implementation after a standalone Process Pending request. Explicit controller invocation determines automatic-continuation context. Material clarification questions, unsafe isolation, mandatory validation failures without a repair path, an exhausted optional task-specific budget, repeated unchanged failures and no-progress/dependency-cycle stops remain binding in every mode. Completed flows report outcomes and deferred next choices; completed flows never automatically start another root or snapshot.

## Post-processing task applications

Before and during Processing bind the selected Pending IDs. After Processing binds actual prioritized T-task IDs. The Processing transaction writes the same stable T-task, the blocking marker, the shared `required-processing` clarification session and the frozen obligations together. A matching typed editorial or interview application starts the shared hold. Core-only and generic-only Processing keep researched task readiness and create no automatic session. Generic hooks retain ordinary invocation and readiness. A mixed ordered chain keeps each eligible generic occurrence alongside the typed applications. A blocked task remains visible in the prioritized list with the current prerequisite.

Use the recorded session and original after-Processing event to start the configured ordered chain. Each compatible occurrence retains separate parameters, results and identity. For a returned contribution, register the original result through `clarify-processing-contribute`, then use ordinary `clarify-round`, `clarify-answer` and `clarify-revise`. A question from the wording editor uses the shared session. Interview rounds continue within the same session. Accept each contribution against the current task before preparing the next occurrence.

An accepted change after an editorial pass can require an affected wording recheck. A later configured editor operating on the current task can fulfill the same requirement when the package, application, effective parameters and instructions match. When the configured chain ends with a remaining recheck, `clarify-processing-recheck` records the affected original occurrence for a separate guarded invocation. The recheck uses the same frozen package, parameters and instructions. Earlier accepted occurrences remain in history. Current results and required answers precede the clarity recheck and final specification acceptance.

A required child promoted through Processing adds the exact dependency to the parent task. Complete any open parent post-processing session before promotion. For a released parent, the same transaction records the dependency revision and restores the hold. Reconcile original parent invocations and prepared checks before attachment. Existing progress remains available after the affected obligations and current acceptance complete.

Manual records actual owner answers and final confirmation. Auto uses current delegated decision references under the recorded owner grant. Fact-dependent answers bind the current offered fact fingerprints. A final Auto decision starts after the current plugin results and clarity recheck, under the current adoption generation. The final guarded transition removes the recorded task marker and publishes Ready. Failure, cancellation, missing capability, unresolved findings and configuration drift retain the implementation hold. Explicit configuration reconciliation preserves the original history and records the new obligation. Apply the existing standalone or controller handoff after processing.

## Explicit task clarification contract

An owner-invoked task/group interview uses exact selected Prioritized identities, researched source facts and dependent question rounds. The agent presents the current independent frontier with numbered questions and recommendations, obtains actual current-mode answers, revises affected tasks and rechecks clarity. Manual waits for actual owner submissions. Explicit Auto state consumes bounded delegated decision references with actual origin retained. Silence and displayed defaults supply no answers. Explicit clarification requires no plugin engine or implementation run.

The [metadata contract](workflow-metadata.md#task-clarification-contract) owns the controller interface and session guards. Separate canonical session files preserve scope and round state without implicitly selecting a parked implementation run. Task revisions preserve identities, provenance, optional validation headers and unrelated progress through guarded owned transactions.

Full queue/session bytes guard writes; separate semantic task identity guards confirmation. Semantic changes reopen affected answers and final confirmation while retaining unrelated answers. Formatting-only changes preserve confirmation. Completion requires an empty decision frontier, concrete task/acceptance/validation definitions and current mode-specific acceptance: actual owner confirmation in Manual or a separate current bounded specification decision in Auto. Explicit switching preserves history, reconciles original pending actors and requires new current-mode acceptance. Completion never starts implementation. Required interview holds and source drift remain explicit across interruption, resume and cancellation.

The compatible state interface retains Manual defaults and legacy owner history. Default-Auto operation routing requires qualified core orchestration and an owned installed snapshot; state-schema availability alone never activates actors. Installation consent, publication authority, required checks and external approvals remain separate obligations.

## Implement Next

Select the highest integer priority in Prioritized Next Changes; document order breaks ties. Explicit task ID/name selects only an exact prioritized match. Absent/ambiguous or blocked selections stop; no fallback. Read applicable rules, selected task questions, relevant docs, source/config/assets and tests before implementation. Never implement from future.md alone.

Use minimal task-scoped changes and existing infrastructure. Clarify material product/acceptance uncertainty before editing. Capture understood durable implementation/validation findings through Add Pending: required blockers/subtasks receive highest-open-plus-one priority; nonblocking findings receive root-minus-one priority unless explicitly overridden. Preserve identities and observations separately from inferred causes. Use [automatic workflow error capture](pending-task-intake.md#automatic-workflow-error-capture) when an observed error occurs in any phase. Error capture retains the occurrence alongside the current checkpoint. Use meaningful dependency tasks for surviving required work.

Perform authorized validation and review; record individual acceptance results, limitations and matching source/evidence. Required unrun checks prevent completion. Update current documentation. Create the scoped task commit before persisting the terminal outcome and removing the task. Preserve unrelated staged, unstaged and untracked changes. Record only the verified commit. Remote publication and scheduling require separate authorization.

## Prioritized body

Small tasks contain Goal, Touch, Validation and Acceptance. Larger tasks include Current behavior, Desired behavior, Discovery allowance, Out of scope, Implementation constraints, Questions and required clarifications, Documentation updates and Risks when substantive. Blocking questions use `[Unresolved - blocks implementation]` and status Blocked pending answers; Ready tasks contain no blocking questions.

Validation owns the structured check plan from [validation policy](validation-policy.md). Each check records a stable ID, profile recipe ID, criterion mapping, relevant source/test paths, parameters, assertion and immediate/boundary timing. Acceptance contains unique observable bullet criteria. No mandatory empty sections or section-count boilerplate exists.

Implementation begins through `begin`; awaiting-validation progress resumes checks without implementation. Execute focused Red/Green promptly; `implemented` schedules outstanding boundary evidence. Use `prepare-check` before execution and recover the original attempt when transport is uncertain. Record actual results through `record-check`, then complete only with current passing check receipts. Read-only inspection and intake remain available when profile admission blocks execution. Standalone Implement Next uses the selected Git worktree and checked-out branch. Use `--standalone` with leaf commands and set `implementation_operation: "implement-next"` in the initial `begin` input. Controller leaves inherit the recorded run policy. Pass exact owned file paths as `changed_files` to `implemented`. Use the returned `git_review_identity` for the task decision frame. Pass the current clean decision frame ID as `review_id` to `complete`. Recover the identical request after an uncertain completion. Standalone Implement Next never implements another group member or creates a controller implicitly.

## Process transferred Backlog work

Read the complete Pending body and the original Backlog metadata in the [transfer batch receipt](pending-task-intake.md#transfer-from-backlog). Incorporate the original goal, evidence, constraints and acceptance requirements in the researched task. Typed T-ID dependencies carry forward to produced or reused prioritized tasks. A missing required dependency stops promotion before queue changes. Retain a Pending blocker with the exact missing prerequisite when research cannot resolve the dependency.

When the owner selects a legacy Backlog finding for closure, compare the exact B-ID against existing outcome history or verify the [delivered release evidence](pending-task-intake.md#reconcile-a-delivered-backlog-finding). The reconciliation action records the result without creating a Pending or prioritized task.

## Cross-session decision verification

Before treating an earlier owner decision as open, inspect the canonical queue through `decision-trace` with the original Pending ID, topic or recorded source. Consult the processing receipt, remaining prerequisites and delivery record. Report an unverified outcome as unknown. A later owner decision can lead to separate work outside an earlier pull request.

## Resume and revise a clarification

Keep the original `task_ids` and current session and queue guards. After partial completion, `clarify-resume` lists proven historical members in `completed_task_ids`. Edit only live members. Confirmation still binds the original scope and retained fingerprints. Missing tasks without completion evidence block changes.

In `clarify-revise`, each selected task can include an integer `priority` for an unclaimed Ready task. Document order breaks ties. Use top-level `applied_answers` with distinct question IDs only when the revision applies the corresponding current manual decisions to bound fields. Other affected answers and dependent decisions require rechecking. A semantic change always requires a fresh clarity check and confirmation. Inspect `task_revisions[-1].stale_sessions` for other affected session IDs and task IDs. Resume each affected hold before admission.

For Git-backed facts in `clarify-round`, supply `path`, `sha256`, full `git_ref` such as `refs/remotes/origin/develop` and the inspected `commit_oid` in each source. Refresh remote tracking data before inspection. The local ref, commit and blob must still match. Omit both Git fields for ordinary checkout evidence.

An explicit manual session can preserve an advance instruction to record owner answers without another wording review. Record every answer as `submitted-answer`. For `clarify-confirm`, include the normal scope and fingerprint guards and evidence with `kind: advance-owner-answers`, the owner message `reference`, `instruction: record-without-reconfirmation` and `answers` mapping each question ID to the exact submitted text. The record retains `wording_approved: false`. Required interviews, processing and delegated decisions retain separate acceptance rules.

## External prerequisites

Pending and Ready headers accept an optional external_prerequisites list. Supply a unique reference and reason per outstanding condition. Processing preserves the union across contributing requests. A pending external condition blocks selection and launch, including required dependencies and Director assignments.

Use satisfy-prerequisite at the original queue with task_id, reference, expected_source_hash and evidence. Evidence requires kind owner-message and an explicit owner reference. A successful operation records the full condition and evidence under the external-prerequisites history directory and removes only the satisfied condition from the open list. Retry the original request to recover a missing acknowledgement. Completion in another repository grants no implicit satisfaction.

## Process existing Pending selections

Director plans can select pending_items with an ordered list of exact task_id and body_sha256 pairs. Each selected entry must belong to the same canonical queue. Use process as the sole assignment effect. Approve the exact selectors, dispositions and tasks together. The current queue hash accompanies dispatch. Core verifies original intake membership for each batched item. Different intake batches and individual requests can share one selection. Existing partition authority remains mandatory.

### Process an exact selection during concurrent intake

Queue-only intake from the canonical checkout requires no run selection. Preserve explicit run ownership for controller work. Expand displayed prefixes to verified full Pending IDs before submission. Only promoted parents belong in `parent_pending_ids`. Keep resolved and retained entries in the dispositions map.

Use stable policy sources outside the declared Touch paths. Review stale rules and rebind evidence through clarification before implementation. Preview checks policy evidence for selected Ready work and dependencies.

An unrelated Pending addition can preserve an accepted Processing plan. Keep the original proposal bytes and digest. Refresh only the outer command guard after inspection. Verify selected fingerprints, the unchanged sections outside Pending, execution inputs, projected contracts and affected consumers. The writer compares current inputs again and binds one receipt to the accepted scope. Without a matching acceptance retain the original queue hash requirement. On material drift repeat preflight and review. For a checkpoint-only race preflight retries once before stopping.

Before completing a source repository group, synchronize packages and refresh the candidate manifest. Verify tracked common source digests before acceptance.
