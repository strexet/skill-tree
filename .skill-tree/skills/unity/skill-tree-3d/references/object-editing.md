# Object editing

Use the installed operation in the selected package directory. Preserve the source revision and work on separate candidates. Ask which occurrence to edit when a label or mark matches several. Confirm the destination, protected properties and scope for backgrounds, shared resources and consumers before writes.

| Source | Entry point |
| --- | --- |
| Artwork or a flattened render | `python3 scripts/2d-workflow.py ROOT --objects --input ROOT/job.json` |
| Saved editable scene | `python3 scripts/3d-stages.py --root ROOT --run sample objects --input job.json` |

Use the corresponding installed package. A flattened render has no editable scene hierarchy. If only a render is available, request the scene for a spatial change or confirm an image edit. For a missing host, stop before native writes and give the required Blender executable or matching Unity Editor version. A job description establishes no native result.

## Selection and permissions

Use project-relative files pinned by `path` and the SHA-256 of the file bytes in `sha256`. Supply `source`, `revision`, `frame`, `objects` and `edits` as one plan. Include `schema` equal to 1 on every scene request. Each occurrence needs a stable `id`, `size` and `anchor`. Supply `center` for bounds offset from the anchor. Select by id, unique label, point or a mark consisting of minimum coordinates followed by extents. Keep 2D coordinates in whole native pixels from the upper left, X right and Y down. Use world coordinates in scene units for 3D. Check Z up in Blender and Y up in Unity.

| Action | Required input and protection |
| --- | --- |
| `move` | Choose one absolute `target`, signed `offset` or `relative` offset in object extents. Preserve identity, scale and orientation. Check the vacated site. |
| `copy` | Choose a destination as for move. Retain the original and all existing consumers. Decide which resources the new instance may share. |
| `delete` | Omit destination. Review the exposed site and authorize each cleared dependency. |
| `replace` | Set `with` to an approved donor id. Keep the donor and destination anchor. Confirm compatible links and check changed extents. |
| `rearrange` | Give every participant a distinct `with` from the same complete permutation. Resolve shared effects and overlaps before committing any placement. |

Name protected fields in `lock`, surrounding permissions in `effects` and bounded areas in `regions`. Exact placement is the default. Separate any redraw, resampling, recovered hidden parts or new appearance into a separate approved scope. A consent string must correspond to an actual owner decision. Check permissions against the masks and host instructions independently.

## Artwork

1. Reopen a pinned composition with `step=layers` and `manifest`. Keep object layers, alpha, provenance, effect ownership, plate and depth order from creation. For absent layers, recover the original or use `extract` with a confirmed silhouette mask or shapes. Keep uncertain mixed edges and hidden material separate. Request missing pixels or reconstruction consent before filling gaps.
2. Use `repair` for old shadows, exposed background and new contacts. Pin old and new masks, a clean plate or authorized reconstruction and the permitted mask. Protect foreground occluders and review shared effects. Examine seams and residual silhouettes.
3. Use `edit` with the original plan in `intent`, complete back-to-front `order`, a pinned allow mask and either a verified composition or donors and a plate. Supply approved donor hashes for replacement. Split shared shadow layers from independently movable object layers. For flat exact edits use matching opaque donor samples. Protect the rest of the frame with the lock mask. Use `verify` to compare source, result, protected samples, occupancy and reviewed boundaries. Use `benchmark` for controlled comparisons. Inspect actual views at delivery size and at the edge before accepting.

## Editable scenes

1. Save an inventory export from the actual host. With `step=inventory`, inspect hierarchy, resources and all incoming references. Use the exact Blender name in the pinned file or saved Unity GlobalObjectId. Pin all dependencies. Stop for unresolved linked data, constraints, unsupported prefab overrides or unsaved changes.
2. For Blender use `step=blender` with the plan under `intent`, `space`, incoming consumers, remap and linked or independent ownership of mesh, material and animation. Review the job digest. In an isolated host use `blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P scripts/3d-provider-blender.py -- objects ROOT job.json DIGEST workshop-local/new.blend workshop-local/report.json`. Use the separate `motion` and `trajectory` checks for animated hierarchies. Inspect named left and right attachments, contacts, clips and evaluated frames.
3. For Unity use `step=unity` with `intent`, pinned version and packages, dependencies, approved incoming and resolve lists and a fresh destination below Assets. Copy `scripts/3d-unity-editor.cs` into an authorized isolated project's Editor folder. Call `SkillTreeSceneEdit.Apply(payload, digest)` from an Editor batch method with the returned strings unchanged. Use connected outer prefab roots for copies. Reopen the saved candidate, compare overrides and links, then verify Play Mode separately.
4. For simultaneous edits use `step=layout` with host, units_per_meter, destination and intent, then use that host's adapter. Inspect the complete final arrangement. Compare saved inventories via `properties`. Check visibility, shadows, reflections, navigation, support and clearance after simulation. Repeat stale lighting bakes. Use `study` to check evidence coverage. Record exact hosts, samples, failed attempts, recovery and untested device behavior.

