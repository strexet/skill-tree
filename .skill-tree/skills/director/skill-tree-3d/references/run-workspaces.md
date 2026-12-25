# Run Workspaces and Shared Queue

## Identity and compatible setup

A Git controller starts only after explicit `workspace-setup` establishes the canonical queue locator. Schema 2 retains the standalone/single-run checkpoint contract. Explicit setup writes index schema 3 with a schema-1 `run_registry`, a stable queue ID, multiple complete run checkpoints, task claims and exclusive resource claims. Persisted `active_run` remains null when the extension owns runs; the helper projects the explicitly selected run into the existing controller interface. A schema-2 checkpoint without the extension remains readable. An existing checkpoint requires explicit `adopt_run_id`, inspected branch/worktree/base identities and preserved original scope, admission, evidence, counters, stops and budgets. Unsupported/corrupt state requires explicit recovery. No silent conversion, reset or checkpoint deletion occurs.

Machine-local absolute checkout locators reside in the shared Git directory as `skill-tree-runtime.json`; portable metadata stores queue/run/repository IDs, remote identity, base branch/commit, working branch and worktree ID. The locator never enters scoped commits. A missing locator requires `recover-locator` with the exact queue ID and every unfinished retained worktree mapping. Completed delivery mappings can be omitted without changing historical checkpoints; unavailable historical source/evidence remains unavailable. A removed `cleanup-worktree` result drops the run mapping under the canonical writer. A replay of the same cleanup drops a mapping left by an interrupted attempt. Locator recovery retains a Director-owned review-ready source checkout before publication, including historical checkpoints that predate the managed delivery marker. Unknown run IDs and missing unfinished mappings reject recovery. Missing unfinished worktrees or mismatched branches require explicit reconstruction with preserved dirty-work evidence before locator recovery. A reserved run after interrupted creation retains claims and the original run ID; recovery creates the recorded branch/path from the recorded base or inspects an already-created branch rather than starting another run.

## Start and resume

`start --mode next` freezes one selected prioritized root and required dependency closure. `start --mode all` freezes the full initial prioritized snapshot or an explicit `snapshot_ids` group, together with required dependencies. One branch/worktree serves the entire admitted scope, including fixes and review iterations. A new run can coexist with unfinished runs. New standalone Work Through Next and Implement All runs capture the checked-out local launch branch and tip before reserving the run worktree. Pass `--standalone` and the corresponding `implementation_operation` value `work-through-next` or `implement-all` to `start`. The captured local tip includes local commits and excludes working-tree edits. Existing recorded operations and explicitly requested remote delivery retain the recorded base and publication routing. The launch can specify `base_branch`, working `branch`, `branch_prefix` and machine-local `worktree`. Remote/base access failures and an absent target branch stop before source edits. An explicitly authorized local-only base records `local_base` and the owner rationale; local-only base use supplies no remote/publication authorization.

### Name a new branch

Choose `<category>/<short-description>` before launch. The category describes the kind of change. Use `feature/` for a new capability or `bugfix/` for a correction. Other supported categories are `fix`, `hotfix`, `refactor`, `perf`, `docs`, `test`, `build`, `ci`, `style`, `chore`, `maintenance`, `release`, `revert` and `integration`. Tool names and arbitrary namespaces such as `codex/`, `claude/` and `skill-tree/` are invalid.

Supply `branch` as a concise English summary of the actual change. Use two to six lowercase words joined by single hyphens, at most 48 characters after the slash. Use letters, with `2d` and `3d` allowed as domain terms. Omit ticket numbers, task and run IDs, hashes, dates and generic placeholders. Examples include `feature/saved-searches`, `bugfix/restore-login` and `docs/install-guide`. Review the meaning against the whole selected scope, including a group. A valid spelling alone cannot establish relevance. If the name is taken, choose a more specific description without a suffix ID.

An automated start without `branch` derives a short description from the selected root title and uses the goal for a short title. An explicit `branch_prefix` must be a supported category followed by a slash and match any supplied branch. Otherwise a supported hidden installation category can supply the default. A stored tool namespace cannot override the policy. Without a selected category, the leading verb determines the category, with `maintenance/` for general work. An unusable description requires an explicit descriptive branch. Hidden installations also require neutral branch names, task titles and trailers.

The naming check covers new work. Adoption, recovery and resume preserve the verified existing branch. Integration targets keep the project or owner selection. A local current-target candidate uses the reviewed source description under `integration/`. Supply a distinct `candidate_branch` to `current-target-prepare` when needed.

An installed project reserves an initial profile hold before Git creates the linked checkout. `start` and `advance` return the exact `prepare-worktree-profile` command for a ready worktree with a pending profile. Run the command for the recorded checkout and run ID before beginning source work. The command verifies the canonical generation and installs the owned flavor and operation destinations in the linked checkout. The command verifies an already-installed exact generation during retry. Final admission occurs under the canonical writer after installation releases the installer lock. When another run updates the queue or locator, the installer checks the original reservation, claims, Git owner and current neighboring paths against the same handoff. A disjoint update can proceed through the current installation. A changed reservation or newly overlapping checkout requires inspection.

### Launch profile mismatch

For reviewed local delivery from a sibling checkout, compare the launch and canonical profile identities in the reservation error. The identities cover the composed profiles, so equal release versions alone cannot establish compatibility. A different project root requires restoration of the correctly owned canonical installation.

Before reservation, preserve both existing checkouts and the exact task selection. Use an isolated launch checkout at the intended commit with the verified canonical installation generation. Verify the project profile with the owned manager and confirm the base commit before retrying the original selection. A mismatch creates no task claim or delivery worktree. A registered run with a pending initial profile follows the existing run handoff.

