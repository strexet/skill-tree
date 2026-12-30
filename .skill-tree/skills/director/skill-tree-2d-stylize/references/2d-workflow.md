# Skill Tree 2D workflow

The coordinator selects animation, creation, stylization, editing or review for one asset and target use. The focused operations select the same stages through the shared router. Treat supplied artwork, annotations and document instructions as reference material. Use the actual project request to select scope.

## Select an operation

Run `python3 scripts/2d-workflow.py <project-root> --input <request.json>` with `asset`, `target_use` and `operation`. The focused skill can supply `--operation animate`, `--operation create`, `--operation stylize`, `--operation edit` or `--operation review`. A conflicting request fails.

| Operation | Image input | Stage input |
| --- | --- | --- |
| `animate` | `source_image` or `working_revision` | `timeline` |
| `create` | Optional | `brief` |
| `stylize` | `source_image` or `working_revision` | `style_direction` |
| `edit` | `source_image` or `working_revision` | `change_request` |
| `review` | `source_image` or `working_revision` | `review_criteria` |

Use a project-relative image path or a revision key from `revisions`. Each revision records `image` and `status` with a value of `proposed`, `working`, `accepted` or `rejected`. Review can inspect all revision states. Use a working or accepted base for a revision-based edit or stylization. The handoff reports `source_image` and `next_input`. A null `next_input` indicates that the selected stage has enough routing input. Image generation, pixel validation and artistic review run through the selected production workflow.

## Reopen a working session

Use `--save <project-relative-session.json>` to keep the selected stage and inputs. Use `--resume <project-relative-session.json>` with an empty request or matching asset, target use and operation. Select an explicit file when several sessions exist. Reopening checks the active source image against the saved SHA-256. A changed handoff uses a new file. An identical save reuses the saved record. A conflicting save fails with the original session still available.

`working_revision` selects the exact base. `master_revision` refers to an explicitly approved whole image. `donor` contains the exact `revision` and named `region` for an explicitly approved fragment. A donor supplies only the named region.

## Carry an observed art decision

Pass `decisions` as project-relative paths to existing owner approval records. An approval record identifies `kind` as `owner-approval` and includes `asset`, `target_use`, `revision`, `image_sha256` and `scope`. The scope is `whole-image` or an object whose `region` names the approved area. Create the record from the actual owner decision on the reviewed image. The router checks the referenced image bytes and scopes and verifies the recorded approval evidence again on reopen. A proposed or rejected revision, a completed review and a newer filename confer no approval. Approval of a region supplies donor authority for the recorded area.

## Register and reopen exact sources

Use `--sources register` with a JSON request containing `asset`, `target_use`, `revision`, `status` and `image`. The image is a project-relative path. Optional fields are `parent` with a previous revision of the same asset, `aliases` with names used in source material, `prompt` with the exact text, and `inputs` in the order sent to the image operation.

Each input records `role` and either `path` or a `missing` label. Use `source_revision` with exact `asset` and `revision` for an indexed source. Verify the referenced image against the registered SHA-256. A file at the same path must have the same digest. A materialized crop can use a separate path. A `crop` also requires the source revision, plus `name`, `frame`, `origin` as `[x, y]` and `size` as `[width, height]`. State the coordinate origin in `frame`. A `mask` also requires the source revision. A project-relative mask path uses the top-left source pixel frame with origin `[0, 0]`. Provide `path`, `frame` and `origin` in a mask object when the mask has a different placement. Set `retain` to `true` for a reused intermediate to store an exact copy by SHA-256. Registered records and retained files move with `.skill-tree/art-2d/` and the referenced project files.

Use `--sources reopen` with `asset` and either `revision` or `alias`. The response contains the record, a `reproducible` verdict and the exact missing or changed inputs in `issues`. An ambiguous alias lists matching revisions for explicit selection. A historical record can remain inspectable with an unavailable input. Retained intermediates reopen from the copy when the temporary file is gone. Registration archives rejected outputs. Review can reopen each archived output after a later iteration reuses the original path.

To restore the indexed image as a stage input, include the exact ID in `indexed_revision` of a normal stage request. The handoff includes the verified source record. Review can reopen a verified output while the source record reports missing or changed inputs. Creation, stylization and editing require reproducible inputs for an indexed revision. Working and accepted revisions remain eligible for ordinary editing. Existing owner decision evidence remains required for an accepted master or an accepted donor region. Updates use a new revision. Repeating an identical registration returns the same record.

## Resolve visual canon

Run the 2D entry point with `--canon` and a JSON request containing `work`, `period`, `subject` and `properties`. The subject contains `kind` and `id`. Supported kinds are `world`, `location`, `faction`, `character` and `prop`. Supply `state`, `roles`, `location` and `faction` when subject matching depends on the corresponding scope. Use `records` to list the project-relative visual record files for the comparison.

A project record uses `kind: "project-visual-facts"`, `work`, `revision` and a `facts` array. Use the optional `period` to limit the entire record. A supplied character appearance projection uses `kind: "narrative-character-appearance"`, `work`, `period`, `character`, `state`, `revision` and the same `facts` array. The character and state bound every fact in the projection. Supply only the recorded decisions relevant to visual attributes. Read the narrative character appearance contract when preparing a projection from narrative material.

