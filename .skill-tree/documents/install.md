# Installation

Local installation requires Node.js 18 or later. Workflow helpers require Python 3.9 or later and the standard library. Run the launcher in the workspace or pass `--target <workspace>`. The default installation creates a ready Director under `.skill-tree/.director/` with an independent Git repository, Core queue and installation receipt. The selected host discovers a single `skill-tree-director` entry in the workspace. Invoke `skill-tree-director` to select an existing project, create a project, or continue later.

A dedicated Director upgrade recognizes registered workspaces created under `.skill-tree-director/`. Preview the installer against the original workspace with `--dry-run`, then apply the same Director installation to move the owned storage. Follow any reported prerequisite for a conflicting destination or unfinished operation. The migration preserves the recorded product and Director queue identities.

```sh
node .skill-tree/bin/install.js --list
node .skill-tree/bin/install.js --target <project-root> --only codex --flavor unity --copy --dry-run
node .skill-tree/bin/install.js --target <project-root> --only codex --flavor unity --copy
node .skill-tree/bin/install.js --target <project-root> --only codex --verify
```

Individual project installation accepts an explicit `--flavor general|web|unity|director`. `--verify` without a flavor verifies the recorded direct profile. A target without a direct profile verifies the Director workspace when one is installed there; otherwise the installer names the missing profile. Repeat installation retains the receipt flavor; explicit switches regenerate all owned packages in the scope. `--skills` selects logical operations. `--all` selects non-soft provider-matrix entries; soft providers require explicit selection. Generic provider target denotes the covered root and explicit discovery destination. Global, symlink and uncomposed upstream specialization fail before writes.

Choose a client with `--only <provider-id>`. Repeat the flag to select multiple clients. `--list` shows canonical IDs and supported aliases. Standalone GitHub Copilot (`copilot`) and Cursor Agent (`cursor-agent`, or the `agent` executable link) participate in automatic detection. Use `--only dsh` for DeepSeek Harness. The aliases `deepseek` and `deepseek-harness` select the same client, recorded as `dsh` in the receipt. DeepSeek models in Codex, Claude Code and OpenCode use the installation selection of the client that runs the model. [Client compatibility](agent-compatibility.md)

OpenCode reads project-wide instructions from root `AGENTS.md` when `--with-init` is selected. An upgrade migrates a previously managed block from `.opencode/AGENTS.md` and retains surrounding project instructions. OpenCode and Codex can share the managed root block and the installed skill folders.

Install a dedicated coordinator with `node .skill-tree/bin/install.js --target <workspace> --only codex`. A project can share the workspace folder or use a separate folder. Child projects retain the flavor appropriate for each registered area. The [Director workflow](director-workflow.md) describes scope registration and verification.

Dry-run reports facts, gaps, exact changed destinations and ownership conflicts without writes. Matching installations are verified no-ops. `--force` cannot adopt unowned content or discard local modifications. A stopped cleanup/handoff checkpoint precedes replacement during a controller. Optional `--with-init` inserts a receipt-owned bridge while preserving surrounding instructions. Scoped `--uninstall` removes only matching owned packages; `--with-init` removes the bridge when no packages remain.

### Hidden project installation

For a product repository, ignore the local tooling directories before installation. The following entries cover Codex and Claude Code.

```gitignore
/.skill-tree/
/.claude/skills/skill-tree-*/
/.agents/skills/skill-tree-*/
```

