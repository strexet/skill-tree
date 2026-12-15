# Director managed workers

Keep the existing opt-in for independent workers. The observed width-two deltas did not establish a repeatable end-to-end benefit beyond the width-one pilot spread.

## Matched measurement

The study ran the shipped managed Director coordinator with width one and width two. Each fresh registered test repository admitted the same two independent files, dispatched actual Core worktrees and used standalone deterministic worker processes. Each path had a frozen byte oracle, a real check receipt and a local guarded merge. Both arms observed the frontier before merging, then advanced after incorporation. A width-one debug probe called advance earlier and launched the other independent child from the earlier target. The measured width-one schedule waited for incorporation before advancing, which keeps the sequential delivery baseline exact. The study clock starts just before managed run start and ends when the final incorporation gate observes the completed frontier.

| Order | Width 1, seconds | Width 2, seconds | Width 2 minus width 1, seconds | Width 2 worker overlap, seconds |
| --- | ---: | ---: | ---: | ---: |
| AB | 81.842 | 85.755 | +3.913 | 0.085 |
| BA | 82.154 | 86.158 | +4.004 | 0.085 |

The width-one A/A pilot spread was 0.131 seconds. The paired median difference was +3.959 seconds, with a descriptive observed range of +3.913 to +4.004 seconds. The pilot has one pair and the experiment has 2 counterbalanced pairs. The range quantifies the observed repetitions.

The worker-timing interval covers an identical PBKDF2 workload of 750,000 SHA-256 iterations per input and a single scoped write and read-back. The JSON preserves per-process CPU time and elapsed intervals for contention analysis.

Both widths used 2 task validation attempts and 2 fixture provider reviews per run. Both widths integrated two child branches with zero merge conflicts. Width two synchronized the second source to the target after the first merge. The accepted full Git tree was `db715201b6906c0bac3cc7127ad39438d344529a` in every arm. Timed runs contained zero seeded semantic findings and used zero model calls. The byte verifier rejected the separately seeded invalid output. Owner correction cases were outside the deterministic fixture. The paired check, dispatch, overlap and incorporation counters are in [the recorded experiment](../experiments/director-workers.json).

## Bounded evidence

The source path is pinned at `8c2e0c5f30181d6373c519ad4b68d8eb5abca495`. The three Director target files matched the original research baseline. The bounds cover two independent tasks, one disposable repository, two registered worktrees and two ordered local integrations.

- The managed fixture freezes two Ready IDs. The owned snapshot test adds an unrelated task after selection and proves the extra task never appears among the original IDs.
- In each measured arm, two unique Core run IDs resolve to separate owned Git worktrees. Each worker changes exactly one declared path.
- The owned topology control holds a dependent same-path assignment. The owned parallel preview control excludes two otherwise compatible assignments requiring one exclusive resource.
- Every admitted child records the byte oracle against a distinct scope-check attempt. After both merges the complete accepted Git tree matches across all arms. The wrong-byte negative control exits before acceptance.
- Each child crosses the fixture source review and guarded merge path against the candidate head and base. Each resulting merge starts at the prior target tip. Simulated squash/rebase and unrelated target drift are rejected.
- Before the merge receipt each completed child remains in the managed frontier. After both checked receipts the run reaches completed with an empty frontier. A dependent child in the owned integration regression is admitted only after the parent receipt.

The fixture substitutes the implementation review decision and provider observation. The fixture executes real scoped edits, checks, Git merges, exact merge-parent checks, and local target synchronization. Hosted provider timing, native model assistance, crash recovery and heavy workloads require separate evidence.
