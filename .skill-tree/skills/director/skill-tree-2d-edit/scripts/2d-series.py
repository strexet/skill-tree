"""Compare declared art observations and report unsupported measurements."""

import math


TRAITS = {"face", "landmarks", "silhouette", "clothing", "materials", "asymmetry"}
CONDITIONS = ("camera", "light", "scale", "pose")


def traits(value, sources):
    return (isinstance(value, dict) and TRAITS <= value.keys()
            and all(sources.identifier(key) and sources.identifier(text) for key, text in value.items()))


def operate(root, request, provider, images, findings, sources):
    identities, panels = request.get("identities"), request.get("panels")
    target = request.get("target_camera")
    sources.require(request.keys() <= {"identities", "panels", "target_camera"}
                    and ("target_camera" not in request or sources.identifier(target))
                    and isinstance(identities, dict) and identities and isinstance(panels, list) and len(panels) >= 2,
                    "Supply a series of images, expected identities and an optional target camera")
    faces = set()
    for name, expected in identities.items():
        sources.require(sources.identifier(name) and traits(expected, sources) and expected["face"] not in faces,
                        "Each identity requires complete traits and a distinct facial cue")
        faces.add(expected["face"])

    reference = None
    states = {}
    reviewed, covered, samples = [], set(), set()
    for panel in panels:
        fields = {"identity", "state", "image", "observed", "changes", *CONDITIONS}
        sources.require(isinstance(panel, dict) and set(panel) == fields
                        and all(sources.identifier(panel[k]) for k in ("identity", "state", "camera", "pose", "light"))
                        and panel["identity"] in identities and type(panel["scale"]) in (int, float)
                        and panel["scale"] > 0 and (type(panel["scale"]) is int or math.isfinite(panel["scale"])),
                        "Declare the identity, state and comparison conditions for each panel")
        name, changes, observed = panel["identity"], panel["changes"], panel["observed"]
        original = identities[name]
        sources.require(isinstance(changes, dict) and changes.keys() <= original.keys() - {"face", "landmarks"}
                        and all(sources.identifier(value) and original[key] != value for key, value in changes.items())
                        and traits(observed, sources) and observed.keys() == original.keys(),
                        "State changes must preserve identity. Observe each declared property")
        state = (name, panel["state"])
        sources.require(states.setdefault(state, changes) == changes,
                        "Use the same intended properties across views of one state")
        findings.pinned(root, panel["image"], "series panel", sources)
        facts, image = images.image(root, panel["image"], "series panel", sources)
        key = (tuple(facts["size"]), facts["pixel_format"], sources.digest(image["pixels"]))
        sources.require(key not in samples, "Provide separate views instead of repeating an image")
        samples.add(key)
        covered.add(name)
        conditions = {k: panel[k] for k in CONDITIONS} | {"size": facts["size"]}
        if reference is None:
            reference = conditions
        unmatched = [k for k in reference if conditions[k] != reference[k]]
        if "pose" not in unmatched and panel["pose"] != "neutral":
            unmatched.append("pose")
        expected = original | changes
        drift = sorted(k for k in expected if observed[k] != expected[k] and (k != "landmarks" or not unmatched))
        reviewed.append({"identity": name, "state": panel["state"], "drift": drift, "unmatched": unmatched,
                         "measurable": not unmatched, "target_matched": target is None or panel["camera"] == target})
    sources.require(covered == identities.keys(), "Provide a panel for every declared identity")
    unresolved = any(row["unmatched"] or not row["target_matched"] for row in reviewed)
    status = "drift" if any(row["drift"] for row in reviewed) else "unresolved" if unresolved else "consistent"
    return {"kind": "2d-series", "status": status, "panels": reviewed, "observations": request}


AXES = ("brief", "style", "scene", "quality")


