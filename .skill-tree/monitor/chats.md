# Project chats

Start the [local monitor](desktop.md) in a trusted checkout. Select the physical project root. Open the private link and press **Refresh** after starting or finishing a turn. Restart the monitor after a source update. The second command skips all chat sources.

```sh
python3 -B .skill-tree/monitor/serve.py "$PWD"
python3 -B .skill-tree/monitor/serve.py "$PWD" --no-chats
```

**Overview** counts active chats and registered workflow runs separately. A research chat can have no task. A run can remain open after the chat stops. Select a chat to focus the matching card in **Agents**. Select a workflow to inspect tasks. Chat names can contain private text. Keep the link and screenshots private.

## What appears

| Source | Admission | Team evidence |
| --- | --- | --- |
| Codex | Latest local turn in progress, no completion time and recent thread activity | Open spawn links to unarchived agents in the same project |
| Claude Code | Interactive busy, waiting or blocked session with a live process and matching start time | Agent metadata under the exact session with valid parent and depth |
| Core | Open run registry entry | Task reservations and current work evidence |
| [Director](sessionmap.md) | Explicit workspace and run selection with a matching project grant | Confirmed assignments and supervision records |

A chat can appear with zero known agents. A missing parent never becomes a guessed relationship. Codex reports the latest turn for each open agent. A completed turn leaves the agent idle. Claude Code reports completion only with an explicit finished flag. Missing flags leave the state unconfirmed. The monitor never assigns a task, run provider, event or token count by matching names, projects, times or the number of open chats. [Run attribution](identity.md), event scopes and [task usage](usage.md) still require separate evidence.

## Source and privacy limits

The default command performs local reads on opening, project selection and explicit observations such as refresh and task navigation. No background scan, recurring network request, hook, new workflow event or provider request runs. The observer never loads a transcript, prompt field, raw item, log or credential. Only provider keys, opaque chat keys, filtered names, states, counts and confirmed child lists reach the browser. The desktop uses a short opaque label for an unnamed chat.

- Use the selected physical path or a verified registered worktree with a matching Git backlink and queue identity. Merely sharing a directory name or repository URL gives no match. The reader checks up to 32 slots under the local Git directory.
- Codex uses `CODEX_HOME` or `~/.codex`. The read-only SQLite projection selects thread metadata and spawn edges from `state_5.sqlite` and only lifecycle fields from `thread_turns` in `thread_history_1.sqlite`. A turn must have status `inProgress`. Thread updates older than 30 minutes or more than one minute ahead suppress activity. A silent long turn can drop out and an abrupt crash can leave a recent open record until expiry. The reader considers up to 128 recent user threads per root and caps SQLite work. No title or first message fallback runs.
- Claude Code uses `CLAUDE_CONFIG_DIR` or `~/.claude`. The reader filters up to 128 small status records under `sessions` by working directory and session identity. One bounded local `/bin/ps` request checks only the matching process IDs and start times with a 250 ms timeout. A status timestamp must fall within the process lifetime with one minute of clock tolerance. A second read rejects changed records. Only explicit user names qualify. Agent records come from `projects` under the encoded working directory and exact session ID. The reader considers up to 1,024 entries and 64 recent `agent-*.meta.json` files per session. Each status or metadata file has a 16 KiB limit.
- Each provider has a 32 chat limit. Codex has a shared budget of 64 agents. The maximum tree depth is eight. Missing, unsupported or incomplete sources show a separate notice. A new snapshot retries each source independently. A failed project observation suppresses current activity.
- Local formats vary by product and version. The checks cover macOS with Python 3.15.2. The SQLite reader needs Python 3.11 or newer. A remote chat, browser-only session, older build or different profile can lack the required local records. The observer assumes cooperative local writers and cannot prove that a status remains current after a read.

For a trusted Python integration pass `chats=ChatSources()` to `create_server`. The library default omits host reads. Additional trusted callbacks supplied in `ChatSources(extra=...)` receive the verified roots and return a list of `Chat` records plus a partial coverage flag. Each callback must verify current membership and provide parent-first `Agent` records. The browser cannot supply a callback or path.

## Verification

Run the following checks from the repository root with the [desktop test dependencies](desktop.md).

```sh
python3 -B .skill-tree/tests/test-monitor-chats.py
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-chats.cjs
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-chats.cjs
node .skill-tree/monitor/check-impact.cjs --windows
```

The automated launcher and browser checks use disposable host records. Cases include identical IDs across providers, no workflow, selected Director teams, concurrent chats, nested agents, a closed child, stale evidence, recovery and a 1,001 row table. Unchanged rows retain the existing DOM. A real title change replaces the table.

A separate local exercise ran the bundled Codex CLI 0.178.0-alpha.5 and Claude Code 2.1.339 against a loopback test responder. Both chats appeared during the request. Both disappeared after success and after an injected error. A repeat with two clients per provider showed all four active sessions followed by zero after four successful exits. A real Codex desktop chat remained visible during and after a temporary Claude Code request on the same project. Standalone Codex CLI 0.136.0 lacked the required lifecycle store. No paid model response or billing data entered the exercise.

Across 24 manual reads on one local project the two host readers took a median of 4.2 ms and a maximum of 8.8 ms rounded up. The standard Chromium window with four registered runs, 1,006 rows and five unchanged refreshes in one minute used 0.92% of one core after table reuse. The earlier measurement reached 3.24%. The standard window isolates workflow rendering without host sources. A single sample cannot establish a general performance bound or qualify continuous refresh.
