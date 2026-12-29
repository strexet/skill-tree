"""Project evaluated joint, socket and surface measurements in a pinned camera frame."""
from fractions import Fraction
import math
import struct


def vector(values, size):
    return isinstance(values, list) and len(values) == size and all(
        type(x) in (float, int) and abs(x) < 1e15 for x in values)


def transform(matrix, point):
    if not isinstance(matrix, list) or len(matrix) != 4 or not all(vector(row, 4) for row in matrix):
        raise ValueError("Provide four finite rows for each transform")
    return [math.fsum(x*y for x, y in zip(row, point)) for row in matrix]


def project(root, request, workshop, checks):
    """Use CPU clip space (NDC depth -1 to 1) and full-frame pixel edges from the top left."""
    require = workshop.require
    pin = request["capture"]
    require(checks.verified_pin(root, workshop, pin), "Stale evaluated capture")
    capture = workshop.read_record(workshop.rooted(root, pin["path"]), "evaluated capture")
    frame = capture["frame"]
    require(workshop.digest(frame) == workshop.digest(request["expected"]), "Mismatched frame identity")
    for field in ("scene", "render"):
        require(checks.verified_pin(root, workshop, frame[field]), f"Stale {field} revision")
    require(frame["host"] in ("blender", "unity") and type(frame["mirrored"]) is bool and
            all(isinstance(frame[k], str) and frame[k].strip() for k in ("clip", "target", "camera", "revision")),
            "Name the host, camera, clip, target and revision")
    try:
        require(Fraction(str(frame["time"])) >= 0, "Negative capture time")
    except ZeroDivisionError as error:
        raise ValueError("Invalid sample time") from error
    units = frame["units"]
    require(checks.number(units) and 0 < units < 1e9 and vector(frame["root"], 3), "Verify scene units and root")
    w, h = frame["frame"]
    x, y, cw, ch = frame["crop"]
    require(all(type(n) is int for n in (x, y, w, h, cw, ch)) and 0 <= x < x+cw <= w <= 100000
            and 0 <= y < y+ch <= h <= 100000, "Invalid full-frame crop")
    with workshop.rooted(root, frame["render"]["path"]).open("rb") as stream:
        header = stream.read(24)
    require(header[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" and header[16:] == struct.pack(">II", cw, ch),
            "Use the pinned cropped PNG render")
    rows = capture["points"]
    require(isinstance(rows, dict) and rows, "Supply evaluated landmarks")
    result, unresolved, bindings = {}, [], set()
    for key, row in rows.items():
        kind, binding = row["kind"], row["binding"]
        require(key.strip() and isinstance(binding, str) and binding.strip() and binding not in bindings
                and kind in ("joint", "attachment", "surface"), "Ambiguous landmark binding")
        bindings.add(binding)
        point = result[key] = dict(kind=kind, binding=binding)
        if row.get("evaluated") is not True:
            unresolved.append(key)
            continue
        require(vector(row["local"], 3) and type(row["visible"]) is bool, "Missing evaluated landmark or visibility")
        world = transform(row["world"], [*row["local"], 1])
        require(abs(world[3]-1) < 1e-8, "Supply an affine local-to-world matrix")
        coords = [(v-r)*units for v, r in zip(world, frame["root"])]
        if frame["host"] == "blender":
            coords[1], coords[2] = coords[2], coords[1]
        point.update(relative=coords, visible=False)
        a, b, z, depth = transform(frame["projection"], transform(frame["view"], world))
        if depth <= 1e-10 or abs(z) > depth:
            unresolved.append(key)
            continue
        px, py = (1+a/depth)*w/2-x, (1-b/depth)*h/2-y
        visible = row["visible"] and 0 <= px < cw and 0 <= py < ch
        point.update(pixel=[px, py], visible=visible)
        if not visible:
            unresolved.append(key)
    return dict(schema=1, frame=frame, capture=pin, points=result, unresolved=sorted(unresolved), native=False)


def blender_sample(context, frame, bindings):
    """Read the current evaluated dependency graph after rendering. Never change scene time."""
    graph = context.evaluated_depsgraph_get()
    scene = context.scene
    camera = scene.camera.evaluated_get(graph)
    settings = scene.render
    seconds = (scene.frame_current + scene.frame_subframe)*settings.fps_base/settings.fps
    if not math.isclose(float(Fraction(str(frame["time"]))), seconds, abs_tol=1e-6):
        raise ValueError("Capture the exact evaluated time")
    width, height = frame["frame"]
    if camera.name != frame["camera"] or camera.data.type not in ("PERSP", "ORTHO"):
        raise ValueError("Select the rendered perspective or orthographic camera")
    if [width, height] != [n*settings.resolution_percentage//100 for n in
                           (settings.resolution_x, settings.resolution_y)]:
        raise ValueError("Unexpected render dimensions")
    matrix = camera.calc_matrix_camera(graph, x=width, y=height,
                                       scale_x=settings.pixel_aspect_x, scale_y=settings.pixel_aspect_y)
    points = {}
    for key, binding in bindings.items():
        obj = binding["object"].evaluated_get(graph)
        kind = binding["kind"]
        name = obj.name
        if kind == "joint":
            local = obj.pose.bones[binding["bone"]].head
            name += "/" + binding["bone"]
        elif kind == "surface":
            index = binding["vertex"]
            if obj.type != "MESH" or not 0 <= index < len(obj.data.vertices):
                raise ValueError("Missing evaluated surface vertex")
            local = obj.data.vertices[index].co
            name += "/" + str(index)
        elif kind == "attachment":
            local = [0, 0, 0]
        else:
            raise ValueError("Unknown Blender landmark")
        points[key] = dict(kind=kind, binding=name, evaluated=True, visible=binding["visible"],
                           local=list(local), world=list(map(list, obj.matrix_world)))
    return dict(schema=1, points=points, frame=dict(frame, host="blender", units=scene.unit_settings.scale_length,
                view=list(map(list, camera.matrix_world.normalized().inverted())), projection=list(map(list, matrix))))


def compare(root, request, workshop, checks, load):
    """Join independently observed marker passes by stable identity, never screen order."""
    require = workshop.require
    images, tracks, sources = load("2d-images"), load("2d-tracks"), load("2d-sources")
    tolerance, samples = request["tolerance"], request["samples"]
    require(checks.number(tolerance) and tolerance >= 0 and isinstance(samples, list) and samples,
            "Declare a nonnegative pixel tolerance and paired samples")
    needed, seen, measurements, clean = set(), set(), [], set()
    for sample in samples:
        pin = sample["phase"]
        require(checks.verified_pin(root, workshop, pin) and pin["sha256"] != sample["capture"]["sha256"],
                "Provide independent phase evidence")
        phase = workshop.read_record(workshop.rooted(root, pin["path"]), "intended phase")
        report = project(root, sample, workshop, checks)
        frame, points = report["frame"], report["points"]
        scope = {k: frame[k] for k in ("target", "clip", "time", "camera", "crop")}
        require(phase.get("scope") == scope and phase.get("phase") and set(phase["colors"]) == points.keys(),
                "Wrong phase, view or anatomical identity")
        require(phase["controls"] and set(phase["controls"]) <= points.keys(), "Supply fixed camera markers")
        require(phase["reference"]["path"] != frame["render"]["path"], "Use a separate phase image")
        intended, measured = [], []
        for image in (phase["reference"], frame["render"]):
            require(checks.verified_pin(root, workshop, image), "Stale image observation")
            decoded = images.image(root, image, "marker pass", sources)[1]
            require(decoded["size"] == frame["crop"][2:], "Wrong marker crop")
            intended.append(tracks.marker_centers(decoded, phase["colors"]))
        reference, observed = intended
        group = (frame["host"], frame["target"], frame["clip"], frame["time"], phase["phase"],
                 frame["revision"], frame["scene"]["sha256"])
        for key, point in points.items():
            needed.add((*group, key))
            if not point.get("visible") or key not in reference or key not in observed:
                continue
            seen.add((*group, key))
            actual, target, projected = observed[key], reference[key], point["pixel"]
            error = math.dist(actual, projected)
            drift = math.dist(actual, target)
            crops = []
            for image, center in ((phase["reference"], target), (frame["render"], actual)):
                w, h = frame["crop"][2:]
                x, y = map(int, center)
                crops.append(dict(image=image, bounds=[max(0, x-12), max(0, y-12), min(w, x+13), min(h, y+13)]))
            measured.append(dict(id=key, kind=point["kind"], host=frame["host"], phase=pin, scope=scope,
                                 capture=sample["capture"], predicted=projected, observed=actual, intended=target,
                                 projection_error=error, intent_error=drift, crops=crops))
        bad_camera = any(row["id"] in phase["controls"] and max(row["projection_error"],
                         row["intent_error"]) > tolerance for row in measured)
        matched = (pin["sha256"], frame["revision"], workshop.digest([frame["projection"], frame["frame"]]))
        for row in measured:
            row["control"] = workshop.digest([matched, row["id"]])
            if max(row["projection_error"], row["intent_error"]) > tolerance:
                row["source"] = "camera" if bad_camera else "surface" if row["kind"] == "surface" else "rig"
            elif frame["host"] == "blender":
                clean.add(row["control"])
        measurements.extend(measured)
    findings = []
    for row in measurements:
        if "source" in row:
            if row["host"] == "unity" and row["control"] in clean:
                row["source"] = "runtime"
            findings.append(row)
    missing = sorted(needed - seen)
    if request.get("packet"):
        comparison_page(root, request["packet"], measurements, sources)
    return dict(status="failed" if findings else "needs-evidence" if missing else "checked", unresolved=missing,
                measurements=measurements, findings=findings, tolerance=tolerance, native=False)


def comparison_page(root, name, measurements, sources):
    """Render the registered reference and measured crop side by side."""
    import html
    import os
    from pathlib import Path
    from urllib.parse import quote
    import tempfile
    dest = sources.local_path(root, name, "comparison sheet")
    sources.require(dest.suffix == ".html", "Select an HTML comparison sheet")
    lines = ['<!doctype html><meta charset="utf-8"><title>Landmark review</title>',
             '<style>body{font:16px system-ui}span{display:inline-block;overflow:hidden;margin:6px;'
             'transform:scale(3);transform-origin:left top;margin-right:64px;margin-bottom:64px}</style>',
             '<h1>Reference and measured landmarks</h1>']
    for row in measurements:
        title = html.escape(" · ".join([row["host"], row["scope"]["camera"], str(row["scope"]["time"]), row["id"]]))
        lines.append(f'<h3>{title}</h3><div>Projection {row["projection_error"]:.3f} px · '
                     f'Phase {row["intent_error"]:.3f} px</div>')
        for crop in row["crops"]:
            x, y, end_x, end_y = crop["bounds"]
            uri = quote(os.path.relpath(root / crop["image"]["path"], dest.parent))
            lines.append(f'<span style="width:{end_x-x}px;height:{end_y-y}px"><img src="{uri}" '
                         f'style="margin-left:-{x}px;margin-top:-{y}px" alt="{title}"></span>')
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        path = Path(tmp)/"page"
        path.write_text("\n".join(lines), encoding="utf-8")
        sources.publish_file(dest, path)