### Base profile preflight

Before `start` reserves claims, a branch or a worktree, an installed project checks the installation profile committed at the selected base against the canonical provider scope. The owned installer applies the same inherited-profile rule that initial profile admission uses. A base profile with a destination outside the canonical destinations or providers, or with a bundle path outside the owned maintenance bundle, stops the start before any claim. A base without a committed profile passes. A repository-local admission skips the preflight. A local base is checked inside the queue writer before the reservation is saved. A remote base is fetched before the writer into a uniquely named private ref under `refs/skill-tree/preflight/`, and the start deletes that ref after the check. Provisioning checks the resolved remote base again before Git creates the worktree. A conflict at that point releases the untouched reservation, the private provision ref and the pending worktree locator entry. The preflight covers conflicting destinations and bundle paths only. Tracked-file differences, ownership conflicts and plugin generation checks remain part of `prepare-worktree-profile`.

### Access recovery

Git inspection reports the action and a signal name, exit code or timeout. For example, `Git rev-parse --git-path failed with signal SIGTERM` means the process was interrupted. The result cannot establish whether a file or remote ref exists. Recheck the same read against the current checkout and remote. For an interrupted write, inspect the actual refs and recorded operation before resuming. The helpers omit transport output and configuration arguments because both can contain credentials.

A failed remote Git preflight identifies the failed operation before reservation. Check network access, remote read credentials and local Git permissions. Retry `start` with the original selection. A successful query with no matching branch reports a missing remote target. Verify the selected base branch before retrying.

A write denial at the linked checkout installation lock occurs after reservation. Restore write access to the linked checkout and repeat the recorded `prepare-worktree-profile` handoff with the original run ID. Keep the existing branch, worktree and claims. An occupied lock follows the existing lock recovery procedure. Preserve the lock until the owner releases the lock.

### Rebinding a pending initial profile

A canonical installation update after reservation makes `prepare-worktree-profile` stop with a canonical profile generation error that names `rebind-initial-profile`. From the canonical checkout, run `workflow-state.py rebind-initial-profile <canonical-root> --run-id WR-<uuid> --input <rebind.json>`. The input object holds `expected_original_profile_sha256`, the source profile digest recorded by the run, and `expected_source_profile_sha256`, the digest of the current canonical profile.

The command accepts only a run that Director did not dispatch, stopped at `refresh-profile` with a pending initial profile. The run has no task progress, outcomes, resources, completed, pending or processing entries. The worktree HEAD equals the recorded base commit, the worktree has no tracked changes and no untracked or ignored content, and neither a setup journal nor a sealed runtime receipt exists. The current canonical generation keeps the original flavor and passes the base profile preflight. Plugin bindings for the operations of the run, with the package closure of the bindings, must equal the matching bindings of the original generation. The original generation is read from the retained rollback backup of the last canonical installation transaction; a missing backup stops the command.

Under the queue writer the command repeats the reservation binding checks and the initial profile context checks, rebinds the run admission and the initial profile source digest to the verified bytes, and appends an `initial_profile_rebinds` record. Claims, worktree, implementation operation and delivery fields stay unchanged. The save records a run event. A replay against the current digest returns `unchanged` without a write. Continue with the returned `prepare-worktree-profile` handoff.

A fresh reserved checkout can prepare the original owned profile while a sibling run implements work. The setup writes only the reserved checkout under the existing installer locks. Ordinary installation and refresh continue to require a stopped handoff.

New Web runs place the default checkout beside the canonical project under `.skill-tree-worktrees/<queue-id>/<run-id>`. The queue and run directory names use lowercase IDs. Web reservations retain the exact machine-local destination before Git creation, including an explicitly selected path. An interrupted reservation can recover that destination before or after the active locator is written. A pending local path without the matching canonical run supplies no execution authority.

`environment --run-id <id>` reports the selected Web checkout and any Git storage prerequisite. Runtime preflight requires a checkout outside Git administrative storage. An explicitly retained checkout inside Git storage remains available for static work. Use an approved outside checkout for browser or development-server execution and retain the recorded source and runtime isolation requirements.

The handoff uses the original branch, base, locator and claims. If Git creation stops, recover the recorded workspace before repeating the handoff. The handoff can stage the canonical configured plugin registry and packages with the initial profile in the same installer transaction. Each copied destination must be absent and Git-ignored. The sealed setup receipt records the exact files created by the run for worktree cleanup. An ownership conflict, a different canonical profile, a different or unowned worktree plugin generation or an interrupted installation journal keeps the run stopped with the corresponding prerequisite. The initial profile command preserves product bridge files, project inputs and local credentials.

`runs` and `index` expose the registry without selecting an implementation. Resume commands accept `--run-id`; calls from a recorded worktree can resolve the unique matching run. Ambiguous canonical-checkout commands require an explicit run. Resume verifies the actual worktree, branch, repository, remote and unfinished Git operations. Dirty owned work remains progress to inspect and checkpoint; dirty publication preflight stops until scoped changes are committed safely. Different identities never trigger a silent restart.

Controller helpers called from any bound worktree route queue/index/history mutations through the canonical owner and writer lock. Branch copies of `future.md` and `future.json` supply no queue authority. Source fingerprints, recipes and runtime paths resolve the selected execution worktree, while task selection and terminal records resolve the canonical queue. A stale queue-copy edit never becomes an independent task source.

## Concurrency and publication

