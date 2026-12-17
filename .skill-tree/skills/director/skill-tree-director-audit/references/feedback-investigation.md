# Scoped feedback review

Director Audit supports two explicit commands. Neither command starts work, writes to the queue, reads chat history or infers emotion. The host checks consent, origin and the exact brief before preparing a local request. Use private files with owner-only access. Keep the files out of version control and shared receipts. Remove requests, measurement records and results when permission ends or the approved retention window expires. Treat stable references as private.

## Compare without dispatch

Run `python3 -B scripts/director-entry.py feedback-shadow <director-root> --input <stream.json>` in the installed Director Audit package. The stream contains `scope`, `events` and the Boolean `consent`. Only true permits replay. The maximum request size is 512 KiB. A session holds at most 512 events and 32 criteria per event. Session memory closes after comparison. The holder must delete retained input files separately.

Use lowercase SHA-256 references for opaque IDs and measurements. The scope contains the SHA-256 of the UTF-8 area ID as `project`, the canonical Q-ID as `queue`, a WR-ID as `run`, a T-ID as `task` and an opaque `artifact`. Standalone SS-IDs support comparison only.

Each event repeats the scope. Include a stable `event` reference, a consecutive one-based `sequence`, a positive `delivery` number, distinct output and attempt references in `candidate` and `attempt`, an authenticated `origin`, a speech `context` and `items`. Only direct owner observations qualify. Preserve the same delivery, candidate and attempt across paraphrases. Never relabel an investigation or an assistant summary as owner speech. A stop cancels the comparison.

| Field | Allowed values |
|---|---|
| origin | owner, assistant, investigation, unknown, third-party |
| context | direct, quoted, uncertain, praise, experiment, sarcasm, example, stop |
| item.criterion | Opaque reference to one acceptance criterion |
| item.goal | Positive revision number. Increment for a changed requirement |
| item.result | change, miss, progress, approved, comment, unknown |
| item.cue | none, objection, broken-fix, regression, harm |

A miss describes one failed correction delivered to the owner. Use a comment for an initial objection without an attempted fix. Evaluate mixed criteria separately. Approval, progress and changed intent reset the applicable sequence. The optional local `objection` helper in `feedback-signals.py` recognizes selected direct Russian and English questions. The host determines context before calling the helper and discards the text. A phrase alone cannot authorize an investigation.

The output compares one, two, three and five missed revisions. Each threshold also accepts a direct objection, harm or contradiction. The host selects an open episode and an explicitly evaluated threshold. The offline pilot uses `freeze` from `feedback-pilot.py` before independent labels and `score` after labeling. The pilot has no activation authority.

Each threshold has an episode list in `thresholds` and a run summary in `notifications`. The top-level binding identifies the first triggering delivery. Each entry in `trace` records the contributing event, delivery, candidate, attempt and reasons under the same criterion and goal. Keep feedback about a shipped build on that build while a source fix awaits packaging. When combining sessions, call `group_by_run` separately for each threshold. Use `match_causes` with exact delivered criteria to score wrong reasons even when two alerts share a run.

## Corroborate a brief request

Optionally supply up to 512 separate `verification` records in a shadow stream. The trusted host authenticates the measurements and creates stable opaque references. Each record repeats the exact `scope`, owner `event`, `criterion`, `goal`, `delivery`, `candidate` and `attempt`. Include SHA-256 references for the source `check`, the distinct `observation` and the `symptom`. Use the same observation reference for repeated copies of one log entry. Omit log text and device data.

Set `source` to `test`, `device` or `log`. A `finding` of `failure` supports a signal. A log requires two distinct observations of the same `actionable-warning` symptom for the same owner request. A `clear` record supplies no support. Only a direct comment or miss can receive corroboration. A change of goal, progress or approval retires the earlier evidence. The result retains matching check references in `verification`. Verification alone adds no owner miss. The host still needs separate authority for inspection.

## Inspect one open episode

Run `python3 -B scripts/director-entry.py feedback-investigate <director-root> --input <review.json>` only on an explicit audit request. Use a whole registered project with audit access and the exact admitted task and available run checkout. Include the original `stream`, `area_id`, selected `episode`, integer `threshold`, Boolean `audit`, Unix expiry seconds in `expires` within one hour and the SHA-256 of the reviewed evidence file in `evidence_sha256`.

The authorized host supplies a private measurement record under the canonical child at `.skill-tree/local/feedback/<WR-ID>/<episode>.json`. Limit the record to 16 KiB. Bind the same scope, episode, criterion, goal, candidate and attempt. Include the observed Git HEAD in `revision`, the installed profile digest in `profile` or null for an absent profile, and the measuring principal reference in `observer`. Record comparable hashes of the requested, previously approved and observed criterion values as `expected`, `approved` and `actual`. Use null when approval is unavailable. Use one normalization and unit for all three measurements. The host verifies the original artifact, the measured values and the principal. Hashes establish byte identity only.

Set `context` to stable, intent-changed, provider or unknown. Set `check_attempt` to the exact related C-ID or null. A selected check uses canonical diagnosis in the same project, run and task. The result states supporting and contrary evidence, coverage gaps and the next action. A missing check leaves a visible gap. A mismatch alone cannot establish cause. Missing authority, stop, stale evidence, an unavailable run or an invalid request yields a hold. Resolve the specific prerequisite before a new request.

## Check the delivery terms

Use the optional `delivery_review` object in the same private measurement record. The trusted host verifies the original promise, permissions and current review state from the authorized project. The reader checks the record digest and current delivery binding. Choose one `kind` per evaluated criterion.

- For `installation`, include the promised candidate hash in `promised`, the `installed_build` and `delivered_build` types (debug or release), opaque hashes for `installed_signature` and `delivered_signature`, and `failure` (signature-conflict or other). A different promised artifact stays eligible for review. When the intended debug and release builds use different signing identities, a confirmed signature conflict calls for a matching signed package or a separate installation. Preserve device data.
- For `merge`, set `promised` to pull-request or merge and `authority` to owner or pipeline. An owner-reserved merge stays with the owner. Evaluate other unmet promises separately.
- For `ci`, supply a fresh list of up to 32 entries in `reviews`. Each entry contains the exact `scope`, `check_attempt`, `record_sha256`, an opaque SHA-256 `reference` and a `state` of investigating, repairing or closed. Only a current failed check with a matching active record yields `existing_review`. Follow that reference in the private project. Closed and unrelated records leave a distinct failure eligible. Ambiguous active references require clarification.

The host refreshes the record before each read. A result giving installation guidance, reserving an owner action or linking an existing check cannot enter the filing path.
