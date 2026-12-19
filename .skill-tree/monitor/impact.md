# Monitor impact study

**Keep continuous refresh disabled.** The [desktop](desktop.md) still takes explicit snapshots. The [baseline limits](../examples/monitor/baseline.md) apply unchanged. The study measures the integrated reader and browser with synthetic host records. The project workflow has no dependency on the study.

## Motion between snapshots

A large map can stay on screen while a whole stroke sits outside the panel. The viewer observes the bounds of each active link and the stationary containers for avatar and status motion. A visible middle segment keeps moving even with both endpoints outside the panel. Returning highlights follow the map clock. The observer runs on visibility changes with no animation loop in the application.

The [motion check](check-motion.cjs) uses a [mixed project](../tests/test-monitor-cpu.py) with 1,006 headers, four runs and Codex and Claude Code records with two children each. For the long link case, replace the first team with 26 top-level agents, only the first working. Filter Pending to remove task spinners. Scroll the cards by 68% of map height to move the active stroke 310 pixels above the panel. Use 22% to see a crossing segment.

The local measurements used isolated Chromium 159 at 1440 × 940 on Apple M1 Max with Metal compositing. The control uses the desktop from PR #144. After settling, sample process CPU time at both ends of each window. Divide by elapsed time for percentages of one core. The combined column includes the reader and all browser processes, including the renderer and GPU process. All windows had zero requests and zero index or history reads. The single-spinner control paused all other animations in the probe.

| View | Seconds | Reader | Renderer | Combined |
| --- | ---: | ---: | ---: | ---: |
| Source, clipped link before | 60.0 | 0.0005% | 28.58% | 29.40% |
| Source, clipped link after | 60.0 | 0.0005% | 0.24% | 0.28% |
| Source, one spinner before | 60.0 | 0.0003% | 2.11% | 4.93% |
| Source, visible before | 60.0 | 0.0004% | 3.28% | 7.60% |
| Source, visible after | 60.0 | 0.0004% | 3.59% | 8.26% |
| Portable, visible after | 60.0 | 0.0005% | 3.58% | 8.27% |
| Portable, reduced motion after | 60.0 | 0.0006% | 0.24% | 0.28% |
| Portable, simulated hidden tab after | 5.0 | 0.0032% | 0.31% | 0.54% |

Eight additional pairs used the same browser and alternated the order of the two desktops. Each window covered 7.5 seconds of the visible graph after settling. Median combined CPU was 8.65% before and 8.05% after. The paired bootstrap 95% interval with 10,000 resamples for the difference of medians was -1.08 to +0.05 percentage points. The interval spans zero. The trials cannot establish a change in visible CPU.

**The 1% active target remains unmet.** The large saving applies to the clipped stroke. Continuous visible movement alone exceeded the target on the test machine. System reduced motion and a simulated visibility event provide controls. Neither measurement qualifies operating system suspension, live provider cost or writer performance. The manual refresh policy and approved animation periods remain unchanged.

## Large manual snapshots

The [desktop](desktop.md) still requests a complete fresh observation. The browser compares current payloads without the queue revision before deciding whether to reuse panels. A new revision alone can leave all content identical. A changed chat, nested worker, coverage flag or assignment under the same revision forces normal rendering. Host child inspection and open journals retain separate refresh behavior. The loading rule now affects SVGs inside the refresh toolbar. Hiding the page pauses the animation targets without styling the whole task table.

On macOS with isolated Chromium 159 at 1440 × 940, the [refresh probe](check-refresh.cjs) used 1,006 task headers, four runs and Codex and Claude Code records with two children each. A warm-up preceded 20 explicit reads of equivalent republished data. Eight pairs alternated the order of the previous desktop and the optimized build. System reduced motion isolated refresh work. The table shows medians of the eight run means. Each pair improved on all three time metrics.

