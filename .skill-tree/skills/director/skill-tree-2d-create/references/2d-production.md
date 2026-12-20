# 2D production

## Visual panel reports

Run the review without a verdict first. Copy the complete returned identity into the visual verdict and each separate JSON report. For a key drawing use the drawing review identity. Keep the candidate, base, plan and scope hashes exactly as returned.

In the verdict set `kind` to `2d-visual-verdict`, use `checks` to map every required name to `pass` or `fail`, and list exact report pins under `evidence`. A pin contains the project-relative `path` and `sha256`. Each report contains the copied `identity` object and a `panels` object. Use one report per panel or one labelled report covering multiple panels. For example, a seam entry in `panels` follows.

```json
{
  "seam": {
    "check": "seam",
    "result": "fail",
    "observation": "A pale halo runs along the outside edge of the enlarged left ear."
  }
}
```

Include target, seam, neighbors, full-frame, thumbnail and every requested `property:<name>` exactly once. Describe a specific visible fact for each. Inspect the artwork at the intended size. The validator checks the report binding and rejects blank or repeated notes. A human reviewer assesses visual accuracy. Preserve the reports with the verdict for reopen. Keep sequence review, donor permissions and whole-image owner approval separate.

## Local repair coordinates

Supply the returned edit plan pin as `repair_plan` in the provider specification before requesting a repair. Preflight checks the actual mask against the input grid. The dispatch keeps the plan local. Use one base role, with the original source pin and verified crop when cropping.

Use integer coordinates from the top left. The returned image must match the input dimensions. For a padded crop, add the fragment source origin to the crop origin to obtain the destination. Cover the complete mask. For example, an origin of [2, 1] and an inner offset of [1, 1] place the first editable sample at [3, 2].

For intentional translation, include `repair_crop` in the initial repair plan. Supply the exact `crop` record and a `fragment` with `source_origin`, `size` and `destination`. Use the same records for dispatch and composition. Rotation or scaling of a donor belongs to insertion. A general crop request without a repair plan carries no permission to translate the output.

Select managed outputs through `provider` with the attempt, request hash and output index. Direct candidate files are for independent local artwork. A file path into provider attempt storage cannot replace the selection.

## Feathered pixels

Use a binary permission mask and a separate grayscale coverage image. Zero coverage keeps the original samples and full coverage copies the patch exactly, including hidden colors. For intermediate weights, multiply the two coverage weights by the corresponding sample opacities before combining colors. Round each final channel to the nearest byte with ties rounded up. If the blended opacity rounds to zero, store zero color. RGB and grayscale without alpha use ordinary coverage interpolation.

## Repeated image inputs

One router operation can reuse up to 64 decoded inputs with a combined payload budget of 64 MiB. Every lookup reads the current file, checks the pin and validates all requested constraints. The byte digest covers embedded profiles, orientation and color metadata. Independent export verification reads the exported bytes. The router discards cached images on return or error.

## Subject likeness

For a request to render a specific subject, inspect the original images before drafting. Assign each view the `subject` role under brief references. Keep style, material, composition, donor and approved master references separate. Run the brief once to obtain the exact subject pins and native dimensions. The initial incomplete profile is an inspection request. The visual agent supplies the observations.

First describe the silhouette, proportions and asymmetries. Inspect details at the requested display size. For an animal compare ear folds, eye shape, markings, exposed teeth and habitual gaze. For an object compare the outline, joins, closure, label geometry and wear. Name unfamiliar details directly. Distinguish stable structure from expression, camera pose and illumination. Compare additional views before resolving a hidden feature. Record anatomical sides from the subject perspective. With uncertain image orientation leave side-specific observations unverified.

Add `likeness.views` in subject reference order. Each entry supplies `image_sha256`, a descriptive `view`, `orientation` (normal, mirrored or unknown) and `observations`. Use a native top-left rectangle [x, y, width, height]. An example observation follows.

```json
{
  "trait": "ear fold",
  "value": "tip folds forward",
  "side": "left",
  "region": [34, 20, 90, 75],
  "kind": "identity",
  "visibility": "visible",
  "confidence": "high",
  "importance": 4,
  "adaptation": "enlarge the ear while retaining the fold"
}
```

