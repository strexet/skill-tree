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


def compile_timeline(root, route, sources, load):
    require = sources.require
    request = route["session"]
    spec = request["timeline"]
    fields = {"duration", "generation_rate", "playback_rate", "mode", "loop", "keys",
              "subject", "layer", "camera", "shot", "events"}
    require(isinstance(spec, dict) and set(spec) - {"movement"} == fields and type(spec["loop"]) is bool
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
    result = {"slots": slots, "frames": frames, "revision": fingerprint(route, sources)}
    if "movement" in spec:
        result["movement"] = movement_slots(root, spec, slots, end, load, sources)
    return result


def movement_slots(root, spec, slots, end, load, sources):
    """Match half-open story intervals to whole drawings, independent of the camera."""
    require = sources.require
    rows = spec["movement"]
    require(isinstance(rows, list) and rows, "Supply movement intervals")
    starts = {rational(slot["time"]): i for i, slot in enumerate(slots)}
    starts[end] = len(slots)
    movement = {}
    last = 0
    for row in rows:
        require(isinstance(row, dict) and {"start", "end", "brief"} <= row.keys() <=
                {"start", "end", "brief", "locks"}, "Provide one pinned movement brief per interval")
        start, stop = rational(row["start"]), rational(row["end"])
        require(last <= start < stop and start in starts and stop in starts,
                "Split the drawing at movement boundaries and avoid overlapping states")
        last = stop
        brief = load("2d-findings").json_record(root, row["brief"], "movement", sources)
        query = brief.get("selection")
        require(isinstance(query, dict) and brief.get("motion") and
                load("2d-canon").resolve(root, query, sources) == brief, "Stale movement decisions")
        require(query["subject"]["id"] == spec["subject"], "Movement belongs to a different character")
        values = {k: item["value"] for k, item in brief["motion"].items()}
        locks = row.get("locks", {})
        require(isinstance(locks, dict) and all(k in values and values[k] == v for k, v in locks.items()),
                "Resolve conflicting hard movement constraints before generation")
        for slot in slots[starts[start]:starts[stop]]:
            movement[slot["time"]] = dict(brief=row["brief"], expected=values, subject=spec["subject"])
    return movement


def guided(jobs, timeline):
    import json
    for time, guide in jobs.items():
        cue = timeline.get("movement", {}).get(time)
        if cue:
            if not isinstance(guide.get("pose"), str) or not guide["pose"].strip():
                raise ValueError("Provide the base pose before applying movement cues")
            instruction = json.dumps(cue["expected"], ensure_ascii=False, sort_keys=True)
            jobs[time] = dict(guide, movement=cue, pose=guide["pose"] +
                              ". Preserve anatomical sides regardless of camera. Match movement " + instruction)
    return jobs


def reopen(root, pin, router, sources):
    sources.require(isinstance(pin, dict) and set(pin) == {"path", "sha256"}, "Supply a pinned session")
    sources.verify_source_image(root, pin, "animation session")
    saved = sources.object_record(sources.file_path(root, pin["path"], "animation session").read_bytes(), "session")
    result = router(root, {}, "animate", saved)
    sources.require("animation" in result and result == saved, "A frozen animation timeline is required")
    return result


def schedule(spec, timeline, method, sources):
    sources.require(method in ("keys", "midpoint", "full"), "Choose keys, midpoint or full generation")
    jobs = {str(rational(key["time"])): key.get("guide") for key in spec["keys"]}
    sources.require(all(isinstance(g, dict) and g.keys() <= {"pose", "trajectory", "visibility", "lighting",
                        "contacts", "drawing", "edit"} for g in jobs.values()), "Invalid key guide")
    if method == "keys":
        return guided(jobs, timeline)
    end = rational(spec["duration"])
    times = [rational(slot["time"]) for slot in timeline["slots"]]
    keys = [i for i, t in enumerate(times) if str(t) in jobs]
    if spec["loop"]:
        keys.append(len(times))
        times.append(end)
    sources.require(keys[-1] == len(times) - 1, "A finite action needs a final key or hold")
    cuts = {rational(e["time"]) for e in spec["events"] if e["kind"] == "cut"}
    for left, right in zip(keys, keys[1:]):
        if right == left + 1:
            continue
        sources.require(times[right] % end not in cuts, "Do not generate across a cut")
        # Work in unwrapped time so each wrap has a positive duration.
        pending = [(left, right)]
        while pending:
            a, b = pending.pop()
            if b <= a + 1:
                continue
            start, stop = times[a], times[b]
            candidates = range(a + 1, b)
            if method == "midpoint":
                i = min(candidates, key=lambda n: abs(times[n] * 2 - start - stop))
                candidates = [i]
                pending.extend([(i, b), (a, i)])
            bounds = [str(start), str(stop % end)]
            for i in candidates:
                weight = str((times[i] - start) / (stop - start))
                jobs[str(times[i])] = dict(pose=f"Between {bounds[0]} and {bounds[1]} at fraction {weight}",
                                            trajectory="Follow both bounding guides",
                                            lighting="Preserve the planned light", visibility="Track occlusion",
                                            contacts="Preserve timed support", bounds=bounds, fraction=weight)
    return guided(jobs, timeline)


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
    if any(isinstance(g, dict) and "bounds" in g for g in jobs.values()):
        capacity = request.get("max_inputs")
        require(type(capacity) is int and capacity >= 3 + int("style" in request),
                "Provider must support both bounds and original appearance")
    for guide in jobs.values():
        require(isinstance(guide, dict) and all(sources.identifier(guide.get(k)) for k in
                ("pose", "trajectory", "lighting", "visibility", "contacts")), "Incomplete pose guide")
        if "drawing" in guide:
            findings.pinned(root, guide["drawing"], "guide", sources)
    return dict(calls=len(jobs), cost=cost, times=list(jobs), revision=session["animation"]["revision"],
                key_count=len(session["session"]["timeline"]["keys"]),
                bounds={t: g["bounds"] for t, g in jobs.items() if "bounds" in g},
                exposures=session["animation"]["frames"])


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
    for bound in guide.get("accepted_bounds", []):
        sources.verify_source_image(root, bound["image"], "bounding drawing")
        refs.append(dict(role="composition", path=bound["image"]["path"], note=bound["revision"]))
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
                                              scope=scope), operation, router, load("2d-canon").resolve, sources, load)
    sources.require(brief["ready"], "Resolve the pose brief before dispatch")
    return brief