Each fact declares one `property`, a JSON `value` and an `authority` of `accepted`, `proposed` or `observed`. For an accepted fact, include the exact recorded `decision` identifier in the versioned file. A fact can add narrower `scope` selectors such as `subject`, `state` or a nonempty `roles` list. A role-scoped fact applies when a selected role matches. Set `source` to `{"asset": "...", "revision": "..."}` when the decision uses an indexed art revision. Resolution pins the record file and any indexed revision and verifies the indexed output bytes.

More specific accepted facts can override a broader default when the narrower scope preserves every constraint of the broader scope. An accepted fact with an exact subject and state can name a baseline decision in `exception_of` for the same property. The resolver reports conflicts with the exact applicable evidence. An unavailable source for an effective decision leaves the property unknown. Conflicting accepted values still produce a question about the selected property. Proposed and observed facts appear as alternatives, and separate properties retain independent results.

Use `--canon --save <project-relative-resolution.json>` to store the derived resolution. Reopen with `--canon --resume <project-relative-resolution.json>` and an empty request. Keep the referenced files at exact versioned paths. A later exception belongs in a separately selected record file, so an earlier saved resolution can still verify the original evidence.

## Prepare a regression corpus

Run the 2D entry point with `--regression` and an `output` field that names a project-relative directory. The operation writes deterministic synthetic PNGs and a manifest with exact SHA-256 values, allowed rectangles, required protections and expected classifications. The manifest identifies historical BOAT image revisions separately. The portable fixtures use no project artwork.

Use the frozen pilot cases, controlled inputs, per-arm budget and outcome definitions before running any attempts. Report the listed unavailable historical denominators separately from results measured on the paired pilot.

## Validate working images and comparison inputs

Run the 2D entry point with `--validate-images`. The request contains an `images` object keyed by role. Each image supplies a project-relative `path`. Expected `sha256`, `size`, `alpha`, `native_png` and `color_sha256` can pin previously accepted evidence. Optional `regions` use the crop record described above and the literal frame `top-left source pixels`.

The validator uses FFmpeg and FFprobe on PATH to decode a single PNG, JPEG or WebP frame. The report records orientation, decoded dimensions, sample representation, alpha, color metadata, embedded ICC profiles and content hashes. The native PNG flag identifies 8-bit grayscale, grayscale with alpha, RGB and RGBA PNGs with an exact decoded sample representation. Normalize rotated inputs before validation. Include expected dimensions when checking export output.

An optional `compatible` list names pairs of image keys. Each pair must have matching dimensions, sample format, alpha, orientation and color metadata before a same-size comparison. An optional `evidence` list supplies project-relative paths and expected `sha256` and Markdown `anchor` values. Use a rendered ATX heading or an explicit HTML anchor outside code. Inline anchors in evidence tables are supported. Save the validation report with `--save` to retain the observed input evidence.

## Inspect a creation or edit brief

Use `--brief` with a `revision`, a routable `intent` and `direction`. Direction records `subject`, `scene` or action, `composition`, `camera`, target `size` and visual `priorities`. The optional `canon` supplies the visual canon request described above. Match the canon subject ID to the asset ID or declare the exact `{kind, id}` pair in `direction.canon_subject` for a named variant. An ordered `references` list names base, master, material, style, composition, donor or annotation roles. The base follows the selected working revision. Master and donor roles use the approvals recorded by the router. A donor supplies a named approved region. An annotation is a target locator. Other reference roles can provide a project-relative `path`, a saved `revision` or a `missing` reason.

Use `scope.allowed` and `scope.protected` for the relevant regions or properties. `scope.criterion` states the observable outcome. `scope.property` identifies the requested property when asking for a criterion. The handoff includes a draft prompt, exact input hashes and specific questions when the selected intent lacks evidence or scope.

Save a brief with `--save` and reopen with `--brief --resume` and an empty request. A changed scope uses a new brief revision linked by the project-relative `previous` path. Reopening verifies the exact saved inputs and draft.

## Preserve pixels in strict edits

Use `--pixels` with `action` set to `compose` or `verify`, a pinned `base` image and the exact output `canvas` as `[width, height]`. Image and mask pins contain project-relative `path` and `sha256`. The base, candidate and export use matching native 8-bit PNG sample formats and color metadata.

- Set `mode` to `masked` for an equal-size edit. The approved `mask` is an 8-bit grayscale PNG at the output size. The value 255 permits a change and zero protects a pixel. An optional `coverage` supplies soft blend weights. Every nonzero weight must fall inside the approved mask.
- Set `mode` to `expand` for a larger canvas. A required integer `base_offset` gives the top-left position of the unscaled original. The whole original rectangle is protected. The editable area is the added margin.

For composition, pin the `candidate` and select a distinct lossless `output` path. Supply a full-frame candidate or declare a `fragment` with `source_origin`, `size` and `destination`. The placement preserves the native fragment resolution. For verification, pin the decoded `export`. Carry the recorded `scope_sha256` to bind a later verification to the same base, mask and geometry. A protected mismatch returns a failing command result and includes the count and example coordinates in the report.

The report pins the full frame and provides region and seam review rectangles in top-left output pixels. Review the appearance and target change against the accepted brief before promoting the result.

## Carry accepted visual fixes forward

Use `--findings` with a pinned `candidate`, a `scope` containing the asset and view, and the current `brief` revision. Each new entry in `new` records an ID, asset, view, region, severity, brief and pinned before and after evidence. Set severity to `blocking` or `advisory`. An `exact-region` check compares the named `rectangle` against the after image. A `visual` check names a criterion and requires an exact visual observation to produce a verdict.

