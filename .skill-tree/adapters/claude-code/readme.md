# Provider Adapter

Provider profiles, installation destinations, detection and optional bridges reside in `.skill-tree/config/providers.json`. Shared package contracts remain canonical. Runtime support depends on the installed provider; mocked installer checks do not establish native execution.

## Claude cost comparisons

Use the source checkout explicitly. From the repository root, run
`python3 -B .skill-tree/adapters/claude-code/cost.py --help` to list installed
commands or append `--help` to a command for the input contract. Run
`python3 -B .skill-tree/adapters/claude-code/cost.py ingest < private.json`
with a UTF-8 object such as the one below. Replace the placeholder privately.

```json
{"version":1,"data":{"directory":"/absolute/private/exports","files":["events.jsonl"],"study_key":"<32 random bytes as 64 hex digits>"}}
```

All commands take the same versioned envelope. Read the result field on
exit zero. Invalid requests exit with code 2. Keep inputs and outputs on
private local storage. Use a directory with mode 0700, files with mode 0600
and a distinct secret per study. Retain the key separately until follow-up
ends. Remove private exports and the key when the evidence retention period
ends. The join map stays in memory. Keep the aggregate statistics needed for
reproduction. Never publish raw IDs, prompts, code, traces or private paths.

Ingest accepts at most 256 distinct regular files directly under one directory,
16 MiB total and 50,000 records. Use a resolved directory path. Supply
observed metadata along with the events. Preserve the effective model and
rate mapping privately. The counter order is fresh input, five-minute write,
one-hour write, cache read and output, all in tokens. The common projection
retains aggregate writes. Missing counts remain null. Inconsistent or absent
write splits prevent pricing. A CLI aggregate cannot certify per-turn tiers.
The adapter runs separately from provider selection and does not install
skills or modify profiles.

## Running an offline comparison

Use the following source-only example to reproduce the study scenarios.

```sh
printf '%s\n' '{"version":1,"data":{"mode":"anchors"}}' |
  python3 -B .skill-tree/adapters/claude-code/cost.py replay
```

Each command reads one JSON object. Use the module help for required fields
and the adjacent tests for executable request examples. Keep intermediates
private. An operator must authenticate source inputs, identities, clocks,
tariffs, effective settings, receipts and grants independently. A matching
digest checks content against a trusted reference. An untrusted caller can
supply matching assertions. Never use a lab result to authorize an action,
skip a check, resolve a finding or retry a pending effect.

| Command | Input and result |
| --- | --- |
| `ingest` | Read selected Claude exports into pseudonymous observations. |
| `usage` | Reconcile streams and incremental counters against host totals. |
| `rates` | Price individual requests under explicit terms and separate billing evidence. |
| `bind` | Link charges to independently recorded workflow episodes. |
| `accepted` | Divide all assigned costs by original acceptances and report returns. |
| `trial` | Check frozen schedules, outstanding attempts and worst-case budgets. |
| `startup` | Account for observed context spans and resumed session totals. |
| `mcp` | Replay catalog coverage against earlier knowledge and current grants. |
| `tools` | Compare effective inventories with required capabilities and restrictions. |
| `core` | Verify private observations and recover the original bytes on demand. |
| `graph` | Compare dependency views with expanded constrained task records. |
| `shell` | Verify stored streams and preserve process status. Expand before interpreting omitted evidence. |
| `transitions` | Test an orchestration step against an isolated fault journal. |
| `cache` | Compare matched cache costs across observed lifetimes. |
| `resume` | Verify an acknowledged handoff against the original scope. |
| `eligibility` | Compare source-only predictions with independent hidden grades. |
| `replay` | Model chronological scenarios or reproduce aggregate study assumptions. |
| `events` | Identify identical acknowledged observations in a delivery ledger. |
| `history` | Compare retained context, restart and delta costs with recovery included. |
| `review` | Check independent coverage and current findings against full obligations. |
| `advice` | Rank qualified monetary comparisons without dispatch. |
| `publication` | Inspect an existing provider observation without contacting a remote. |
| `sonnet` | Count paired implementation attempts and fallback costs. |
| `haiku` | Check refactors against an executable reference or compare packing. |
| `repair` | Inspect a bounded correction, retries and remaining review obligations. |
| `rollback` | Plan isolated opt-out, reconciliation and baseline revalidation. |
| `pilot` | Freeze balanced assignments and audit all attempted outcomes. |
| `qualification` | Evaluate a frozen cohort and explicit follow-up at a UTC cutoff. |
| `role-pilot` | Freeze and evaluate a disabled rotation of cheaper review role models. |

## Cheaper review role pilot