def pose_record(root, directory, brief, request, modules, sources):
    images, findings, provider = modules
    path = directory / "brief.json"
    if request["action"] == "reopen":
        sources.require(path.read_bytes() == sources.record_content(brief), "Changed pose brief")
    else:
        sources.publish_record(path, brief)
    spec = dict(provider=request["provider"], prompt=brief["draft_prompt"],
                brief=sources.file_pin(root, path.relative_to(root).as_posix(), "pose brief"),
                images=[dict(role=r["role"], file=dict(path=r["path"], sha256=r["sha256"]))
                        for r in brief["references"]])
    args = (images, findings, sources)
    attempt = "pose-" + directory.name
    if request["action"] == "reopen":
        record = provider.operate(root, dict(attempt=attempt, action="reopen"), *args)
        expected = provider.operate(root, dict(action="preflight", spec=spec), *args)
        sources.require(record["request_sha256"] == expected["method"], "Changed pose request")
        return record
    record = provider.operate(root, dict(attempt=attempt, action="prepare", spec=spec), *args)
    action = request["action"]
    common = dict(attempt=attempt, request_sha256=record["request_sha256"])
    if action == "claim":
        return provider.operate(root, dict(common, action="claim", reference=request.get("reference")), *args)
    if action == "record":
        return provider.operate(root, dict(common, action="record", result=request.get("result")), *args)
    return record


