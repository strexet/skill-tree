# Future storage model

The pilot models a quiescent file image F, immutable queue identity Q, integer generation G, decoded records P(F), history H, operation receipts R and external projections E. Writers cooperate with one local authority. Assume collision resistance, stable input during capture, atomic database commits and durable storage honoring synchronization. A counterexample rejects the stronger claim in the first column. Proofs concern the stated model. Tests cover specific implementations and schedules. Dynamic external tools and uncooperative processes remain outside the model.

| Claim | Proof or counterexample |
| --- | --- |
| I01 Index determines requirements | Counterexample. Replace an acceptance sentence by another sentence on one line. Headers and line offsets agree, the requirements differ. |
| I02 Ordered bytes survive import | Proof. For every path p the image stores F[p] as one blob under a unique key. Export checks the complete key and digest map. Equality implies identical bytes under the hash assumption. |
| I03 Raw and logical hashes coincide | Counterexample. LF and CRLF normalize to one logical document with different byte strings. |
| I04 Only valid task shapes enter the model | Proof. Acceptance requires the Core parser and exact derived index, followed by unique model insertion. A parse error, invalid header or duplicate identity aborts import. |
| I05 Names identify tasks uniquely | Counterexample. Two same-title requests have distinct IDs. Resolve rejects the ambiguous name. |
| I06 Equal priorities preserve order | Proof. An identical document yields the same parsed sequence. Stable ordering by decreasing priority returns equal keys in original order. Sorting by random ID can reverse a tie. |
| I07 Dependencies terminate | Proof. Every open edge points to an open or completed task. A depth-first traversal rejects an edge to the active stack. Induction on remaining vertices gives finite evaluation of an accepted acyclic closure. |
| I08 Summary grants action | Counterexample. A compact group can omit a required instruction or dependency body. Guarded expansion and the original writer gate remain required. |
| I09 A batch ID alone proves replay | Counterexample. Reuse an ID with a changed item. A request digest mismatch must reject the second request. |
| I10 Either file suffices | Counterexample. Deleting the index loses a checkpoint. Deleting Markdown loses task bodies. The codec requires both. |
| I11 Markdown identifies a state revision | Counterexample. A checkpoint changes partial work without changing a task. A write compares G as well as Q. |
| I12 A matching hash proves no intervening change | Counterexample. A, B, A yields equal endpoint hashes and distinct monotonically increasing generations. |
| I13 Worktree paths identify independent queues | Counterexample. Two Git worktrees can use one locator and canonical Q. Separate database imports would split ownership. |
| I14 Active and archived identities are disjoint | Proof. The schema 3 registry validator rejects overlap and active_run must be null. Schema 2 cannot carry a second authority. |
| I15 New tasks can expand an active snapshot | Counterexample. Append a high priority task outside the required graph. The original frozen ID list and dependency closure remain unchanged. |
| I16 Different roots imply disjoint work | Counterexample. Two roots require one shared dependency. Both contend for the same claim. |
| I17 A valid forward claim proves complete ownership | Counterexample. Delete one required claim. Every remaining link can still point at an admitted task. The authority must also verify required coverage at admission. |
| I18 Exclusive acquisition and release | Proof. Starting empty, acquire requires absence, release requires current owner and token after cleanup. Induction preserves at most one owner per key. A stopped process alone supplies no cleanup proof. |
| I19 Progress belongs to a valid task | Proof. Core validates each progress key against open work or a completed prerequisite under revalidation. Unknown keys fail the predicate. |
| I20 Monotonic counters across concurrent writers | Counterexample without revision checks. Two stale writers each increment 4 to 5. The second commit must see a changed generation and rebase. |
| I21 Disjoint edits always commute | Counterexample. Append two independent equal priority requests. Insertion order changes the next selected task. |
| I22 A stored checkpoint grants authority | Counterexample. Identical bytes can belong to a stopped session with no current instruction. Only explicit authorization enables continuation. |
| I23 Sequential file reads always agree | Counterexample. Read Markdown before a commit and the index afterwards. A version guard or one read transaction is required. |
| I24 Repeatable journal recovery | Proof. Each destination is old, new or foreign. Recovery writes only old entries, leaves new entries fixed and stops on foreign bytes. Each successful step strictly decreases the number of old entries. |
| I25 A last hash check excludes all writers | Counterexample. An uncooperative process can edit between verification and replacement. The proof requires cooperating clients or an enforced fence. |
| I26 An acknowledged retry has one effect | Proof. The unique operation key, request digest, result and mutation commit together. Before commit no key exists. Afterwards equal requests return the receipt and different requests conflict. |
| I27 Existing evidence proves validity | Counterexample. Mutate one byte without changing the path. Digest verification detects the mismatch. Detached external evidence must remain blocked until reverified. |
| I28 Event and checkpoint agree | Proof. A transition stages one complete new image and model, including event, sequence and checkpoint, in one transaction. Atomic commit exposes either the old tuple or the new tuple. |
| I29 Navigation is always current | Counterexample. A crash after queue persistence but before navigation refresh leaves an old digest. Rebuild and compare the entire manifest. |
| I30 A database transaction covers external effects | Counterexample. File publication can fail after commit. A durable intent plus verified idempotent reconciliation is required. |
| I31 Independent legacy writers are safe | Counterexample. An old binary updates a stale projection after activation. Reject conflicting authority and fence legacy writes until reverse export succeeds. |
| I32 Storage size determines model input | Counterexample. Identical files support both compact discovery and complete reads with different serialized token counts. Count complete model traffic separately. |

The file codec verifies structural validity, the byte envelope and the normalized projection. External evidence, deployment authorization and actual consumer behavior require separate qualification. The inventory covers source access patterns and generated package families. An unclassified new source path invalidates the inventory check.
