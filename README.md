# Skill Tree

Skill Tree packages repository workflows as skills for coding agents. Give an agent one task or a related list, describe the expected result and set the boundaries. Full Cycle carries the selected work through research, implementation, validation and review to one shared pull request. The owner receives the checked result and delivery evidence, or the precise decision or prerequisite needed to continue.

## Capabilities

| Area | What Skill Tree provides |
| --- | --- |
| Task planning | Capture requests in Pending, research and prioritize work, and clarify requirements through scoped questions. |
| Implementation | Deliver one prioritized task or an exact group with tracked dependencies, isolated worktrees and resumable checkpoints. |
| Review and delivery | Validate scoped changes, review the current PR candidate, fix findings and merge through the applicable approval and provider gates. |
| Repository documentation | Initialize a documentation and task index, audit claims against implementation and create explicit documentation snapshots. |
| Game design | Develop a GDD, look up reusable mechanics with source evidence, and design balance checks and playtests. |
| Narrative and 3D | Develop stories and canon through author review, or deliver 3D assets through reference, Blender, texture, motion and Unity stages. |
| Plugins | Browse known sources, inspect installed plugins and configure ordered contributions at supported operation boundaries. |

[Feature index](.skill-tree/documents/features.md) · [Game design and GDD](.skill-tree/common/references/game-design-gdd.md) · [Source-backed mechanics lookup](.skill-tree/common/references/game-design-mechanics.md) · [Game balance](.skill-tree/common/references/game-design-balance-study.md) · [Narrative](.skill-tree/documents/narrative-workflow.md) · [3D asset workflow](.skill-tree/documents/skill-tree-3d-guide.md) · [Plugins](.skill-tree/documents/plugin-management-contract.md)

[Controlled updates](.skill-tree/documents/controlled-updates.md) cover cooperative checkpoints, related installations, verification and recovery.

## Specializations

All project profiles share the core task and delivery workflow. The selected profile adds instructions and validation appropriate to the project's confirmed capabilities.

| Project profile | When to use the profile |
| --- | --- |
| General | Use for repositories that need the shared workflow and project-owned validation recipes. |
| Web | Use for web applications that need component, API and browser evidence for the changed routes or interactions. Supported resolved capabilities add matching resources. |
| Unity | Use for Unity projects that need deterministic logic checks, the appropriate Unity Test Framework lane and explicit Editor, scene, save and runtime boundaries. |

Director is the default workspace coordinator. Director helps connect existing projects or create new ones, routes requests to the appropriate canonical queue and coordinates assignments across registered projects. Each child project keeps the profile suited to the project. [Director workflow](.skill-tree/documents/director-workflow.md)

## Installation and first use

Check the Node.js, Python and Git requirements before installation. Choose an agent client with `--only <provider-id>`. Use the installer list command to discover supported provider IDs. [Toolchain requirements](.skill-tree/documents/dependencies.md) · [Client compatibility](.skill-tree/documents/agent-compatibility.md)

### Director workspace

Open a terminal in the workspace and run the launcher from the downloaded Skill Tree checkout.

```sh
/path/to/skill-tree/install.sh --only codex
```

On Windows, run the PowerShell launcher.

```powershell
& "C:\path\to\skill-tree\install.ps1" --only codex
```

Use `--target <workspace>` to select another workspace or `--dry-run` to preview the operation. Open the workspace in the selected client and invoke `skill-tree-director` to connect or create a project. The workspace installation resides under `.skill-tree/.director/`.

### Direct project installation

Run the Node installer from the downloaded source checkout. Select `general`, `web` or `unity` for the target project.

```sh
node .skill-tree/bin/install.js --list
node .skill-tree/bin/install.js --target "/path/to/project" --only codex --flavor web --copy
```

Open the target project in the selected client. Invoke `skill-tree-repo-documentation` to initialize documentation and a queue when the project needs setup. Installation discovers capabilities and copies the selected packages. Project dependencies, Editor sessions and tests require separate operations. [Installation guide](.skill-tree/documents/install.md)