def dependencies(root, request, session, jobs, findings, sources):
    """Fingerprint the actual drawing tree separately from projections and exposure timing."""
    pins = request.get("dependencies", {})
    require = sources.require
    require(isinstance(pins, dict) and pins.keys() <= {"motion_plan", "narrative", "masks", "paired_views",
            "references", "export_settings"}, "Invalid animation dependency set")
    for name in ("motion_plan", "narrative"):
        if name in pins:
            findings.pinned(root, pins[name], name, sources)
    for name in ("references", "masks", "paired_views"):
        group = pins.get(name, {})
        require(isinstance(group, dict) and all(sources.identifier(k) for k in group), "Name each dependency")
        for key, pin in group.items():
            require(name != "masks" or key in jobs, "Select a scheduled time for each mask")
            findings.pinned(root, pin, name, sources)
    settings = pins.get("export_settings", {})
    require(isinstance(settings, dict), "Supply export settings as an object")
    spec = session["session"]["timeline"]
    shared = {k: v for k, v in session.items() if k not in ("session", "animation")}
    shared["intent"] = {k: v for k, v in session["session"].items() if k != "timeline"}
    shared["scene"] = {k: spec[k] for k in ("shot", "layer", "camera", "subject", "events")}
    shared["inputs"] = {k: pins.get(k) for k in ("motion_plan", "narrative", "references")}
    shared["style"] = request.get("style")
    shared["provider"] = request["provider"]
    common = fingerprint(shared, sources)
    keys = {str(rational(k["time"])): k for k in spec["keys"]}
    drawings = {}
    # schedule emits key poses and then children in dependency order.
    for t, guide in jobs.items():
        parents = {p: drawings[p] for p in guide.get("bounds", [])}
        data = dict(common=common, time=t, key=keys.get(t), guide=guide, parents=parents,
                    mask=pins.get("masks", {}).get(t))
        drawings[t] = fingerprint(data, sources)
    paired = {view: {t: fingerprint([view, pin, token], sources) for t, token in drawings.items()}
              for view, pin in pins.get("paired_views", {}).items()}
    times = sorted(drawings, key=rational)
    windows = {}
    for i, t in enumerate(times):
        neighbors = [times[j % len(times)] for j in (i-1, i, i+1) if spec["loop"] or 0 <= j < len(times)]
        windows[t] = fingerprint([[drawings[n], {v: p[n] for v, p in paired.items()}] for n in neighbors], sources)
    playback = fingerprint([session["animation"], windows], sources)
    return dict(drawings=drawings, paired_views=paired, findings=windows, playback=playback,
                export=fingerprint([playback, settings], sources))


def checkpoint(root, request, graph, findings, sources):
    old = {}
    if "previous" in request:
        previous = findings.json_record(root, request["previous"], "animation checkpoint", sources)
        sources.require(previous.get("kind") == "animation-checkpoint" and isinstance(previous.get("graph"), dict),
                        "Supply a prior animation checkpoint")
        expected = sources.INDEX + "/checkpoints/" + fingerprint(previous, sources) + ".json"
        sources.require(request["previous"]["path"] == expected, "Use the immutable checkpoint location")
        old = previous["graph"]

    def changed(before, after):
        return sorted((t for t in before.keys() | after.keys() if before.get(t) != after.get(t)), key=rational)

    changes = {k: changed(old.get(k, {}), graph[k]) for k in ("drawings", "findings")}
    pairs = old.get("paired_views", {})
    changes["paired_views"] = {v: changed(pairs.get(v, {}), graph["paired_views"].get(v, {}))
                               for v in pairs.keys() | graph["paired_views"].keys()}
    changes.update({k: old.get(k) != graph[k] for k in ("playback", "export")})
    record = dict(kind="animation-checkpoint", session=request["session"], graph=graph,
                  dependencies=request.get("dependencies", {}), provider=request["provider"],
                  method=request.get("method", "keys"), style=request.get("style"))
    path = sources.INDEX + "/checkpoints/" + fingerprint(record, sources) + ".json"
    sources.publish_record(sources.local_path(root, path, "checkpoint"), record)
    return dict(checkpoint=sources.file_pin(root, path, "checkpoint"), invalidated=changes, graph=graph)


def produce(root, request, router, load, sources):
    """Prepare a pinned host request. Only the external host can actually dispatch."""
    modules = load("2d-images"), load("2d-findings"), load("2d-provider")
    images, findings, provider = modules
    session = reopen(root, request.get("session"), router, sources)
    spec = session["session"]["timeline"]
    if request.get("action") in ("sprites", "media"):
        return load("2d-export").export(root, request, session, router, load, sources)
    if request.get("action") == "phases":
        return phase_sheet(root, request, session, router, load, modules, sources)
    jobs = schedule(spec, session["animation"], request.get("method", "keys"), sources)
    estimate = preflight(root, session, jobs, request, modules, sources)
    action = request.get("action")
    graph = dependencies(root, request, session, jobs, findings, sources)
    if action == "estimate":
        return estimate
    if action == "checkpoint":
        return checkpoint(root, request, graph, findings, sources)
    sources.require(action in ("prepare", "claim", "record", "review", "reopen"), "Unknown animation action")
    time = str(rational(request.get("time")))
    sources.require(time in jobs, "Select a scheduled drawing")
    resolved = {}

    def resolve(t):
        if t in resolved:
            return resolved[t]
        guide = jobs[t]
        if "bounds" in guide:
            parents = [resolve(parent) for parent in guide["bounds"]]
            sources.require(all("accepted" in parent for parent in parents), "Review both bounding poses first")
            guides = [jobs[parent] for parent in guide["bounds"]]
            details = [" / ".join(g[k] for k in ("pose", "trajectory", "contacts", "visibility", "lighting"))
                       for g in guides]
            guide = dict(guide, accepted_bounds=[parent["accepted"] for parent in parents],
                         trajectory="From " + details[0] + " to " + details[1])
        operation = request if t == time else dict(request, action="reopen")
        resolved[t] = draw_slot(root, session, t, guide, operation, router, load, modules, sources, estimate,
                                graph["drawings"][t])
        return resolved[t]

    return resolve(time)