## Review and recovery

Set `step=preview` on a request containing the intent, depth order, pinned output files, relevant links and uncertainties. Compare bounds and actual views. The 2D edit returns the review request in `preview`. For scenes attach the saved candidate, manifests and observations. Keep basenames distinct. Recheck all dependencies and repeat review on drift.

Cancel with `step=cancel` to leave the staged inputs alone. After scoped review, send the same request with `step=apply` and the digest in `reviewed`. The apply step creates a separate revision folder with a review record. Original project files remain authoritative. Use `step=rollback` on that request to archive the unchanged folder. Reopen the original scene or composition, verify links, compare views and retain evidence. If any pin changed, preserve both revisions and reconcile before retrying. Promotion and publication require separate authority.

## Local routing example

Save the Python block below outside the package as `example.py`. From the matching package run `python3 -B /path/to/example.py 2d` or substitute `3d`. Append an action to limit the run. The temporary example calls each public command's main function. The example edits a tiny image or stages a simulated scene plan. The example never launches a host or approves production artwork.

```python
import contextlib, hashlib, io, json, os, runpy, shutil, struct, sys, tempfile, zlib
from pathlib import Path

scene = sys.argv[1] == "3d"
actions = sys.argv[2:] or ["move", "copy", "delete", "replace", "rearrange"]

def pin(name, data):
    (root/name).write_bytes(data)
    return dict(path=name, sha256=hashlib.sha256(data).hexdigest())

def png(name, samples, gray=False):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag+data))
    width = len(samples) if gray else len(samples)//4
    head = struct.pack(">IIBBBBB", width, 1, 8, 0 if gray else 6, 0, 0, 0)
    return pin(name+".png", b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
               + chunk(b"IDAT", zlib.compress(bytes([0]+samples))) + chunk(b"IEND", b""))

entry = "scripts/3d-stages.py" if scene else "scripts/2d-workflow.py"
main = runpy.run_path(entry)["main"]

def call(request, error=None, ordinary=False):
    path = root/"job.json"
    if scene:
        request = dict(request, schema=1)
        args = [entry, "--root", root, "--run", "sample", "objects", "--input", path.name]
    else:
        args = [entry, root, "--input", path]
        if not ordinary:
            args.append("--objects")
    path.write_text(json.dumps(request))
    log = io.StringIO()
    original = sys.argv
    try:
        sys.argv = list(map(str, args))
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            status = main()
    finally:
        sys.argv = original
    if error:
        assert status == 2 and error in log.getvalue(), log.getvalue()
        return
    assert status == 0, log.getvalue()
    return json.loads(log.getvalue())

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    zeros = [0, 0] if scene else [0]
    rows = [dict(id=k, label="box", size=[1]*(1+len(zeros)), anchor=[x]+zeros)
            for k, x in [("a", 0), ("b", 2)]]
    missing = dict(path="absent", sha256="0"*64)
    if scene:
        source = pin("mock.blend", b"Routing fixture")
        if not shutil.which(os.getenv("OBJECT_HOST", "blender")):
            print("Missing editor. Supply the approved Blender executable before native work.")
    else:
        red, blue, white = [255,0,0,255], [0,0,255,255], [255]*4
        source = png("frame", red+white+blue)
        donors = [dict(id=row["id"], at=row["anchor"], anchor=[0,0], image=png(row["id"], samples))
                  for row, samples in zip(rows, [red, blue])]
        call(dict(step="layers", manifest=missing), "missing")
        print("Recover layers or confirm extraction and the clean plate.")
        for operation in ["create", "review"]:
            ordinary = dict(asset="box", target_use="sample", operation=operation, source_image="frame.png")
            assert call(ordinary, ordinary=True)["session"]["operation"] == operation
    for action in actions:
        edit = dict(action=action, select=dict(id="a"))
        edits = [edit]
        if action in ("move", "copy"):
            edit["target"] = [1]+zeros
        if action in ("replace", "rearrange"):
            edit["with"] = "b"
        if action == "rearrange":
            edits.append({"action":action, "select":{"id":"b"}, "with":"a"})
        intent = dict(source=source, frame="world" if scene else "pixels", revision="one",
                      objects=rows, edits=edits)
        call(dict(intent, source=missing), "missing")
        call(dict(intent, edits=[dict(edit, select=dict(label="box"))]), "ambiguous")
        assert call(intent)["edits"][0]["id"] == "a"
        if scene:
            if action == "rearrange":
                job = call(dict(step="layout", intent=intent, host="blender", units_per_meter=1,
                                destination="workshop-local/new.blend"))
                assert not job["ready"]
            else:
                job = call(dict(step="blender", intent=intent, space="world", remap={},
                                ownership=dict(mesh="linked", material="linked", animation="linked")))
                assert not job["promoted"]
            draft = dict(step="preview", intent=intent, order=["a","b"],
                         outputs=[pin("plan.json", json.dumps(job).encode())])
        else:
            draft = call(dict(step="edit", intent=intent, order=["a","b"], donors=donors,
                              plate=png("plate",white*3), allow=png("allow",[255]*3,True),
                              approved=[donors[1]["image"]["sha256"]]))["preview"]
        review = call(draft)
        assert not review["promoted"] and review["outputs"] == draft["outputs"]
        assert call(dict(draft, step="cancel"))["cancelled"]
        apply = dict(draft, step="apply", reviewed=review["digest"])
        call(dict(apply, order=["b","a"]), "review")
        assert not list(root.glob("revision-*"))
        folder = root/call(apply)["candidate"]
        assert json.loads((folder/"review.json").read_bytes()) == review
        assert call(dict(apply, step="rollback"))["restored"] == source and not folder.exists()
        assert hashlib.sha256((root/source["path"]).read_bytes()).hexdigest() == source["sha256"]
        print(action, "restored")
```

