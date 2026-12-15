# Model tokens per accepted operation

## Version 1 offline comparison for the 100× objective

The [paired replay](../examples/performance/speedup/token-comparison.py) covers six pinned Skill Tree changes. The control uses the normal filtered task and decision trace at cf3284b28ef655a634c7aeeafda6425a7eebadfd. The three intervention arms use the common sources from the package delivery. Each arm uses a fresh queue for each case. The order rotates across cases and reverses on repeat. Both passes have exactly the same six independent cases.

The offline endpoint is simulated PR and CI readiness without publication. No provider, external CI, review approval or paid model is simulated as successful. The fixture uses actual intake, preview, processing, selection and task admission. The planning answer and patch are fixed. The execution pass withholds one primary implementation and charges the first patch. Correction includes the missing edit. A local verifier compares every affected Git blob and executable bit with the pinned inventory. A separate direct comparison checks bytes, modes and removals. Final review receives the filtered primary patch and a full inventory digest. Readiness requires the repaired tree to pass verification again. Generated files receive equal byte checks on both arms. The historical patch is supplied data. The replay cannot measure new code generation or independent human judgement.

### Observations

The unit is the serialized stage traffic counted with o200k_base, including the first attempt and one correction. No provider token claim follows. Counting replaces only volatile fixture identities with stable representations after verification. A preliminary run omitted the initial edit output and varied queue IDs. The reported run includes both edits and stable IDs. The cold column measures the first local pass with a fresh queue. Repeat measures a second pass in the same process, also with a fresh queue. Neither pass establishes a provider cache state. Measurement includes local setup, file materialization, verification and disposal. Historical Git extraction and tokenizer execution are outside the timed span.

| Arm | Accepted | Total | Per accepted | Factor and 95% interval | First median s | Repeat median s | Median s | p95 s |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| Filtered | 12/12 | 339262 | 28271.8 | 1 | 0.842 | 0.833 | 0.835 | 1.146 |
| Status alone | 12/12 | 339604 | 28300.3 | 0.999 [0.998, 0.999] | 0.861 | 0.844 | 0.855 | 1.085 |
| Role handoffs | 12/12 | 319910 | 26659.2 | 1.060 [1.035, 1.144] | 0.831 | 0.872 | 0.847 | 1.060 |
| Joint | 12/12 | 320252 | 26687.7 | 1.059 [1.035, 1.141] | 0.851 | 0.850 | 0.850 | 1.086 |

All 48 omitted implementations failed the mandatory control. All 48 repairs passed the mechanical endpoint. No newly missed mandatory fixture error occurred. Each traffic interval uses 2000 paired bootstrap resamples over six changes with both repeats kept together. Intervals describe sensitivity to the selected tasks. The p95 is the maximum of twelve observations. Filesystem load and the short sample preclude a speed conclusion. The best median remains the control. Status added 342 units on a one-task queue. Additional metadata can cost more than an already filtered query. Role handoffs saved 19352 units, about 5.7 percent. Execution and final review still account for 288426 of 319910 units. Preserving even one percent of baseline plus any new work precludes a full 100× result.

### Independent archived regression checks

The separate historical controls used the new test against parent implementation files and then against corrected files, in an isolated folder with local Git and disposable recipients. The first six methods were selected before inspecting the outcomes. The expanded cleanup suite was selected after observing a nondiscriminating pass. Archived checks are supplementary evidence and are outside the replay clock.

| Revision | Test file | Regression method | Parent | Corrected |
| --- | --- | --- | --- | --- |
| 98a9d4279 | test-run-workspaces.py | test_remote_preflight_reports_access_before_reservation | fail | pass |
| b4feb2e00 | test-manifest-validation.py | test_source_catalog_checks_resources_for_each_package | fail | pass |
| b27553661 | test-run-workspaces.py | test_sibling_launch_profile_mismatch_keeps_the_exact_scope_unclaimed | fail | pass |
| cadaaf0d7 | test-director-workspace-audit.py | test_one_verified_finding_per_eligible_area_without_disclosure | fail | pass |
| 93e7d34ff | test-director-package-update.py | test_read_only_area_and_overlapping_director_checkout_are_held_before_any_recipient_writes | error | pass |
| 7f0921b83 | test-cleanup-evidence.py | test_rejects_mismatched_hash_or_revision | pass | pass |
| 7f0921b83 | test-cleanup-evidence.py | CleanupEvidenceTests, extended | 3/8 | 8/8 |

### Reproduction and activation