| Per refresh | Previous desktop | Optimized desktop |
| --- | ---: | ---: |
| Browser main-thread work | 16.33 ms | 11.12 ms |
| Style recalculation | 4.82 ms | 0.68 ms |
| Layout | 0.67 ms | 0.21 ms |
| Child-list mutations inside the desk | 13 | 0 |

Style and layout are parts of the main-thread measurement. Each pass still made 20 snapshot requests. A separate control alternating three and four runs triggered panel changes on every update. Chromium and WebKit checks cover a host-only update at the same queue revision, a task change, stale data and recovery. The [graph checks](check-graph.cjs) exercise both stable Director and snapshot-local host selections.

### Complete viewer cost

The **1% active target remains unmet**. Separate windows used the same mixed project with five explicit refreshes 12 seconds apart. Each window recorded five requests and five index reads. Figures include the browser process group and reader as percentages of one CPU core. Some isolated processes shared the test machine concurrently. The samples describe local costs and cannot establish a stable foreground improvement.

| Chromium rendering mode | Source | Portable |
| --- | ---: | ---: |
| Apple M1 Max with Metal compositing | 5.11% | 5.23% |
| Software compositing, both launch orders | 16.82–18.35% | 13.59–18.98% |
| Software compositing with reduced motion | 0.76% | 0.75% |

The two Metal control windows on the previous build spanned 5.15–7.25%. In separate 60-second portable windows on Metal, the visible animated scene used 6.71% and system reduced motion used 0.25%. Both windows had zero requests and zero index reads. The five seconds starting at a simulated page hide used 0.31–0.34% after the change and 2.05–2.09% before the change with Metal and normal motion. The separate 300-second idle control without chats or runs used 0.055% and made zero requests.

Run the short probe and the browser assertions from a trusted checkout. Use the same probe and [mixed fixture](../tests/test-monitor-cpu.py) in a disposable copy of the comparison revision. The profile uses Chromium performance counters. The short probe cannot certify the combined CPU budget.

```sh
python3 -B .skill-tree/tests/test-monitor-cpu.py
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-refresh.cjs --profile
BROWSER_ENGINE=chromium node .skill-tree/monitor/check-refresh.cjs
BROWSER_ENGINE=webkit node .skill-tree/monitor/check-refresh.cjs
```

## Work map follow-up

The [work map](desktop.md) restores the motion in the approved design. A current visible task spins every 1.2 seconds. Working avatars move every two seconds, idle marks every three and link highlights every four. The browser recalculates geometry on layout changes. The map samples up to four short animated links of at most 236 pixels for composited marks. Other links use the original SVG dash animation. Animation adds no writer operations, provider calls, timers or snapshot requests.

The historical figures below describe the earlier build. In a separate local Chromium trial with two visible task indicators, 1,006 headers and four runs, five explicit refreshes in 60.46 seconds used 7.73% of one core. The 300-second window with no open runs used 0.06% and made no requests. The **1% active target remains unmet**. Machine load, window size and rendering backend matter. System reduced motion turns off the effects. Minimize or close the viewer when unused.

The lifecycle probe now reports foreground animations separately. The probe checks each visible indicator against an active task, checks for running motion in the hidden window and requires no animation after the last run closes. The CPU, observation and writer limits remain unchanged. The browser graph probe also checks scrolling, hiding the page, reduced motion and stale data for both launch methods.

## Historical findings

