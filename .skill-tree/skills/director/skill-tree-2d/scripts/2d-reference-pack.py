"""Exchange reviewed 2D reference panels with 3D callers."""
from math import cos, dist, isfinite, radians, sin

SPATIAL = ("part", "instance", "shot", "style", "camera", "scale", "framing", "coordinates",
           "pose", "side", "attachments", "landmarks")
COLOR = ("id", "revision", "record_sha256", "image")
FIELDS = {*SPATIAL, *COLOR, "role", "protected", "changes", "comparison"}


def vector(point, dimension):
    return (isinstance(point, list) and len(point) == dimension
            and all(type(v) in (int, float) and isfinite(v) for v in point))


def validate(meta, sources):
    require, text = sources.require, sources.identifier
    clay = meta.get("role") == "clay"
    inventory = {"inventory_sha256"} if meta.get("part") == "sample" and "inventory_sha256" in meta else set()
    surface = {"markings"} if "markings" in meta else set()
    require(set(meta) == FIELDS | inventory | surface | ({"color"} if clay else set()),
            "Supply the exact panel scope and a color selector only for clay")
    require(meta["role"] in ("concept", "color", "clay", "detail", "motion")
            and meta["part"] in ("sample", "complete", "body", "terrain", "component", "assembly")
            and meta["style"] in ("stylized", "realistic"), "Identify role, subject and style")
    require(all(text(meta[k]) for k in ("instance", "shot", "camera", "coordinates", "pose", "side", "revision")),
            "Identify the instance, view, pose, anatomical side and revision")
    require(vector([meta["scale"]], 1) and meta["scale"] > 0 and vector(meta["framing"], 4)
            and all(v > 0 for v in meta["framing"][2:]), "Specify positive scale and framing")
    for field, dimension in (("attachments", 3), ("landmarks", 2)):
        points = meta[field]
        require(isinstance(points, dict) and (points or field == "attachments")
                and all(text(k) and vector(v, dimension) for k, v in points.items()),
                f"Supply named {field} in the declared coordinates")
    locks = meta["protected"]
    require(isinstance(locks, list) and locks and all(map(text, locks)) and len(set(locks)) == len(locks),
            "Name the distinct protected properties")
    require(meta["comparison"] == "matched", "Resolve the view comparison")
    changes = meta["changes"]
    require(isinstance(changes, dict) and all(text(k) and v == "applied" for k, v in changes.items()),
            "Apply outstanding corrections before approval")


def review_panel(root, request, row, tools, sources):
    review, images, findings = tools
    require = sources.require
    meta = row["panel"]
    validate(meta, sources)
    require(set(row) == {"panel", "approval", "visual"}, "Supply approval and visual evidence")
    asset, target = request["asset"], request["target_use"]
    opened = sources.reopen(root, dict(asset=asset, revision=meta["revision"]))
    record = opened["record"]
    require(opened["reproducible"] and opened["record_sha256"] == meta["record_sha256"]
            and record["status"] == "accepted" and record["target_use"] == target
            and record["image"] == meta["image"], "Restore the accepted indexed revision and source inputs")
    image = meta["image"]
    findings.pinned(root, image, "indexed panel", sources)
    facts, decoded = images.image(root, image, "indexed panel", sources)
    identity = dict(asset=asset, target_use=target, view=meta["shot"], revision=meta["revision"],
                    panel_sha256=sources.digest(sources.record_content(meta)), candidate_sha256=image["sha256"])
    properties = list(meta["protected"]) + ["fix-" + key for key in meta["changes"]]
    if meta["role"] == "clay":
        color = meta["color"]
        require(isinstance(color, dict) and set(color) == set(COLOR), "Pin the accepted color revision")
        source = dict(asset=asset, revision=color["revision"], sha256=color["record_sha256"])
        origins = [i for i in record["inputs"] if i["role"] == "color"]
        require(origins == [dict(role="color", file=color["image"], source_revision=source)],
                "Register the exact color source for the clay companion")
        properties.extend(["relief", "no-paint"])
        stride = images.PIXEL_CHANNELS[decoded["pixel_format"]]
        pixels = decoded["pixels"]
        if stride >= 3:
            require(all((stride == 4 and pixels[i+3] == 0) or pixels[i] == pixels[i+1] == pixels[i+2]
                        for i in range(0, len(pixels), stride)), "Remove visible color from neutral clay")
    visual = review.visual_verdict(root, row, identity, properties, images, findings, sources)
    require(visual["status"] == "passed", "Resolve visual checks: " + ", ".join(visual.get("failed", [])))
    sources.verified_whole_approval(root, record, row["approval"])
    owner = review.owner_decision(root, row, identity, findings, sources)
    require(owner["status"] == "whole-image", "Obtain whole-image approval for the exact view and panel")
    return facts["size"]


