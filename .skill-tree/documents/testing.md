# Testing Policy

[Behavioral verification](../tests/readme.md) owns fixture coverage. [AGENTS.md](../../AGENTS.md) owns required source commands. The [installed project profile](../../.agents/skills/skill-tree-repo-documentation-audit/references/project-profile.md) owns concrete installed recipe discovery. [Validation policy](../common/references/validation-policy.md) owns acceptance and evidence requirements.

Run `node --test .skill-tree/tests/test-object-routes.js` for isolated object editing after installation and upgrade. Run the object modules through the Python test runner for placement and recovery. The [local example](../common/references/object-editing.md#local-routing-example) uses mock scene bytes. Native acceptance requires observed Blender playback, Unity reload and separate Play Mode evidence.

Python fixtures cover parsing, intake, selection, scoped controllers, state recovery, evidence, source integration and review gates. Node fixtures cover composition, owned installation, providers, execution bindings and standalone flavor installation. Fixtures use temporary repositories and explicit local simulations.

2D route fixtures exercise all four image stages, exact session reopen and whole-image and region approval boundaries. The composer suite checks the shared route in each flavor.

On Node 22 and newer, the Node suite schedules long integration files first. The suite defaults to at most four workers where the native runner supports concurrency controls. Set `SKILL_TREE_NODE_TEST_CONCURRENCY` to a positive integer to override the Node worker budget. The Python suite defaults to at most four independent module workers. Run `npm run test:py -- --jobs 1` for the serial reference.

Strict source validation checks canonical structure, generated resources, prose and navigation. The source delivery suite runs strict validation once. The standalone `npm run sync:check` command remains available for focused generation checks. Installed maintenance snapshots and transaction backups use separate receipt verification. The installed repository-documentation validator additionally requires the complete current-document set.

The installed profile exposes package-script recipes and source-role recipes declared in `.skill-tree/config/repository.json`. Source declarations retain stable IDs and input fingerprints. Target declarations in `.skill-tree/validation-recipes.json` supplement the recipe map; collisions reject composition.

Passing helper fixtures establish deterministic helper behavior. No fixture result establishes actual model instruction adherence, native provider behavior, hosted execution, device behavior, Unity runtime or browser runtime. External policy and live provider qualification remain separate checks.

Audit probe failures are expected reproductions of unresolved issues. Expected audit reproductions remain separate from the passing source regression suite and task acceptance.
