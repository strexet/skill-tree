# Task completion and the monitor

The controller prepares the new task index, the completion receipt and the next outcome ledger in one transaction. Reading completed IDs from disk still sees the previous ledger at the point where the registry derives task claims. An old claim for a just-removed task caused a cold reader to reject the whole project with `orphan-claim`. A returning reader kept a stale snapshot until a subsequent controller write. Two real disposable controllers reproduced the failure. The original reported generation was unavailable for forensic comparison.

[Registry persistence](../common/scripts/run-workspaces.py) now checks the pending completed ID, outcome reference and completed contract for the owning run. A matching removal from the new index releases the claim immediately. The ledger lookup stays unchanged. A live row, a reference alone or an unrelated missing task cannot trigger the new exception. A withdrawn task with an unresolved check can still require reconciliation. The reader continues to reject inconsistent snapshots. After recovery request a fresh observation explicitly.

Run `python3 -B .skill-tree/tests/test-monitor-claims.py` from the repository root. The test pauses before controller finish, inspects the first committed task removal with a second active run and compares new and existing readers. Additional controls cover a remaining reservation, claim conflicts and invalid publication. Run `npm run sync:check` to verify the generated packages. Installed targets need a normal package update before the new writer takes effect.

## Measurement limits

The additional row check runs only for a terminal reference with completion proof absent from the previous completed set. No new file read, lock, background work or model request is required. The worst case includes a linear pass over the already indexed task headers for a new completion.

A local alternating comparison used 48 paired blocks of 12 calls per case with a fixed in-memory ledger result, a synthetic 100-task index and JSON serialization. Median paired changes at removal were +2.32, +5.41, +3.16 and +10.61 microseconds for 1, 2, 4 and 6 open runs. A separate minimal 1,000-row fixture measured roughly 34 to 46 additional microseconds for removal without serialization. Timing includes scheduling noise. Both probes exclude disk, real contention and the rest of the workflow. No automatic observation or performance qualification follows from the samples.