def produce(root, request, sources, load):
    require, text = sources.require, sources.identifier
    require(isinstance(request, dict) and {"asset", "target_use", "panels"} <= set(request) <= {"asset", "target_use", "panels", "location", "character"}
            and not {"location", "character"} <= request.keys()
            and text(request["asset"]) and text(request["target_use"])
            and isinstance(request["panels"], list) and request["panels"], "Select the exact asset, use and panels")
    tools = tuple(load(name) for name in ("2d-art-review", "2d-images", "2d-findings"))
    panels, sizes, issues = {}, {}, []
    for row in request["panels"]:
        meta = row.get("panel") if isinstance(row, dict) else None
        require(isinstance(meta, dict) and text(meta.get("id")) and meta["id"] not in panels,
                "Identify each panel exactly once")
        name = meta["id"]
        panels[name] = meta
        try:
            sizes[name] = review_panel(root, request, row, tools, sources)
        except (ValueError, KeyError, TypeError, OSError, OverflowError) as error:
            issues.append(dict(id=name, shot=meta.get("shot"), reason=str(error)))
    for name in sizes:
        meta = panels[name]
        if meta["role"] != "clay":
            continue
        pin = meta["color"]
        other = pin.get("id") if isinstance(pin, dict) else None
        if not (text(other) and other in sizes and panels[other]["role"] == "color"
                and pin == {k: panels[other][k] for k in COLOR}
                and meta["image"]["sha256"] != pin["image"]["sha256"] and sizes[name] == sizes[other]
                and all(meta[k] == panels[other][k] for k in SPATIAL)):
            issues.append(dict(id=name, shot=meta["shot"], reason="Match the exact accepted color view and pose"))
    result = {}
    if "character" in request:
        try:
            result["character"] = character(request["character"], panels, sources)
        except (ValueError, KeyError, TypeError, OverflowError) as error:
            issues.append(dict(id="character", shot="fit", reason=str(error)))
    elif "location" in request or any("inventory_sha256" in panel for panel in panels.values()):
        try:
            result["layout"] = location(request.get("location"), panels, sources)
        except (ValueError, KeyError, TypeError, OverflowError) as error:
            issues.append(dict(id="location", shot="layout", reason=str(error)))
    return dict(kind="2d-reference-pack", schema=1, request=request, issues=issues, **(result if not issues else {}),
                status="correction" if issues else "ready")


def consume(root, request, load):
    root = root.resolve(strict=True)
    sources = load("2d-sources")
    require = sources.require
    require(set(request) == {"schema", "asset", "target_use", "packet", "selectors"}
            and type(request["schema"]) is int and request["schema"] == 1, "Select a schema 1 reference packet")
    saved = load("2d-findings").json_record(root, request["packet"], "reference packet", sources)
    original = saved.get("request")
    require(isinstance(original, dict) and all(request[k] == original.get(k) for k in ("asset", "target_use")),
            "Wrong asset or target use")
    current = produce(root, original, sources, load)
    require(not current["issues"], f"Correct the affected views: {current['issues']}")
    require(current == saved and request["selectors"] == [r["panel"]["id"] for r in original["panels"]],
            "Reopen the unchanged response and ordered selectors")
    return current


PLANES = {"top": (0, 2), "front": (0, 1), "side": (2, 1)}