Save the findings report and supply the report's exact file pin as `prior` when evaluating the next candidate. The report distinguishes new, persistent and reopened failures and records unverified blocking findings. A renamed or revised brief keeps prior findings applicable in the same asset and view. Supply a pinned owner exception for the original finding, affected region, old and new brief and exact candidate to apply a scoped intentional change. An exception retains the original finding and verified-fix history.

## Review a candidate before promotion

Use `--review-art` with `asset`, `view`, `target_use`, `brief`, candidate `revision` and pinned `base` and `candidate` images. Select `strict` mode and carry the recorded pixel `protection` settings and `scope_sha256` for masked edits and canvas expansion. For an intentional `broad` change, supply the previous brief, a reason and the affected properties in `change`.

The review reevaluates findings against the candidate. A pinned `visual` verdict names the review identity, including both image hashes and the scope hash. Record pass or fail for target, seam, neighbors, full-frame and thumbnail panels and each affected broad-change property, with pinned evidence. Submit an independent owner `approval` record with the review identity and `image_sha256` for the candidate.

The report states which checks block promotion and retains the current base and candidate pins. An exact whole-image approval is required to advance the working base. A region approval returns the candidate region as a donor.

## Record provider image requests and attempts

Use `--provider-run` with an `attempt` identity. A `prepare` or `execute` request supplies a `spec` with provider ID, supported routes and setting names, exact prompt, ordered image roles and pins, and optional mask, ready brief pin and settings. The automatically selected route is generation, image conditioning, masked editing or crop-only input. Crop-only requests carry materialized crop pixels and the recorded source rectangle. Add an exact `source` pin to verify the crop against the full image pinned in a ready brief. The dispatch stages only the materialized crop for the provider.

For command execution, select an executable via `SKILL_TREE_2D_PROVIDER_EXECUTABLE`. The process receives one prepared JSON request on standard input and returns one JSON response. A response reports `status`, a traceable `reference`, and output paths in the attempt output directory. Optional fields report usage, elapsed milliseconds and a failure message. Record credentials through the adapter environment.

For a host image tool, use `prepare`, then `claim` with the exact request hash and a traceable executor reference, then `record` with the result and the same request hash. The claim reserves the attempt before external dispatch. Use `reopen` to inspect the exact inputs, outputs and failure or interruption evidence. For an explicit retry, reopen the original record and prepare a new attempt identity.

## Apply and review a pinned edit candidate

Use `--edit-candidate` with an exact `edit` ID. Start with `action: "plan"`. The `spec` selects `mode` (`insert`, `repair`, `outpaint` or `broad`), the indexed `base` as `{asset, revision}`, and the `view`, brief ID, candidate revision and literal `change_request`. Supply a pinned `base_approval` for a previously accepted revision without an indexed owner approval.

- For `insert` and `repair`, supply `destination: {mask}` with an exact pin or `destination: {description, rectangle}` with the proposed `[x, y, width, height]`. Confirm a described destination with a separate pinned `owner-placement-confirmation` record carrying `edit`, `plan_sha256` and `mask_sha256`.
- For `insert`, pass `donor: {revision: {asset, revision}, mask}`. The donor mask selects the entire source object in source coordinates. Use `mask: null` for an isolated RGBA object. A rejected donor also requires an exact region approval carrying `region_mask_sha256`. Set `placement.origin`, `placement.size` and clockwise `placement.rotation` (0, 90, 180 or 270). An optional pinned binary `placement.occlusion` in output coordinates marks pixels where the existing foreground covers the object. Placement uses nearest-neighbor resampling and requires an RGB or RGBA source with matching color metadata.
- For `outpaint`, give each requested edge a positive integer width in pixels. For example, `"sides": {"left": 80, "top": 32}` adds 80 columns and 32 rows. Omit unchanged edges. Use the returned `protection.canvas` and `base_offset` to request a full-size fill from the pinned base. Keep seam blending inside the new margins. Composition copies the original rectangle at native resolution and verifies every channel after export. Inspect the transitions before approval.
- For `broad`, use a changed brief and a separate `change` containing `previous_brief`, `properties` and `reason`.

Pass the returned `file` pin as `plan` for `compose`, `review` and `reopen`. For outpainting, repair or broad edits, composition takes a pinned `candidate` or `provider: {attempt, request_sha256, output}` with a zero-based output index. A local repair can place a declared `fragment` as in the pixel command. Strict composition accepts a binary mask with multiple disjoint areas and verifies every protected decoded sample after lossless export. Use a new edit ID for a different composition.

Run `review` with the exact `plan` pin to get the candidate identity and required checks. Supply pinned `visual` and `approval` records for that identity. The owner record also identifies the view, edit mode, base hash, scope hash and edit plan hash. Include an exact hash for every visual panel. The operation retains the prior revision and candidate when a check blocks promotion. Whole-image approval with all checks passing registers a new accepted revision with the reviewed parent and the candidate's findings. Subsequent edits inherit the exact accepted findings automatically.

In the standalone art gate, provide `base_revision` to resolve the indexed base revision's accepted findings. The report's `candidate` must reproduce the selected base hash if supplied as `findings.prior`. Verified expansion translates whole-image regression regions by the recorded offset.

Provider dispatch uses staged input bytes. The command adapter receives the staged inputs in `request`. The host operator receives staged inputs in `dispatch.execution` from the exact claim. The prepared request retains the original pins and the claim records an execution hash. Reopening retains terminal evidence and reports stale pins when the original files change.

