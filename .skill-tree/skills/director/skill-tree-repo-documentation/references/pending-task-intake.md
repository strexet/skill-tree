# Pending Intake

## Invocation boundary

An Add Pending invocation captures future work. Imperatives and conditional actions inside the future task description remain task requirements, including requests to find, inspect, implement or fix an entity. Descriptive verbs never supply immediate execution authorization. Necessary intake reading and duplicate checks remain permitted.

For a Figma request, capture node lookup, a missing-node stop/report condition and a found-node design-implementation/current-version-fix condition together. Intake preserves both branches without searching Figma or executing either branch. Clear intake-only intent requires no question about starting the described implementation.

A separate explicit owner instruction such as `Create Pending, then process and implement the task` supplies scope for the subsequent requested workflow. Capture first, report the Pending identity, then invoke the requested processing/controller operation under existing selection and authorization rules. The intake helper only creates Pending work; a source field or embedded imperative never dispatches another operation. Missing material subject, change or outcome still requires clarification.

## Selection and plan review

For plan review before intake, run `workflow-state.py orchestration-start <canonical> --input <request.json>` without `--standalone` or a run ID. Supply the original request scope, stable request ID, executor, authority, mode and current queue digest. For Add Pending, use `kind: "request"`, `purpose: "add-pending"`, the request identity and the content and semantic fingerprints of the original instruction. An accepted plan precedes the guarded `intake <canonical> --standalone --input <intake.json>` write. A registered task uses the selected checkout with the exact `--run-id` for orchestration.

## Request understanding

Establish the subject, target component, requested change and observable outcome from the request and relevant current documentation. Clarify material ambiguity with contextual choices and a recommendation. Required answers precede insertion; silence never supplies an answer.

Keep intake brief. Deep implementation research, detailed alternatives and complete acceptance planning belong to Process Pending. Preserve constraints and exact technical examples; translate request prose into English. Check existing Pending/Prioritized/Backlog entries for duplicates. Explicit update/reuse requests permit scoped changes; ambiguous duplicates require clarification.

Return the Pending title, identity, priority, relationship and deferred details. Intake neither promotes tasks nor grants execution/commit permission. Ordinary Add Pending requires durable work remaining independently actionable after the current operation. Use the automatic workflow error capture contract for observed errors, including transient or recovered errors.


## Automatic workflow error capture

Across every operation and execution phase, report each observed bug or error to the owner in chat with the concrete symptom and impact. Capture the error automatically, including an error resolved during the current run. Report the returned Pending ID and keep the original task under the current stop and authority rules. Expected behavior of deliberate negative controls records ordinary check evidence.

After identifying the canonical receiving project and inspecting the current queue SHA-256, run `workflow-state.py capture-error <project> --standalone --input <report.json>` with the bundled workflow helper. Local capture uses the explicit direct project route when the owner has selected direct Core operation. Local project capture preserves the current run, phase and admitted scope. The occurrence fields use JSON strings, including `inputs`. The `steps` field is a nonempty array of nonempty strings. The `evidence` field is an array of nonempty string references and may be empty.

Serialize error captures per receiving queue. After each confirmed write, verify the occurrence receipt and refresh the queue SHA-256 before the next capture. On a stale guard or uncertain response, inspect the original occurrence and receiving queue before any retry. Reuse an existing receipt. For an absent occurrence with unchanged scope, preserve the original report and occurrence ID and refresh only `expected_source_hash`. Distinct occurrences need distinct IDs even for a repeated failure signature.

For a shared Director workspace, select the exact area and queue ID from the current Director assignment or verified project selection. Use the verified Director Setup entry with `director-entry.py project-capture-error <director-root> --input <request.json>`. Supply `project_id`, `queue_id` and the unchanged occurrence object as `report`. The registered project must allow `intake`. Use `project_id: coordinator` with the verified coordinator queue ID for Director coordinator errors. Keep the same occurrence ID and report for retry. Refresh only `report.expected_source_hash` when the receiving queue changes.

