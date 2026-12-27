"""Exchange reviewed 2D reference panels with 3D callers."""
from math import isfinite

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
    require(set(meta) == FIELDS | ({"color"} if clay else set()),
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
    require(isinstance(request, dict) and set(request) == {"asset", "target_use", "panels"}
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
    return dict(kind="2d-reference-pack", schema=1, request=request, issues=issues,
                status="correction" if issues else "ready")


def consume(root, request, load):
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
