# Tracking under ambiguous movement

The nearest-position method missed three of six swaps and raised three false alarms in six clean shots. Sparse guides caught six swaps but flagged a clean mirrored turn. Exact projections and an independent reviewer detected the six injected swaps without flagging a clean shot. A second independent reviewer confused both mirrored shots. The sample covers labeled miniature scenes.

## Protocol

The calibration check used eight separate 12 Hz fox regression clips, with clean and altered swap, mirror, turn and occlusion tracks from `2d-regression.py`. The current `2d-tracks.observe` returned findings on all four altered cases and none on the four clean cases. The controls supply observations. The active workflow does not assign anatomical identity from screen order.

The held-out set comprises twelve new 72 by 72 animated sequences at 12 Hz. Each class contains one clean and one altered sequence. The animal is a stylized quadruped and the silhouette is a simplified humanoid. The two markers exchange limbs for three frames at the midpoint. The long pair has 60 frames per shot. Each other shot has 12. All four methods receive the same rendered frames. Source geometry provides additional guides only for the two guided methods. No held-out threshold fitting was performed.

- Pixels associates colored endpoints with the previous pair by the smaller total distance. The first pose establishes identity.
- Pose uses linear interpolation of endpoint guides sampled every fifth frame plus the final frame.
- Projection uses the known orthographic endpoint coordinates for each frame. The method is an upper bound with a matched source. No native renderer accuracy is implied.
- Review uses independent visual annotation on shuffled sheets in temporal order. The reviewer saw no source labels or predictions. The first review took 24 seconds across all 240 frames. A second reviewer timed each pair independently.

## Results

Miss and false alarm denominators are one altered and one clean shot per row. A miss means no detection during the three-frame exchange. An unresolved frame lacks two visible endpoints or has a distance margin at most one pixel. Reviewers could abstain on a whole shot. Recovery means correct original ownership by the final frame of the altered shot. Work counts flagged or unresolved frames for automated methods and all inspected frames for review. Reviewers could use neighboring frames during occlusion.

Machine times are measured microseconds for marker extraction and scoring only. Review times use seconds of wall time for the second pass including tool overhead. Timing does not include fixture drawing. No paid provider calls or external data were used. Monetary cost for internal agent and CPU time is unavailable. The trial uses original fixtures and standard library code. No third-party model or license is required.

| Class | Method | Miss | False alarm | Recovery | Unresolved | Work | Time |
| --- | --- | --- | --- | --- | --- | --- | --- |
| animal | pixels | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 1008 |
| animal | pose | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 1012 |
| animal | projection | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 977 |
| animal | review | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | pooled |
| animal | review 2 | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | 3 s |
| silhouette | pixels | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 999 |
| silhouette | pose | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 1039 |
| silhouette | projection | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 983 |
| silhouette | review | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | pooled |
| silhouette | review 2 | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | 3 s |
| crossing | pixels | 1/1 | 1/1 | 0/1 | 0/24 | 15/24 | 1909 |
| crossing | pose | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 1244 |
| crossing | projection | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 1018 |
| crossing | review | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | pooled |
| crossing | review 2 | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | 3 s |
| occlusion | pixels | 0/1 | 0/1 | 1/1 | 4/24 | 7/24 | 1040 |
| occlusion | pose | 0/1 | 0/1 | 1/1 | 4/24 | 7/24 | 989 |
| occlusion | projection | 0/1 | 0/1 | 1/1 | 4/24 | 7/24 | 955 |
| occlusion | review | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | pooled |
| occlusion | review 2 | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | 3 s |
| mirror | pixels | 1/1 | 1/1 | 0/1 | 0/24 | 9/24 | 1250 |
| mirror | pose | 0/1 | 1/1 | 1/1 | 0/24 | 3/24 | 1194 |
| mirror | projection | 0/1 | 0/1 | 1/1 | 0/24 | 3/24 | 987 |
| mirror | review | 0/1 | 0/1 | 1/1 | 0/24 | 24/24 | pooled |
| mirror | review 2 | 1/1 | 1/1 | 1/1 | 0/24 | 24/24 | 3 s |
| long | pixels | 1/1 | 1/1 | 0/1 | 2/120 | 85/120 | 5289 |
| long | pose | 0/1 | 0/1 | 1/1 | 0/120 | 3/120 | 5609 |
| long | projection | 0/1 | 0/1 | 1/1 | 0/120 | 3/120 | 5268 |
| long | review | 0/1 | 0/1 | 1/1 | 0/120 | 120/120 | pooled |
| long | review 2 | 0/1 | 0/1 | 1/1 | 0/120 | 120/120 | 4 s |

The two reviewers agreed on 10 of 12 shots. The second reviewer missed the altered mirror and flagged the clean mirror. Use an anatomical guide for a mirrored turn even when one observer reports a clear result. The second pass took 19 seconds.

## Decision and limits

No production change follows from the sample. The false alarms came from experimental assignment methods. The active [identity review](../../common/references/2d-workflow.md#identity-across-frames) already requires a pinned review for ambiguity or confidence below 0.8. Keep occluded endpoints unknown. Escalate a crossing, abrupt direction change or reappearance when a guide conflicts with the visible attachment. Check both neighboring phases and the original limb chain. The one-pixel margin applies only to the fixture resolution. The counts do not estimate general tracking accuracy.

Run `python3 -B .skill-tree/tests/test-animation-tracking.py` to regenerate the frame bytes, compare raw digests, replay classifications and verify reported counts. The [trial records](../../tests/fixtures/animation/tracking-results.json) retain the per-shot predictions and timing. The [fixture generator](../../tests/fixtures/animation/tracking.py) supplies geometry and the visual sheets. Historical timing and independent observations remain recorded measurements.
