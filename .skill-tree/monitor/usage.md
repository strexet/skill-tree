# Task token evidence

The [optional index](usage.py) is for trusted integrations with existing evidence. The standalone monitor has no token source. The monitor never collects messages, reads provider traces, calls providers or writes usage into workflow state.

## Trust boundary

Construct `UsageIndex(records)` outside the request path. Each record is a tuple of the exact queue ID, the independently accepted task scope from `orchestration-usage-scope` and a closed measurement episode for the existing [operation meter](../common/scripts/workflow-usage.py). The integration must establish that the scope belongs to the project and covers the complete execution of exactly one task. The actor inventory includes historical actors and retries. The normalized request records and the independent host totals must already exist. Never infer an operation from an overlapping time range or a shared session.

The index verifies agreement with the accepted scope, operation closure, actor and attempt inventory, response identity, independent host totals, completed run, exact task result and passing check evidence. The meter deduplicates identical responses and rejects conflicts. Shared task scopes, duplicate attribution within a queue, inconsistent summaries and missing evidence withhold attribution. A successful lookup requires the exact queue, run, task and unchanged full outcome. The index retains fingerprints and counts. Keep original evidence private.

The four counters are fresh input, cache writes, cache reads and output. The meter subtracts cache reads and writes from inclusive Codex input. Claude reports fresh input separately. Missing counters stay unknown. Mixed supported providers have no single provider label. Other providers need independently qualified accounting before inclusion. Token volume gives no price or quality measure.

## Scope of the measurements

A local inspection before implementation found no direct usage field among 591 outcomes. Of the 589 task rows, 569 had an exact completion reference. Two additional records described backlog items. No production task total was established.

Synthetic trials used one coordinator and two attempts per session with alternating Codex and Claude evidence. Across 1, 2, 4 and 6 sessions, the median time for 40 lookups ranged from 0.169 to 0.179 ms for small matching receipts and 0.012 to 0.013 ms for missing receipts. Building six summaries took a median 0.385 ms. The test used 25 construction samples and 80 lookup batches after warmup. Larger receipts cost more to hash. The measurements exclude discovery, ledger reads and rendering.

Run `python3 -B .skill-tree/tests/test-monitor-usage.py` to verify the evidence cases. The [baseline](../examples/monitor/baseline.md) describes the separate performance gates.
