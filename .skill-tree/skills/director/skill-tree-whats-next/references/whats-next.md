# Workflow Status and Future Overview

Match the request by meaning. Common questions concern current work, remaining tasks, the next action or the direction of the current development cycle. Use the language of the request. A status question observes the workflow. An explicit decision, task selection or continuation has the meaning defined by the [owner handoff contract](decision-governance.md#visible-owner-handoff).

## Current workflow

Use the [owner message rules](decision-governance.md#visible-owner-handoff) for every status and choice. Use `run_title` for the run, `task_titles` for the selected work and `display_title` for Future rows and recommendations. A null label requires source inspection. Resolve selections with the full title or exact ID.

Resolve the current project and canonical queue from the conversation, registered workspace or installed project. A Director workspace first selects the exact child project through the existing read-only routing. A worktree uses the registered canonical queue.

Run the installed helper with `python3 -B scripts/whats-next.py <project>`. Supply an exact `--orchestration-id` from the active conversation to read a research, planning, decision or review frontier. Supply an exact `--run-id` to inspect a specific controller. A linked worktree can identify the current run through the locator. When multiple unfinished workflows apply, present the exact choices and request a selection. Report unavailable scope or state as a prerequisite.

For an ordinary status question, answer from the helper result once the recorded frontier is available. Use the recorded stop reason and next action for owner-facing obligations. Task declarations describe scope. The returned workflow frontier owns current progress. For an owner decision, present the precise question and consequence. For an external wait, name the recorded condition. Combine the current workflow result with known facts from the current conversation when an operation has no persisted state yet.

## Future

When the selected project has no applicable unfinished workflow, present the top Future tasks with task ID, title, brief description and readiness. The helper returns up to five rows by default. Offer the full view when more rows exist. Pass `--full` for the complete view, and `--task <exact-id-or-title>` to locate a task below the preview. An explicit Future request may accompany a current workflow status.

The projection visits prioritized roots by descending numeric priority and document order for ties. Required dependencies precede the consumer. The highest-priority eligible dependency in the current root frontier comes first. The full view preserves the same ordering as the preview. Claimed or blocked tasks, Pending work and Backlog entries expose prerequisites instead of a runnable position. Open required Pending findings hold the corresponding root. Positions are projections. The selected delivery operation verifies current completion evidence, clarification requirements, plugin holds and claims before admission.

Recommend Work Through Next for an exact eligible next task, or offer the applicable research or prerequisite when no executable task is available. An owner can choose a different exact task, request an exact group or list for Implement All, or request Full Cycle for one task or a group. Honor the ordinary scope and authorization checks before taking any later action. [Task workflow](future-workflow.md)

The helper reads the retained state and returns an overview. Status, full-list and lookup queries create no task, decision, run, checkout, commit or approval.
