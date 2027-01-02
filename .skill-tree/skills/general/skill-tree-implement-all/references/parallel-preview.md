# Parallel Ready preview

Use the read-only parallel Ready preview for an explicit preview request in the current project. Use the bundled helper with the exact source checkout root. The helper resolves the canonical queue for a linked worktree.

```sh
python3 -B <skill-directory>/scripts/parallel-preview.py <project-root> --workers 2
```

Omit task selectors to scan the prioritized queue. The default limit is two workers. Repeat `--id T-…` for an exact comparison. A selector absent from the prioritized queue stops the preview. Use the Director menu and the `project-read` route for a registered shared workspace, then preview one approved project at a time.

Review the snapshot, ordered selection and deferrals. The helper prefers higher priority and keeps queue order for ties. The preview holds uncertain scopes, unfinished or unverified prerequisites, and known conflicts with selected or active work. The comparison uses declared `Touch` paths, check and recipe inputs, mapped package outputs, and declared exclusive resources. Shared read inputs can be used by more than one worker. Repository-specific generators, implicit consumers, and runtime effects require source review.

After a scoped task completes, the preview verifies the owning controller, exact Git receipt and original task definition from the applied completion event. Until verified delivery the preview reserves the declared and committed changes, subsequent review fixes, merge resolutions, pending edits and generated outputs. Clean imports from a verified base stay outside the scope. The preview also blocks writes to check inputs, prerequisite inputs, local runner executables, execution identity files and evidence. Named resource claims remain authoritative.

The latest accepted revalidation on the owning controller supersedes the completion checks. A passing attempt alone does not count. The preview verifies the check plan, execution environment, evidence and any required source review for completion files outside the checks. The preview verifies the proof again before returning and asks for a retry if the observed inputs change.

- `review-validation-stale` allows independent recommendations only when the accepted contract and read set can still be verified. For changed check sources the preview must reproduce the accepted key with the recorded fingerprints and current recipe. Overlapping tasks and consumers of the stale task stay held.
- `review-scope-unverified` holds every candidate when proof is incomplete. Examples include a pending revalidation, missing evidence and a changed recipe whose accepted inputs cannot be recovered. The current queue recipe cannot establish historical inputs.

Both holds identify the run and give a recovery route in `clear`. Restore missing proof or accept current checks and any required source review on that controller. Refresh after delivery. A recommendation does not relax automatic parallel admission or qualify a worker count.

Report exact task IDs, overlap paths or resource names, and check assertions to rerun against the combined candidate. Include a cross-task scenario when the source exposes a shared consumer or entry point. When multiple tasks feed the same generated binding manifests, assign package regeneration to the integrator after merging the source changes. Report absent evidence as a limitation.

The preview reads the queue and returns recommendations. A separate implementation request selects the work, establishes run authority and follows the normal run and review contracts.