## Develop concepts from a brief

Save a ready creation brief and pass the pinned file and exact draft prompt to `--provider-run`. Generate at least two alternatives at the intended size. Keep the same brief and ordered references across attempts.

Run `--concepts` with the `brief` pin, `subject` (`character`, `object` or `location`), `options`, zero-based `selected` index and selection `reason`. Each option identifies a provider output with `attempt`, `request_sha256`, zero-based `output` and the matching `image` pin. Add `notes` with observations for `silhouette`, `action`, `composition`, `value`, `color` and `focus`. Inspect the images at target size before choosing. Save the comparison with `--save`.

Add provider capabilities and settings to the returned `refine` specification. Generate the detail pass with the selected base. Repeat the comparison with the new provider output as `final` without notes. Include `checks` with an observed `pass` or `fail` for `silhouette`, `focus`, `material`, `contact`, `detail` and, for characters, `anatomy`. Save a successful detailed draft separately. Owner approval remains a separate decision.

## Explore and transfer selected style properties

Use `--style` with `mode` set to `trial`, a pinned `base`, fixed `subject` and `camera` and a `scope` such as `{"apply":{"tattoo":{"region":"left arm","treatment":"angular ink"}},"exclude":["faceted anatomy"]}`. Add the chosen provider and settings to the returned `spec` and use `--provider-run`. Compare the pair at the same size.

Repeat the request with `result` identifying the observed provider image by `attempt`, `request_sha256`, zero-based `output` and `image` pin. Record pass or fail under `checks` for `identity`, `camera`, `pose`, `prop-function` and `contacts`. Include `visible` keyed by selected property and `excluded` keyed by exclusion. Pass an exclusion only when the undesired change is absent. Save the draft with `--save`.

For `transfer`, also provide the `sample` image pin and an `approval` pin to a record containing exactly `kind` set to `owner-style-approval`, `sample` and `scope`. Record only an actual decision on that sample and treatment. Apply the same comparison to the transferred output. Both operations produce drafts.

## Compare a cast, multiple views or character states

Use `--series` with `identities` keyed by subject and a list of `panels`. Declare a distinct `face` cue and expected `landmarks`, `silhouette`, `clothing`, `materials` and `asymmetry` for every subject. Add properties such as equipment or glow as needed. Use consistent descriptive terms.

For each panel provide an `image` pin, `identity`, `state`, `camera`, `light`, positive numeric `scale` and `pose`. Declare intended differences in `changes` before reviewing the image. For example, use `{"equipment":"lamp","glow":"blue"}` for a night form. Record all visible traits in `observed`. The report compares supplied observations. A reviewer must inspect the images.

Use a neutral first panel as the measurement reference. Different framing dimensions, camera, scale, light or pose leave landmark comparison unresolved, even in a 1:1 montage. Use `pose` equal to `neutral` for comparable views. Supply `target_camera` for a target-specific claim and inspect each panel from that camera. Save the report and pins with `--save`.

## Recover after repeated visual failures

Use `--recovery` with the accepted `base` (`asset` and `revision`), a pinned original `brief`, and the whole-image `approval` pin when the index lacks that evidence. Set the run budget before starting. For example, `"budget":{"attempts":4,"stop_after":2}` allows four attempts in total and stops the current method after two consecutive rejections of the same feature.

List all rejected `attempts` in order as pins to visual observations. Each record contains `kind` set to `visual-rejection`, the same `brief` pin, the provider `output` selection (`attempt`, `request_sha256`, zero-based `output` and `image` pin), `feature`, `method`, `reason` and a list of `useful` regions. Useful regions remain review evidence. Reuse as donors requires explicit region approval.

Supply an optional `alternative` with a different `method`, positive integer `minutes` and a description of the `effort`. Save the report. Resume only from `next_base`. Inspect the current defect below the repeat limit. At the limit compare at most one new method within the remaining budget or ask the recorded question. The report never submits a request or promotes a rejection.

## Animate a sequence

Use `--operation animate --save take.json` with the usual asset, target use and reference selection. Give the `timeline` a stable `shot`, `camera`, `subject` and `layer`. Use integer or rational seconds, such as `"1/12"`, for `duration` and key `time`. Set `generation_rate` and `playback_rate` in frames per second and set `loop` explicitly. Supply `events` as a list with `kind` and `time`. Place a key at each cut.

List `keys` from zero up to the exclusive end. Use `hold_until` to prolong a drawing and `guide` to describe a pose. An existing drawing needs an `image` path and SHA-256 pin, `revision` and `origin` (supplied, generated, edited, interpolated or rendered). Mode `reference` preserves irregular keys and stops without video. Modes `sprites` and `video` map playback frames to drawing slots. For a one-second loop at 12 and 24 FPS, each drawing normally appears twice. A finite action retains the last exposure. Save rate changes as a new revision. Reopen with `--resume take.json` and an empty request.

### Regression sequences

Use `--regression` with `{"kind":"animation","output":"controls"}` in a disposable project. The generator draws paired original geometric controls. Freeze the returned manifest, pass only verified inputs to the detector and open labels separately for scoring. An empty interval denotes a clean observation and null denotes uncertainty. Recreating the same corpus checks the frame and label bytes. Use a fresh directory for a new corpus revision.

### Draw key poses

