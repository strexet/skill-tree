# Unity and Review Roles

## Review environment builder

Use an exact authorized project and versioned scene. Record scale anchors, placement slots, camera, light, exposure and scene compatibility. Preserve authored objects and clean temporary specimens after review. Treat a neutral fallback as a technical view.

### Validate a connected location in Unity

Apply the [location placement checks](3d-workflow.md#check-placement-throughout-location-development) to the saved scene after reopening it. Inspect world bounds with parent scaling applied, terrain and rock seams, route edge clearance, sightlines and vegetation exclusions. Cast against the actual supporting surfaces. Check both trunks and crowns against rock geometry. Reconcile grouped mesh ranges with the source instance count before filtering vegetation. Compare the support points, part sizes and visible proportions before and after each prefab swap. Capture a plan, a human scale view and approach views from the agreed camera heights.

Bind the approved route, traveler, lighting and target budget to the scene and build. Exercise the normal input or navigation agent through each checkpoint. Measure ground support and swept clearance throughout motion. Check the intended destination, block the route and observe failure, then remove the obstruction and confirm recovery. Pair a daylight review with a fixed-camera sun toggle. Preserve the route capture, native test results and per-run CPU, GPU and frame measurements from the agreed target. Identify any missing metric and seek approval for a substitute before accepting performance.

### Source-bound lighting for Unity look review

Use realtime lighting while establishing the look. In interiors, motivate local illumination with visible sources such as lanterns, candles or windows. Place point or spot `Light` components at fixtures according to the intended coverage. Record each source and light hierarchy path, color, intensity, range, shadow settings and receiving surfaces. Pair an emissive fixture material with a corresponding light when the fixture is meant to illuminate nearby geometry. For daylight exteriors, start with environment ambient light and a directional sun. Record the active quality level, pipeline asset and camera renderer, including additional-light and shadow support. [Unity lighting settings](https://docs.unity3d.com/6000.3/Documentation/Manual/lighting-window.html) · [URP asset settings](https://docs.unity3d.com/6000.3/Documentation/Manual/urp/universalrp-asset.html)

For each light contribution under review, capture native light-on and light-off frames in the authorized isolated preview. Keep the camera, exposure, tonemapping, emitter material and other lights fixed. Bind the pair to the exact scene revision, light path and toggle state. Inspect the change on a named receiving surface outside the emitter and bloom halo. Review material emission independently when a fixture needs a visible glow. [URP Lit emission settings](https://docs.unity3d.com/6000.3/Documentation/Manual/urp/lit-shader.html)

After look approval, evaluate baked or mixed lighting, Light Probes or Adaptive Probe Volumes against the receiver's indirect-lighting needs. Profile representative content in the intended Player build, quality level and device before choosing batching or instancing changes. Use the Profiler for frame costs and the Frame Debugger for draw events, then recheck the approved look after optimization. [Unity Light Probes](https://docs.unity.com/en-us/engine/6000.3/manual/lighting-overview/direct-and-indirect-lighting/light-probes/light-probes) · [Adaptive Probe Volumes](https://docs.unity.com/en-us/engine/6000.3/manual/lighting-overview/lighting/probevolumes/concept) · [Unity draw-call optimization](https://docs.unity3d.com/6000.3/Documentation/Manual/optimizing-draw-calls-choose-method.html)

### Whole-scene artifact QA before owner review

Inspect the entire assembled Unity scene in the intended target render profile before presenting a look for owner review. Cover all rooms or playable areas, both sides of each traversable transition, and representative modular joins and prop attachments. Review overview and close views at intended camera distances, plus grazing views of door jambs, lintels, thresholds, trim, wall and floor seams, and layered details. Inspect a moving view through each doorway in both directions or a sequence of native frames from before, within and after the doorway on each approach. Include close movement around any suspect seam. Hide editor gizmos for appearance review.

Use geometry inspection to locate duplicate and nearly coplanar visible faces. Check native frames for unstable seams, flicker, gaps and shadow artifacts. Isolate suspect renderers and compare with shadowing disabled when necessary to distinguish depth conflicts from lighting artifacts. Remove duplicate visible faces or give deliberate surface layers distinct geometry. Recheck clearances, collision and lighting data affected by geometry changes. [Unity depth bias and z-fighting](https://docs.unity.com/en-us/engine/6000.3/manual/materials-and-shaders/shaders/writing-custom/shader-writing/sl/writing-shader-render-state-commands/set-depth-bias)

Record the inspected areas, camera positions or paths, target profile, scene revision, findings and native evidence. Geometry inspection locates candidates. Native appearance review confirms the visible result. Correct confirmed artifacts, rerender affected views and adjacent joins, and recheck the complete scene for regressions before presenting the packet. Hold the owner review while a scene artifact or required coverage remains unresolved.

## Unity shader author

Define target pipeline, texture interpretation, exposed parameters and expected passes before authoring a shader. Use S1 brief, S2 visual direction, S3 prototype, S4 implementation, S5 target validation and S6 acceptance and recipe packaging. Review current source and representative material captures. Scope Editor compilation, Player variants and device performance separately.

## Unity VFX author

Define events, timing, dependencies, simulation space, anchors and pooling before selecting a recipe. Use V1 brief, V2 concept and timing, V3 prototype, V4 implementation and dependencies, V5 lifecycle and performance validation, and V6 acceptance and recipe packaging. Verify moving attachments and the actual lifecycle in the intended target. Preserve exact effect, material and recipe revisions.

## Unity art integrator

Verify the accepted source, target profile and write roots. Plan staged import and dependency closure. Preserve owned metadata, semantic references and artist overrides. Run target-specific validation and capture where authorized.

## Art review

Compare current evidence with the accepted brief, requirements and exact revision. Report concrete findings and recommendations, inspect affected checks after corrections and request a current owner decision for the displayed packet. Apply the [shared workflow](3d-workflow.md#creative-stages-and-evidence).

## Unity asset delivery

Follow the [delivery inventory evidence](3d-stages.md#delivery-inventory-evidence) contract. Rehearse conflicts, interrupted writes and recovery on disposable copies of the scoped receiver baseline. Keep injected edits away from the live project. Recheck the target and baseline before an authorized import. Report rehearsal evidence separately from native import and playback results.

Resolve the accepted bundle and authorized receiver. Use a controlled fixture for rehearsal. Game delivery uses the exact authorized game checkout in an isolated worktree, with explicit write and dependency scope, target-specific capture and validation. Plan the initial and repeat import and validate live references within the selected receiver. Preserve unrelated changes and report baseline failures independently. Commit, publication and merge require applicable owner authority.

For a gameplay-facing import, bind the stage and attempt, selected candidate and sealed source artifact to the exact target scene, instance and imported revision. Record the producer's observed coordinate, scale or marker and the receiver's binding, override or cue under the actual environment. Keep required checks, supplementary observations and unavailable native coverage explicit. When the accepted source still matches and a receiver override causes the difference, route to the Unity integrator. When the source fails, return to the earliest affected ArtWorkshop stage. Preserve unaffected stage evidence under the original pins.

## Receiver and control import

Check the accepted export and measured control import pins in the [stage contract](3d-stages.md). Repeat the import in the selected Unity target with the recorded settings. Inspect the hierarchy, dependency resolution, bind pose, clip events and sampled root motion. Retain the independent scene review and owner decision. A matched control import grants no delivery permission.

## Select simulation per garment

Declare optional `references.requirements.garments` during character breakdown. Map each reviewed garment ID to a baseline (`fixed` or `skinned`), named attachment zones and free zones. Leave free zones empty for fitted pieces. Approve references before geometry or performance evidence exists. Use the character inventory at blockout. Only the matching garment job receives the named zones. Keep rigid accessories outside the garment plan.

```json
{
  "schema": 1,
  "step": "cloth",
  "garments": {
    "cape": {"baseline": "skinned", "pins": ["shoulder"], "free": ["hem"]},
    "shirt": {"baseline": "skinned", "pins": ["torso"], "free": []}
  },
  "trials": {}
}
```

Save the example as `garments.json` in the workshop. Run `python3 3d-stages.py --root WORKSHOP --run outfit objects --input garments.json`. The read-only assessment returns a choice, fallback and reason per piece. A cape awaiting a separate mesh keeps the baseline. Never transfer garment settings to the body, shirt or equipment.

Use the [Unity Cloth manual](https://docs.unity3d.com/6000.0/Documentation/Manual/class-Cloth.html). In an isolated Play Mode copy, start with the unchanged skinned renderer. Pass the explicit actor root, a separate eligible renderer, complete disjoint vertex groups, maximum distances in metres and the explicit body capsules to `SkillTreeClothStudy.Begin`. Use zero distance at attachments and positive limits in free regions. Inspect `Simulation` and dispose the study in a `using` block. Restore the original renderer and compare the baseline again. Cloth reacts only to assigned colliders. Check the entire motion for penetration, excessive stretch and motion after stopping.

### Reopen paired evidence

Add one trial per eligible garment under `trials`. Use path and SHA-256 pins relative to the workshop. Use schema 1 on every JSON record. Keep the following evidence.

- Pin `mesh`, `motion`, `scene`, `camera`, `export` and `constraints` under `inputs`. Match the current export and the source clip when present. Record the piece ID in `piece`, the approved zone plan in `garment`, the same mesh pin, `separate: true`, vertex count in `vertices`, `max_distances_m` in vertex order, region-to-index maps in `pins` and `free`, and distinct capsule entries with `path` and `kind` under `colliders`.
- Pin two records under `takes`, keyed by the baseline name and `cloth`. Repeat the exact inputs and record `mode`, `host` (PlayMode), `editor`, `fps`, `first`, `capture` pin and ordered `samples`. Record at least 24 matched samples at 24 Hz or faster. Each row gives maximum attachment error, free-edge displacement relative to skinning, maximum penetration and maximum frame displacement in millimetres. The study guardrails allow up to 2 mm at attachments and body contact and 100 mm per frame. Inspect both captures even when all guardrails pass.
- Pin a `review` naming both current `takes`, the `reviewer` and the preferred mode in `preference`. Greater average drape alone cannot authorize simulation.
- Freeze `hardware`, `visible` and `budget_ms` in `unity.requirements.garment-target` and repeat the same `target` in each trial. Omit unknown fields. Pin paired `players` by mode with matching `mode`, `inputs`, `target`, `host` (Player), distinct `build` pins, discarded frame count in `warmup` and ordered `frames_ms`. Warm up for at least 120 frames and measure at least 120 additional frames per build at the planned visible count. Compare the 95th percentile and report the change. Keep the baseline when visual gain or performance remains unverified or the simulated frame time exceeds budget.

At Unity submission pin `garment-assessment` in technical observations. Include the current `scene` and `export` pins, the complete assessment request under `study` and the actual per-piece mode map under `installed`. Repeat the measured mode map under `garments` in the reopened scene receipt. Reopen every nested pin. Decode both movies against the declared clock. A standalone `fixture: true` request exercises synthetic controls only. A live stage always requires actual recordings. A changed mesh, motion, constraint, capture or build requires fresh evidence for the affected piece. To restore baseline behavior remove the trial, restore the renderer, update the installed map and submit the new scene evidence. Preserve unrelated choices.

### Mounted equipment during playback

For equipped characters freeze an `attachments` map under `unity-motion-review` before capture.
Each stable part ID declares `kind` (rigid, articulated or deforming) and nonnegative maxima
`mm`, `degrees`, `slide`, `depth` and `pixels`. Use SocketError with the approved socket-local
mount for rigid pieces, the hinge for articulated trim and the pinned seam for fabric.
Measure sliding along the support and penetration into the body in millimetres. Measure
articulation against the planned hinge travel. Keep free cloth motion separate from mount drift.

For a pure looping clip match one full period. For a held blend keep the clock unwrapped
through the entire hold and measure at least two cycles for each looping contributor.

For every pose-clock sample record the same `attachments` IDs with measured mm, degrees,
slide, depth, a stable `lod` and `views` keyed by left, right, oblique, front, rear and close.
For each view pair the evaluated `projected` point with the independently decoded `visible`
point in pixels. Both points must fall inside that camera’s decoded frame.
Use null for occlusion. Require coverage at every tick and across all roles.
Resolve detail switches by pinning and replaying each level. If only pixels jump, inspect
batching and skin refresh before adjusting weights. Inspect runtime contact failures separately.
After repair replay every affected camera at both normal and slow speeds.

### Sampled garment clearance

Include `geometry` in each pinned take alongside the depth summaries. Each entry contains
an integer `frame` starting at `first`, `particles` in constraint vertex order and a `capsules`
map keyed by every planned body path. Record each capsule as two sphere centres followed by
radius. Use WorldCapsule after pose evaluation and transform garment points into the same
world space in metres. Reject sheared rigs or unknown particle mappings before capture.
Keep child offsets when transforming the centre. Compare depth in millimetres at each frame
within 0.001 mm and report the closest particle, collider and elapsed time per take.
A depth over 2 mm retains the baseline. Sampled clearance cannot establish continuous
collision safety or replace matched Player budget checks.

### Saved layout inventory

For Unity layout supply `inventory` covering all mesh renderers, including inactive objects
and obstacles parented under a trail. Each row uses renderer `id` (targetObjectId/targetPrefabId
within the pinned scene), global `mesh` ID, `role` and expected final world `bounds` as minimum
XYZ followed by maximum XYZ. Classify each blocking volume as rock or obstacle and every
lamp as lamp. Use ground and nonblocking only for verified exceptions. Check oriented
half-axes against the local X, Y and Z axes of the associated BoxCollider in order.
Use tight transformed vertex bounds for each canopy and the full stand. Split unsupported renderer types for inspection before saving.
Each canopy declares measured `vertices`, generator `tiers`, `perTier` vertex count and ordered
`trunks` IDs matched by position to generator groups. The ridge uses two tiers of 21 vertices.
Never infer stride from the first tree. Each trunk belongs to exactly one group.
For each group record the apex world coordinates X and Z in metres as `apexXZ`. For upright
tiered crowns the highest transformed vertex of every tier must match that point and
the trunk renderer’s horizontal centre within 0.00001 m, before saving and after reopening.
Overlapping crowns still need distinct trunk matches. Hold unsupported layouts for inspection.
Reopen the saved candidate. Record the candidate pin as `observations.scene`, a fresh
`inventory` and `lamps` keyed by lamp ID then every obstacle ID. Record true only after
clearance and the eye-to-diffuser sightline both pass. Preserve approved pitch and dimensions.

For retained outdoor controls use the shared objects `replay` step and one explicit study
folder. Pin source scenes, assets and samples, native Editor logs and XML, then the prior
measurements and Player series. Check all groups before reading the reports. Recompute the
measurements against the verified relative paths. Keep original results immutable.

### Interrupted Play Mode capture

Use a fresh numbered take directory for each isolated launch. Save the command, source
digest, UTC start, elapsed time, exit code, output directory and Editor log. Set a bounded
wait before launching. On timeout collect available diagnostics once and preserve the
failed take. Leave the live Editor, caches and game project untouched. Repeated missing
ILPPTrigger socket messages without current XML indicate a startup interruption.
Record the cause as unconfirmed. A process sample only describes the sampled instant.
A current failing test has a separate verdict. Preserve recovered warnings on a passing run.
