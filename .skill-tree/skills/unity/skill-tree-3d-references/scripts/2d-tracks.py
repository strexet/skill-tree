"""Frame-bound landmark observations. Screen order never assigns anatomical identity."""
import math


def vector(value, n=2):
    return isinstance(value, list) and len(value) == n and all(
        type(x) in (float, int) and math.isfinite(x) for x in value)


def finding(seq, kind, track, start, end, severity="error", **data):
    frames = seq["frames"]
    return dict(kind=kind, severity=severity, track=track,
                subject=seq["identities"].get(track, {}).get("subject"), shot=seq["shot"],
                view=seq["view"], layer=seq["layer"], pair=[start, end],
                times=[frames[i]["time"] for i in (start, end)],
                evidence=[frames[i]["image"] for i in (start, end)], **data)


def reviewed(root, seq, index, obs, sources):
    pin = obs.get("annotation")
    if pin is None:
        return False
    sources.verify_source_image(root, pin, "annotation")
    note = sources.object_record(sources.file_path(root, pin["path"], "annotation").read_bytes(), "annotation")
    frame = seq["frames"][index]
    sources.require(all(note.get(k) == seq[k] for k in ("shot", "view", "layer"))
                    and note.get("image") == frame["image"] and note.get("time") == frame["time"]
                    and note.get("observation") == {k: v for k, v in obs.items() if k != "annotation"}
                    and sources.identifier(note.get("reviewer")) and sources.identifier(note.get("reason")),
                    "Annotation does not identify the observed frame")
    return note.get("confirmed") is True


def observe(root, seq, sources):
    require = sources.require
    ids, frames = seq["identities"], seq["frames"]
    require(isinstance(ids, dict) and ids and type(seq["mirror"]) is bool, "Declare identities and mirroring")
    attachments = {}
    for key, spec in ids.items():
        require(sources.identifier(key) and all(sources.identifier(spec.get(k)) for k in
                ("subject", "chain", "side", "feature", "attachment")), "Incomplete identity")
        attachments[key] = spec["attachment"]
    events = {}
    for e in seq.get("events", []):
        require(type(e["index"]) is int and 0 <= e["index"] < len(frames) and sources.identifier(e["kind"])
                and e.get("track") in (None, *ids), "Invalid observed event")
        events.setdefault(e["index"], []).append(e)
    issues, rows, last = [], [], {}
    for i, frame in enumerate(frames):
        sources.verify_source_image(root, frame["image"], "observed frame")
        for e in events.get(i, []):
            if e["kind"] == "transfer":
                require(e.get("track") in ids and sources.identifier(e.get("attachment")), "Missing transfer target")
                attachments[e["track"]] = e["attachment"]
        if frame.get("mirror") is not seq["mirror"]:
            issues.append(finding(seq, "mirror", None, max(0, i-1), i))
        row, seen = {}, set()
        for obs in frame["observations"]:
            key = obs["id"]
            require(key in ids and type(obs["visible"]) is bool
                    and vector([obs["confidence"]], 1) and 0 <= obs["confidence"] <= 1, "Invalid observation")
            spec = ids[key]
            signature = tuple(obs.get(k) for k in ("subject", "chain", "side", "feature", "garment", "prop"))
            if key in row or (obs["visible"] and signature in seen):
                issues.append(finding(seq, "duplicate", key, i, i))
            row[key] = obs
            if not obs["visible"]:
                require(obs.get("xy") is None and obs.get("region") is None, "Do not infer hidden landmarks")
                if key in frame.get("required_visible", []):
                    issues.append(finding(seq, "missing", key, i, i))
                continue
            seen.add(signature)
            box = obs["region"]
            require(vector(obs["xy"]) and vector(box, 4) and all(type(x) is int for x in box)
                    and all(0 <= box[j] <= obs["xy"][j] < box[j+2] for j in (0, 1)), "Invalid observed region")
            start = last.get(key, i)
            confirmed = reviewed(root, seq, i, obs, sources)
            if (obs["confidence"] < .8 or obs.get("ambiguous")) and not confirmed:
                issues.append(finding(seq, "uncertain", key, start, i, "unresolved"))
            expected = spec | {"attachment": attachments[key]}
            for field in ("subject", "chain", "side", "feature", "garment", "prop", "attachment"):
                if obs.get(field) != expected.get(field):
                    issues.append(finding(seq, "identity", key, start, i, field=field,
                                          expected=expected.get(field), observed=obs.get(field)))
            last[key] = i
        for key in sorted(ids.keys() - row.keys()):
            issues.append(finding(seq, "missing", key, i, i))
        rows.append(row)
    for key in sorted(ids.keys() - last.keys()):
        issues.append(finding(seq, "unseen", key, 0, len(rows)-1, "unresolved"))
    return rows, issues