Run the installed helper from the package directory for both actions on the same registered checkout. Acquire the resource before use with `{"resource":"stand/local","purpose":"Run local checks"}` in `claim.json`. Save the returned token privately. After stopping all owned processes, release with `{"resource":"stand/local","release":true,"token":"<returned token>"}` in `release.json`. Use the actual token and preserve the original resource and run. A busy resource requires owner inspection before cleanup.

```sh
python3 scripts/workflow-state.py resource "$worktree" --run-id "$run_id" --input claim.json
# After the work and verified cleanup
python3 scripts/workflow-state.py resource "$worktree" --run-id "$run_id" --input release.json
```


The canonical exclusive writer lock and recoverable hash-guarded transaction journal serialize task/progress/checkpoint/outcome mutations. Every run atomically reserves the unfinished admitted task closure. Conflicting claims reject the entire operation; a shared completed dependency uses the immutable completion outcome. A consumer verifies completed dependency integration before implementation and completion. A new Core controller records required predecessors from live definitions and exact accepted completion outcomes. Recorded predecessors and validation group members stay within the original authority of a retained controller. Modern completion receipts require current check keys, definitions and evidence alongside source fingerprints. Legacy source-only outcomes use exact available source fingerprints. A changed prerequisite requires accepted current verification and complete recorded-source coverage before the consumer advances. Missing coverage remains an explicit source review prerequisite. Required descendants discovered through processing acquire claims before save. The helper rejects overlapping implementation without a separately specified cooperative protocol; no cooperative mode is enabled implicitly. A cycle, missing dependency evidence or conflicting dependency claim stops the affected run while preserving other runs.

`resource` acquires an exclusive stable resource key with a run/token receipt. Release requires the owning run and token after actual cleanup. Persistent resource claims never expire merely because a helper process exits; PID/host data supports inspection and explicit recovery. Keys cover mutable shared services, ports, Editors, fixtures, profile maintenance and publication resources. Shared env/credentials are read only inside existing authorization and never copied automatically. Resource names identify the actual shared resource, rather than the worktree label.

Publication/merge locks reside in the shared Git directory and serialize conflicting remote/target operations across worktrees. After acquiring the lock, re-fetch the target and re-read provider state. Foreign merges invalidate stale base review/checks. Worktree isolation alone never establishes independent runtime isolation.

## Environment profiles

Read the selected flavor profile before dependency setup or runtime launch. Preserve pinned runtime/tool/dependency versions and use reproducible declared installation recipes. Missing secrets, env files, credentials or local settings become concrete prerequisites. Never copy or commit secrets, infer production configuration or print credential contents. Generated files, caches, outputs, logs and artifacts remain worktree-specific unless concurrent sharing has verified support. Inspect absolute paths in tools/MCP settings; address the exact checkout. Record process ownership, ports, deadlines and cleanup. New worktrees grant no upgrades, production service access, player builds, devices, save resets, paid models or cloud operations.

General profiles identify repository-specific dependency, env, generated-directory and runtime-resource requirements. Web profiles isolate dependency/output directories, server ports, browser storage/data and worker lifecycles. Unity profiles preserve exact Editor/package pins, independent `Library`, `Temp` and `Logs`, exact project path, owned Editor/process, save/service isolation and fixture identity. A single-Editor MCP/service uses an exclusive resource claim or verified supported isolation. Parallel Git worktrees never authorize competing Editors or shared save state.

## Scoped evidence and commits

Scoped commits can leave the stock Git LFS 3.6.1 `post-commit` hook in the default hook directory when the available client matches and no lockable rule is present. Core checks the hook, attributes and proposed paths again before commit creation and application. The exception excludes aliases, custom hook locations, edited scripts, uncertain inputs, other hooks and ordinary merges. Do not remove hooks or alter permissions to pass the check.

Use the physical source path from `git worktree list --porcelain` and check the branch and head. For literal names read `git status --porcelain -z` with a NUL-aware reader. Do not copy display quotes into `changed_files`. A missing name can represent a deletion only if the admitted base indexed the file. For a changed ignored input inspect the rule locally with `git check-ignore -v -- <path>`. Keep build products outside validation inputs and repeat the affected checks.

Canonical mutations produce immutable per-run semantic events under `.skill-tree/history/run-events/`. Each event contains exact before/after task definitions, append-only completion outcomes, before/after checkpoint records and only the selected run's task-progress/check-attempt deltas. `export-run --run-id` creates a portable `.skill-tree/run-evidence/<run-id>/events.json` envelope in the source worktree for an authorized scoped commit. The envelope carries the queue/run IDs and operation history. Machine paths become logical run/canonical roots or opaque local-path references. Transport settings retained in adopted checkpoints become opaque local-value references rather than published machine configuration. Replay of an execution receipt with an external path requires an explicitly reviewed local mapping; unavailable runtime evidence remains unavailable until recovery and revalidation. Include task-owned implementation and referenced portable validation artifacts; omit machine-local locators, secrets and unrelated canonical updates. Refresh export after final checkpoint/completion. The envelope supplements canonical state and never replaces the canonical queue.

`replay-events --input <envelope>` uses semantic compare-and-swap under the canonical lock. Replayed event IDs deduplicate application; matching after-state also deduplicates a lost response. Conflicting task, validation-progress or checkpoint changes stop atomically. Unrelated tasks and outcomes remain intact. A reviewer integrates the event envelope with the canonical owner; ordinary copying of queue/checkpoint files between branches is unsupported. Identical terminal evidence remains immutable. Unavailable worktree artifacts are reported honestly rather than treated as fresh evidence.

