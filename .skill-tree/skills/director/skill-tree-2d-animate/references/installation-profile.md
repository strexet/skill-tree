# Installation Profile

The selected project root receives exactly one flavor: general, web or unity. Registered `skill-tree-*` operation names carry common invariants plus selected domain sections. The registry declares section slots and exact resource replacements; owner authorization, selection, checkpoint integrity, truthful evidence and publication boundaries are non-replaceable.

Composition is deterministic and static. The capability resolver reads configuration as data, records known/absent/ambiguous/unsupported facts and emits concrete applicable recipes. Installation never evaluates project configuration, executes application code, upgrades dependencies or initializes documentation. Missing optional infrastructure does not prevent installation. Unknown essential compatibility produces a clear error.

`.skill-tree/installation/profile.json` owns flavor, project identity, bounded input/inventory digests, recipes, capability gaps, source/output digests and provider destinations. Mutable workflow state remains separate. Project-scoped copy installation is supported; specialization through global, symlink or uncomposed upstream installation fails before writes.

Current owned capability bundles expose `static-inspection` in the installation receipt and concrete project profile. The built-in entry uses the static lane, an empty input-path list and explicit source and artifact assertions. The entry has no command vector and supplies no runner qualification. An explicit recipe with the same ID takes precedence. Older owned bundles verify against the bundled capability definitions. The workflow helper resolves the same fallback for a legacy profile, and an update from current source adds the discovery entry.

Owned matching packages support verified no-op, replacement and uninstall. Unowned or locally modified packages conflict even with `--force`. Complete staging, ownership validation, locking, journal/backups and recoverable destination replacement precede activation. Verification checks complete inventory/content, identity, flavor, bridge and profile freshness.

Explicit `manager.js --rebind` changes only the machine-bound project root after complete ownership, freshness and deterministic composition verification of a relocated installation. Edited packages, unknown bundle content, changed inputs and unresolved installation transactions reject rebinding. Same-root rebind is a verified no-op. Canonical active controllers require a stopped handoff. Queue locator recovery remains a separate explicit workflow operation and preserves historical checkpoints. Rebinding supplies no format conversion, ownership adoption or continuation authorization.

Composed operations with JavaScript helpers under `scripts/` carry an owned `scripts/package.json` declaring CommonJS. The installation receipt and the standalone helper manifest cover the module marker. Product package metadata and separate plugin module scopes stay under the applicable project or plugin ownership. The installer verifies earlier installations against the retained resource inventory until a current-source update adds the marker.

The self-contained local manager locates the target from the maintenance bundle and refreshes using installed source modules without source-checkout/network access. Explicit refresh preserves queue/checkpoint identities and required obligations. Active execution reaches a stopped cleanup/handoff point before activation. Failed refresh preserves the stale prior generation. Profile activation supplies no continuation instruction.

After verified PR delivery, a separate maintenance grant may permit an automatic refresh of the exact canonical target. The installer requires the recorded original local commit and matching Git, index, working-tree and receipt bytes. The installer qualifies changes to `description` and `keywords` in `package.json` when all other discovery inputs and resolved profile fields agree. The acting installation code composes from the target's verified retained source and preserves the retained source identity. An unfinished canonical run or pending installation journal keeps the explicit recovery route available. Validation receipts require separate identity and freshness checks.

Implementation admission checks bounded input digests once per invocation/resume and pins the profile in the checkpoint. Nested focused iterations reuse admission. Stale inputs return the exact local refresh command; read-only inspection and intake remain available. A toolchain change ends admission. Authorization and process/isolation verification remain execution-time requirements.

The installed plugin registry participates in bounded profile identity, including the absent state. Cached execution also rejects a changed registry or pending plugin journal before continuation; owned recovery, profile refresh and explicit re-admission restore eligibility. Core and plugin transactions use separate journals, staging directories, backups and last-generation records under the same canonical installation/writer locks. Recovery honors active retained runs and focused maintenance. Binary plugin resources remain byte-preserving during activation and rollback.

