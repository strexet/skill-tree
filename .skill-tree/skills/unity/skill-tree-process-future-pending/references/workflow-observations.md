# Optional workflow observations

Inspect the selected Pending IDs, outside dependencies and proposed scope before the guarded writer.

Use only with exact host evidence for the selected operation. Existing detailed commands remain the default. No automatic route change. A missing capability, uncertain scope, modified receipt or invalid input requires original evidence and the configured route. Reconcile an unknown effect before any retry.

For a selected live task use python3 scripts/workflow-state.py task-status ROOT --id ID. Expand the authoritative task and decision-trace for intent, provenance, dependencies, blockers or stale results.

For group-work ROOT --input FILE supply {"run_id":"WR-…"} or {"group":{"queue":"prioritized","topic":"TOPIC"}}. Compare expected_snapshot on reuse. A layer has no write slots. The existing controller still selects each task.

For large reads use python3 scripts/workflow-state.py runs ROOT --compact-receipts DIR. Save the returned JSON as FILE. Expand with receipt-read ROOT --compact-receipts DIR --input FILE. The same read option applies to index and history. Use a resolved private owned directory outside the repository. Preserve files for until evidence retention and recovery obligations end. Never repeat a writer just to recreate output.

## Role and source inputs

Call python3 scripts/workflow-focus.py COMMAND --input FILE. Pin expected digests independently using SHA-256 of UTF-8 JSON with sorted keys, compact separators and literal Unicode. File digests cover original bytes. Retain the authoritative files locally. A digest supplied alongside untrusted data cannot establish authority.

For instructions supply the ordered manifest, expected manifest digest and variable request. A version 1 manifest binds root, owner, profile, domain, operation, phase, files and order. Each file has kind and sha256. Include all applicable rules and plugins. For source use roots instead of order, with entries such as logic.py:total. Supply the entire producer, test and consumer inventory. Expand on uncertain or dynamic links.

For handoff pass directory, state, expected state digest and acknowledged checkpoint or null. Preserve all authority, constraints, evidence, role inputs, earlier answers, findings and blockers. Retain the original sealed question. Confirm actual receipt before advancing the cursor. A missing notification requires reconciliation.

Use response only with the original raw answer, raw_sha256, a closed contract and the expected contract digest. Validate the resulting value again in the owning schema. Use edit-scope only as a proposal. Recheck the file and apply through the existing writer. For workers keep the full event stream locally. History estimates for warm, delta and restart require verified boundaries and known rates. No host reset follows.

## Review and measurements

Use python3 scripts/workflow-review.py inventory --input FILE with root and exact target and head commits. Review both generator inputs, dependencies and runtimes before authorizing any local execution. A temporary folder provides no execution isolation. Omit --trusted-inputs for full direct coverage. Never execute an untrusted generator.

For packet or compact pin the request digest in expected. Include revisions, current references, stage, requirements, consumers, checks with evidence and findings. An approved --trusted-inputs PIN allows duplicate clean builds and exact comparison. Expand divergent, ambiguous and original evidence. Use repair to carry open findings, then repeat complete independent review at the current revision.

Use python3 scripts/workflow-usage.py ledger FILE for unique request deltas, pairs FILE for fixed cohorts, assess FILE and profile FILE for local evidence, and route FILE only for shadow comparisons. An empty object for route returns the configured fallback. Keep precommitted design hashes, controls, versioned clients, qualified rates and held-out records private. Count every retry and escalation. Keep planning, independent final review and explicit pins. Never dispatch or spend based on an observation.
