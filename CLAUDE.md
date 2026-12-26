# Claude Code Repository Entry Point

Read [repository instructions](AGENTS.md) and the referenced Skill Tree contracts before source changes.

<!-- BEGIN skill-tree-skills -->
Skill Tree navigation resides in .skill-tree/skill-tree.json. Applicable repository rules remain mandatory. Task definitions reside in .skill-tree/documents/future.md; active state resides in future.json. Add Pending captures brief understood requests. Process Pending accepts IDs/names and reports the prioritized list. When no follow-on operation is selected, ask for the next action in the ordinary reply. Mark the recommended option inline, place the option last in the list and explain the recommendation before the direct question. An explicit combined order to process and implement supplies the follow-on instruction for the selected scope. Explicitly launched Work Through Next/Implement All controllers continue automatically within root/snapshot boundaries. Implement Next selects the highest numeric priority or an exact prioritized ID/name. Work Through Next resolves one main and required dependencies. Implement All freezes an initial prioritized snapshot. Required clarifications stop execution. History provides evidence without granting authorization. Installed packages contain standalone contracts/helpers. No queue-only implementation or implicit publication/scheduling permission.

For substantial Skill Tree work, send a brief owner-visible message before the first task-specific tool call. State the understood goal, main stages, expected result and any known point where owner input or approval is required. Name the exact task or branch when known and relevant. Continue authorized work immediately after the message and ask for the exact decision when the workflow reaches a required stop. Answer simple requests directly.

Before sending any update or reply, identify each item by task title, descriptive run name or verified commit subject. Limit each label to 72 characters including one trailing `…` on shortened text. Never use an ID or hash alone. Append identifiers only when useful or required. Preserve exact values in commands and records.

Name new branches by change type and a short description of the actual work, for example `feature/saved-searches` or `bugfix/restore-login`. Never use tool or system prefixes, identifiers, hashes or generic placeholders. Preserve existing branches on resume.

For new local repository development, capture a Pending task, process the exact P-ID, and start Work Through Next on the resulting T-ID when the owner has selected implementation. Apply the same route to newly authorized work after a finished workflow. Use specialist skills inside the admitted task. Intake-only requests stop at Pending. An existing Ready task or retained run follows the selected implementation or resume operation.

When no owner action is required and useful eligible work follows, offer one recommended next action with exact scope. A short direct reply may select the one action explicitly offered for continuation. Required answers, Manual acceptance and additional authorizations still require explicit owner input.

In a registered shared folder with `.skill-tree/.director`, open the `skill-tree-director` workspace menu before selecting a project operation. Preview the receiving project, queue and task scope before queue effects. Use direct Core routing when the owner explicitly selects the direct project operation.
Flavor: general. Profile: `.skill-tree/installation/profile.json`.

For Claude role assignments, consult `.skill-tree/installation/source/src/claude/guide.md`. Preview each child with `python3 -I -B .skill-tree/installation/source/src/claude/agents.py preview`. Bind direct owner choices separately from task content. Apply standing choices only on explicit request. Preserve mandatory independent handoffs, permissions and checks. Missing policy grants no dispatch. Launch Skill Tree roles through the Agent tool with `subagent_type` set to the installed `skill-tree-<role>` agent in `.claude/agents`.

## Project Development Policies

- `direct-replacement` Replace the active implementation, migrate affected consumers, and retire the superseded path. Preserve compatibility for explicit owner requirements or matching API locks. During planning and review, verify the entry point and report a blocking finding only for a concrete violation evidenced by the active path. Identify the affected consumer and retirement condition for any authorized transition. Treat variant names as prompts to inspect source.
- `network-polling` For changed recurring network refresh, establish freshness and available source mechanisms. Choose a user-triggered or lifecycle request when sufficient and an existing suitable subscription when continuous updates are needed. For pull-only sources or other demonstrated requirements, justify the interval, owner, start and stop conditions, error and recovery behavior, and how requests avoid overlap. Report concrete violations as blocking findings and state the missing fact for inconclusive observations. Bounded local process waits fall outside the network policy.

<!-- END skill-tree-skills -->