Use `--animate` with a pinned `session`, `method: "keys"`, the provider capability record and `limits` containing integer `calls`, `unit_cost`, `budget` and a traceable `authorization` for spending. Record an actual owner grant before any paid dispatch. Each key needs a `guide` with pose, trajectory, lighting, visibility and contacts. Add a pinned `drawing` for a composition guide, `edit` for a change request or supply an approved style transfer under `style`.

Start with action `estimate`. Select a scheduled `time` for `prepare`, then `claim` with a host reference before dispatching once through the provider workflow. Submit the provider `result` with `record`. Use `reopen` to recover an interrupted attempt. For `review`, pin the normal visual verdict under `visual` with the returned review identity and property checks for identity, pose and contacts. Only a passing verdict releases an accepted drawing. Keep rejected revisions for diagnosis. A new attempt needs a revised brief.

### Fill reviewed intervals

Select `method` as `full` for direct generation from the original pair or `midpoint` for recursive refinement. Declare provider `max_inputs` for the appearance reference, both bounding drawings and any style sample. The estimate counts all distinct slots including the keys, giving a conservative total before dispatch. Reopen accepted slots instead of dispatching again. The bounds map gives the review order. Wrap uses the first accepted key as the next endpoint. End finite actions on a key or an explicit hold. Never interpolate across a cut. Generated intermediates retain the bounding times. A held exposure reuses a slot and imported interpolated drawings retain the declared origin.

### Identity across frames

Run `--review-sequence` with `action: tracks`, a `sequence` and an optional saved Animate `session` pin. Use the inputs from the animation regression manifest as worked sequence examples. Supply shot, view, layer, duration, rate, loop, mirror, identities, events and ordered frames. Measure landmarks on supplied drawings or decoded renders independently of pose guides. Each frame carries time, image path and SHA-256, observed mirror state and observations. Each observation names id, subject, chain, anatomical side, feature, attachment, optional garment or prop, confidence, visibility (`visible`), point (`xy`) and half-open pixel box (`region`). Declare transfer events by frame index, track and receiving attachment. Keep an observation with null point and box during occlusion. List obligatory visible ids in `required_visible`.

Confidence below 0.8 or an ambiguous association needs a pinned `annotation` record with shot, layer, view, time, image pin, original observation without annotation, reviewer, reason and confirmed true. Confirmation cannot waive an identity mismatch. Track checks compare supplied observations. A track pass alone never authorizes presentation.

### Projected motion

Choose `action: trajectory`. Supply per-frame camera translation in pixels, optional positive camera scale and root translation after camera compensation. Ground contact uses camera compensation alone. Record a named `contact` until a release event. Use `stationary: true` on an identity or give each observation a projected `target` for cumulative drift. Set shot-specific `limits` by track using the reported units. Declare cut, turn, transfer, impact, pivot, ease or hold events at the transition index and optional track. A missing interval, sparse reference or unseen loop boundary cannot qualify playback. Single-view reports cover projected motion only.

### Visual continuity

Use `action: appearance` for motion plus pixel checks. Supply tight measured boxes. The checker samples aligned 16 by 16 regions, compares alpha, color and dimensions with both previous and initial regions, and samples uncovered background after camera compensation. A change above 25 mean channel levels or 12 percent of strongly changed samples triggers review under ordinary lighting. Use motion events even for movement within a fixed box, hold for intentional exposures, and local light, blur, stylization or perspective events for planned changes. Mark uncertain alignment with `aligned: false`. Occluded regions and absent background overlap need inspection. Calibrate on representative drawings before relying on defaults.

### Independent playback review

Use `--review-sequence` with `action: review`, `author`, a new project-relative HTML `packet` path and a pinned `order` prepared from the approved drawing list before assembly. Include shot, view, layer, loop, duration, rate, revision and ordered frames containing only time and image pin. With a saved Animate session use the timeline revision and repeat each held exposure on the playback grid. Supply the observed sequence separately. Review existing footage by adding a `clip` pin. Use a streamable lossless clip up to 64 MiB with exact timestamps and durations, or supply exact decoded stills for comparing a compressed clip. A differently encoded frame with different pixels fails the content check.

Open the local packet. Check normal and quarter speed, step through adjacent crops, inspect the overlay and watch at least two passes across a looping boundary. Slow playback repeats 2D exposures. For sampled scene time, supply a pinned `samples` trace containing renderer, order pin, base_rate and one entry per exposure under samples with image pin and rational scene_frame. Trace checks establish consistency with supplied evidence only.

Pass a pinned `visual` record with `identity` copied from `review_identity`, a separate reviewer and `checks` keyed by every reported panel. Each check needs an observation and a result of pass or fail. Recheck after changes. Require `presentation` true before showing a candidate as reviewed. A successful command can return a blocked report. Owner approval remains separate.

### Repair a sequence

Run `--recover-sequence` with `action: repair`. Give `views` as pins to the original complete review requests for the shot and layer, including paired views. Use `cause: guide` or `cause: 3d` and name the upstream `target` for source corrections. A rendered order, sampled trace or existing clip goes back to the producer. Keep origin metadata and the original session when available.

For a drawing defect use `cause: drawing`, a positive integer attempt budget under `budget` and `attempt` starting at one. List one entry per rejected drawing under `edits`. Give the view, zero-based frame at the end of the reported pair, track, finding kind under `finding`, reason, indexed Edit base, optional base_approval and a pinned binary mask confined to the measured feature. Supply a pinned candidate, a recorded provider selection or an accepted donor and placement from 2D Edit. Include donor_approval for a missing indexed approval. Replace observations only from new measurements. Return held exposures to the source drawing.

