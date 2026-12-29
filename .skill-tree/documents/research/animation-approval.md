# Animation approval audit

The Unity controller accepts an animated character with a current appearance decision and no contextual motion receipt. The separate motion verifier correctly blocks missing and mismatched decisions. The two checks therefore protect different boundaries.

[Model review](../../common/references/3d-workflow.md) assigns G5 to Unity appearance and G6 to applicable character motion. [Stage evidence](../../common/references/3d-stages.md) requires independent playback of animated scenes before owner review. The stage controller maps Unity approval to G5. The workshop entry point supplies rooted records and digests. The review transition verifies the selected stage and presentation.

| Path | Caller and prerequisite | Target and binding | Observed evidence and authority |
| --- | --- | --- | --- |
| Blender only | `3d-stages.py` submit and review after detail | Motion clip, current attempt and candidate digest | Independent review accepts source motion. No Unity environment or G6 decision applies. |
| Static Unity | `3d-stage-checks.py` evaluate and `owner_proof` after export | Exact scene, receiver and export. Live receipt declares animated false | Owner accepts G5. G6 has no movement to assess. |
| Animated Unity | `3d-stages.py` review and approve after technical checks | Target checkout, Unity candidate, shot and playback pins | Missing playback held review. Valid playback allowed owner review. The graph sealed G5 only. |
| Imported clip | `unity_motion_checks` and `review.py` validate_context | Receiver clip, full primary interval, contacts and scene hash | A fixture without a Blender motion stage still required playback. Missing primary clip coverage failed G6. |
| Revision | `review.py` transition and `3d-stages.py` stage_status | Target scope, packet digest, stage fingerprint, asset revision and exact preview | Old, substituted and missing decisions failed the individual transitions. Replacing G5 made Unity stale. Replacing G6 left Unity accepted. |
| Delivery | `dependencies`, `frontier` and `preserved_delivery` | Unity seal, planned receiver and inventory receipt | Unity is the sole graph predecessor. Inventory proof verifies file changes. The stage lacks a separate motion receipt dependency. Delivery authority stays with the owner. |

## Disposable replay

The source revision for the audit is `a948f4b1259e60af16ee8688d8d0d484ec91bb9d`. Run `python3 -B .skill-tree/tests/test-animation-approval.py` for current synthetic controller and contextual controls. Fixture decisions grant no production authority.

For the retained native observation, use the matching courier package from `8df925eb0` and the accepted studio04 receipts on an isolated copy. The later evaluator revision invalidates the historical validation implementation digest. Restore the original reviewed Unity attempt on the copy, retain the G5 evidence and omit all G6 files. Replay the original host receipt with the stage approve operation. Inspect the graph before and after substituting each host file. The actual owner approved both presentations. The replay measured the files required by the verifier. No decision was fabricated and the original workshop stayed unchanged.

Run the common and example workshop review CLIs on each original packet with the matching trusted host digest. Repeat the transition function with a missing host, stale revision and the opposite stage decision. The following machine-readable record captures the results. The native replay requires the private workshop and does not run in portable tests.

```json
{
  "before": {
    "blockout": "accepted",
    "clay": "accepted",
    "detail": "accepted",
    "export": "accepted",
    "motion": "accepted",
    "references": "accepted",
    "texture": "accepted",
    "unity": "owner-review"
  },
  "g5_only": "accepted",
  "proof": {
    "review-input": {
      "path": "Mount-G5-document.json",
      "sha256": "dcddd63bc4d3d6abbb3cf69f913019fe090c59a41419013f294c45eb0b06bf01"
    },
    "trusted-host": {
      "path": "Mount-G5-host.json",
      "sha256": "a8b3c15a2c0a784373d2dc66c741764af50030fe3e6efb6bc7cf630dfd4a13a8"
    }
  },
  "g6_present": false,
  "target": {
    "checkout_id": "courier-unity-r1",
    "id": "skill-tree-sandbox",
    "revision": "575d260572d9c95c63f829c7ff04611bc2efd483d7fec0a796928a4d3341c05b"
  },
  "rev": "courier-unity-studio04",
  "G5": {
    "current": "owner-decision-verified",
    "missing": "blocked",
    "stale": "blocked",
    "swapped": "blocked",
    "common": "owner-decision-verified",
    "example": "owner-decision-verified"
  },
  "G6": {
    "current": "owner-decision-verified",
    "missing": "blocked",
    "stale": "blocked",
    "swapped": "blocked",
    "common": "owner-decision-verified",
    "example": "owner-decision-verified"
  },
  "changed_G6": "accepted",
  "changed_G5": "stale"
}
```

## Disposition

Bind applicable G6 motion decisions to Unity acceptance and delivery (P-9360dbd7-f383-44bf-88d0-86fef4ba96b8). Require the applicable G6 decision to survive inspection and predecessor checks alongside G5. Preserve one explicit owner response covering both displayed packets. Keep the static and source-only routes unchanged. Retire the appearance-only path for animated character acceptance after checking imported clips, revisions and stale evidence through the delivery boundary.

The replay found no duplicate prompt requirement. No live game delivery, new native import or unsupported approval was attempted. The audit changes only research and tests.
