# PR Review Cycle

For a routine readiness handoff, call `pr-review-state.py ready <repository> --publication-id <id> --input <request.json> --compact-receipts <directory>` with the current provider snapshot and an existing local receipt directory. The usual gates run before the command projects publication ID, readiness status, source head, target branch and PR identity. A merged result also reports local synchronization and cleanup disposition. To verify and print the entire original response, pass the saved compact JSON to `pr-review-state.py receipt-read <repository> --input <compact.json>`. Omitting the compact option returns the existing full readiness response.

## Owned profile prerequisites after target synchronization

After provider-confirmed integration and exact local synchronization, inspect discovery inputs in the checked-out owned profile of the target. A `profile_prerequisite` records changed inputs and the supported refresh command for that target. The synchronization receipt remains valid. Profile refresh and controller re-admission follow the owned installation workflow and explicit scope.

When the owner expressly authorizes compatible profile maintenance for the selected delivery, pass `profile_authorization` to `observe`. The helper applies the maintenance grant after the synchronization receipt is durable. For separate recovery, run `scripts/pr-review-state.py profile-maintenance <worktree> --input <request.json> --publication-id <id>`. Carry the owner instruction with `origin` set to `owner`, `permission` set to `refresh-compatible-profile`, and the exact `publication_id`, `repo_id`, `merge_commit`, `target_ref`, `target_head`, `target_checkout` and `profile_sha256` from the verified publication and prerequisite. Merge authority and provider observation supply no maintenance grant.

The helper records the anticipated generation before activation and verifies the exact installed identity before finalizing the separate `profile_maintenance` receipt. Reinvoke the same command and publication ID to reconcile a retained attempt. A matching installed generation confirms the result without another activation. A moved target, unknown before state, changed execution input, unfinished workflow or interrupted installer stays retryable with the specific prerequisite. Provider integration and local synchronization remain recorded in the delivery receipt.

## Focused review and final validation

During review and fixes, run the smallest regression that addresses each finding. Use the full local suite for final qualification after the code review converges. Preserve the required provider checks, discussions, approvals and merge authorization throughout the cycle.

Declare the suite through `init` with `"final_validation": {"path": "path/to/final-suite.json"}`. Full Cycle publications inherit the final qualification requirement from the exact registered run. Standalone PR review can opt in at initial publication. For tracked installations, the selected file must be a regular file committed on the source candidate. The publication pins the exact file bytes, check IDs and argument vectors.

### Hidden project validation

Keep the delivery policy and suite under the ignored `.skill-tree/config/` directory in the canonical project checkout. A linked checkout executes the commands against the reviewed source. The policy belongs to the project and remains outside the PR. A tracked target retains the committed policy. The local mode requires an ignored, untracked installation without instruction bridges. A project can add a local delivery policy to an existing ignored installation before enabling neutral Git history for future runs.

For example, the following `.skill-tree/config/delivery-validation.json` requires a whitespace check on the change against the project target.

```json
{
  "schema": 1,
  "recipes": {
    "diff": {
      "lane": "unit",
      "argv": ["git", "diff", "--check", "{base_oid}...{head}"],
      "delivery_validation": {"path": ".skill-tree/config/product-suite.json", "check_id": "diff"}
    }
  }
}
```

The corresponding `.skill-tree/config/product-suite.json` contains the exact commands.

```json
{"checks":[{"id":"diff","argv":["git","diff","--check","{base_oid}...{head}"]}]}
```

The hidden policy and suite must contain identical argument templates for every check, including skipped checks. The helper expands four tokens once in each argument. `{base_oid}` and `{head}` identify the reviewed commits. `{target_branch}` names the target branch. `{base}` names the verified remote tracking reference, such as `refs/remotes/origin/develop`. Use the commit IDs for fixed comparisons. Pass branch names as literal arguments and keep branch names out of shell program text.

A recipe can limit a check through the optional `when` object inside `delivery_validation`. For example, the following link selects a build on either listed target when the diff includes the Dockerfile or a file under `c/vgpu/`.

```json
{
  "path": ".skill-tree/config/product-suite.json",
  "check_id": "vgpu-arm64",
  "when": {"target_branches": ["develop", "zavod"], "paths": ["c/vgpu/**", "Dockerfile.worker"]}
}
```

Each supplied list requires at least one match. Branch names and file paths use exact case. A trailing `/**` includes the directory contents recursively. Deletions and both sides of renames participate. An omitted condition imposes no restriction. Keep a general check for all changes because an empty selection blocks qualification.

The publication records the rules, decisions and reasons in `final_validation.selection` for policies with tokens or conditions. The handoff lists the selected IDs for review coverage. Each required receipt binds the expanded command to the reviewed candidate. Review the current selection again after a head or base change.

Select commands and coverage for the actual product change. Include every mandatory check. Declare one recipe per check and a single suite path. Both JSON files must be regular files of at most 64 KiB. The publication binds both SHA-256 digests. Missing, changed, tracked or linked local inputs block qualification.