Use a trusted checkout including the listed Git objects and Python 3.13 or later. Run `python3 .skill-tree/tests/test-token-qualification.py` for portable controls. Run `python3 .skill-tree/examples/performance/speedup/token-comparison.py --unit o200k_base` with a local tokenizer installation and encoding data for per-case observations. The recorded interpreter was Python 3.13.5 with tiktoken 0.14.0. The default bytes mode requires no tokenizer. Compare like units only. For the historical methods use a disposable archive of the named revision with project sources, tests, fixtures, package metadata and license. Run the exact test method in the owning unittest class with network access disabled. For the parent observation substitute the changed common scripts, library, configuration and template paths from the first parent while retaining the same new test. Restore the corrected input before the second run.

| Area | Decision |
| --- | --- |
| Accounting, matched comparisons and negative controls | Available offline. Keep all failed trials, actual role usage and checks in the denominator calculation. |
| Receipts, status, history, local progress and group views | Optional targeted reads. Preserve provenance, external-effect reconciliation and guarded writers. |
| Role and worker handoffs, instructions, source scope, edits and response normalization | Optional with exact verified inputs. Keep missing source context, validation and review on the configured detailed path. |
| Revalidation, generated material, review and correction | Retain every mandatory check and independent final review. Require verified derivations before any grouping. Use the complete current diff on uncertainty. |
| Session strategy, complexity, profiles and routing | Advice only. No switch for Sol 6.2 high, Astra 6.3 max, Opus 5.5 high or other profiles. Preserve pins, planning and independent final review. |
| Packaging | Deliver the optional commands in standalone packages. Preserve detailed callers and current installation ownership. |

Provider gross, cache reads and writes, prices, stable network latency and blind secondary quality scores are unavailable for every profile in the offline replay. No arm qualifies for automatic activation. A future paired trial must retain mandatory outcomes and permissions with zero new mandatory misses. Require at most two points of deterioration per pair on the equally weighted blind completeness, maintainability and clarity score out of 100. Require positive gross savings per accepted outcome after all retries and fallback, adequate independent cases, current exact profile evidence and a timing review. Disable an optional path on stale inputs, incomplete evidence, missed controls, unqualified timing or quality regression. Expand original evidence, reconcile any active attempt and return to the configured path before continuing.

## Separate native five-case workload

The paired workload produces a local retry-disposition report. A coordinator researches five cases, an independent resolver decides whether to accept the plan, the controller commits the report, an executable oracle verifies every disposition and the coordinator reviews the complete result. Both arms must reach the Core `ready` phase with the same plan decision, output and passed check. The comparison includes every model response from both contexts, including the resolver's initial idle turn. [Workload and native host driver](../tests/fixtures/workflow-budget/measure.py)

## Native Codex measurements

On the final driver, the two matched runs consumed **185,930 baseline and 169,163 candidate tokens**, a **1.099×** ratio and **9.02%** reduction. The measured candidate would need a further **909.8×** reduction to reach the 1,000× target on the five-case workload. The earlier guard implementation measured 1.088×. Each pair used the same frozen runtime on both arms. [All per-response measurements](../tests/fixtures/workflow-budget/measured.json)

| Runtime / pass | Baseline tokens | Candidate tokens | Baseline / candidate |
| --- | ---: | ---: | ---: |
| Initial / first | 87,944 | 86,611 | 1.015× |
| Initial / repeat | 92,821 | 79,607 | 1.166× |
| Final / first | 92,992 | 84,592 | 1.099× |
| Final / repeat | 92,938 | 84,571 | 1.099× |

The final baseline had 73,890 fresh input, zero cache creation, 111,616 cache reads and 424 output tokens. The final candidate had 72,744 fresh input, zero cache creation, 96,000 cache reads and 419 output tokens. The host exposed all four counters.

The baseline sends the existing sealed role input to a fresh resolver and the ordinary full `orchestration-next` output to the reviewing coordinator. The candidate sends the scoped role input and calls `orchestration-drive` between genuine decisions. Both arms take four actual model responses. The initial paired run used 3,739 versus 2,449 bytes for the resolver prompt and 24,975 versus 2,612 for the review prompt during the first pass. The model also receives host instructions, conversation history and generated answers. Redirecting full inspection output locally in an existing integration can reduce the difference. [Redacted request receipts](../tests/fixtures/workflow-budget/measured.json)

