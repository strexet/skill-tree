# Changelog

## 1.4.0 (2027-01-02)

- Director can preview and pause registered projects and parent runs before a restart. A fresh status check identifies missing acknowledgements and changes to the workspace.
- Controlled updates recognize verified project checkpoints and retain earlier pauses. Waiting reports distinguish active work, pending delivery, conflicting validation records and checkout changes.
- Director checks for equivalent starts across plans. An owner can inspect a duplicate and cancel a verified idle predecessor while preserving the completed run.
- Source repair intake from Director requires the approved route and checks it again inside the child writer.
- Managed Implement All children can publish and merge under the later owner order with a merge commit. Owner status shows their review links.
- Explicit relocation can restore a missing Claude compact hook when the installer owns the entire settings file. A new run worktree can be admitted without that ignored file after the same proof, without writing settings. Ordinary verification stays read-only.

## 1.3.0 (2027-01-02)

- Director can pause a project at a safe checkpoint, show the conditions for resuming and reconcile work before it continues. The owner view lists stalled work, pending decisions and pull requests ready for review.
- Executor plans now follow workspace restrictions and preserve separate permission to open and merge a pull request. A single assignment can cover an ordered group of Ready tasks and their dependencies.
- Workspace audits compare Git activity with recorded deliveries and flag unregistered repositories. A compact, read-only summary helps restore task context after a session is shortened.
- Installation and validation report timeouts more precisely. Ready previews recognize verified checks, and completed local work can be linked to an integrated pull request.
- Art workflows retain study evidence across restarts and check animation, equipment clearance and scene placement against recorded Unity captures.

## 1.2.0 (2026-12-29)

- Director validates Unity project roots before registration, recovers interrupted setup and previews removal of mistaken registrations while protecting existing installations.
- Task and PR reviews retain separate passes, findings and resolutions. Review history flags incomplete evidence and distinguishes retries from fresh passes.
- Protected Git synchronization preserves compatible local documentation edits. GitHub transport failures, concurrent writers and stale prerequisite checks now give specific recovery steps.
- The 2D and 3D workflows share reviewed reference panels, animation phases and motion evidence. New checks cover staged assemblies, isolated garments, Unity delivery and repeat imports.

## 1.1.0 (2026-12-26)

- Full Cycle now plans independent work for groups of three or more tasks. It can select two, four or eight workers when matched project measurements establish time savings, at most 20 percent token overhead and no increase in confirmed findings. Missing evidence keeps execution sequential. Full review remains in place.
- Status and What's next show blockers, shared files, estimates and Pending suggestions. Owners can reconfirm or close eligible clarification sessions.
- Owners can retarget an active run with explicit approval. The workflow rechecks the target, publication rights and evidence of delivery before continuing or cleaning up.

- Claude Code installations receive owned role agents in `.claude/agents`: reviewer, critic, resolver, final-reviewer, arbiter and planner receive only Read, Grep, Glob and Bash, and the agent rules keep the six review and decision role agents read-only, while worker and controller keep project tools without desktop app servers. Every role stays on Opus 5.5 with high effort. Role models come from one catalog, `.skill-tree/config/claude-models.json`, so a new model version or family name needs one catalog edit and an update; an inconsistent catalog stops the installation with an explicit error. Verify reports edited or missing role agents, updates replace and retire owned agents, and a user file with the same name stops the installation.

- After a visible Claude Code installation, the installer offers the private Claude role policy and writes it only after an explicit yes or `--claude-policy`. Director setup offers the same policy through `claude-policy-offer` and `claude-policy-create`. The policy keeps every role on the catalog default, grants no MCP servers or optional tools and is never replaced. Director status and What's next report `role_profiles`: disabled, invalid or enabled, the effective reviewer model with the source of that model, and role agents whose model is missing from the catalog. Director routing and the Claude Code bridge name the installed `skill-tree-<role>` agents and refresh on update.

- Claude role settings now reach in-session role agents. `agents.py resolve` returns the effective model, effort, tools, MCP servers and field sources without the isolated launcher policy, plus the Agent tool values for a one-time directive; without the owned role agent file, as in a hidden installation, the Agent tool values name `general-purpose` with the effective model and effort. A standing choice rewrites only the model and effort lines of the owned role agents through the installation manager (`--role-agents`); the ownership receipt records the choice so verify and update keep the result, and reset restores the default agents. Models, efforts and tiers come from the model catalog. Every role, including planner, final-reviewer and arbiter, accepts any catalog model and effort on an explicit owner choice, so a user with access to weaker models only can still configure every role; a protected role below the catalog default returns `warnings` naming the role, model and effort in resolve, preview and apply, and policy model and effort lists still apply. The catalog adds a `balanced-review` preset for reviewer, critic and resolver on Sonnet 5.5 high; the preset stays disabled until the owner applies the preset. Every role still defaults to Opus 5.5 high.

- Task outcomes record which roles ran. A new completed or cancelled outcome row carries `roles`: one row per role with agent type, model, effort, thread count and usage, plus review rounds, governance threads and host roles without a launch record. Resolver, critic and arbiter rows come from the recorded governance attempts; reviewer, worker, planner, final-reviewer and controller rows come from optional `role_launches` in review and completion requests. Missing values read `unrecorded`, usage stays `unknown` unless the host reported every launch, and older outcome rows stay unchanged.

- Isolated Claude role launches can read the selected checkout and use more MCP servers. A role granted Read, Grep or Glob receives the checkout through `--add-dir`; before this change a live launch was denied reading a repository file. Host policy accepts HTTP servers (https, or http on loopback) with headers or a trusted `headersHelper`, and `{user: "<name>"}` references to servers from `~/.claude.json`. A `headersHelper` is one plain absolute path, and loader and interpreter variables such as `LD_PRELOAD` or `JAVA_TOOL_OPTIONS` are refused in server environments. Server values stay in a private 0600 file outside the child working directory and the checkout; previews and results show server names, kinds, URL origins, stdio commands with the argument count, and header and environment names, never the values, and the review digest binds each server definition by hash. `max_usd` can set a separate budget per role. The guide limits the launcher to short independent decisions and keeps gateway authentication in private settings.

