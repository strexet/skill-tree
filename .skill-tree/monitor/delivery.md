# Portable Skill Tree monitor

Run the monitor on demand on a trusted local Mac. Use Python 3.11 or newer with SQLite and a private directory on a local filesystem with hard links. The checks cover macOS with Python 3.15.2. Other systems, remote hosts and network drives remain unqualified. No dependencies from pip, agent installation, startup service or project changes are required.

## Build and verify

Use a trusted Skill Tree source checkout at the intended revision. Choose a new filename outside all project roots. Use a physical directory without symbolic links. Build once. Copy only the resulting file to another private location if needed.

```sh
app="$HOME/skill-tree-monitor.pyz"
python3 -I -B .skill-tree/monitor/delivery.py "$app"
python3 -I -B .skill-tree/monitor/delivery.py --verify "$app"
```

Verify every copy before running any command from the archive. Run the verifier from the trusted checkout with the path to the copy. The verifier compares the entire file to a fresh build without executing the copy. A matching digest from an untrusted sender alone gives no assurance. On failure, leave the file closed. Check the source revision, permissions and destination. Build a fresh file under a new name. The builder refuses overwrites.

## Start and stop

Set `app` to the verified path in each new shell. Read the bundled guide offline or start the foreground process from an authorized canonical project root.

```sh
python3 -I -B "$app" --guide
python3 -I -B "$app" "$PWD"
```

For multiple projects pass the physical roots together. Use the main checkout for registered worktrees. Only include projects authorized for every viewer. The following commands show independent alternatives.

```sh
python3 -I -B "$app" "$project_a" "$project_b"
python3 -I -B "$app" "$project_a" --no-chats
python3 -I -B "$app" "$project_a" --director "$director" --run "$first_dr" --run "$second_dr"
```

Open the printed private link on the same machine. The listener binds to IPv4 loopback on a fresh port. Anyone with local access and the key can read the selected projects and stop the process. Never share the link, terminal output or screenshots. Titles, IDs and clipboard contents can be sensitive. The page removes the key from the address bar and keeps the key in tab session storage when available. The server keeps snapshots in memory and writes no access log. Existing project history and host metadata follow separate retention rules.

Press Ctrl+C or confirm shutdown with the power button. Shutdown invalidates the link for all viewers and leaves agents running. Close the tabs and clear sensitive terminal or clipboard contents. Closing a tab alone leaves the process running. Restart for a new key, changed project list, Director selection or host profile.

## Read the desktop

- `Обзор` groups active local chats separately from open Skill Tree runs. Two Codex chats and two Claude Code chats can share a single project and have only one registered run. Choose a chat to focus the team in `Агенты`. Confirmed children appear under the parent. Missing relationships stay unknown.
- `Очередь` includes Ready and Pending tasks. Checkboxes select IDs for copying. Click a title to recheck ownership. Only a verified active assignment opens the worker. A chat name alone cannot identify a task or the provider for a run.
- `События` and `История` request scoped events and outcome pages on demand. Gaps can reflect missing records, size limits or a changed source. Reload the selected page after changes. The portable command has no verified usage index and provides no inferred token counts or prices.
- For Director teams pass the registered workspace and each full run ID. Every selected project needs a matching status grant and project binding. Check the workspace, run selection and permissions when assignments are missing.

## Refresh and recover

Opening the page, changing projects, pressing `Обновить` and following a task request snapshots. No background polling runs. If a snapshot fails, treat remaining rows as stale. Check the physical path, local read permissions and queue availability. Retry after concurrent writes settle. Restart after an update or a lost key.

By default the launcher checks local chat status on each observation. Use `--no-chats` to skip both host readers. The monitor never needs transcripts, credentials, hooks, provider requests or extra model tokens.

- Codex uses `CODEX_HOME` or `~/.codex` and requires turn lifecycle records in `thread_history_1.sqlite` plus thread metadata in `state_5.sqlite`. Only active turns with recent updates qualify. A silent turn can disappear after 30 minutes. A crash can leave a recent record until expiry.
- Claude Code uses `CLAUDE_CONFIG_DIR` or `~/.claude`. Interactive status records under `sessions` must match the project and a live process start time. A bounded local `/bin/ps` check validates process identity. Agent metadata under `projects` supplies confirmed links.
- Check the profile and working directory if a busy chat is missing. Local checks used bundled Codex 0.178.0-alpha.5 and Claude Code 2.1.339 with a loopback test responder. Codex CLI 0.136.0 lacked the required turn store. Missing, changing or unsupported records limit coverage. Each provider has a 32 chat cap. Remote and browser sessions may have no local evidence.

## Cost and removal

A stored archive performs no work. Manual refresh reads existing local state. Earlier source measurements with four runs and 1,006 headers used about 0.92% of one core across five refreshes in a minute after table reuse. The measurement excluded host readers. Delayed storage raised median writer CPU by 4.93% in a separate trial. Concurrent writers, cold disks and large histories have no general performance guarantee. Leave the monitor stopped during sensitive measurements.

To update, build and verify a different filename before stopping the old process. Start the new file with the same project arguments. For rollback stop the new process and start the previous verified file. For removal stop the process, check the selected filename and delete only the archive. No project cleanup is needed.

```sh
rm -i "$app"
```
