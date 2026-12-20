# Read a project snapshot

Use the source checkout with Python 3 to inspect trusted local projects on demand. The command prints private queue metadata to standard output. Keep the output local.

```sh
python3 -B .skill-tree/monitor/snapshot.py "$PWD"
python3 -B .skill-tree/monitor/snapshot.py "$project" "$linked_checkout" --director "$director"
python3 -B .skill-tree/monitor/snapshot.py "$project" --detail "$queue_id" "$task_id"
```

Pass explicit, physical project roots. A registered linked checkout resolves through the Git backlink and runtime locator. The reader groups aliases by canonical queue ID. With `--director` the reader also checks local Git identities and returns status-enabled areas for the selected queues. Registry entries cannot add projects to the selection. Area labels describe a shared queue and do not assign individual tasks to an area. Unregistered schema 2 roots use separate local keys.

In Python, import `Reader` from `snapshot.py`. Keep one instance per fixed selection and call it serially.

```python
reader = Reader([project, linked_checkout], director=director)
frame = reader.refresh()
if frame["status"] == "current":
    queue = frame["queues"][queue_id]
    active_ids = list(queue["runs"])
    owner_id = queue["claims"].get(task_id)
    selected = reader.refresh(detail=(queue_id, task_id))
    if selected["status"] == "current":
        print(selected["detail"])
```

- Each queue has one list of task headers, open runs keyed by run ID, claims keyed by task ID and projected task progress. Use the same map for zero, one or several runs. A run represents a Core workflow. The Core reader has no chat source. The [desktop launcher](chats.md) reads local chat status independently, including work outside the queue. A claim identifies a reservation and does not prove execution.
- A queue key includes both file generations and available run revisions. A progress-only publication can leave Markdown unchanged. Unchanged files reuse the last parsed projection. A changed index costs a complete JSON decode, including any embedded historical records. The reader never scans external history.
- Header reads check file identities and transaction markers before and after the observation. Header reads trust the published index. Only `detail` reads Markdown, checks the normalized SHA-256 against the index and verifies the selected heading and ID. A missing task returns null. A failed verification invalidates that generation for subsequent header reads.
- If any selected input is busy, missing, inconsistent or changes during the read, the whole selection returns `stale` with the last good queues and a reason. Without an earlier frame the result is `unavailable`. Neither case includes task text. Try again on the next explicit request. A fresh CLI invocation has no memory and exits 1 on unavailable input. Recreate the reader after intentionally changing a project binding.
- The local reader assumes cooperative writers. An optimistic read cannot certify arbitrary file edits, provide isolation against hostile filesystem changes or guarantee freshness after return. The reader takes no writer lock and performs no recovery, network calls, background refresh or agent reporting. The offline HTML example stays independent.

## Reproduce the checks

```sh
python3 -B .skill-tree/tests/test-monitor-snapshot.py
python3 -B .skill-tree/monitor/measure.py
python3 -B .skill-tree/monitor/measure.py --long-history
python3 -B .skill-tree/monitor/measure.py --blocks 9 --steps 10
```

The tests include four actual Core controllers in temporary linked worktrees. The measurement harness uses synthetic queues and the [baseline](../examples/monitor/baseline.md) writer in separate processes. The harness rotates two disabled controls and one manual read per synchronized wave. Writers start after the index copy, racing the decode and consistency check. Writer times exclude setup and the copy. A racing read may be unavailable or stale. Each trial checks a separate final read after the burst against the last publication. The memory peak includes fixture setup in the parent process.

### Local observations

On macOS with Python 3.15.2, the three series produced 2,898 writes including controls. Each cell shows the change in median writer wall time relative to the midpoint of both disabled controls. The last column gives the highest per-group p95 of the post-burst read.

| Index and waves per arm | One writer | Two writers | Four writers | Read p95 |
| --- | ---: | ---: | ---: | ---: |
| 189 kB, 24 | +5.23% | −3.28% | −0.51% | 1.452 ms |
| 189 kB, 90 | −0.60% | +0.79% | −0.87% | 1.421 ms |
| 4.28 MB, 24 | +0.07% | −0.64% | +0.31% | 8.340 ms |

Writer bytes matched in each group and all 63 final reads matched the last generation. The single-writer increase in the first series was 0.325 ms and did not repeat. Tail costs still varied. With two writers in the repeat, p95 writer CPU rose 24.47% and p95 lock hold time rose 19.74%. With four writers and the large index, p95 lock wait rose 2.33 ms. The local trials do not establish a universal overhead bound or qualify unattended refresh. Leave continuous updates disabled.

## Global monitor command on macOS

Use a trusted, persistent Skill Tree checkout and Python 3.11 or newer. From the checkout root, create a user-level link once. The command below leaves an existing executable in place. Keep the checkout at the same path.

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/.skill-tree/monitor/skill-tree" "$HOME/.local/bin/skill-tree"
```

Include `$HOME/.local/bin` in the shell search path. For example, add `export PATH="$HOME/.local/bin:$PATH"` to the shell profile if needed. Run the command from a project or a subdirectory. Discovery stops at the nearest Git or Skill Tree root. Pass the main checkout explicitly for a linked worktree. Explicit paths select only the listed projects.

```sh
skill-tree monitor
skill-tree monitor "$project_a" "$project_b"
skill-tree monitor --no-open --no-chats
```

Safari opens the private loopback page on macOS. The monitor stays in the foreground until Ctrl+C or shutdown from the page. A failed launch or `--no-open` prints a private link for manual use. Keep the link out of logs, chat and screenshots. The existing [desktop options](desktop.md) apply. Direct Python and portable launches continue to print a link.

To remove the command, run the following from the original trusted checkout. The guard checks the link target before removal.

```sh
tool="$HOME/.local/bin/skill-tree"
[ "$(readlink "$tool")" = "$PWD/.skill-tree/monitor/skill-tree" ] && unlink "$tool"
```

### All registered projects

List trusted Director roots once in `~/.config/skill-tree/directors.json`. Use a JSON array of absolute physical paths. Each root contains `.skill-tree/director/registry.json` and `.skill-tree/artifacts/director/local-bindings.json`. Include the hidden coordinator directory for a shared workspace. Keep this file local and private.

```json
[
  "/Users/me/Projects/my-director",
  "/Users/me/Projects/team/.skill-tree/.director"
]
```

Run the global command from any directory.

```sh
skill-tree monitor --all
skill-tree monitor --all --no-open --no-chats
```

Each launch reads the current registries and local bindings. Listing a Director also selects the Director’s own canonical queue when present. A workspace at `team/.skill-tree/.director` appears as `Director · team`. Registry-only Directors contribute registered projects as before. A missing or invalid coordinator locator cannot hide valid child projects. Discovery checks file metadata without opening task files.

Only areas granting `status` with a matching physical Git directory and canonical queue locator qualify. An explicit area declaration for the coordinator queue retains the same access checks. The first valid registration for each queue ID wins in configuration order. The terminal identifies skipped Directors by position, starting at 1. Check missing directories, permissions and [stale bindings](../documents/director-workflow.md) before restarting. An empty selection stops before browser launch.

Trust every listed Director to select the projects visible in the monitor, including projects added later. Restart to pick up changes. The monitor never scans the disk or polls registries. Use explicit project paths for unregistered projects or a single Director run. The `--all` option excludes positional paths, `--director` and `--run`.