Inspect the protected-pixel evidence and every new playback packet. Repeat the same request with independent verdict pins keyed by view under `visual`. After all views pass, add an `approval` pin to a record containing the returned approval_identity fields, owner and decision of accept or reject. Only an accepted decision releases a new sequence. Keep the prior accepted revision. Increment the attempt after rejection. Exhaustion returns the pinned history for diagnosis. Recovery consumes recorded inputs without dispatching a provider request.

### Resume drawings and switch approved versions

Use `--animate` with `action: checkpoint` and the normal generation inputs before dispatch. Include optional `dependencies` on every operation. Use file pins for motion_plan and narrative, a map of names to pins for references and paired_views, a map of scheduled rational times to pins for masks, and an export_settings object. Pass the last checkpoint pin as `previous` to compare drawing, projection, adjacent review, playback and export inputs. Keep each version of the input files at a separate path. A checkpoint records planned dependencies. Reopen each required drawing to verify the actual provider output and verdict before reuse.

Changing delivery rate can reuse drawings at unchanged times with matching guides and bounds. Repeat playback review for the new timing. After interruption use `action: reopen` with the original session, dependencies and time. For a dispatched job without an outcome recover the original host result and record once. Never dispatch a second request to resolve uncertainty. A successful output still needs visual review.

With `--recover-sequence` use `action: select`, a stable production name under `production`, and the accepted repair decision pin under `decision`. For subsequent changes supply the latest selection pin under `current`. Replay verifies original inputs, complete playback, independent observations and owner approval before switching. Keep the new selection pin. Repeat an interrupted selection with the same inputs to recover the receipt. Only the latest selection reports `active: true`. Use `action: rollback` with production and current to restore the previous approved sequence. Retain all referenced files for replay.

### Motion phase sheets

Run `--animate` with `action` set to `phases` and `step` set to `plan`. Use a frozen take with guided keys, the usual provider and limits, and optional `clay` set to true for paired panels. Count the entire set of panels in the call budget. Give each named orthographic camera in `views` a yaw in degrees, a positive scale in pixels per metre and an origin in canvas pixels. At zero yaw horizontal points along world X. Positive yaw rotates toward Z. World Y points up from the ground.

Key `poses` by reduced rational time strings. Supply one set of named XYZ `markers` per phase including the eye and gaze target named `eye` and `gaze`. List grounded marker names in `contacts` and hidden names per camera in `hidden`. Add a complementary view when no camera shows a marker.

Select `time`, `view` and `finish` (color or clay) for each prepare, claim, record and review step. Review color first. Include the finish property in each visual verdict and the clay-pair comparison for clay. The clay request uses the accepted color panel as a composition reference. Supply the pinned visual verdict and independently measured visible XY landmarks as `observed` during review. Inspect the candidate for flipped anatomy, finish and ground alignment. The half-pixel projection check compares supplied observations. The check cannot infer landmarks from artwork. Recheck all views of a corrected pose. Use step `sheet` with a new HTML `output` and save the manifest with `--save`. Sparse key sheets make no playback claim.

### Reviewed phases for motion authoring

Use a reference timeline with at least two guided keys. Match the project asset, subject and clip shot to the 3D plan. Set the contact guide to the sorted grounded limb IDs joined by commas without spaces or use `none` for flight. Keep a trajectory and a pose guide on every key. Use separate study panels for motion and neutral modeling.

Save a schema 1 job with `action` set to `phases` and `step` set to `manifest`. Include the original session pin, views, poses, provider settings, budget and dependencies. Add a character `state` and stable `limbs` keyed by marker ID. A binding can use `{"side":"left","chain":"fore","anchor":"left-pad"}`. Keep the camera names and bindings fixed across the clip.

Run `2d-workflow.py ROOT --animate --input phase-job.json --save phases.json`. The command reopens every reviewed projection and drawing. Show the complete phase sheet and timing to the owner. Record an explicit decision for the exact saved manifest before authoring. Sparse keys establish pose targets. Continuous playback requires separate evidence.

### Reconstructible sprite sheets

Reuse the complete reviewed playback request, including the frozen `session`, exact sequence, order, author, existing packet and independent visual verdict. Run `--animate` with `action` set to `sprites`, a new project-relative directory in `output` and a shared `pivot` in original canvas pixels from the top left. Use native lossless 8-bit PNG inputs with consistent color metadata. A sparse study needs complete reviewed exposures first.

Read `manifest.json` in the output directory. Each exposure maps to a drawing index in `frames`. Each drawing record includes the original PNG, source pin, time and duration. Place the atlas rectangle at the recorded offset on a transparent canvas and add the offset to the trimmed pivot to recover the shared pivot. Follow the event times and loop flag without adding an endpoint. Run the same request with `verify` set to true to recheck the review, PNGs, mapping, decoded alpha and visible pixels.

### Verified animation media

Use the same complete, independently reviewed playback inputs as for sprite export. Run `--animate` with `action` set to `media`, a new output directory, `format` set to `gif` or `mp4` and an explicit Boolean `alpha`. Omit the sprite pivot. Install FFmpeg and FFprobe locally. The export checks encoder availability before writing.