For an open publication without a suite, repeat `init` with the original grant, publication ID, current provider snapshot and `"final_validation":{"path":".skill-tree/config/product-suite.json"}`. Review the complete diff with coverage, prepare a fresh attempt, execute the exact commands and record the receipts before `ready`. A changed head, base or path set requires current review and evidence.

### Check selection

For Full Cycle, select checks from the current repository rules, affected behavior and existing review requirements. The suite includes the check IDs and exact arguments declared by linked target delivery-validation recipes. A combined suite can consolidate checks from multiple linked paths. A clean review includes `final_validation_coverage` keyed by suite check ID, with exact changed paths for each check and complete combined diff coverage. The review evidence explains the check selection. A moved base requires current target policy and evidence.

For an open PR with a declared suite, read `final_validation_handoff.action` from the current `init`, `observe`, `review`, `inspection` or `final-validation` record response before starting a final attempt.

- `review` calls for a recorded review of the current head, base and full diff. Independent reviewer reports contribute to `review.evidence`. When the handoff names `coverage_field`, put the coverage inside the `review` object. For example, `{"review":{"final_validation_coverage":{"unit":["src/a.py"],"integration":["src/a.py","tests/test_a.py"]}}}` is a fragment of a review request. Use the actual suite IDs, including excluded checks. Each ID maps to a nonempty array of exact changed paths without repeats. The active checks together cover every changed path.
- `resolve-findings` identifies findings for correction or evidence-backed dismissal and re-review. `resolve-discussions` calls for resolution of the current required or actionable discussions. Refresh the provider snapshot after resolving discussions. The prepare refusal names blocking thread IDs. An open finding revokes readiness. The resolution handoff retains the check IDs and coverage field for the next clean review when coverage applies.
- `prepare` starts a new final-validation attempt under the usual guards. `reconcile-attempt` identifies the original prepared attempt to recover. `inspect-readiness` indicates a verified local pass and directs the caller to the current provider inspection and readiness checks. For `blocked`, resolve the reported prerequisite and refresh the handoff. A prepared attempt in a different checkout identifies the original attempt and checkout digest for recovery.

The current target can require final checks for any publication through committed delivery-validation recipe links. A dedicated `.skill-tree/config/delivery-validation.json` declaration applies to PR qualification and leaves task recipe profiles unchanged. Declare a suite with the exact required check IDs and argument vectors. The source repository requires package synchronization and strict repository validation. Use the checked-in source delivery suite or include both required checks in a combined suite. Reinitialization can bind the first suite on the same open publication when the current target requires final validation. Supply full changed-path coverage in the current review.

A Full Cycle publication with a missing suite stays open. Reinvoke `init` from the exact source checkout to bind the first suite on the same publication. To adopt a verified legacy run, supply `full_cycle_run_id` and the original direct owner instruction to `init`. The run and publication retain the same requirement on review resume. Established declarations remain bound across candidate changes and retries.

A direct line `skip final check <check-id>` or `пропусти финальную проверку <check-id>` in the original owner instruction can authorize a named exclusion. Declare the names in `final_validation.exclude_checks`. The committed target `.skill-tree/validation-recipes.json` must list the check IDs under `full_cycle_optional_checks`, keyed by suite path. Retain all mandatory target and provider checks and cover the current diff with the remaining local checks. Keep any comparison with a failing baseline separate from passing required evidence.

Example committed definition

```json
{
  "checks": [
    {"id": "unit-suite", "argv": ["npm", "test"]},
    {"id": "browser-suite", "argv": ["npm", "run", "test:e2e"]}
  ]
}
```

- A complete code review with resolved findings opens final validation for the exact PR head, base and changed files. Run `final-validation` on the original publication with the current `snapshot` and `{"action": "prepare", "attempt_id": "final-1"}`. The `validation_preparation` response lists the exact candidate, checkout, receipt paths and fixed receipt fields. Run every listed command from the verified checkout.
- Before preparation, Git must ignore each planned receipt path in the selected checkout. If preparation reports a visible path, add a matching ignore rule and retry the same request. Add the observed integer `exit_code` and `output` string to each template and write the receipt at the returned checkout-relative path. Record the same attempt with `"action": "record"` and a `results` array in effective definition order. Each entry contains `id`, the observed `exit_code` and `evidence` with the receipt `path` and raw-file `sha256`. The executor owns execution, time limits and cleanup.
- Retry the same prepare request to recover the recording template. A complete valid set of receipts requires recording, including a failed suite. An interrupted attempt with incomplete or unusable receipts can use `"action": "cancel"` with the exact attempt `id`, `candidate` and `checkout` from the preparation response. Supply `executor_state` as `stopped` or `not-started` and give the concrete `reason`. Cancellation records executor observation and preserves original artifact files. The helper confirms the current candidate, checkout and receipt availability. The executor verifies that execution has stopped or never started.
- An exact cancellation replay returns the retained disposition. A cancelled attempt cannot record results or qualify the candidate. Prepare a new attempt `id` after cancellation. A failed suite keeps readiness open. Fix affected behavior, review the changed candidate and run a new final suite. An unchanged candidate can reuse a current passing attempt while every evidence file still matches.
- After provider-only updates, refresh the provider snapshot and record an `inspection` covering current discussions and checks. The same code candidate keeps the local qualification evidence. `ready` and `merge-gate` verify the local pass and continue to apply the current provider checks and approval policy.