Every native request has an actual response and thread identity. The capture separates uncached fresh input, cache creation, cache reads and generated output. Reasoning tokens already included in output are counted once. The CLI's completion event on a resumed context reports cumulative thread usage. The replay reconciles the differences between successive completion receipts against each turn's unique responses. Closed host and workflow actor inventories, per-turn counters, model, input workload, semantic outcome and passed check must agree before the comparison publishes a ratio. Missing counters or actors, conflicting duplicates and response reuse invalidate the measurement. [Usage capture and replay](../common/scripts/workflow-usage.py)

Each native trial uses new coordinator and resolver contexts. The first pass and the repeat both received ambient cache hits. Trials ran in baseline/candidate order on the first pass and candidate/baseline order on the repeat. Two preliminary protocol attempts stopped on actual reviews. One final reviewer identified a missing rationale that the generated plan had promised. A resolver identified missing rule predicates in an early draft of the frozen plan. The published paired workload explicitly states the complete rule and report schema. The earlier incomplete attempts have no matched accepted-operation ratio.

## Controlled cold and warm runs

The same accepted workload also ran through a local llama.cpp server with cache reads disabled and then enabled. Each arm used an independent resolver conversation, an executable oracle and a final coordinator review. The server returned prompt, cached and completion counts. Server inference timings independently reported evaluated, cached and generated counts. Every request reconciled. The backend groups uncached fresh input and cache creation together. The server cache creation count remains unknown. The local measurements use the host's complete token count. [Local host driver](../tests/fixtures/workflow-budget/cache-control.py) · [Local receipts and model digest](../tests/fixtures/workflow-budget/cache-measured.json)

| Cache setting | Baseline tokens | Candidate tokens | Cache reads, baseline / candidate | Baseline / candidate | Further factor to 1,000× |
| --- | ---: | ---: | ---: | ---: | ---: |
| Disabled | 14,257 | 2,672 | 0 / 0 | 5.336× | 187.4× |
| Enabled | 14,263 | 2,672 | 306 / 761 | 5.338× | 187.3× |

The bounded workload has one independent decision, five disposition cases and a local check. The measurements establish ratios for that workload and each specified host. An equivalent accepted production full cycle still needs a paired run on the complete production trace.

## Existing field traces

Two Claude project folders retain the following provider counts from 2026-12-04 17:00 UTC through 2026-12-11 01:16 UTC, exclusive of the end. The census includes top-level coordinator logs and nested subagent logs and deduplicates by provider message ID. The raw traces mix product work and administration. All 10,970 messages remain unattributed to an accepted operation. None can supply a production before/after ratio. [Field counts and cache regimes](../tests/fixtures/workflow-budget/field-observations.json)

| Project / actor | Requests | Fresh input | Cache creation | Cache read | Output |
| --- | ---: | ---: | ---: | ---: | ---: |
| A / coordinator | 2,666 | 5,778 | 16,990,971 | 1,474,243,648 | 1,598,102 |
| A / children | 652 | 1,346 | 7,172,289 | 206,703,355 | 454,771 |
| B / coordinator | 1,476 | 3,380 | 5,857,802 | 364,038,833 | 875,350 |
| B / children | 6,176 | 12,778 | 50,962,105 | 1,083,516,702 | 5,234,102 |

Project A has 32 requests with zero cache reads and 3,286 with cache reads. Project B has 18 and 7,634 respectively. Historical receipt projections in both projects hold four business fields plus a digest and measure a different unit. The input byte reductions in the controlled handoff are reported separately from the end-to-end token counts.

## Replay

Run the following commands at the repository root. The first two replay redacted receipts locally. The third reads a field folder supplied by the project owner. The opt-in host drivers accept explicit output directories and retain original response logs and accepted frames there.

```sh
python3 .skill-tree/common/scripts/workflow-usage.py compare .skill-tree/tests/fixtures/workflow-budget/measured.json
python3 .skill-tree/tests/fixtures/workflow-budget/cache-control.py --replay .skill-tree/tests/fixtures/workflow-budget/cache-measured.json
python3 .skill-tree/common/scripts/workflow-usage.py census "$FIELD_PROJECT" --start 2026-12-04T17:00:00Z --end 2026-12-11T01:16:00Z
python3 .skill-tree/tests/fixtures/workflow-budget/measure.py --codex "$CODEX_CLI" --sessions "$SESSION_DIRECTORY" --output "$NEW_OUTPUT"
python3 .skill-tree/tests/fixtures/workflow-budget/cache-control.py --url "$LOCAL_SERVER" --model "$LOCAL_MODEL" --output "$NEW_CACHE_OUTPUT"
```
