# Monitor resilience checks

Run the [reader checks](../tests/test-monitor-resilience.py) from a trusted source checkout. The [desktop exercise](check-resilience.cjs) requires a local Playwright module and matching browser binaries.

```sh
python3 -B .skill-tree/tests/test-monitor-resilience.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-resilience.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-resilience.cjs
```

Set `PLAYWRIGHT_MODULE` to the local module path for an external installation. Set `MONITOR_OUTPUT` to an existing private directory for optional screenshots. The fixture starts a disposable loopback server and a separate browser context. The launch link contains a private credential.

## Session changes

The [six examples](../examples/monitor/index.html) share a project with four preselected Director records. Selection stays fixed. Explicit refresh changes the visible count from zero to one, two, four, two, one and zero. New Director records outside the selection require a new launch. The [desktop](desktop.md) has no discovery or periodic refresh.

| Example | Check |
| --- | --- |
| Request | A pinned objective appears before the child starts. |
| Work | Confirmed progress enables the activity indicator. A reserved Ready task remains still. |
| Nested work | A supervisor and two workers share a branch. Separate teams use the same worker name. |
| Waiting | A question, a waiting worker and a paused run coexist with independent work. |
| New task | A new Pending row joins a thousand existing Pending rows. Missing group keys remain absent. |
| Completion | The last two sessions leave first. A focused session retains a static snapshot until navigation back to the overview. |

The combined [event feed](events.md) follows open sessions. Explicit task history retains verified events from closed runs. Repeated sequence numbers within a run or missing sequence evidence prevent confirmed duration. Equal sequence numbers across separate runs remain independent.

## Evidence limits

The checks use synthetic Codex, Claude Code, Gemini CLI and local host records. Missing worker evidence leaves the provider unknown. Separate projects reuse task IDs. Replacement of the outcome ledger and server restart invalidate earlier detail links. Confirmed zero usage stays distinct from missing usage.

A partial queue suppresses current activity. An expired worker loses the activity indicator. A subsequent valid refresh restores the verified state. The reader checks compare source bytes before and after viewing. Repeated unchanged snapshots avoid content reads. The browser checks bound requests during idle intervals. Live provider launches, billing and sustained workflow overhead require separate evidence.
