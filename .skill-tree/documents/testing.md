# Testing Policy

[Behavioral verification](../tests/readme.md) owns fixture coverage. [AGENTS.md](../../AGENTS.md) owns required source commands. The [installed project profile](../../.agents/skills/skill-tree-repo-documentation-audit/references/project-profile.md) owns concrete installed recipe discovery. [Validation policy](../common/references/validation-policy.md) owns acceptance and evidence requirements.

Run `node --test .skill-tree/tests/test-object-routes.js` for isolated object editing after installation and upgrade. Run the object modules through the Python test runner for placement and recovery. The [local example](../common/references/object-editing.md#local-routing-example) uses mock scene bytes. Native acceptance requires observed Blender playback, Unity reload and separate Play Mode evidence.

The installed Director fixture in `node --test .skill-tree/tests/test-director-project-setup.js` covers package roots, invalid editor versions, changes after preview and same-name registration.

The Director recovery fixture covers an interrupted maintenance request, a failed Unity installation, a corrected retry, protected local edits, missing worktrees and stale queue bindings.

The installed Director removal fixture verifies preview and consent, active work and local edit guards, interrupted cleanup, retained installations, independent registrations and replay after name reuse.

Python fixtures cover parsing, intake, selection, scoped controllers, state recovery, evidence, source integration and review gates. Node fixtures cover composition, owned installation, providers, execution bindings and standalone flavor installation. Fixtures use temporary repositories and explicit local simulations.

2D route fixtures exercise all four image stages, exact session reopen and whole-image and region approval boundaries. The composer suite checks the shared route in each flavor.

## Short source checks

Use `npm run test:feedback -- --plan` to see the order without executing any tests. Run `npm run test:feedback` for a partial check of working changes against HEAD. Supply `--base develop` to include branch changes. Changed test modules run first. A literal filename in a test supplies a hint for changed Python and JavaScript sources. The search includes new files outside the ignore rules. A filename match cannot prove transitive coverage. If a change has no match, includes generated package copies, metadata or deletions, select the affected modules explicitly or run the full suite.

For example, run `npm run test:feedback -- --module test-solution-discovery.js --module test-python-suite-runner.py`. After a fix, repeat only the affected module with the same option. Each selected file starts in an independent process. The report covers the current invocation. A passing subset leaves earlier failures unresolved for full qualification.

Use `npm run test:feedback -- --full` for the whole Python and Node inventory with one shared worker budget. Changed tests and long integration files get an early slot. The default allows up to four concurrent modules. Set `--jobs 2` to reserve capacity for other work. The Node concurrency setting can lower the Node share. Modules may launch child processes. The limit controls concurrent modules, not the number of CPU cores. The Python and coordinated runners use the selected Apple Git directly when the standard launcher and resolved executable agree on version and helper paths. Temporary test repositories use normal Git index refresh.

The runner prints the selected files, completion times, failure details and test and skip counts. Node TODO cases contribute to the skipped count. A nonzero exit, missing result, empty module, changed selected file or interruption prevents success. The optional `--timeout 600` sets a per-module limit in seconds. Interruptions stop dispatch and terminate active workers. Run the required scope again after an interruption. Source checks never replace strict validation, the required release checks or product qualification.

## Reference suites

On Node 22 and newer, the Node suite schedules long integration files first. The suite defaults to at most four workers where the native runner supports concurrency controls. Set `SKILL_TREE_NODE_TEST_CONCURRENCY` to a positive integer to override the Node worker budget. The Python suite defaults to at most four independent module workers. Run `npm run test:py -- --jobs 1` for the serial reference.

Strict source validation checks canonical structure, generated resources, prose and navigation. The source delivery suite runs strict validation once. The standalone `npm run sync:check` command remains available for focused generation checks. Installed maintenance snapshots and transaction backups use separate receipt verification. The installed repository-documentation validator additionally requires the complete current-document set.

The installed profile exposes package-script recipes and source-role recipes declared in `.skill-tree/config/repository.json`. Source declarations retain stable IDs and input fingerprints. Target declarations in `.skill-tree/validation-recipes.json` supplement the recipe map; collisions reject composition.

Passing helper fixtures establish deterministic helper behavior. No fixture result establishes actual model instruction adherence, native provider behavior, hosted execution, device behavior, Unity runtime or browser runtime. External policy and live provider qualification remain separate checks.

Audit probe failures are expected reproductions of unresolved issues. Expected audit reproductions remain separate from the passing source regression suite and task acceptance.

Retargeted external delivery regression coverage uses disposable bare Git repositories, actual scoped task commits, a real receiving merge on a branch distinct from the original develop base, and explicit receipt-bound owner approval. Controls exercise exact raw commit equivalence (including wrong path, mode or blob), incomplete associations, rollback of completed scope or ordered immutable external receipts, movement of the receiving ref at publication-lock acquisition, stale source or target, unmerged simulated merge evidence, preserved historical publication receipts, interrupted writer replay, dirty checkout refusal and exact ordinary cleanup. The installed General, Web and Unity Full Cycle command copies consume the same canonical source contract. Provider observations in fixtures are synthetic; the regression does not contact or mutate the original Zavod project or real provider routes.