def draw_slot(root, session, time, guide, request, router, load, modules, sources, estimate, token):
    images, findings, provider = modules
    action = request["action"]

    def locate(revision):
        source = dict(session, animation=dict(session["animation"], revision=revision))
        brief = pose_brief(root, source, time, guide, request, router, load, modules, sources)
        identity = dict(timeline=revision, time=time, brief_sha256=fingerprint(brief, sources))
        path = sources.local_path(root, sources.INDEX + "/poses/" + fingerprint(identity, sources), "pose")
        return brief, identity, path

    brief, identity, directory = locate(token)
    # Honor an outstanding dispatch from a pre-checkpoint session until that exact attempt is closed.
    if not request.get("dependencies") and not (directory / "brief.json").exists():
        existing = locate(estimate["revision"])
        if (existing[2] / "brief.json").exists():
            brief, identity, directory = existing
    if action == "reopen":
        sources.require((directory / "brief.json").is_file(), "Review both bounding poses first")
    record = pose_record(root, directory, brief, request, modules, sources)
    sources.require(record["status"] != "stale", "Stale pose attempt")
    result = dict(estimate=estimate, provider=record, time=time, drawing_token=token)
    if record["status"] != "succeeded":
        sources.require(action != "review", "Review a completed pose")
        return result
    outputs = record["outcome"]["outputs"]
    sources.require(len(outputs) == 1, "Each pose requires one exact output")
    image = outputs[0]
    properties = ["identity", "pose", "contacts"]
    if "movement" in guide:
        properties.append("movement")
        identity["movement"] = guide["movement"]
    if "finish" in guide:
        properties.append("finish")
        identity["finish"] = guide["finish"]
        if guide["finish"] == "clay":
            properties.append("clay-pair")
            identity["color"] = guide["color"]
            sources.require(image["sha256"] != guide["color"]["sha256"], "Duplicate color image in clay pair")
    identity.update(candidate_sha256=image["sha256"], request_sha256=record["request_sha256"])
    result["review_identity"] = identity
    path = directory / "verdict.json"
    if action == "review" or path.exists():
        visual = request.get("visual") if action == "review" else sources.object_record(path.read_bytes(), "review")
        verdict = load("2d-art-review").visual_verdict(root, {"visual": visual}, identity,
                    properties, images, findings, sources)
        sources.require(verdict["status"] != "missing", "Provide a pinned pose verdict")
        if action == "review":
            sources.publish_record(path, visual)
        result["review"] = verdict
        if verdict["status"] == "passed":
            result["accepted"] = dict(image=image, revision=brief["revision"], time=time,
                                      origin="edited" if guide.get("edit") else "generated", visual=visual,
                                      bounds=guide.get("bounds", []))
    return result