def location(plan, panels, sources):
    """Compare annotated orthographic projections in one Y-up metric frame."""
    require, text = sources.require, sources.identifier
    require(isinstance(plan, dict) and set(plan) == {"origin", "coordinates", "scale", "human_m",
                                                     "assets", "placements", "groups"}, "Supply the location inventory")
    samples = [v for v in panels.values() if v["part"] == "sample" and v["role"] == "concept"]
    require(len(samples) == 1 and samples[0].get("inventory_sha256") == sources.digest(sources.record_content(plan)),
            "Restore the inventory bound to the approved concept")
    scale, origin = plan["scale"], plan["origin"]
    require(vector(origin, 3) and plan["coordinates"] == "xyz-up-y"
            and vector([scale, plan["human_m"]], 2) and min(scale, plan["human_m"]) > 0,
            "Specify metric origin, Y-up axes, human height and pixels per metre")
    assets, placements = plan["assets"], plan["placements"]
    require(isinstance(assets, dict) and all(text(k) and k != "scene" for k in assets)
            and isinstance(placements, list) and placements, "List model IDs and scene placements")
    terrain = [name for name, spec in assets.items() if isinstance(spec, dict) and spec.get("kind") == "terrain"]
    require(len(terrain) == 1, "Identify one bare terrain")
    ground = terrain[0]
    sheets = {key: {} for key in ["scene", *assets]}
    for panel in panels.values():
        if panel["role"] != "color":
            continue
        key, shot = panel["instance"], panel["shot"]
        part = "complete" if key == "scene" else "terrain" if key == ground else "component"
        require(key in sheets and panel["part"] == part and shot not in sheets[key]
                and panel["scale"] == scale and panel["coordinates"] == plan["coordinates"]
                and panel["camera"] == shot and panel["pose"] == "neutral"
                and panel["style"] == samples[0]["style"], f"Check identity, frame and scale for {key}/{shot}")
        sheets[key][shot] = panel
    for key, views in sheets.items():
        require(PLANES.keys() <= views.keys(), f"Missing plan or elevations for {key}")
        for shot in PLANES:
            require("origin" in views[shot]["landmarks"], f"Missing origin for {key}/{shot}")

    def check_point(key, label, expected):
        for shot, axes in PLANES.items():
            marks = sheets[key][shot]["landmarks"]
            require(label in marks and all(abs((marks[label][i] - marks["origin"][i])/scale - expected[axis])
                                           <= 1e-6 for i, axis in enumerate(axes)),
                    f"Check {label} on {key}/{shot}")

    models = {}
    for key, spec in assets.items():
        require(isinstance(spec, dict) and set(spec) == {"kind", "size", "observed", "hidden", "anchor"}
                and spec["kind"] in ("terrain", "building", "vegetation", "prop", "other")
                and vector(spec["size"], 3) and min(spec["size"]) > 0 and vector(spec["anchor"], 3),
                f"Check dimensions, category and mount for {key}")
        observed, hidden = spec["observed"], spec["hidden"]
        require(isinstance(observed, list) and len(observed) == len(sheets[key])
                and set(observed) == sheets[key].keys() and isinstance(hidden, dict)
                and all(text(k) and text(v) and k not in observed for k, v in hidden.items()),
                f"Separate observed views and hidden assumptions for {key}")
        check_point(key, "span", spec["size"])
        require(all(v["attachments"].get("mount") == spec["anchor"] for v in sheets[key].values()),
                f"Resolve the local mount for {key}")
        models[key] = dict(spec, views={k: v["id"] for k, v in sheets[key].items()},
                           height_in_humans=spec["size"][1]/plan["human_m"])

    instances, used = {}, set()
    for row in placements:
        require(isinstance(row, dict) and set(row) == {"id", "asset", "purpose", "yaw", "position"}
                and text(row["id"]) and row["id"] not in {"span", "origin"} and not row["id"].startswith("yaw-")
                and row["id"] not in instances and text(row["purpose"])
                and row["asset"] in models and row["asset"] != ground
                and vector(row["position"], 3) and vector([row["yaw"]], 1), "Invalid or duplicate placement")
        name, key = row["id"], row["asset"]
        offset = [v-o for v, o in zip(row["position"], origin)]
        for surface in ("scene", ground):
            check_point(surface, name, offset)
        marks = sheets["scene"]["top"]["landmarks"]
        angle = radians(row["yaw"])
        direction = [v + scale*d for v, d in zip(marks[name], (sin(angle), cos(angle)))]
        require("yaw-" + name in marks and dist(direction, marks["yaw-" + name]) <= scale*1e-6,
                f"Check orientation for {name} on scene/top")
        require(all(dist(row["position"], other["position"]) > 1e-6 for other in instances.values()),
                f"Resolve coincident support points for {name}")
        instances[name] = row
        used.add(key)
    require(used == assets.keys() - {ground}, "Resolve unused model sheets")
    for key in ("scene", ground):
        for shot in PLANES:
            extra = {"origin", "span"} if key == ground else {"origin"}
            if key == "scene" and shot == "top":
                extra.update("yaw-" + name for name in instances)
            require(set(sheets[key][shot]["landmarks"]) == instances.keys() | extra,
                    f"Unmatched placement on {key}/{shot}")
    require(isinstance(plan["groups"], list), "List repeated runs and spacings")
    covered = set()
    for group in plan["groups"]:
        require(isinstance(group, dict) and set(group) == {"ids", "distances"}, "Specify a repeated run")
        ids, steps = group["ids"], group["distances"]
        require(isinstance(ids, list) and len(ids) >= 2 and len(set(ids)) == len(ids)
                and set(ids) <= instances.keys() and not covered.intersection(ids)
                and len({instances[i]["asset"] for i in ids}) == 1
                and vector(steps, len(ids)-1) and min(steps) > 0, "Invalid repeat sequence")
        for a, b, step in zip(ids, ids[1:], steps):
            require(abs(dist(instances[a]["position"], instances[b]["position"])-step) <= 1e-6,
                    f"Check the interval from {a} to {b}")
        covered.update(ids)
    for name, row in instances.items():
        if sum(other["asset"] == row["asset"] for other in placements) > 1:
            require(name in covered, f"Missing spacing rule for {name}")
    return dict(models=models, instances=list(instances.values()), origin=origin, coordinates=plan["coordinates"])