For a registered project, use the Director [release update](#update-from-a-verified-main-release). The `update-preview` request accepts a branch prefix for each selected project that needs a hidden installation. For example, `{"projects":["example"],"hidden_install":{"example":"maintenance/"}}` switches the registered project during the sealed update. A missing entry preserves the current setting. Configure the ignore rules in the project `.gitignore` or the local `.git/info/exclude` before preview. Check the old and new profile settings and the effective rule for every destination. Apply and roll back through the same Director operation.

For a standalone installation or an owned standalone upgrade, choose a neutral default change category from the [branch naming rule](../common/references/run-workspaces.md#name-a-new-branch) and run the release installer from the release directory. Select only the required providers.

```sh
node .skill-tree/bin/install.js --project --target "$project" --flavor general --only codex --only claude-code --hidden-install maintenance/ --dry-run
node .skill-tree/bin/install.js --project --target "$project" --flavor general --only codex --only claude-code --hidden-install maintenance/
node "$project/.skill-tree/installation/manager.js" --verify
```

The installer records `hidden_install.branch_prefix` in the local profile. Updates, profile refresh and linked worktree setup preserve the selection. Hidden installation requires ignored, untracked tooling directories and refuses instruction bridges. Resolve tracked files or existing bridge ownership separately before installation. The installer leaves existing branches and commits intact. The [workspace contract](../common/references/run-workspaces.md) describes the branch and commit rules. Configure the [ignored local delivery policy and suite](../common/references/pr-review-cycle.md#hidden-project-validation) before PR qualification.

### Local maintenance

The installation receipt and concrete profile reside at `.skill-tree/installation/profile.json`. The `source_version` field identifies the source release; `config/flavors.json` owns the bundled release version and matches root `package.json`. Composed project profiles expose the same version. The local manager resolves the target from the bundle location, independent of caller working directory and source checkout.

```sh
node .skill-tree/installation/manager.js --verify
node .skill-tree/installation/manager.js --refresh-profile --dry-run
node .skill-tree/installation/manager.js --refresh-profile
node .skill-tree/installation/manager.js --recover
node .skill-tree/installation/manager.js --rollback
node .skill-tree/installation/manager.js --rebind
```

Refresh is static, offline and explicit. Relevant input/inventory changes require refresh; unsupported compatibility requires a scoped bundle/source update. Queue/checkpoint identities and acceptance obligations survive refresh. Rollback restores one retained package/receipt generation for the current project root; project dependencies remain unchanged and freshness still requires verification. Pending core or plugin journals block verification and rollback until explicit recovery. Failed/interrupted replacement retains recoverable staging/journal evidence. Lock removal requires verified owner PID/host; stale locks are never removed automatically.

The local manager accepts exactly one operation. `--dry-run` applies to `--refresh-profile` and `--regenerate-agents`. Unsupported combinations reject before writes. A relocated owned installation uses explicit `--rebind` after review. Rebinding verifies existing package/bundle bytes, composition and current inputs before changing the receipt root. The retained package generation remains available at the rebound root. Unknown ownership, local edits and pending installation transactions remain blockers. Rebinding never launches a workflow helper.

A clean clone can omit the ignored `.claude/settings.local.json` file. Explicit `--rebind` can restore the missing file when the relocated receipt proves full ownership of the file, hooks and session group and the installed reader digest matches. Existing settings remain untouched. Ordinary verification never creates settings. Review local customizations separately. A run worktree still uses `prepare-worktree-profile`.

A new run worktree from a tracked profile can also lack that ignored file. Initial admission through `prepare-worktree-profile` accepts the absent file only under the same ownership and reader digest proof. Admission verifies the reconstructed hook without writing settings, and the admitted worktree profile owns no compact hook. Existing, edited or unsafe settings stop admission before any write, and the same run can retry after correction.

### Regenerate a missing AGENTS.md

Use the owned manager after the root `AGENTS.md` disappears or after the repository owner removes the file intentionally. The receipt must register the root file as a Codex bridge. The preview checks the installed bundle, package hashes, current profile, and stopped handoff boundary. A clean preview lists `AGENTS.md` as the only change.

```sh
node .skill-tree/installation/manager.js --regenerate-agents --dry-run
node .skill-tree/installation/manager.js --regenerate-agents
node .skill-tree/installation/manager.js --verify
```

The recovered file contains the registered Skill Tree instructions and development policies from the installed generation. Recover earlier repository-specific instructions from a trusted copy when needed. An existing file, a symlink, another ownership conflict, or an unfinished installation transaction blocks regeneration. Regeneration preserves the queue, checkpoints, history, profile, selected skill packages, retained installation backups and other project files.

For a clean clone with a retained schema-3 queue, explicit `workflow-state.py recover-locator <project> --input <recovery.json>` restores the machine-local locator. The request contains the exact `queue_id` and a `worktrees` object covering every unfinished run. Completed delivery mappings can be omitted; historical checkpoints and terminal outcomes remain unchanged. A linked controller worktree retains the canonical queue owner.

## Deliver and verify an installation

Complete an installation with a scoped commit in the owning repository. The installer activates the owned packages. The receiving repository supplies the branch, worktree and tracking policy for delivery. A registered Director installation and each selected product checkout have separate ownership and verification results.

1. **Identify the source and receiving checkout.** Record the release version and immutable source revision. In the receiving repository, identify the checked-out branch, the intended delivery branch, the canonical queue and the installed profile. Inspect Git status and linked worktrees, including retained controllers that use the installation. For a registered project, confirm the Director route and queue identity. Preserve unrelated staged, unstaged and untracked content. A conflicting checkout, active controller or unresolved operation requires the applicable stopped handoff or owned recovery before activation.
2. **Capture a baseline and preview.** Record the existing task IDs and states, history, settings, plugin bindings, scoped product files and any product version or toolchain pins. Include the paths or hashes required to compare affected worktrees and registered project bindings. Preview the exact target, flavor and providers from the selected release. A full installation includes every operation for the selected flavor and provider scope. Review the changed destinations before applying the same selection. Repair an ownership or input conflict before retrying.
3. **Verify every receiving repository.** Run the owned manager's `--verify` and check the recorded source version, providers and complete operation set. Compare the baseline against the resulting queues, settings, plugin bindings, product files, branch refs and registered worktrees. A changed profile can record a stopped checkpoint that requires re-admission. Preserve the checkpoint and use the owning worktree contract for any separately authorized re-admission. Check launch prerequisites on the receiving branch. Claim run admission or product behavior only after the corresponding check executes. [Linked worktrees](../common/references/run-workspaces.md)
4. **Commit the verified result.** Stage only the intended deliverables, compare the staged paths with the reviewed installation scope, and check the resulting commit and branch. Use an isolated checkout when unrelated changes are staged. Reuse an existing delivery commit after verifying that the commit contains the exact installation. Include receipt-owned packages, bundle files and managed instruction changes according to the receiving repository's tracking policy. Before installing into a repository that intentionally ignores the packages, establish the approved versioned installation record. The record identifies the release, source revision, selected scope and verification result. Keep credentials, machine-local locators, backups and transaction journals outside the commit. If the branch or approved record is unavailable, report the exact delivery blocker. Keep push and merge under the repository's existing authorization.
5. **Reconcile obsolete work.** Inspect the controller, Git registration, source branch, delivered commit and required evidence before cleanup. Use the owned cleanup command for registered worktrees and preview retention before pruning history. Preserve active claims, dirty checkouts, unique commits and artifacts still required by retained receipts. A missing checkout alone supplies no removal evidence. Distinguish removal of a Git registration from removal of local files. Record any held cleanup with the exact prerequisite. [Worktree cleanup](../common/references/run-workspaces.md#post-merge-worktree-cleanup), [history retention](../common/references/history-retention.md)

Report the receiving repository and branch, exact release and delivery commit, verification results and remaining blockers. [Skill Tree source release delivery](build-and-release.md#deliver-the-release-to-develop) defines the branch policy for the Skill Tree source repository.

## Missing referenced files

Report the missing path, the operation that stopped and the applicable recovery in the command result and owner handoff. Installation verification covers owned installation resources. Use the read-only documentation validator to inspect referenced workflow files before refreshing navigation.

| Reference | Detection and recovery |
| --- | --- |
| Authored document or composition input | The manifest validator or composer identifies the missing file. Restore the matching authored version from a trusted revision or backup. |
| Representative generated package or navigation manifest | The sync check or manifest validator identifies the missing output. Regenerate packages from verified authored sources with the sync command. Regenerate navigation with `workflow-state.py manifest <project-root> --apply` after Future integrity passes. |
| Future queue, checkpoint or expected outcome ledger | The guarded workflow writer stops before replacement. Restore the matching authoritative files before refreshing. |
| Installed package, maintenance bundle or registered instruction file | The installer identifies the conflicting owned path. Restore matching bytes from a verified generation and run the owned manager with `--verify`. Use `--regenerate-agents --dry-run` for a missing registered root Codex bridge. |
| Installation receipt with a surviving core bundle | Restore the matching `.skill-tree/installation/profile.json` before verification. Fresh installation refuses the surviving bundle without ownership evidence. |
| Machine-local run locator or selected worktree | Use the exact queue and run identity with `recover-locator` or `recover-workspace` after inspecting the original workspace and preserved changes. |
| Required validation evidence | The history view marks missing evidence unavailable. A current acceptance check requires restored matching evidence or another authorized execution. Historical verdicts remain recorded. |

Optional history locations without retained references can be absent. An interrupted, hash-bound installation uses the owned manager with `--recover`. Restore verified original data for missing authoritative workflow files.

Source-role recipes in `.skill-tree/config/repository.json` feed installed composition with stable recipe IDs and declaration fingerprints. Target recipes reside in `.skill-tree/validation-recipes.json`. Duplicate IDs across package scripts or declarations reject composition.

The installed receipt and concrete project profile expose the built-in `static-inspection` recipe when the project leaves the ID undeclared. The built-in recipe uses the static lane with explicit source and artifact assertions, an empty input-path list and no command vector. An explicit recipe with the same ID takes precedence. Older owned profiles verify against the installed bundle, and the workflow helper resolves the same fallback. An update from current source adds the discovery entry.

Documentation setup remains separate: invoke `skill-tree-repo-documentation`. After queue creation, invoke the installed helper `scripts/workflow-state.py capture-foundation <project-root>` and report the captured/reused Pending ID. Missing foundational tests produce one highest-open-plus-one setup task through normal intake, research and selection. Installation never runs workflow helpers, installs project dependencies or executes product code.

Non-JavaScript projects and unsupported executable configuration use `.skill-tree/validation-recipes.json`: schema 1 contains `recipes` keyed by stable recipe ID, each with a lane, argument-vector command and relevant repository-relative `input_paths`. Use existing pinned tools and environment-variable references instead of inline credentials. Explicit recipes supplement declared package scripts without overriding recipe IDs. Required unknown versions or incompatible formats stop with a concrete error; missing tests alone do not prevent installation.

Resolved package capabilities use supported npm lockfile 2/3 or Unity package-lock evidence. Exact declarations remain declared facts rather than resolved versions. Unresolved optional Web specialization is reported as a capability gap and omitted from generated instructions; required UTF flags need a supported resolved version before composition. Other package-manager lockfiles remain fingerprinted static inputs and can use explicit owner-declared recipes without guessed version-specific APIs. Recipe lanes use the versioned capability registry; task parameters become concrete argument-vector values at check preparation.

Provider references protect shared discovery destinations such as `.agents/skills`. Removing one provider retains a package or bridge still referenced by another provider. Verification includes deterministic recomposition from the owned bundle, resolved facts, package identities and complete inventories. Installer output reports profile/environment identities, input fingerprints, package identities/provider references and validation policy.

## Built-in development policies

Direct replacement keeps one active path by prompting implementation and review to trace entry points, migrate consumers and retire superseded behavior. The network polling policy helps choose lifecycle requests or suitable subscriptions and checks the lifecycle of justified recurring refreshes.

Fresh installations and ordinary upgrades enable both policies for projects without explicit settings. Manage each switch independently through `skill-tree-plugins`. Explicit settings survive refresh, reinstall, upgrade and flavor changes. The owned installer projects current settings into implementation and review instructions and any installed instruction bridge.

## Installed plugin inventory

The source installer and installed manager expose offline installed-plugin views without flavor/provider selection, Future initialization, source acquisition or plugin dispatch. Human output groups the current occurrences by plugin or integration point; JSON includes the full installed and point projections.

```sh
node .skill-tree/bin/install.js --list-plugins --target . --json
node .skill-tree/bin/install.js --list-plugins --target . --group-by point
node .skill-tree/installation/manager.js --list-plugins --json
node .skill-tree/installation/manager.js --list-plugins --group-by plugin
```

The inventory retains source/revision/content identities, owned destinations, dependencies, recorded adapter/capability state and every ordered occurrence. Global and per-point positions use one-based numbering. Repeated package references retain separate IDs, conditions, enabled states, reference-level parameters and extra instructions. Enabled configuration supplies no successful invocation evidence.

Readable resource drift remains visible with diagnostics. Opaque or foreign ownership remains unavailable without recovery or adoption. Exit codes are zero for a healthy view, one for readable drift and two for unavailable state or invalid arguments. The list route rejects installation-option mixtures; JSON and grouping options require the list route.

Frozen HC requirements remain separate from current defaults. The view records chain state and verified, foreign or uncertain installation association without claiming readiness. Removal preserves frozen state and can expose missing requirements. The installed `skill-tree-plugins` operation previews and applies exact-ID changes through the [shared management backend](plugin-management-contract.md#installed-inventory-and-exact-id-management).

## Optional external plugins

A complete core installation includes `skill-tree-plugins` and adds zero external plugins by default. A terminal offers to continue without new plugins or configure plugins after every selected core destination verifies. Use `--configure-plugins` to enter setup directly.

```sh
node .skill-tree/bin/install.js --target <project-root> --only codex --flavor general --configure-plugins
node .skill-tree/bin/install.js --target <project-root> --only codex --plugins <proposal.json> --confirm-plugins <proposal-digest> --non-interactive
```

Setup groups known candidates by workflow point and accepts direct source URLs, local files or directories, and typed source descriptors. The `request` option accepts the same manager request as inline JSON or `@file`. For an ordered chain, supply the complete array of binding occurrences. Each occurrence carries a separate ID, plugin, location, parameters, enabled state, optional condition and extra instructions. Repeating a package in one location uses a distinct ID for each occurrence.

An eligible recommendation appears only when the catalog has qualifying evidence for the selected flavor and host. The current recommendation sets are empty. Individual known or custom sources remain selectable. The terminal asks before resolving a remote source and shows the exact proposal before asking whether to activate the proposal. `--yes` only suppresses prompts. A structured request requires a matching proposal digest. Save the `proposal` object from a manager preview as the proposal file.

The structured result separates core provider rows from `plugin_stage`. Skipping or cancelling keeps verified core and existing plugin state. A provider failure blocks the plugin stage. An interrupted plugin transaction requires explicit owned recovery. `--dry-run` with a supplied proposal compares the proposal with the offline plan and skips activation. Installation never invokes a selected plugin or starts a parked run. See the [installation contract](plugin-installation-contract.md) for consent and recovery details.

### Remove an installed plugin by ID

Run `skill-tree-plugins` and select the exact plugin ID from the installed inventory. The uninstall preview lists every binding occurrence, the affected package resources and the frozen run requirements. Confirm the exact preview to apply the removal. Use an exact binding ID with `unbind` when only one occurrence should be removed.

For a Codex installation, the equivalent typed preview command from the project root is:

```sh
printf '%s\n' '{"action":"prepare","request":{"action":"uninstall","request_id":"remove-example-plugin","plugin_id":"example-plugin"}}' |
  node .agents/skills/skill-tree-plugins/scripts/plugin-manager.js --project-root . --input -
```

Pass the returned `proposal` and `confirmation` containing the reviewed `proposal_digest` to the manager with `action: "apply"`. The installed registry is `.skill-tree/installation/plugins.json`. The owned manager applies the confirmed change and preserves frozen run requirements for explicit reconciliation.

## Update from a verified main release

Open the Director workspace menu and choose `package-update`. For the standard online update, run the returned Setup entry with `update-preview` and `{"projects":["example"]}`. Director resolves and builds the package from the published main branch, even when the original checkout is unavailable. A release is identified by the official repository `https://github.com/strexet/skill-tree.git`, the full commit on `refs/heads/main`, the installation archive SHA-256 and the bootstrap SHA-256. The GitHub release publishes the archive, the standard-library Python bootstrap and `SHA256SUMS` with the archive and bootstrap digests. Take the approved checksums from the published `SHA256SUMS` and keep the approved archive SHA-256 and main revision with the saved archive. Preview needs network access and the current main tip of the official repository. The workspace's source-maintenance branch serves development separately.

For an older Director or a missing original checkout, obtain the bootstrap and archive for the selected release. Compare the bootstrap SHA-256 with the published `SHA256SUMS` before running the script. Online, the bootstrap can check the current canonical main and build a package directly from that revision. The standalone bootstrap `unpack` verifies a saved archive by the approved SHA-256 and main revision and unpacks the archive into a new directory. Offline work covers apply, status, rollback and recovery of an approved operation; a new preview needs network access.

```sh
python3 -B director-release-package.py discover
python3 -B director-release-package.py unpack --archive "$package" --sha256 "$package_sha" --revision "$revision" --destination "$staging"
python3 -B "$staging/.skill-tree/common/scripts/director-package-update.py" update-preview "$director" --input preview.json
```

### Recover legacy completed assignments before preview

Use the verified release helper above even when an older installation lacks the operation. Run `update-reconcile` with `{"director_run_id":"DR-…"}` for one retained running Director record. The preview reads the frozen plan, launch receipts, child queue and outcome checks. Review the returned assignments and `run_sha256`. To confirm that exact transition, repeat the command with `{"director_run_id":"DR-…","expected_run_sha256":"…"}`. Replay of the same confirmation returns the recorded completion. No child run, branch, checkout or release operation changes. A paused, supervised, managed, disputed or incomplete run needs the original workflow. Repeat `update-preview` after reconciliation.

Independent Git worktrees and verified terminal worker checkouts can remain in place. The update seals the registrations, branches, ownership and missing terminal paths. Apply and rollback recheck the same topology. Inspect active claims, unfinished delivery, overlaps or unverified registrations separately. Restore the original queue binding with `recover-locator` when ownership evidence is available. A stale terminal entry never grants cleanup permission.

### Review and apply the update

For an installed Director that includes the update command, use the `entry` returned by `project-route` for `package-update`. When selecting an existing archive, the online preview independently rebuilds the official revision and compares both digests before running the installer. The request names the absolute archive path, seal inputs and the exact registered projects. An empty list updates only the Director. To deliver future errors immediately, configure the authoritative original source checkout and queue once in the optional `original` field. A source acquisition cache and a maintenance clone serve different roles from the original writable checkout.

```json
{
  "package": "/absolute/releases/skill-tree.tar.gz",
  "sha256": "<approved archive SHA-256>",
  "revision": "<approved 40-character main OID>",
  "projects": ["example"],
  "original": {
    "path": "/absolute/original/skill-tree",
    "queue_id": "Q-baca17ff-3f03-44a0-afaf-96bad724e123"
  }
}
```

Review each preview item before approval: recipient path, flavor, installed version and target version, profile SHA-256 before and after activation (`before`, `after`), protected-state digest (`protected_sha256`) and planned write count, archive SHA-256, main revision, seal and the local evidence location (`evidence.journal` and `evidence.archive`). `update-status` returns the same items. Use `update-apply` with `{"operation_id":"DU-…","seal":"…"}`. For a previously prepared offline operation also supply `"offline":true`. Inspect `update-status` with the operation ID. After an interruption use the saved operation and seal to reconcile each recipient. To restore the verified preceding generation, run `update-rollback` with the same operation ID and seal. Rollback accepts a recipient that keeps the same checkout, Git common directory, owner binding, queue and repository IDs and branch, with a HEAD equal to or descending from the recorded HEAD, unchanged installation-owned files and business data, and a queue that only gained Pending entries. Apply and resume require the recorded recipient state exactly, so a recipient commit after preview requires a new preview. Check the per-recipient result before resuming project work.

An interrupted activation or rollback can leave the Director installation profile absent. During that window `project-menu` and `project-route` write nothing and return the `director-package-update-recovery` prerequisite with the `update-status`, `update-apply` and `update-rollback` commands and inputs of the single proven journal. Run `update-status` first, then resume with `update-apply` or restore with `update-rollback`. Several applying or rolling-back journals for the same Director give an ambiguous-recovery error; a journal that fails the sealed proof is reported as an unproven journal. A missing rollback pin or activation receipt stops recovery with the missing path.

An update journal in the applying or rolling-back state blocks a new apply or rollback for overlapping recipients, including a journal left by a previous Director location. A Director recipient in such a journal overlaps the current Director. Settled and preparing journals never block. An unreadable journal blocks until inspected. A block from a previous Director location needs manual owner recovery.

On failure, inspect the reported stage and occurrence. An unreachable original leaves the occurrence in the local Director outbox. Call `update-report` with the same operation ID and occurrence ID when the original returns. If the operation had no original binding, supply the verified `original` object with that request. After explicitly restoring the original Git and queue ownership from a backup, supply the returned `original_binding_sha256` as `original.previous_binding_sha256` with the restored path and queue. Director verifies the replacement and records the recovery before resending. A delivered result includes the original Pending ID, a repair offer and a prompt for a separate session.

### Undelivered upgrade reports

Run `update-status` with `{"outbox":true}` to list recorded update failures without sending data. A queued occurrence has no confirmed Pending task. Use `update-report` with the original operation and occurrence IDs and the verified source binding for authorized delivery. An acknowledged report supplies the original queue and Pending IDs for `decision-trace`.

## Select an integration branch

Create `.skill-tree/integration.json` at the canonical project root with `{"integration_branch":"main"}` or another named branch. The file belongs to the project, outside generated packages. An absent setting selects `develop`. Use `target_branch` for a single run without changing the setting. The separate Director service setting selects the maintenance clone branch at creation. Verify the pinned maintenance branch before changing a service configuration.

## Continue a controller adopted from an older queue

An update preserves the decisions and state of a stopped run. Use the original registered checkout and controller after the recorded stop has been resolved. Re-admit the run profile if required. Never clear a pending question as a side effect of installation.

For a controller adopted from schema 2, keep the full local Git history of the adoption and source moves. The reader checks the original checkpoint, the precise outcome and the registered completion reference. Existing validation plans still require the recorded checks. An ambiguous adoption, conflicting path, unsupported move or unavailable evidence requires investigation. Restore the relevant history before retrying. Do not edit the outcome ledger.

For an earlier completion without an executable plan, an advance can return a historical review under a previously admitted task. Inspect every criterion and the current sources. The review does not grant account, device or publication access. Keep unmet conditions open. If every criterion passes, save a repository-relative JSON report containing the exact returned source_review fields plus result set to pass and an observations list in criterion order. Each observation contains the exact criterion, result set to pass and a nonempty observation describing the current evidence.

Submit accept-revalidation with the selected task_id, historical_review set to true and source_review containing sources and evidence. Use the returned sources and the report path and sha256. Advance again to select the next obligation. Changed sources or evidence require fresh review. The original task scope and historical outcomes stay intact.

## Install compact context hooks

Preview an installation with `--dry-run` and inspect the context hook path, matcher, command and timeout. An explicit Claude Code installation uses `.claude/settings.local.json` on POSIX. Pass `--no-context-hooks` to remove the verified group and retain the opt-out. Pass `--context-hooks` on a later provider installation to enable the group again. Use provider selection with `--only`. Keep local settings private and out of version control. A dedicated Director installation manages settings at the outer workspace. A second owner of the same hook requires resolving the existing installation first.

[Claude Code](https://code.claude.com/docs/en/hooks) and [Codex](https://developers.openai.com/codex/hooks/) receive advisory plain text for `SessionStart` with source `compact`. Codex integration requires explicit `--context-hooks`, a matching [Codex CLI 0.136.0 contract](https://github.com/openai/codex/blob/rust-v0.136.0/codex-rs/core/tests/suite/hooks.rs), a trusted project and manual review of the exact entry in `.codex/hooks.json` through `/hooks`. Review again after changes. The installer leaves trust decisions to the owner. [Gemini CLI](https://geminicli.com/docs/hooks/reference/) offers an advisory event before compression. Gemini CLI and other unqualified hosts remain inactive.

The command checks the installed reader hashes before restoring local context. The worker has three seconds within a five-second host timeout. Keep every hold if a timeout, missing profile or route conflict prevents full coverage. Ordinary startup, resume, clear and unsupported events add no context. Fixture checks run the installed command with simulated input. Native execution and host trust remain unverified.

Use `--verify` to check ownership, reader hashes and the exact hook group. Restore any edited group from verified settings before retrying. Reinstalling preserves unrelated settings and the recorded opt-out. Uninstall removes only the owned entry when the last provider destination is removed. Core uses the normal installation journal and guarded rollback. Director records the transition hashes in the workspace descriptor and reconciles the exact settings on retry.