### Optional local monitor

On macOS, [install the global command](.skill-tree/monitor/README.md#global-monitor-command-on-macos) once. Run `skill-tree monitor` from a project folder to open Safari, or use `skill-tree monitor --no-open` to print the private link.

[Configure trusted Directors](.skill-tree/monitor/README.md#all-registered-projects) once. Run `skill-tree monitor --all` to open Director queues and registered projects with status access.

Use the [portable monitor guide](.skill-tree/monitor/delivery.md) to build and verify a single file for a trusted Mac. The [desktop](.skill-tree/monitor/desktop.md) shows active local Codex and Claude Code chats alongside open runs, the project queue and task history. Start the monitor when needed. Refresh manually and stop the process after use. Project installation and agent workflows remain unchanged.

## Default delivery workflow

Use Full Cycle to deliver one understood task or one explicit group through a reviewed PR. The direct order selects the scope and authorizes the implementation, scoped commits, source-branch push, shared PR and merge into `develop` subject to the current repository and provider gates.

An example request for a related group follows.

```text
Run Full Cycle for the following tasks in the current web repository.

- Preserve the selected search filter across a page reload.
- Add a clear empty state for a filter with no results.
- Cover both paths with the existing browser test setup.

Keep the existing URL format. Deliver the group in one reviewed PR to develop.
```

| Stage | What Skill Tree does | What the owner supplies |
| --- | --- | --- |
| Select scope | Resolves the project, queue and exact delivery scope. | Name the project, list the tasks, state the desired result and restrictions, and request Full Cycle directly. |
| Capture and research | Records the original requests, checks current source, identifies dependencies and defines observable acceptance and validation. | Answer material product or scope questions and approve any expansion that needs additional authority. |
| Plan and clarify | Records the plan and required decisions. Auto delegates in-scope decisions under the current grant. Manual asks the responsible owner at the decision point. | Supply missing intent or Manual acceptance when prompted. |
| Implement and verify | Uses an isolated worktree for the admitted scope, runs required checks, fixes failures and records current acceptance evidence. | Provide access, a required manual check, or another prerequisite only when the handoff calls for owner action. |
| Review and merge | Reviews one PR against the current candidate, resolves findings and repeats affected checks. Merges after the required checks, approvals and provider gates pass. | Complete owner-controlled or external approvals when required. Changes to target or delivery scope need a new instruction. |
| Receive the outcome | Reports completed scope, validation results and limits, the shared PR and confirmed merge when applicable. A stop retains the exact scope and checkpoint. | Resolve the named blocker and select the offered continuation when the flow is stopped. |

The agent carries the task list forward through research, checks and review. The owner can focus on goals and decisions instead of requesting each stage separately. For queue-only capture use Add Pending. For research and a prioritized list use Process Pending. For implementation of existing Ready work use Work Through Next or select an exact Implement All group. [Full Cycle contract](.skill-tree/common/references/full-cycle.md) · [Task workflow](.skill-tree/common/references/future-workflow.md) · [Owner handoffs](.skill-tree/common/references/decision-governance.md#visible-owner-handoff)

## Evidence and project state

The canonical queue and controller state live under `.skill-tree/documents/`. Completed outcomes and bounded audit and run records live under `.skill-tree/history/`. Registered worktrees isolate implementation while keeping one canonical queue.

The accepted check receipts describe the source and environment actually tested. Browser, Unity, device, hosted and actual agent behavior require evidence from the applicable environment. A stopped or interrupted run retains the reason and the next safe action for the selected scope.

[Validation policy](.skill-tree/common/references/validation-policy.md) · [Run workspaces](.skill-tree/common/references/run-workspaces.md) · [PR review cycle](.skill-tree/common/references/pr-review-cycle.md) · [Metadata](.skill-tree/common/references/workflow-metadata.md) · [Repository map](.skill-tree/documents/repository-map.md)