def neutral(plan, require):
    points, pose = plan["points"], plan["pose"]
    require(isinstance(points, dict) and "head" in points and all(vector(p, 3) for p in points.values())
            and points["head"][0] == 0 and points["head"][1] > 0, "Identify the neutral body center")
    animal = plan["species"] == "quadruped"
    require((animal and pose == "square") or (plan["species"] == "humanoid" and pose == "t-pose"),
            "Choose a square quadruped or humanoid T pose")
    for pair in (("fore", "hind") if animal else ("foot", "shoulder", "hand")):
        left, right = points.get("left-"+pair), points.get("right-"+pair)
        require(left and right and right[0] > 0 and left == [-right[0], *right[1:]],
                f"Restore mirrored {pair} landmarks")
        if pair in ("fore", "hind", "foot"):
            require(left[1] == 0, f"Plant both {pair} contacts on the floor")
    if animal:
        require(points["left-fore"][2] > points["left-hind"][2], "Separate fore and hind supports")
    else:
        shoulder, hand = points["right-shoulder"], points["right-hand"]
        require(hand[1:] == shoulder[1:] and hand[0] > shoulder[0] and 0 < shoulder[1] < points["head"][1],
                "Keep both arms extended horizontally")


def character(plan, panels, sources):
    require, text = sources.require, sources.identifier
    require(isinstance(plan, dict) and set(plan) == {"species", "pose", "scale", "points", "parts", "hidden",
                                                     "markings"}, "Select the character inventory")
    samples = [v for v in panels.values() if v["part"] == "sample" and v["role"] == "concept"]
    require(len(samples) == 1 and samples[0].get("inventory_sha256") == sources.digest(sources.record_content(plan)),
            "Restore the inventory bound to the approved character")
    neutral(plan, require)
    parts, scale = plan["parts"], plan["scale"]
    require(isinstance(parts, dict) and vector([scale], 1) and scale > 0 and not parts.keys() &
            (plan["points"].keys() | {"body", "outfit", "origin"}), "Identify each equipment sheet separately")
    for field in ("hidden", "markings"):
        require(isinstance(plan[field], dict) and all(text(k) and text(v) for k, v in plan[field].items()),
                f"Describe {field} explicitly")
    anchors, layers = {}, set()
    for name, part in parts.items():
        require(text(name) and isinstance(part, dict)
                and set(part) == {"kind", "anchor", "side", "layer", "parent", "covers", "extra"}
                and part["kind"] in ("garment", "accessory", "tool") and vector(part["anchor"], 3)
                and part["side"] in ("left", "right", "center", "both"), f"Select the side and mount of {name}")
        x = part["anchor"][0]
        require(part["side"] == "both" or part["side"] == ("left" if x < 0 else "right" if x > 0 else "center"),
                f"Swapped attachment side on {name}")
        parent, layer = part["parent"], part["layer"]
        require(type(layer) is int and layer > 0 and (parent == "body" or
                (parent in parts and isinstance(parts[parent], dict) and type(parts[parent].get("layer")) is int
                 and parts[parent]["layer"] < layer)), f"Check parent and layer of {name}")
        require(isinstance(part["covers"], list) and all(region in plan["hidden"] for region in part["covers"]),
                f"Record hidden body assumptions for {name}")
        require(isinstance(part["extra"], list) and set(part["extra"]) <= {"rear", "mount", "inner"},
                f"Specify additional fit views for {name}")
        anchors[name] = part["anchor"]
        layers.add(layer)
    require(layers == set(range(1, len(layers)+1)), "Restore missing outfit layers")
    sheets = {key: {} for key in ["body", *parts, "outfit"]}
    for panel in panels.values():
        if panel["role"] == "detail" and panel["part"] == "complete":
            continue
        if panel["role"] not in ("color", "detail") or panel["part"] == "sample":
            continue
        name, shot = panel["instance"], panel["shot"]
        part = parts.get(name)
        expected = "component" if part else "body" if name == "body" else "assembly"
        label = f"{name}/{shot}"
        require(name in sheets and shot not in sheets[name] and panel["part"] == expected
                and panel["coordinates"] == "xyz-up-y" and panel["camera"] == shot and panel["scale"] == scale
                and panel["style"] == samples[0]["style"] and panel["pose"] == plan["pose"]
                and (panel["role"] == "color" or (name == "outfit" and shot not in PLANES)),
                f"Use a color sheet for each modeling view of {label}")
        require(panel["side"] == (part["side"] if part else "both") and
                panel.get("markings") == ({} if part else plan["markings"]), f"Check side and markings for {label}")
        expected_anchors = {name: anchors[name]} if part else anchors
        require(panel["attachments"] == expected_anchors, f"Resolve mount for {label}")
        if shot in PLANES:
            marks = panel["landmarks"]
            require("origin" in marks, f"Add the origin to {label}")
            for key, point in (expected_anchors if part else plan["points"] | anchors).items():
                require(key in marks and all(abs((marks[key][i]-marks["origin"][i])/scale - point[axis]) <= 1e-6
                                             for i, axis in enumerate(PLANES[shot])),
                        f"Align {key} on {label}")
        sheets[name][shot] = panel["id"]
    for name, views in sheets.items():
        missing = (PLANES.keys() | set(parts.get(name, {}).get("extra", []))) - views.keys()
        require(not missing, f"Restore {name} views {sorted(missing)}")
    return dict(plan, body=sheets["body"], assembly=sheets["outfit"],
                parts={name: dict(spec, views=sheets[name]) for name, spec in parts.items()})