`role-pilot` compares a cheaper model for the reviewer, critic and resolver roles
against the default model. The pilot stays disabled until the owner starts the
pilot explicitly. The command never dispatches a role, edits a role agent,
policy, preset or catalog, or changes a default model. Every role keeps the
catalog default, Opus 5.5 high. Planner, final-reviewer and arbiter never enter
the rotation.

1. Copy the `balanced-review` preset models into `candidate`; candidate
   efforts are low, medium or high. The `control` map must equal the catalog
   default for all three roles. Choose one project and one task type, an even
   number of at least four tasks, `missed_margin` (for example 0.02, two
   percentage points), the budget, token limits per launch, launches per role
   and task, and `duration_days`.
2. Run the command with `design` only. The result is the frozen disabled plan
   with the digest, the worst-case reserve for the rotated role launches and
   one assignment per task. The tasks form pairs, and each pair gives one task
   to each arm.
3. Retain the digest. The owner starts the pilot with
   `start: {"owner": "<name>", "digest": "<digest>", "explicit": true}`. Any
   other start keeps the plan disabled.
4. For each assigned task, the host passes the assigned role models as
   one-time Agent tool values. Other roles keep the catalog default. Record the
   task outcome with the recorded role rows, review rounds, findings, findings
   that final review, re-review or post-merge defects later found, the whole
   task cost, time and acceptance. Mark the outcome `settled` after the
   follow-up window for post-merge defects, for example seven days.
5. Evaluate after each pair with the outcomes so far. The pilot stops on
   `missed findings` when the candidate missed-finding share exceeds the
   control share by more than `missed_margin`; the missed-finding stop applies
   to partial cohorts. The pilot stops on `no saving` when the one-sided 95%
   lower bound of the paired saving is not above zero or cannot be identified;
   the no-saving stop waits until every planned pair has settled outcomes, and
   earlier bounds are provisional. The first stop is final: the command keeps
   no state, so stop recording outcomes. An outcome rejects the cohort when a
   rotated role ran on another model or effort or above the launch limit, when
   no rotated role ran, or when another recorded role left the catalog default.
   Only worker and controller rows may read `unrecorded`.
6. A `passed` result only informs an owner decision about the disabled preset.
   The result keeps `activate`, `dispatch` and `defaults_changed` false.

Plan about four weeks. The specification estimates that seven to eight tasks a
day with a 45% daily spread show a 30% effect after about four weeks. The
paired task comparison is more sensitive than a daily comparison. With an
`advice_key`, a complete cohort also reports the shadow advice ranking; supply
`now` and the independently authenticated `advice_live` identity.

## Field evidence and follow-up

Sanitized reports reside under `.skill-tree/examples/performance/claude-cost/`.
The `base` field identifies the parent revision for the measurement.
The `module` digest identifies the measured command. Report samples overlap.
Never add savings across reports. Compare the same work, accounting window,
tariff, permissions and acceptance rule. A list-price estimate cannot identify
subscription savings.

Before static inspection, obtain a report SHA-256 from the independent
measurement receipt. Run the following command at the repository root.

```sh
python3 -I -B .skill-tree/adapters/claude-code/audit.py pilot --report-sha256 "$report_pin"
```

A current check requires identical measured and candidate module bytes.
Regenerate the evidence for a changed candidate. For an archived observation
only, append `--revision "$measurement_commit"` with the full commit ID
containing the measured report and module. The archived check compares both
blobs from a local Git object database and reports `matches_current`
separately. Never trim a final newline or use a parent commit as evidence
for an uncommitted command. The archived pilot and qualification modules
include a final blank line. The audit checks identity only. Inspect the
underlying observations and methodology separately.

For exact reviewer grades, record the complete `verdict` or the trusted
boolean `verdict_format` from the sealed collector. Only an exact `PASS`
can support approval. A contradictory accepted grade rejects the cohort.
The audit binds the original input, reports denied row indices and preserves
the worker grade, charges and attempts. Legacy aggregate observations without
either field rely on the original collector attestation.

For a local replay, use `pilot.json` under the report directory. Wrap
`observations.input` in the versioned envelope as `data` for `pilot`.
Compare the returned cohort digest against the independent frozen record.
Use the same input as `data.pilot` for `qualification`. Supply the original
cohort digest, an explicit `as_of` timestamp, each observed return linked to
the final original receipt and the verified control flags. An incomplete
follow-up cannot qualify a variant. A hard failure rejects the comparison
even after seven days. No timer or scheduled follow-up runs.

The single primary comparison uses paired project and task resampling.
Require a positive lower bound on savings, upper time regressions of at most
20% at the median and 35% at p95, and upper acceptance losses of at most
three percentage points initially and one after seven days. Independent
zero-loss illustrations do not establish precision for clustered workloads.