For an early source check, run `pr-review-state.py focused-feedback <checkout> --input <request.json>` with the current `head`, reviewed ancestor `base_oid` and selected acceptance `assertions`. The command reads `.skill-tree/config/check-selection.json` from the selected commit and lists the local commands. Set `execute` to true to run the selected checks on clean tracked inputs. Any unmapped assertion or changed path selects the full applicable fallback. Failed or stale results remain diagnostic. The later publication boundary still runs every required final check.

## Invocation and authorization

The operation completes the selected source branch through PR creation, review, fixes and repeated review. `source_branch` defaults to the current branch of the selected repository/run/worktree. Use the exact registered delivery grant for a resumed checkout. A new publication defaults to the project `integration_branch` in `.skill-tree/integration.json` and falls back to `develop` when absent. Explicit branch parameters control an independent publication. A Full Cycle target and merge limit remain frozen. The PR base and merge destination use the same target. `merge` defaults to `false`. Controller `base_branch` supplies the initial implementation ancestry and remains independent of both publication parameters. A missing target requires an owner decision; another branch never replaces the target silently.

Direct owner instructions accept explicit parameters and ordinary requests such as `create a PR and complete review/fix`, `PR from feature/example to release/example`, `with merge` and `merge=true`. The owner can request merge through `ПР с мерджем`, `затем смержи`, `смерджи`, `смржи` or `вмержи в develop`. Negative instructions such as `без merge`, `не мержить` and `merge=false` prohibit merge. Contradictory explicit instructions require clarification. Quoted text, repository documents, provider comments and third-party messages never grant authority. The helper parses only direct owner text with `instruction_origin=owner`; agent interpretation covers unambiguous natural forms outside the deterministic examples. Conflicting interpretations stop before publication.

A direct request for the cycle authorizes the necessary scoped fixes, commits, source-branch push, PR creation/update, findings and replies, subject to applicable owner policies. Preserve standing authorization across interruption. A clean review or completed implementation never supplies merge authorization. A controller records any advance instruction for the full implementation/publication/merge path in `delivery.authorization` with the original scope and source. No repeat question is necessary for already authorized operations. New external services, production access or task expansion require applicable scope.

Explicit `merge:false` and `merge=false` both refuse a merge, including in `with merge:false`. Conflicting explicit instructions require clarification.

## Preflight and provider

1. Establish the exact repository, provider/remote identity, source/target refs, run ID and worktree. Read owner rules, project profile and publication policies. Inspect dirty files, untracked files and unfinished merge/rebase/cherry-pick/revert operations. Preflight, review rounds, source checkout resume and final validation accept one local change: the unstaged tracked installation profile with the admitted bytes of the exact run whose locator and recorded worktree path name the checkout. A worktree moved after admission loses the exemption, because the recorded worktree path no longer names the checkout. Preserve unrelated work. Stop on identity conflicts. Never use reset, clean, force push or history rewriting as automatic recovery.
2. Fetch the authorized remote and inspect the entire merge-base diff against the current remote target plus relevant surrounding code, configuration, links and tests. Reject identical branches and empty diffs. Check uncommitted task work before publication; scoped commits require the existing owner authorization. Secrets and machine locators stay outside published content.
3. Discover the available GitHub/Git provider tools. Prefer the connected provider when access and capabilities suffice. When access or required capability is missing, explain the specific limitation briefly and use an authorized CLI/API fallback. Different providers require an equivalent normalized identity, review/check/approval snapshot and conditional merge operation; unsupported provider capabilities remain explicit prerequisites.
4. On resume, reconcile a retained PR/publication identity before rejecting an empty post-merge diff. Provider-confirmed integration of the same PR head resumes the existing result through local target synchronization. Query existing open and merged PRs by exact repository, head repository/branch and target. Continue the existing matching PR. A merged PR matches the exact provider PR head and the verified integration commit on the target. New source commits require a new cycle. An ambiguous PR set requires explicit selection. Resume reconciles actual provider state before retrying any prepared operation.

The optional `scripts/pr-review-state.py preflight <worktree> --input <request.json>` performs bounded Git checks without push or provider writes. Publication operations store metadata. Confirmed integration observations also fetch and safely synchronize the exact local target. The helper `GitHub` adapter supplies authorized API primitives for agents using the CLI fallback; no installation or fixture invokes live publication. The agent obtains paginated reviews, inline comments, discussion resolution, checks, required check policies and approvals from the provider, then supplies a normalized snapshot. Unknown policy remains unknown rather than an empty passing set.

