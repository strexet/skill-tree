"""One rational time base for sparse studies, sprite sequences and footage."""
from bisect import bisect_right
from fractions import Fraction


def rational(value):
    if type(value) not in (int, str) or len(str(value)) > 48:
        raise ValueError("Use integer or rational seconds and rates")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("Invalid rational time") from error


def fingerprint(record, sources):
    return sources.digest(sources.record_content(record))


def compile_timeline(root, route, sources):
    require = sources.require
    request = route["session"]
    spec = request["timeline"]
    fields = {"duration", "generation_rate", "playback_rate", "mode", "loop", "keys",
              "subject", "layer", "camera", "shot", "events"}
    require(isinstance(spec, dict) and set(spec) == fields and type(spec["loop"]) is bool
            and spec["mode"] in ("reference", "sprites", "video")
            and all(sources.identifier(spec[k]) for k in ("shot", "camera", "subject", "layer")),
            "Supply one exact shot, subject, layer and camera timeline")
    end, generation, playback = (rational(spec[k]) for k in ("duration", "generation_rate", "playback_rate"))
    require(end > 0 and 0 < generation <= playback and 0 < end * playback <= 100000,
            "Invalid duration or drawing and playback rates")
    sparse = spec["mode"] == "reference"
    require(sparse or (end * playback).denominator == 1, "Playback must end on a frame boundary")
    keys = spec["keys"]
    require(isinstance(keys, list) and 0 < len(keys) <= 100000, "Supply ordered poses")
    poses, holds = {}, {}
    previous = None
    for key in keys:
        require(isinstance(key, dict) and "time" in key and key.keys() <= {"time", "hold_until", "guide", "image",
                "origin", "revision"}, "Invalid pose")
        t = rational(key["time"])
        require((t == 0 if previous is None else t > previous) and t < end,
                "Start at zero, order keys and omit the duplicate endpoint")
        require(sparse or (t * playback).denominator == 1, "Key is off the playback grid")
        if "image" in key:
            require(sources.identifier(key.get("revision")) and key.get("origin") in
                    ("supplied", "generated", "edited", "interpolated", "rendered"), "Identify the drawing revision")
            require(isinstance(key["image"], dict) and set(key["image"]) == {"path", "sha256"}, "Invalid drawing pin")
            sources.verify_source_image(root, key["image"], "drawing")
        else:
            require("revision" not in key and "origin" not in key, "Missing drawing")
        if "hold_until" in key:
            until = rational(key["hold_until"])
            require(t < until <= end and (sparse or (until * playback).denominator == 1), "Invalid hold")
            holds[t] = until
        require(previous is None or t >= holds.get(previous, previous), "A hold crosses a new key")
        poses[t] = key
        previous = t
    require(isinstance(spec["events"], list), "Supply timeline events")
    for event in spec["events"]:
        require(isinstance(event, dict) and sources.identifier(event.get("kind"))
                and "time" in event and 0 <= rational(event["time"]) < end, "Invalid timeline event")
        if event["kind"] == "cut":
            require(rational(event["time"]) in poses, "A cut needs its own key")
    # Playback selects the most recent drawing. No final frame wraps onto time zero.
    starts = set(poses)
    if not sparse:
        key_times = list(poses)
        for i in range(int(end * playback)):
            t = i / playback
            key = key_times[bisect_right(key_times, t) - 1]
            if t >= holds.get(key, key) and (i == 0 or int(t * generation) != int((i - 1) * generation / playback)):
                starts.add(t)
        starts.update(t for t in holds.values() if t < end)
    starts = sorted(starts)
    slots = [{"time": str(t), "duration": str(stop - t), "key": t in poses,
              "origin": poses.get(t, {}).get("origin", "planned"), "hold": t in holds}
             for t, stop in zip(starts, starts[1:] + [end])]
    frames = [] if sparse else [bisect_right(starts, i / playback) - 1 for i in range(int(end * playback))]
    return {"slots": slots, "frames": frames, "revision": fingerprint(route, sources)}


def reopen(root, pin, router, sources):
    sources.require(isinstance(pin, dict) and set(pin) == {"path", "sha256"}, "Supply a pinned session")
    sources.verify_source_image(root, pin, "animation session")
    saved = sources.object_record(sources.file_path(root, pin["path"], "animation session").read_bytes(), "session")
    result = router(root, {}, "animate", saved)
    sources.require("animation" in result and result == saved, "A frozen animation timeline is required")
    return result


def schedule(spec, timeline, method, sources):
    sources.require(method == "keys", "Choose key generation")
    return {str(rational(key["time"])): key.get("guide") for key in spec["keys"]}


def preflight(root, session, jobs, request, modules, sources):
    images, findings, provider = modules
    capability = request.get("provider")
    limits = request.get("limits")
    require = sources.require
    require(isinstance(capability, dict) and isinstance(capability.get("routes"), list)
            and "image-conditioned" in capability["routes"], "Image conditioning is unavailable")
    require(isinstance(limits, dict) and set(limits) == {"calls", "unit_cost", "budget", "authorization"}
            and all(type(limits[k]) is int and limits[k] >= 0 for k in ("calls", "unit_cost", "budget")),
            "Supply call and cost limits in integer provider units")
    cost = len(jobs) * limits["unit_cost"]
    require(len(jobs) <= limits["calls"] and cost <= limits["budget"] and
            (cost == 0 or sources.identifier(limits["authorization"])), "Insufficient budget or spending permission")
    for guide in jobs.values():
        require(isinstance(guide, dict) and all(sources.identifier(guide.get(k)) for k in
                ("pose", "trajectory", "lighting", "visibility", "contacts")), "Incomplete pose guide")
        if "drawing" in guide:
            findings.pinned(root, guide["drawing"], "guide", sources)
    return dict(calls=len(jobs), cost=cost, times=list(jobs), revision=session["animation"]["revision"])