def compare(root, request, load):
    root = root.resolve(strict=True)
    sources = load("2d-sources")
    sources.require(set(request) == {"schema", "selection", "baseline", "approval", "reports"}
                    and type(request["schema"]) is int and request["schema"] == 1
                    and isinstance(request["selection"], dict), "Select one exact comparison")
    return evaluate(root, request, consume(root, request["selection"], load), load)


def evaluate(root, request, packet, load):
    """Compare visual measurements only after reopening the exact reviewed inventory."""
    sources, review, findings = (load(k) for k in ("2d-sources", "2d-art-review", "2d-findings"))
    require, text = sources.require, sources.identifier

    def fingerprint(record):
        return sources.digest(sources.record_content(record))

    def read(pin, label):
        return review.visual_record(root, pin, label, findings, sources)

    original = packet["request"]
    require(("character" in original) != ("location" in original), "Select a verified inventory")
    kind = "character" if "character" in original else "location"
    baseline = read(request["baseline"], "approved comparison targets")
    rows = {r["panel"]["id"]: r for r in original["panels"]}
    samples = [k for k, row in rows.items() if row["panel"]["part"] == "sample" and row["panel"]["role"] == "concept"]
    require(len(samples) == 1, "Select a single artistic sample")
    sample = rows.pop(samples[0])
    art = sample["panel"]
    require(set(baseline) == {"sample", "kind", "design", "series", "expected", "silhouette"}
            and baseline["kind"] == kind and baseline["sample"] == fingerprint(sample)
            and baseline["series"] in ("consistent", "unresolved") and isinstance(baseline["expected"], dict)
            and text(baseline["design"]) and baseline["design"] in rows
            and isinstance(baseline["silhouette"], list) and len(baseline["silhouette"]) >= 3
            and vector(baseline["silhouette"], len(baseline["silhouette"])), "Recheck the original sample and targets")
    identity = dict(asset=original["asset"], target_use=original["target_use"], revision=art["revision"],
                    candidate_sha256=art["image"]["sha256"], baseline_sha256=request["baseline"]["sha256"])
    require(review.owner_decision(root, request, identity, findings, sources)["status"] == "whole-image",
            "Bind the approved targets and explicit differences to the original sample")
    reports = request["reports"]
    require(isinstance(reports, dict), "Pin the observations by panel ID")
    issues, accepted = [], {}
    for key in sorted((baseline["expected"].keys() | reports.keys()) - rows.keys()):
        issues.append(dict(id=key, shot="missing", reason="Restore the expected view or correct the selection"))
    for name, row in rows.items():
        meta = row["panel"]
        try:
            target = baseline["expected"].get(name)
            require(isinstance(target, dict) and set(target) == {"values", "permitted"} and name in reports,
                    "Supply the approved target and a separate observation")
            differences = {k for k in ("pose", "camera", "framing", "scale", "style") if meta[k] != art[k]}
            permitted = target["permitted"]
            require(isinstance(permitted, dict) and set(permitted) == differences
                    and all(isinstance(v, dict) and set(v) == {"value", "reason"}
                            and v["value"] == meta[k] and text(v["reason"]) for k, v in permitted.items()),
                    "Resolve presentation differences")
            values = target["values"]
            require(isinstance(values, dict) and set(values) == {"identity", "dimensions", "landmarks", "fit", "fixes"}
                    and text(values["identity"]) and isinstance(values["dimensions"], dict) and values["dimensions"]
                    and all(text(k) and vector([v], 1) and v > 0 for k, v in values["dimensions"].items())
                    and isinstance(values["landmarks"], dict) and values["landmarks"]
                    and all(text(k) and vector(v, 2) for k, v in values["landmarks"].items())
                    and isinstance(values["fit"], dict) and values["fit"] and isinstance(values["fixes"], dict)
                    and meta["changes"].keys() <= values["fixes"].keys()
                    and all(text(k) and text(v) for k, v in values["fixes"].items()),
                    "Record identity, intrinsic dimensions, landmarks, fit and prior fixes")
            record = read(reports[name], "panel comparison")
            require(record.get("id") == name and record.get("panel") == fingerprint(row)
                    and record.get("baseline") == request["baseline"] and text(record.get("observation"))
                    and isinstance(record.get("values"), dict), "Refresh the exact panel observation")
            for key, value in values.items():
                require(key in record["values"] and fingerprint(record["values"][key]) == fingerprint(value),
                        "Correct " + key)
            if name == baseline["design"]:
                require(meta["part"] in ("assembly", "complete") and meta["role"] in ("color", "detail")
                        and meta["instance"] == ("outfit" if kind == "character" else "scene")
                        and not differences - {"style"} and
                        (baseline["series"] == "consistent" or meta["role"] == "detail"),
                        "Provide a supplemental design view with matching pose, scale, camera and framing")
                require(record.get("silhouette") == baseline["silhouette"], "Correct the matched silhouette")
            accepted[name] = reports[name]
        except (ValueError, KeyError, TypeError, OSError, OverflowError) as error:
            issues.append(dict(id=name, component=meta["instance"], shot=meta["shot"], reason=str(error)))
    return dict(schema=1, kind="reference-comparison", request=request, accepted=accepted,
                issues=issues, status="correction" if issues else "matched")