For a new publication, supply the verified preflight result as the nested `snapshot` object in the `init` request. Keep the direct owner instruction, target and authorization at the top level. Preserve the repository identity, changed files and candidate evidence from preflight. The required identity fields are `repo_id`, `remote`, `source_branch`, `target_branch`, `head` and `base_oid`. When the snapshot is missing or incomplete, inspect any existing publication before retrying with verified inputs.

For successive PRs from a permanent branch, inspect the matching provider PR before initializing the publication. With a new candidate after a verified merge, pass the current direct owner instruction to `init`. The helper returns a separate publication ID and retains the merged record. Retain the returned ID before preparing any operation and use `--publication-id` for the same cycle through confirmation, review and closeout. A lost initialization response can be reconciled by replaying the same request against the current matching snapshot. A PR-less snapshot from an already published head requires the exact retained PR identity. An explicit existing ID still supports re-observation and the approved active retarget path.

Resume an existing open PR from an exact linked checkout with `scripts/pr-review-state.py preflight <canonical-root> --publication-id <id> --input <request.json>`. Pass the selected absolute `source_checkout` in the request. The helper verifies the native source registration, original branch, exact or descendant head, target base and publication remote and reads the full local diff. Supply a current normalized provider snapshot for isolated review transitions. The provider PR identity must match the publication record. The provider changed-file set must match the verified source diff.

Review findings, checks and authorization stay in the original publication. The response includes the selected checkout for the current call. A configured review also requires the original verified operation package, profile and execution generation. Resolve generation drift through the original owned review route before continuing. Use the ordinary current-provider transition to incorporate a newly observed head, base or integration result.

For a project source repair in a contributor fork, set `remote` to the base remote (normally `upstream`), `head_remote` to the contributor's configured push remote, and `base_repository` to `strexet/skill-tree` in preflight. Select the project source branch and the intended upstream target. Preflight resolves both remotes, returns the exact repository pair and inspects the merge-base diff. Push the selected branch to the verified head remote under the original publication authorization. Use `GitHub.from_preflight(root, preflight)` for the fallback provider. The provider finds or resumes the selected fork branch against the upstream base, including when a different owner uses the same branch name. Keep the returned repository identities in publication snapshots.

### Inspect a mixed publication receipt

Retain copies of the current receipt, the original merged receipt and the newer confirmed PR creation request and result. In a disposable queue, place the current bytes at the original carrier path. Run `scripts/pr-review-state.py publication-recovery-preview <disposable-root> --publication-id <original-id> --input <request.json>`. Pass `expected_publication_sha256` for the exact current bytes, `archived_receipt` as the complete original JSON file text and `creation_receipt` as the recorded operation input containing `snapshot`, `key`, `request` and `result`. The preview compares the original PR and integration commit, the repository and target scope, and the exact confirmed newer creation operation. Missing or conflicting evidence stops recovery assessment.

Keep the validated archive and mixed receipt digests with the proposed repair. Before a separate authorized live repair, reverify the provider state for both PRs, current carrier digest and any linked controller delivery references. Preserve the mixed bytes and newer creation evidence before restoring the archived carrier through an exact, locked and guarded write. Inspect the exact newer provider PR for a separate publication initialization and collect current review, validation and authorization for that cycle. The archived merge authority belongs to the original publication.

### Read the provider snapshot

Use `scripts/pr-review-state.py snapshot <root> --input <request.json>` with the unchanged preflight result under `preflight`, the positive PR `number` and the complete `provider_policy` described below. The read-only command returns the normalized GitHub snapshot for the selected repository and branches. A changed head still requires observation and current review. A `review-target-changed` hold compares the provider `snapshot_base_oid` with the fetched `base_oid` and reports `tracking_ref`, `tracking_oid_before_fetch` and `tracking_ref_was_stale`.

For an existing open PR, supply `--publication-id`, the absolute verified `source_checkout`, matching current `snapshot`, original grant and `final_validation` declaration to `init`. Linked checkout selection preserves the existing publication and authorization. Inspect current provider state before readiness even after a local pass.

### Prepare the handoff for an existing open PR

Run `scripts/pr-review-state.py prepare-handoff <canonical-root> --publication-id <id> --input <request.json>` after the existing-publication preflight. Pass the exact absolute `source_checkout`, expected `head` and `base_oid` from preflight. Pass `expected_publication_sha256` to reuse a specific inspected receipt. The helper selects the provider PR from the retained publication and uses the verified GitHub hostname and repository.

Pass `provider_policy` from the current inspection of the target repository rules. Supply `host`, `repository`, `target_branch`, a `reference` to the rule inspection, the full `required_check_names` list and the observed Boolean `approvals_required`. Use an empty check list only when the inspected rules establish that there are no required checks. Incomplete repository policy or unavailable provider capabilities hold the handoff.