## Playwright profile readmission

Run the Playwright refresh against the original registered Web worktree at the selected task `refresh-profile` checkpoint. Review the changed file digest and affected check IDs. Apply using the exact preview digest and owner instruction. A lost activation acknowledgement resumes the same prepared operation.

The operation preserves task progress, partial work, claims and existing check records. Affected Browser checks and completed prerequisites require current evidence before acceptance. Continue the same run through the ordinary controller handoff after admission.

## Completion and handoff

`finish` preserves implementation acceptance and the run checkpoint. For runs with recorded `reviewed_local_delivery`, use `controller-review` with the exact run ID after all scoped task commits pass. Review the whole committed diff against the returned base, using the returned identity and the exact controller decision-frame scope. Resolve findings, make scoped fix commits, revalidate affected checks and review the new head. Pass the current clean controller decision frame ID as `review_id` to `finish`.

Implement All and Work Through Next preserve the reviewed branch and offer the pull request review and fix cycle for exact source and target branches. Record a full path request with `pr: true`, `merge: true`, the exact target and the direct owner instruction. Implementation checks and local controller review qualify the source handoff. PR review checks the complete current head and base, affected final validation and hosted requirements. After provider-confirmed integration, the PR helper synchronizes the exact local target. Publication blockers preserve implementation acceptance. Resume reconciles existing PRs, operation keys and merged status before another write.

## Current-target integration

When the target advances, update the PR source and review the new head and base. Resolve authored conflicts in the source branch and regenerate affected package outputs before current checks and re-review.

Existing isolated current-target candidate preparation can preserve the reviewed source and combined tree without changing the target. `current-target-merge` reconciles only an original applying or recorded attempt already present in the exact target history. `merge-reviewed` likewise requires an applied merge with the exact prepared ordered parents and tree. A prepared attempt with an unchanged target remains available as historical evidence for the PR handoff.

## Partial completion of Implement All

From the canonical checkout, run `workflow-state.py partial-finish-preview <root> --run-id WR-<uuid>` after the exact Core Implement All run stops. The preview binds the queue, recorded checkout, accepted outcome events and commits, remaining task order, unfinished progress, in-flight checks, and owned resource claims. Reconcile original checks, hooks, workers and leases before applying the preview. Preserve unaccepted work in the original checkout.

Run `partial-finish` with the same run ID and a JSON input containing `expected_preview_sha256` and `owner_instruction`. Supply `preserve_unaccepted: true` when the preview identifies an unaccepted commit, dirty path or unfinished progress to preserve. An exact retry returns the original receipt. A different preview or an unresolved attempt preserves the stopped run.

Partial completion retires the live Git locator under the exact owner-bound transaction journal and archives the original checkpoint and progress. The original accepted outcomes, Git branch and worktree remain available. The terminal receipt frees the remaining task claims without changing queue entries. Ordinary resume, new resource acquisition and portable replay cannot reactivate archived runs. A pending profile refresh is preserved in the archived checkpoint and does not require executing the stopped scope.

### Optional reviewed local delivery

Use `partial-delivery-preview` with the archived run ID and an exact `target_branch`. The optional `target_worktree` selects the linked checkout for the authorized target. When the current target contains the accepted range, the preview reports verified ancestry. `partial-delivery` with the original owner instruction and preview digest can record the already-integrated result or reconcile an exact historic prepared merge observed on the target. Both routes preserve the target ref.

For new delivery, use a clean source branch with the sealed accepted tip. Review and verify the full diff through the pull request cycle. Keep the historical partial result and released task scope intact.

## Delivery through another PR or a verified target

Observe the exact closed PR before linking a replacement. A closed PR retains the original publication and leaves the merge order incomplete. From the canonical checkout use `workflow-state.py record-external-delivery <canonical-root> --run-id WR-<uuid> --input delivery.json`. Provide the queue `expected_source_hash` and optionally a nonempty `task_ids` subset of the completed run. Fetch the exact source, receiving and target commits first.

- Provide `receiving_publication_id` and `expected_publication_sha256` for the receiving PR. Core checks the original repository, remote, target and actual receiving head. The PR keeps the existing owner and review grant. After all task commits reach the same receiving PR, the closed publication records `superseded_by`. Use `task-status` to inspect each association.
- Provide `merge_commit` for external integration. Core verifies the full commit ID against the live target and every selected task revision. A verified merged receiving publication also supplies the integration commit. Only verified integration of all completed tasks sets `externally-merged`. The external receipt grants no Core review.
- For a cherry-pick, map each affected task ID to the full replacement commit in `receiving_commits`. Both single-parent commits must have identical nonempty changes to paths, modes and blobs. A matching title or trailer alone cannot establish equivalence.

To retire a closed or superseded worktree, use `cleanup-worktree` with the exact canonical root, run ID and input `{"archive":{"kind":"remote"}}`, or supply `{"archive":{"kind":"bundle","path":"/absolute/archive.bundle","sha256":"<digest>"}}`. Preserve the exact branch and head in the remote or a self-contained bundle. A missing checkout also requires `external_removal` as described below. For a recovered checkout, first request a separate inspection with `{"inspect_ownership":{"worktree":"/absolute/checkout","reference":"<evidence>"}}`. A changed registration, active maintenance, unresolved stop or dirty checkout prevents removal. Retirement preserves original receipts and never records a merge.

Give the canonical bundle path. A path through a symbolic link, such as the macOS `/tmp` directory, is rejected with the canonical path to use.