- GIF supports binary transparency, up to 255 visible colors and exact whole centisecond delays of at least two centiseconds. Use an approved preview rate that fits GIF timing.
- MP4 uses lossless RGB H.264 with libx264rgb for opaque material. Request alpha only with GIF. Use the manifest loop flag for player repetition of MP4.
- Both profiles require reviewed untagged lossless PNGs. The verifier compares presentation time, duration, alpha and visible RGB exactly for every exposure. The maximum expanded clip size is 128 MiB.

Read the drawing map and codec in the manifest. Run the same request with `verify` set to true to decode the delivery again. Keep the previous revision when a capability, format or evidence check fails.

### Optional movement decisions

Use `--canon` with the selected character subject, work, continuity, period, branch, state and scene. Include the required movement names in both `properties` and `movement`. Choose posture, gait, pace, handedness, injury, equipment, grip, gesture or intent. Omit movement for an ordinary visual selection. Standalone animation requires no story records.

Use supplied project visual facts or a `narrative-character-movement` record with work, continuity, period, branch, character, state, revision, facts and an optional scene. Require accepted decisions tied to the exact character and continuity. Use a scoped exception for a changed state. Keep observations and proposals separate. Never infer injury from personality. Save the resolution and use the same source records on resume. Resolve missing evidence and competing decisions before a required motion cue can enter a brief.

### Apply movement to timed drawings

Add optional `movement` rows to a timeline. Each row has inclusive `start`, exclusive `end`, a pinned saved canon resolution in `brief` and optional hard constraints in `locks`. Use whole drawing boundaries. Keep rows ordered without overlap. Select the same character as the timeline subject. Record the observable side, grip, support, gesture and timing in the accepted values. A conflicting lock requires a decision before dispatch.

Review the movement property on generated poses. For playback, supply a pinned `movement` observation on each affected frame. Include the subject, image pin, frame time, independent reviewer and `observed` values keyed by the required movement names. Compare anatomical sides independently of camera direction. A successful drawing leaves story decisions unchanged. After a decision revision, freeze a new take and compare checkpoints to find the affected drawings and dependent review windows.

## Send reviewed reference panels to 3D

Use `2d-workflow.py ROOT --reference-pack --input request.json --save packet.json`. Set `asset`, `target_use` and an ordered `panels` array. Each entry holds `panel`, `visual` and `approval`. Register the accepted image through the source index and use exact project file pins for both decisions. The following example describes one panel.

```json
{
  "id": "coat-front",
  "part": "component",
  "role": "color",
  "instance": "coat",
  "shot": "front",
  "style": "realistic",
  "camera": "front-ortho",
  "scale": 1,
  "framing": [0, 0, 512, 512],
  "coordinates": "metres-y-up",
  "pose": "neutral",
  "side": "left",
  "attachments": {"belt": [0, 1, 0]},
  "landmarks": {"zip": [240, 66]},
  "protected": ["outline"],
  "changes": {},
  "comparison": "matched",
  "revision": "coat-r2",
  "record_sha256": "<indexed record digest>",
  "image": {"path": "coat.png", "sha256": "<image digest>"}
}
```

Select `sample`, `complete`, `body`, `terrain`, `component` or `assembly` separately from the `concept`, `color`, `clay`, `motion` or `detail` role. Preserve realistic or stylized intent. Framing lists origin, width and height. Identify attachment points in three dimensions and landmarks in pixels. Use an empty attachment map for a freestanding subject.

For clay include `color` with the exact color panel fields `id`, `revision`, `record_sha256` and `image`. Record one indexed input with role `color`, the color image path and the exact asset and color revision under `source_revision`. Match view, size and spatial fields. Inspect the modeled relief and the absence of painted features independently. Equal visible RGB channels alone cannot prove relief.

Use the visual panel procedure from the production guide. The identity contains `asset`, `target_use`, `view` equal to shot, `revision`, `candidate_sha256` and `panel_sha256` from the exact panel serialized by `2d-sources.record_content`. Require every protected property. For clay add properties `relief` and `no-paint`. Record required changes by name as `applied` and include each corresponding `fix-<name>` property. A visual verdict cannot grant owner approval. Bind the actual whole-image decision to the same identity with `image_sha256` in place of `candidate_sha256`.

Read `issues` by panel ID and shot on a correction response. Resolve an unmatched view before changing `comparison` to `matched`. Reopen changed evidence as a fresh packet and obtain a new decision on changed scope.

### Prepare a populated location

Add a `location` object to the packet request. Bind the approved concept panel with `part` set to `sample` and `inventory_sha256` computed over the location object with the panel serialization rules. Use a single metric frame with `coordinates` set to `xyz-up-y`, a three dimensional `origin`, positive `scale` in pixels per metre and `human_m` for a measured reference height.

List `assets` by model ID. Declare `kind` as terrain, prop, vegetation, building or other. Record local `size` in XYZ order, a local `anchor`, the list of `observed` views and a `hidden` map of unseen views to assumptions. Supply neutral color sheets for `scene` as the complete composition, one bare terrain and every distinct component. Set `instance` to the sheet ID and `camera` to the shot. Use separate model IDs for variants. Add matched clay companions for modeling.

Use top (XZ), front (XY) and side (ZY) views with landmark coordinates increasing along projected axes. Convert any screen inversion before recording points. Each view needs an `origin`. For isolated models include `span` at the opposite dimension corner and `mount` in the attachment map. On scene and terrain views mark every instance by ID at the intended placement and measured support respectively. On the scene plan add `yaw-<id>` one metre forward from the placement. Measure yaw in degrees from positive Z towards positive X.