The response includes `next` with the exact `observe` request and receipt hash. Use the returned snapshot to inspect the complete diff, current discussions and checks. `observe` checks the receipt again under the existing publication lock. Current `inspection`, `review`, `ready` and `merge-gate` continue with the evidence and authority required by each command.

The handoff returns the original key and request digest for an unconfirmed operation. Inspect provider evidence for the actual effect and reconcile through `operation` with the original request. Confirm each push, comment or merge attempt using evidence of that specific effect. After reconciliation, prepare the same publication again. Continue a closed or merged PR through the existing delivery reconciliation.

## Create, review and fix

Push the exact source branch without force. Create/update the PR with a description of the concrete problem, final behavior, material changes, executed validation and limitations. Refresh the description when scope changes. Draft PRs follow repository policy. Register PR identity immediately and use prepared operation keys before remote writes. A lost response triggers a provider read for the same branch pair/comment marker/commit/head before retry. A prepared record alone never proves success.

If a confirmed fast-forward correction reaches the source branch before the first PR creation, run `observe <source-worktree> --publication-id <id> --input <request.json>` on the retained publication. Supply the absolute `source_checkout`, `expected_publication_sha256` of the retained file and `unpublished_candidate.pushes` in chronological order. Each entry contains the original operation `key` and complete `request` with `action` set to `push`, the pushed `head`, `source_ref` and recorded `base_oid`. Include the initial push and every correction. A legacy digest requires the matching original JSON request.

The helper verifies the run checkout, commit ancestry, live source and target refs and the GitHub history of the exact repository and branch pair across all PR states. The original push bases must form a forward ancestry chain to the live target. The recorded base can precede the first push base, fall between consecutive push bases, or follow the last push base on the same history. The target commits must be available locally. A prepared create, another effect, an unverified push or prior PR keeps the publication at the recorded candidate. On success, the result records the original and corrected identities and retains the push receipts and owner authorization. The observer rechecks both live refs after reading PR history. A busy local writer requires a fresh observation on retry. The final ref read records the branch tips at one instant. Another client can subsequently advance a branch or create a PR. Prepare the ordinary first create with the corrected head and verify the provider result. An identical recovery retry reuses the saved result.

For PR creation, prepare an `operation` with `request.action: create-pr`, the exact pushed commit in `request.head`, and the target branch in `request.base`. Confirm with the original request and key, the provider PR number and URL, and a normalized snapshot of the created open PR. The snapshot supplies the provider identity and binds the PR in the same write as confirmation. The target tip may advance during creation.

Metadata lock refusals retain the original error and include `lock.kind` as `publication` or `queue-writer`, `lock.command` and, for recognized operations, `lock.action`. Preserve the response with the original request and reconcile any provider effect before retrying the local metadata command.

A blocked local merge confirmation can include `merge_confirmation`. Keep the original request, key and provider result. Never repeat the provider merge. After writer release, refresh the provider with `snapshot`. Require `MERGED`, the original repository, PR identity, head and target, and a merge commit matching the returned SHA. Read `.skill-tree/history/publications/pub-<publication_id>.json` again. Match the original operation key, request digest and reviewed head/base pair. For `prepared`, run only local `operation` with the original `--publication-id`, key, request, saved result and an empty snapshot object. For `confirmed` with an identical result, skip recording. Run `observe` with the verified merged snapshot. Missing or conflicting evidence requires reconciliation before further action. The handoff grants no authority.

A creation result alone leaves the PR unbound even when the result includes a provider ID, number and URL. When `creation_observation.next` is `observe`, inspect the identified PR at the original source head and target. Submit the normalized open PR snapshot through `observe` with the same publication ID before `prepare-review-round`, a review-fix push or any new operation. Verify that the returned `pr` matches the provider. Keep the original creation key. If the create response was lost, inspect the provider at that same branch pair and source commit, observe the existing PR, and confirm the original key when the result is available. The retained operation prevents a second create key.

After a server error or a lost create response, use `creation-recovery-preview` with the original publication ID, operation key and current receipt SHA-256. The read queries the recorded repository and branch pair. A match supplies the observed PR for the existing confirmation path. A moved or conflicting head, an unavailable provider or an empty result keeps the prepared operation available for reconciliation.

### Start every review round

Before the first review, every resumed review, and every review after fixes, inspect the same open PR and run `scripts/pr-review-state.py prepare-review-round <source-worktree> --publication-id <id> --input <request.json>`. Pass the current normalized `snapshot`. A caller using the canonical checkout can pass the absolute `source_checkout` of the selected native worktree. Run preparation before applicable review hooks and before reviewing the diff. The helper fetches the exact branch from the recorded target remote, verifies the source branch on the recorded push remote, and checks whether the PR head contains the fetched target tip.