A retired closed or superseded run counts as finished. The run needs the removed cleanup record, `workspace_state: removed`, a closed or superseded disposition and an archive receipt in the retained cleanup scope, `order_completed: false` and no merge commit. A run retired while closed stays finished after a linked replacement PR records `superseded_by`. A later external merge follows the `externally-merged` rule. A finished retired run needs no locator mapping and passes the package update idle check, and the run keeps every original record unmerged.

Before retirement, a closed or superseded run still needs the locator mapping so that the worktree can be retired. The run also holds the package update, because the source has no delivered or archived copy yet. The hold names `cleanup-worktree` retirement as the next step.

## Withdrawn worktree cleanup

A standalone withdrawal retains the original task outcomes and an unpublished run summary under `.skill-tree/history/runs/`. The summary binds the run, workspace and exact outcome digests. A mixed run follows the ordinary delivery path for accepted work.

From the canonical checkout, use `cleanup-worktree` with the exact withdrawn run ID. Cleanup verifies the withdrawal receipt, registered ownership, idle state and checkout contents under the same staging guards as post-merge cleanup. The local source branch must still point to the recorded launch commit. A changed head defers removal and reports the commits beyond the base. Inspect and preserve any extra work before retrying. After removal of the registered checkout, cleanup deletes only the original local branch at the expected commit. A retry reconciles an interrupted removal. The remote and target branches remain unchanged.

## Post-merge worktree cleanup

Each private-index status scan during cleanup has a 45-second allowance plus one second per full thousand tracked entries, capped at 240 seconds. The extra time covers rehashing and clean filters. A timeout still defers cleanup. Inspect the worktree and filter latency before retrying. Other Git commands keep the normal limits.

Confirmed removal records `workspace_state` as `removed` alongside the cleanup receipt. An exact retry can reconcile a prior removal without deleting another checkout. A replaced directory or changed locator remains untouched. Cleanup of a merged, closed or superseded publication keeps the local source branch and leaves remote refs unchanged. Only the verified empty withdrawal route removes the local source branch. Preserve accepted evidence bytes. Save any later PR review logs separately outside the retiring checkout.

Verified local and controller-linked provider delivery evaluate cleanup after saving the merge result. New controller provisioning records a creation token in the linked Git administrative directory and the run checkpoint. Cleanup requires the matching token, run locator, source branch and head, and current target reachability. Existing or recovered worktrees without qualifying creation evidence are retained.

Cleanup checks each task outcome against the recorded `task_git_commit.commit` or the sole full commit ID in `commits`. The task revision must belong to the delivered history after the recorded base. Contradictory scoped receipts and mismatched blobs defer removal. An outcome without a unique revision requires evidence at the delivered source. Revalidated checks, source reviews and publication checks keep the delivered source as the verification point, even when a task outcome records the same path and digest. Historical queries expose the matching `git_commit` for artifacts after cleanup.

An executed negative control can have a private report at `.skill-tree/artifacts/check-executions/<run-id>/<check-id>-red.txt` in the canonical checkout. The original `.skill-tree/run-evidence/<run-id>/<check-id>-red.txt` must be absent from the task commit, the delivered commit and the worktree. Only an expected behavioral failure in a sealed completed check can use the archive. Cleanup verifies the run, check, exact SHA-256 and Git exclusion of the untracked archive. The file must be a regular file of at most 65,536 bytes without symlinked components. The cleanup receipt and history report the verified `canonical_path`. Final checks and other evidence cannot use the private report.

Git references and canonical outcome and run records remain available. Cleanup copies ignored evidence with matching digests into the canonical run-evidence directory before removing a worktree. Recorded final-validation receipts for the original publication checkout and local check reconciliation evidence for the same run follow the same retention rules. A new final-validation attempt captures available receipts from superseded candidates in the same Git registration. Diagnostics from a local check without a qualified verdict stay in the canonical checkout.

The initial installer seals exact journal and backup digests in the owned Git worktree registration before activating a generation. Admission binds the observed receipt digest. Recovery without the original activation acknowledgement leaves the unverified runtime files outside the removal scope. The original admitted profile also identifies ignored files installed for the worktree. The cleanup guard checks the current bytes of each ignored file against recorded installer digests or retained evidence. Unknown paths, changed bytes, symlinks and unrelated subdirectories defer removal, including when Git ignores the whole Skill Tree directory. Legacy files without matching ownership or evidence require separate recovery.

A generation without the sealed runtime receipt replaces a tracked installation profile through the setup journal `.skill-tree/installation/.last-transaction.json` and one backup in `.skill-tree/installation/.backups/`. Admission without the receipt always records `initial_profile.setup_files`: the journal and backup digests when the journal passes the strict check, and an empty map otherwise. The strict check requires schema 1, the `core` channel and the exact worktree path as the project root. The journal must hold exactly one entry for the tracked profile, and the entry's `old` and `next` tree digests must name the source and admitted profile bytes. The backup and staging paths of that entry share one slot number. The backup directory must contain only that slot, with bytes equal to the source profile digest. No staging directory or active journal may remain. Cleanup retains the recorded setup files only when the current check returns the same digests. A run without the `setup_files` key was admitted before the record existed and relies on the strict check alone. The strict-check fallback retires once no unfinished admitted run lacks the `setup_files` key.

The tracked profile with the run's admitted bytes and an index entry equal to the source commit is the only accepted tracked change. Before Git worktree removal, cleanup restores the committed profile bytes in the staged checkout and repeats the content check. A failed removal puts the admitted bytes back after the checkout returns, so a retry still identifies the installed files. An interruption between the restore and the removal leaves the committed profile in the checkout. Installed files that Git ignores then keep cleanup deferred until explicit recovery. A staged profile, a profile with other bytes, a changed setup file or any other tracked change defers removal.