- **Idle passed on the measured machine.** Over 300.009 seconds with 1,004 task headers and no open sessions, the server and isolated browser used 0.063% of one core. The reader used 0.0002%. No requests, payload reads, subscriptions or reader disk writes occurred. Browser processes read 1,708,032 bytes. Disabled controls ran without a server or browser.
- **The large active view exceeded 1%.** Five refreshes over 60.81 seconds with four sessions and 1,006 headers used 3.243% of a core. The reader used 0.141%, all browser processes together used 3.102% and renderer processes accounted for 2.737%. Five requests copied the index five times. Renderer RSS at the end was 212.44 MiB. A simulated hidden view issued no requests in five seconds. The exercise cannot establish long-term memory stability or actual OS suspension.
- **Continuous motion was costly even with no reads.** In a separate one-minute pilot with two busy indicators and 100 tasks, renderer CPU fell from 1.821% to 0.066% and GPU process CPU from 2.347% to 0.024% with one turn per render. The earlier build settled into a green ring after 700 ms. The lifecycle check found zero active indicator animations after settling. The active limit still applies to the whole view.
- **Writer impact remains unqualified.** Of 120 individual elapsed, CPU, hold, wait and peak comparisons, 36 met the limits and 83 were inconclusive. The remaining comparison missed the limit. With four sessions and simulated storage delay, median writer CPU rose 4.93% under manual observation. The paired 95% interval was +2.52% to +7.81% against a 2% limit. Contended retries totaled 41 and 40 in controls A and B, 40 manually and 41 batched. The controls disagree. No retries occurred in other writer cases.
- **Freshness failed under contention.** The oldest change reached the final painted state in 1,135 ms at p95 for batching with two writers. The limit is 1,000 ms. All 144 observed writer trials ultimately showed the verified final state. Manual reads deliberately started during writes and needed an explicit final refresh in 72 of 72 cases. Batching needed recovery in 13 of 72. The times include recovery. A quiet manual view has no delivery deadline.
- **Memory and disk evidence is partial.** Reader peak RSS reached 47.844 MiB against 48 MiB. Writer logical payloads and publication digests matched across all four arms. The long repeat read 5,990,841,200 logical bytes and published 696,465,200 bytes per arm. Reader disk counters stayed at zero during the manual repeat write windows. Only explicit history requests read the ledger, with 96 pages at 256 KiB each. No background event replay occurred. Warm process counters cannot establish a cold-device pass.
- **Quality matched in all 32 native completions.** The accepted result, limitations, proof availability, validation plan, sources and check results shared one normalized digest. The monitor read existing state through loopback only. No writer change, prompt change, agent reporting, model call or new prompt tokens were required. The comparison covers source structure and controlled inputs. Live provider billing and task attribution remain unverified. Usage and expanded events stay separately gated.

## Workload and results

The [aggregate](impact.json) records 352 trials across 88 matched blocks on Darwin 27 arm64, Python 3.15.2, Node 24.23.0 and headless Chromium 159.0.8154.6. Each block used two disabled controls, one actual manual reader and a test-only notification bridge. The order rotates through offsets 0, 1, 3 and 2 over four arms. Background load included other local checks. The duplicate controls expose scheduling drift.

| Workload | Writer p95 A / B in ms | Manual / batch p95 in ms | Oldest manual / batch p95 in ms |
| --- | --- | --- | --- |
| One session | 9.31 / 11.72 | 10.70 / 15.95 | 212 / 564 |
| Two sessions | 52.73 / 18.41 | 17.17 / 13.35 | 333 / 697 |
| Four sessions | 10.50 / 38.58 | 22.22 / 10.87 | 818 / 711 |
| Burst | 13.81 / 13.58 | 40.33 / 15.20 | 206 / 559 |
| Two writers | 137.32 / 118.18 | 116.46 / 118.59 | 779 / 1,135 |
| Delayed storage | 139.63 / 38.39 | 42.16 / 40.56 | 379 / 601 |
| Long history | 90.81 / 128.80 | 163.39 / 156.32 | 807 / 742 |
| Independent long repeat | 98.82 / 84.27 | 89.92 / 99.53 | 701 / 596 |
| Native operation | 2,458 / 3,450 | 1,883 / 2,458 | Separate completion control |

The original repeated probe found +7.8% batched p95. A fresh 16-block run of that prototype gave 87.575 / 87.957 ms disabled, 90.496 immediate and 83.004 batched. All 16 final batched states arrived. In the actual desktop repeat, manual p95 changed by −1.77% with a 95% interval of −14.52% to +33.47%. Batched p95 changed by +8.72% with an interval of −17.61% to +21.19%. Control spread alone was 15.90%. A late batch can run after the last write. Timing and uncontrolled storage load make a causal attribution unsafe. Both long samples remain inconclusive.