def inspect(root, request, router, load, sources, *, sprite_export=False):
    try:
        seq = request["sequence"]
        require = sources.require
        animation = load("2d-animation")
        seconds = animation.rational
        times = [seconds(f["time"]) for f in seq["frames"]]
        end, rate = seconds(seq["duration"]), seconds(seq["rate"])
        require(all(sources.identifier(seq[k]) for k in ("shot", "view", "layer"))
                and type(seq["loop"]) is bool and rate > 0 and times and times[0] == 0
                and all(a < b for a, b in zip(times, times[1:] + [end])), "Invalid shot or frame times")
        session = None
        if "session" in request:
            session = animation.reopen(root, request["session"], router, sources)
            spec = session["session"]["timeline"]
            require(all(spec[k] == seq[k] for k in ("shot", "layer", "loop")) and spec["camera"] == seq["view"]
                    and seconds(spec["duration"]) == end and seconds(spec["playback_rate"]) == rate,
                    "Observed shot differs from the timeline")
            by_time = dict(zip(times, seq["frames"]))
            for key in spec["keys"]:
                if "image" in key:
                    require(by_time.get(seconds(key["time"]), {}).get("image") == key["image"], "Wrong source pose")
        rows, issues = observe(root, seq, sources)
        report = dict(revision=animation.fingerprint(dict(sequence=seq, session=request.get("session")), sources),
                      findings=issues, observed=len(times), presentation=False)
        action = request.get("action", "tracks")
        require(action in ("tracks", "trajectory", "appearance", "review"), "Unknown sequence check")
        if action != "tracks":
            load("2d-continuity").motion(seq, rows, report, times, end, rate, session, sources, finding)
        if action in ("appearance", "review"):
            sprites = sprite_export or (session is not None and spec["mode"] == "sprites")
            load("2d-continuity").appearance(root, seq, rows, report, load("2d-images"), sources, finding,
                                             sprites=sprites)
        report["technical"] = "blocked" if issues else "pass"
        if action == "review":
            load("2d-playback").review(root, request, report, session, times, end, rate, load, sources)
        return report
    except (TypeError, KeyError, AttributeError, IndexError, OverflowError) as error:
        raise ValueError(f"Malformed sequence evidence: {error}") from error


def marker_centers(image, colors):
    """Measure isolated diagnostic markers without a projected search window."""
    channels = {"rgb24": 3, "rgba": 4}.get(image["pixel_format"])
    if not channels or not all(vector(c, 3) and all(type(v) is int and 0 <= v <= 255 for v in c)
                               for c in colors.values()):
        raise ValueError("Use RGB marker colors and an RGB or RGBA image")
    lookup = {bytes(value): key for key, value in colors.items()}
    if len(lookup) != len(colors):
        raise ValueError("Indistinguishable anatomical markers")
    data, width = image["pixels"], image["size"][0]
    hits = {key: [] for key in colors}
    for i in range(0, len(data), channels):
        key = lookup.get(data[i:i+3])
        if key and (channels == 3 or data[i+3] == 255) and len(hits[key]) <= 4096:
            hits[key].append((i//channels % width, i//channels // width))
    centers = {}
    for key, pixels in hits.items():
        if not pixels or len(pixels) > 4096:
            continue
        unseen = set(pixels)
        pending = [unseen.pop()]
        while pending:
            x, y = pending.pop()
            for neighbor in ((x+1, y), (x-1, y), (x, y+1), (x, y-1)):
                if neighbor in unseen:
                    unseen.remove(neighbor)
                    pending.append(neighbor)
        if not unseen:
            centers[key] = [sum(axis)/len(axis) + .5 for axis in zip(*pixels)]
    return centers