def route_views(root, request, load):
    """Prepare deterministic 2D sessions. Only the normal 2D provider can claim work."""
    root = root.resolve(strict=True)
    sources = load("2d-sources")
    require, text = sources.require, sources.identifier
    require(set(request) == {"schema", "asset", "target_use", "style", "views"}
            and type(request["schema"]) is int and request["schema"] == 1
            and text(request["asset"]) and text(request["target_use"])
            and isinstance(request["style"], dict) and request["style"].get("mode") in ("stylized", "realistic")
            and isinstance(request["views"], dict) and request["views"], "Select the reference views and style")
    jobs = {}
    workflow = None
    for shot, view in request["views"].items():
        try:
            require(text(shot) and isinstance(view, dict) and text(view.get("state"))
                    and view.get("role") in ("color", "clay", "motion", "concept", "detail"),
                    "Select the view role and state")
            scope = {k: request[k] for k in ("asset", "target_use", "style")} | dict(shot=shot, view=view)
            key = sources.digest(sources.record_content(scope))
            if "reuse" in view:
                require(set(view) == {"role", "state", "reuse", "panel"}
                        and isinstance(view["reuse"], dict), "Select the exact reusable panel")
                saved = consume(root, view["reuse"], load)["request"]
                panel = next((r["panel"] for r in saved["panels"] if r["panel"]["id"] == view["panel"]), None)
                require(all(request[k] == saved[k] for k in ("asset", "target_use"))
                        and panel and panel["shot"] == shot and panel["pose"] == view["state"]
                        and panel["style"] == request["style"]["mode"] and panel["role"] == view["role"],
                        "Match the accepted panel to the requested view")
                jobs[shot] = dict(id=key, status="reuse", image=panel["image"], scope=scope)
                continue
            require(set(view) <= {"role", "state", "source", "issue", "inspect", "previous"}
                    and type(view.get("inspect", False)) is bool and not (view.get("inspect") and "issue" in view)
                    and ("issue" not in view or text(view["issue"])), "Specify one production intent")
            source = view.get("source")
            if source is not None:
                load("2d-findings").pinned(root, source, "production source", sources)
            if workflow is None:
                try:
                    workflow = load("2d-workflow")
                except (ImportError, OSError) as error:
                    raise ValueError("Restore the shared 2D production capability") from error
            if view.get("inspect"):
                operation = "review"
            elif "issue" in view or view["role"] == "clay":
                operation = "edit"
            elif source and request["style"]["mode"] == "stylized":
                operation = "stylize"
            else:
                operation = "create"
            intent = dict(operation=operation, asset=request["asset"], target_use=request["target_use"])
            intent[workflow.STAGE_INPUTS[operation]] = sources.record_content(scope).decode()
            if source:
                intent["source_image"] = source["path"]
            session = workflow.route(root, intent, operation)
            require(session["source_sha256"] == (source and source["sha256"]), "Source bytes changed during routing")
            jobs[shot] = dict(id=key, status="prepared", scope=scope, session=session, source=source,
                              previous=view.get("previous"))
        except (ValueError, KeyError, TypeError, OSError) as error:
            raise ValueError(f"{shot}: {error}") from error
    return jobs