Use one stable trait name across views, matching the corresponding canon property. Use separate names for distinct asymmetric features. Side can be left, right, unknown or none. Visibility can be visible, partial, occluded or uncertain. Use high, medium or low confidence. For temporary observations use expression, pose, lighting or temporary as the kind. Record explicit owner instructions only in `likeness.owner_cues`, mapping trait names to requested values. Resolve disagreements with approved facts before dispatch.

Rank importance from 1 to 4. Set `likeness.mode` to loose for critical traits only, recognizable for ranks 3 and 4 by default, close for ranks 2 through 4, or faithful for all supported traits. Review the compact prompt, submit the ready brief pin and keep the original ordered subject images in the provider request.

## Selection, refinement and styling

Use creation with declared changes for a new pose or costume. Include the subject views in the scene brief alongside the working base for a scene edit. Keep the same inspected profile across brief revisions. Preserve the subject roles and order when dispatching the ready brief.

For concepts, pass the returned refinement specification unchanged. The selected draft becomes the base. Original subject views follow the base. The `subject_evidence` handoff contains the brief pin, profile digest, required names and source view pins for downstream reference consumers. Selection grants no artistic approval.

For a fixed-camera style trial or transfer, provide `subject_origin` as the original brief pin and `subject_base` as the exact selected provider output or the indexed asset and revision of a promoted edit. Standalone review resolves the recorded subject from the pinned working image even when the request omits the revision. Keep the original subject and camera. Declare only surface treatments and supply scoped style approval for transfer. Do not copy identity or composition from the style sample.

Include `scene` in the final checks for subject refinement and style. Bind `image_sha256` and `profile_sha256`. Under `observations` record readability at display size, occlusion, lighting, contact, style and each required `trait:<name>`. Each entry contains a result and a specific observation. Retain the draft only after every required check passes. A hidden trait needs further evidence.

## Comparing recognizable subjects

Use `--series` and save a pinned JSON response after each action. Ask an observer which areas remain visible at display size. During `observe`, show only the candidate. Record the candidate pin, camera, light, pose, scale, visibility and an independent description. Keep reference hints away from the observer until the description is recorded.

Use `reveal` with the saved `blind` pin and original brief pin as `origin`. Reconcile each source crop with a native candidate region. For `compare`, supply panels with a `questions` pin, scores from 0 to 5 for brief, style, scene and quality, and traits keyed by name. Give each trait a region, subject side, observation, value and status. Choose preserved, adapted, missing, conflicting, occluded or uncertain. Use the exact permitted treatment for an adaptation. Supply a previous single-panel comparison pin to recheck verified fixes.

Use identity rankings alongside the four independent scores. Optional metrics remain advisory. Inspect blocked traits and localized findings before selection or repair. Make geometric comparisons only across matched neutral views. Pass the comparison pin as `subject_review` to `--review-art`. Whole-image owner approval and fresh visual panels remain mandatory.

## Planning local repairs

For a repair destination, supply a description and a proposal with pinned `finding` and `authority` records. Bind both records to the same defect ID and subject side. Include the exact base selection and image pin, view, brief, change request as `change`, canvas and frame `top-left source pixels` in the shared scope.

Record the criterion, current defect regions and intended extent in `repair-finding`. Include new space for a growing ear or missing tooth. For removal, include restored background, shadow and reflection. In `repair-authority`, provide allowed regions, a local pixel limit, named locks, movable names and semantic constraints. Moving a locked feature requires explicit revised permission.

Use native region lists for current, intended, allowed, transition, holes, context and individual locks. Use integer rectangle origin and size, circle pixel center and radius, or polygon edge vertices. The same geometry applies to still images and individual sequence drawings. Overlay the returned transparent layer at native size. Only highlighted pixels belong to the binary mask. Read-only context supplies no writes. List authorized moves in the proposal and protect other overlapping locks with holes. Confirm the exact placement before composing.

## Checking feasibility before dispatch

For proposed repairs, use the edit action `feasibility` with the original plan pin. Supply a decision with role, actor, verdict and reason. Use the returned file pin as `previous` on each subsequent call. Keep separate artist, reviewer and independent identities. Set an optional first-round limit of 1 through 8. The trial default allows two artist rounds. Exchanges spend no generation attempts.

