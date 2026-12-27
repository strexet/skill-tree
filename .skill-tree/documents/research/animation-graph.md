# Animation graph audit

The controller preserves the independent texture branch after a clip change and the motion branch after a material change. An unrelated change to delivery validation invalidated the entire courier history through the shared evaluator fingerprint.

## Inputs and measurements

Run `python3 -B .skill-tree/tests/test-animation-graph.py` against the controller audited at `75e2ab84fb529fcba9d70dfd0077b7dc101b8670`. The disposable fixture completes the animated graph including inventory rehearsal. Change exactly one named input record from revision `one` to `two` with the original pin in place, call `inspect`, restore the bytes and confirm all nine stages return to accepted. Each experiment starts with the same baseline. The measurements exercise source identity. The fixture does not simulate native geometry or measure render time.

| Changed input | Reusable stages | Stale stages | Consumer and reason |
| --- | --- | --- | --- |
| Topology | References through blockout | Detail through delivery | The mesh belongs to the detail input set. Both branches share the mesh. |
| UV | References through blockout | Detail through delivery | The accepted detail blend contains the UV layout. Motion consumes the same blend. A separate UV-only reuse contract is unproven. |
| Weights | References through blockout | Detail through delivery | The rig drives motion. The texture lock also protects weights. |
| Rig | References through blockout | Detail through delivery | Both branches need the same accepted bind data. |
| Material | References through detail and motion | Texture, export, Unity, delivery | The material input belongs to texture. Export joins both branches. |
| Clip | References through texture | Motion, export, Unity, delivery | Motion supplies clip bytes to export. The texture seal remains current. |
| Target setting | References through export | Unity and delivery | A local receiver setting belongs to Unity. A new target identity requires a separate plan. |

Recorded columns follow `DEPENDENCIES` order in `3d-stages.py`. The replay compares all 63 cells and baseline restorations.

```json
{
  "topology": ["accepted", "accepted", "accepted", "stale", "stale", "stale", "stale", "stale", "stale"],
  "uv": ["accepted", "accepted", "accepted", "stale", "stale", "stale", "stale", "stale", "stale"],
  "weights": ["accepted", "accepted", "accepted", "stale", "stale", "stale", "stale", "stale", "stale"],
  "rig": ["accepted", "accepted", "accepted", "stale", "stale", "stale", "stale", "stale", "stale"],
  "material": ["accepted", "accepted", "accepted", "accepted", "stale", "accepted", "stale", "stale", "stale"],
  "clip": ["accepted", "accepted", "accepted", "accepted", "accepted", "stale", "stale", "stale", "stale"],
  "target": ["accepted", "accepted", "accepted", "accepted", "accepted", "accepted", "accepted", "stale", "stale"]
}
```

## Boundary controls

- `3d-library/library.py search` selected a matching generic rig. A different rig and changed resource bytes both lost direct reuse. Catalog discovery grants no stage decision.
- `3d-model-providers.py prepare` bound both provider requests to the approved clay image and packet. A changed clay view made the blockout stale. No provider job was claimed and no credits were spent.
- `3d-stages.py stage_status` checked both directions of a topology or rig seal mismatch in copied state. Every mixed pair prevented export. The test substitutes predecessor seals to isolate the join. The test cannot establish correspondence inside an opaque third-party mesh.
- A local motion revision put motion back in pending and left detail and texture accepted. Export refused dispatch. The delivery consumer depends on the Unity seal. No additional correction follows from the six source categories or the rig mismatch controls.

## Evaluator change

The [stage contract](../../common/references/3d-stages.md) freezes effective rule revisions. The `effective` function in `3d-validation-rules.py` includes the complete validation and stage check files whenever a rule applies. A receiver-only edit therefore changed the reference revision. Two disposable copies of the approved courier, identical except for the loaded package, yielded the following observations.

| Package | Stage checks SHA-256 | Accepted | Stale |
| --- | --- | --- | --- |
| Courier acceptance at `8df925eb0` | `f0706ac24f5b7e576370a2357d3e26c82173deaf3d1baec43197bdb0dc2acfb4` | 8 | 0 |
| Delivery check at `a948f4b12` | `65895d1645962213c3a7db22871bfc90147206f86a9234a2c01261053139165a` | 0 | 8 |

Only the implementation and revision fields changed in the effective reference record. The original courier ends at Unity. The historical package remains sufficient for verifying historical evidence. The later package requires reconciliation before reuse.

Limit 3D rule invalidation to the affected validation code (P-b7e7896d-25c0-45c2-b4dc-b0ef05ca33a2). Retire whole-file invalidation only after scoped fingerprints cover transitive helper changes, real rule edits, legacy receipts and unknown dependencies. Keep conservative invalidation where the dependency set is uncertain. No production changes were made in the audit.