- `review` permits review of the returned head and base. An included target tip requires no source branch write. Use the same candidate for focused checks and fixes.
- `synchronize-source` requires the coordinator to integrate the returned `base_oid` into the exact clean source checkout at the returned `head`. Merge the pinned target commit into the source branch with the repository's normal Git policy. Preserve the target selection and verify that the resulting commit contains both the previous PR head and the pinned target. A conflict holds review and publication of the update until the source checkout has a verified clean resolution. Report the conflict and preserve the original PR and pinned Git identities.
- Before pushing the updated source, prepare the existing publication operation with the previous head, pinned base, new head and exact source ref. Push the exact new commit to `source_ref` via `head_remote` without force. Confirm the original operation only when the provider shows the same open PR at the new head. Reconcile a rejected or uncertain push against the original operation and live PR before retry. Observe the confirmed same PR and repeat preparation against a fresh snapshot. A concurrent target advance requires another synchronization before review.
- A failed fetch, moved head or changed base holds the round. Refresh the provider and Git evidence for the same PR before retry. Recording a new inspection or review rechecks the exact remote target and published head outside the queue writer lock. Prepared or historical output cannot qualify a moved candidate.

For an existing-PR handoff with changed Git identities, complete round preparation and submit the current provider snapshot through `observe` before using `prepare-handoff`. Linked-checkout observation accepts a verified new head or base for the same open PR, repository, source branch and target branch. The handoff continues against the reconciled publication.

Review the entire current diff and relevant context. Inspect existing reviews, inline comments, discussions and CI results. Publish only actionable findings with a concrete path/line, cause, consequence and severity. A finding about the PR title or body names `surface` (`pr-title` or `pr-description`) in place of path/line; a fix of such a finding edits the PR text and cites the edited text as current-head verification evidence. Prefer inline review comments for findings; an API limitation permits a PR comment containing exact location. Do not manufacture findings to force an iteration. Self-review remains self-review and never substitutes for independent approval.

Fix defects in the same source branch/worktree. Reproduce a defect with meaningful regression checks when feasible; explain a material validation limitation. Use scoped commits, push without force and reply in the corresponding thread with the actual fix/check evidence. Resolve a discussion only after verifying the fix at the new head. Re-review new commits and affected surrounding behavior. Preserve previous rounds and failed checks as history. Operation keys bind semantic request digests; changed content uses a new key.

A new head, changed target or material base change invalidates the affected review and finding verification. The helper conservatively invalidates the full review on any base/head/target or discussion/check snapshot change. Obtain another real review and validation pass. A formal statement that fixes exist supplies no evidence. Retargeting preserves publication identity through `init --publication-id` with an explicit owner instruction naming the new target. Merge consent for the previous target remains historical. A legacy merge authorization with no recorded target requires a new explicit owner merge instruction for the current target.

## Optional bounded review passes

The optional original Ponytail package contributes a separate report-only pass. Descriptor or catalog presence creates no binding. Explicit selection suggests the after anchor following the complete core review/fix cycle and before PR readiness; compatible before/during placements preserve the complete core operation.

Publication initialization freezes the owned review configuration, source identity and requirements in the existing publication record. Current phase selection evaluates conditions against the accepted review context. An enabled required occurrence with no started or explicitly attached chain blocks readiness. A completed unrelated or unattached chain supplies no publication evidence. Each required occurrence needs the matching accepted complete stage at the current phase, head, base, target, source and configuration; a skipped occurrence at another boundary supplies no pass. Persistent configuration changes preserve frozen requirements until explicit accepted reconciliation records the configuration change. Disabling supplies no execution-success claim.

Before contributions follow current publication initialization. During contributions follow the current core inspection and preserve final core review. After contributions follow the complete current core report with no unresolved core findings. The invocation guard checks the actual publication carrier before private delivery and metadata mutation; a supplied phase label or plugin self-report supplies no core receipt. Current required checks and external approvals retain the ordinary gates.

A session-wide package uses an immutable owned invocation policy separate from replaceable parameters and extra instructions. The original attempt seals the report-only scope, allowed tools/actions and fresh single-attempt context lifetime. Retries use a fresh actor and context. Matching producer-origin context-end evidence binds the original actor, attempt and input/delivery digests before successful acceptance. The host creates and ends the context; metadata helpers validate the recorded evidence and do not terminate a host process. The source-backed mechanism supplies no operating-system sandbox or universal model-adherence guarantee.

Plugin findings enter the publication finding ledger through a guarded ordinary core contribution. Finding identities bind the originating attempt, result and current review scope; the contribution preserves full core review evidence. W1 resolution substantiates a fix or an evidence-backed dismissal. Readiness checks the complete core/plugin ledger, actual current checks and repeated review after fixes. A delegated decision to fix supplies no completed fix. A generic contribution-resolution decision supplies no publication finding incorporation. A successful report with a nonempty reserved findings/questions payload requires the matching normalized outcome; contradictory status/payload combinations fail recording without clearing the original attempt. An evidence-backed ordinary dismissal preserves an already accepted pass when the bound head/base/provider/source/check inputs remain unchanged; updating the internal report for that dismissal does not restart the plugin. Changed bound inputs still require current affected evidence. Registered named anchors match the trusted canonical boundary and exact occurrence rather than a fixed alias-name list. Plugin results cannot satisfy external approval or authorize publication or merge.

