# Desktop monitor

Use the [portable build and verification guide](delivery.md) or start the local workspace directly from a trusted source checkout. Both launch methods use the same foreground server and desktop. Supply one or more authorized physical project roots. For a registered worktree use the canonical checkout as the project argument.

```sh
python3 -B .skill-tree/monitor/serve.py "$PWD"
python3 -B .skill-tree/monitor/serve.py "$project_a" "$project_b"
```

The launcher includes [local Codex and Claude Code status](chats.md) by default. Add `--no-chats` to skip host metadata. Restart the server after changing the source checkout.

Open the private loopback link printed by the foreground process. Keep the link out of chat, issue reports and shared logs. The page removes the credential from the address bar and uses tab-scoped session storage for reloads when available. Choose a project in the header. Each selection is limited to the [startup list](access.md). Titles can contain private text.

Use the power button and confirm shutdown or press Ctrl+C in the terminal. The action stops the monitor and invalidates the link for every viewer. Skill Tree continues running. Closing a tab alone leaves the foreground listener idle. No installation, agent changes, background polling, browser extensions or provider credentials are needed.

## Reading the desktop

The five tabs use Russian labels in the following order.

- **Overview** shows local project chats above open workflow sessions, project totals and task headers. Choose a chat to inspect the corresponding team. The two counts can differ. One Core run gets a single card. One Director run opens a map. A second run reveals a selector and a scrollable overview. More runs share the same project snapshot. Select a workflow card to restrict the task panel. Choose **Back to sessions** to return. The summary always covers the project.
- **Queue** shows the shared project inventory or the selected session. Search by title, ID, parent Pending ID, owner, topic or batch. Ready includes reserved and active tasks. A confirmed claim marks a taken task. A spinner requires current work evidence. A task may belong to several batches. Missing group keys remain separate.
- **Agents** shows the available chat teams and [selected Director teams](sessionmap.md). Host links establish membership. Director assignments identify workflow peers and tasks. A chat without confirmed children still appears.
- **Events** selects all open sessions, one run, one verified agent with confirmed children or one exact task across transfers. Press **Show events** to read the selected page. Session and agent details also open the matching scope directly.
- **History** loads recent outcomes on request. Select a row to inspect checks, limitations and the timeline. Use the earlier records button to extend coverage. The standalone [six-scenario example](../examples/monitor/index.html) stays separate.

Click a title for one new observation. The desktop checks the full owner and session before navigation. Only an unchanged, unambiguous active attempt opens a worker. A known run without a matching worker opens at the session level. Release, reassignment, missing evidence and promotion show details. Choose a promoted task explicitly. Use the return button to restore the prior filters, scroll position and selection of remaining tasks. Session selection never writes to the queue.

Use ID buttons to copy full identifiers. Queue checkboxes only select IDs for copying. Selection survives filtering and deduplicates tasks across batches. Group actions copy the exact key or the visible member IDs. A denied clipboard request opens a manual selection. Switching projects clears local selections.

The run registry supplies session identity. Trusted integrations can pass direct run-scoped [HostEvidence](identity.md) records to `create_server(roots, hosts=records)`. The command-line launcher reads chat status separately and has no direct run attribution feed. An unknown provider stays unknown. No session inherits another session's provider.

Open, change project or press **Refresh** for a [manual snapshot](updates.md). Each refresh reads the project and enabled host sources again. The desktop updates the read time and records the returned revision. When two current snapshots have the same content, the desktop can keep the existing panels, focus and animations across revisions. A change to a team or provider coverage reaches the desktop even when the queue revision stays the same. Unchanged task rows retain the existing table when only chat status changes.

The desktop preserves session selection, filters, scroll position and layout within the project. A host child selection expires on refresh because another child can occupy the same position. Director workers have verified keys. Events and history use independent reads. If the inspected run disappears, the last confirmed rows remain visible as a snapshot until explicit navigation. Disappearance alone cannot prove success. No other session takes over the selection. A failed refresh displays stale data without active indicators. Failure before the first observation leaves the project empty. Use **Retry** after recovery. Hiding the document interrupts a pending browser read and pauses animations.

Drag the dotted grip to another panel or activate the grip by keyboard to swap with the next panel. Drag a separator or use arrows, Home and End on a focused separator. Double-click a separator for the default split. Expand and restore with the corner button. Reset the desktop with the circular arrow near the heading. Narrow screens stack the panels. The system reduced-motion setting replaces spinning indicators with dots.

### Work map

**Work map** follows the [approved example](../examples/monitor/index.html). Choose **Diagram** for the root and connected cards or **List** for a compact view. Overview shows a map for each chat with verified children. Select a Director from multiple runs to see that map. **Agents** shows teams together. The root opens the related session or switches between the project and the selected team. Selecting a card highlights the matching branch and shows available details.

