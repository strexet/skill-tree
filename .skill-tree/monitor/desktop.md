# Desktop monitor

Start the local workspace from a trusted source checkout. Supply one or more authorized physical project roots. For a registered worktree use the canonical checkout as the project argument.

```sh
python3 -B .skill-tree/monitor/serve.py "$PWD"
python3 -B .skill-tree/monitor/serve.py "$project_a" "$project_b"
```

Open the private loopback link printed by the foreground process. Keep the link out of chat, issue reports and shared logs. The page removes the credential from the address bar and uses tab-scoped session storage for reloads when available. Choose a project in the header. Each selection is limited to the [startup list](access.md). Titles can contain private text.

Use the power button and confirm shutdown or press Ctrl+C in the terminal. The action stops the monitor and invalidates the link for every viewer. Skill Tree continues running. Closing a tab alone leaves the foreground listener idle. No installation, agent changes, background polling, browser extensions or provider credentials are needed.

## Reading the desktop

The five tabs use Russian labels in the following order.

- **Overview** shows open sessions, project totals and task headers. One open run gets a single card. A second run reveals a selector and a scrollable overview. More runs share the same project snapshot. Select a card to restrict the task panel. Choose **Back to sessions** to return. The summary always covers the project.
- **Queue** shows the whole project with status filters and search by title, task ID or run ID. Hover over a short ID for the full ID. The Ready filter includes tasks in progress. The chart splits active tasks from the remaining Ready tasks. Only matching claims, progress, phase and current task can produce a spinner.
- **Agents**, **Events** and **History** describe gaps in the current snapshot. The workspace supplies no inferred agent tree, history, cost, logs or Director activity. The standalone [six-scenario example](../examples/monitor/index.html) stays separate.

The run registry supplies session identity. Trusted integrations can pass direct run-scoped [HostEvidence](identity.md) records to `create_server(roots, hosts=records)`. The command-line launcher has no such feed. An unknown provider stays unknown. No session inherits another session's provider.

Open, change project or press **Refresh** for a [manual snapshot](updates.md). A successful refresh preserves the selection, filters, scroll position and layout within the project. If the inspected run disappears, the last confirmed rows remain visible as a snapshot until explicit navigation. Disappearance alone cannot prove success. No other session takes over the selection. A failed refresh displays stale data without active indicators. Failure before the first observation leaves the project empty. Use **Retry** after recovery. Hiding the document interrupts a pending browser read and pauses animations.

Drag the dotted grip to another panel or activate the grip by keyboard to swap with the next panel. Drag a separator or use arrows, Home and End on a focused separator. Double-click a separator for the default split. Expand and restore with the corner button. Reset the desktop with the circular arrow near the heading. Narrow screens stack the panels. The system reduced-motion setting replaces spinning indicators with dots.

## Reproduce the checks

Use Python 3 and Node.js for the local suite. The optional browser check uses a separately installed Playwright module and browser binaries. Set `PLAYWRIGHT_MODULE` to an external module directory when needed. Use `BROWSER_EXECUTABLE` for a matching isolated engine or leave the variable unset for Playwright's own browser. An existing `MONITOR_OUTPUT` directory enables synthetic screenshots.

```sh
python3 -B .skill-tree/tests/test-monitor-desktop.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-desktop.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-desktop.cjs
```

The check launches a local server over two disposable projects. Fixtures include matching run IDs under different queue IDs and synthetic provider evidence. The test drives 0, 1, 2, 4 and 6 open runs, retirement, recovery, project switching, filters, keyboard and pointer controls, narrow layout, simulated hiding, reduced motion and confirmed shutdown.

Each timing case uses five bursts of five atomic writes to a 100-task index. The test driver requests one snapshot 500 ms after the first write. The manual column measures from the scripted button action through two animation frames. Oldest and newest include the simulated wait from the respective write. Values include browser automation overhead. With five samples the nearest-rank p95 is the maximum. The driver checks every final title and run count. The trial does not qualify production subscriptions, remote providers, slow disks or concurrent real writers. Continuous refresh stays disabled pending the [performance and quality checks](../examples/monitor/baseline.md).
