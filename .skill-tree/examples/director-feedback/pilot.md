# Offline feedback pilot

The [study](study.md) motivates a comparison. The [scorer](../../common/scripts/feedback-pilot.py) measures a local, consented sample. The pilot has no listener, automatic investigations or filing. Keep the report local. Suppress small cells before sharing.

## Plan before collecting labels

1. Obtain permission for the local purpose, evidence, retention window and optional self-report. The host verifies identity, consent, revocation and the permitted case list. A Boolean cannot authenticate permission. Exclude stopped cases. On withdrawal discard private copies, invalidate the affected sample and freeze a new plan.
2. Enroll consecutive or randomly selected eligible decision points in creative and engineering work. Include nonalerts, silent failures, first responses, ordinary refinements and quiet repeated corrections. Group every copy, related run and subsequent revision of a project into one opaque cluster. Keep one decision per case. Assign whole clusters to development or held-out evaluation before inspecting predictions. Match duplicate records at intake. The scorer checks repeated IDs, clusters and run boundaries. The host identifies copies under new IDs.
3. Set the observation horizon, sampling probabilities, minimum independent cluster count, investigation budget and loss of a false alarm, ordinary miss and harmful miss before unblinding. Use the same horizon for every policy. Mark an enriched sample explicitly. Enrichment requires independent prevalence weights for population estimates. The scorer only describes the supplied sample.
4. Freeze the plan with `freeze(plan)`. Archive the resulting digest separately under the study custodian. The commitment binds the case roster, events, partition, costs, thresholds and scoring source. A trusted custodian enforces chronology. A new digest defines a separate experiment.
5. Give two independent reviewers the requested outcome, deliveries and allowed verification evidence without predictions or each other's decisions. Ask whether inspection is warranted, whether an actionable cause exists, and whether harm occurred. Preserve abstention. Ask the owner separately about experienced frustration only when permitted.
6. Call `score(plan, commitment, ratings)` after the labels are sealed. The sample includes development labels to check roster completeness. Only held-out cases contribute to the comparison. Never select a threshold on the held-out sample. Sparse evidence, a severe miss or material disagreement calls for additional review. Any live effect requires separate authorization.

## Data contract

The [executable fixture](../../tests/test-feedback-pilot.py) defines a complete synthetic input. Use opaque SHA-256 references for case, cluster and reviewer IDs. A case contains one scoped event sequence, monotonic seconds from the decision opportunity, and an explicit consent flag. An empty sequence represents silence. A rating contains two distinct blinded votes with nullable Boolean fields, review minutes and an optional self-report. The host discards raw text and keeps any identity mapping outside the sample.

The policy comparison includes no alerts, objections alone, harm or contradiction alone, and each combined threshold. A single-cue baseline fires once per case. A combined policy can flag multiple criteria. Extra alerts count additional candidate episodes in the same case and require a duplicate review. Estimated minutes charge one scoped review per flagged case, including unresolved cases. Delay measures the first hit in seconds. A late outcome outside the agreed horizon remains unknown.

Unresolved inspection votes do not enter the confusion counts. Unresolved severity on a missed positive excludes the cost. The report retains the denominator for each cost total. A harmful miss uses the harm cost once. The uncertainty summary is the minimum and maximum cost per case when each whole cluster is omitted in turn. Fewer than two scorable clusters yield no range. The range measures sensitivity to cluster selection. Population confidence and deployment accuracy remain unknown.

## Rehearsal

Run the following command at the repository root.

```sh
python3 -B .skill-tree/tests/test-feedback-pilot.py
```

The synthetic fixture holds out seven decisions and reserves one for development. The illustrative costs are 1 for a false alarm, 4 for a miss and 20 for a harmful miss. The combined threshold of two gives the following result.

| Workflow | Cases | Hits | False alarms | Misses | Harm missed | Minutes | Mean hit delay | Cost | No-alert cost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Creative | 4 | 2 | 1 | 1 | 1 | 12 | 6.5 s | 21 | 44 |
| Engineering | 3 | 0 | 1 | 1 | 0 | 4 | Unknown | 5 | 4 |

The opposite cost directions in the constructed cases illustrate the value of reporting separate workflows. The example contains no real reviewers or owners and supplies no deployment recommendation.

## Compare the first engineering reply

Use `freeze_early(plan)` and `compare_early(plan, commitment, ratings)` for a new engineering holdout. The test fixture `engineering()` gives a synthetic input. Assign whole projects before labeling. List prior opaque project references in `previous_projects`. The host groups related copies under one project and excludes previously scored projects. Use the same two independent inspection votes as in the main pilot. Keep the case roster, commitment and private results local.

A case covers one delivered criterion and goal. Start elapsed seconds at the delivery. Include the first related direct owner reply and subsequent direct observations of corrections for that criterion. Use one item per event. Separate mixed criteria before scoring. The matched first event and criterion in `first` carry the following host annotations.

- Set `symptom` when the owner identifies an object and observes a current problem. Tentative wording can still describe visible overlap. A question about a possible future problem or a request to check an explanation supplies no observed symptom.
- Set `basis` to `failure`, `contradiction`, `requirement` or `check` only for a discrepancy evidenced by the first reply. A failed CI check qualifies. Otherwise use `none`. Later discoveries belong in the blind outcome evidence.

The prior policy retains immediate cues and compares one, two, three and five missed revisions. The broad addition accepts a symptom. The strict addition also requires a basis. For each policy the report compares the first reply with all eligible signals through 43,200 seconds inclusive. Later attempts count toward the original criterion opportunity. A later message at the same timestamp still belongs only to the full window. Unresolved votes and associated alerts stay separate. Review each project and the sample after removing the run with the most cases. Ties use the lowest opaque run ID. The comparison measures linked replies only. The comparison never dispatches an investigation or a task.