First manual refresh p50 was 55.64, 59.91 and 58.52 ms for one, two and four sessions. Opening a new page in the one-session control took 107.77 ms at p50 and shutdown took 121.49 ms. With four sessions, batch minus manual median CPU was −3.25 ms for the reader and −9.75 ms for renderers during publication and drain. The 95% intervals were −4.62 to −2.79 ms and −16.05 to −3.98 ms respectively. The manual long repeat gave 90.49 ms p95 for a history page and 78.95 ms for events.

## Method and evidence limits

- Each writer uses the native lock, journal and replacement path on a disposable project with 100 tasks. Five commits run 25 ms apart. Bursts omit the delay. Contention synchronizes two processes before each commit. Slow storage adds 12 ms per replacement and 40 ms per index read. The delay models latency only. Long cases use the larger baseline registry and 545 synthetic ledger records.
- A manual request follows the first publication. The batch bridge waits for a directory signal and the existing 500 ms invalidation deadline before requesting one snapshot. One test subscription serves the project regardless of session count. Manual views have none. A final explicit read covers changes arriving during observation. The harness verifies the last digest and task title after two animation frames. The harness cannot certify continuous delivery of every intermediate event.
- In the lifecycle fixture the project transitions from zero to one, two, four, two, one and zero sessions on explicit snapshots. The identities represent Codex, Claude Code, Gemini CLI and another local host. Each transition checks the cards and one index read. Reload took 157 ms. Fresh browser launches in separate trials cover restart. Boot timing includes fixture setup. Open timing starts after browser launch. Shutdown timing covers the desktop stop and observer acknowledgement.
- Paired blocks preserve all arms when resampling 1,000 times with seed 217. Within each sample calculate the pooled median, nearest-rank p95 or peak for each arm. Compare the observed arm with the midpoint of the two disabled statistics. Absolute control spread uses the same denominator. Lock acquisition uses absolute milliseconds. A control spread over the limit or an interval crossing the limit leaves the result inconclusive. With eight blocks the p95 of a single observation per block is the maximum. The exploratory intervals have limited tail resolution.
- Each arm lists median and p95 pairs. Each gate lists the estimate, lower and upper 95% bounds and decision. The `batch_minus_manual_ms` rows compare paired reader and browser times at median and p95. CPU percentages use one core. Browser totals include renderer processes. Process changes or unavailable counters yield null. Renderer memory is sampled RSS. Reader and writer peaks use process high-water marks. Darwin process disk accounting reports read and write bytes. The logical reader counts instrumented source payloads and ledger ranges separately.
- The end-to-end control runs native completion in a temporary Git repository and counts parent and reaped child CPU. The proof digest removes volatile attempt, timestamp, environment and payload identifiers. Checks still have to pass. Synthetic cases and loopback requests cannot establish live service quality or costs.

## Reproduce

Run from the checkout with Playwright and an isolated Chromium engine available. Set `PLAYWRIGHT_MODULE` to the module location if needed. The complete run requires native directory notifications on macOS. Keep trial output private. The [driver](check-impact.cjs) starts only disposable [fixtures](measure-impact.py). The [aggregator](impact.py) rejects incomplete schedules. The [unit checks](../tests/test-monitor-impact.py) and smoke run do not qualify performance.

```sh
results=$(mktemp -d)
python3 -B .skill-tree/tests/test-monitor-impact.py
node .skill-tree/monitor/check-impact.cjs --smoke
node .skill-tree/monitor/check-impact.cjs --windows > "$results/window.ndjson"
node .skill-tree/monitor/check-impact.cjs --trials > "$results/trials.ndjson"
python3 -B .skill-tree/monitor/impact.py "$results/window.ndjson" "$results/trials.ndjson" > "$results/impact.json"
python3 -B .skill-tree/examples/monitor/baseline.py --repeat-long
```
