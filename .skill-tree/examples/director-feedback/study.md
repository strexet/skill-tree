# When should Director inspect a result after owner feedback?

**Recommendation for a pilot.** Evaluate three independent reasons to look closer. A direct objection to a delivered result can justify checking the result immediately. A calm report of lost work, a broken fix or a changed approved detail deserves the same attention. For less explicit feedback, try two distinct unsuccessful revisions of one stable criterion without material progress. Compare the thresholds below before choosing a default. Keep the decision to file a defect separate.

The study evaluates a decision to inspect. Frustration, fault ownership and remedy are separate questions. No live trigger, chat reader, queue writer, service or change to a running pipeline is part of the study.

## Evidence available today

At source revision `e6e0c01dc` the [decision loop](../../common/scripts/decision-orchestration.py) counts distinct failed observations against a stable obligation. The default limit is three. [Core](../../common/scripts/workflow-state.py) blocks two unchanged executed failures. A new source or new evidence can change the key while the owner still sees the same problem. [2D review](../../common/references/2d-workflow.md) retains reopened findings. [3D review](../../common/references/3d-workflow.md) calls for rebuild consent after several failed local repairs and another owner request. An internal repair count does not establish an owner correction.

[Director diagnosis](../../common/scripts/director-audit.py) requires a registered whole project with audit access, the exact run and check attempt, and an explicit request. Missing results and unavailable source proof are coverage gaps. A source repair proposal requires separate authority. [Arbitrary logs and workshop adapter coverage](../../domains/director/capabilities.json) are unavailable. A failed visual review might have no Core check attempt at all. Never invent one.