def pose_brief(root, session, time, guide, request, router, load, modules, sources):
    images, findings, provider = modules
    intent = session["session"]
    spec = intent["timeline"]
    base = {"path": session["source_image"], "sha256": session["source_sha256"]}
    facts, _ = images.image(root, base, "appearance", sources)
    refs = []
    style = request.get("style")
    if style is not None:
        sources.require(isinstance(style, dict) and style.get("mode") == "transfer", "Use an approved style transfer")
        load("2d-style").operate(root, dict(style, base=base, subject=spec["subject"], camera=spec["camera"]),
                                 provider, images, findings, sources)
        refs.append(dict(role="style", path=style["sample"]["path"]))
    if "drawing" in guide:
        refs.append(dict(role="composition", path=guide["drawing"]["path"]))
    change = guide.get("edit")
    operation = "edit" if change else "create"
    stage = dict(asset=intent["asset"], target_use=intent["target_use"], operation=operation,
                 source_image=base["path"])
    if change:
        stage["change_request"] = change
    revision = session["animation"]["revision"] + "@" + time
    direction = dict(subject=spec["subject"], scene=f'{spec["shot"]} at {time}s. {guide["pose"]}',
                     composition=spec["layer"], camera=spec["camera"], size=facts["size"],
                     priorities=[f"{k}={guide[k]}" for k in ("trajectory", "lighting", "visibility", "contacts")])
    scope = dict(allowed=["pose"], protected=["appearance", "anatomical sides", "camera"],
                 criterion="Match the timed pose, visible chains and planned support")
    brief = load("2d-brief").build(root, dict(intent=stage, revision=revision, references=refs, direction=direction,
                                              scope=scope), operation, router, load("2d-canon").resolve, sources)
    sources.require(brief["ready"], "Resolve the pose brief before dispatch")
    return brief


def pose_record(root, directory, brief, request, modules, sources):
    images, findings, provider = modules
    path = directory / "brief.json"
    sources.publish_record(path, brief)
    spec = dict(provider=request["provider"], prompt=brief["draft_prompt"],
                brief=sources.file_pin(root, path.relative_to(root).as_posix(), "pose brief"),
                images=[dict(role=r["role"], file=dict(path=r["path"], sha256=r["sha256"]))
                        for r in brief["references"]])
    args = (images, findings, sources)
    attempt = "pose-" + directory.name
    record = provider.operate(root, dict(attempt=attempt, action="prepare", spec=spec), *args)
    action = request["action"]
    common = dict(attempt=attempt, request_sha256=record["request_sha256"])
    if action == "claim":
        return provider.operate(root, dict(common, action="claim", reference=request.get("reference")), *args)
    if action == "record":
        return provider.operate(root, dict(common, action="record", result=request.get("result")), *args)
    return record


def produce(root, request, router, load, sources):
    """Prepare a pinned host request. Only the external host can actually dispatch."""
    modules = load("2d-images"), load("2d-findings"), load("2d-provider")
    images, findings, provider = modules
    session = reopen(root, request.get("session"), router, sources)
    spec = session["session"]["timeline"]
    jobs = schedule(spec, session["animation"], request.get("method", "keys"), sources)
    estimate = preflight(root, session, jobs, request, modules, sources)
    action = request.get("action")
    if action == "estimate":
        return estimate
    sources.require(action in ("prepare", "claim", "record", "review", "reopen"), "Unknown animation action")
    time = str(rational(request.get("time")))
    sources.require(time in jobs, "Select a scheduled drawing")
    guide = jobs[time]
    brief = pose_brief(root, session, time, guide, request, router, load, modules, sources)
    identity = dict(timeline=estimate["revision"], time=time, brief_sha256=fingerprint(brief, sources))
    directory = sources.local_path(root, sources.INDEX + "/poses/" + fingerprint(identity, sources), "pose")
    record = pose_record(root, directory, brief, request, modules, sources)
    sources.require(record["status"] != "stale", "Stale pose attempt")
    result = dict(estimate=estimate, provider=record, time=time)
    if record["status"] != "succeeded":
        sources.require(action != "review", "Review a completed pose")
        return result
    outputs = record["outcome"]["outputs"]
    sources.require(len(outputs) == 1, "Each pose requires one exact output")
    image = outputs[0]
    identity.update(candidate_sha256=image["sha256"], request_sha256=record["request_sha256"])
    result["review_identity"] = identity
    path = directory / "verdict.json"
    if action == "review" or path.exists():
        visual = request.get("visual") if action == "review" else sources.object_record(path.read_bytes(), "review")
        verdict = load("2d-art-review").visual_verdict(root, {"visual": visual}, identity,
                    ["identity", "pose", "contacts"], images, findings, sources)
        sources.require(verdict["status"] != "missing", "Provide a pinned pose verdict")
        sources.publish_record(path, visual)
        result["review"] = verdict
        if verdict["status"] == "passed":
            result["accepted"] = dict(image=image, revision=brief["revision"], time=time,
                                      origin="edited" if guide.get("edit") else "generated", visual=visual)
    return result