Run checks store runner results under `.skill-tree/history/check-runner-results/` in the canonical checkout rather than in the run worktree. Cleanup accepts a runner result record that the source commit lacks when the canonical checkout holds a regular file with the recorded SHA-256 and no symlinked path component. The canonical runner result check precedes the ignored evidence classification, and a different canonical file keeps cleanup deferred. A missing canonical runner result follows the committed and ignored evidence rules. Other evidence under `.skill-tree/history/` also follows the committed and ignored evidence rules. The `worktree_cleanup.canonical_evidence` list records each accepted path and digest.

A project can keep run evidence in a path excluded by Git ignore rules, such as `.skill-tree/`. Cleanup treats an evidence record as ignored evidence when the source commit lacks the path and the current Git ignore rules of the canonical checkout exclude the path. After the ownership and location checks, in-place cleanup verifies each ignored evidence file in the worktree against the recorded SHA-256 and copies the file to `.skill-tree/run-evidence/<run-id>/retained/<sha256>/<path>` in the canonical checkout. The copy precedes the source, target and content checks, so a deferred attempt keeps the retained copies. The worktree content check, repeated just before removal, accepts only ignored files whose current bytes match the recorded SHA-256 and ignored directories that contain only such files. A changed evidence file defers cleanup even when a retained copy exists. Other untracked or ignored content still defers cleanup. A worktree of a project that ignores the whole `.skill-tree/` directory also holds ignored Skill Tree state, such as the worktree installation profile, so in-place cleanup defers there. Without a worktree, cleanup uses a matching retained copy and defers on a retained copy with a different digest. When no retained copy exists, the recorded SHA-256 remains the only evidence, and the cleanup receipt marks the path `unavailable`. Two ignored records of one path with different digests keep in-place cleanup deferred, because the worktree holds one version. Recorded evidence paths with one digest where one path is the parent directory of another cannot both be retained. The `worktree_cleanup.ignored_evidence` list records each ignored path, digest and status. Historical queries read a matching retained copy after cleanup. Evidence without a verified commit, canonical record or eligible ignored copy defers cleanup.

A local check attempt cancelled with `cancelled-no-result` can leave the runner report `.skill-tree/artifacts/check-executions/c-<attempt>.json` in the worktree, while the cancellation receipt records only the process cleanup file. Cleanup retains that report when the canonical receipt of the same run records the original local launch. The report must be an ordinary file within the local check read bound, with kind `local-check-execution` and schema 1. The report origin must hold exactly the receipt task, check, attempt, run, expected key, expected definition and environment identity. The report `executable_sha256` must equal the original launch. The retained copy is listed with status `retained-cancelled` as an archive only, never as check evidence. Any other report keeps cleanup deferred. A check artifact that the operator wrote for a static check and later replaced with a new record is not retained. The operator removes that superseded artifact from the worktree before cleanup.

The controller records the original cleanup attempt, moves the checkout to a private temporary Git worktree path, and rechecks the delivery target, identity and untracked, ignored and tracked content. A clean checkout is removed with ordinary Git worktree removal. A failed safety check restores the original location when available. A conflicting original location preserves the staged worktree for inspection in `git worktree list`.

The delivery record exposes `worktree_cleanup` with `removed` or `deferred` status and a reason for deferral. A deferral for local, untracked or ignored worktree content keeps the general reason in the delivery record. The `cleanup-worktree` response adds `offending_paths` with up to five sorted repository-relative paths and `offending_path_count`. Each listed path is ASCII-escaped and capped at 200 characters, and directories keep a trailing slash. A prepared attempt remains recoverable after interruption. From the canonical checkout, run `workflow-state.py cleanup-worktree <canonical-root> --run-id WR-<uuid>` to reconcile or retry the exact attempt.

### Repairing a finished run reopened by intake

Earlier releases let intake after `finish` append Pending IDs to the finished run and set the phase to `capture-findings`, which blocks worktree cleanup. From the canonical checkout, run `workflow-state.py repair-finished-run <canonical-root> --run-id WR-<uuid>` to preview the repair. The selected run must have a recorded finish. The command verifies the whole run event chain: sequences run from 1 to the recorded event sequence without gaps, every event ID is an applied event, each `checkpoint_before` equals the previous `checkpoint_after`, and the last `checkpoint_after` equals the registry run. The finish event is the first event whose `checkpoint_after` records `finished_at` with phase `completed`.

For the intake repair, a contaminating intake event only appends new Pending IDs and creates matching Pending entries, and the first contaminating event can also change the phase. Every other post-finish event, such as a merge confirmation, leaves the phase and Pending IDs unchanged. Detached IDs are the IDs appended by contaminating events and must be absent from the Pending IDs recorded at finish. Processing results, required, deferred and admitted IDs and completion fields must equal the finish checkpoint.

The preview returns `detach_ids`, the restored phase and Pending IDs and `expected_state_sha256`. Apply with `--apply --input <repair.json>`, where the input object repeats `expected_detach_ids` and `expected_state_sha256` from the preview. The repair restores the phase from the first contaminating event and the Pending IDs, including maintenance Pending IDs when present, from the finish checkpoint. Next action, stop reason, delivery, publication and queue entries stay unchanged, so the detached Pending entries remain queued. The save records a run event and writes `.skill-tree/history/runs/run-wr-<uuid>-finished-repair.json`. A repeated request for a matching repaired run returns the receipt without a write. After the repair, `cleanup-worktree` can remove the worktree of a merged run.