def observe(root, request, images, findings, sources):
    """The first pass accepts no expected features or subject reference."""
    sources.require(set(request) == {"action", "candidate", "visibility", "description", *CONDITIONS}
                    and request["action"] == "observe"
                    and all(sources.identifier(request[k]) for k in ("visibility", "description", "camera", "light", "pose"))
                    and type(request["scale"]) in (int, float) and 0 < request["scale"] < math.inf,
                    "Which areas are visible at display size? Describe the candidate without reference cues")
    findings.pinned(root, request["candidate"], "blind observation", sources)
    facts, decoded = images.image(root, request["candidate"], "candidate", sources)
    return dict(kind="blind-observation", request=request, size=facts["size"], samples=sources.digest(decoded["pixels"]))


def reveal(root, request, provider, images, findings, sources, reopen):
    sources.require(set(request) == {"action", "blind", "origin"} and request["action"] == "reveal",
                    "Pin the independent observation before requesting detail questions")
    blind = findings.json_record(root, request["blind"], "blind observation", sources)
    sources.require(blind == observe(root, blind.get("request", {}), images, findings, sources),
                    "Blind observation changed")
    panel = blind["request"]
    origin = provider.managed_origin(root, panel["candidate"], sources)
    sources.require(origin is None or origin == request["origin"], "Use the recorded subject origin")
    brief = reopen(findings.json_record(root, request["origin"], "comparison brief", sources))
    profile = brief.get("subject_profile")
    sources.require(profile and brief["ready"] and blind["size"] == brief["direction"]["size"],
                    "Compare at the ready subject brief size")
    scope = dict(asset=brief["intent"]["asset"], view=panel["camera"],
                 target_use=brief["intent"]["target_use"], brief=brief["revision"])
    return dict(kind="trait-questions", request=request, blind=blind, scope=scope,
                profile_sha256=profile["sha256"], target_camera=brief["direction"]["camera"],
                images=profile["images"], questions=[t for t in profile["traits"] if t["status"] == "resolved"])


def reconcile(trait, row, size, sources):
    fields = {"status", "value", "side", "region", "observation"}
    sources.require(isinstance(row, dict) and set(row) == fields
                    and row["status"] in ("preserved", "adapted", "missing", "conflicting", "occluded", "uncertain")
                    and all(sources.identifier(row[k]) for k in ("value", "observation"))
                    and row["side"] in ("left", "right", "none", "unknown"), "Reconcile every visible feature")
    box = row["region"]
    sources.require(isinstance(box, list) and len(box) == 4 and all(type(x) is int for x in box)
                    and all(0 <= x < x + n <= limit for x, n, limit in zip(box[:2], box[2:], size)),
                    "Locate the observed or intended detail inside the candidate")
    status = row["status"]
    if status in ("preserved", "adapted"):
        if row["side"] == "unknown":
            return "uncertain"
        expected = trait["value"] if status == "preserved" else trait["adaptation"]
        if (row["side"] != trait["side"] or row["value"] != expected
                or status == "adapted" and expected.strip().casefold() in ("none", "no", "forbidden")):
            return "conflicting"
    return status