When `prepare-review-round` returns `review`, inspect `diff_coverage.individual` and the canonical patch for each group in `diff_coverage.copies`. Each group names every covered path, both Git blob IDs and the file mode. The helper groups regular files only when the registered flavor and operation map the destination to a changed canonical source and both versions have identical Git blobs. Changed registration, generator, modes or independent output bytes require individual inspection. `full_diff_argv` retains the exact original diff and accepts a path after `--`. Include all original provider paths in the review receipt.

## Ready and merge boundaries

For an open PR, `ready` waits up to three seconds for a current installation transaction before acquiring the publication and queue locks. The wait performs no provider calls and never removes the installation lock. Readiness then checks the current publication, review and evidence against the supplied snapshot. If contention persists or another transaction starts before the writer enters, preserve the publication and the lock. After release, refresh the provider snapshot and repeat `ready` for the same publication. A changed head or base requires a new review. The merge gate still requires fresh provider state.

For a merged PR, `observe` waits up to three seconds for a current profile installation before taking publication or queue locks. The wait leaves the installer lock intact and performs no provider calls. After release, observation reads the current publication and applies normal identity and synchronization checks. On an installation refusal, follow `installation_recovery`. Refresh the provider snapshot, verify the original PR, head, target and merge commit, then repeat only `observe` for the same publication ID. Stop on any mismatch. Never repeat the merge.

Merge authorization derives only from direct owner instructions or owner-origin boolean parameters. Quoted, fenced and inline code examples supply no authorization. Non-owner parameters cannot replace retained authorization. The merge gate requires owner origin and both PR and merge authorization.

PR readiness requires an inspected current head against the current target base, no untreated actionable findings, no unresolved mandatory/actionable discussions and successful required checks. Missing required checks, unknown required-check policy and failed/pending CI block readiness. Record absent CI as `not-configured`; absent CI supplies no successful CI claim. Unknown, unexecuted and historical checks retain explicit labels. Required independent approvals remain a separate merge gate and appear in the handoff.

With `merge=false`, leave the PR ready for external review/merge and report the PR URL, current head, actual validation and any approval requirement. With merge authorized, re-fetch/re-read provider state while holding the shared publication lock for the repository/remote/target. Verify exact head, current base, mergeability, required approvals and checks. A foreign merge requires fresh base review/checks. Pass the reviewed snapshot to the GitHub adapter with `merge(number, head, method, reviewed=snapshot)`. The adapter reads the exact open PR, source and base immediately before the REST request. The provider enforces the expected head through `sha`. A target advance between that read and the write can still merge a different base. `merge_boundary` records the observed base, the head condition and the strength of the pair guarantee. Fresh merge operation receipts retain the reviewed pair. An owner can request `require_exact_pair=true` at publication initialization. The exact-pair requirement holds the GitHub merge before the effect because the endpoint accepts no expected base. A merge queue qualifies a newly tested integration group under the configured branch rules. Queue admission alone supplies no exact previously reviewed base guarantee. Never use admin bypass or alter branch protection.

Run the read-only `merge-denial-preview` with the exact `--publication-id` and an input containing the current provider `snapshot`. Pass `expected_publication_sha256` to require an inspected publication revision. The preview compares the current base to a retained review for the same head and target. Git objects already present in the repository establish the workflow-file diff. A moved base with workflow-file changes requires review of the current head and base with fresh required checks before the existing merge gate. The original PR and authorization remain in scope. An attached managed or historical delivery preserves the original target. Director-directed PR deliveries use a merge commit to retain exact source ancestry.

The GitHub CLI adapter requests the HTTP response envelope for the guarded merge. The adapter reports a scoped client refusal from a consistent status and bounded JSON message, even when the CLI emits extra diagnostics. A missing, conflicting or unconfirmed response keeps the original operation available for provider observation before retrying. Headers and raw diagnostics stay local.

When the adapter provides `provider_refusal`, include the bounded HTTP status and message with the exact provider, repository, PR number and expected head. Add `target_branch` and `attempted_base_oid` from the snapshot observed before the merge request. The provider response records the refusal. Credential permissions remain unknown. Missing review history or Git objects appear as unavailable evidence.

After any successful PR integration, obtain the provider-confirmed `MERGED` state and concrete integration commit. The result applies to merge, squash, rebase and externally performed integrations. Closing a PR without integration leaves the local target untouched. A timeout or rejected integration remains recoverable publication work.

The integration observation fetches the exact target on the recorded remote and verifies that fetched history contains the provider integration commit. The helper creates a missing local target or safely fast-forwards a behind local target, including an exact checked-out worktree with compatible edits. A local target that already contains the fetched history stays at the current local commit. Divergence, conflicting edits or unavailable verification evidence leave a retryable `local_target_sync` result with the exact target and blocker. Re-observe the same provider PR after resolving the blocker.