def model_inputs(root, request, load, approved):
    """Freeze local evidence separately from per-model geometry handoffs."""
    sources = load("2d-sources")
    require = sources.require
    packet = consume(root, request["selection"], load)
    require(evaluate(root, request, packet, load)["status"] == "matched", "Correct the component comparison")
    sheets = {}
    evidence = {}

    def retain(pin):
        path = pin["path"]
        require(evidence.setdefault(path, pin["sha256"]) == pin["sha256"], "Conflicting review pins")

    retain(request["selection"]["packet"])
    for pin in (request["baseline"], request["approval"], *request["reports"].values()):
        retain(pin)
    records = packet["request"]
    for row in records["panels"]:
        panel = row["panel"]
        phase = "clay" if panel["role"] == "clay" else "references"
        require(panel["image"] in approved[phase].values(), f"Bind {panel['id']} to the approved {phase} stage")
        for pin in (row["visual"], row["approval"], panel["image"]):
            retain(pin)
        verdict = load("2d-findings").json_record(root, row["visual"], "visual", sources)
        for pin in verdict["evidence"]:
            retain(pin)

        def revision(asset, name, sha):
            path = sources.revision_file(root, asset, name)
            retain(dict(path=path.relative_to(root).as_posix(), sha256=sha))

        revision(records["asset"], panel["revision"], panel["record_sha256"])
        record, _ = sources.read_revision(root, records["asset"], panel["revision"])
        if record["parent"]:
            parent = record["parent"]
            revision(parent["asset"], parent["revision"], parent["sha256"])
        for item in record["inputs"]:
            for key in ("file", "mask"):
                if key in item:
                    retain(item[key])
            if "source_revision" in item:
                ref = item["source_revision"]
                revision(ref["asset"], ref["revision"], ref["sha256"])
                origin, _ = sources.read_revision(root, ref["asset"], ref["revision"])
                retain(origin["image"])
        if phase == "clay" and panel["part"] in ("body", "terrain", "component"):
            views = sheets.setdefault(panel["instance"], {})
            require(panel["shot"] not in views, f"Ambiguous clay for {panel['id']}")
            views[panel["shot"]] = panel

    if "layout" in packet:
        inventory = packet["layout"]["models"]
    else:
        body = packet["character"]
        inventory = dict(body["parts"], body={"views": body["body"], "points": body["points"],
                                              "hidden": body["hidden"], "pose": body["pose"]})
    require(sheets.keys() == inventory.keys(), "Match clay to each unique model")
    models = {}
    for key, spec in inventory.items():
        views = sheets[key]
        require(views.keys() == spec["views"].keys() and all(views[shot]["color"]["id"] == panel
                for shot, panel in spec["views"].items()), f"Resolve missing or mismatched clay for {key}")
        models[key] = dict(component=key, clay={shot: v["image"] for shot, v in views.items()},
                           measurements={k: v for k, v in spec.items() if k != "views"})
    kind = "location" if "layout" in packet else "character"
    baseline = load("2d-findings").json_record(root, request["baseline"], "assembly targets", sources)
    spec = assembly_spec(packet, inventory, baseline, sources)
    return models, [dict(path=p, sha256=h) for p, h in sorted(evidence.items())], kind, spec


