# Model tokens per accepted operation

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