The artist may accept, revise, contest, report wrong-side or impossible placement, or identify changed-intent. For revise, attach a replacement proposal under the same authority with only the minimum change needed. Compare the green added and red removed overlays. The reviewer may accept, request another round with revise, record a false-alarm, disagree or request owner input. Send unresolved disagreement to an independent reviewer. Stop at closed or owner. Preserve the accepted base.

At placement, submit a fresh `placement_confirmation` for the selected plan and mask with the previous exchange pin. Use the selected plan for dispatch and composition only at ready. A change to intent, lock permission or placement requires owner input. Keep all exchange files and original evidence current.

## Binding repairs to the exported image

For provider repairs use the plan change request verbatim as the prompt. The selected plan binds the brief revision, asset, target use, view, canvas, indexed source and binary mask. Supply a native `repair_adapter` with frame `top-left source pixels`, alpha `straight`, input grid size and polarity `white-edits` for a grayscale mask or `local-only` for verified crop and image conditioning. Use a single base and no adapter overrides. Confirm described rectangles before dispatch. Preserve the plan and coverage locally.

On the indexed repair plan, optional `coverage` pins a native grayscale PNG with zero weight outside the allowed pixels. For a provider repair selection include the exact returned `image` pin alongside attempt, request digest and output index. Direct local candidates and provider outputs use the same protected compositor. Replay verifies the pinned result against the same composition. Return clipping and seam defects for mask review. Retain the rejected attempt and approved base. Require fresh target, seam, neighbors, entire frame, thumbnail, prior fixes and owner checks.

For sequence provider work, run `--recover-sequence` with `action` set to `plan-repair` on the localized edits before generation. Supply the returned plan per drawing to the provider. Run `repair` on the same inputs with the recorded provider selections. The final sequence revision also binds returned evidence.

## Preparing a focused observation request

Before final review use `--review-art` with action `prepare-observations`. In `inputs` record asset, view, scope, model, prompt, target use, reference and candidate pins, and a binary mask pin or null. Key regions by name. Give each a source, native box, context in pixels, question, risk and a list of dependencies under `depends`. Declare every visual dependency, including lighting and interacting features.

For a later pass supply an optional `prior` pin to a record of kind `region-observations` with the original inputs, reviewer and observations by name. Record the original region signature, a verified boolean and a concrete observation per region. Never put verdicts or approvals in the record. Use routine risk for an independent, clearly visible detail. Route identity, ambiguous or conflict risk through independent comparison.

Send only the chosen request and named attachments. Use the evidence pin for full context on demand. Compare full and adaptive payloads and attachment bytes before selecting a request. Call counts are plans and missing token counts remain unknown. Always perform fresh final whole-frame, local, regression and protected sample checks and obtain owner approval.

## Reserving and reconciling attempts

Use provider action `preflight` with the exact specification to obtain a normalized method digest without sending a request. For grouped work, pin an actual `owner-generation-budget` with operation, owner, unit, attempts, parallel, stop_after, units, per_attempt and lanes. Each lane lists permitted method digests for a distinct job. Use integer maximum charges in the approved unit. Require an adapter with a known upper bound or stop for authorization.

Attach `operation` to prepare or execute with the authorization pin, lane and `retry_of` set to null initially. After failure or documented rejection name the exact previous attempt. Keep the same reservation group across retries. A single ungrouped request has only one dispatch and grants no additional spending permission.

Use the attempt and request digest for account, cancel, reject and reconcile. Cancel only before dispatch. Include a reason for cancellation or rejection. Reopen the original attempt after interruption. Reconcile only against an evidence pin of kind `provider-reconciliation` with the original dispatch pin and confirmed provider result. Never submit again to discover the outcome. Keep the accepted base.

Account reports separate observed tokens, spend, agent time, provider duration, local dispatch preparation and elapsed attempt time. Keep unmatched provider measurements. Totals with missing values remain unknown. Reserve the full maximum charge when spend is unavailable. Resolve changed methods, repeated failures or exhausted limits with the owner before more spending.

### Independent repairs on an accepted image

Prepare one authorized provider attempt per lane for the same accepted revision, destination revision, view and brief. Use one operation permission. Give `--edit-candidate` an edit name and a `jobs` map keyed by lane. Each entry supplies `attempt`, `request_sha256`, additional native shapes in `context`, and explicit lists of shared `lighting`, `occlusion` and `semantic` dependencies. Include the planned fragment for crops. Mark a hand and a held prop with the same grip dependency. An empty list means the reviewer found no such dependency. Review uncertain dependencies together.

