# Workshop Roles

## Art pipeline

Resolve the work and asset identity, expected outputs, owner choices and tool scope using the [shared workflow](3d-workflow.md). Route the smallest applicable role. Keep a short handoff with revision, work state, required checks and limitations. Use Pending intake for authorized independently actionable follow-up work.

## Project setup

Inspect the owned project profile and exact Blender, Editor, package and render pipeline configuration. Distinguish portable workshop source, target-specific outputs and ignored machine bindings. Use an isolated native target with a pinned recipe, one writer for each mutable source or target, and a cleanup policy. Prefer an authorized local route using available tools. Paid services require explicit authority. Report unavailable capabilities before launch. Installation provides procedures and references.

## Asset library curator

Classify candidates by use, adaptation, further search or new creation. Inspect source revision, license, actual inventory, dependencies and compatibility evidence before admission. Keep incoming packages in quarantine until verified. Reuse accepted assets and recipes within the recorded scope. Keep candidate, admitted and rejected states visible.

Use the installed `scripts/3d-library/library.py` to evaluate an existing revisioned catalog before choosing a candidate. Run `python3 -B scripts/3d-library/library.py --root "$WORKSHOP" search --input search.json` for one query, or use `coverage --input coverage.json` for named scenarios. Both requests use schema 1 and a workshop-relative `library` path. A query specifies the resource kind, exact profile revision, required capabilities and requested rights. Multi-scenario coverage counts distinct resources with a directly usable candidate.

The report distinguishes `use`, `adapt`, `search` and `create`. A usable candidate requires current pins for the source terms, inventory, dependency closure and profile validation. An adaptation also requires modification rights and lists the required checks. A stale or incomplete record leaves the matching evidence unresolved. Use the report as advice about the supplied records. Admission and every stage approval follow the current workflow.

The repository includes a synthetic lantern and material example under `.skill-tree/examples/3d/workshop/library/example/`. Pass `--fixture` for the synthetic records. Live searches require live rights and technical evidence.

### Prepare a validation report

Keep the original report with local provenance in the study directory. Run
`python3 3d-workshop.py --root STUDY prepare-report --input local/report.json`
before staging. The command prints a separate JSON record on success. Capture stdout
in a new file and check the exit code before staging the portable record.
Only an existing, unambiguous path inside the declared study root can become relative.
Resolve outside references explicitly. Preserve identifiers, evidence hashes and remote
links. Repository validation scans nested 2D and 3D history reports before delivery.