def fit_targets(character):
    """Match the three calibrated references used for each neutral fit measurement."""
    return {name: {shot: dict(body=character["body"][shot], separate=part["views"][shot],
                              assembly=character["assembly"][shot], scale=character["scale"],
                              anchor=part["anchor"], parent=part["parent"], pose=character["pose"])
                   for shot in PLANES}
            for name, part in character["parts"].items()
            if part["kind"] in ("accessory", "tool") or "mount" in part["extra"]}


def assembly_spec(packet, inventory, baseline, sources):
    """Keep approved assembly annotations out of geometry producer requests."""
    objects, sizes = {}, {}
    if "layout" in packet:
        layout = packet["layout"]
        for key, model in inventory.items():
            sizes[key] = model["size"]
            if model["kind"] == "terrain":
                objects[key] = dict(component=key, position=layout["origin"], yaw=0, layer=0, parent=None)
        for instance in layout["instances"]:
            key = instance["id"]
            sources.require(key not in objects, "Separate terrain and placement IDs")
            objects[key] = dict(component=instance["asset"], position=instance["position"],
                                yaw=instance["yaw"], layer=0, parent=None)
        role, name = "complete", "scene"
    else:
        for key, part in inventory.items():
            dims = baseline["expected"][part["views"]["front"]]["values"]["dimensions"]
            sources.require({"width", "height", "depth"} <= dims.keys(), f"Review all dimensions for {key}")
            sizes[key] = [dims[k] for k in ("width", "height", "depth")]
            objects[key] = dict(component=key, position=part.get("anchor", [0, 0, 0]), yaw=0,
                                layer=part.get("layer", 0), parent=part.get("parent"))
        role, name = "assembly", "outfit"
    views = {v["shot"]: dict(reference=v["image"], landmarks=v["landmarks"], camera=v["camera"],
                             framing=v["framing"], scale=v["scale"])
             for row in packet["request"]["panels"] if (v := row["panel"])["role"] == "color"
             and v["instance"] == name and v["part"] == role and v["shot"] in PLANES}
    sources.require(views.keys() == PLANES.keys(), "Match all neutral assembly views")
    spec = dict(objects=objects, views=views, sizes=sizes)
    if "character" in packet and (targets := fit_targets(packet["character"])):
        spec["neutral-fit"] = targets
    return spec
