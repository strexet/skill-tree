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
    sources.verify_source_image(root, pin, "animation session")
    saved = sources.object_record(sources.file_path(root, pin["path"], "animation session").read_bytes(), "session")
    result = router(root, {}, "animate", saved)
    sources.require("animation" in result and result == saved, "A frozen animation timeline is required")
    return result