Use `dispatch` after checking the group. Plan a joint mask for conflicting lanes, including shared context. The command adapter runs independent prepared lanes within the grant. Reopen successful attempts, reconcile unknown dispatches and replace only failed or invalidated lanes with authorized linked retries.

Use `assemble` with the selected zero-based `output` per lane. A rejected patch also requires a pinned `donor` owner approval naming the lane in `scope.region`, the parent selection, target revision, rejection evidence pin, output image and mask. Review the reconstructed export against the verified union. Supply a fresh `property:interactions` panel alongside all still panels before whole-image approval. Preserve the plan, attempt evidence and assembled image together.

Respect unmoved locks from every participating grant across the entire union, including protected holes and features outside a proposed silhouette. A conflict requires joint review before dispatch or assembly.

### Separate recognition and repair evaluation

Run `--regression` with `kind` set to `reference-v1` and an `output` directory. The default cohort contains abstract synthetic controls for test purposes. Keep the original paired pilot separate. The private manifest freezes the rubric and evidence. Reopen with `kind` and the returned `manifest` pin before scoring.

For authorized visual material, use a fresh local directory and supply an `authorization` pin to a private `local-evaluation` record. Record the permission reference in `authority`, excluded development identities in `excluded` and held-out examples in `groups`. Each group needs a candidate image pin, at least three similar `choices` keyed by identity and private `truth`. Use opaque RGB or RGBA plates without labels or identifying marks. Check the content visually for clues before release. Never commit private assets.

Give the evaluator only the contents of the blind directory. Show the candidate at target size and record the one-based choice or uncertainty before asking about details. Keep filenames, ordering keys, trait labels and source mappings private. Supply literal category, edit, source, target size, candidate canvas, visible and hidden trait judgments, critical traits, deliberate omissions, prior fixes, native expected and proposed mask rectangles and coupled elements in the private record. For example, a test record can use the following shape.

```json
{"category":"cat","edit":"illustrate","source":"subject-b","target":[96,96],"canvas":[512,512],"traits":{"ear":"preserved","fang":"missing","eye":"hidden"},"critical":["ear","fang"],"omitted":["fang"],"prior":[],"expected":[[187,270,24,32]],"proposed":[[188,272,18,21]],"coupled":[]}
```

Categories include `cat`, `dog`, `stemware`, `bottle` and `unfamiliar-prop`. Mark reversed details as `mirrored`. Exclude hidden traits from recognition scores. Record unavailable resource figures as null. Report eligible counts by category and cohort.

### Comparing recognition reviews

Use an isolated local study root for each visual cohort. Keep one attempt directory per dispatch, including rejected and failed work. Prepare both review packets for the same source, candidate and questions. Measure the shared preparation once. Send only the assigned packet to each independent reviewer. Reconcile the observations through the subject comparison route. Ask a human for a one-based blind choice before revealing trait questions. Use zero for uncertainty. Record visibility and any uncertainty at target size separately.

Use `--regression` with `kind` set to `recognition-v1` and a pinned `study` with the frozen manifest pin, limitations and cases by trial. Each case references the preparation measurement. Visual cases also supply all attempt record pins, human observation and both reviewer records. Save the result locally and add the `report` pin to verify the totals against the ledger. Keep separate check requests under the private study directory `.skill-tree/artifacts/recognition-study` as `visual-check.json` and `controls-check.json` for focused verification. Portable checks cover scoring and rejection without personal material.

Count false passes against cases needing repair, and needless repairs against cases with all critical traits preserved. Exclude unresolved judgments from both denominators. Count previous fixes only when applicable. Attribute shared costs once. A smaller packet alone cannot establish lower token usage, lower cost or faster review.

Pin the initial source response separately in `human.source_response`. Bind the same evaluator and blind packet to the original reply and a map of answers by card containing trial and choice. Keep the later trait response distinct.

Share one inspection pin between both reviewers. Keep the original native PNG and derive the review size from the brief and the target size from the cohort. Record `ffmpeg scale lanczos` and the actual source dimensions. Live verification requires FFmpeg and reproduces both views directly from the original to compare decoded samples.