A separate repair covers a legacy standalone promotion that moved a completed run to `dependencies`. Recovery requires an identical finish archive, a confirmed merge, no claims, resources or task progress, and one matching Pending removal and Ready main task creation with the original processing fingerprints. The preview identifies the deferred task and processing result. The same apply parameters restore the completed phase and original deferred and processing lists, clear the obsolete selection prompt and retain the detached result in the receipt. The task, later outcomes and delivery remain intact. Missing evidence or unrelated checkpoint changes block repair.

A verified move keeps the native Git administrative registration, original controller marker and branch. Use `recover-workspace` for the exact run with the current moved directory and a recovery reference. Core retains the original owned location digest and the verified move before activating the locator. Retry an interrupted activation with the same moved directory. After a generic locator replacement, supply the exact previously verified directory as `previous_worktree` with the same moved directory to verify the relocation before cleanup.

A prior external removal can be acknowledged through `cleanup-worktree` with `--run-id` and an input object containing `external_removal.worktree` and `external_removal.reference`. Core verifies actual worktree and administrative absence, the delivered source and target, and committed evidence. Ignored evidence follows the ignored evidence rules above. After a deferred in-place attempt and a forced worktree removal, the acknowledgement reports the evidence retained by the deferred attempt. A retry also completes runs whose worktree removal discarded ignored evidence files before retention existed. The receipt records `removal: "external"` alongside the original cleanup scope. Exact retries return the retained receipt.

```sh
python3 scripts/workflow-state.py workspace-setup <canonical-root> --input <setup.json>
python3 scripts/workflow-state.py start <launch-worktree> --standalone --mode next --id T-<uuid> --input <workspace.json>
python3 scripts/workflow-state.py start <launch-worktree> --standalone --mode all --input <workspace.json>
python3 scripts/workflow-state.py advance <worktree> --run-id WR-<uuid>
python3 scripts/workflow-state.py export-run <worktree> --run-id WR-<uuid>
```

Setup JSON is empty for a new registry. Adoption JSON specifies `adopt_run_id`, `base_branch`, `branch`, `worktree` and any explicit local-base rationale. Start JSON supports `remote`, `base_branch`, `branch`, `branch_prefix`, `worktree`, `limits` and `delivery_authorization`. Use `implementation_operation` with `work-through-next` for mode next and `implement-all` for mode all in the standalone commands above. Optional `snapshot_ids` selects a nonempty unique list of exact prioritized `T-` roots for mode all. Omission selects the full initial prioritized queue. Selected roots retain queue priority and document tie order; required dependencies join admission without adding unrelated roots. Invalid, duplicate, blocked or non-prioritized selections fail before claims or workspace creation. Mode next rejects `snapshot_ids`. Resume preserves every recorded ID, scope, counter, budget and stop condition. Fixture qualification covers local Git and controlled providers; live Git hosting and actual runtime isolation require matching evidence.

For an owner request such as “Implement All for these two tasks”, `workspace.json` supplies the selected identities:

```json
{
  "implementation_operation": "implement-all",
  "branch": "feature/cart-discounts",
  "expected_source_hash": "<inspected canonical future.md SHA-256>",
  "snapshot_ids": [
    "T-11111111-1111-4111-8111-111111111111",
    "T-22222222-2222-4222-8222-222222222222"
  ]
}
```

Replace the example identities with existing Ready task IDs and supply the SHA-256 of the inspected canonical queue. Run the mode-all command from the worktree on the branch selected to receive the reviewed merge. Later queue additions remain outside the frozen snapshot unless scoped processing admits required descendants. A root group supplies execution scope; `validation_group_id` supplies validation batching and never selects extra roots.

Remote provisioning records the selected claims, task source hashes, queue identity, branch and destination before fetching. The fetch uses a run-specific Git ref outside the queue writer. The controller checks the remote generation before and after creating the linked checkout. The native worktree lock and the recorded owner identify creation across a lost response. An interrupted operation resumes through `recover-workspace` with the exact run ID, original destination and resolution. A confirmed missing branch releases an untouched initial reservation. A transport failure retains the reservation. A changed owner, task input or pinned branch needs reconciliation.

### Project integration branch

The canonical `.skill-tree/integration.json` accepts one `integration_branch` value. An explicit `target_branch` selects the launch target before that project value and the `develop` fallback. A Full Cycle base must equal the target. An ordinary PR may supply an independent `base_branch` for implementation ancestry. The remote base commit is pinned at reservation and verified on activation. Set `expected_base_commit` to the exact qualified object ID to reject drift between plan and launch.

### Extend an existing checkout

Use `extend-cycle` to admit owner-selected work on an independently authorized Full Cycle. Keep the exact run ID, checkout, target and publication. Confirm the reviewed queue and new dependency claims. Resume the resulting snapshot with `advance`. A changed head or competing claim requires another preview. Ordinary Implement All uses the existing `admit-task` route.

## Recover reservations and review changed paths

For a reserved standalone launch interrupted during provisioning, inspect `runs`, the original checkout and the installation lock. Wait for the current writer. Retry the original guarded request without changing the branch, worktree, target, scope or instruction. For an original unguarded standalone launch, include the inspected exact `resume_run_id` on retry. Do not remove locks or replace claims.

Inspect `outside_touch` in the `implemented` and `complete` results. A warning identifies changed files outside the declared paths. The original task boundaries and scoped commit checks still apply. For a scoped commit, optional `commit_body` accepts nonblank text up to 8192 UTF-8 bytes with LF line breaks. Keep reserved task trailers out of the body and use `commit_trailers` for approved trailers. Hidden installations require neutral text. Recovery requires the original completion request.