When a failed Core or Director command returns `producer_observation`, retain that exact object with the original error text. The object identifies loaded Python code at the bundled raise site and binds the text to that observation. The observation checksum detects altered bytes. Unobserved external failures retain unknown producer identity. The receiver records the reporting route, recorder and owning queue once per occurrence. Historical occurrence replays return the original result across upgrades. Read retained identity evidence with `workflow-state.py workflow-error-provenance <project> --id <ER-ID>`. Earlier receipts report unknown producer and recorder.

The JSON report requires `occurrence_id` (caller-held `ER-<uuid>`), `expected_source_hash`, `component`, `signature`, `title`, `phase`, `revision`, `environment`, `error`, `inputs`, `steps`, `reproduction`, `expected_behavior`, `observed_behavior`, `impact`, `recovery_status` and `evidence`. Include exact `task_id` and `run_id` when available. Use a concise English title and a stable component and signature. Keep volatile details in the exact error and evidence fields. Use an ordered, nonempty list of attempted reproduction steps, a list of evidence references and a reproduction status of `confirmed` or `unconfirmed`. Preserve exact observations, identify missing evidence and omit secrets. Keep the report within 128 KiB and refer to retained evidence for longer output.

The first occurrence creates a Pending defect with the complete report. A different occurrence ID with the same component and signature adds immutable evidence to the matching defect, including an active task promoted from the original Pending record. A new occurrence after closure creates a new Pending defect linked to the earlier record. Record later recovery as a new occurrence with the same component and signature. The result returns `pending_id` and `evidence_path`. Report a failed capture in chat, retain the request locally and retry with the same occurrence identity and current source guard. Replaying the same report returns the original result. Conflicting reuse of an occurrence ID stops before changing the queue.

## Semantic classification and priority

Before translating or summarizing the original request, classify the requested work by meaning. Reports of a bug, issue, critical problem, `баг`, `ошибка` or `дефект` describe a defect when existing behavior fails or produces an incorrect result. Recognize obvious misspellings such as `issuee`. Keyword presence alone is insufficient: negated defect claims, issue-management features and requests to add a bug classifier remain ordinary requests when the requested work introduces a capability rather than repairs failing behavior.

Agents pass `classification` with `kind` equal to `defect` or `other` and a concise English `reason` recording the semantic decision. The deterministic helper validates and retains the decision, then enforces numeric priority. The helper does not perform natural-language inference or call a model. Existing programmatic callers without classification retain existing defaults; Add Pending agents always supply classification for owner requests. Local reviewed classification fixtures qualify the payload/priority contract rather than actual model adherence.

An owner-specified numeric `priority` or `relative_priority` wins over the defect default. Supply numeric priority only for an explicit owner override; never pass the ordinary default 100 as an implicit override. Relative placement uses an exact open task ID and an `above` or `below` direction, producing the anchor priority plus or minus one. Competing numeric and relative instructions require clarification before helper invocation. Explicit `low_priority: true` gives defect reports priority 25 when no numeric/relative override exists.

A defect report without an explicit owner priority receives the maximum current integer priority among open Pending, Prioritized and Backlog entries plus one, including blocked prioritized tasks and excluding terminal history. An empty queue uses the existing default-100 baseline and produces 101. Existing negative priorities remain valid. Ordinary requests retain current default, low-priority and relationship-specific rules. The policy applies during new intake and never retroactively reprioritizes existing work.

```json
{
  "title": "Preserve saved edits after restart",
  "description": "Saving loses the last edit after restart.",
  "expected_behavior": "The saved edit survives restart.",
  "classification": {
    "kind": "defect",
    "reason": "Existing saved state fails to survive restart."
  }
}
```

## Atomic grouped intake

Use `pending_depends_on` for an understood prerequisite that still has a Pending identity. Pass exact current P-IDs, or give batch items distinct lowercase `key` values and reference any item as `@key`. The intake writer resolves batch references before insertion, validates the entire prospective graph, and retains the exact resolved P-IDs in the original receipt.