def projected_panels(spec, jobs, request, canvas, sources):
    """Metric world, Y up. Yaw turns the horizontal image axis toward +Z."""
    from math import cos, sin, radians, isfinite
    require = sources.require

    def finite(x):
        return type(x) in (float, int) and -1e9 < x < 1e9 and isfinite(x)

    def vector(v, n):
        return isinstance(v, list) and len(v) == n and all(finite(x) for x in v)

    poses, views = request.get("poses"), request.get("views")
    require(isinstance(poses, dict) and poses.keys() == jobs.keys() and isinstance(views, dict) and views
            and type(request.get("clay", False)) is bool, "Supply one pose per key and a fixed camera set")
    finishes = ["color", "clay"] if request.get("clay") else ["color"]
    require(len(jobs) * len(views) * len(finishes) <= 4096, "Split a large phase study")
    for name, camera in views.items():
        require(sources.identifier(name) and isinstance(camera, dict) and set(camera) == {"yaw", "scale", "origin"}
                and finite(camera["yaw"]) and finite(camera["scale"]) and camera["scale"] > 0
                and vector(camera["origin"], 2), "Invalid orthographic camera")
    anatomy = None
    for t, guide in jobs.items():
        pose = poses[t]
        require(isinstance(pose, dict) and set(pose) == {"markers", "contacts", "hidden"}, "One shared pose required")
        points, contacts, hidden = pose["markers"], pose["contacts"], pose["hidden"]
        require(isinstance(points, dict) and points.keys() >= {"eye", "gaze"} and points["eye"] != points["gaze"]
                and all(sources.identifier(k) and vector(p, 3) for k, p in points.items())
                and (anatomy is None or anatomy == points.keys()), "Keep anatomical IDs and gaze across phases")
        anatomy = points.keys()
        require(isinstance(contacts, list) and all(isinstance(k, str) and k in points and points[k][1] == 0
                for k in contacts), "Contacts must lie on the ground")
        require(isinstance(hidden, dict) and hidden.keys() <= views.keys(), "Identify the occluding camera")
        seen = set()
        for name, camera in views.items():
            missing = hidden.get(name, [])
            require(isinstance(missing, list) and all(isinstance(k, str) and k in points for k in missing),
                    "Unknown occluded landmark")
            angle = radians(camera["yaw"])
            u, v = camera["origin"]
            scale = camera["scale"]
            visible = {k: [u + scale * (x*cos(angle) + z*sin(angle)), v - scale*y]
                       for k, (x, y, z) in points.items() if k not in missing}
            require(visible and all(0 <= x < canvas[0] and 0 <= y < canvas[1] for x, y in visible.values()),
                    "Visible projection outside the camera framing")
            seen.update(visible)
            for finish in finishes:
                yield dict(time=t, view=name, camera=camera, pose=pose, visible=visible, finish=finish,
                           subject=spec["subject"], shot=spec["shot"], layer=spec["layer"])
        require(seen == anatomy, "Supply a complementary view of unresolved landmarks")


