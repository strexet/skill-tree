# Compact Evidence Retention

`.skill-tree/history/task-outcomes.jsonl` retains compact completed/cancelled/superseded/merged outcomes, task provenance, acceptance results, limitations, followups, source fingerprints, commit references, evidence availability and timestamps. Record terminal evidence before queue removal. Queue absence never proves completion. Full specifications, plans and task bodies remain excluded.

Reviewed local merge receipts remain protected while worktree cleanup can still require the original receipt. Completed cleanup releases the delivery-specific retention reason.

Keep the latest ten audit records and ten finished-run summaries. Retention counts and explicit pins reside in skill-tree.json. Active-run references and unresolved findings protect relevant older records. Stable finding IDs prevent repeated findings from becoming independent issues; compare only compatible scopes. Historical checks establish behavior solely on the recorded source. Evidence availability and source freshness remain separate from recorded verdicts.

Large logs/screenshots/reports reside in ignored artifacts. Keep failure evidence until the associated issue resolves or developer-directed disposition permits removal. Pruning removes owned unpinned summaries only; task outcomes remain. Expired evidence is marked unavailable. Ordinary skills never silently delete evidence or Git history.

Exclude transcripts, internal reasoning, routine tool events, repeated snapshots, environment dumps, credentials and unmeasured token claims. Current rules remain the authority for permissions. Confirmed product decisions belong in current rules or requirements; history can reference the current decision owner.

Terminal outcomes retain optional topic and intake batch IDs from the completed task. Portable run events can carry compact original intake receipts for changed task lineage. Replay validates the original Pending membership and rejects a conflicting receipt. Missing historical receipt evidence supplies no batch timestamp or authorization. Keep immutable intake receipts under `.skill-tree/history/intake-batches/` while support for exact intake retry remains available. Ordinary summary pruning preserves intake receipts.

Comparative design reviews retain the scoped cohort, eligibility, numerator, denominator, unit and decision before aggregation. Record missing and excluded observations and known wait reasons alongside the supporting evidence pins. An identical delivery preserves request and handoff counts. Retain a new attempt under the original identity and keep unverifiable or expired sources visible. Retain only evidence needed to reproduce a reported measure.

Retain comparable handoff IDs, both instruction revisions, the discriminating evidence and controls, observed disagreements, and the scoped disposition. An unresolved source gap stays visible with the responsible owner. Keep the original failed or incomplete observation under the original revision when a later authorized fix produces a new attempt.

## Event storage and restoration

The canonical event reader reconstructs the original UTF-8 bytes before checking event identity, sequence or evidence digests. The writer compresses events of at least 16 KiB when the compressed representation is smaller. Smaller events and existing JSON records remain readable. Portable exports retain the original semantic event order.

Run `workflow-state.py archive-events ROOT --run-id WR-ID` to pack an exact run into immutable chunks. Each transaction covers at most 64 events and 64 MiB of original data. Repeating the operation verifies existing references and picks up remaining events. `workflow-state.py restore-events ROOT --run-id WR-ID` restores the original event files byte for byte. Shared chunks remain available for other references. A missing chunk or mismatched digest stops the operation.

The outcome ledger remains authoritative. The completed-task index is scoped to the current process. The reader hashes current ledger bytes on every lookup, rebuilds a changed content generation and returns independent copies from the full outcome API. Each archive read verifies the complete chunk and checks the decoded event ID and run ID against the logical path.
