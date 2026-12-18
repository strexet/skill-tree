# Session map

Open a registered Director workspace and a physical project from the command line. Supply each selected Director run ID in full. Repeat the run option for simultaneous sessions on the same project.

```sh
python3 -B .skill-tree/monitor/serve.py "$project" --director "$director" --run "$first_dr" --run "$second_dr"
```

The default desktop shows Core runs and [local provider chats](chats.md). The two Director options add verified teams, dispatches and worker assignments. A selection remains fixed for the process lifetime. Restart the monitor to change the Director selection. Each selected project needs a matching status grant, queue, Git identity and physical binding. Browser requests cannot specify paths or additional runs. Protect the private loopback link. Titles, unit names and task IDs may be sensitive.

The [session projection](sessions.md) checks pinned plans, objectives, dispatch receipts, claims and attempt generations. A Director card replaces a Core card only for a verified child. Other Core sessions remain separate. The Agents tab compares selected teams. Open a card and switch between cards and a list. Select a worker to inspect the assignment alongside peers. Unknown providers stay unknown unless a trusted caller supplies scoped host evidence. A Director provider never labels a worker automatically.

Pickup, progress and verified completion have separate states. A worker spins only with current claim and progress evidence. The first pickup time and subsequent heartbeats cannot advance a progress bar. No verified check denominator is available here. No percentage is shown. Busy, missing or changing inputs suppress current activity. Timeouts use the observation time. No timer changes an old snapshot into a live feed.

Only explicit snapshots read the selected files. The cache keeps one generation and checks versions on every observation. A changed Director record requires decoding the whole selected JSON file, which may contain a long timeline. The Director projection requires no timeline scan, log tail, repository discovery, process inspection, writer lock, provider API or extra model turn. The separate Claude Code chat reader checks the start times of selected processes.

## Reproduce

Run the Python tests and the optional browser exercise from the source checkout. Provide a locally installed Playwright module and browser engine as described in the [desktop guide](desktop.md). The exercise uses an isolated fixture and browser context.

```sh
python3 -B .skill-tree/tests/test-monitor-sessionmap.py
node .skill-tree/monitor/check-sessionmap.cjs
```

## Local sample

A disposable project had 250 pending tasks plus one task per Director. The first team included a coordinator and two workers. For each configuration, 80 warm Python observations included projection and JSON serialization. Local medians for 1, 2, 4 and 6 sessions were 2.38, 2.73, 2.82 and 3.31 ms. Six sessions used 23 cold file reads and zero repeated content reads for unchanged inputs. Metadata checks still run. Core alone with grouping took 1.69 ms at six sessions. The plain ungrouped response took 1.28 ms.

The measurements exclude disk contention, HTTP, rendering, service startup and external providers. No measurement qualifies continuous refresh or sets a threshold for another machine.