- A Director root uses the recorded objective. A lane shows the assigned task, area, provider and confirmed parent when available. Choose the agent or task events from the selected assignment.
- A local chat root uses the provider and safe display name. Nested cards identify roles and direct parents. Host positions expire on refresh. Local chat membership alone supplies no workflow ID, task, prompt, event stream or progress fraction.
- A moving avatar and spinner mark reported work. An active supervisor or one that has picked up a team with a running child shows the control symbol. A question marks waiting. Sleeping letters indicate idle. Completion has a static check. Pickup without progress, stale evidence and unconfirmed states show no work animation. The legend counts agents per team.
- The viewer aligns connectors with card centers after layout changes. The map animates the visible snapshot until the next observation. Motion makes no requests and verifies no new progress. Hidden pages pause motion. System reduced motion disables animation. See the [cost study](impact.md).
- Scrolling past an avatar or status pauses the hidden indicator even if a card edge remains visible. A connector keeps moving while the middle crosses the panel, including when both cards are outside the view. A fully clipped connector pauses once the entire outline leaves the panel. Returning brings the highlight back into phase with the map.

## Reading previous work

The authenticated loopback endpoint `POST /history/p1` uses the selected project handle and a small `X-Monitor-View` JSON header. The request names a view and existing identifiers or returns an opaque cursor. The browser cannot supply a path or byte offset. Project switches clear the selection. Changes to source generations invalidate continuations. Reload the selected page after a rejection.

The [event reader](events.md) keeps each source sequence with the owning run. The combined view groups sources without claiming a global order. A task view follows exact task records across matching runs. Available timestamps use local display time. Each history request reads up to 256 KiB from the end of the remaining ledger and returns up to 40 complete rows. Oversized lines and incomplete tails leave visible gaps.

A duration needs a matching completion reference, one ordered start, one matching completion, continuous coverage and valid UTC timestamps. Load earlier events until coverage reaches the start of the run. The elapsed interval includes waits once. Agent pickup to verified submission and check preparation to receipt remain separate. A missing duration never falls back to the run clock. The view omits costs, raw logs, prompts and limitation text. The limitation count comes from the outcome.

## Comparing tasks

The comparison panel ranks the loaded results of the selected project. Open a row for the task timeline and return with **Back to comparison**. Loading earlier history extends the sample. The counts distinguish the selected sample, confirmed values and missing values. A confirmed zero stays in the ranking. Only known values set the scale. An empty bar represents a confirmed zero. Values without evidence stay outside the ranking and remain accessible in the history list.

Choose **Calculate time** to verify elapsed intervals on demand. One action requests at most four sequential pages through the same authenticated history endpoint. Each request covers up to 32 applied events for one run and retains the [event byte limits](events.md). Results from the same run on one history page share a scan. Large runs can require **Continue calculation**. Opening a task can also establish the interval. History loads and metric switches start no automatic event reads. Expired selections require a reload.

The scoped commit writer records result time before saving a Git attempt. The clock accepts an intervening event only when the adjacent preparation, closure and ledger prove the same attempt. The result timestamp must fall after the preceding event or at the same instant. Task detail and comparison use the same proof.

The standalone server has no source of task token totals. A trusted host can pass a mapping of canonical project paths to prebuilt [usage indexes](usage.md) as the optional `usage` argument of `create_server`. A closed run must confirm the exact task and outcome. The token control requires at least one eligible result. Task details show fresh input, cache writes, cache reads and output. Provider selection uses only single-provider evidence from the matching measurement. Token volume measures neither price nor quality.

## Reproduce the checks

Use Python 3 and Node.js for the local suite. The optional browser check uses a separately installed Playwright module and browser binaries. Set `PLAYWRIGHT_MODULE` to an external module directory when needed. Use `BROWSER_EXECUTABLE` for a matching isolated engine or leave the variable unset for Playwright's own browser. An existing `MONITOR_OUTPUT` directory enables synthetic screenshots.

```sh
python3 -B .skill-tree/tests/test-monitor-delivery.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-delivery.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-delivery.cjs
python3 -B .skill-tree/tests/test-monitor-desktop.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-desktop.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-desktop.cjs
python3 -B .skill-tree/tests/test-monitor-graph.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-graph.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-graph.cjs
python3 -B .skill-tree/tests/test-monitor-motion.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-motion.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-motion.cjs
python3 -B .skill-tree/tests/test-monitor-navigation.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-navigation.cjs
python3 -B .skill-tree/tests/test-monitor-events.py
python3 -B .skill-tree/tests/test-monitor-history.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-history.cjs
python3 -B .skill-tree/tests/test-monitor-usage.py
python3 -B .skill-tree/tests/test-monitor-comparison.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-comparison.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-comparison.cjs
```

The check launches a local server over two disposable projects. Fixtures include matching run IDs under different queue IDs and synthetic provider evidence. The test drives 0, 1, 2, 4 and 6 open runs, retirement, recovery, project switching, filters, keyboard and pointer controls, narrow layout, simulated hiding, reduced motion and confirmed shutdown.

Each timing case uses five bursts of five atomic writes to a 100-task index. The test driver requests one snapshot 500 ms after the first write. The manual column measures from the scripted button action through two animation frames. Oldest and newest include the simulated wait from the respective write. Values include browser automation overhead. With five samples the nearest-rank p95 is the maximum. The driver checks every final title and run count. The trial does not qualify production subscriptions, remote providers, slow disks or concurrent real writers. Continuous refresh stays disabled pending the [performance and quality checks](../examples/monitor/baseline.md).
