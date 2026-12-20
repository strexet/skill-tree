"""Turn localized visual observations into an ordered, evidence-bound subject profile."""

MODES = {"loose": 4, "recognizable": 3, "close": 2, "faithful": 1}


def inspect_view(view, pin, size, sources):
    require = sources.require
    require(isinstance(view, dict) and set(view) == {"image_sha256", "view", "orientation", "observations"}
            and view["image_sha256"] == pin["sha256"] and sources.identifier(view["view"])
            and view["orientation"] in ("normal", "mirrored", "unknown")
            and isinstance(view["observations"], list) and view["observations"],
            "Describe each subject view in reference order with the current image digest")
    seen = set()
    for row in view["observations"]:
        fields = {"trait", "value", "region", "side", "visibility", "confidence", "importance", "kind", "adaptation"}
        require(isinstance(row, dict) and set(row) == fields
                and all(sources.identifier(row[k]) for k in ("trait", "value", "adaptation"))
                and row["trait"] not in seen and row["trait"] == row["trait"].strip()
                and row["kind"] in ("identity", "expression", "lighting", "pose", "temporary")
                and row["side"] in ("left", "right", "unknown", "none")
                and row["visibility"] in ("visible", "partial", "occluded", "uncertain")
                and row["confidence"] in ("high", "medium", "low")
                and type(row["importance"]) is int and 1 <= row["importance"] <= 4,
                "Record one ranked observation per named feature and view")
        seen.add(row["trait"])
        box = row["region"]
        require(isinstance(box, list) and len(box) == 4 and all(type(n) is int for n in box)
                and all(0 <= start < start + span <= limit for start, span, limit in zip(box[:2], box[2:], size)),
                "Observation region must fit the native subject image")
        yield row | {"view": view["view"], "orientation": view["orientation"], "image_sha256": pin["sha256"]}


def resolve(name, observations, mode, cue, canon):
    # A reliable view may resolve a hidden detail in another view. Retain both.
    visible = [r for r in observations if r["visibility"] == "visible" and r["confidence"] != "low"
               and r["side"] != "unknown" and (r["orientation"] == "normal" or r["side"] == "none")]
    values = {(r["value"], r["side"], r["kind"], r["adaptation"]) for r in visible}
    rank = max(r["importance"] for r in observations)
    result = dict(trait=name, importance=4 if cue else rank, required=False, observations=observations)
    if cue:
        result["owner_cue"] = cue
    if canon and canon["status"] == "unknown" and canon["evidence"]:
        return result | dict(status="canon-conflict")
    if len(values) != 1:
        return result | dict(status="conflict" if values else "unverified")
    value, side, kind, adaptation = values.pop()
    if canon and (canon["status"] == "conflict" or
                  (canon["status"] == "resolved" and canon["value"] != value)):
        return result | dict(status="canon-conflict")
    if cue and cue != value:
        return result | dict(status="cue-conflict")
    permanent = kind == "identity" or bool(cue)
    return result | dict(status="resolved" if permanent else "transient", value=value, side=side,
                         kind=kind, adaptation=adaptation,
                         required=permanent and result["importance"] >= MODES[mode])


def build(root, spec, references, canon, images, sources):
    subjects = [{k: ref[k] for k in ("path", "sha256")} for ref in references if ref["role"] == "subject"]
    if not subjects:
        sources.require(spec is None, "Likeness requires at least one subject image")
        return None
    if spec is None:
        spec = {}
    sources.require(isinstance(spec, dict) and spec.keys() <= {"mode", "views", "owner_cues"},
                    "Provide likeness mode, subject views and explicit owner cues")
    mode = spec.get("mode", "recognizable")
    views = spec.get("views", [])
    cues = spec.get("owner_cues", {})
    sources.require(isinstance(mode, str) and mode in MODES and isinstance(views, list)
                    and (not views or len(views) == len(subjects)) and isinstance(cues, dict)
                    and all(sources.identifier(k) and sources.identifier(v) for k, v in cues.items()),
                    "Provide a supported likeness mode and one inspection per subject image")
    grouped = {}
    evidence = []
    for index, pin in enumerate(subjects):
        facts, _ = images.image(root, pin, "subject reference", sources)
        evidence.append(dict(pin, size=facts["size"]))
        if views:
            for row in inspect_view(views[index], pin, facts["size"], sources):
                grouped.setdefault(row["trait"], []).append(row)
    approved = {r["property"]: r for r in canon}
    traits = [resolve(k, rows, mode, cues.get(k), approved.get(k)) for k, rows in grouped.items()]
    traits.sort(key=lambda t: (-t["importance"], t["trait"]))
    questions = []
    if not views:
        questions.append("Inspect the subject images and record visible traits with localized evidence.")
    else:
        for missing in sorted(cues.keys() - grouped.keys()):
            questions.append(f"Where is the requested {missing} visible?")
        for row in traits:
            if row["status"].endswith("conflict") or (row.get("owner_cue") and row["status"] != "resolved"):
                questions.append(f"Resolve the subject evidence for {row['trait']} before using the feature.")
        if not any(t["status"] == "resolved" for t in traits):
            questions.append("Which visible identifying detail should the rendering preserve?")
    profile = dict(mode=mode, images=evidence, traits=traits, questions=questions, owner_cues=cues)
    return profile | {"sha256": sources.digest(sources.record_content(profile))}


def guidance(profile):
    lines = ["Subject likeness: " + profile["mode"] + ". Use style references only for rendering."]
    for row in profile["traits"]:
        if row["status"] != "resolved":
            continue
        verb = "Preserve" if row["required"] else "Prefer"
        side = "" if row["side"] == "none" else " (subject " + row["side"] + ")"
        lines.append(f"{verb} {row['trait']}{side}: {row['value']}. Allowed adaptation: {row['adaptation']}.")
    return "\n".join(lines)