def compare(root, request, provider, images, findings, sources, reopen):
    args = provider, images, findings, sources, reopen
    if request.get("action") == "observe":
        return observe(root, request, images, findings, sources)
    if request.get("action") == "reveal":
        return reveal(root, request, *args)
    panels = request.get("panels")
    sources.require(set(request) == {"action", "panels"} and request["action"] == "compare"
                    and isinstance(panels, list) and panels, "Compare one or more reconciled candidates")
    rows, seen = [], set()
    for panel in panels:
        fields = {"questions", "traits", "scores"}
        sources.require(isinstance(panel, dict) and fields <= panel.keys() <= fields | {"metric", "previous"}
                        and isinstance(panel["scores"], dict) and set(panel["scores"]) == set(AXES)
                        and all(type(n) is int and 0 <= n <= 5 for n in panel["scores"].values())
                        and isinstance(panel["traits"], dict), "Score brief, style, scene and quality independently")
        q = findings.json_record(root, panel["questions"], "detail questions", sources)
        sources.require(q == reveal(root, q.get("request", {}), *args), "Comparison evidence changed")
        blind = q["blind"]
        candidate = blind["request"]["candidate"]
        sources.require(blind["samples"] not in seen and panel["traits"].keys() == {t["trait"] for t in q["questions"]},
                        "Review all traits once on each distinct candidate")
        seen.add(blind["samples"])
        if not rows:
            origin = q["request"]["origin"]
            reference = blind["request"]
        sources.require(q["request"]["origin"] == origin, "Compare alternatives from one brief")
        unmatched = [k for k in CONDITIONS if reference[k] != blind["request"][k]]
        if blind["request"]["pose"] != "neutral" and "pose" not in unmatched:
            unmatched.append("pose")
        if q["scope"]["view"] != q["target_camera"]:
            unmatched.append("target-camera")
        previous = {}
        if "previous" in panel:
            old = reopen_comparison(panel["previous"], root, *args)
            prior = old["panels"]
            sources.require(old["origin"] == origin and len(prior) == 1 and prior[0]["scope"] == q["scope"]
                            and prior[0]["candidate"] != candidate, "Use one earlier review of the same view")
            previous = prior[0]["traits"]
        states, failures, blocked = {}, [], []
        for t in q["questions"]:
            name = t["trait"]
            detail = panel["traits"][name]
            state = reconcile(t, detail, blind["size"], sources)
            ok = state in ("preserved", "adapted")
            prior = previous.get(name, {})
            fixed = prior.get("was_fixed", False) or (bool(prior) and not prior["verified"] and ok)
            states[name] = dict(status=state, verified=ok, was_fixed=fixed, regression=fixed and not ok)
            if not ok:
                critical = t["required"] or fixed
                if critical:
                    blocked.append(name)
                failures.append(findings.trait_finding(q["scope"], t, detail, candidate, critical, q["images"]))
        count = sum(v["verified"] for v in states.values())
        rows.append(dict(candidate=candidate, scope=q["scope"], traits=states, findings=failures, blocked=blocked,
                         eligible=not blocked and count > 0, scores=dict(panel["scores"], identity=count),
                         advisory_metric=panel.get("metric"), unmatched=unmatched, measurable=not unmatched))
    rankings = {axis: sorted(range(len(rows)), key=lambda i: rows[i]["scores"][axis], reverse=True)
                for axis in ("identity", *AXES)}
    return dict(kind="subject-comparison", request=request, origin=origin,
                profile_sha256=q["profile_sha256"], panels=rows, rankings=rankings)


def reopen_comparison(pin, root, provider, images, findings, sources, reopen):
    result = findings.json_record(root, pin, "subject comparison", sources)
    request = result.get("request", {})
    sources.require(isinstance(request, dict) and request.get("action") == "compare"
                    and result == compare(root, request, provider, images, findings, sources, reopen),
                    "Use a current comparison for the exact candidate")
    return result


def phase_page(root, output, panels, sources):
    """Keep the original registered pixels and avoid live links in the review sheet."""
    from base64 import b64encode
    from html import escape
    import tempfile
    from pathlib import Path
    dest = sources.local_path(root, output, "phase sheet")
    sources.require(dest.suffix.lower() == ".html", "Select an HTML phase sheet")
    page = ['<!doctype html><meta charset="utf-8"><title>Motion phases</title>',
            '<style>body{font:16px system-ui}figure{display:inline-block;margin:1em}img{max-width:35vw}</style>',
            '<h1>Motion phases</h1>']
    for p in panels:
        pin = p["accepted"]["image"]
        raw = sources.file_path(root, pin["path"], "phase").read_bytes()
        sources.require(sources.digest(raw) == pin["sha256"], "Stale panel")
        mime = "png" if raw.startswith(b"\x89PNG") else "jpeg" if raw.startswith(b"\xff\xd8") else "webp"
        label = escape(f'{p["time"]} s · {p["view"]} · {p["finish"]} · {p["duration"]} s')
        page.append(f'<figure><img alt="{label}" src="data:image/{mime};base64,{b64encode(raw).decode()}">'
                    f'<figcaption>{label}</figcaption></figure>')
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        path = Path(tmp) / "sheet"
        path.write_text("\n".join(page), encoding="utf-8")
        sources.publish_file(dest, path)
    return sources.file_pin(root, output, "phase sheet")