- The Claude cost lab adds `role-pilot`, a disabled pilot of cheaper reviewer, critic and resolver models. The command freezes a paired rotation by task within one project and task type and reports cost per accepted task, findings that other reviews found later, first-pass acceptance and re-review rounds. The pilot stops when the candidate missed-finding share exceeds the control share by the configured margin or when the 95% lower bound of the saving on the complete set of settled pairs is not above zero or cannot be identified. Outcomes must match the frozen role models and launch limit while other roles stay on the default. The pilot starts only on an explicit owner start for the frozen plan and never dispatches or changes a default; every role stays on Opus 5.5 high.

## 1.0.10 (2026-12-23)

- Coordinated updates can restore stale profile admissions for blocked runs when the previous installation, paused checkpoint and compatible environment are verified. The report lists recovered runs in `recovered_admissions`.
- Recovery preserves unanswered owner questions, task reservations and publication restrictions. Repeated updates verify the recorded admission event against the original migrated worktree.

## 1.0.9 (2026-12-23)

- Coordinated updates renew valid profile admissions for paused Core runs without restarting work. The update report identifies runs that still require admission.
- Concurrent publication can recover interrupted push preparation. Recording orchestration checks holds the writer lock for less time.
- The owner can approve a merge later for the same Full Cycle pull request. Intake previews check classification reasons and workflow scope checks recognize described paths.

## 1.0.8 (2026-12-23)

### Fixed

- A controller adopted from a committed pre-registry checkpoint can recover its original completion references and request fresh review of historical dependencies after verified source moves. The workflow preserves existing validation plans, open owner decisions, task reservations and the original outcome ledger. Ambiguous history and conflicting files still stop continuation.
- Local synchronization preserves overlapping edits, policy conflicts surface during task clarification, and Claude critic launches check their input.

## 1.0.7 (2026-12-23)

### Fixed

- A coordinated update can now use an independently verified idle checkpoint after the last recorded task outcome or between confirmed pull request creation and the first review round. The updater still waits by default. A named exception requires current evidence for every waiting participant. Started reviews, unresolved writes, active tasks and prior pauses keep their existing protections.

## 1.0.6 (2026-12-22)

### Fixed

- A commit on an unrelated branch no longer interrupts a coordinated update of the project and registered review worktrees. The update verifies Git ancestry and compares the complete registration list against the sealed plan. Branch changes, rewinds, missing evidence and changes to receiving worktrees still stop activation.

### Recovery

Use the verified 1.0.6 coordinator and the original operation ID to resume or cancel an interrupted 1.0.5 update. The coordinator can recover a single external branch advance when one of the previous 16 first parents exactly reconstructs the recorded Git registrations. The original archive, task checkpoints, earlier pauses and installation receipts remain in force.

## 1.0.5 (2026-12-22)

### Fixed

- A coordinated update can now proceed when a registered worker pauses after recording a task result or before selecting the next task. The coordinator recognizes the matching processing and finish steps, preserves earlier pauses and requires a live acknowledgement. Unsettled commits and checks block installation.
- Source tests isolate temporary Git indexes from inherited optional lock settings. On macOS, the runner uses the selected Apple Git directly after matching the executable version and tool directory.

### Source testing

Use `npm run test:feedback -- --plan` to preview a focused selection. Use `--module` for named tests or `--full` for the whole Python and Node inventory. Both languages share a bounded queue. Selected timing tests advance a controlled clock while independent timeout tests still wait for real processes. Partial runs cannot qualify a release.

### Upgrading

Run the coordinator from the verified 1.0.5 package when upgrading 1.0.3 or 1.0.4. Keep the operation journal until verification. A pause requested by an update ends after activation and admission checks. An existing pause remains in place.

## 1.0.4 (2026-12-22)

### Fixed

- A Director update now includes the parent instructions and root skill for every installed host. The update verifies the workspace even when the service is already current. Recovery preserves user notes, permissions, queue contents and existing pauses.
- Claude Code examples open the installed Setup script and request workspace status. A Claude-only project can run both examples without Codex.
- Director run commands accept a JSON request over a pipe or from a file. The update checkpoint uses the same request as the command.

### Upgrading

Use the coordinator from the verified 1.0.4 package for this upgrade. Older coordinators can report successful service updates while leaving the workspace files unchanged. Check the workspace result in the update report and run the Director verification from the parent folder. Keep the original operation journal for recovery.

## 1.0.3 (2026-12-22)

### Fixed

- A paused worktree migrated from an older location can receive later coordinated updates. The coordinator verifies the original approved migration and the current installation against the same registration, Git commit, blocked run and task reservations. A later update can be resumed or reversed after an interruption. The original pause stays in place. The update grants no cleanup rights.

### Upgrading from 1.0.1 or 1.0.2

- Use the coordinator from the verified 1.0.3 release. After a successful migration, omit `legacy` on later requests. Keep the original request, update journal and setup receipts. A missing proof or a changed binding stops the update for inspection.

## 1.0.2 (2026-12-22)

### Fixed

- A Director assignment can now verify successive coordinated updates against its original frozen plan. Every transition requires the original project, matching activation receipts and the same approved run. Existing pauses stay in place. After a cancellation, the original approval is checked through the verified rollback.
- `update-inspect` now shows the last recorded step for each project and required worktree during installation and rollback. Only the overall `completed` state confirms a successful update.

### Upgrading from 1.0.1

- Use the coordinator from the verified 1.0.2 release when updating a workspace with an existing Director plan. Keep the original request records, update journals and native setup receipts until the assignments finish. If an earlier tool already discarded a required transition, recover the original evidence before continuing.

## 1.0.1 (2026-12-22)

### Added