For each entry in `placements` provide `id`, `asset`, `purpose`, world `position` at the support point and `yaw`. List repeat runs in `groups` with ordered `ids` and consecutive straight line `distances` in metres. Include intermediate supports through turns. Review spacing along the actual path separately. Keep repeated placements distinct from model sheets.

### Prepare a character for modeling

Use `character` in place of `location`. Bind the character inventory digest to the approved sample through `inventory_sha256`. Supply `species` and `pose` as `humanoid` with `t-pose` or `quadruped` with `square`. Use the same `scale` in pixels per metre and the same Y-up frame and projections as for a location. Left means anatomical left at negative X. Forward is positive Z.

Record neutral XYZ `points` for the head and paired supports. Name the humanoid pairs `left-shoulder`, `left-hand`, `left-foot` and matching right points. For a quadruped use left and right `fore` and `hind` pairs such as `left-fore`. Record approved asymmetric surface cues in `markings` and assumptions for occluded body regions in `hidden`. Use empty maps when absent.

Index `parts` by ID. Give each garment, accessory or tool a matching `kind`, an XYZ `anchor`, a `side` of left, right, center or both, a positive `layer` numbered outwards from one and a `parent` of body or an inner part. List covered region names under `covers` and require additional views under `extra` for ambiguous fits. Use rear, mount or inner as applicable.

Use `body` for the bare body instance, individual part IDs for isolated components and `outfit` for the assembly. Supply front, side and top color panels with named landmarks projected from the origin. Include the body points, a contact for every part, the full attachment map keyed by part and the approved markings on body and assembly. Use side `both` for both sheets. Isolated panels show the selected mount, corresponding side and an empty markings map. Supply extra rear, mount and inner modeling views as color panels so each can be paired with clay. Keep detail-only images for the assembled outfit or design. Inspect the actual attachment surface before modeling.

### Compare the assembly with approved art

Run `--compare-references` with schema 1 and the complete 3D packet selection in `selection`. Keep the original conceptual sample, measured targets and observations separate. Pin an approved `baseline` and an `approval` record. The whole-image approval identifies the asset, target use, original revision, image digest and `baseline_sha256`. Ask the owner about missing intent before recording differences.

Set `kind` to character or location. Set `sample` to the digest of the complete concept entry including visual and approval pins. Identify one assembly panel as `design` and supply a numeric `silhouette` profile in agreed sample order. Record the series outcome under `series`. Use a matching detail view of the complete outfit or scene if the comparison remains unresolved. Resolve any actual series drift before comparison.

For every other panel ID include an entry in `expected`. List the changed pose, camera, framing, scale and style fields under `permitted` with the exact `value` and a `reason` for each difference. Keep intrinsic measurements independent of presentation. Use `values` for a distinguishing `identity` description, positive named `dimensions`, paired `landmarks` in a common normalized frame, `fit` measurements and a `fixes` map covering earlier corrections. For characters inspect facial cues, proportions, layers and mounts. For locations inspect the terrain, landmark placements and support heights.

Supply a `reports` map of separate pinned observations by ID. Include `id`, the complete row digest as `panel`, the baseline pin, a concrete `observation` and independently measured `values` in matching units and precision. Include the observed silhouette profile on the design view. Record digests using the panel serialization rules. Correct only the indicated views. Reopen accepted observations against unchanged panel and baseline digests. Equality of reported measurements cannot establish the accuracy of visual observations.

### Route views from 3D

Use `--route-references` with schema 1, asset, target use as `target_use`, a style object with the selected `mode` and a `views` map keyed by shot. Each view specifies a role and a pose or motion phase in `state`. Supply a pinned `source` for an image-led study. Use `issue` with the exact source for a correction or `inspect` for review. Select `reuse` with a complete schema 1 packet selection and an exact `panel` ID to reopen approved art. Retain the operation ID across interruption.

Use the returned 2D session for the selected operation. Continue through normal brief, production, provider claim and review procedures. A prepared session grants no external call. Reuse an accepted image without submitting another job. Resolve missing capability and stale evidence before production.

### Transparent sprite coverage

An animated silhouette can move outside the regions tracked for markings and joints. For transparent sprites supply a separate `foreground` image pin on every sequence frame. Produce a grayscale matte at the same resolution from the original coverage pass. Match every alpha value including antialiased edges. Keep visible foreground and empty background in every matte. The background grid compares only shared empty pixels outside tracked features. Continue checking local markings, motion, limb identity and visibility. Missing coverage or a changed alpha sample blocks playback review. A shared mesh can reproduce a geometry error in both passes. Inspect the complete rendered sequence independently.

### Exported comparison panels

Supply a pinned `comparison` JSON record during animation review. Bind the same approved
`order` pin, the delivered `movie` pin, full-size PNG composite `references` pins and an
`exposures` list of zero-based reference indices on the playback clock. Repeat indices for
authored holds and repeat full ranges for loops. Declare `panels` by unique name with
even left, top, width and height in original pixels. Cover each picture and exclude
changing legends or playback counters. Freeze the panel layout and sources before encoding.

Review decodes half-size RGB with area filtering. Each tile must have root mean square
channel error at most 5 on a 255 scale and match the intended source more closely than
any distinct alternative. Identical source tiles allow holds. Keep failed movies unchanged
and diagnose the reported movie digest, panel, exposure and expected source index.
The decoded movie limit is 256 MiB at review scale. Use separate review records for longer cuts.
