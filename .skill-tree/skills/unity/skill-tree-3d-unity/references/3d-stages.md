# ArtWorkshop stage controller

Use the stage controller when a 3D request advances a new or existing staged asset. The controller provides explicit dispatch, revision and approval state. The host selects and runs the applicable production tool, records the actual producer, and routes independent visual review. The controller owns ordering, the frozen input packet, current artifact checks, and retry state. The review implementation belongs to the source ArtWorkshop review directory. The synchronization command refreshes the standalone review snapshot before composing installed skills.

## Select scope

Resolve the workshop root, asset and target. Use the existing operating instructions for [references and geometry](3d-workflow.md), [motion and asset types](3d-authoring-roles.md), and [Unity and delivery](3d-unity-roles.md). Use one workflow per asset and authorized scope. Use the latest accepted references for revised work. Catalog lookup and optional stylization precede the references stage. The common entry point follows the full requested graph. A focused entry point stops at the requested stage and consumes the existing accepted predecessor steps.

Use the bundled script, with an input file relative to the workshop root. A source checkout keeps the matching canonical script under `.skill-tree/common/scripts/`.

```sh
python3 scripts/3d-stages.py --root "$WORKSHOP" --run lantern-r1 init --input plan.json
python3 scripts/3d-stages.py --root "$WORKSHOP" --run lantern-r1 next
```

The plan has `schema: 1`, `asset`, `target`, `goal`, optional `motion` and `orthographic` booleans, and a `stages` object. Include exactly the predecessor closure of the goal. A live target contains the exact ID, revision and checkout ID. A fixture target uses a stable string ID. A plan for Unity delivery includes references, clay, blockout, detail, texture, export, Unity and delivery. A moving asset also supplies motion, which starts from detail and joins texture at export. A plan for a clay-only model can stop at blockout or detail. Each stage defines `inputs`, `allowed`, `protected` and `shots`. Inputs use a map of named `{path, sha256}` pins. The other fields are lists of scope descriptions, protected quantities or features, and stable shot IDs. Orthographic plans include front, left profile and top. The planned symmetry checks supply opposite views when applicable. Keep fixed shot roles tied to pose, framing and subject landmarks. Reference requirements freeze `shot-states` keyed by shot. Motion requirements freeze every clip in `clips`, with `minimum-samples` and `max-slip-m` per clip. Geometry requirements freeze protected baselines in `protected-values` with a value and, where applicable, tolerance and unit. Unity requirements name required `controls`, including controls for an animated review scene.

### Motion reference phases

When a motion route uses several reference states, freeze `motion-phases` in reference requirements. A reference-only study can use the same contract. Map stable limb IDs in `limbs` to anatomical bindings such as `{"side":"left","chain":"foreleg","anchor":"shoulder"}`. List every distinct state once in ordered `phases`. Each entry contains `state` and a `contacts` map of every limb ID to a boolean. Give repeated poses distinct state IDs if support differs. Keep mirrored modeling sets neutral.

Use the same shots for color and clay. Each view records the planned state and an expression. In `anchors`, report each limb's observed binding with boolean `contact` and `visible`. Confirm occluded chains from another view in that phase before submission. A missing view or changed binding appears in the technical findings with the limb, phase and shot. Reviewers check the observations against the actual panels.

### Project reference style

New stylized G1 plans use the active project style. Each Unity project root owns a distinct scope and local history. An ArtWorkshop catalog root uses the verified local target binding and a stable scope based on the catalog project, repository identity and project subpath. A workshop without a project binding can produce neutral references in a scope local to the workshop directory. The neutral baseline uses readable forms, restrained surface detail and lighting that makes shapes clear.

Use `python3 scripts/3d-stages.py --root "$WORKSHOP" --run lantern-r1 style --input style-request.json` with `schema: 1` and the normal `target` object to read the scope and current revision. An update adds a `directive` artifact pin. The pinned schema-1 record contains `origin: "owner"`, `scope: {"kind": "project", "project": <returned scope>}`, the current `predecessor` revision, the actual owner `observation` and source `reference`, the `operation` and `changes`. The host records a project directive after the owner explicitly requests project-wide scope. A concurrent change requires the current predecessor and a matching observed instruction.

Style fields include `form`, `surface-detail`, `lighting`, `rendering`, `genre`, `mood`, `palette`, `realism` and `treatments`. The initial revision sets the first three fields. `add` sets unset fields and combines treatment lists. `replace` operates on explicitly named fields and can clear a nonbaseline field with `null`. Each stored revision carries complete effective fields, source evidence and the predecessor revision.

A plan can set `reference-style` with a local `directive` pin. The directive names the plan asset in `scope: {"kind": "asset", "id": "<asset>"}` or the exact `scene` named in the plan's `reference-style` object. A local directive omits the project predecessor and applies to the current reference request. An expressly realistic study uses `reference-style: {"mode": "realistic"}` and bypasses project stylization.

A live owner direction also requires a separate `trusted-host` artifact pin alongside `directive`. The host record uses schema 1, `origin: "skill-tree-host"`, the resolved `project` scope, the exact `directive` artifact pin and a `receipt_reference` matching the observed owner source. The trusted host writes the record from the actual owner observation.

The G1 attempt exposes the frozen `reference-style` packet with the effective style, exact project revision when applicable and packet digest. A project style change leaves existing snapshots available. A G1 `revise` resolves a fresh style and may supply a new `reference-style` object inside `resolution`. A changed project binding requires a new local directive with matching host evidence or explicit removal using an empty `reference-style` object. Repair and reconciliation reuse the existing style. A workflow created before style support resumes with the original packet. Explicit G1 revision can select style for the next attempt. The stage seal retains the exact reference packet, and artistic acceptance continues through G1 and G2.

### Configurable validation rules

The workshop root accepts an optional `validation-rules.json` containing `schema: 1` and an `overrides` array. Each entry names a `scope`, a `rule` and at least one of `enabled`, `severity` or `parameters`. The `stage`, `task-type`, `asset-family` and `asset` scopes also name a `selector`. The `project` scope applies to the current workshop root. Precedence runs from catalog defaults through `default`, `stage`, `task-type`, `asset-family`, `project` and `asset`, with the last matching entry controlling each declared field. Entry order has no effect. Duplicate scope, selector and rule combinations, unknown selectors, unknown rules and invalid parameter values reject configuration.

```json
{
  "schema": 1,
  "overrides": [
    {
      "scope": "asset-family",
      "selector": "static-prop",
      "rule": "protected-form",
      "parameters": {"minimum-features": 2}
    },
    {
      "scope": "asset",
      "selector": "lamp",
      "rule": "consistent-views",
      "severity": "advisory"
    }
  ]
}
```

The plan selects `task-type: "creation"` or `"revision"` and a stable `asset` ID. The default task type is creation. The `asset-family` values are `quadruped`, `humanoid`, `other-biological`, `static-prop`, `mechanical` and `unclassified`. A resolved anatomical neutral pose supplies the corresponding family and rejects a conflicting explicit value. A new live motion plan identifies an applicable family from the actual brief and rig. A static prop uses a route without motion. A live motion attempt from a legacy plan requires a current plan before new production or acceptance. Stored accepted records remain readable. The `next` command reports a blocked step when a new downstream handoff requires current motion acceptance.

