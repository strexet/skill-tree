# Matched workflow measurement harness

The harness compares pinned code, documentation-only, tests-only and multi-task cases. Every pair carries the workload and acceptance oracle digests, the accepted outcome digest and a distinct observation reference for each arm. The comparison rejects incompatible snapshots, model and environment conditions, warm-up and cache labels, and repeated provider requests. Separate strata retain the actual AB/BA order and the full measured phase timings.

## Offline A/A pilot

Run `python3 -B .skill-tree/examples/performance/speedup/measure.py pilot --pairs-per-case 12 --warmups 3`. The pilot uses `perf_counter` and identical in-process synthetic replay arms. The calibration applies to the reported local replay regime. Host, runtime and cache regimes each require a separate matched A/A before applying a noise floor to a subsequent A/B study. Provider counters are unavailable for the offline pilot. The host reporting path accepts validated provider traces and groups the measured counters by role.

The pilot ran on `Darwin arm64 Python 3.11.5` with three discarded warm-ups per case and a warm in-process cache. The retained report stream SHA-256 is `a98c544fff16ba7149cddade424a8bf741b9b3a155631ea55f375e0226b0553a`.

| Case | Pairs AB / BA | Median load A / B (µs) | Median review A / B (µs) | Load / review absolute p95 A/A difference (µs) | Caught / escaped per arm |
| --- | ---: | ---: | ---: | ---: | ---: |
| `code-units` | 6 / 6 | 2.271 / 2.333 | 0.500 / 0.500 | 2.792 / 0.126 | 1 / 1 |
| `docs-command` | 6 / 6 | 2.167 / 2.188 | 0.500 / 0.479 | 1.959 / 0.042 | 1 / 0 |
| `parallel-doc-code` | 6 / 6 | 2.520 / 2.521 | 0.750 / 0.771 | 1.416 / 0.167 | 2 / 0 |
| `tests-oracle` | 6 / 6 | 2.146 / 2.167 | 0.500 / 0.500 | 0.208 / 1.583 | 1 / 0 |

The pilot retained 48 balanced pairs. Every arm recorded one scripted review round and zero scripted owner corrections. Host tokens by role are unavailable for every pilot arm. The quality oracle is the pinned corpus finding set.

## Repetition and interpretation

Run a matched A/A pilot with at least twelve pairs per case and the same model, host, workload, cache policy and warm-up as the planned A/B. Compare the observed absolute difference by phase with the smallest effect worth testing. Increase the balanced sample in blocks of two when the pilot median or spread is unstable. Set the A/B pair count and practical effect threshold before inspecting candidate results. Report an inconclusive comparison when the measured difference remains inside the practical A/A noise floor or when the required coverage is missing.

`compare` accepts a JSON array of pair records and reports raw normalized observations, paired medians, minima, maxima and median absolute deviations by phase. Each pair includes `order`, `baseline` and `candidate`. Hash-bound corpus, provenance and metric fields are defined by the harness. Provider request IDs are checked across all arms and pairs. An order-qualified timing comparison can have missing provider counters. Normalized observations identify the accepted outcome as a reported digest, a corpus check expectation, or a checked provider outcome. A supplied provider outcome must show acceptance and passing checks. A token comparison requires provider coverage for both arms in each reported pair. Use the independent test fixtures as small examples of the input shape.

## Retained pilot deltas

Each list records candidate minus baseline in microseconds, in collection order.

```json
{
  "code-units": {
    "load": [
      2.792,
      -1.666,
      -0.291,
      0.25,
      -1.374,
      0.083,
      -0.084,
      0.167,
      0.167,
      -0.125,
      0.125,
      0.042
    ],
    "review": [
      0.083,
      0.125,
      0.084,
      0.126,
      -0.042,
      -0.041,
      0.042,
      0.041,
      -0.042,
      0.0,
      -0.042,
      0.042
    ]
  },
  "docs-command": {
    "load": [
      0.125,
      0.292,
      0.041,
      -0.0,
      0.0,
      1.959,
      -0.0,
      1.041,
      -0.041,
      -0.041,
      0.041,
      0.042
    ],
    "review": [
      0.042,
      0.041,
      -0.042,
      -0.042,
      -0.042,
      0.041,
      -0.041,
      0.001,
      -0.042,
      0.042,
      -0.041,
      0.042
    ]
  },
  "parallel-doc-code": {
    "load": [
      0.083,
      -0.125,
      1.416,
      -0.084,
      -0.082,
      0.0,
      0.125,
      0.125,
      -0.125,
      0.0,
      0.042,
      0.125
    ],
    "review": [
      0.042,
      -0.0,
      0.167,
      0.084,
      0.041,
      0.0,
      0.0,
      0.042,
      0.0,
      0.042,
      -0.001,
      0.042
    ]
  },
  "tests-oracle": {
    "load": [
      -0.166,
      0.041,
      -0.208,
      0.125,
      -0.042,
      0.041,
      0.042,
      0.042,
      0.042,
      0.0,
      0.207,
      0.167
    ],
    "review": [
      -0.042,
      0.042,
      0.083,
      0.0,
      0.0,
      0.0,
      0.0,
      0.0,
      -0.041,
      -0.083,
      -1.583,
      -0.0
    ]
  }
}
```