[Director project capture](../../common/scripts/director-project-setup.py) checks the selected destination and intake permission. [Core capture](../../common/references/pending-task-intake.md#automatic-workflow-error-capture) accepts observed errors including unconfirmed reproduction. A first occurrence may create a high-priority Pending item. Directly submitting a suspected reaction through that route would classify a hypothesis as a defect. Existing independent error reporting continues under the existing contract.

Two external results motivate the separation. [See and Manning](https://aclanthology.org/2021.sigdial-1.1/) found that objections can depend on earlier unresolved exchanges and user preferences. [Google SRE guidance](https://sre.google/sre-book/monitoring-distributed-systems/) separates symptoms from causes and emphasizes useful, low-noise alerts. Neither source supplies a threshold for creative or programming work in Skill Tree.

## Local observations

The 17 December 2026 inventory covers all 15 available local run-story databases with records dated 12–17 November UTC. The read-only query orders each story by sequence and parses the payload. Among 467 events, 143 carry owner origin. The breakdown is 64 feedback, 53 requests, 23 approvals and one each for stop, bug and note. Event origin includes reported speech and reconstructed context. The records cannot establish verbatim wording, independent users or actual emotional state.

- Six journals contain feedback, with 44, 11, 4, 2, 2 and 1 entries. Two journals account for 55/64. Only 58/64 entries carry a task reference. Collapsing equal event ID and text pairs across journals leaves 62 pairs. Copies do not prove separate delivery attempts. Matching text alone can also erase a genuine recurrence.
- Neither of the two owner-proposed Russian alarm phrases occurs as a case-insensitive substring in the 143 owner records. Only one feedback record contains an exclamation mark. Zero literal matches cannot estimate the sensitivity of an expression detector, especially with summaries and translations.
- Three separate clarification sessions ended complete with 2, 7 and 8 rounds and zero final no-progress rounds. Round count includes workflow steps. A long interview can be healthy.

### What would raw thresholds have done?

For threshold N count each journal reaching N once. Also count every owner feedback position at or after N to expose the cost of firing repeatedly. As a weak outcome proxy, count feedback records explicitly referenced by a later agent or reconstruction event of kind bug or failure in the same journal. Use only position for prediction. The last column excludes reconstructed outcomes.

| N | Journals reaching N | Eligible feedback rows | Linked rows still reachable out of 12 | Agent-linked rows still reachable out of 10 |
|---|---:|---:|---:|---:|
| 1 | 6 | 64 | 12 | 10 |
| 2 | 5 | 58 | 10 | 8 |
| 3 | 3 | 53 | 9 | 7 |
| 4 | 3 | 50 | 8 | 6 |
| 5 | 2 | 47 | 7 | 6 |

Twelve linked records point to ten distinct later events. A common event can reference several requests. An installation problem linked to a style discussion illustrates confounding. An absent link leaves the cause unknown. The link counts describe coverage and volume only. With the largest journal removed, N=3 leaves 11 eligible rows and four of seven linked rows. One alert at the first threshold crossing would see a different timeline from the repeated policy.

### Opposing cases from the records

| Observation, paraphrased | Consequence for the rule |
|---|---|
| Two setup choices followed by an added design preference reach three feedback entries. | A raw threshold fires before evidence of repeated failure. |
| A run with one feedback entry has a linked movement bug. A separate scene problem appears under owner bug with no feedback entry. | Waiting for three, or watching a single event type, misses early evidence. |
| A shape reportedly changed after approval. Earlier measurements already show the disputed proportions. The approval views omitted a useful dimension. | Inspect the approval presentation and baseline before attributing a geometry regression. |
| A motion check passed and an owner still reported visible lateral movement. Further work addressed the visible attachment. | A passing numerical check can miss the intended visual property. A later delivery alone cannot certify satisfaction. |
| Multiple revisions improve one aspect of a face while the same contour still needs work. Width receives separate approval. | Track progress per criterion. Preserve earlier approvals and distinguish refinement from a stalled correction. |

### What existing filing records show

Across the retained 2–16 December UTC error ledger, 180 immutable occurrences match the hashes, Pending identities and fingerprints in 126 local groups. Of 129 newly created Pending identities, 73 first reports carry confirmed reproduction and 56 carry unconfirmed reproduction. A further 51 reports reuse an identity, including 30 unconfirmed reports. Three fingerprints span two Pending identities each. A permanent one-ticket-per-signature rule would collapse successor records. Forty-two reports have no run ID and 79 have no task ID. A run-only join would lose evidence. The error ledger and the earlier story sample describe different windows and cannot establish a causal conversion rate. Unconfirmed reproduction does not mean a false report.

## Controlled challenge

Run `python3 -B .skill-tree/examples/director-feedback/verify.py` from the project root. [The cases](cases.json) include public synthetic episodes and aggregate margins. The [offline verifier](verify.py) checks margin arithmetic, scores pre-coded features and explores a small state model. Reproducing original local observations requires separate authorized access. No private journal, message, receipt ID or host path is included.

Each row represents one decision point. The target is whether the constructed facts warrant a bounded inspection beyond ordinary clarification, with explicit stops taking precedence. A suspected loss warrants checking even if a filter later explains the missing data. Some hidden faults deserve review despite no visible cue. Reasons include hindsight. The scoring inputs exclude the reason and the target. A single author specified both the features and the judgments. The first 36 examples left thresholds one and two tied. Four deliberate challenges add an ordinary first miss, a consequential first miss, a planned experiment and a persistent omission. All 40 are design examples, including the four additions. None provides an independent accuracy estimate.

`linked` means a credible owner observation attributable to the delivered result. `heat` marks an alarm-like surface form even in a quote. `objection` marks explicit rejection or strongly expressed concern. `recurrence` marks a reported conflict with a fix claim or prior baseline. `harm` marks potential damage. `failed_revisions` counts distinct delivered corrections failing the same unchanged requirement. `progress` refers to improvement on the affected requirement. A coarse annotation can be wrong. `stop` suspends the dependent action. The contextual rules require a link and no stop. The two naive baselines intentionally omit that protection.

| Policy | Hits | False alarms | Misses | Correct skips |
|---|---:|---:|---:|---:|
| Alarm-like language alone | 3 | 8 | 17 | 12 |
| At least three messages | 7 | 9 | 13 | 11 |
| Direct objection | 4 | 1 | 16 | 19 |
| Baseline conflict or harm | 6 | 0 | 14 | 20 |
| Two failed revisions without progress | 8 | 1 | 12 | 19 |
| Objection and two failed revisions | 1 | 0 | 19 | 20 |
| Any contextual signal, repeat threshold 1 | 17 | 3 | 3 | 17 |
| Any contextual signal, repeat threshold 2 | 16 | 2 | 4 | 18 |
| Any contextual signal, repeat threshold 3 | 11 | 1 | 9 | 19 |
| Any contextual signal, repeat threshold 5 | 9 | 1 | 11 | 19 |

At two, 16/18 alerts match the constructed target and 16/20 targets are covered. Strong preference and an unrecorded experiment cause false alarms. A mild hint, silence, hidden functional failure during visible progress and one consequential miss escape. Requiring both objection and repetition misses the first severe objection and the polite loop. A two-attempt rule has equal unit-loss cost to one in the challenge set. With a missed case costing more than a false alarm, one wins that pair. Between two and three, avoiding five misses costs one extra false alarm. The artificial 50% prevalence cannot predict alert volume in production. For illustration only, at 5% prevalence, even a hypothetical 80% sensitivity and 10% false-positive rate give 40 useful alerts and 95 false alarms per 1,000 decisions. Measure the base rate before showing alerts.

## Investigation and reporting boundary

1. **Resolve the observation.** Use an authorized host observation tied to one project, run or supported standalone session, goal revision, criterion, candidate and source event. Distinguish an owner speaking about the latest result from a quote, a test, a third party, a proposed example or a request for explanation. A vague objection can justify clarifying the disputed result. Missing attribution cannot authorize a project lookup. Respect cancellation immediately.
2. **Compare like with like.** Split mixed requests by criterion. A new preference starts a new goal only for the affected criterion. A paraphrase, transport retry or second note about the same output does not add a failed attempt. Require a returned, distinct correction opportunity. Preserve a linked history across a claimed fix. Compare to the approved version, including scope and presentation evidence. Keep one open investigation per episode and append new evidence without repeating the same alert.
3. **Check the specific claim.** Under a separate audit grant, inspect scoped evidence without mutating the run. Compare requested outcome, observed difference, prior and current output, check coverage, installed generation and contrary evidence. Use the existing exact check diagnostic where applicable. Otherwise require a separately qualified artifact route. With no Director, no authorization or stale evidence, retain a clear gap and avoid background collection. A potential destructive effect calls for immediate containment of the affected operation under existing safety rules.
4. **Report the finding.** State the affected result, observed difference, basis, alternative explanation and next safe action. Avoid statements about the owner's feelings. For example, “Two exports still omit the selected column. The check covers file creation only. Inspect the field mapping before another export.” A changed brief goes to normal revision. An ambiguous complaint stays unresolved. A provider incident needs evidence of a correctable local handling fault before local defect filing.
5. **Decide on filing separately.** Require a specific, correctable fault with independent support such as a before/after mismatch against an accepted constraint or a verified reproduction. Resolve the product queue independently from the Skill Tree maintenance queue. Recheck current generation, recipient, minimal redacted report and explicit intake authority. Bind one stable occurrence to the verified cause. Use the existing live lineage, report the Pending ID, and stop there. A failed submission must reconcile with the same identity. Never feed an investigation's own output back as owner feedback.

## Invariants, assumptions and counterexamples

The following claims cover the observation, triage, authorization and receipt states in the model. The Boolean guards assume truthful inputs, a correct principal, a current project binding and evidence checks outside the model. Formal conclusions stop at the model boundary.

| Claim | Derivation or witness |
|---|---|
| A message count identifies failure. | False. Three clarifying fragments before a new candidate and three unsuccessful revisions can have the same count. Every count-only classifier gives both the same answer and misclassifies at least one. |
| An utterance establishes emotion or cause. | False. A quoted alarm and a real objection can share the entire phrase. A local filter can hide intact data. The ordinary and consequential first misses have identical model inputs and opposite labels. No deterministic rule over the encoded inputs can separate both. |
| Replays and unrelated edits cannot increase the proposed repeat count. | Define the count as the cardinality of distinct failed candidate attempts for one scoped goal and criterion since the last reset. Union with an existing element is idempotent. Filtering by key removes unrelated edits. Without a trusted attempt ID a replay and a fresh delivery can be indistinguishable. |
| Contextual escalation is monotone in the number of failed revisions. | Holding eligibility, goal, progress and all remaining cues fixed, a threshold test stays true as the count increases. A cancellation or changed goal breaks the premise and must supersede the signal. |
| The investigation alone can authorize a defect. | False by construction. A read requires a candidate, exact current scope, audit permission, fresh evidence, permitted origin and permission to continue. An offer also requires correctability, independent proof, a verified destination, separate intake authority and a minimal safe report. Conjunction elimination proves every necessary condition. Of 2,048 Boolean valuations, 32 permit inspection and one permits an offer. Removing any one guard admits the witness with only that bit false. An offer still needs the actual queue writer. |
| At most one live defect exists per queue and normalized cause. | Assume an empty or consistent initial ledger, stable identities and a single serialized conditional commit per transition. Induct on the event sequence. A fresh occurrence reuses the live identity or creates one if absent. Close removes the live binding. Replay, conflict and lost acknowledgement leave state unchanged. A replay after closure returns the original receipt. A new occurrence can allocate a successor. The verifier explores all action sequences through depth six by merging equal states, with two occurrence keys, one conflicting body, close and acknowledgement loss. The 19 terminal states and 335 state/action checks concern one queue and one cause. |
| A prior search is sufficient for concurrent writers. | False. Two writers can both observe absence and both allocate. Four of six ordered read/commit interleavings duplicate allocation without rechecking. A serialized recheck gives zero in the model. A stale grant likewise invalidates an earlier routing decision. Verify the destination and current authority at effect time. |
| Every valid report eventually reaches Pending. | Conditional only. With durable retained intent, a bounded investigation, stable scope and permissions, fair retries and an eventually available serialized writer, the first successful commit creates or reuses the receipt. Replay recovers a lost acknowledgement. With permanent revocation or a lost occurrence key, guaranteed delivery fails. Return a hold instead of guessing. |
| Autonomous recursive escalation cannot occur. | Excluding system-generated follow-ups from eligible owner observations cuts the feedback edge. Relabeling an investigation summary as owner speech reintroduces the cycle. Bound the effort and keep the original origin through every handoff. |
| Omitting raw utterances guarantees confidentiality. | False. A screenshot, path, exception or unique identifier can disclose private content. Use an allowlist, local retention limits, and inspection of all copied fields. Aggregate margins alone cannot prove host-level privacy. |

## Next experiment

Use the ordered follow-up tasks for evidence binding, offline candidates, independent calibration, read-only diagnosis and guarded filing. Keep live activation a separate decision. Start with a consented, local shadow comparison and no owner interruptions. Freeze the interpretation rubric, the acceptable investigation load and the cost of a miss before unblinding.

- Sample creative and engineering runs, alerts and random nonalerts. Keep copies, sibling runs and follow-up revisions in the same split. Compare to current practice and the no-alert baseline. Reweight enriched samples for actual prevalence.
- Have two independent reviewers label inspection value, actionable cause and severity from scoped evidence while blind to predictions. Report disagreements and abstentions. Use optional owner self-report for experienced frustration. Preserve unknown labels. Never infer satisfaction from silence, approval of one region or a later delivery.
- Count distinct episodes alerted, time to first useful check, reviewer minutes, avoidable retries, severe misses, false interruptions, duplicate investigations, actionable defects and wrong-queue attempts. Report raw counts and uncertainty clustered by project or run. With zero independent adverse events in n representative trials, the one-sided 95% upper binomial bound is `1 - 0.05 ** (1/n)` from solving `(1-p) ** n = 0.05`. Even 100 clean independent trials allow about 3%. Correlated episodes and hand-picked examples lack that guarantee.
- Advance only with credible held-out benefit at the predeclared burden, no unauthorized effects in adversarial tests and separate approval for each effect. Sparse evidence, unresolved disagreement or a missed severe case calls for review of the proposed rule. An observed safety violation blocks expansion.

The study covers neither a trained language classifier nor production routing. Cross-language recognition, owner-specific experience, the best threshold, integration reliability and net savings remain open empirical questions.