| Rule ID | Applicability | Evidence and parameters |
| --- | --- | --- |
| `consistent-views` | References | The technical report supplies comparable poses, expressions and anchors. `minimum-anchors` is a positive integer. |
| `protected-form` | Blockout and detail | The technical report supplies candidate measurements against frozen protected baselines. `minimum-features` is a nonnegative integer. Static props default to at least one feature. Planning and dispatch reject a required minimum above the number of frozen features. |
| `biological-segment-lengths` | Motion for quadrupeds, humanoids and other biological subjects | The technical report pins measured Blender lengths. The required tolerance of one micrometre and required severity are protected. |

Run `python3 scripts/3d-stages.py --root "$WORKSHOP" --run lamp-r1 rules` to preview the effective revision, settings, evidence and origin of each decision. The stage packet freezes the effective revision. The technical record references the unique attempt and exact artifact set. The independent review references the candidate digest, including the technical report pin. Required failures hold the stage. Advisory failures remain visible in the attempt for review. Configuration changes that alter a frozen effective revision make the current attempt stale. Reconcile the original attempt and any associated side effects before issuing a new packet. The controller retains the archived packet, measured results and review.

The authored registry in `3d-validation-rules.py` owns stable IDs, applicability, parameter defaults, declared evidence, severity and definition revisions. Add a new stable ID with a matching evaluator and representative fixtures. Increase the definition revision when the contract changes. Retain a retired ID with lifecycle `retired` and keep the retired rule records. A retired definition appears disabled and rejects new enablement. Regenerate standalone copies from the authored source.

#### Length evidence for biological motion

Motion requirements include a `bone-segments` map keyed by the anatomical segments covered by the brief and evaluated rig. Each segment names the rig `bone`, the distinct anatomical `head` and `tail` markers and the positive `bind-length-m`. Cover both sides and all applicable clips. The frozen temporal review supplies the sampled action ranges. The producer measures evaluated joint marker distance and evaluated bone length in world metres at every quarter-frame from start through end, including both sides of each loop seam.

The technical report pins `bone-bind-lengths` and `bone-lengths`. The schema-1 bind receipt has `kind: "biological-bind-lengths"`, the exact admitted detail Blend `source` pin and a `rest-lengths-m` map covering the complete anatomical bone inventory from the admitted source. Measure rest distances in world metres on the admitted geometry or rig. Every measured anatomical bone must match one planned segment and the corresponding frozen bind length.

The schema-1 `bone-lengths` record has `kind: "biological-segment-lengths"`, the exact `scene`, candidate `blend` and `clip` pins, the frozen `segments` map, and `clips` indexed by the planned clip IDs. Each clip contains the exact Blender `action` and ordered `samples`. A sample includes an integer `tick` in quarter-frame units and `lengths` keyed by every segment ID. Each length record holds `joint-m` and `bone-m`. The motion capture pins the same Blender scene, candidate revisions and actions. The independent playback review covers reach and visible deformation alongside the measured evidence.

A separately recorded owner instruction may permit a length change for specific clips and segments. Put the instruction pins under `bone-length-exceptions` in the motion requirements. Each schema-1 decision record supplies `kind: "bone-length-exception"`, `origin: "owner"`, the exact `asset`, nonempty `segments` and `clips` lists, the observed `instruction` and the source `reference`. Each listed segment and clip must exist in the frozen plan. Exceptions cover only the listed pairs and retain every sample and both measurements.

### Neutral symmetry contract