def phase_sheet(root, request, session, router, load, modules, sources):
    import json
    from math import dist
    require = sources.require
    spec = session["session"]["timeline"]
    jobs = schedule(spec, session["animation"], "keys", sources)
    estimate = preflight(root, session, jobs, request, modules, sources)
    graph = dependencies(root, request, session, jobs, modules[1], sources)
    base = dict(path=session["source_image"], sha256=session["source_sha256"])
    canvas = modules[0].image(root, base, "appearance", sources)[0]["size"]
    if request.get("step") == "manifest" and isinstance(request.get("views"), dict):
        request = dict(request, views=dict(sorted(request["views"].items())))
    panels = list(projected_panels(spec, jobs, request, canvas, sources))
    limits = request["limits"]
    cost = len(panels) * limits["unit_cost"]
    require(len(panels) <= limits["calls"] and cost <= limits["budget"], "Insufficient phase panel budget")
    estimate.update(calls=len(panels), cost=cost)
    slots = {s["time"]: s["duration"] for s in session["animation"]["slots"]}
    for panel in panels:
        t = panel["time"]
        panel["duration"] = slots[t]
        paired = {name: values[t] for name, values in graph["paired_views"].items()}
        panel["token"] = fingerprint([graph["drawings"][t], panel, request["views"], paired], sources)
    step = request.get("step")
    result = dict(kind="motion-phases", timeline=estimate["revision"], panels=panels,
                  estimate=estimate, canvas=canvas, playback=False)
    if step == "plan":
        return result
    require(step in ("prepare", "claim", "record", "review", "reopen", "sheet", "manifest"), "Choose a phase action")
    aggregate = step in ("sheet", "manifest")
    if not aggregate:
        targets = [p for p in panels if p["time"] == str(rational(request.get("time"))) and
                   p["view"] == request.get("view") and p["finish"] == request.get("finish")]
        require(len(targets) == 1, "Select a phase, camera and finish")
    else:
        targets = panels
    colors = {(p["time"], p["view"]): p for p in panels if p["finish"] == "color"}
    # Reopen the color drawing and its verdict before dispatching a paired clay job.
    if not aggregate and targets[0]["finish"] == "clay" and step in ("prepare", "claim"):
        targets.insert(0, colors[targets[0]["time"], targets[0]["view"]])
    for panel in targets:
        t, token = panel["time"], panel["token"]
        prerequisite = not aggregate and panel is not targets[-1]
        action = "reopen" if aggregate or prerequisite else step
        path = sources.local_path(root, sources.INDEX + "/projections/" + token + ".json", "projection")
        def verify(observed):
            require(isinstance(observed, dict) and observed.keys() == panel["visible"].keys()
                    and all(isinstance(p, list) and len(p) == 2 and all(type(x) in (float, int) and abs(x) < 1e9 for x in p)
                            and dist(p, panel["visible"][k]) <= 0.5 for k, p in observed.items()),
                    "Observed landmarks disagree with the expected projection")

        if action == "review":
            observed = request.get("observed")
            verify(observed)
        if prerequisite:
            require(path.is_file(), "Review the matching color panel before clay")
        if aggregate:
            require(path.is_file(), "Review every affected panel before assembly (missing review)")
        camera = dict(spec, camera=panel["view"])
        context = dict(session, session=dict(session["session"], timeline=camera))
        guide = dict(jobs[t], finish=panel["finish"], pose=jobs[t]["pose"] + ". Match " + json.dumps(panel, sort_keys=True))
        if panel["finish"] == "clay":
            color = colors[t, panel["view"]]
            ref = sources.local_path(root, sources.INDEX + "/projections/" + color["token"] + ".json", "color")
            require(ref.is_file(), "Review the matching color panel before clay")
            prior = sources.object_record(ref.read_bytes(), "color review")
            require(prior.get("token") == color["token"] and isinstance(prior.get("accepted"), dict),
                    "Stale color review")
            guide["color"] = prior["accepted"]["image"]
            sources.verify_source_image(root, guide["color"], "color companion")
            guide["pose"] += ". Match geometry of color panel " + guide["color"]["sha256"]
            guide["accepted_bounds"] = [prior["accepted"]]
        row = draw_slot(root, context, t, guide, dict(request, action=action), router, load, modules,
                        sources, estimate, token)
        if "accepted" in row:
            accepted = row["accepted"]
            image = accepted["image"]
            require(modules[0].image(root, image, "phase panel", sources)[0]["size"] == canvas,
                    "Phase panel framing changed")
            if action == "review":
                sources.publish_record(path, dict(token=token, accepted=accepted, observed=observed))
            if path.exists():
                check = sources.object_record(path.read_bytes(), "reviewed projection")
                require(check.get("token") == token and check.get("accepted") == accepted,
                        "Phase review changed")
                verify(check.get("observed"))
                panel.update(accepted=accepted, observed=check["observed"], review=sources.file_pin(
                    root, path.relative_to(root).as_posix(), "projection review"))
        if not aggregate and not prerequisite:
            return row
        require("accepted" in panel, "Missing current panel review")
    if step == "manifest":
        limbs = request.get("limbs")
        require(spec["mode"] == "reference" and len(jobs) >= 2 and sources.identifier(request.get("state"))
                and isinstance(limbs, dict) and limbs, "Identify the character state and sparse support schedule")
        anchors = set()
        for name, binding in limbs.items():
            require(sources.identifier(name) and isinstance(binding, dict)
                    and set(binding) == {"side", "chain", "anchor"}
                    and binding["side"] in ("left", "right", "center", "none")
                    and all(sources.identifier(v) for v in binding.values()), "Freeze each anatomical binding")
            anchors.add((binding["side"], binding["chain"], binding["anchor"]))
        require(len(anchors) == len(limbs), "Duplicated limb identity")
        phases = []
        for t, guide in jobs.items():
            pose = request["poses"][t]
            contacts = pose["contacts"]
            require(limbs.keys() <= pose["markers"].keys() and set(contacts) <= limbs.keys()
                    and len(set(contacts)) == len(contacts)
                    and guide["contacts"] == (",".join(sorted(contacts)) or "none"),
                    "Match the ordered support IDs to the contact guide")
            phases.append(dict(time=t, duration=slots[t], guide=guide, contacts=contacts, pose=pose))
        return dict(result, schema=1, session=request["session"], asset=session["session"]["asset"],
                    clip=spec["shot"], layer=spec["layer"], subject=spec["subject"], state=request["state"],
                    duration=str(rational(spec["duration"])), loop=spec["loop"], views=request["views"],
                    limbs=limbs, phases=phases)
    result["sheet"] = load("2d-series").phase_page(root, request.get("output"), panels, sources)
    return result