A missing foundational test framework persists as one deduplicated setup finding. Normal Add Pending captures or reuses the finding at highest-open-plus-one priority after a queue exists, returning the Pending ID. Setup covers framework research/selection, compatible configuration, meaningful smoke coverage, focused commands and profile refresh. Missing optional specialist packages never create automatic top-priority work. Intake and readiness grant no package upgrade or product-execution permission.

Activation validates standalone schema 2 and registered-controller schema 3 and refuses unresolved prepared operations. Workflow writers and installation transactions honor both owned locks. Destination snapshots bind ownership validation to activation; a concurrent edit during staging stops replacement. A changed generation marks a waiting controller stopped and requires explicit profile re-admission. Rollback preserves current workflow progress and never restores an older checkpoint from package backups.

Shared provider destinations retain an explicit provider reference set. Scoped uninstall releases the selected provider and retains packages/bridges referenced by another provider. Verification re-resolves static facts and recomposes the recorded package layout from the verified local bundle; matching edited hashes alone cannot establish the installed flavor/policy. Package declarations retain separate declared-version provenance; version-specific resources require resolved lock evidence. Required UTF compatibility without resolution returns one installation-time error. Task check preparation substitutes concrete argument-vector parameters without shell evaluation.

Use `--project --shared-runtime` to select the installation-owned workflow runtime. The shared layout keeps the workflow implementation in the verified project bundle and provides an ordinary entrypoint file for each installed package. The entrypoint checks package ownership and the pinned implementation digest before loading the workflow. Standalone source distributions and default project installations retain the complete workflow helper. Profile refresh and initial worktree setup preserve the selected layout. The owned manager verifies each layout against the recorded package and bundle files. Rollback restores the previous owned layout.

Activation rechecks relevant project inputs after staging. Failed verification restores a matching owned generation while retaining current project inputs and workflow progress. Conflicting external edits preserve generation backups and stop automatic restoration. Opaque input digests use raw bytes rather than decoded text.

## Isolated Unity execution bindings

An explicit `.skill-tree/validation-recipes.json` can declare `execution_bindings`. Each binding owns a repository-relative local locator, execution subdirectory, queue/execution source paths, project-owned `queue_paths`, optional workspace runner/profile paths, source-review path and exact Editor/CLI/Pipeline/UTF pins. The ignored `.skill-tree/local/` locator records the exact machine-local queue and workspace roots. Portable declarations contain no absolute paths. The generated machine-bound installation receipt records resolved roots and current content digests.

Project-owned runners and profiles use `queue_paths` and `{queue_root}` recipe arguments. `workspace_paths` can be empty when `queue_paths` covers the automation. The review and installation bind the canonical support snapshot through `queue_support_digest`; a support-file change invalidates verification and prepared evidence. The external workspace then owns only isolated execution, with no required second tooling repository. At least one support scope contains reviewed files.

Static composition reads source bytes only. Complete source snapshots include fixture-only and extra files; the review classifies every difference as fixture, encoding or unqualified with exact queue/execution hashes and a reason. Unqualified differences remain product-execution blockers. A source, runner, locator, review or pin change requires reviewed profile refresh. Missing paths, symlinks, overlapping roots, foreign queue identities and non-Unity recipe relabeling fail before activation or product operations.

Bound recipes retain Unity lanes. `{project_root}` resolves to the reviewed execution checkout; `{queue_root}` retains the single task authority; `{binding_workspace}` resolves the reviewed runner workspace. Check parameters cannot override reserved roots. Product sessions additionally match the queue, binding, source digest, CLI/Pipeline pins, Editor, ownership evidence, deadline, cleanup and save/service isolation. Static identity verification grants no Editor launch, admission into a stopped game controller or runtime acceptance.