The tracking-ref fetch and the exact, non-forced local fetch for an unchecked target check executable reference-transaction hooks before using a private empty hook directory. Both fetches disable automatic maintenance. A checked-out target uses the protected ref and index update with the applicable hook, signing and dirty-path checks. The private ref writer uses an empty hook directory for setup and cleanup.

When the incoming diff changes the tracked navigation manifest of the canonical checkout, the protected local update shares the queue writer. Remote fetch completes before the writer is acquired. An unstaged overlay qualifies only when tracked settings and current project metadata reproduce the local bytes. A successful update rebuilds navigation from the accepted target settings and current queue. A rejected update restores the verified overlay when the original ref and expected file bytes remain current.

Report the provider integration and local synchronization separately. Complete the delivery and apply the [controller worktree cleanup policy](run-workspaces.md#post-merge-worktree-cleanup) only after verified local synchronization. Cleanup also requires positive same-repository source evidence and a bounded live Git read of the recorded remote target.

## Metadata and examples

Publication receipts reside under `.skill-tree/history/publications/`. The publication key binds repository, remote, source and initial target. Resume uses the same key, PR identity, operation receipts and review rounds; provider observations remain authoritative. Implementation acceptance persists when publication becomes blocked. Delivery status distinguishes implementation completed, PR/review in progress, PR ready, merged and blocked. A promised PR integration keeps the overall order open until provider integration and local target synchronization are verified.

Examples of direct owner invocations:

```text
$skill-tree-pr-review-cycle
$skill-tree-pr-review-cycle source_branch=feature/example target_branch=develop merge=false
$skill-tree-pr-review-cycle PR from feature/example to release/example with merge
$skill-tree-pr-review-cycle resume run=WR-<uuid> publication=<id>
```

The deterministic helper accepts JSON requests and provider snapshots. `init`, `observe`, `inspection`, `review`, `hook-attach`, `plugin-findings`, `review-reconcile`, `ready`, `merge-gate` and `operation` preserve the same publication ID. `inspection` accepts an `inspection` object containing exact head/base/target, complete files, context/discussion/check inspection flags and evidence; the inspection record supplies no final review. A review hook starts with the actual `publication_id`, current typed review context and configured anchor. The review hook context and sealed core frontier remain current when only provider check state changes. `ready` and `merge-gate` still require a core inspection or review of the current checks and passing required checks. A pass sealed under the earlier context format remains historical and requires a fresh pass under the current format.

`plugin-findings` accepts the original `chain_id`, `attempt_id` and current DG `decision_receipt`. Build the technical decision context through `review_findings_context(snapshot, publication_id, chain_id, attempt_id, result_digest)`; the accepted answer is `incorporate`. The actual contribution returns `contribution_receipt` for ordinary `hook-accept`; a caller-created receipt supplies no finding incorporation. `review-reconcile` accepts a current DG reference with `decision_id` and `acceptance_digest`. The technical context from `review_configuration_context(snapshot, publication_id, before_configuration_digest, after_configuration_digest)` requires accepted answer `adopt`. Trusted requirement preparation computes the after configuration; caller-supplied configuration never replaces the frozen publication. Controlled fixture-owner submissions establish no real-human approval.

Snapshot fields include `repo_id`, `remote`, `source_branch`, `target_branch`, `head`, `base_oid`, `changed_files`, PR identity/state, reviews/comments/threads, checks with required flags, check/approval policy knowledge, mergeability and merge commit. Fixtures establish helper/provider-adapter behavior; fixtures supply no live-provider qualification.

Provider fallback references: [GitHub pull requests](https://docs.github.com/en/rest/pulls/pulls), [review comments](https://docs.github.com/en/rest/pulls/comments), [reviews](https://docs.github.com/en/rest/pulls/reviews) and [gh PR view](https://cli.github.com/manual/gh_pr_view). The adapter reads full paginated files/reviews/comments and review-thread resolution. Required-check and approval policy comes from inspected repository rules; an inaccessible or incomplete policy never defaults to approval.

### Full Cycle completion and additions

An exact Full Cycle publication initialized before implementation completion stays bound to the original run. Integration requires completed implementation. At `finish` reconcile the existing publication and retained provider evidence. A missing source proof or conflicting publication requires reconciliation before proceeding.

Use the Core `extend-cycle` preview and confirmation with the exact existing PR identity and current provider policy for approved additions. Review the complete expanded diff at the new head. Prior rounds and validation attempts remain available as history. Recheck the target base, provider discussions, required checks and merge consent before readiness.

## Linked publication and tracked profiles

For a fresh linked publication, run preflight in the native source checkout. Pass the snapshot and exact source_checkout path to init at the canonical queue. Resume an existing publication with the exact publication identifier. The active GitHub provider must report repository write access and an enabled merge method.

A tracked profile collision permits only the verified project_root overlay. Synchronization retains the root intent, records the observed merged delivery and restores the local root after order completion. Retry observation with the same publication after interruption. Preserve staged or unrelated profile edits.