The existing single-item payload retains the single-item response. Add Pending assigns one caller-held `intake_batch_id` in canonical `IB-<uuid>` form per owner invocation, including an invocation for a single item without a topic. Include the inspected queue source hash. An item can specify a `topic`. A multi-item request supplies `items`, the batch identity and the source guard in one envelope. Adjacent independent requests use separate identities. Existing unkeyed programmatic single-item requests retain the legacy shape.

The canonical writer validates prospective items in request order. The queue, index and compact receipt commit together. The receipt records UTC creation, exact ordered Pending identities and the request SHA-256. The same batch identity and semantic payload returns the original result, including after promotion. A changed request conflicts. Replay can reconcile stale derived navigation without rewriting the controller.

## Transfer from Backlog

Use the installed Add Pending operation for an owner request to move one or more selected Backlog findings. Resolve exact B-IDs in the receiving project. Call `workflow-state.py backlog-transfer-preview <project> --input <selection.json>` with `{"backlog_ids":["B-<uuid>"]}`. The preview returns the canonical queue, selected task bodies and queue source hash.

Use `workflow-state.py backlog-transfer <project> --input <request.json>` with the same ordered `backlog_ids`, a caller-held `intake_batch_id` and the preview's `expected_source_hash`. The queue writer creates the Pending items, removes the selected Backlog entries and writes the queue index and batch receipt in one transaction. Retry the same batch and selection to recover the original P-IDs, including after processing. Retain the source entry if the requested transfer fails before the transaction is recorded.

Pending retains the original body, priority, topic, relationship and typed task dependencies. The batch receipt records the original Backlog identities, header metadata and source fingerprints in the same order as the Pending items. Use the receipt and `parent_pending_ids` to trace a prioritized task back to the original B-ID. Process Pending must account for the full source context, including unresolved questions and acceptance evidence.

## Reconcile a delivered Backlog finding

Use reconciliation when an owner asks to close an exact Backlog entry for work already delivered. Inspect the selected B-IDs and queue hash with the Backlog preview. Call `workflow-state.py backlog-reconcile <project> --input <request.json>` with the selected `backlog_ids` and `expected_source_hash`. A matching successful task outcome can close an exact legacy record when the recorded commits and acceptance evidence remain verifiable. An existing verified closure returns the original outcome on retry.

For a finding without a terminal outcome, supply `release_evidence` keyed by the selected B-ID. Each proof contains `fix_commit`, `release_commit`, `release_ref` and `acceptance_manifest` with a tracked path and SHA-256. Use the project's actual delivery tag or remote-tracking ref at the release commit. The fix must be an ancestor of that commit and include the exact `Skill-Tree-Backlog: B-<uuid>` commit trailer. Use a tracked JSON manifest with `schema: 1`, `format: skill-tree-backlog-acceptance`, the exact `backlog_id` and `fix_commit`, and an `acceptance` list. Record the actual passing verdict for every original criterion in the manifest with one or more separate tracked check evidence paths and SHA-256 digests from the release commit.

Unverified records stay open with a reason. A verified closure retains the original B-ID and evidence in task history and removes the selected Backlog entry in the same queue transaction.

## Revise an existing Pending item

Use `workflow-state.py pending-revise <project-root> --input <request.json>` with an exact `pending_id`, the complete queue `expected_source_hash` and only the selected replacement fields. Supported text fields are `title`, `description`, `expected_behavior` and `context`. An intentional `topic` change accepts a lowercase kebab-case key, including for previously grouped work. Supply `pending_depends_on` as a replacement list of distinct current P-IDs. An empty list clears prerequisites. The writer rejects missing new dependencies, duplicates and cycles. The original source, priority, batch receipt and unselected fields remain intact. Reread the changed item and use the returned `source_hash` for later operations. A Pending revision grants no processing or implementation authority.

## Preview intake prose

Use `intake-prose-preview` with the draft intake payload before writing. The response identifies the zero-based item, field, line and excerpt for every prose error. Intake still validates the complete request and current queue.