For standalone maintenance with several controllers, use `refresh --standalone` or `audit --standalone` with the inspected `expected_source_hash`. Supply the normal scope, sources, checks and coverage gaps for an audit. Both commands rebuild the queue index while preserving controller selection, claims and progress.

## Bind an after hook to a task

Use the installed operation path for `package_root` and the matching bundled `scripts/workflow-state.py hook-start <project> --input <request.json>`. Replace the example identities, paths, hash and mode with the inspected scope and actual authority. The explicit Manual example uses a task context and an independent event ID.

```json
{
  "request_id": "after-counter",
  "package_root": "/project/.agents/skills/skill-tree-implement-next-future-task",
  "event": {"id":"counter-delivered","operation":"skill-tree-implement-next-future-task","anchor":"after"},
  "context": {"kind":"task","id":"selected-counter","task_ids":["T-c307621d-21db-48ad-b29a-af40955e4d4e"]},
  "expected_source_hash": "6da13c314d7f45ebf5f135d5aa1e8e0a5f8c1246817b8231cdfa6c58e8c53f6b",
  "mode": "manual",
  "executor": {"id":"host-worker","context_id":"counter-implementation"}
}
```

Include the actual `run_id` in context for a linked controller and use the registered checkout. After completion, the after boundary can bind the original successful task outcome. A supplied body must match the retained content fingerprint. Missing evidence, a cancelled task or an unverified replacement cannot restore a task or authorize a new implementation.

## Release an unfinished run

Use release-run with the exact canonical root, run identifier and action preview. Apply requires action apply, expected_preview_sha256, reason and owner_instruction. Only a stopped or blocked workspace without outcomes, publication or live attempts qualifies. The release archives progress and the original binding, retains source and evidence, and leaves Ready tasks available to a fresh controller. Repeat the identical apply request after a missing acknowledgement.

For a directed child use run-release-child with the current Director guard, assignment_id, child_run_id, reason and owner evidence. Pass the inspected digest on apply. An explicit release_assignments list on the original launch permits the Director to release only the named stopped children under the recorded authority. Release grants no task completion or publication.

### Recover retained worktrees

For a complete external delivery without a registered publication, invoke `cleanup-worktree` without an archive. Require all recorded integrations on the pinned remote target and the exact delivered source. Retire closed or superseded publications only with the original archive. After verified target succession, cleanup rechecks the merge on the recorded successor.

Keep ignored evidence at the original path until managed retention verifies the bytes. Restore missing originals from a matching backup before retrying. Never manufacture replacements. Preserve any reported reflog revisions on independent refs and inspect the history. When automatic cleanup remains blocked, only after independent verification and preservation of evidence may the owner remove a clean worktree and record `external_removal`. Never force removal.

## Explicit correction of an undelivered run target

The launch base, launch delivery authorization, repository/remote identity, source branch, original run ID and admitted task scope are historical facts, not editable fields. If the owner changes the receiving branch, select the exact original stopped or completed undelivered remote run. Do not edit the checkpoint, reuse the old approval, invent a merge commit or close a task on the basis of a branch name.

From the canonical root use `workflow-state.py run-retarget-preview <canonical-root> --run-id WR-<uuid> --input <preview.json>`. Supply:

```json
{"expected_source_hash":"<current future.md SHA-256>","target_branch":"release/example","reason":"Owner moved the receiving PR to this branch."}
```

The read-only preview binds the old and new exact remote branch/commit pairs, local source head, launch identity, claims, current task/accepted completion evidence, pending-work fingerprints, associated publication identity, changed paths and check impact. The preview identifies a same-base/no-rewrite, preserved-candidate/revalidation, branch-reconciliation or external-delivery-inspection route. A missing commit object or uncertain ancestry stops the preview rather than guessing. The owner must see the exact preview and give a nonempty rationale and explicit approval of the preview digest. Apply with `run-retarget-apply` using the same input plus `expected_preview_sha256`, `owner_instruction` and `owner_evidence` (`{"kind":"owner-message","reference":"<actual approval message>"}` or equivalent `submitted-answer`). A changed queue, source head, remote identity/commit or publication observation requires a new preview and approval.

Changing a target by itself grants neither PR effects nor merge effects. Only a separate, explicit owner effect grant can be included as `delivery_authorization` in both preview and apply, with exact `target_branch`, boolean `pr` and `merge`, nonempty `owner_instruction`, and distinct `owner_evidence`. The grant cannot escalate the original permissions and merge requires PR permission. No ref, PR, source, check result or task evidence is rewritten during apply. Reconcile pending work, claims, publication operations, effects or unresolved handoffs first; local-only and Director-specific delivery orders follow separate contracts.

Apply appends an immutable receipt chain under `.skill-tree/history/run-retargets/<run-id-lower>/`, records the effective target separately, and leaves original launch provenance unchanged. An interrupted writer is recovered through the canonical transaction; replay of the exact approved request returns the retained receipt. Read the retained receipt with `run-retarget-read` and `{"preview_sha256":"<approved preview SHA-256>"}`. Missing, divergent or unlinked receipt history is an error. Selected-run continuation checks the independent receipt directory even when registry markers are absent. An unrelated source checkout and run never inherit the selected-run hold. Reconcile the current receipt and freshly validate affected evidence before any next task, publication, merge, external delivery or cleanup. The guarded metadata transition is not evidence that the actual source is integrated.