## Inspect lighting after a move

Send `step=lighting` through either objects command. For `original`, `reference` and `candidate`, supply the same `view` name and a pinned `image` with `path` and `sha256`. Use matched RGB plates at the same size, camera and exposure. Choose an independent corrected reference that includes planned changes such as a warmer key light. Set `light` to `single` only for one dominant source. On a baked scene, include `bake.scene` and `bake.lighting` with the current scene revision and the scene revision from the light bake.

Set `anchor` to the new contact point in pixels. Provide four `zones` as left, top, width and height in pixels. Mark visible ground under the previous shadow in `source`, the new footprint edge in `contact`, the shadow on the receiving surface in `cast` and a matched unshadowed surface in `neighbor`. Keep object faces out of all four regions.

Review the measured luma and warnings. Default cues include a 0.06 luma shift at contact or on the ground, 30 degrees of cast drift and changes in shadow spread or normalized edge contrast. Texture and shape can affect the softness estimates. Mixed light, stylized plates, color differences, transparency and weak casts need visual review. Rerender missing references before comparison. The report never edits the plates or grants approval.

## Inspect swept 3D motion

Use the 3D objects command with `step=sweep`, pinned `scene` and `capture` files, a nonnegative penetration `tolerance` in meters and an optional `support` list of allowed name pairs. The capture JSON repeats the exact scene pin and supplies the time `interval` in seconds, boolean `loop`, named `bodies` and ordered `samples`. For each body supply `shape=box` and three fixed world axis half extents in `half`. For each sample supply `time`, world `centers` by name and an `error` bound per participant in meters for the next segment. Include both endpoints and the closing segment for loops.

Use zero error only for linear translation. For a rotating limb, track a fixed box proxy at the tip and bound the arc deviation. Leave the bound absent for unknown deformation or mark `gap=true`. Inspect `gaps` even if another segment proves a hit. Subdivide uncertain intervals with fresh host observations. Reopen the repaired scene and recapture before checking again.

For linear motion the report gives contact entry, exit, duration and peak separation depth. Penetration above tolerance overrides support permission. For bounded curves each segment reports outer entry and exit, inner limits in `firstUpper` and `lastLower`, and an error radius for peak depth. Treat duration as an upper bound. The checks cover only the declared proxy geometry.