- Request a coordinated update for a Director workspace or a standalone project. Active workers pause at safe checkpoints. Only workers paused by the update can continue automatically after verification. Inspect the local report, resume an interrupted installation or cancel with verified restoration.
- Include required owned worktrees in the update. Keep historical and unrelated checkouts intact. An explicit complete selection installs all supported operations for each existing provider.

### Fixed

- Preserve earlier owner waits and distinguish active publication from a completed delivery or a verified retired worktree. An old client without cooperative checkpoints requires natural completion or independent evidence for a specific idle boundary.
- Verify installed providers and partial operation sets without repeating individual selectors. Support a verified tracked legacy profile in a paused registered worktree.
- Repair an already finished run reopened by later standalone processing when the original archive and event history agree. Retain the task and outcome history.
- Recover an interrupted linked installation or rollback from the exact native journal. Verify the original profile before switching an unfinished controller and admit the updated profile without launching an idle task.

### Known limitation

- A Director plan created before two consecutive profile changes can fail its next assignment check after the second change. Complete the plan before another profile change until verified support for multiple transitions is available. The [coordinated updates change](https://github.com/strexet/skill-tree/pull/165) covers a single transition.

## 1.0.0 (2026-12-22)

### Added

- Choose a Claude agent profile for one assignment, save a personal role preference or reset the preference. The trusted launcher accepts a bounded selection of approved tools and MCP servers. Planning, arbitration and final review keep the required model. [PR #163](https://github.com/strexet/skill-tree/pull/163)
- Measure Claude usage with separate cache write and read counters. The local comparison tools retain rejected attempts and evaluate cost, latency and quality before a rollout decision. [PR #162](https://github.com/strexet/skill-tree/pull/162)
- Review a recognizable subject across 2D edits, plan repair masks and verify protected pixels in the final export. [PR #160](https://github.com/strexet/skill-tree/pull/160)

### Fixed

- Resume controller steps and reconcile publication after an interrupted installation or a busy queue writer. [PR #155](https://github.com/strexet/skill-tree/pull/155), [PR #156](https://github.com/strexet/skill-tree/pull/156), [PR #157](https://github.com/strexet/skill-tree/pull/157), [PR #158](https://github.com/strexet/skill-tree/pull/158) and [PR #159](https://github.com/strexet/skill-tree/pull/159)
- Preserve task decisions, check the exact accepted commits before publication and report reviews that still require evidence. Review a whole changed file or a commit message without a fabricated line number. [PR #161](https://github.com/strexet/skill-tree/pull/161) and [PR #164](https://github.com/strexet/skill-tree/pull/164)
- Reconcile verified worktree removals and allow more time for large Git status checks during cleanup. Recognize an inactive stock Git LFS 3.6.1 hook under scoped checks. Preview existing Pending selections across intake batches in Director. [PR #164](https://github.com/strexet/skill-tree/pull/164)

## 0.22.0 (2026-12-20)

### Added

- Animate 2D sequences with the [2D Animate](https://github.com/strexet/skill-tree/blob/v0.22.0/.skill-tree/skills/general/skill-tree-2d-animate/SKILL.md) stage and check continuity across frames. Repair rejected frames, invalidate the frames that depend on them and resume from verified revisions. [PR #147](https://github.com/strexet/skill-tree/pull/147) and [PR #148](https://github.com/strexet/skill-tree/pull/148)
- Launch the local monitor with the global `skill-tree monitor` command. Collect every registered Director project and its queue with `skill-tree monitor --all`. [PR #149](https://github.com/strexet/skill-tree/pull/149), [PR #150](https://github.com/strexet/skill-tree/pull/150) and [PR #152](https://github.com/strexet/skill-tree/pull/152)
- Compare three trusted queue exports offline before retiring a Director snapshot. Check queue lineage, task evidence and outcome identities, and list changed historic records for manual review. [PR #153](https://github.com/strexet/skill-tree/pull/153)

### Fixed

- Validate limb identity, planted contacts and playback views in 3D motion. [PR #146](https://github.com/strexet/skill-tree/pull/146)
- Count a closed or superseded run whose worktree was retired with a verified archive as finished, so the package update and locator recovery no longer wait for it. The run stays unmerged. A removed worktree cleanup drops the run from the runtime locator, and a bundle path through a symbolic link names the canonical path. [PR #151](https://github.com/strexet/skill-tree/pull/151)
- Show source workers the package sync and manifest refresh before submission. Return the original read-only query after a stale actor preparation, and run Director search with the complete supported Git environment. [PR #154](https://github.com/strexet/skill-tree/pull/154)

## 0.21.0 (2026-12-20)

### Added

- Open the [portable monitor](https://github.com/strexet/skill-tree/blob/v0.21.0/.skill-tree/monitor/delivery.md) to see active local Codex and Claude Code chats alongside registered workflow runs. Follow confirmed agent relationships on the animated work map or switch to a list. [PR #141](https://github.com/strexet/skill-tree/pull/141), [PR #142](https://github.com/strexet/skill-tree/pull/142) and [PR #143](https://github.com/strexet/skill-tree/pull/143)
- Explore events by Director, agent or task. Browse completed tasks and compare elapsed time and attributable token counts within a project. Missing usage stays unknown. [PR #132](https://github.com/strexet/skill-tree/pull/132) and [PR #135](https://github.com/strexet/skill-tree/pull/135)
- Develop 2D concepts from a brief, extend image edges, transfer a style and review consistency across a series. Resume from an accepted image after repeated visual failures. [PR #133](https://github.com/strexet/skill-tree/pull/133)
- Adjust an active Director's worker limit and process selected Pending tasks across intake batches. [PR #130](https://github.com/strexet/skill-tree/pull/130)

### Changed

- Reduce queue history copying and group Git checks during workspace verification. [PR #140](https://github.com/strexet/skill-tree/pull/140)
- Reuse unchanged monitor panels after a fresh read and pause fully clipped indicators. Visible animations retain the approved timing. The [cost study](https://github.com/strexet/skill-tree/blob/v0.21.0/.skill-tree/monitor/impact.md) records the remaining CPU cost of continuous motion. Refresh stays manual. [PR #137](https://github.com/strexet/skill-tree/pull/137), [PR #139](https://github.com/strexet/skill-tree/pull/139), [PR #144](https://github.com/strexet/skill-tree/pull/144) and [PR #145](https://github.com/strexet/skill-tree/pull/145)

### Fixed

- Protect cross-project prerequisites and target synchronization. Release stopped runs without consuming unfinished tasks. Bound Director package downloads and verify the source. [PR #130](https://github.com/strexet/skill-tree/pull/130)
- Recover interrupted worktree admission, validation and worker handoffs. Detect profile changes and stale review targets and explain recovery after a failed reserved fetch. [PR #131](https://github.com/strexet/skill-tree/pull/131), [PR #134](https://github.com/strexet/skill-tree/pull/134), [PR #136](https://github.com/strexet/skill-tree/pull/136) and [PR #138](https://github.com/strexet/skill-tree/pull/138)

## 0.20.0 (2026-12-18)

### Added

- Open the [local monitor](https://github.com/strexet/skill-tree/blob/v0.20.0/.skill-tree/monitor/desktop.md) to inspect one project or several. Follow concurrent sessions in a read-only desktop, resize panels and refresh a snapshot on demand. [PR #121](https://github.com/strexet/skill-tree/pull/121), [PR #122](https://github.com/strexet/skill-tree/pull/122), [PR #124](https://github.com/strexet/skill-tree/pull/124) and [PR #126](https://github.com/strexet/skill-tree/pull/126)
- Select registered Director runs to see pinned objectives, subprojects, waiting states and verified agent relationships. Provider labels use evidence for each session or agent. [PR #125](https://github.com/strexet/skill-tree/pull/125) and [PR #129](https://github.com/strexet/skill-tree/pull/129)
- Filter the queue by session, group tasks by batch or topic and copy IDs. Opening a task checks the current assignment before showing a worker with peers. [PR #129](https://github.com/strexet/skill-tree/pull/129)

### Changed

- Read clearer task and run references in agent messages and follow updated routing guidance. [PR #128](https://github.com/strexet/skill-tree/pull/128)

### Fixed

- Preserve validation requirements for monitor checks and recover withdrawn controllers without releasing unfinished work. [PR #123](https://github.com/strexet/skill-tree/pull/123) and [PR #127](https://github.com/strexet/skill-tree/pull/127)
- Publish a completed task removal and the release of its claim together so concurrent readers can still observe other sessions. [PR #129](https://github.com/strexet/skill-tree/pull/129)

## 0.19.0 (2026-12-17)

### Added

- Director Audit can investigate owner feedback against the delivered revision and acceptance criterion. It can use tests, logs and device observations to distinguish a product defect from a setup problem. Filing a Pending defect requires independent reproduction and explicit approval. [PR #114](https://github.com/strexet/skill-tree/pull/114), [PR #116](https://github.com/strexet/skill-tree/pull/116) and [PR #120](https://github.com/strexet/skill-tree/pull/120)
- Explore more offline scenarios in the [activity monitor](https://github.com/strexet/skill-tree/blob/v0.19.0/.skill-tree/examples/monitor/index.html) and navigate between assignments. The [baseline report](https://github.com/strexet/skill-tree/blob/v0.19.0/.skill-tree/examples/monitor/baseline.md) documents data coverage and performance measurements. [PR #115](https://github.com/strexet/skill-tree/pull/115) and [PR #117](https://github.com/strexet/skill-tree/pull/117)

### Fixed

- Keep task dependencies when processing Pending items and promoting them to Ready. [PR #118](https://github.com/strexet/skill-tree/pull/118)
- Revise Pending text and dependencies safely, keep the selected processing order across Director and Core, and retain clarification scope and explicit answers when resuming work. [PR #119](https://github.com/strexet/skill-tree/pull/119)
- Recover interrupted launches and pull request reviews, preserve validation evidence during handoffs, and check delivery and worktree ownership before cleanup. Director now gives clearer guidance on routing, updates and queue state. [PR #119](https://github.com/strexet/skill-tree/pull/119)

## 0.18.0 (2026-12-17)

### Added

- Open [the activity monitor example](https://github.com/strexet/skill-tree/blob/v0.18.0/.skill-tree/examples/monitor/index.html) in a browser to replay a fictional Director request, inspect its four assignments and follow tasks through the project queues. The example runs offline from the source checkout. [PR #112](https://github.com/strexet/skill-tree/pull/112)

### Changed

- New work branches use a category and a short description, such as `feature/saved-searches` or `bugfix/restore-login`. Automated starts derive a name from the task. If you supply a name or configure a hidden installation, choose a [supported category](https://github.com/strexet/skill-tree/blob/v0.18.0/.skill-tree/common/references/run-workspaces.md#name-a-new-branch). Tool prefixes such as `codex/` and identifiers such as ticket numbers are rejected for new branches. [PR #111](https://github.com/strexet/skill-tree/pull/111)

### Fixed

- When the current Git branch has no commits, repository identity checks, Director update reports and canary inspection now explain how to create the first commit and retry. Regression tests cover setup and retry with the same operation ID. [PR #113](https://github.com/strexet/skill-tree/pull/113)

## 0.17.3 (2026-12-16)

### Fixed

- Validate pull requests into different branches from one hidden project policy. Command templates use the reviewed base, head and target. Branch and path conditions select required checks, record skipped checks and bind exact command arguments to each receipt. [PR #109](https://github.com/strexet/skill-tree/pull/109)
- Switch a registered project to a hidden installation with a per-project branch prefix in Director. Preview shows both profile settings and the effective Git ignore rules. The same sealed operation supports activation, status, recovery and rollback. [PR #109](https://github.com/strexet/skill-tree/pull/109)
- Keep installer preview and installation output parseable as JSON. Setup advice goes to standard error. [PR #109](https://github.com/strexet/skill-tree/pull/109)
- Verify the original Director installation during upgrades of legacy workspaces. [PR #108](https://github.com/strexet/skill-tree/pull/108)
- Diagnose interrupted Git reads and recover workflow handoffs during queue changes, profile updates and branch reuse. [PR #110](https://github.com/strexet/skill-tree/pull/110)

## 0.17.2 (2026-12-16)

### Fixed

- Qualify a pull request from an ignored project installation. The local delivery policy and suite are pinned by SHA-256. Readiness still requires evidence for the reviewed head, base and changed files. Tracked projects keep their committed validation policy. [PR #107](https://github.com/strexet/skill-tree/pull/107)
- Use `--project --hidden-install work/` to choose a project branch prefix and omit the task trailer from new commits. The local task record retains the commit SHA. Existing commits and branches stay intact. [PR #107](https://github.com/strexet/skill-tree/pull/107)

### Changed

- Speed up Future manifest generation and test storage behavior under contention. [PR #106](https://github.com/strexet/skill-tree/pull/106)

## 0.17.1 (2026-12-16)

### Fixed

- Explain when an external commit requires fresh review checks and when Core can reuse verified results.
- Identify the prepared actor digest and attempt ID required to return a decision.
- Show where to pass selected Pending IDs when starting a Full Cycle.

[PR #105](https://github.com/strexet/skill-tree/pull/105) adds recovery instructions and regression tests for all three cases. Existing validation rules remain in force.

## 0.17.0 (2026-12-16)

### Added

- Choose an integration branch for a project or a single Full Cycle. Launch existing Ready tasks, carry the approved target and merge permission through Director assignments, and add tasks to an open independent cycle with a fresh review. [PR #102](https://github.com/strexet/skill-tree/pull/102)
- Trace owner decisions from intake to delivery. Preserve isolated worktrees during package updates, verify ownership through rollback, and reconcile older Director runs with complete assignment receipts. [PR #102](https://github.com/strexet/skill-tree/pull/102)
- Measure workflow usage and reuse verified context across task, handoff and review steps. [PR #98](https://github.com/strexet/skill-tree/pull/98) and [PR #103](https://github.com/strexet/skill-tree/pull/103)

### Fixed

- Verify cleanup evidence against the commit that accepted each task. [PR #99](https://github.com/strexet/skill-tree/pull/99)
- Verify the original Pending selection after processing and identify mismatched launch profiles before reservation. [PR #100](https://github.com/strexet/skill-tree/pull/100)
- Check the current publication snapshot before initializing a pull request. [PR #101](https://github.com/strexet/skill-tree/pull/101)

### Documentation

- Explain how to record critic agreement and retry the original attempt. [PR #104](https://github.com/strexet/skill-tree/pull/104)

## 0.16.6 (2026-12-15)

### Added

- Record project reference style and freeze the selected revision in the G1 reference packet. [PR #95](https://github.com/strexet/skill-tree/pull/95)
- Verify the agreed fixes, Git candidate, temporary signing inputs, and artifact SHA-256 for declared test-build checks. [PR #96](https://github.com/strexet/skill-tree/pull/96)
- Search the local 3D catalog and report coverage using pinned rights, dependency, and target-profile evidence. [PR #97](https://github.com/strexet/skill-tree/pull/97)

### Documentation

- Preserve the measured Web UX pilot results and the limits of the comparisons. [PR #93](https://github.com/strexet/skill-tree/pull/93)
- Add optional branching-story guidance with four story shapes and a worked two-route example. [PR #94](https://github.com/strexet/skill-tree/pull/94)

## 0.16.5 (2026-12-15)

### Added

- Measure workflow review latency and validation reuse across 16 studies. Retain the checked experiment reports, replay inputs, and regression controls.
- Add guarded object insertion and regression-aware review for 2D edits. Preserve protected pixels in strict edits.

### Fixed

- Require an explicitly nonblocking review finding and a verified successor owned by the exact reviewed task. Revalidate the successor before review readiness or completion. Reopen a changed blocker when the successor is lost.
- Release Pending dependents when the queue records the required Pending prerequisite as resolved.
- Fix workflow failures observed in the Zavod Implement All runs.

## 0.16.4 (2026-12-13)

### Fixed

- Name the changed key inputs when a local check attempt reports changed prepared inputs. A prepared attempt records HMAC digests of each key input under a per-attempt nonce and stores no input values. Drift and `run-check` diagnostics list the changed sources, recipe and runtime inputs, Git settings by configuration scope, Git environment and local launch fields. A legacy attempt or an attempt without an attributable change reports a status instead of names.
- Keep the runner report of a `cancelled-no-result` local check attempt at run cleanup when the report matches the cancellation receipt. A `cleanup-worktree` deferral for worktree content returns up to five `offending_paths` and `offending_path_count`.
- Name the recorded project root and the `manager.js --rebind` command when the installer finds an installation profile recorded for another checkout of the same repository.

## 0.16.3 (2026-12-12)

### Added

- Add `workflow-state.py rebind-initial-profile`. The command rebinds a run that is stuck at a pending initial profile and has no progress to the current verified canonical installation generation.
- Add `workflow-state.py repair-finished-run`. The command previews and applies the repair of a finished run that a later intake reopened. The command verifies the whole run event chain, restores only the phase and Pending IDs, and writes a repair receipt.

### Fixed

- Fail strict repository validation when `release-migrations.json` lacks a route for a `changelog.md` version from the pinned 0.13.0 floor up to the current release, or declares an unknown or current-version route.
- Check the base branch's committed installation profile against the canonical provider scope before `start` claims a task or creates a branch or worktree. The check covers local and remote bases and repeats before worktree creation.
- Record a run ID in a processing clarification hold only for an open run. A hold pointing to a finished or archived run resolves no run.
- Show the protected-state digest, planned write counts and evidence paths in the Director update preview and status. During a missing-profile window, the Director project menu and route return a read-only recovery prerequisite for the single proven update journal.
- Run Git in the release package, upgrade qualification and package update tests through a hermetic fixture that never reaches the real credential helper.

## 0.16.2 (2026-12-11)

### Fixed

- Let a Director installed at 0.16.0 or 0.16.1 update to the current release. The 0.16.1 package declared no migration route from 0.16.0, so the Director update rejected that version.

## 0.16.1 (2026-12-11)

### Fixed

- Allow Director update rollback after a recipient commits further work on the same branch. Rollback still requires the same checkout, owner binding and queue, a HEAD that descends from the recorded HEAD, unchanged installation-owned files and business data, and a queue that only gained Pending entries. Apply and resume keep exact equality.
- Block a Director update only on an applying or rolling-back journal whose recipients overlap the selection, from any Director location. Settled and preparing journals never block, and an unreadable journal blocks until inspected.
- Keep the verified default original queue when a supplied original is rejected, show the rejection with the reason in the preview summary, and retry failure reports with an explicit original, then the verified default, then a verified prepared binding.
- Pass a valueless boolean Git credential key to the release transport as true, skip a valueless string key and keep an explicit empty value.
- Keep finished and cancelled runs unchanged when new Pending work is captured or processed.
- State the network, offline, checksum and rollback boundaries of the Director update in the installation guide.

## 0.16.0 (2026-12-11)

### Added

- Update the Director and selected registered Core installations from a verified release on the official main branch. Preview builds the package from main and compares a supplied archive with an independent build before running package code. A standalone Python bootstrap serves Directors that predate the command.
- Record each recipient's identities, versions and planned writes in a recoverable journal. Repeating an approved operation finishes a proven interrupted transaction, and rollback restores the original profiles while keeping tasks captured after installation.
- Keep update failures in a local outbox and deliver each failure once to the verified original Pending queue with a separate-session repair prompt.

### Fixed

- Treat the update's own native setup receipt as part of the operation rather than an owner change.
- Preserve the previous generation for a recipient that already has the requested version.
- Give distinct native failures during one update stage separate report identities, and recover failures saved before the Director summary.
- Resume an interrupted native rollback only from the exact owned journal.
- Reject an internal original-queue binding from a public caller and hold the update while a standalone task is implementing.

## 0.15.0 (2026-12-11)

### Added

- Return compact Core, Director and PR status with a verified pointer to the full output. Compare complete model usage for matching accepted operations across coordinator and worker contexts.
- Preview a Pending plan and its application holds before review. Record separate clocks for first feedback, accepted implementation and a confirmed provider merge.
- Select early PR checks by acceptance assertion and changed files. Group generated copies only when Git proves identical changes on both sides. Preserve mandatory final validation and record the provider's target guarantee.
- Archive selected run events reversibly. Verify the original event, run and content on reads. Bind new error reports to the observed producer and recorder.

### Fixed

- Bound queue transactions to observed inputs and move remote worktree preparation outside the shared writer lock. Recover a reserved workspace through the original operation.
- Retain the original plan, verification and provider effect across interrupted operations. Reconcile prepared pull requests against the exact branches and provider state.
- Preserve owner files during Director setup and repeated workspace or Playwright profile changes. Qualify managed assignments through the original installation.
- Invalidate check results when runtime helpers or effective Git settings change. Isolate Git fixtures from host signing and preserve the directed task graph and final release instruction.
- Restore ordinary publication targets and read-only recovery, retain ignored cleanup evidence atomically, and verify nested general workspaces against the original Git registration.
- Restore explicit locator recovery for moved Director checkouts. Validate the recorded GDD fixture sources and exercise real Git registration, upstream configuration and offline installer inputs in the release tests.
- Report a failed Python test module as soon as its worker finishes while retaining the complete final summary.
- Allow an unrelated queue update during worktree profile installation, and recheck peer ownership before acknowledging the installation.
- Recover the first PR after confirmed fast-forward pushes to an unpublished branch using the recorded requests and current provider evidence.
- Restore the installed PR review plugin’s owned publication lookup and phase checks.

## 0.14.1 (2026-12-10)

### Fixed

- Discover Director capability inputs by exact path spelling. Preserve tracked inputs in initialized submodules and honor explicitly selected project flavors.
- Allow concurrent managed Implement All runs to take eligible remaining tasks and finish after verified merges on the same target.
- Carry verified plugin generations into linked worktrees and preserve active review hooks across check changes.

## 0.14.0 (2026-12-10)

### Added

- Register the 2D workflow with scoped art sessions. 2D work keeps and reopens the exact revision sources, and resolves the visual canon from scoped decisions.

### Changed

- New Skill Tree branches use provider-neutral names.
- Full Cycle guides callers through PR review and final validation. The PR branch is synchronized with the target before every review round.
- Canonical navigation is coordinated with local PR target synchronization.

### Fixed

- Worktree cleanup accepts check runner results that the canonical checkout retains with the recorded SHA-256. Delivered worktrees no longer stay deferred when the project neither commits nor ignores the run history.
- Worktree cleanup completes after a verified merge when the project ignores the evidence path, such as `.skill-tree/`. Cleanup verifies and retains ignored evidence in the canonical checkout before the worktree checks. When other ignored content keeps in-place cleanup deferred, an acknowledged external removal reports the retained evidence. For runs completed before the fix, the acknowledgement records ignored evidence available only as a recorded SHA-256 digest ([#36](https://github.com/strexet/skill-tree/issues/36)).
- Full Cycle worktrees that replaced the tracked installation profile with the run's admitted profile can publish, pass final validation and be cleaned up after merge. Post-merge cleanup of the owned Skill Tree runtime completes.
- Orchestration snapshots pin the installation profile of the frame's run worktree, so `orchestration-next` with a selected run no longer reports a changed profile.
- A local check that reaches the runner deadline keeps the output and deadline diagnostic. `run-check` reports the expiry and guides only to recovery steps that Core accepts.
- Inherited Git settings are validated before Full Cycle reserves workspaces. Short queue writer contention is recovered, metadata lock errors are classified, and PR publication lock contention is handled with final receipt paths verified.
- Native checks use a stable PATH. GitHub merge failures report diagnostics. Installed Full Cycle and Node runner checks work again.

## 0.13.0 (2026-12-03)

### Added

- ArtWorkshop can submit an approved 3D model reference through Meshy or Tripo, resume the recorded provider task, preserve the original GLB and import an editable Blender draft.
- Capture supported workflow errors in Pending with reproduction evidence. Retries reuse the original occurrence and preserve existing queue state.

### Changed

- New workflow deliveries integrate through a reviewed pull request. Verified historical local delivery receipts remain available for recovery.

### Fixed

- Interrupted browser checks and final validation attempts support guarded cancellation and a fresh attempt. Recovery preserves the original evidence and requires recording final results that are already available.
- PR creation confirmation associates the publication with the exact provider PR. Confirmations containing only a number and URL require verified observation before review fixes proceed.
- Fresh linked worktrees can use a verified tracked installation. Protected target synchronization refreshes verified Git index entries, and GitHub delivery recognizes verified OpenSSH aliases.

## 0.12.0 (2026-11-30)

### Added

- Transfer selected Backlog entries to Pending in one queue update. The transfer preserves task context, priority, dependencies and provenance and returns the original result on retry.
- Reconcile delivered Backlog entries using a verified terminal outcome or committed release acceptance evidence tied to the exact finding.

### Fixed

- Reject transfer replay when the original Backlog entry is active again. Keep Backlog history out of Pending dependency decisions and read accepted evidence from the recorded Git commit.

## 0.11.0 (2026-11-30)

### Added

- What's Next shows the current workflow and orders Future tasks by priority and required dependencies.
- The README explains installation, project profiles, specializations and owner decisions during Full Cycle.

### Fixed

- Full Cycle requires passing final validation for the exact reviewed pull request and current target before merge preparation. Resumed publications retain the registered run requirement and preserve existing provider gates.
- What's Next keeps an owned resource inventory for installed helper verification and exposes zero callable plugin boundaries.
- History retention protects reviewed merge receipts needed for deferred delivery cleanup.
- Strict source validation skips machine-local run stories while preserving checks for authored content.

## 0.10.1 (2026-11-27)

### Fixed

- Successive pull requests from long-lived branches use separate publication records and operation receipts. Exact PR retries preserve the original cycle, and a new cycle preserves earlier merged records.
- A read-only recovery preview checks mixed publication receipts against the archived merge and the newer pull request creation evidence.

### Documentation

- The review-timing pilot records a five-task replay, check costs and safety stops. The report supports retaining the current review gates.

## 0.10.0 (2026-11-27)

### Added

- Full Cycle can run independent tasks in isolated worktrees and incorporate checked worker results through the coordinator.
- The owned `run-check` command executes and reconciles supported focused static and unit checks, including completed-contract revalidation.
- A guarded handoff prepares verification inputs for continued work on an existing PR.
- The proposed early-review decision matrix documents risk triggers and deferral evidence for a future pilot under the current review gates.

### Changed

- Task workers receive exact focused check commands. Declared full suites run on the reviewed final PR candidate, with focused regressions during fixes.
- Shared policy invariants bind task contracts, acceptance checks and review evidence.

### Fixed

- A stopped Web run can re-admit an approved Playwright change while preserving independent stops.
- Unittest evidence accepts a coherent passing completion followed by metrics and rejects conflicting, skipped or incomplete reports.
- Wave recovery binds the captured Git head and retains exact worktree and resource ownership.

## 0.9.0 (2026-11-26)

### Added

- Implement All can finish an accepted subset, retain the remaining tasks in Ready, and optionally deliver the reviewed result to the target branch.
- Compact Pending and Ready previews show the exact queue, order and dependency edges. Validation and completion previews expose lane requirements and flag invalid draft prose before a commit.
- Director can recommend a project route from a free-form request and preview an owner-approved profile refresh for a selected checkout.
- A local validation runner can retain a result for reconciliation after interruption. Recovery verifies the original process identity, result and evidence.

### Changed

- Shared workflow resources reduce duplication in owned installations. Maintenance can use compact source checkouts with verified source identity.
- Director Full Cycle processes the primary part of a partitioned intake and retains deferred work in Pending.

### Fixed

- Setup and recovery receipts identify interrupted operations. Stopped linked runs can re-admit after verified compatible profile drift.
- PR review reports the exact workflow-file merge denial when the reviewed base moves.
- Missing Director receipts preserve the partitioned intake boundary, and portable run restoration preserves the identity of recovered check receipts.

## 0.8.0 (2026-11-26)

### Added

- Director runs Implement All through the full initial Ready snapshot. Compatible dispatches run in waves, with priority and prerequisite ordering preserved across waves.
- Director batch intake and scoped processing retain Pending dependencies, priorities and topics. Core resolves prerequisite edges through task promotion and completion.
- Validation impact previews show affected completed contracts, check inputs and runtime resources before dispatch. Compatible static and unit checks can be grouped at a verified boundary.
- An existing open PR can resume review from a verified linked checkout while retaining the publication identity and review requirements.

### Changed

- Compatible Director workers can run under one supervision plan. The controller retains child progress across concurrent heartbeats and reconciles current results before integration.
- Bare Implement All starts execution. The compatible Ready preview remains available as an explicit read-only operation.
- New Web runs use sibling checkouts outside Git administrative storage. A reserved checkout can prepare the existing owned profile while a separate run executes.
- Game design fixture coverage includes Mechanics catalog exchange and dependency lookup, Balance sweeps and cohort analysis, and a Director handoff for accepted design rules.

### Fixed

- Worktree recovery preserves native ownership across verified moves and can reconcile separately confirmed external removal.
- Local integration preserves checked-out Git state and reports exact policy and installation prerequisites. Confirmed PR synchronization can restore a compatible owned profile under the recorded grant.
- Web source checks traverse a removed pnpm workspace package even when stale generated membership remains. Installed CommonJS helpers keep the correct module scope in ESM projects.
- Director detects moved coordinator roots before child setup and excludes owned machine-local storage from staging. The optional Claude Code guard protects the canonical checkout from writes covered by a managed run.

## 0.7.2 (2026-11-24)

### Changed

- Substantial Skill Tree workflows start with a brief progress message that names the scope, expected result and any known approval boundary before the first task-specific tool call.

### Fixed

- PR closeout verifies and synchronizes the exact local target after confirmed integration by merge, squash or rebase. Unsafe local updates leave a retryable blocker and keep the delivery open.

## 0.7.1 (2026-11-24)

### Fixed

- Dedicated Director workspaces use `.skill-tree/.director`. The installer migrates verified legacy workspaces and preserves project queues, Git identities and linked worktree changes.
- Shared project requests select Director by default. Status and audit keep the selected scope, and queue effects follow the selected Director assignment. The owner can explicitly select direct Core routing.
- Workspace audit describes registered subprojects and requests an independent documentation check from each available authorized subproject. Director reports results and coverage gaps. Existing run audits retain exact selectors.
- Project status includes queue tasks. Director diagnoses one selected check using the retained evidence and identifies scoped maintenance work for an installed workflow failure.

## 0.7.0 (2026-11-23)

### Added

- The default installer creates a dedicated Director workspace. Guided setup previews the selected clients and registers existing or new projects with verified profiles and separate maintenance branches. Scoped client removal preserves the other installed clients and workspace state.
- Director searches committed text within the areas and revisions pinned by a plan assignment. Results include the Git commit, path, line, content hash and matching excerpt.
- Force Process researches complex Pending requests and specifies the first runnable work. Read-only Preview and Verify commands check the proposed and recorded queue effects against the exact selection.

### Changed

- Web guidance covers component selection at first use and checks the changed journey in the running browser, including focus, keyboard access, visible outcomes, contrast and narrow viewports.
- New local development follows an exact Pending selection through Process Pending and Work Through Next. Existing Ready tasks and retained runs keep their selected implementation or resume path.

### Fixed

- Director verifies linked-worktree ownership during recovery, pins diagnostic repairs to the executed recipe and integrates approved changes only into the registered project branch. PR checks verify fork and branch identity.
- Completed dependencies preserve their acceptance order and recover retained acceptance contracts before a dependent task starts.

## 0.6.0 (2026-11-20)

### Added

- Game Design, Mechanics and Balance are independently callable operations. Design records and Director handoffs retain the selected sources, decisions and review evidence.
- Five focused 3D operations cover references, Blender, texturing, motion and Unity alongside the 3D coordinator. The guides describe staged acceptance, the creature catalog and review evidence for animation contact and held blends.
- Full Cycle delivers an explicitly selected task or group from intake through implementation and a reviewed PR merged into `develop`.

### Changed

- Implement Next commits accepted task changes. Implement All commits each accepted task and locally integrates the reviewed snapshot. Work Through Next leaves a reviewed branch for an explicitly requested merge.
- Director documentation covers design, narrative and production handoffs, source-impact inspection and selected branch reports. Feature folder guidance describes how the responsible area owns code and local documentation.

### Fixed

- Future writers report missing referenced files, active state and expected history before replacing task metadata. Owned refresh can restore a missing generated AGENTS instruction block.

## 0.5.0 (2026-11-16)

### Added

- The Director flavor coordinates registered project folders and repositories from Codex. Nine Director operations cover planning, child dispatch, owner decisions, evidence review, run diagnostics and controlled installation.
- Narrative workflows support story drafts, continuity and gameplay review, author-approved canon snapshots and source-backed handoffs into Director plans.
- Tasks support topics and intake batches. Grouped selection and guarded migration preserve task identities and queue history.
- Built-in direct replacement and network polling policies apply by default. Reviewed API contract locks pin a baseline and verify affected contracts before PR readiness.

### Changed

- Completed dependencies require matching current validation and reviewed source coverage before dependent work proceeds.
- New run events carry UTC recording times, and Core replay accepts legacy events. Director Audit reports missing event sequences, unresolved checks and repeated failures.

## 0.4.0 (2026-11-09)

### Added

- `skill-tree-plugins` manages project-scoped external skills from the catalog, URLs and local sources. Configuration previews show the exact installation, update, binding or removal before confirmation.
- Workflows support ordered plugin bindings before, during and after operations. Repeated occurrences retain independent parameters and instructions. Optional integrations cover a Ponytail review pass and post-Processing editorial and interview passes.
- `skill-tree-clarify-tasks` supports resumable interviews, guarded revisions and current confirmation for individual tasks and groups. Auto delegates bounded decisions to agents and records the rationale. Manual sends decision questions to the owner.
- Owned profiles expose the built-in `static-inspection` recipe. Explicit declarations take precedence.

### Changed

- The installer defaults to core skills and offers optional plugin setup in interactive sessions. The catalog groups candidates by workflow integration point and records the evidence and prerequisites for each candidate.
- Local delivery binds the reviewed source and target refs to a verified merge receipt. PR merge consent names the target, and changes to the review scope require current evidence. Legacy consent without a recorded target requires fresh owner authorization.

### Fixed

- Plugin imports resolve Markdown reference links and balanced paths and ignore apparent links inside fenced examples and HTML comments.
- Core refresh and rollback preserve binary plugin resources. Relocation preserves the retained package generation, and plugin transactions protect unrelated staging and backup files.
- Interrupted stale validation attempts can be reconciled after verifying that the original bound local process group has ended. Earlier checks and task history remain available.