A binding declaration uses the following shape. Snapshot exclusions are explicit reviewed repository-relative paths; a required check source cannot appear in the exclusions. `.git`, `__pycache__` and `.DS_Store` entries remain outside source snapshots.

```json
{
  "schema": 1,
  "execution_bindings": {
    "isolated": {
      "locator": ".skill-tree/local/isolated.json",
      "execution_subdir": "scratch/pilot",
      "source_paths": ["Assets", "Packages", "ProjectSettings"],
      "exclude_paths": [],
      "workspace_paths": ["scripts/runner.py", "docs/validation-profile.md"],
      "review_path": ".skill-tree/validation/isolated-review.json",
      "pins": {
        "editor_version": "6000.3.27f2",
        "cli_version": "1.0.0-beta.10",
        "pipeline_version": "0.7.0-exp.1",
        "utf_version": "1.6.0"
      }
    }
  },
  "recipes": {
    "isolated-check": {
      "lane": "unity-playmode",
      "editor_version": "6000.3.27f2",
      "execution_binding": "isolated",
      "argv": ["python3", "{binding_workspace}/scripts/runner.py", "--project", "{project_root}"],
      "input_paths": []
    }
  }
}
```

The example pins describe data syntax, not a qualified toolchain combination. The review records schema 1, queue/execution/workspace snapshot digests and a complete `differences` list with `path`, exact nullable `queue`/`execution` SHA-256 values, `classification` and `reason`. The locator records schema 1 plus exact absolute machine-local `queue_root` and `workspace_root`. The generated receipt never replaces an owner authorization or actual toolchain check.

Registered worktree installations use the canonical installation/writer barrier and inspect every retained active run before activation. A worktree profile belongs to the exact execution root; profile refresh requires a stopped handoff and explicit re-admission. The portable worktree environment declaration records required file names, isolated mutable directories and exclusive resource keys without secret contents.

Compatible worktree admission covers `package.json` description and keywords changes against an exact retained Git baseline and the original owned input digest. The anticipated generation must preserve other discovered inputs, installation ownership, runtime layout, bindings, policy and resolved recipes. The guard verifies the original registered checkout and stopped run before activation or recovery. Unknown inputs, material changes and pending attempts require the existing explicit recovery path.

## Approved Playwright discovery refresh

A stopped installed Web run can preview an exact change to the tracked `playwright.config.ts` discovery file through `admit`. Preview compares the admitted bytes with the current worktree file, profile and other discovery inputs. Each successful admission retains the approved configuration bytes under the canonical queue’s local artifacts. A later edit can use the matching Git revision or the verified bytes from the earlier approval. Executable Playwright configuration requires exact owner authorization for the inspected preview digest.

Apply uses the original owned installer and operation journal. The selected worktree, Git checkout, index identity, checkpoint and approval remain bound through activation and replay. A separate discovery change or unresolved attempt holds the original checkpoint. Browser validation uses the verified Playwright discovery fingerprint even for declared Browser recipes that omit the path.

## Target navigation after installation

A verified Core installation can report a navigation refresh prerequisite when owned skills differ from an existing target catalog. The installation result supplies the installed manifest command and target working directory. The catalog-only command refreshes the installed resource inventory through the canonical writer. The catalog refresh preserves other manifest fields and queue bytes. Installation preserves the existing manifest before the explicit refresh.

## Merged target activation

Local delivery verifies the installed generation against the source inputs in the exact canonical merge tree. Installed bundle verification alone establishes internal ownership and consistency. Target activation additionally checks the expected flavor and provider destinations, including newly admitted core operations.

The stopped canonical handoff protects the live queue, existing outcomes and retained workflow records. The target profile receives explicit local-delivery admission. Each affected retained run receives separate admission from the verified profile in the recorded execution worktree. Admission retains independent stops and grants no execution authority. Current target validation binds the resulting profile to the recorded Git merge before local delivery completes.