## Verify Unity playback

Save each candidate with the Unity scene adapter and reopen the saved file in an isolated matching Editor. Use Play Mode with identical starting conditions and simulation steps. Record the original, two or more candidate runs and the restored original. Keep the Editor logs private.

Call the 3D objects command with `step=physics`. Pin `source`, `candidate` and `capture`. Supply the edit `action`, Editor `version`, fixed `dt` in seconds, ordered `steps` after warmup and a distance `tolerance` in meters. Provide the original world root positions in `origins` by rig name. In `actors`, map each surviving name to the original rig in `from` and the planned world position in `root`. Supply expected consumer targets in `links` including an explicit string for a cleared link.

The JSON capture repeats the scene pins, action, version and time step. Include `playMode=true`, runs in `before`, `trials` and `restored`, and the reopened `scene` pin and ordered `frames` per run. Each frame has a `step`, observed `links`, `unrelated` neighbor positions and named `rigs`. For each rig record the world `root`, local `limb` and `attachment` positions, joint endpoint in `joint`, animation path in `target`, referenced limb in `link` and measured boolean support `contact`.

Choose at least three samples with visible limb motion, fixed roots and expected support. Review every issue by run, object, step and field. The report checks sampled values. Verify the capture method and contact events in the host before accepting playback.

## Reveal hidden detail in 2D

Use `step=reveal` with a single move `intent` and top left pixel anchors. Pin the full clean background `plate`, binary `foreground` with all opaque occluders, writable `allow` and optional `lock` masks. Supply the complete local alpha `silhouette` at subject size. Keep the foreground above the old and new positions.

Inspect the returned local maps for `observed`, `recovered`, `inferred` and `unresolved` samples. A source pixel behind an occluder needs recovery only when visible at the destination. For a retained `layer`, include the subject `id`, source `revision` and aligned local RGBA `image` pin. The visible composite must match. Mixed edges require the original layer.

Use the same fields under `reference` for an aligned donor or `inference` for a proposed fill. Request explicit approval for the reference or consent to infer only the exposed gaps. Bind `approval` or `consent` to the SHA-256 of the current request without either authorization field. Use compact sorted JSON with ASCII escapes. A digest identifies the request. Only an owner decision grants permission. Never submit unresolved pixels for application. Review the pinned maps and candidate together before using the existing apply, cancel or rollback command.

## Inspect fine edges and transmission in 2D

Use `step=matte` and `material` of `hair`, `fur`, `fabric` or `glass`. Pin an opaque RGBA `source`, a native grayscale alpha `mask` and a binary editable `scope`. Include the uncertain edge on both sides of the initial outline. Locked samples retain the initial extraction.

Prefer a retained straight RGBA `layer` with the matching clean `background`. Otherwise supply the clean background and a registered `pair` with another flattened `source` and contrasting clean `background`. The two observations must differ only in the background and use the same sample space. The solver estimates coverage from the color differences and removes background color. With a single plate, review the estimate and supply a grayscale `correction` to replace changed alpha samples. Rerun from the pinned source.

Inspect `cutout`, `mask`, `dark`, `light` and `uncertainty`. White uncertainty marks weak evidence such as low coverage, single plate estimates, mismatched composites or glass. A refracting surface needs a new render or separate review. An optional held out `truth` layer measures lost pixels, false opacity, mean alpha error and mean worst channel error on partial edges over black and white in byte units. Reject a contaminated or opaque extraction for exact use. No report grants artistic approval.

### Reopen retained studies

Use the shared objects operation with `step` set to `replay`. Select one parent directory
as the command root and one child `folder` as the relocated evidence directory. Supply the
`study` identifier and a `manifest` file pin relative to the parent. Keep the folder choice
outside the portable manifest. No previous session variables or automatic folder search apply.

The schema 1 manifest contains `study` and three nonempty lists of distinct file pins
(`path`, `sha256`) relative to the evidence directory. Pin original inputs in `samples`,
required host evidence in `native` and prior reports or outputs in `results`. For hidden
areas include the original visible layer, revealed pixels and coverage masks. For transparent
mattes include the supplied backgrounds, truth and uncertainty results. Reopen all verified
files before comparing measurements. A valid digest alone cannot establish visual quality.