For a new live plan, freeze a top-level `neutral-symmetry` object with a resolved `kind` and a `basis` pin. Use the [neutral modeling rule](3d-workflow.md#exact-symmetry-in-the-neutral-model) to interpret the brief. Ask for clarification when symmetric or intentionally asymmetric intent remains uncertain.

- For `kind: "mirrored"`, record `symmetry_frame`, one or more uppercase `axes`, the exact Blender `scene`, the complete list of Blender mesh names in `subjects`, the closed meshes in `closed_subjects`, a neutral pose type in `pose` and the shared shot state in `state`. Available pose types are `humanoid-t`, `humanoid-arms-down`, `quadruped-square`, `species-neutral` and `object-neutral`. The basis supplies design provenance. Front, side and top belong to the shared neutral reference state. Clay uses the identical set of neutral modeling shot IDs.
- For `kind: "asymmetric"`, record the exact owner-authorized geometry `scope`. Point the basis at a schema-1 decision artifact with `origin: "owner"`, `choice: "asymmetric"`, the matching scope and the observed instruction in `observation`.
- For `kind: "not-applicable"`, record `asset_class: "location"` or `"effect"` and pin the basis for a layout without a modeled subject. Route individually modeled symmetric props through the mirrored contract.

For mirrored references and clay, submit `observations.neutral-reference-symmetry` as a pin for the stage-specific schema-1 receipt. The receipt includes `kind: "neutral-reference-symmetry"`, `state`, `symmetry_frame`, `axes`, a `primary` color or clay sheet pin and `shots` with the exact candidate image pins. The `checks` object maps each axis to inspected `views`, a separately pinned `comparison` overlay in the candidate artifact map, `unmatched_landmarks` and `unmatched_outline_regions`. A passing comparison has empty mismatch lists. The overlay shows reflected geometry landmarks and outlines in the calibrated view or the approved projection. The independent reviewer inspects the overlays and neutral pose before authoring handoff.

For mirrored blockout and detail, submit `observations.neutral-geometry-symmetry` as the pinned receipt from the Blender symmetry inspector. The receipt binds the exact Blender asset hash, scene, coordinate frame, axes, subject list and closed subject list. Both `bind` and `evaluated-neutral` must pass. Every declared plane requires zero unmatched vertices, edges and faces under exact coordinate and connectivity reflection. Each declared closed mesh requires zero boundary and nonmanifold edges, duplicated center vertices and degenerate faces. A visual or numeric finding holds the current stage for repair. The motion stage uses clip evidence and permits intentionally asymmetric phases.

Run the bundled native inspector from the main 3D or Blender geometry package. Select the actual scene, frame and complete scope from the packet. Omit `--closed-subjects` for a scope without closed meshes.

```sh
blender --background candidate.blend --python-exit-code 2 --python scripts/3d-neutral-symmetry.py -- \
  --scene Scene --symmetry-frame world --axes Y --subjects Body --closed-subjects Body \
  --output neutral-geometry.json
```

## Execute the next stage

- `next` lists eligible steps and any outstanding action. `inspect` also exposes historical attempts. Start only a stage in the selected request. Pass `stage` and a stable producer `actor` to `begin`. Retain the returned attempt ID and frozen inputs. A replay returns the existing attempt. Reconcile artifacts and original tool state before repeating a side effect.
- The host dispatches the selected author with only usable stage inputs. Geometry uses approved clay and model files in an isolated authoring context. Keep color out of the geometry handoff. A protected rebuild uses the existing authorization and supplements the matching clay views where helpful.
- `submit` takes `stage`, `attempt`, producer `actor` and a `candidate` with `revision`, named `artifacts`, and a `technical` report pin. The mandatory primary output is color, clay, blend, blend, blend, clip, export, scene, or delivery respectively across the named stages. Visual stages also pin one artifact per planned shot.
- The technical report has `schema: 1`, `attempt`, `stage`, the canonical SHA-256 of `candidate.artifacts` in `artifacts`, a boolean `checks` map, and structured `observations`. Use the named observations below. A technical result supplements native evidence and review. Preserve actual source and runner outputs in the workshop evidence.
- `review` takes the current `stage`, `attempt`, and a separate `review` pin. The record has `schema: 1`, `reviewer`, `attempt`, the returned `candidate_digest` in `candidate`, and a `shots` object. Each shot records the exact candidate `artifact` pin, `result` and a concrete `observation`. Failed shots also identify `finding`, `region` and `expected`. An independent reviewer inspects every required candidate view before the coordinator presents the result.
- `approve` takes the current `stage`, `attempt` and `trusted_host` pin for the actual observed approval. The candidate also pins `review-input` with the existing ArtWorkshop owner-decision contract. The review components and current stage inputs include `workflow-artifacts`, the canonical SHA-256 of candidate artifacts excluding `review-input`. The shared review verifier enforces the current G1, G2, G3, G4 or G5 decision against the exact displayed preview and prior approvals. Preserve host origin and the actual presentation record. A plan with `fixture: true` accepts fixture decisions only and provides no production evidence.
- Keep each approved artifact set separate. The stage controller verifies the previous packet and fingerprint against the accepted graph and derives the artifact digest from the sealed predecessor. For portable review across different artifact sets, include `workflow_artifacts` on each applicable trusted `previous` entry. Use the approved digest of the named artifacts excluding `review-input`. The verifier recomputes the predecessor fingerprint with the approved digest and the current shared inputs. The current review packet and displayed preview remain unchanged.
- `repair`, `reconcile` and `revise` take the current `stage`, `attempt` and a `resolution` with a named `method` and concrete `reason`. State repairs return to the same stage and keep previous findings. Reconciliation also requires the original actor and an `evidence` pin documenting the original attempt. Authorized revision or reconciliation can replace `inputs` with current pins. An unchanged finding after the same repair method requires a new diagnostic angle, a different scoped method, or an owner decision. Recheck any dependent stage whose predecessor seal changes. Reuse other accepted receipts.

## Model provider dispatch

The asset plan accepts an optional `provider` with the value `blender`, `meshy-cli` or `tripo-studio-mcp`. An omitted value uses the local Blender and agent route, including existing saved runs. A selected remote provider requires a blockout stage. A provider change requires a new explicit asset plan revision after reconciliation of any original outstanding job. Later stages consume the normal accepted Blender artifacts.

The installed ArtWorkshop host performs the native CLI or MCP operation. Confirm the selected account, tool schema, model and export eligibility before dispatch. Availability for an explicit provider is a prerequisite for the affected attempt. Fixture dispatch instructions are for offline substitutes. Live dispatch requires the actual owner approval captured by the host.

Use the named, accepted clay view for single-image blockout. The host can inspect the exact current quote using a nonmutating provider preview or the current documented rules. Do not report the estimate as an observed charge.

1. Run `begin` for blockout with an actor after clay approval. Call `provider-prepare` with the same `stage`, `attempt` and `actor`, an opaque `account` identifier, `operation: "generate"`, the approved shot name in `input`, the `settings` object and an `estimate` with integer `credits` and a `basis` of `documented` or `preview`. Generation settings include the exact `model`, `texture`, `pbr` and the `texture_quality` enum `standard`, `detailed` or `extreme`. Match the supplied options to the connected schema and price before presenting the request.
2. Present the named provider and account, authorized reference, settings and quote. Receive the owner's explicit approval for upload and cost. The trusted host records a separate schema-1 approval with `origin: "skill-tree-host"`, `decision: "approve"`, the prepared `request_sha256` and stable truthful `presentation` and `response` references for the current presentation and owner response. A fixture uses the `fixture` origin. Pin the approval file and pass the pin as `approval` to `provider-claim` with `action: "submit"`, the same account and `available: true` only after checking the adapter. A changed request requires a fresh approval.
3. Execute the returned dispatch once, outside the stage writer. Recheck the bound account and the SHA-256 of the exact reference bytes before upload. For Meshy, replace `{verified-reference}` with the local path to a verified copy of the pinned reference and execute the argument vector as an async CLI operation with JSON output. Use the configured official Meshy CLI launcher in place of `meshy` when the CLI is available through a package runner. For Tripo, check the connected tool schema, request the specified image upload grant and PUT only the verified bytes with the granted headers and MIME type. Replace the `image_key` marker with the returned object key and invoke the specified model tool with the original idempotency key. A missing account, incompatible schema, changed pin or transport failure holds dispatch for reconciliation. Keep credentials, upload grants, object keys and signed links within the host.
4. Call `provider-record` with the leased `claim` ID and a minimized `result`. Use `outcome: "pending"` or `"succeeded"` with the observed `task_id`. Successful Tripo tasks also supply the delivered `asset_id`. Use `"failed"` for a definite rejection or terminal failure and `"unknown"` for an ambiguous result. Inspect the CLI task state independently of the CLI command's transport verdict. Report an integer `observed_credits` only when supported by a provider observation. Omit raw tool responses. An interrupted host call retains the original claim. Reconcile and record the original response or verified unknown outcome before another action. A lease never permits automatic submission retry.
5. For an explicit resume or lifecycle check, claim `action: "status"` for the original task. A Tripo response lost before the task ID is recovered by the original creating tool and idempotency key. Meshy lists tasks for reconciliation when the original ID is missing. Bind a recovered Meshy ID only with a separate pinned `recovery` record from the host, containing the original `request_sha256`, the observed `task_id`, `origin` and a traceable native `receipt_reference`. Match the original dispatch before recording recovery. A negative or ambiguous lookup preserves the unknown outcome. A terminal failure during status inspection requires the original job identity. Status checks are on demand and serialized by the outstanding claim. A completed job can be read by claiming `action: "retrieve"`. Read the original result and save the ready GLB and optional preview under the workshop root. Record `outcome: "delivered"` and `artifacts: {"glb": <pin>, "preview": <pin>}` with the preview entry included when available. Use `"unavailable"` when a direct asset cannot be downloaded. A paid export or conversion requires a separate approved request. The blockout route retrieves an already available GLB. If local output is missing, retrieve the same completed job again and restore the original artifact paths only when the downloaded hashes match the sealed pins.
6. Write the schema-1 response from `provider-handoff` for the exact attempt to a workshop file. Run the bundled Blender importer with a fresh output path in `workshop-local`. The importer verifies and preserves the original GLB, rejects external asset dependencies, imports editable geometry, packs textures, saves the blend and writes the pinned handoff report.

```sh
blender --background --factory-startup --python-exit-code 1 \
  --python scripts/3d-provider-blender.py -- "$WORKSHOP" provider-handoff.json \
  workshop-local/draft.blend workshop-local/provider-import.json
```

Submit the existing blockout candidate with `blend`, `provider-glb`, `provider-import`, the provider preview when present, the normal shots and technical report. Verify scale, axes, materials and review views in Blender. The ordinary G3 review and approval remain required. A blockout repair with the same frozen geometry scope retains the original delivered job and GLB. Save a separate edited Blender copy and run the Blender command with the previous import receipt path as the final extra argument. Submit the new pinned handoff, candidate revision and checks through the normal repair route.

An optional provider retexture starts on the texture attempt with `operation: "retexture"` and a style `prompt` in `settings`. The stage freezes the original accepted provider task and GLB plus the accepted detail predecessor. Review, estimate and approve the paid retexture operation separately. Apply the returned surface maps to a copy of the accepted detail blend, preserving the accepted baseline. Run the same Blender command with the texture handoff file and the already saved candidate copy as the blend path. The Blender command opens the copy and emits a receipt pinned to the provider result, candidate and accepted baseline. Submit the receipt with the existing native texture lock. A failed provider texture lock records the return to detail in the stage frontier. Use the existing `revise` action on the accepted detail attempt when a protected form change requires fresh geometry review. Complete the ordinary texture and Unity checks before delivery.

## Preserve an accepted gameplay requirement

Pin the exact accepted gameplay rule and placement or requirement document in the relevant stage inputs. Name the intended receiver and affected player interaction. For each relevant camera distance, visibility condition, geometry clearance, interaction anchor or movement marker, record the source revision, view or clip, measurement unit, comparison and pass condition. Select the earliest stage that can verify each condition with an appropriate view, blockout or evaluated clip.

Use stage inspection and the existing stage checks for the selected stage, attempt, candidate and frozen inputs. An accepted required check uses the current predecessor pins, selected candidate and observed environment. Treat frozen shots and diagnostic shots as required where the plan requires the views. Record supplementary findings with observed coverage and effect on the named criterion. A supplementary failure cannot substantiate a required pass and a missing required observation holds the affected result. Preserve unsealed and stale diagnostic attempts with the original reason and scope. The workshop stage-check command verifies the staged package inventory and checksums. Delivery references the sealed artifact and the separate receiver check on the exact selected import.

## Stage evidence

| Stage | Check keys and observations |
| --- | --- |
| References | `consistent-views`. Record `views` keyed by shot. Each row includes state, expression and anatomical anchors. Each feature stores side, contact and anchor. Preserve identity through occlusion and mirroring. |
| Clay | `matched-views`, `clay-only`. Record `pairs` keyed by shot with the approved color pin, `registered` and a `texture-like` list. The clay review inspects each surface at native size. |
| Blockout and detail | `protected-form`. Record protected features with baseline and candidate values. Add tolerance and unit for measured dimensions. Include matched silhouettes and the appropriate local and grazing views. |
| Texture | `surface-only`. Pin `baseline-lock` and `candidate-lock` from the native Blender inspector. Preserve geometry, UVs, assignments, rig, pose, animation and weights from the accepted source. Keep a fresh copy of the baseline for recovery. Use Blender in background mode with the bundled `scripts/3d-texture-snapshot.py` for static scenes. Pass `-- <source.blend> <new-receipt.json>` after the script argument. Use the approved rigged asset inspector for skinned or animated work. |
| Motion | `continuous-motion`. Record every required clip with `sample_count`, `between_keys`, `loop_ok`, `intersections`, `penetrations` and `max_slip_m`. Inspect sampling of evaluated skin, timing, weight transfer and actual playback. For a creature rig, include the [rest-pose symmetry evidence](3d-authoring-roles.md#creature-rig-symmetry) and equivalent-phase review for symmetric actions. For a biological skeleton, include the pinned bind-length map, evaluated minimum and maximum lengths for each anatomical segment on each side, and the native sampling coverage. The independent visual review also verifies apparent reach and limb elongation. Record an explicit owner instruction for any authorized stretch with exact segment and clip scope. Treat unapproved deviations beyond numerical tolerance and unintended visible distortion as unresolved motion findings. |
| Export | `round-trip`. Record observed parity for scale, axes, pivot, skin, animation and dependencies on a control import of the exact exported bytes. |
| Unity | `playable-scene`, `scene-artifacts`. Pin a `scene-receipt` with scene, export and preview pins, exact target, open instructions, verified controls, open result and unresolved findings. Inspect the actual saved target scene and include an owner-accessible preview. |
| Delivery | `preserved-overrides`. Record repeat import, verified rollback, conflict detection and preservation of local edits in the authorized receiver. |

### Delivery inventory evidence

Freeze a schema 1 record in the delivery input `receiver-baseline`. Include the exact `target`, the complete scoped `files` map of portable paths to SHA-256 values, a list of existing local `overrides` and a `destinations` map of receiver paths to supplied Unity artifact names. Include the approved `scene`. Keep overrides outside the managed paths and include an unrelated file as a preservation control.

Use the primary `delivery` artifact for a schema 1 receipt with the same `target`, the ID in `attempt`, candidate `revision`, canonical digest of the full attempt packet in `packet`, conflict `outcome` of `conflict` and an `events` object. Each event records the complete `files` map and a sorted `changed` list measured against the preceding inventory. The first comparison uses the frozen baseline. Recompute added, removed and modified paths from the inventories.

1. `import` writes the supplied bytes to their planned destinations. `repeat` must reproduce the same inventory.
2. In an isolated rehearsal, `edit` changes one managed file. `conflict` leaves the edited bytes intact. `reset` undoes only the rehearsal edit.
3. `rollback` restores the baseline. An interrupted write at `partial` must show a real incomplete change confined to managed paths. `recovery` restores the entire baseline again.

Require a fresh rehearsal when the target, inputs, Unity predecessor or attempt changes. A legacy delivery with only success flags requires new evidence.


Record visual failure reasons even when automated dimensions and hashes pass. A blocking discrepancy holds owner presentation. An intentional design change or additional write scope returns to the owner. Progress logs retain current revisions, failed attempts and approval references in the local run story when available.

## Surface continuity review

Smooth regions of a 3D model follow continuous contours in neutral and posed form. Flag unintended dents, pinching, sharp folds, sudden changes in curvature, faceting, gaps and overlapping surfaces. The brief can specify deliberate wrinkles, creases, facets, seams and hard edges. Record the design decision and exact region for each exception. Give organic surfaces and deformation regions particular attention, including the jaw and neck, shoulders, axillae, abdomen, hips and joints.

New live blockout, detail and motion plans list at least two additional captures under `requirements.diagnostic-shots`. Each diagnostic ID belongs to the same stage's `shots` list. The list also keeps the planned presentation views. Diagnostic captures use distinct evidence. The independent reviewer records observations for every planned view before owner presentation. Add diagnostic views until the entire shape and occluded regions are covered. For organic forms, include an opposing or rear three-quarter view and a low, overhead or close view that exposes the surface at risk. Inspect the form in a neutral material, check the silhouette and repeat suspect views with grazing light. Compare with cavity or shadows disabled when shading may account for a suspicious line.

For motion, inspect the evaluated surface through each complete clip at normal and reduced speed. Review both sides at matched local phases and inspect the poses immediately before and after maximum bend, contact, release and the loop seam. Capture subframes around a suspected transient defect. Use geometry, weights and intersection measurements to diagnose a flagged region. Exact screenshots, candidate hashes and pose or frame coordinates tie the observations to the current revision. A visible unintended defect in any diagnostic view fails the review, even when the standard presentation views or the numerical checks pass. Recheck the repaired area and the adjacent surface with the same cameras and lighting before accepting the new revision.

### Clip sources and phase decisions

For new live motion, key `requirements.motion-contracts` by every clip name. Each contract identifies the `subject` and character `state`. Pin a schema 1 record under `inputs.motion-sources`. Map every name under `clips` to the corresponding source record.

- For the `animate` route include the exact `views` list and anatomical `limbs` in the contract. Supply `job`, `manifest`, `approval` and `host` pins in the source record. Use the reviewed Animate phase job and saved manifest. Match the clip name to the timeline shot. The elapsed time between the first and last native samples must equal the timeline duration.
- For the `import` route supply the clip file pin under `source`, the exact `take`, written `provenance` and evidence `limitations`. Retain the native checks. An imported take carries no implicit phase approval.

The schema 1 approval records `kind` as `motion-approval`, `origin` as `owner`, `answer` as `accept`, the exact `manifest` pin, the owner `quote` and a decision `reference`. The separate schema 1 host record contains `origin` set to `skill-tree-host`, the same `reference` and `manifest`, the `asset`, `clip` and `approval` pin. Only record an observed owner decision. Fixture mode uses the fixture origin and omits the host.

Read `motion-evidence` from the motion packet. A changed panel, projection or decision blocks reuse. Reconcile a stale attempt with new pinned inputs or revise an accepted attempt. Keep neutral geometry and clay unchanged for a gait correction. Recheck dependent exports and target playback.

### Compare authored and baked takes

For a motion candidate using approved Animate phases, include different native files as `blend` and `baked-blend` artifacts. Pin the schema 1 measurement record under `observations.phase-takes`. Set `kind` to `phase-takes`, `origin` to `blender` for live work or `fixture` for recorded controls. Bind the exact `attempt` and candidate `clip` pin.

Include every Animate clip in `clips`. Supply the canonical digest of the corresponding motion evidence under `schedule`. Use the same `subject`, `state`, orthographic `cameras` and temporal range under `clock`. Normalize measurements to metres with Y up on the fixed support plane `ground-y0-m` under `surface`. Include `authored` and `baked` in `takes`. Record each native `source` file pin, actual action name under `action` and ordered `samples`.

Measure each quarter frame from start through end and every additional approved phase time. Use reduced rational seconds from the clip start under `time`. Include evaluated surface `markers` in XYZ, anatomical `bindings`, grounded limb IDs under `support` and measured skin landmarks in pixels under `visible` by view and marker. Require a complementary view of each limb. Match pose landmarks to two millimetres and projections to half a pixel. Measure planted displacement against the clip slip limit. Looping takes return to the original pose in the measured coordinate frame.

Read `phase-finding` for the first affected source, interval and view. Inspect the authored take before repairing the bake. Preserve the native takes and repeat playback after repair. A four-frame-per-second Blender control matched on whole frames and deviated by 46.875 millimetres between frames. Additional subframe keys preserved the evaluated path on the sampled grid.

### Continuous playback evidence

Every new live motion plan freezes `requirements.temporal-review`. The `views` map binds `left`, `right`, `underside` and `oblique` to four distinct planned shot IDs. The `ranges` map names every planned clip. Each clip freezes the inclusive integer Blender frames `start` and `end`, source `fps` and a boolean `loop`. Legacy live motion requires a new qualified plan for unfinished motion or new downstream execution. Historical approvals and fixture plans remain readable.

Both Blender and Unity freeze the required anatomical `regions` and a `rigs` map keyed by clip or case. Each rig has an `initial` frame and `cameras` keyed by planned shot ID. The initial frame records the `pose` ID, `space` (`blender` or `unity`), positive `metres-per-unit`, subject `origin` and orthogonal unit vectors `right`, `front` and upward `floor-normal`. Use world coordinates from the evaluated pose. Each camera records a unique `name`, world `position`, unit local positive `z-axis` and unit `up` expressed in world space. Blender looks down negative Z and Unity looks down positive Z in camera space. Profiles and underside must align with the appropriate subject or floor axis within a cosine of 0.9. Oblique views need both front and lateral components of at least 0.35 in magnitude. Add distinct named complementary views to cover hidden anatomy.

The technical observations pin `temporal-motion-capture`. The capture record sets `kind: "temporal-motion-capture"`, names the evaluated Blender `scene`, and pins the exact animated `blend` and `clip` artifacts. Each `clips` entry identifies the Blender `action`, source `fps`, measured `initial` frame and fixed `views`. A view binds the planned `shot` and separate `normal` and `slow` captures. Record one ordered entry in `samples` per tick with the evaluated `camera` transform and a `visible` list of required regions in view. Keep the camera fixed as the actor turns. Every region needs a clear view at each tick for each speed. Each capture contains a distinct candidate `video` pin and ordered `ticks` in quarter-frame units. Normal playback includes every whole frame at the source rate. Reduced-speed playback renders every quarter frame and plays consecutive samples at the source rate. Both captures include the final evaluated sample. Inspect a looping clip across a repeated boundary. Extend coverage with close or reverse angles where the primary views hide the surface. Live submission requires local `ffprobe` to decode each video, count frames and verify playback cadence.

The independent review records `playback` by clip, view and speed. Each observation binds the exact `video`, sets `full_playback: true` and records a concrete `observation` and `result`. A loop also needs `loop_boundary_reviewed: true`. Watch every complete sequence for visible jitter, flashes, popping geometry, abrupt silhouette changes and movement discontinuities. A failed observation records the stable `finding`, `region` and `tick`. Failed playback holds the attempt in repair. Recapture previously failed footage and review all required views again before owner presentation. The capture schema verifies coverage and byte identity. The separate playback reviewer establishes visible quality.

### Ventral body continuity in motion

For an organic skinned creature, plan a dedicated underside capture for every required clip, including Walk and Trot when present. Include each capture in both `shots` and `requirements.diagnostic-shots`. The capture frames the full ventral surface from chest through abdomen to pelvis continuously, including the midline and adjoining limb roots. Use neutral materials and add a synchronized low angle where an occlusion hides part of the surface. A local crop supplements the full view. Pin the exact evaluated candidate and clip, camera, frame range and sampling interval. Inspect every frame, sample between frames around maximum compression, contact and release, and check both sides of the loop seam where the clip loops.

Check the bind and evaluated surface where the design calls for continuous skin. Inspect connectivity at the midline and adjoining patch boundaries and look for unwelded coincident vertices or duplicate faces along intended joins. Inspect deform-weight continuity across the midline and comparable weights and gradients on corresponding symmetric regions. Preserve intentional separate shells and seams defined by the brief.

The independent reviewer records visible splits, sharp folds, pinching, ridges or gaps as blocking motion findings, with the clip, frame or subframe, region and pinned capture. Keep the finding open after passing topology, collision or loop checks or confirming the same defect in a prior revision. An intentional wrinkle or seam is acceptable when an explicit owner decision identifies the design, region and applicable clips. Recheck the full underside and neighboring phases after repair. Preserve failed renders in internal review evidence. Share failed diagnostic renders with the owner only on request, labeled with the failure.

## Unity motion acceptance

Every animated Unity candidate uses `requirements.unity-motion-review`, including imported motion and animation-only work. A static live scene records `animated: false` in `scene-receipt`. Freeze the scope before collecting evidence. The scope uses the same `views`, `rigs`, `regions` and `ranges` as continuous playback evidence. Range keys identify scenario IDs. Scenario names under `cases` match the range keys. Each case defines `kind` as `clip`, `transition` or `control`, and a `sequence` of clip names or actual control events. Every included clip has a full playback case. Include seams for loops, all offered transition directions, blends held between controls, speed changes, reversals and interrupted transitions when the receiver offers the corresponding controls. Start high-risk transitions from multiple phases. Freeze representative permitted start states and speeds. Add close and opposing views where a silhouette, underside or joint is obscured.

Each planted case freezes `contact` with `max-slip-m`, `max-penetration-m`, `max-hover-m` and a nonempty `plants` list. Give each plant a stable anatomical `limb`, a unique contact `patch`, a supporting `surface` ID and inclusive quarter-frame ticks `start` and `end`. Two or more samples establish a plant. A start after the end marks one continuous plant across a loop seam. Keep the same touchdown for the full interval. Specify separate patches for a heel-to-toe roll or pivot. Omit support during flight. An intentionally airborne or contact-free case describes the basis using `no-plant-reason`. Every sample in a contact-free trace has an empty support map. The floor penetration limit defaults to zero for a contact-free case and accepts an explicit `max-penetration-m` tolerance. Declare `regions` covering the whole animated subject. Organic subjects cover limb roots and joints, feet or hands, neck, head, trunk, underside and every tail or appendage. Keep analysis in both root-relative and world or support-relative coordinates as appropriate.

Run the actual saved scene in the intended Unity render and animation profile. Exercise the actual animation, movement, controllers, constraints, skins, materials and floor. Record consecutive whole frames and subframes at normal and reduced playback speeds. Include settling and the poses on both sides of each contact, release, state change, interruption and loop boundary. Show a fixed reference to the floor. A tracking camera supplements the fixed reference. Sample the evaluated surface used by the target renderer. For standard skinning, a skin snapshot plus the target transform can establish world-space vertex positions. For compute or shader deformation, capture the final deformed buffer or equivalent evidence from the actual render path. [Unity skin snapshots](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/SkinnedMeshRenderer.BakeMesh.html)

- **Contact.** Identify the loaded pad, sole or contact patch independently for each limb. Measure horizontal drift between consecutive samples and from touchdown to toe-off relative to the supporting surface. Inspect clearance and penetration, intended contact order, simultaneous support and foot or hand release. A paw left hovering through intended contact is a failure. Compare phase and stride to root travel. Keep intentional pivots and rolls traceable to the reference and track the appropriate loaded part during each pivot or roll. [Footplant constraints](https://research.cs.wisc.edu/graphics/Gallery/kovar.vol/Cleanup/)
- **Surface deformation.** Inspect full-speed playback, subframes and close views for unintended stretching, compression, shrinkage, creases, gaps, intersections, handedness swaps and silhouette changes. Follow the skin and attachments at maximum bend. Check that localized contact correction leaves unrelated regions such as the tail, abdomen and head stable. Compare the same phase against Blender, imported or baked data and the final evaluated Unity output. Confirm the cause with correction, material or lighting isolation when needed.
- **Temporal continuity and trajectory.** Observe the direction and timing of the root and each relevant joint, landmark and attachment from several consecutive samples. At each sample, extrapolate the local trajectory from adjacent prior samples or perform an equivalent velocity and acceleration comparison. Inspect isolated jumps, repeated direction flips, vibration, stalls, reversals without a matching input and one-frame shape pops. Repeat the observation across seams and control changes. An intentional snap, fast action or change in direction remains readable from the lead-in, input and follow-through. Use clip- and region-specific tolerances and inspect flagged intervals in continuous playback from multiple views. Numeric checks locate anomalies. The visible motion and the brief determine whether an anomaly is unintended.

The Unity technical observations pin `unity-motion-capture`. The record identifies `kind: "unity-motion-capture"`, the exact `scene` and `export` pins, the `target` and `play-mode: true`. Capture rows under `clips` use the continuous playback schema for each case. The `action` describes the actual executed event sequence. Each case has a `checks` entry with a `regions` observation map and a candidate `trace` pin. The trace uses `kind: "unity-motion-trace"`, the `scene` pin, the `case` ID and ordered `frames`. Each frame contains the quarter-frame `tick`, `floor-clearance-m` for the lowest measured contact point and a `support` map keyed by loaded patch ID. Each sample records the measured `limb`, `surface`, signed `clearance-m` and two tangent coordinates in `uv-m`. Project each measured position into the current surface frame using the moving floor transform at the same tick. A missing measurement requires recapture. A complete sample with an unloaded expected patch, wrong support, excessive clearance, penetration or drift requires motion diagnosis. Findings identify case, patch and tick. Keep support IDs stable through a plant and remove each ID when the patch is unloaded. Record per-region points and detailed diagnostic data in pinned companion artifacts. The controller measures slip and penetration from the ordered trace.

The independent Unity review uses the same `playback` records and adds separate `aspects` observations for `surface`, `trajectory` and `contact` on each view and rate. Review every planned region. A failed playback record identifies the finding, region and tick. Rejected captures cannot serve as new proof. Missing coverage holds Unity for recapture. A demonstrated defect holds the current candidate before G5 or delivery.

### Held intermediate blends

The animated scene receipt records `continuous-blends` as an inventory of actual Unity intervals. The inventory maps each interval ID to the `from` clip, `to` clip and `basis`. An animated scene with zero intervals records an empty map. The frozen `blend-holds` scope matches the exact inventory and adds `samples` for each interval. Use `weight` or `control` for the basis. Each sample maps a normalized value to a separate `hold` case. A hold case lists the ordered clip pair in `sequence`. Every interval includes `"0.5"`. Include `"0.25"` and `"0.75"` when support order, motion or deformation varies across the interval. For a non-linear control, record the normalized control value and inspect the resulting weights when available. [Unity blend trees](https://docs.unity3d.com/6000.0/Documentation/Manual/BlendTree-1DBlending.html)

Start the hold evidence after entry settling. Keep the sampled runtime value within 0.01 of the planned value. A hold range records `loop: true` when either contributing clip has a looping playback case. Play two complete cycles for each looping contributor and review the whole authored interval for finite moves. Inspect the seams, contact, shape, path and cadence for each held value. A transient passage through the value counts as transition evidence. The hold trace adds `held` with the declared `basis` and ordered `samples`. Each sample binds a quarter-frame `tick`, the measured normalized `value` and the contributors' unwrapped `phases` in clip order. A looping phase advances by less than one cycle between adjacent samples and covers at least two cycles across the trace. A pair of looping clips keeps relative phase drift within 0.02 cycles. Two finite clips record `phases: null`. A mixed blend uses a null entry for the finite contributor. Missing or malformed hold samples require recapture. Retain separate entry, exit and interruption cases when the runtime exposes the corresponding inputs.

### Repair routing

The agent compares matched references, evaluated Blender geometry and motion, and the Unity result for every blocking contact or playback finding. Locate the earliest failing source. Correct Unity import, root movement, phase matching, constraints or runtime deformers when the Blender source and references agree. Return to Blender motion, rigging or detail when the native evaluated source fails. Return to references when intended support, timing, direction or form is inconsistent or missing and prevents a correct source. Obtain an owner decision when the fix changes the intended design or exceeds authorized scope.

For a failed Unity motion attempt, `repair.resolution.evidence` pins a `unity-motion-diagnosis` record. The record identifies the exact `attempt`, `candidate` digest, ordered `findings`, and `blender-stage` as `motion` or `detail`. The `unity`, `blender` and `references` records each contain the exact stage `artifact`, `result` of `pass` or `fail`, concrete `observation` and pinned `comparison`. The controller returns `return-to` and reopens the earliest failed stage. Dependent candidates become stale. Production requalifies changed stages and reruns the complete Unity checks before returning to owner review.

### Check character movement

Run `3d-stages.py --root PROJECT --run RUN movement --input job.json` before motion review and after import. A schema 1 job has named `clips`. Supply the character ID in `subject`, a pinned clip source, ordered samples and two target maps named `authored` and `imported`. Each map pairs anatomical IDs with unique host bindings. Include left-foot and right-foot for gait, plus the required hand anchor for any held prop. Each sample records time in seconds, phase, contact IDs and applicable prop and grip.

Use an optional pinned 2D movement resolution in `brief`. Keep the referenced records available. Resolve an incompatible mapping before accepting the target. Preserve the returned per-clip revisions in `previous` on revision checks. Reopen only the listed clips and dependent playback evidence. Keep neutral anatomy separate.

For comparison, supply `captures` keyed by clip and target. Pin each schema 1 report with host, clip, revision and ordered samples. Report the measured phase, time, host contacts, prop and anchor plus the observed movement values. Check both versions independently. The command checks supplied records and leaves native execution, creative approval and stage advancement separate.

### Project evaluated landmarks

Use `project` with a pinned schema 1 `capture` and an independently retained `expected` frame. Match the exact scene and cropped PNG pins, revision, target, clip, camera, sample time in seconds, host, scale in metres per unit, root position, mirror state, full frame size, crop and camera matrices. Supply crop X, Y, width and height in full-frame pixels from the top left. Use row-major matrices, column vectors and CPU clip depth from minus one to one.

Key points by stable anatomy. For each joint, attachment or surface point retain a unique binding, evaluated local position, world matrix, visibility and final evaluation status. Blender sampling uses the evaluated dependency graph and render lens. In Unity collect camera fields and world rows from SkillTreeProjection at render time. For a skinned landmark use Surface with the final renderer and the reviewed vertex index. Report unavailable deformation as unevaluated. Keep root-relative measurements in metres with vertical Y. Retain the original anatomical IDs across mirrors and retargeting. Use separate observations to verify projected points. Continue to check every protected segment length.

### Compare independent image tracks

Use `compare` with `samples` and a pixel `tolerance`. Give each projection request a pinned schema 1 phase record with a phase name, a separate reference image, unique RGB marker colors keyed by anatomy, fixed camera control IDs and a scope matching the target, clip, time, camera and crop. Use diagnostic passes with isolated opaque markers. No predicted pixel guides marker search. An occluded, absent or disconnected marker needs a complementary angle at the same time and revision.

Inspect projected, measured and intended coordinates and the two residuals. Supply a new HTML path in `packet` for paired crops. Keep the referenced files available. Camera markers support framing checks. Joint and surface markers distinguish rig and skin discrepancies. Compare Unity against a matched clean Blender control with the same phase pin before attributing a difference to runtime. Confirm suspected causes in the corresponding host.

### Review rendered sequences

Run `renders` with the shared playback sequence, pinned order, author, packet path and a pinned schema 1 capture. Identify the host, shot, case, camera, action, speed, base rate and scene pin. Keep the same order pin on the capture. Record the exact image, time and scene frame for every sample. Use normal speed or one quarter speed with a sample at each presentation time. Use clip for Blender and clip, held-blend, transition or interruption for Unity.

Pin a report for each source stage in `checks`. Review reference, authored and baked results before runtime results for Unity. Each report names the same scene, order, host, shot, speed, camera, case and action plus the stage. Record pass or fail under results for contacts, geometry, skin, rig, blends and controls. Resolve the first failing stage and recapture the affected sequence. Require independent playback evidence before a passing comparison. Keep native stage review and creative decisions separate.

## Control import for export

Read the frozen `export-inputs` in the export packet. Inspect the accepted detail geometry, texture, optional motion, admitted inputs and clip names. Export once and import the exact saved bytes into an isolated control with pinned settings. Keep the receiver review separate.

Set the technical observation `round-trip` to a pinned JSON receipt. Include the current `attempt`, exact `inputs` from `export-inputs`, candidate `export` pin, import `settings` file pin, `exporter` and `importer` names with versions and distinct `source` and `control` JSON pins. The source repeats inputs and exporter. The control repeats export, settings and importer. Use schema 1 on all three records.

Supply a `measured` object on both observations. Compare the same coordinate basis in meters. Record the positive unit factor in `unit`, three positive scale components, a three component pivot and signed axis names in order. Use keys `scale`, `pivot` and `axes`. Record `dependencies` by stable name and content hash, `skin` as a weight hash or null and `bones` by stable name with unique `path` and a 16 component `bind` matrix.

Map `clips` by admitted name. For every clip supply `duration` in seconds, ordered `events` with name and time, and ordered `samples` from zero through duration with at least one interior sample. Record time, three component root displacement and pose matrices for every bone in `time`, `root` and `pose`. Use empty maps for absent bones and clips. Unit factors, hashes, names, axes, membership and ordering must match exactly. Numeric measurements allow 0.00001 absolute error per component. Recreate evidence after an input or settings change.

## Inspect a 2D reference packet

Use `3d-stages.py --root ROOT --run RUN reference-pack --input selection.json`. Supply `schema: 1`, the exact `asset`, `target_use`, ordered panel IDs as `selectors` and a `packet` pin containing the path and SHA-256 digest of the saved 2D response. Keep paths relative to the same project root.

The read reopens each indexed source, image, visual report and whole-image decision. A correction identifies the affected shot. Restore stale inputs or request a reviewed replacement from 2D. Keep concept, component, assembly, motion and supplemental views separate. A ready response preserves reviewed scope without granting G1, G2, modeling, provider or delivery authority.

### Reconstruct a location

For a ready location response read `layout.models` once per reusable geometry and `layout.instances` once per placement. Place the local anchor at the world position under the recorded yaw. Use the height ratio as a comparison aid. Preserve uncertain geometry as assumptions. The packet compares annotated plan and elevation coordinates to within one millionth of a metre for serialized values. Rounding precision provides no assurance of survey accuracy. Check actual footprint support, mesh intersections, approach clearance and scale against a human again on the blockout and after replacement.

### Inspect character fit

A ready character packet returns body and assembly view IDs plus isolated part views, parent relationships, layers and contacts under `character`. Correct a reported part and view before using the fitted model. The projected reference points establish the intended stance. Check the actual geometry separately and measure motion against the attachment frame after rigging.

### Compare the assembled design

Use `3d-stages.py --root ROOT --run RUN compare-references --input comparison.json` before G3 with the schema 1 comparison request described in the 2D reference procedure. Verify matched pose, framing, camera and scale for silhouette review. Preserve neutral modeling sheets when a supplemental design view is needed. A correction holds the affected component and shot. Recheck the packet, reports and dependent assembly after repair. A matched comparison grants no stage decision.

### Route color and clay through 2D

Both the coordinator and the focused reference operation use `route-references` for a standalone 2D view request. Stage `begin` records the same sessions in `reference-production` for planned G1 and G2 shots. Reopening a building attempt returns the original sessions. Keep provider execution under the normal 2D claim and recovery rules. Use the reviewed G1 source for every clay edit. Preserve G1 and G2 decisions and send only clay to geometry. Use accepted color for texture. Use Blender and Unity for native captures.

Add an optional `reference-request` input pin to a reference or clay scope. The schema 1 record contains a `views` map of shot instructions and an optional `target_use`. Stage planning supplies state and default role. The frozen style selects realistic creation or stylization from a supplied source. For a revision, include the issue and exact prior image for each affected shot in the new request. Keep the approved packet and prior seal for unchanged shots. A change to effective style or other source inputs requires fresh review. Keep an existing approved stage readable without starting a new generation.

### Dispatch individual model jobs

Declare `inventory` in blockout requirements as `character` or `location` when planning a composite asset. New live humanoid and quadruped plans require a character inventory. Keep single props on the ordinary route. Include accepted component panel pins in the G1 and G2 artifact maps. Retain the complete local review even for a single image provider.

Supply `model-comparison` as a pin to the comparison request in blockout inputs or at first blockout begin after G2. Reopen the current comparison and verify all component sheets before building. Use `model-job` with the exact stage, attempt and `component` ID to read the geometry handoff. Pass the selected measurements and clay only to the assigned modeler. Stage state and evidence pins remain local. Build a reusable model once for all placements.

For an external model select the same component on provider preparation, claim, record and handoff. Select one reviewed clay shot by name and disable texture generation. Verify the estimate, account, settings, target and input before obtaining the normal exact owner authorization. A prepared component has no spending authority. Inspect the original operation after interruption and reconcile outstanding claims before changing inputs. Never resubmit a pending call. Keep all delivered model files with the assembly.

### Verify a returned assembly

For a composite blockout, include the `assembly` observation pin in the technical report. Preserve one stable result per model job and one addressable object per instance. A schema 1 result identifies the `component`, `job`, pinned `model`, distinct mesh data name in `mesh` and XYZ size in metres. Include the provider GLB pin, request digest and task ID for an external result. Reuse an unchanged result only for the same model job and measured dimensions. For a character supply width, height and depth in the approved front targets.

Use the Blender assembly observation procedure from the authoring guide. Bind `attempt`, `blend`, `results` keyed by model, measured `objects` keyed by instance and matched `views` keyed by shot. For every planned front, side and top view compare the actual render against the approved reference with the same camera, scale and framing. Include both image pins as `render` and `reference` alongside the camera, scale, framing and independently recorded landmarks. Keep the prior sealed assembly available through revision. Recheck all dependent placements after changing a shared model.

### Following a walking subject

For an Animate clip in a constant-speed tracking shot, enter the signed ground-plane displacement as `travel-m` in the motion contract. Repeat the same pair of X and Z metres in the clip evidence. Measure displacement from the source gait or the planned movement. Keep the two camera projections and the loop pose relative to the subject. Measure planted displacement in ground coordinates by adding the corresponding fraction of the full travel to every observed pad. Continue the same plant across a loop boundary. Omit both fields for a stationary camera. A changing speed or a curved path needs separately measured ground positions.

Compare the displayed subject with the expected pose and adjacent frames after a manual engine update. Hold the sampled time while the skin refreshes, verify the clock again and then capture. Use the bound clip length and reject nonfinite durations. Keep held diagnostic capture separate from real-time performance measurements.

### Animated Unity approval

For every live Unity receiver with a motion review, including imported clips, submit the G5 appearance decision through `trusted_host` and the G6 motion document and host pins through `motion_review_input` and `motion_trusted_host` in the same approval request. Bind both packets to the exact workflow artifacts, target and revision. List all primary clips under `required_clips`. One explicit answer covering both displayed previews can supply two scoped host receipts. Technical playback alone cannot authorize delivery. Changed evidence requires fresh review. Static receivers keep the appearance gate. Blender-only technical review remains separate.

### Validation dependency changes

The stage snapshot records the applicable evaluation branches, reachable local helpers, module declarations and effective configuration. Dynamic resolution conservatively tracks the complete evaluator source. An unrelated delivery helper change preserves accepted references. Review the first stale stage and reconcile the changed inputs before replaying affected descendants. A legacy snapshot without a scoped fingerprint requires revalidation. Preserve the previous record for inspection.

### Visible pose clock

In every live Unity motion trace include `pose-clock` with the bound clip length in `seconds` and ordered `samples` at each quarter-frame tick through the endpoint. Use `SkillTreeProjection.PoseTime` with the actual clip. Record unwrapped relative normalized `time`, hold the pose until the next engine frame and record `refreshed`. Use `RefreshedFrame` to check the clock and record the increasing `engine` frame number. Capture all cameras before advancing the pose.

Each sample supplies `tick` and `views` keyed by planned camera role. Record the registered `shot`, evaluated `projected` marker and independently observed `visible` marker from the decoded slow frame in top-left pixel coordinates. Include the frame hash as `rgba_sha256` from FFmpeg framehash with RGBA and passthrough timestamps. One loop must span the bound clip duration. Choose a visible surface feature for the whole interval per camera. Missing coverage requires recapture. A mismatch above two pixels or an adjacent pose closer by more than half a pixel invalidates the sample. Equal adjacent poses are valid during a hold.

Before reviewing movement, bind the isolated launch, Editor log, exact Play Mode case,
XML times, output hashes and capture times to the same attempt. Keep original timestamps
when relocating evidence. Evaluate a retry independently in a fresh directory.
Missing results with repeated ILPPTrigger socket errors block capture at startup.
A passing test still requires camera alignment and motion review.
