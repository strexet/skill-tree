"""Evaluate source, geometry, motion and receiver observations for an ArtWorkshop stage."""
from fractions import Fraction
import json
from math import hypot, isclose, isfinite
from pathlib import Path
import subprocess

LOCK_SECTIONS = {"geometry", "uv", "weights", "rig", "pose", "animation", "material_assignments"}
MOTION_VIEWS = {"left", "right", "underside", "oblique"}
MOTION_SAMPLE_STEP = {"normal": 4, "slow": 1}
MOTION_VIDEO_SUFFIXES = {".mkv", ".mov", ".mp4", ".webm"}
BLEND_POINTS = {"0.25", "0.5", "0.75"}


def named_map(value, names):
    return isinstance(value, dict) and set(value) == set(names)


def number(value):
    try:
        return type(value) in {int, float} and isfinite(value)
    except OverflowError:
        return False


def verified_pin(root, workshop, pin):
    if not named_map(pin, ("path", "sha256")) or not workshop.matches(workshop.SHA, pin["sha256"]):
        return False
    path = workshop.rooted(root, pin["path"])
    return path.is_file() and workshop.file_hash(path) == pin["sha256"]


def phase_plan_valid(plan, states):
    if not named_map(plan, ("limbs", "phases")):
        return False
    limbs, phases = plan["limbs"], plan["phases"]
    if not isinstance(limbs, dict) or not limbs or not isinstance(phases, list):
        return False
    for limb, binding in limbs.items():
        if (not limb.strip() or not named_map(binding, ("side", "chain", "anchor"))
                or not all(isinstance(v, str) and v.strip() for v in binding.values())
                or binding["side"] not in ("left", "right", "center", "none")):
            return False
    if len({tuple(row[k] for k in ("side", "chain", "anchor")) for row in limbs.values()}) != len(limbs):
        return False
    for phase in phases:
        if (not named_map(phase, ("state", "contacts")) or phase["state"] not in states.values()
                or not named_map(phase["contacts"], limbs)
                or not all(type(v) is bool for v in phase["contacts"].values())):
            return False
    return len(phases) == len(set(states.values())) == len({row["state"] for row in phases})


def phase_findings(requirements, observations):
    """Compare every occurrence to the plan, never to the last visible frame."""
    plan = requirements["motion-phases"]
    rows = observations.get("views")
    states = requirements["shot-states"]
    if not named_map(rows, states):
        return ["incomplete-views"]
    failures = []
    for phase in plan["phases"]:
        state = phase["state"]
        shots = [shot for shot, value in states.items() if value == state]
        for limb, binding in plan["limbs"].items():
            visible = False
            for shot in shots:
                row = rows[shot]
                anchors = row.get("anchors") if isinstance(row, dict) else None
                feature = anchors.get(limb) if isinstance(anchors, dict) else None
                if (not named_map(anchors, plan["limbs"]) or row.get("state") != state
                        or not named_map(feature, (*binding, "contact", "visible"))
                        or type(feature["visible"]) is not bool
                        or feature["contact"] is not phase["contacts"][limb]
                        or any(feature[k] != v for k, v in binding.items())):
                    failures.append(f"identity/{limb}/{state}/{shot}")
                else:
                    visible |= feature["visible"]
            if not visible:
                failures.append(f"missing-view/{limb}/{state}/" + ",".join(shots))
    return failures


def consistent_views(shots, expected, observations, minimum=1, phases=None):
    rows = observations.get("views")
    if not named_map(rows, shots):
        return False
    if phases and phase_findings({"shot-states": expected, "motion-phases": phases}, observations):
        return False
    states, bindings = {}, {}
    for shot, row in rows.items():
        if not isinstance(row, dict):
            return False
        state = row.get("state")
        expression = row.get("expression")
        anchors = row.get("anchors")
        if state != expected[shot] or not isinstance(expression, str) or not expression:
            return False
        if not isinstance(anchors, dict) or len(anchors) < minimum:
            return False
        if not phases:
            for limb, feature in anchors.items():
                if (not named_map(feature, {"side", "contact", "anchor"})
                        or feature["side"] not in ("left", "right", "center", "none")
                        or type(feature["contact"]) is not bool
                        or not isinstance(feature["anchor"], str) or not feature["anchor"]):
                    return False
                identity = (feature["side"], feature["anchor"])
                if bindings.setdefault(limb, identity) != identity:
                    return False
        comparable = (expression, None if phases else anchors)
        if states.setdefault(state, comparable) != comparable:
            return False
    return True


def matches_clay(shots, observations, supplied):
    rows = observations.get("pairs")
    if not named_map(rows, shots):
        return {"matched-views": False, "clay-only": False}
    matched, volume = True, True
    for shot, row in rows.items():
        if not named_map(row, ("color", "registered", "texture-like")):
            return {"matched-views": False, "clay-only": False}
        matched &= row["registered"] is True and row["color"] == supplied.get(shot) and row["color"] is not None
        volume &= row["texture-like"] == []
    return {"matched-views": matched, "clay-only": volume}


def protected_form(packet, observations, minimum=0):
    rows = observations.get("protected")
    if not named_map(rows, packet["protected"]) or len(rows) < minimum:
        return False
    expected = packet.get("requirements", {}).get("protected-values", {})
    for name, row in rows.items():
        rule = expected[name]
        if not isinstance(row, dict) or row.get("baseline") != rule["value"] or "candidate" not in row:
            return False
        if "tolerance" in rule:
            baseline, actual, tolerance = rule["value"], row["candidate"], rule["tolerance"]
            if (not all(number(value) for value in (baseline, actual, tolerance))
                    or rule["unit"] not in {"m", "mm", "deg", "px"} or row.get("unit") != rule["unit"]
                    or not 0 <= abs(baseline - actual) <= tolerance):
                return False
        elif rule["value"] is None or type(row["candidate"]) is not type(rule["value"]) or row["candidate"] != rule["value"]:
            return False
    return True


def load_observation(root, workshop, pin):
    if verified_pin(root, workshop, pin):
        return workshop.read_record(workshop.rooted(root, pin["path"]), "stage observation")
    return {}


def reference_symmetry(root, workshop, observations, scope, shots, artifacts, primary):
    record = load_observation(root, workshop, observations.get("neutral-reference-symmetry"))
    if (record.get("kind") != "neutral-reference-symmetry" or record.get("state") != scope["state"]
            or record.get("symmetry_frame") != scope["symmetry_frame"] or record.get("axes") != scope["axes"]
            or record.get("primary") != artifacts[primary]
            or record.get("shots") != {shot: artifacts[shot] for shot in shots}
            or not named_map(record.get("checks"), scope["axes"])):
        return False
    source_digests = {artifacts[shot]["sha256"] for shot in (*shots, primary)}
    for check in record["checks"].values():
        if not named_map(check, {"views", "comparison", "unmatched_landmarks", "unmatched_outline_regions"}):
            return False
        views = check["views"]
        if (not isinstance(views, list) or not views or not all(isinstance(view, str) and view in shots for view in views)
                or len(views) != len(set(views)) or check["unmatched_landmarks"] != []
                or check["unmatched_outline_regions"] != []):
            return False
        comparison = check["comparison"]
        if (comparison not in artifacts.values() or not verified_pin(root, workshop, comparison)
                or comparison["sha256"] in source_digests):
            return False
    return True


def zero_counts(record, names):
    return all(type(record.get(name)) is int and record[name] == 0 for name in names)


def neutral_geometry_symmetry(root, workshop, observations, scope, blend):
    record = load_observation(root, workshop, observations.get("neutral-geometry-symmetry"))
    if (record.get("kind") != "neutral-geometry-symmetry" or record.get("asset_sha256") != blend["sha256"]
            or record.get("scene") != scope["scene"] or record.get("symmetry_frame") != scope["symmetry_frame"]
            or record.get("axes") != scope["axes"]
            or record.get("subjects") != scope["subjects"] or record.get("closed_subjects", []) != scope["closed_subjects"]
            or record.get("passed") is not True
            or not named_map(record.get("checks"), {"bind", "evaluated-neutral"})):
        return False
    for phase in record["checks"].values():
        if (not isinstance(phase, dict) or phase.get("passed") is not True
                or type(phase.get("vertices")) is not int or phase["vertices"] <= 0
                or type(phase.get("faces")) is not int or phase["faces"] <= 0
                or not zero_counts(phase, ("invalid_vertices",))
                or not named_map(phase.get("axes"), scope["axes"])
                or not named_map(phase.get("integrity"), scope["closed_subjects"])):
            return False
        for axis in phase["axes"].values():
            if (not isinstance(axis, dict) or axis.get("passed") is not True
                    or not zero_counts(axis, ("unmatched_vertices", "unmatched_faces", "unmatched_edges"))):
                return False
        for subject in phase["integrity"].values():
            if (not isinstance(subject, dict) or subject.get("passed") is not True or not zero_counts(
                    subject, ("boundary_edges", "nonmanifold_edges", "duplicate_center_vertices", "degenerate_faces"))):
                return False
    return True


def locked_texture(root, workshop, observations, packet, artifacts):
    baseline = load_observation(root, workshop, observations.get("baseline-lock"))
    candidate = load_observation(root, workshop, observations.get("candidate-lock"))
    original_source = packet["supplied"].get("detail", {}).get("blend")
    for record, source in ((baseline, original_source), (candidate, artifacts["blend"])):
        if not source or record.get("source", {}).get("sha256") != source["sha256"]:
            return False
        if (record.get("status") != "passed" or not record.get("blender_build") or
                not named_map(record.get("fingerprints"), LOCK_SECTIONS) or
                not all(workshop.matches(workshop.SHA, value) for value in record["fingerprints"].values())):
            return False
    return (baseline["blender_build"] == candidate["blender_build"]
            and baseline["fingerprints"] == candidate["fingerprints"])


def motion_checks(observations, expected):
    clips = observations.get("clips")
    if not named_map(clips, expected):
        return False
    for name, clip in clips.items():
        if not isinstance(clip, dict):
            return False
        n = clip.get("sample_count")
        if not (type(n) is int and n >= expected[name]["minimum-samples"] and clip.get("between_keys") is True and clip.get("loop_ok") is True):
            return False
        if not all(type(clip.get(key)) is int and clip[key] == 0 for key in ("intersections", "penetrations")):
            return False
        slip, maximum = clip.get("max_slip_m"), expected[name]["max-slip-m"]
        if not (number(slip) and number(maximum) and 0 <= slip <= maximum):
            return False
    return True


def temporal_scope_valid(scope, clips, shots, space="blender"):
    """Validate the frozen coverage for a new live motion attempt."""
    if (not named_map(scope, {"views", "ranges", "rigs", "regions"})
            or not isinstance(scope["views"], dict) or not MOTION_VIEWS <= scope["views"].keys()
            or not all(role.strip() for role in scope["views"])):
        return False
    regions = scope["regions"]
    if (not isinstance(regions, list) or not regions
            or not all(isinstance(region, str) and region.strip() for region in regions)
            or len(set(regions)) != len(regions)):
        return False
    views = list(scope["views"].values())
    if not all(isinstance(view, str) and view in shots for view in views) or len(set(views)) != len(views):
        return False
    if (not named_map(scope["ranges"], clips) or not named_map(scope["rigs"], clips)
            or not all(valid_camera_rig(rig, scope["views"], space) for rig in scope["rigs"].values())):
        return False
    return all(named_map(span, {"start", "end", "fps", "loop"})
               and type(span["start"]) is int and type(span["end"]) is int and span["end"] > span["start"]
               and number(span["fps"]) and span["fps"] > 0 and type(span["loop"]) is bool
               for span in scope["ranges"].values())


def video_timing(path, frames, fps):
    """Decode the captured stream and compare presentation timestamps with the sample grid."""
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "v:0",
             "-show_frames", "-show_entries", "stream=time_base:frame=best_effort_timestamp",
             "-of", "json", str(path)], capture_output=True, timeout=30, check=True)
        if probe.stderr:
            return False
        decoded = json.loads(probe.stdout)
        time_base = Fraction(decoded["streams"][0]["time_base"])
        timestamps = [int(frame["best_effort_timestamp"]) for frame in decoded["frames"]]
        period = 1 / Fraction(str(fps))
        return len(timestamps) == frames and 0 < time_base <= period and all(
            left < right for left, right in zip(timestamps, timestamps[1:])) and all(
            abs((stamp - timestamps[0]) * time_base - index * period) <= time_base
            for index, stamp in enumerate(timestamps))
    except (OSError, ValueError, ArithmeticError, KeyError, IndexError, subprocess.SubprocessError):
        return False


def camera_dot(first, second):
    return sum(a * b for a, b in zip(first, second))


def vector3(value, *, unit=False):
    return (isinstance(value, list) and len(value) == 3 and all(number(v) for v in value)
            and (not unit or isclose(hypot(*value), 1, abs_tol=1e-5)))


def valid_camera_rig(rig, views, space):
    """Use evaluated anatomical directions, independent of parent scale and screen order."""
    if not named_map(rig, ("initial", "cameras")) or not named_map(rig["cameras"], views.values()):
        return False
    frame = rig["initial"]
    if (not named_map(frame, ("space", "pose", "metres-per-unit", "origin", "right", "front", "floor-normal"))
            or frame["space"] != space or not isinstance(frame["pose"], str) or not frame["pose"].strip()
            or not number(frame["metres-per-unit"]) or frame["metres-per-unit"] <= 0
            or not vector3(frame["origin"])):
        return False
    right, front, normal = axes = (frame["right"], frame["front"], frame["floor-normal"])
    if (not all(vector3(axis, unit=True) for axis in axes)
            or any(abs(camera_dot(axis, other)) > 1e-4 for i, axis in enumerate(axes) for other in axes[:i])):
        return False
    directions, names = {}, set()
    for role, shot in views.items():
        camera = rig["cameras"][shot]
        if (not named_map(camera, ("name", "position", "z-axis", "up"))
                or not isinstance(camera["name"], str) or not camera["name"].strip() or camera["name"] in names
                or not vector3(camera["position"]) or not vector3(camera["z-axis"], unit=True)
                or not vector3(camera["up"], unit=True) or abs(camera_dot(camera["up"], camera["z-axis"])) > 1e-4):
            return False
        names.add(camera["name"])
        offset = [(a - b) * frame["metres-per-unit"] for a, b in zip(camera["position"], frame["origin"])]
        distance = hypot(*offset)
        if not isfinite(distance) or distance <= 1e-6:
            return False
        ray = [v / distance for v in offset]
        # Blender looks down local -Z and Unity looks down local +Z.
        aim = camera_dot(ray, camera["z-axis"]) * (1 if space == "blender" else -1)
        if aim < .95 or any(camera_dot(ray, other) > .98 for other in directions.values()):
            return False
        directions[role] = ray
        lateral, depth, height = (camera_dot(ray, axis) for axis in axes)
        if ((role == "left" and lateral > -.9) or (role == "right" and lateral < .9)
                or (role == "front" and depth < .9) or (role == "rear" and depth > -.9)
                or (role == "close" and abs(height) > .85)
                or (role == "underside" and height > -.9)
                or (role == "oblique" and min(abs(lateral), abs(depth)) < .35)):
            return False
    return (camera_dot(directions["left"], directions["right"]) <= -.75
            and all(abs(camera_dot(directions["underside"], directions[side])) <= .75
                    for side in ("left", "right")))


def temporal_media(root, workshop, record, scope, artifacts, *, verify_media, gaps=None):
    """Bind each ordered video capture to the exact animated source and sampling grid."""
    blend = artifacts.get("blend")
    if (record.get("kind") != "temporal-motion-capture" or not blend
            or Path(blend["path"]).suffix.lower() != ".blend" or record.get("blend") != blend
            or not isinstance(record.get("scene"), str) or not record["scene"].strip()
            or record.get("clip") != artifacts["clip"]):
        return False
    return ordered_playback(root, workshop, record.get("clips"), scope, artifacts, verify_media=verify_media, gaps=gaps)


def ordered_playback(root, workshop, sequences, scope, artifacts, *, verify_media, space="blender", gaps=None):
    if not named_map(sequences, scope["ranges"]):
        return False
    used = {artifacts[shot]["sha256"] for shot in scope["views"].values()}
    for clip, rows in sequences.items():
        span = scope["ranges"][clip]
        rig = scope.get("rigs", {}).get(clip)
        if (not valid_camera_rig(rig, scope["views"], space)
                or not named_map(rows, {"action", "fps", "views", "initial"}) or rows["fps"] != span["fps"]
                or rows["initial"] != rig["initial"]):
            return False
        if (not isinstance(rows["action"], str) or not rows["action"].strip()
                or not named_map(rows["views"], scope["views"])):
            return False
        start, end = span["start"] * 4, span["end"] * 4
        coverage = {}
        for role, view in rows["views"].items():
            if not named_map(view, {"shot", *MOTION_SAMPLE_STEP}) or view["shot"] != scope["views"][role]:
                return False
            camera = rig["cameras"][view["shot"]]
            for speed, step in MOTION_SAMPLE_STEP.items():
                capture = view[speed]
                if not named_map(capture, {"video", "ticks", "samples"}) or not isinstance(capture["ticks"], list):
                    return False
                ticks = capture["ticks"]
                if len(ticks) != (end - start) // step + 1 or any(
                        type(tick) is not int or tick != start + index * step for index, tick in enumerate(ticks)):
                    return False
                samples = capture["samples"]
                if not isinstance(samples, list) or len(samples) != len(ticks):
                    return False
                for tick, sample in zip(ticks, samples):
                    if (not named_map(sample, ("camera", "visible")) or sample["camera"] != camera
                            or not isinstance(sample["visible"], list)
                            or not all(isinstance(region, str) and region in scope["regions"]
                                       for region in sample["visible"])):
                        return False
                    coverage.setdefault((speed, tick), set()).update(sample["visible"])
                pin = capture["video"]
                if (pin not in artifacts.values() or not verified_pin(root, workshop, pin)
                        or Path(pin["path"]).suffix.lower() not in MOTION_VIDEO_SUFFIXES or pin["sha256"] in used):
                    return False
                if verify_media and not video_timing(workshop.rooted(root, pin["path"]), len(ticks), span["fps"]):
                    return False
                used.add(pin["sha256"])
        for (speed, tick), visible in coverage.items():
            missing = set(scope["regions"]) - visible
            if missing:
                if gaps is not None:
                    gaps.append(f"complementary-view/{clip}/{speed}/{tick}/" + ",".join(sorted(missing)))
                return False
    return True


def temporal_review(record, scope, capture, require, require_id, *, unity=False):
    """Return blocking findings from independently reviewed continuous playback."""
    clips = record.get("playback")
    require(named_map(clips, scope["ranges"]), "Playback review must cover every required clip")
    rejected = []
    rejected_media = set()
    for clip, views in clips.items():
        require(named_map(views, scope["views"]), "Playback review must cover every required camera")
        span = scope["ranges"][clip]
        for role, speeds in views.items():
            require(named_map(speeds, MOTION_SAMPLE_STEP), "Playback review requires both normal and slow speed")
            for speed, row in speeds.items():
                captured = capture["clips"][clip]["views"][role][speed]
                media = captured["video"]
                require(isinstance(row, dict) and row.get("video") == media
                        and row.get("result") in {"pass", "fail"} and row.get("full_playback") is True
                        and (not span["loop"] or row.get("loop_boundary_reviewed") is True)
                        and isinstance(row.get("observation"), str) and row["observation"].strip(),
                        f"Playback review lacks a current complete observation: {clip}/{role}/{speed}")
                if unity:
                    aspects = row.get("aspects")
                    require(named_map(aspects, {"surface", "trajectory", "contact"})
                            and all(isinstance(note, str) and note.strip() for note in aspects.values()),
                            "Unity playback needs separate surface, trajectory and contact observations")
                if row["result"] == "fail":
                    tick = row.get("tick")
                    require(require_id(row.get("finding")) and type(tick) is int and tick in captured["ticks"]
                            and isinstance(row.get("region"), str) and row["region"].strip(),
                            "A playback finding needs an identity, frame tick and region")
                    rejected.append(row["finding"])
                    rejected_media.add(media["sha256"])
    return rejected, rejected_media


def plant_intervals(contact, span):
    """Split wrapped intervals for overlap checks, retaining one touchdown."""
    limits = ("max-slip-m", "max-penetration-m", "max-hover-m")
    if (not named_map(contact, (*limits, "plants"))
            or not all(number(contact[k]) and contact[k] >= 0 for k in limits)
            or not isinstance(contact["plants"], list) or not contact["plants"]):
        return None
    first, last = 4 * span["start"], 4 * span["end"]
    intervals, occupied, limbs = [], {}, {}
    for plant in contact["plants"]:
        if (not named_map(plant, ("limb", "patch", "surface", "start", "end"))
                or not all(isinstance(plant[k], str) and plant[k].strip() for k in ("limb", "patch", "surface"))
                or not all(type(plant[k]) is int and first <= plant[k] <= last for k in ("start", "end"))):
            return None
        patch, start, end = plant["patch"], plant["start"], plant["end"]
        if limbs.setdefault(patch, plant["limb"]) != plant["limb"] or start == end:
            return None
        ranges = [(start, end)]
        if start > end:
            if not span["loop"]:
                return None
            ranges = [(start, last), (first, end)]
        for lo, hi in ranges:
            for a, b in occupied.setdefault(patch, []):
                if (lo <= b + 1 and hi >= a - 1) or (span["loop"] and
                        ((lo == first and b == last) or (hi == last and a == first))):
                    return None
        occupied[patch].extend(ranges)
        intervals.append((plant, ranges))
    return intervals


def unity_motion_scope(scope, clips, shots):
    fields = {"views", "ranges", "cases", "regions", "rigs"}
    if (not isinstance(scope, dict) or not fields <= set(scope) <= fields | {"blend-holds", "attachments"}
            or not isinstance(scope["cases"], dict)):
        return False
    if "attachments" in scope and (not attachment_spec(scope["attachments"])
                                   or not isinstance(scope.get("views"), dict)
                                   or not GEAR_VIEWS <= scope["views"].keys()):
        return False
    cases = scope["cases"]
    playback = {k: scope[k] for k in ("views", "ranges", "rigs", "regions")}
    if not cases or not temporal_scope_valid(playback, cases, shots, space="unity"):
        return False
    pure = set()
    for name, case in cases.items():
        if (not named_map(case, {"kind", "sequence", "contact"})
                or case["kind"] not in {"clip", "transition", "control", "hold"}
                or not isinstance(case["sequence"], list) or not case["sequence"]
                or not all(isinstance(step, str) and step.strip() for step in case["sequence"])):
            return False
        if case["kind"] == "clip":
            if len(case["sequence"]) != 1:
                return False
            pure.add(case["sequence"][0])
        elif len(case["sequence"]) < 2:
            return False
        contact = case["contact"]
        if isinstance(contact, dict) and "plants" in contact:
            if not plant_intervals(contact, scope["ranges"][name]):
                return False
        elif not (isinstance(contact, dict) and set(contact) in
                  ({"no-plant-reason"}, {"no-plant-reason", "max-penetration-m"})
                  and isinstance(contact["no-plant-reason"], str) and contact["no-plant-reason"].strip()
                  and number(contact.get("max-penetration-m", 0)) and contact.get("max-penetration-m", 0) >= 0):
            return False
    return bool(pure) and set(clips) <= pure and valid_blend_intervals(scope, pure)


def blend_cycles(scope, interval):
    looping_clips = {row["sequence"][0] for case, row in scope["cases"].items()
                     if row["kind"] == "clip" and scope["ranges"][case]["loop"]}
    return tuple(interval[end] in looping_clips for end in ("from", "to"))


def valid_blend_intervals(scope, pure):
    intervals = scope.get("blend-holds", {})
    if not isinstance(intervals, dict):
        return False
    covered = set()
    for name, interval in intervals.items():
        if (not isinstance(name, str) or not name.strip()
                or not named_map(interval, {"basis", "from", "to", "samples"})
                or interval["basis"] not in {"weight", "control"}
                or any(not isinstance(interval[key], str) or interval[key] not in pure for key in ("from", "to"))
                or interval["from"] == interval["to"]):
            return False
        points = interval["samples"]
        if not isinstance(points, dict) or "0.5" not in points or not set(points) <= BLEND_POINTS:
            return False
        looping = any(blend_cycles(scope, interval))
        for case in points.values():
            if not isinstance(case, str) or case in covered:
                return False
            definition = scope["cases"].get(case, {})
            if (definition.get("kind") != "hold" or definition.get("sequence") != [interval["from"], interval["to"]]
                    or scope["ranges"][case]["loop"] is not looping):
                return False
            covered.add(case)
    return covered == {case for case, row in scope["cases"].items() if row["kind"] == "hold"}


def pose_clock_failure(clock, span, views, *, kind="clip"):
    """Match post-skin landmarks against the same camera at each quarter-frame tick."""
    if not named_map(clock, {"seconds", "samples"}):
        return "missing-clock"
    seconds, rows = clock["seconds"], clock["samples"]
    first, last = span["start"] * 4, span["end"] * 4
    if not number(seconds) or seconds <= 0 or span["fps"] <= 0:
        return "duration"
    if kind == "clip" and span["loop"] and not isclose((last-first)/(4*span["fps"]), seconds, abs_tol=.0001):
        return "loop-duration"
    if not isinstance(rows, list) or len(rows) != last-first+1:
        return "missing-samples"
    previous = -1
    for tick, row in enumerate(rows, first):
        if (not isinstance(row, dict) or type(row.get("tick")) is not int or row["tick"] != tick
                or type(row.get("engine")) is not int or row["engine"] <= previous):
            return f"all/{tick}/engine"
        previous = row["engine"]
        # The clock is unwrapped relative to the beginning of this planned interval.
        expected = (tick-first) / (4 * span["fps"]) / seconds
        if not number(expected) or any(not number(row.get(k)) or abs(row[k]-expected) > 1e-4
                                       for k in ("time", "refreshed")):
            return f"all/{tick}/clock"
        if not named_map(row.get("views"), views):
            return f"all/{tick}/missing-camera"
        for role, shot in views.items():
            observation = row["views"][role]
            if (not isinstance(observation, dict) or observation.get("shot") != shot
                    or any(not isinstance(observation.get(k), list) or len(observation[k]) != 2
                           or not all(number(x) and x >= 0 for x in observation[k])
                           for k in ("visible", "projected"))):
                return f"{role}/{tick}/missing-landmark"
    for i, row in enumerate(rows):
        neighbors = [j for j in (i-1, i+1) if 0 <= j < len(rows)]
        if span["loop"] and len(rows) > 2:
            if i == 0:
                neighbors.append(len(rows)-2)
            elif i == len(rows)-1:
                neighbors.append(1)
        for role, observation in row["views"].items():
            x, y = observation["visible"]

            def error(index):
                u, v = rows[index]["views"][role]["projected"]
                return hypot(u-x, v-y)

            current = error(i)
            if any(error(j) <= 2 and error(j)+0.5 < current for j in neighbors):
                return f"{role}/{i+first}/adjacent-pose"
            if current > 2:
                return f"{role}/{i+first}/mismatch"
    return None


GEAR_VIEWS = {"left", "right", "front", "rear", "oblique", "close"}


def attachment_spec(parts):
    limits = {"mm", "degrees", "slide", "depth", "pixels"}
    return isinstance(parts, dict) and bool(parts) and all(
        key.strip() and named_map(spec, limits | {"kind"})
        and spec["kind"] in ("rigid", "articulated", "deforming")
        and all(number(spec[f]) and spec[f] >= 0 for f in limits)
        for key, spec in parts.items())


def attachment_failure(parts, samples):
    """Separate evaluated socket/contact errors from visibility and rendering errors."""
    if not attachment_spec(parts) or not samples:
        return "missing-contract"
    seen = {key: set() for key in parts}
    detail, previous = {}, {}
    for row in samples:
        tick = row["tick"]
        if not named_map(row.get("attachments"), parts):
            return f"coverage/{tick}"
        for key, spec in parts.items():
            value = row["attachments"][key]
            prefix = f"{key}/{tick}/"
            if not isinstance(value, dict) or not named_map(value.get("views"), GEAR_VIEWS):
                return prefix+"coverage"
            lod = value.get("lod")
            if not isinstance(lod, str) or not lod.strip() or detail.setdefault(key, lod) != lod:
                return prefix+"detail"
            for field, failure in (("mm", "rig"), ("degrees", "rig"), ("slide", "sliding"),
                                   ("depth", "penetration")):
                if not number(value.get(field)) or value[field] < 0:
                    return prefix+"measurement"
                if value[field] > spec[field]:
                    return prefix+failure
            visible = 0
            for role, view in value["views"].items():
                if view is None:
                    previous.pop((key, role), None)
                    continue
                if (not named_map(view, {"projected", "visible"})
                        or any(not isinstance(p, list) or len(p) != 2 or not all(number(x) and x >= 0 for x in p)
                               for p in view.values())):
                    return prefix+"coverage/"+role
                seen[key].add(role)
                visible += 1
                residual = tuple(x-y for x, y in zip(view["visible"], view["projected"]))
                prior = previous.get((key, role), residual)
                if (hypot(*residual) > spec["pixels"]
                        or hypot(*(x-y for x, y in zip(residual, prior))) > spec["pixels"]):
                    return prefix+"capture/"+role
                previous[key, role] = residual
            if not visible:
                return prefix+"occluded"
    for key, roles in seen.items():
        if roles != GEAR_VIEWS:
            return f"{key}/coverage/{min(GEAR_VIEWS-roles)}"
    return None


def rendered_clock(root, workshop, clips, clock):
    """Match every slow-frame hash and viewport against the decoded video in the same submission."""
    for role, view in clips["views"].items():
        path = workshop.rooted(root, view["slow"]["video"]["path"])
        try:
            proc = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe",
                                   "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "rgba",
                                   "-f", "framehash", "-hash", "sha256", "pipe:1"],
                                  capture_output=True, timeout=60, check=True, text=True)
            lines = proc.stdout.splitlines()
            width, height = map(int, next(line for line in lines if line.startswith("#dimensions")).split()[-1].split("x"))
            frames = [line.split(",")[-1].strip() for line in lines if not line.startswith("#")]
        except (OSError, ValueError, StopIteration, subprocess.SubprocessError):
            return f"{role}/decode"
        if len(frames) != len(clock["samples"]):
            return f"{role}/coverage"
        for row, frame in zip(clock["samples"], frames):
            obs = row["views"][role]
            def in_frame(points):
                return all(0 <= points[k][0] < width and 0 <= points[k][1] < height
                           for k in ("projected", "visible"))

            if obs.get("rgba_sha256") != frame or not in_frame(obs):
                return f"{role}/{row['tick']}/render"
            for key, part in row.get("attachments", {}).items():
                points = part["views"].get(role)
                if points is not None and not in_frame(points):
                    return f"{role}/{row['tick']}/equipment/{key}"
    return None


def unity_motion_checks(root, workshop, artifacts, observations, packet, *, verify_media):
    scope = packet["requirements"]["unity-motion-review"]
    capture = load_observation(root, workshop, observations.get("unity-motion-capture"))
    evidence = capture.get("checks")
    bound = (capture.get("kind") == "unity-motion-capture" and capture.get("scene") == artifacts["scene"]
             and capture.get("export") == packet["supplied"]["export"]["export"]
             and capture.get("target") == packet["target"] and capture.get("play-mode") is True
             and named_map(evidence, scope["cases"]))
    if not bound:
        return {"unity-motion-capture": False}
    gaps = []
    media = ordered_playback(root, workshop, capture.get("clips"), scope, artifacts,
                             verify_media=verify_media, space="unity", gaps=gaps)
    result = {"unity-motion-capture": True}
    held = {}
    for case, row in evidence.items():
        media = media and (
            isinstance(row, dict) and named_map(row.get("regions"), scope["regions"])
            and all(isinstance(note, str) and note.strip() for note in row["regions"].values())
            and row.get("trace") in artifacts.values() and verified_pin(root, workshop, row.get("trace")))
        if media:
            trace = load_observation(root, workshop, row["trace"])
            media = (trace.get("kind") == "unity-motion-trace" and trace.get("scene") == artifacts["scene"]
                     and trace.get("case") == case)
            if media:
                clock = trace.get("pose-clock")
                if verify_media or clock is not None or "attachments" in scope:
                    fault = pose_clock_failure(clock, scope["ranges"][case], scope["views"],
                                               kind=scope["cases"][case]["kind"])
                    category = "recapture"
                    if not fault and ("attachments" in scope or any("attachments" in r for r in clock["samples"])):
                        fault = attachment_failure(scope.get("attachments"), clock["samples"])
                        if fault:
                            category = "equipment"
                    if not fault and verify_media:
                        fault = rendered_clock(root, workshop, capture["clips"][case], clock)
                    if fault:
                        result[f"unity-{category}-{case}/{fault}"] = False
                        result["unity-motion-capture"] = False
                failure = contact_failure(trace.get("frames"), scope["ranges"][case], scope["cases"][case]["contact"])
                if failure:
                    category, reason, patch, tick = failure
                    if category == "recapture":
                        result["unity-motion-capture"] = False
                    result[f"unity-{category}-{case}/{patch}/{tick}/{reason}"] = False
            held[case] = trace.get("held")
    if not media:
        return {"unity-motion-capture": False, **dict.fromkeys(gaps, False)}
    for interval in scope.get("blend-holds", {}).values():
        for value, case in interval["samples"].items():
            settled = settled_blend(held[case], scope["ranges"][case], float(value),
                                    interval["basis"], blend_cycles(scope, interval))
            if settled is None:
                return {"unity-motion-capture": False}
            result[f"unity-hold-{case}"] = settled
    return result


def settled_blend(record, span, target, basis, cyclic=None):
    """Return None for incomplete evidence and a verdict for a complete hold trace."""
    if cyclic is None:
        cyclic = (span["loop"], span["loop"])
    if not named_map(record, {"basis", "samples"}) or record["basis"] != basis:
        return None
    start, end = 4 * span["start"], 4 * span["end"]
    samples = record["samples"]
    if not isinstance(samples, list) or len(samples) != end - start + 1:
        return None
    phases, values = [], []
    for tick, row in enumerate(samples, start):
        if (not named_map(row, {"tick", "value", "phases"}) or type(row["tick"]) is not int or row["tick"] != tick
                or not number(row["value"])):
            return None
        values.append(row["value"])
        pair = row["phases"]
        if any(cyclic):
            if (not isinstance(pair, list) or len(pair) != 2
                    or any(not (number(phase) if loop else phase is None) for loop, phase in zip(cyclic, pair))):
                return None
            phases.append(pair)
        elif pair is not None:
            return None
    if any(abs(value - target) > .01 for value in values):
        return False
    if not any(cyclic):
        return True
    for loop, track in zip(cyclic, zip(*phases)):
        if loop and (track[-1] - track[0] < 2 - 1e-6
                     or any(not 0 <= cur - prev < 1 for prev, cur in zip(track, track[1:]))):
            return False
    return not all(cyclic) or all(abs((right - left) - (phases[0][1] - phases[0][0])) <= .02
                                  for left, right in phases)


def contact_failure(frames, span, contact):
    """Return a capture gap or a measured motion defect, with patch and tick."""
    first, last = 4 * span["start"], 4 * span["end"]
    intervals = [] if "no-plant-reason" in contact else plant_intervals(contact, span)
    if intervals is None or not isinstance(frames, list):
        return "recapture", "plan-or-trace", "unknown", first
    penetration = contact.get("max-penetration-m", 0)
    for index, tick in enumerate(range(first, last + 1)):
        expected = {plant["patch"]: plant for plant, ranges in intervals
                    if any(lo <= tick <= hi for lo, hi in ranges)}
        frame = frames[index] if index < len(frames) else None
        if (not named_map(frame, {"tick", "support", "floor-clearance-m"})
                or type(frame["tick"]) is not int or frame["tick"] != tick
                or not number(frame["floor-clearance-m"]) or not isinstance(frame["support"], dict)):
            return "recapture", "sample", ",".join(sorted(expected)) or "floor", tick
        current = frame["support"]
        for patch, plant in expected.items():
            if patch not in current:
                return "contact", "missing", patch, tick
            sample = current[patch]
            if (not named_map(sample, ("limb", "surface", "uv-m", "clearance-m"))
                    or not all(isinstance(sample[k], str) and sample[k].strip() for k in ("limb", "surface"))
                    or not isinstance(sample["uv-m"], list) or len(sample["uv-m"]) != 2
                    or not all(map(number, sample["uv-m"])) or not number(sample["clearance-m"])):
                return "recapture", "measurement", patch, tick
            if any(sample[k] != plant[k] for k in ("limb", "surface")):
                return "contact", "wrong-support", patch, tick
            if sample["clearance-m"] > contact["max-hover-m"]:
                return "contact", "hover", patch, tick
            if sample["clearance-m"] < -penetration:
                return "contact", "penetration", patch, tick
        if current.keys() - expected.keys():
            return "contact", "unexpected", min(current.keys() - expected.keys()), tick
        if frame["floor-clearance-m"] < -penetration:
            return "contact", "penetration", "floor", tick
    if len(frames) != last - first + 1:
        return "recapture", "extra-sample", "floor", last + 1
    for plant, ranges in intervals:
        patch = plant["patch"]
        anchor = previous = None
        for lo, hi in ranges:
            for tick in range(lo, hi + 1):
                uv = frames[tick - first]["support"][patch]["uv-m"]
                if anchor is None:
                    anchor = uv
                elif any(hypot(uv[0] - ref[0], uv[1] - ref[1]) > contact["max-slip-m"]
                         for ref in (anchor, previous)):
                    return "contact", "slip", patch, tick
                previous = uv
    return None


def matching_blend_scope(receipt, scope):
    expected = {name: {key: interval[key] for key in ("from", "to", "basis")}
                for name, interval in scope.get("blend-holds", {}).items()}
    return receipt.get("continuous-blends") == expected


def verified_scene(root, workshop, artifacts, observations, packet):
    scene = artifacts["scene"]
    receipt = load_observation(root, workshop, observations.get("scene-receipt"))
    preview = receipt.get("preview")
    controls = receipt.get("controls")
    valid = (Path(scene["path"]).suffix == ".unity" and receipt.get("scene") == scene
             and receipt.get("target") == packet["target"] and receipt.get("opened") is True
             and receipt.get("export") == packet["supplied"]["export"]["export"]
             and verified_pin(root, workshop, preview)
             and preview in [value for name, value in artifacts.items() if name != "scene"]
             and isinstance(receipt.get("open_instructions"), str) and bool(receipt["open_instructions"].strip())
             and isinstance(controls, list) and all(isinstance(row, dict) and isinstance(row.get("name"), str)
                                                    and row["name"].strip() and row.get("verified") is True
                                                    for row in controls)
             and set(packet.get("requirements", {}).get("controls", [])) <= {row["name"] for row in controls})
    return {"playable-scene": valid, "scene-artifacts": valid and receipt.get("unresolved") == []}


def preserved_delivery(root, packet, candidate, report, workshop):
    """Replay inventory differences without touching the receiver."""
    baseline = packet['inputs'].get('receiver-baseline')
    receipt = candidate['artifacts']['delivery']
    try:
        if not (verified_pin(root, workshop, baseline) and verified_pin(root, workshop, receipt)):
            return False
        plan = workshop.read_record(workshop.rooted(root, baseline['path']), 'receiver baseline')
        proof = workshop.read_record(workshop.rooted(root, receipt['path']), 'delivery receipt')
        if (plan.get('target') != packet['target'] or proof.get('target') != packet['target']
                or proof.get('packet') != workshop.digest(packet) or proof.get('attempt') != report['attempt']
                or proof.get('revision') != candidate['revision'] or proof.get('outcome') != 'conflict'):
            return False
        before, destinations = plan['files'], plan['destinations']
        overrides = set(workshop.text_list(plan['overrides'], 'receiver overrides'))
        if not isinstance(before, dict) or not isinstance(destinations, dict):
            return False
        owned = set(destinations)
        workshop.portable_paths(sorted(owned | before.keys()), 'receiver files')
        if (not overrides or not overrides <= before.keys() or overrides & owned
                or not before.keys() - owned - overrides or 'scene' not in destinations.values()
                or not all(workshop.matches(workshop.SHA, value) for value in before.values())):
            return False
        supplied = packet['supplied']['unity']
        installed = before.copy()
        for path, key in destinations.items():
            source = supplied[key]
            if not verified_pin(root, workshop, source):
                return False
            installed[path] = source['sha256']
        events = proof['events']
        steps = ('import', 'repeat', 'edit', 'conflict', 'reset', 'rollback', 'partial', 'recovery')
        if not named_map(events, steps) or before == installed:
            return False
        previous = before
        for step in steps:
            entry = events[step]
            files = entry['files']
            if (not isinstance(files, dict) or not all(workshop.matches(workshop.SHA, v) for v in files.values())
                    or entry['changed'] != workshop.inventory_changes(previous, files)):
                return False
            if step == 'edit':
                # Modify one imported file, with neither its original nor its delivered bytes.
                changed = entry['changed']
                if len(changed) != 1 or changed[0] not in owned or changed[0] not in files:
                    return False
                if files[changed[0]] == before.get(changed[0]):
                    return False
            elif step == 'partial':
                # An interrupted write may leave a prefix of a file or a subset of the import.
                if (not entry['changed'] or files == installed or not set(entry['changed']) <= owned
                        or not set(entry['changed']) <= files.keys()):
                    return False
            else:
                expected = {'conflict': previous, 'rollback': before, 'recovery': before}.get(step, installed)
                if files != expected:
                    return False
            previous = files
        return True
    except (OSError, KeyError, TypeError, ValueError):
        return False


def import_measurements(row, clips, workshop):
    """Validate both observations before applying a component-wise tolerance."""
    def vector(v, n=3):
        return isinstance(v, list) and len(v) == n and all(map(number, v))

    def text(v):
        return isinstance(v, str) and bool(v.strip())

    if not named_map(row, ('unit', 'scale', 'axes', 'pivot', 'dependencies', 'skin', 'bones', 'clips')):
        return False
    axes, deps, bones = row['axes'], row['dependencies'], row['bones']
    if not (number(row['unit']) and row['unit'] > 0 and vector(row['scale']) and min(row['scale']) > 0
            and vector(row['pivot']) and isinstance(axes, list) and len(axes) == 3
            and all(a in ('X', 'Y', 'Z', '-X', '-Y', '-Z') for a in axes)
            and {a[-1] for a in axes} == set('XYZ')
            and isinstance(deps, dict) and all(text(k) and workshop.matches(workshop.SHA, v) for k, v in deps.items())
            and isinstance(bones, dict) and named_map(row['clips'], clips)):
        return False
    if row['skin'] is not None and not (bones and workshop.matches(workshop.SHA, row['skin'])):
        return False
    paths = set()
    for name, binding in bones.items():
        if not (text(name) and named_map(binding, ('path', 'bind')) and text(binding['path'])
                and binding['path'] not in paths and vector(binding['bind'], 16)):
            return False
        paths.add(binding['path'])
    for clip in row['clips'].values():
        if not (named_map(clip, ('duration', 'events', 'samples')) and number(clip['duration'])
                and clip['duration'] > 0 and isinstance(clip['events'], list)
                and isinstance(clip['samples'], list) and len(clip['samples']) >= 3):
            return False
        for event in clip['events']:
            if not (named_map(event, ('time', 'name')) and text(event['name']) and number(event['time'])
                    and 0 <= event['time'] <= clip['duration']):
                return False
        times = []
        for sample in clip['samples']:
            if not (named_map(sample, ('time', 'root', 'pose')) and number(sample['time'])
                    and vector(sample['root']) and named_map(sample['pose'], bones)
                    and all(vector(m, 16) for m in sample['pose'].values())):
                return False
            times.append(sample['time'])
        if times != sorted(set(times)) or times[0] != 0 or times[-1] != clip['duration']:
            return False
    return True


def import_parity(left, right):
    if isinstance(left, dict):
        return (isinstance(right, dict) and left.keys() == right.keys()
                and all(import_parity(v, right[k]) for k, v in left.items()))
    if isinstance(left, list):
        return (isinstance(right, list) and len(left) == len(right)
                and all(import_parity(a, b) for a, b in zip(left, right)))
    if number(left):
        return number(right) and abs(left-right) <= .00001
    return left == right


def control_import(root, packet, artifact, report, workshop):
    receipt = load_observation(root, workshop, report.get('observations', {}).get('round-trip'))
    scope = packet.get('export-inputs')
    if not (scope and receipt.get('attempt') == report['attempt'] and receipt.get('inputs') == scope
            and receipt.get('export') == artifact
            and all(isinstance(receipt.get(k), str) and receipt[k].strip() for k in ('exporter', 'importer'))
            and verified_pin(root, workshop, receipt.get('settings'))):
        return False
    source = load_observation(root, workshop, receipt.get('source'))
    control = load_observation(root, workshop, receipt.get('control'))
    if (source.get('inputs') != scope or source.get('exporter') != receipt['exporter']
            or control.get('export') != artifact or control.get('settings') != receipt['settings']
            or control.get('importer') != receipt['importer'] or receipt['source'] == receipt['control']):
        return False
    a, b = source.get('measured'), control.get('measured')
    return (all(import_measurements(row, scope['clips'], workshop) for row in (a, b))
            and a['unit'] == b['unit'] and import_parity(a, b))


def evaluate(root, stage, packet, candidate, report, workshop, *, verify_media=True):
    """Evaluate measured or reviewed records from the named producer and exact stage."""
    observations = report.get("observations", {})
    if not isinstance(observations, dict):
        raise ValueError("Stage observations must be an object")
    artifacts = candidate["artifacts"]
    scope = packet.get("requirements", {}).get("neutral-symmetry", {})
    symmetry = {}
    if scope.get("kind") == "mirrored":
        if stage in {"references", "clay"}:
            primary = "color" if stage == "references" else "clay"
            symmetry["neutral-reference-symmetry"] = reference_symmetry(root, workshop, observations, scope,
                                                                       packet["shots"], artifacts, primary)
        elif stage in {"blockout", "detail"}:
            symmetry["neutral-geometry-symmetry"] = neutral_geometry_symmetry(root, workshop, observations, scope,
                                                                             artifacts["blend"])
    managed = packet.get("validation-rules", {}).get("rules", {})
    requirements = packet.get("requirements", {})
    phases = requirements.get("motion-phases")
    if phases and stage in {"references", "clay"}:
        for failure in phase_findings(requirements, observations):
            symmetry["motion-" + failure] = False
    if stage == "references":
        if "consistent-views" not in managed:
            symmetry["consistent-views"] = consistent_views(packet["shots"], packet["requirements"]["shot-states"],
                                                            observations, phases=phases)
        return symmetry
    if stage == "clay":
        return {**matches_clay(packet["shots"], observations, packet["supplied"]["references"]), **symmetry}
    if stage in {"blockout", "detail"}:
        if "protected-form" not in managed:
            symmetry["protected-form"] = protected_form(packet, observations)
        return symmetry
    if stage == "texture":
        return {"surface-only": locked_texture(root, workshop, observations, packet, artifacts)}
    if stage == "motion":
        results = {"continuous-motion": motion_checks(observations, packet["requirements"]["clips"])}
        temporal = packet["requirements"].get("temporal-review")
        if temporal is not None:
            capture = load_observation(root, workshop, observations.get("temporal-motion-capture"))
            gaps = []
            results["temporal-motion-capture"] = temporal_media(
                root, workshop, capture, temporal, artifacts, verify_media=verify_media, gaps=gaps)
            results.update(dict.fromkeys(gaps, False))
        return results
    if stage == "export":
        return {"round-trip": control_import(root, packet, artifacts["export"], report, workshop)}
    if stage == "unity":
        result = verified_scene(root, workshop, artifacts, observations, packet)
        if "unity-motion-review" in packet["requirements"]:
            result.update(unity_motion_checks(root, workshop, artifacts, observations, packet, verify_media=verify_media))
            if verify_media:
                receipt = load_observation(root, workshop, observations.get("scene-receipt"))
                result["unity-blend-scope"] = matching_blend_scope(receipt, packet["requirements"]["unity-motion-review"])
        elif verify_media:
            receipt = load_observation(root, workshop, observations.get("scene-receipt"))
            result["unity-animation-scope"] = receipt.get("animated") is False
        return result
    if stage == "delivery":
        return {"preserved-overrides": preserved_delivery(root, packet, candidate, report, workshop)}
    raise ValueError(f"No observation policy for {stage}")


def biological_bind_lengths(packet, record, tolerance):
    """Compare planned anatomical coverage and lengths with the admitted detail source."""
    source = packet["supplied"].get("detail", {}).get("blend")
    segments = packet["requirements"]["bone-segments"]
    lengths = record.get("rest-lengths-m")
    if (source is None or record.get("kind") != "biological-bind-lengths" or record.get("source") != source
            or not named_map(lengths, (spec["bone"] for spec in segments.values()))):
        return False
    for segment in segments.values():
        actual = lengths[segment["bone"]]
        if (not number(actual) or actual <= 0
                or abs(actual - segment["bind-length-m"]) > tolerance):
            return False
    return True


def biological_lengths(root, workshop, packet, artifacts, record, observations, tolerance):
    """Check exact clip coverage and two evaluated length observations per segment."""
    requirements = packet["requirements"]
    segments = requirements["bone-segments"]
    ranges = requirements["temporal-review"]["ranges"]
    clips = record.get("clips")
    if (record.get("kind") != "biological-segment-lengths"
            or any(name not in artifacts or record.get(name) != artifacts[name] for name in ("blend", "clip"))
            or record.get("segments") != segments or not named_map(clips, ranges)):
        return False
    capture = load_observation(root, workshop, observations.get("temporal-motion-capture"))
    if (not named_map(capture.get("clips"), ranges) or not isinstance(capture.get("scene"), str)
            or not capture["scene"].strip() or record.get("scene") != capture["scene"]):
        return False
    allowed = {tuple(pair) for pair in packet["validation-rules"]["motion-exceptions"]}
    for clip, row in clips.items():
        span = ranges[clip]
        first, last = 4 * span["start"], 4 * span["end"]
        recorded_clip = capture["clips"][clip]
        if (not isinstance(recorded_clip, dict) or not named_map(row, ("action", "samples"))
                or not isinstance(row["action"], str) or not row["action"].strip()
                or row["action"] != recorded_clip.get("action")):
            return False
        samples = row["samples"]
        if not isinstance(samples, list) or len(samples) != last - first + 1:
            return False
        for tick, sample in enumerate(samples, first):
            if (not named_map(sample, ("tick", "lengths")) or type(sample["tick"]) is not int
                    or sample["tick"] != tick or not named_map(sample["lengths"], segments)):
                return False
            for segment, values in sample["lengths"].items():
                if not named_map(values, ("joint-m", "bone-m")) or any(
                        not number(value) or value <= 0 for value in values.values()):
                    return False
                if (clip, segment) not in allowed:
                    baseline = segments[segment]["bind-length-m"]
                    if any(abs(value - baseline) > tolerance for value in values.values()):
                        return False
    return True


def evaluate_managed(root, packet, candidate, report, workshop):
    """Evaluate enabled definitions against candidate-bound evidence."""
    observations = report.get("observations", {})
    artifacts = candidate["artifacts"]
    outcomes, pins = {}, {}
    for name, row in packet["validation-rules"]["rules"].items():
        outcome = {"severity": row["severity"], "definition-revision": row["definition-revision"],
                   "result": "disabled"}
        outcomes[name] = outcome
        if not row["enabled"]:
            continue
        evidence = row["evidence"]
        outcome["evidence"] = {"technical": candidate["technical"]}
        records = {}
        ready = all(key in artifacts for key in evidence.get("artifacts", ()))
        ready &= all(key in observations for key in evidence.get("observations", ()))
        for key in evidence.get("observation-pins", ()):
            pin = observations.get(key)
            try:
                record = load_observation(root, workshop, pin)
            except (OSError, ValueError):
                record = {}
            if record:
                records[key] = record
                outcome["evidence"][key] = pins[key] = pin
            else:
                ready = False
        passed = False
        parameters = row["parameters"]
        if ready and name == "consistent-views":
            passed = consistent_views(packet["shots"], packet["requirements"]["shot-states"], observations,
                                      parameters["minimum-anchors"], packet["requirements"].get("motion-phases"))
        elif ready and name == "protected-form":
            passed = protected_form(packet, observations, parameters["minimum-features"])
        elif ready and name == "biological-segment-lengths":
            tolerance = parameters["numerical-error-m"]
            passed = (biological_bind_lengths(packet, records["bone-bind-lengths"], tolerance)
                      and biological_lengths(root, workshop, packet, artifacts, records["bone-lengths"],
                                             observations, tolerance))
        outcome["result"] = "pass" if passed else "fail"
    return outcomes, pins


def unity_job(root, request, objects, workshop):
    require = workshop.require
    require(set(request) == {'schema', 'step', 'intent', 'version', 'packages', 'dependencies',
                             'destination', 'incoming', 'resolve'}, 'Provide a complete Unity edit')
    intent = request['intent']
    require(isinstance(intent, dict) and intent.get('step', 'plan') == 'plan', 'Supply Unity placement intent')
    plan = objects.operate(root, intent, scene=True)
    require(len(plan['edits']) == 1, 'Select one Unity edit')
    edit = plan['edits'][0]
    require(edit['exact'] and edit['action'] != 'rearrange', 'Select one exact Unity action')
    source = plan['source']['path']
    destination = request['destination']
    require(all(objects.text(p) and p.startswith('Assets/') and p.endswith('.unity')
                and workshop.rooted(root, p).is_relative_to(root/'Assets') for p in (source, destination))
            and not (root/destination).exists() and not (root/(destination+'.meta')).exists(),
            'Choose a new isolated scene destination')
    require(isinstance(request['dependencies'], list) and request['dependencies'], 'Pin prefab dependencies')
    require(request['version']['path'] == 'ProjectSettings/ProjectVersion.txt'
            and request['packages']['path'] == 'Packages/manifest.json', 'Identify the receiving Unity project')
    pins = [plan['source'], request['version'], request['packages'], *request['dependencies']]
    for pin in pins:
        objects.pinned(root, pin, 'project dependency')
    editor = (root/pins[1]['path']).read_text().splitlines()[0]
    require(editor.startswith('m_EditorVersion: '), 'Pin an exact Unity editor')
    incoming = objects.names(request['incoming'])
    require(incoming == objects.names(request['resolve']) and (not incoming or edit['action'] in ('delete', 'replace')),
            'Resolve all consumers before removal')
    job = dict(action=edit['action'], occurrence=edit['id'], donor=edit.get('with'), destination=destination,
               pins=pins, editor=editor.split()[1], origin=edit['origin'], target=edit.get('target'),
               resolve=sorted(incoming), plan=plan['digest'])
    payload = json.dumps(job, sort_keys=True, separators=(',', ':'))
    return dict(job, payload=payload, digest=workshop.sha256(payload.encode()).hexdigest())


def garment_plan(pieces, workshop):
    require = workshop.require
    require(isinstance(pieces, dict) and pieces, "Identify each garment")
    for name, spec in pieces.items():
        require(workshop.matches(workshop.ID, name) and named_map(spec, ("baseline", "pins", "free"))
                and spec["baseline"] in ("fixed", "skinned"), "Describe the garment baseline")
        zones = []
        for field in ("pins", "free"):
            names = spec[field]
            require(isinstance(names, list) and all(workshop.matches(workshop.ID, s) for s in names),
                    "Name the garment regions")
            zones.extend(names)
        require(spec["pins"] and len(set(zones)) == len(zones), "Garment regions must be disjoint")
    return pieces


def garment_target(target, require):
    keys = ("hardware", "visible", "budget_ms")
    require(isinstance(target, dict) and set(target) <= set(keys), "Unknown Player target field")
    if target.get("hardware") is not None:
        require(isinstance(target["hardware"], str) and target["hardware"].strip(), "Identify target hardware")
    if target.get("visible") is not None:
        require(type(target["visible"]) is int and target["visible"] > 0, "Invalid visible count")
    if target.get("budget_ms") is not None:
        require(number(target["budget_ms"]) and target["budget_ms"] > 0, "Invalid frame budget")
    return [k for k in keys if target.get(k) is None]


def garment_regions(name, spec, inputs, constraints, require):
    count = constraints.get("vertices")
    require(constraints.get("piece") == name and constraints.get("garment") == spec
            and constraints.get("mesh") == inputs["mesh"] and constraints.get("separate") is True
            and type(count) is int and count >= 3, "Use a separate matching garment mesh")
    distances = constraints.get("max_distances_m")
    require(isinstance(distances, list) and len(distances) == count, "Specify maximum movement per vertex")
    seen = set()
    for field in ("pins", "free"):
        regions = constraints.get(field)
        require(named_map(regions, spec[field]), "Bind every garment region")
        for indices in regions.values():
            require(isinstance(indices, list) and indices, "Empty garment region")
            for i in indices:
                require(type(i) is int and 0 <= i < count and i not in seen, "Invalid or repeated garment vertex")
                require(number(distances[i]) and (distances[i] == 0 if field == "pins" else distances[i] > 0),
                        "Pin fixed vertices and bound the free region")
                seen.add(i)
    require(len(seen) == count, "Unassigned garment vertices")
    body = constraints.get("colliders")
    require(isinstance(body, list) and body and all(named_map(c, ("path", "kind"))
            and isinstance(c["path"], str) and c["path"].strip() and c["kind"] == "capsule" for c in body)
            and len({c["path"] for c in body}) == len(body), "Assign explicit body capsules")


def particle_clearance(particles, a, b, radius):
    """Minimum signed point-to-capsule distance in mm and corresponding vertex."""
    direction = [y-x for x, y in zip(a, b)]
    norm = sum(x*x for x in direction)

    def distance(point):
        delta = [x-y for x, y in zip(point, a)]
        t = sum(x*y for x, y in zip(delta, direction))/norm if norm else 0
        t = max(0, min(1, t))
        return 1000*(hypot(*(x-t*y for x, y in zip(delta, direction)))-radius)

    return min((distance(p), i) for i, p in enumerate(particles))


def garment_clearance(take, constraints, depths, require):
    geometry = take.get("geometry")
    names = [c["path"] for c in constraints["colliders"]]
    require(isinstance(geometry, list) and len(geometry) == len(depths), "Capture every garment sample")

    def point(p):
        return isinstance(p, list) and len(p) == 3 and all(number(x) and abs(x) < 1e9 for x in p)

    worst = None
    for frame, (row, reported) in enumerate(zip(geometry, depths), take["first"]):
        require(isinstance(row, dict) and type(row.get("frame")) is int and row["frame"] == frame
                and named_map(row.get("capsules"), names) and isinstance(row.get("particles"), list)
                and len(row["particles"]) == constraints["vertices"] and all(map(point, row["particles"])),
                f"Match garment geometry at frame {frame}")
        minimum = None
        for name, capsule in row["capsules"].items():
            require(isinstance(capsule, list) and len(capsule) == 3 and point(capsule[0]) and point(capsule[1])
                    and number(capsule[2]) and 0 < capsule[2] < 1e9, f"Invalid capsule {name}")
            mm, index = particle_clearance(row["particles"], *capsule)
            minimum = mm if minimum is None else min(minimum, mm)
            if worst is None or mm < worst["clearance_mm"]:
                worst = dict(clearance_mm=mm, particle=index, collider=name, frame=frame,
                             seconds=(frame-take["first"])/take["fps"])
        require(abs(reported-max(0, -minimum)) <= .001, f"Correct penetration depth at frame {frame}")
    return worst


def garment_trial(name, spec, trial, read, keep, require, verify):
    require(bool(spec["free"]) and isinstance(trial, dict)
            and {"inputs", "takes"} <= trial.keys() <= {"inputs", "takes", "review", "target", "players"},
            "Only a separate free garment can enter a paired study")
    inputs = trial["inputs"]
    require(named_map(inputs, ("mesh", "motion", "scene", "camera", "constraints", "export")), "Match all study inputs")
    for pin in inputs.values():
        keep(pin)
    constraints = read(inputs["constraints"])
    garment_regions(name, spec, inputs, constraints, require)
    baseline = spec["baseline"]
    modes = (baseline, "cloth")
    takes = trial["takes"]
    require(named_map(takes, modes), "Compare the baseline and Cloth")
    stats, clocks, captures = {}, set(), set()
    baseline_body = None
    for mode in modes:
        take = read(takes[mode])
        samples = take["samples"]
        require(take["mode"] == mode and take["inputs"] == inputs and isinstance(take["editor"], str)
                and take["editor"].strip() and type(take["first"]) is int and take["first"] >= 0
                and number(take["fps"]) and take["fps"] >= 24 and isinstance(samples, list)
                and len(samples) >= 24, "Unmatched garment playback")
        require(take.get("host") == "PlayMode", "Require matched Play Mode captures")
        clocks.add((take["editor"], take["fps"], take["first"], len(samples)))
        keep(take["capture"])
        verify(take["capture"], len(samples), take["fps"])
        captures.add(take["capture"]["sha256"])
        require(all(isinstance(row, list) and len(row) == 4 and all(number(x) and x >= 0 for x in row)
                    for row in samples), "Record pin error, drape, penetration and motion in mm")
        pin, drape, depth, step = zip(*samples)
        require(number(sum(drape)), "Invalid garment displacement")
        worst = garment_clearance(take, constraints, depth, require)
        body = [frame["capsules"] for frame in take["geometry"]]
        if baseline_body is None:
            baseline_body = body
        else:
            require(len(body) == len(baseline_body) and all(
                abs(x-y) <= 1e-6 for first, second in zip(baseline_body, body) for key in first
                for x, y in zip([*first[key][0], *first[key][1], first[key][2]],
                                [*second[key][0], *second[key][1], second[key][2]])),
                "Match the world body trajectory in both takes")
        stats[mode] = dict(pin_mm=max(pin), drape_mm=sum(drape)/len(drape), depth_mm=max(0, -worst["clearance_mm"]),
                           worst=worst,
                           step_mm=max(step))
    require(len(clocks) == 1 and len(captures) == 2, "Match clocks and capture both garment versions")
    target = trial.get("target", {})
    missing = garment_target(target, require)
    result = dict(choice=baseline, fallback=baseline, measurements=stats, missing=missing)
    preferred = False
    if "review" in trial:
        review = read(trial["review"])
        require(review["takes"] == takes and isinstance(review["reviewer"], str) and review["reviewer"].strip()
                and review["preference"] in modes, "Review both current garment captures")
        preferred = review["preference"] == "cloth"
    if "players" in trial:
        require(not missing and named_map(trial["players"], modes), "Match both Player builds to a defined target")
        builds, costs = set(), {}
        for mode in modes:
            player = read(trial["players"][mode])
            frames = player["frames_ms"]
            require(player["mode"] == mode and player["inputs"] == inputs and player["host"] == "Player"
                    and player["target"] == target and type(player["warmup"]) is int and player["warmup"] >= 120
                    and isinstance(frames, list) and len(frames) >= 120 and all(number(x) and x > 0 for x in frames),
                    "Require warmed Player samples at the target count")
            garment_target(player["target"], require)
            keep(player["build"])
            builds.add(player["build"]["sha256"])
            costs[mode] = sorted(frames)[(95*len(frames)-1)//100]
        require(len(builds) == 2, "Use distinct Player builds")
        result.update(p95_ms=costs, delta_ms=costs["cloth"]-costs[baseline])
    sim = stats["cloth"]
    if any(row["pin_mm"] > 2 or row["depth_mm"] > 2 + 1e-9 or row["step_mm"] > 100 for row in stats.values()):
        reason = "unstable"
    elif not preferred or sim["drape_mm"] <= stats[baseline]["drape_mm"]:
        reason = "awaiting-review" if "review" not in trial else "no-benefit"
    elif missing:
        reason = "awaiting-target"
    elif "players" not in trial:
        reason = "awaiting-player"
    elif costs["cloth"] > target["budget_ms"]:
        reason = "over-budget"
    else:
        reason = "qualified"
        result["choice"] = "cloth"
    return dict(result, reason=reason)


def cloth_study(root, request, objects, workshop, *, verify_media=True):
    """Reopen all per-piece evidence. The returned pins participate in stage freshness."""
    require = workshop.require
    require(named_map(request, ("schema", "step", "garments", "trials")) and request["step"] == "cloth"
            and request["schema"] == 1, "Supply the garment plan and trials")
    plan = garment_plan(request["garments"], workshop)
    trials = request["trials"]
    require(isinstance(trials, dict) and trials.keys() <= plan.keys(), "Unknown garment")
    pins, pieces = {}, {}

    def keep(pin):
        require(verified_pin(root, workshop, pin), "Missing or stale garment evidence")
        pins["garment-" + str(len(pins))] = pin

    def read(pin):
        keep(pin)
        return workshop.read_record(workshop.rooted(root, pin["path"]), "garment evidence")

    def verify(pin, frames, fps):
        if verify_media:
            path = workshop.rooted(root, pin["path"])
            require(path.suffix.lower() in MOTION_VIDEO_SUFFIXES and video_timing(path, frames, fps),
                    "Decode both garment recordings on the measured clock")

    for name, spec in plan.items():
        if name in trials:
            pieces[name] = garment_trial(name, spec, trials[name], read, keep, require, verify)
        else:
            pieces[name] = dict(choice=spec["baseline"], fallback=spec["baseline"],
                                reason="awaiting-mesh" if spec["free"] else "fitted")
    return dict(schema=1, pieces=pieces, evidence=pins)


def cloth_operation(root, request, objects, workshop):
    payload = dict(request)
    fixture = payload.pop("fixture", False)
    workshop.require(type(fixture) is bool, "Declare the study origin")
    return dict(cloth_study(root, payload, objects, workshop, verify_media=not fixture), fixture=fixture)


OBJECT_OPERATIONS = {'unity': unity_job, 'cloth': cloth_operation}


def vegetation_overlap(bounds, center, axes):
    """Closed world envelope versus an oriented obstacle, including grazing."""
    def dot(u, v):
        return sum(a*b for a, b in zip(u, v))

    def cross(a, b):
        return tuple(a[i-2]*b[i-1]-a[i-1]*b[i-2] for i in range(3))

    world = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
    extent = [(b-a)/2 for a, b in zip(bounds, bounds[3:])]
    delta = [a+r-c for a, r, c in zip(bounds, extent, center)]
    for axis in (*world, *axes, *(cross(a, b) for a in axes for b in world)):
        radius = sum(abs(dot(axis, v)) for v in axes) + sum(abs(x)*r for x, r in zip(axis, extent))
        if abs(dot(axis, delta)) > radius + 1e-9:
            return False
    return True


def canopy_anchor(group):
    apex = group.get("apexXZ")
    return isinstance(apex, list) and len(apex) == 2 and all(map(number, apex))


def vegetation_issue(rows):
    """Run after identity and grouping checks, first on proposed then reopened geometry."""
    def valid(box):
        return (isinstance(box, list) and len(box) == 6 and all(map(number, box))
                and all(x < y for x, y in zip(box, box[3:])))

    def matches(a, b):
        return valid(a) and valid(b) and all(abs(x-y) <= 1e-5 for x, y in zip(a, b))

    trunks = {r["id"]: [(r["bounds"][i]+r["bounds"][i+3])/2 for i in (0, 2)]
              for r in rows if r["role"] == "trunk"}
    obstacles = []
    for row in rows:
        if row["role"] not in ("obstacle", "rock", "lamp"):
            continue
        box = row["bounds"]
        half = [(b-a)/2 for a, b in zip(box, box[3:])]
        center = [a+r for a, r in zip(box, half)]
        axes = row.get("axes", [[half[i] if i == j else 0 for j in range(3)] for i in range(3)])
        if (not valid(box) or not isinstance(axes, list) or len(axes) != 3
                or not all(isinstance(v, list) and len(v) == 3 and all(map(number, v))
                           and hypot(*v) > 0 for v in axes)
                or any(abs(sum(x*y for x, y in zip(u, v))) > 1e-5*hypot(*u)*hypot(*v)
                       for i, u in enumerate(axes) for v in axes[:i])
                or any(abs(sum(map(abs, column))-r) > 1e-5 for column, r in zip(zip(*axes), half))):
            return f"unsupported obstacle {row['id']}"
        obstacles.append((row["id"], center, axes))

    for row in rows:
        key, role = row["id"], row["role"]
        if role not in ("trunk", "canopy", "lamp"):
            continue
        if not isinstance(row.get("reason"), str) or not row["reason"].strip() or row.get("support") is not True:
            return f"restore placement reason and support {key}"
        if not matches(row["bounds"], row.get("proxy")):
            return f"review changed proxy proportions or spacing {key}"
        if role == "lamp":
            continue
        volumes = [(key, row["bounds"])]
        if role == "canopy":
            groups = row.get("groups")
            if (not isinstance(groups, list) or len(groups) != len(row["trunks"])
                    or not all(isinstance(g, dict) and valid(g.get("bounds")) for g in groups)):
                return f"unsupported canopy groups {key}"
            volumes = [(name, g["bounds"]) for name, g in zip(row["trunks"], groups)]
            for (tree, box), group in zip(volumes, groups):
                if not canopy_anchor(group):
                    return f"check canopy anchor {tree}"
                x, z = group["apexXZ"]
                candidates = [name for name, (tx, tz) in trunks.items() if hypot(x-tx, z-tz) <= 1e-5]
                if candidates != [tree] or not (box[0] <= x <= box[3] and box[2] <= z <= box[5]):
                    return f"check canopy anchor {tree}"
            union = [(min if i < 3 else max)(b[i] for _, b in volumes) for i in range(6)]
            if not matches(union, row["bounds"]):
                return f"incomplete canopy {key}"
        for tree, box in volumes:
            for obstacle, center, axes in obstacles:
                if vegetation_overlap(box, center, axes):
                    return f"review {role} {tree} against {obstacle}"
    return None


def location_issue(plan, reopened=None, probes=None):
    """Compare final world-space records keyed by local scene and prefab IDs."""
    def index(rows):
        if not isinstance(rows, list) or not rows:
            return "missing inventory"
        result, trunks = {}, []
        for row in rows:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                                    for k in ("id", "role", "mesh")):
                return "missing instance"
            key, box = row["id"], row.get("bounds")
            if row["role"] not in ("ground", "nonblocking", "rock", "obstacle", "trunk", "canopy", "lamp"):
                return f"unknown role {key}"
            if key in result:
                return f"duplicate {key}"
            if (not isinstance(box, list) or len(box) != 6 or not all(map(number, box))
                    or any(a > b for a, b in zip(box, box[3:]))):
                return f"invalid bounds {key}"
            result[key] = row
            if row["role"] == "canopy":
                group = row.get("trunks")
                if (not isinstance(group, list) or not group or not all(isinstance(g, str) for g in group)
                        or not all(type(row.get(k)) is int and row[k] > 0 for k in ("tiers", "perTier", "vertices"))
                        or row["vertices"] != len(group)*row["tiers"]*row["perTier"]):
                    return f"tree grouping {key}"
                trunks.extend(group)
        if sorted(trunks) != sorted(k for k, v in result.items() if v["role"] == "trunk"):
            return "tree identity"
        return result

    expected = index(plan)
    if isinstance(expected, str):
        return expected
    if reopened is None:
        return None
    actual = index(reopened)
    if isinstance(actual, str):
        return actual
    if actual.keys() != expected.keys():
        return "missing or extra instance"
    for key, row in expected.items():
        current = actual[key]
        if any(row.get(k) != current.get(k) for k in ("role", "mesh", "tiers", "perTier", "vertices", "trunks", "axes", "proxy", "reason")):
            return f"changed instance {key}"
        if any(abs(a-b) > 1e-5 for a, b in zip(row["bounds"], current["bounds"])):
            return f"changed bounds {key}"
        if row["role"] == "canopy":
            groups = row.get("groups", []), current.get("groups", [])
            if (not all(isinstance(group, list) for group in groups) or len(groups[0]) != len(groups[1])
                    or not all(isinstance(g, dict) and isinstance(g.get("bounds"), list)
                               and len(g["bounds"]) == 6 and all(map(number, g["bounds"]))
                               for group in groups for g in group)):
                return f"invalid canopy bounds {key}"
            for tree, old, new in zip(row["trunks"], *groups):
                if any(abs(a-b) > 1e-5 for a, b in zip(old["bounds"], new["bounds"])):
                    return f"changed group bounds {tree}"
                if (not canopy_anchor(old) or not canopy_anchor(new)
                        or hypot(*(x-y for x, y in zip(old["apexXZ"], new["apexXZ"]))) > 1e-5):
                    return f"changed canopy anchor {tree}"
    rocks = {k for k, v in actual.items() if v["role"] in ("rock", "obstacle")}
    for key, row in actual.items():
        if row["role"] == "lamp":
            checks = probes.get(key) if isinstance(probes, dict) else None
            if not named_map(checks, rocks) or any(v is not True for v in checks.values()):
                return f"lamp visibility or clearance {key}"
    return None


def layout(root, request, objects, workshop):
    require = workshop.require
    host = request.get('host')
    require(host in ('blender', 'unity'), 'Choose an authoring host')
    intent = request.get('intent')
    require(isinstance(intent, dict) and intent.get('step', 'plan') == 'plan', 'Supply a placement intent')
    plan = objects.operate(root, intent, scene=True)
    edits = plan['edits']
    require(all(e['action'] == 'rearrange' and e['exact'] for e in edits)
            and {e['id'] for e in edits} == {e['with'] for e in edits}, 'Resolve missing participants')
    units = request.get('units_per_meter')
    require(type(units) in (float, int) and 0 < units < 1e9, 'Declare host units per meter')
    anchors = {item['id']: item['anchor'] for item in plan['objects']}
    placements = []
    for edit in sorted(edits, key=lambda e: e['id']):
        placements.append(dict(occurrence=edit['id'], origin=edit['origin'], target=edit['target']))
        anchors[edit['id']] = edit['target']
    require(len({tuple(point) for point in anchors.values()}) == len(anchors), 'Conflicting final occupancy')
    suffix = '.blend' if host == 'blender' else '.unity'
    destination = request['destination']
    path = workshop.rooted(root, destination)
    require(plan['source']['path'].endswith(suffix) and destination.endswith(suffix)
            and destination.startswith('workshop-local/' if host == 'blender' else 'Assets/'),
            'Select an isolated host destination')
    pins = [plan['source']]
    editor = None
    if host == 'unity':
        for name in ('ProjectSettings/ProjectVersion.txt', 'Packages/manifest.json'):
            pins.append(dict(path=name, sha256=workshop.file_hash(workshop.rooted(root, name))))
        editor = (root/pins[1]['path']).read_text().splitlines()[0].split()[1]
        require(request.get('dependencies'), 'Pin scene dependencies')
        for pin in request['dependencies']:
            objects.pinned(root, pin)
            pins.append(pin)
    data = dict(action='layout', host=host, up='Z' if host == 'blender' else 'Y', units=units,
                editor=editor, pins=pins, placements=placements, destination=destination, revision=plan['revision'])
    if host == 'unity':
        issue = location_issue(request.get('inventory'))
        require(issue is None, issue or 'Check inventory')
        issue = vegetation_issue(request['inventory'])
        require(issue is None, issue or 'Check vegetation')
        data['inventory'] = request['inventory']
        # JsonUtility cannot read a nested numeric array.
        data['oriented'] = [dict(id=row['id'], vectors=[v for axis in row['axes'] for v in axis])
                            for row in data['inventory'] if row['role'] in ('rock', 'obstacle', 'lamp')
                            and 'axes' in row]
    payload = json.dumps(data, sort_keys=True, separators=(',', ':'))
    fingerprint = workshop.sha256(payload.encode()).hexdigest()
    require(request.get('reviewed', fingerprint) == fingerprint, 'Review stale layout')
    issues = []
    if 'observations' in request:
        obs = request['observations']
        objects.pinned(root, request.get('candidate'), 'saved candidate')
        if request['candidate']['path'] != destination or request.get('reviewed') != fingerprint:
            issues.append('review')
        if host == 'unity':
            issue = location_issue(data['inventory'], obs.get('inventory') or [], obs.get('lamps'))
            if not issue:
                issue = vegetation_issue(obs['inventory'])
            if issue or obs.get('scene') != request['candidate']:
                issues.append(issue or 'stale inventory')
        for key in ('support', 'clearance', 'navigation', 'visibility', 'shadows', 'reflections'):
            if obs.get(key) is not True:
                issues.append(key)
        if obs.get('baked') not in ('current', 'dynamic'):
            issues.append('rebake')
        if obs.get('method') not in ('simulation', 'surface-probes'):
            issues.append('physical inspection')
        if type(obs.get('penetration')) not in (int, float) or obs['penetration'] != 0:
            issues.append('penetration')
    else:
        require(not path.exists(), 'Choose a new layout scene')
        issues.append('inspect saved layout')
    return dict(data, digest=fingerprint, payload=payload, ready=not issues, issues=issues, promoted=False)


OBJECT_OPERATIONS['layout'] = layout


def scene_study(root, request, objects, workshop):
    """Check study coverage and artifact identity without granting native approval."""
    require = workshop.require
    cases = request.get('cases')
    required = {(host, action) for host in ('blender', 'unity')
                for action in ('move', 'copy', 'delete', 'replace', 'rearrange')}
    require(isinstance(cases, list) and all(isinstance(row, dict) for row in cases)
            and required <= {(row.get('host'), row.get('action')) for row in cases}, 'Missing host or action coverage')
    for row in cases:
        require(objects.text(row.get('version')), 'Record the actual host version')
        for field in ('source', 'candidate', 'restored', 'original_view', 'result_view', 'restored_view', 'evidence'):
            objects.pinned(root, row.get(field), field)
        require(row['source']['path'] != row['candidate']['path']
                and row['source']['sha256'] == row['restored']['sha256'], 'Source recovery failed')
        if row.get('origin') != 'fixture':
            suffix = '.blend' if row['host'] == 'blender' else '.unity'
            require(row.get('origin') == row['host'] and all(row[name]['path'].endswith(suffix)
                    for name in ('source', 'candidate')), 'Bind native artifacts to the matching host')
            for name in ('original_view', 'result_view', 'restored_view'):
                require((root/row[name]['path']).read_bytes().startswith(b'\x89PNG\r\n\x1a\n'), 'Supply PNG views')
    controls = request.get('controls')
    require(isinstance(controls, dict) and controls.keys() == {'attachment', 'consumer', 'shared', 'collision',
            'bake', 'interruption'}, 'Retain six negative controls')
    for key, pin in controls.items():
        objects.pinned(root, pin, key)
    for field in ('playback', 'play_mode', 'stale_view', 'rebaked_view'):
        objects.pinned(root, request.get(field), field)
    require(all(type(request.get(k)) is int and request[k] > 0 for k in ('simulation_steps', 'contacts')),
            'Observe physics after simulation')
    require(request['stale_view']['sha256'] != request['rebaked_view']['sha256'], 'Inspect lighting after rebake')
    return dict(cases=len(cases), coverage=True, native=False, required='Independent host observation',
                device_performance=None, digest=workshop.digest(request))


OBJECT_OPERATIONS['study'] = scene_study


def movement(root, workshop, request, resolve):
    """Review supplied target-specific playback observations without advancing a stage."""
    require = workshop.require
    def seconds(value):
        try:
            return Fraction(str(value))
        except (ZeroDivisionError, ValueError) as error:
            raise ValueError("Invalid playback time") from error

    clips, previous = request.get("clips"), request.get("previous", {})
    captures = request.get("captures")
    require(isinstance(clips, dict) and clips and isinstance(previous, dict), "Select clip revisions")
    require(captures is None or named_map(captures, clips), "Incomplete clip coverage")
    revisions, expectations = {}, {}
    for key, clip in clips.items():
        require(key.strip() and verified_pin(root, workshop, clip["source"]), "Missing clip source")
        require(isinstance(clip["subject"], str) and clip["subject"].strip(), "Name the character")
        cues = {}
        if "brief" in clip:
            brief = resolve(clip["brief"])
            require(brief["selection"]["subject"]["id"] == clip["subject"], "Wrong movement subject")
            cues = {k: row["value"] for k, row in brief["motion"].items()}
        expectations[key] = cues
        revisions[key] = workshop.digest([key, clip, cues])
        targets, samples = clip["targets"], clip["samples"]
        require(named_map(targets, ("authored", "imported")), "Supply both target mappings")
        require(isinstance(samples, list) and samples, "Choose timed phases")
        if captures is not None:
            require(named_map(captures[key], targets), "Missing authored or imported capture")
        for host, rig in targets.items():
            require(isinstance(rig, dict) and rig and all(isinstance(v, str) and v.strip() for v in rig.values())
                    and len({v.strip().casefold() for v in rig.values()}) == len(rig), "Ambiguous target mapping")
            actual = None
            if captures is not None:
                pin = captures[key][host]
                require(verified_pin(root, workshop, pin), "Stale playback capture")
                data = workshop.read_record(workshop.rooted(root, pin["path"]), "playback")
                require(data["host"] == host and data["clip"] == key and data["revision"] == revisions[key],
                        "Wrong playback revision, clip or target")
                actual = data["samples"]
                require(isinstance(actual, list) and len(actual) == len(samples), "Incomplete phase evidence")
            prior = -1
            for i, phase in enumerate(samples):
                time = seconds(phase["time"])
                require(time > prior and time >= 0 and isinstance(phase["phase"], str) and phase["phase"].strip(),
                        "Select ordered nonnegative phase times")
                prior = time
                contacts = phase["contacts"]
                require(isinstance(contacts, list) and len(set(contacts)) == len(contacts) and
                        set(contacts) <= rig.keys(), "Missing contact mapping")
                grip = cues.get("grip", phase.get("grip"))
                anchor = None
                if phase.get("prop"):
                    require(grip in ("left", "right") and grip + "-hand" in rig,
                            "Resolve grip and prop anchor mapping")
                    require(phase.get("grip", grip) == grip, "Conflicting grip constraint")
                    anchor = rig[grip + "-hand"]
                if "gait" in cues:
                    require({"left-foot", "right-foot"} <= rig.keys(), "Resolve the anatomical gait mapping")
                if actual is None:
                    continue
                row = actual[i]
                require(row["phase"] == phase["phase"] and seconds(row["time"]) == time,
                        "Wrong playback phase or time")
                require(row.get("observed") == cues and row["contacts"] == [rig[k] for k in contacts],
                        f"Check movement and contacts for {host} {key} at {time}")
                require(row.get("prop") == phase.get("prop") and row.get("anchor") == anchor,
                        f"Wrong prop anchor for {host} {key} at {time}")
    reopen = sorted(k for k in previous.keys() | revisions.keys() if previous.get(k) != revisions.get(k))
    return dict(status="planned" if captures is None else "checked", revisions=revisions,
                expectations=expectations, reopen=reopen, native=False)


def render_review(root, request, workshop, load):
    """Review supplied captures independently of native stage advancement."""
    require = workshop.require

    def read(pin, label):
        require(verified_pin(root, workshop, pin), f"Missing or changed {label}")
        return workshop.read_record(workshop.rooted(root, pin["path"]), label)

    trace = read(request["capture"], "render capture")
    host, case, seq = trace["host"], trace["case"], request["sequence"]
    require(host in ("blender", "unity") and case in (["clip"] if host == "blender" else
            ["clip", "held-blend", "transition", "interruption"]), "Unknown capture case")
    require(verified_pin(root, workshop, trace["scene"]), "Stale scene")
    require(trace["camera"] == seq["view"] and trace["shot"] == seq["shot"] and request["order"] == trace["order"]
            and isinstance(trace["action"], str) and trace["action"].strip(), "Wrong camera, order or action")
    seconds = load("2d-animation").rational
    speed, rate = seconds(trace["speed"]), seconds(trace["base_rate"])
    require(speed in (1, Fraction(1, 4)) and rate == seconds(seq["rate"]), "Check playback speed and rate")
    samples = trace["samples"]
    require(isinstance(samples, list) and len(samples) == len(seq["frames"]) and samples, "Incomplete capture")
    for i, (sample, frame) in enumerate(zip(samples, seq["frames"])):
        require(sample["image"] == frame["image"] and seconds(sample["time"]) == seconds(frame["time"])
                and seconds(sample["scene_frame"]) == i*speed, "Wrong scene sample, time or image")
    stages = ["reference", "authored", "baked"] + (["runtime"] if host == "unity" else [])
    checks = trace["checks"]
    require(named_map(checks, stages), "Missing stage results")
    first = None
    for stage in stages:
        evidence = read(checks[stage], stage)
        require(evidence["stage"] == stage and all(evidence[k] == trace[k] for k in
                ("scene", "order", "case", "action", "speed", "camera", "shot", "host")), "Wrong stage evidence")
        results = evidence["results"]
        require(named_map(results, ("contacts", "geometry", "skin", "rig", "blends", "controls"))
                and all(v in ("pass", "fail") for v in results.values()), "Incomplete stage checks")
        if "fail" in results.values() and first is None:
            first = stage
    playback = {k: request[k] for k in ("author", "packet", "order", "sequence", "visual", "clip") if k in request}
    playback.update(action="review", render_capture=request["capture"],
                    render_label=f'{host} {case} {trace["action"]} at {speed} speed')
    report = load("2d-tracks").inspect(root, playback, None, load, load("2d-sources"))
    if first is None and (report["technical"] != "pass" or report["visual"]["status"] == "failed"):
        first = "recapture"
    report["presentation"] = first is None and report["presentation"]
    report.update(technical="pass" if report["presentation"] else "blocked", return_to=first,
                  native=False, recapture=first is not None, owner="unreviewed")
    return report


def physics_playback(root, job, objects, workshop):
    """Compare reopened scenes at aligned simulation steps against a reviewed actor map."""
    from math import dist
    require = workshop.require
    for key in ('source', 'candidate', 'capture'):
        objects.pinned(root, job.get(key), key)
    raw = (root/job['capture']['path']).read_bytes()
    require(workshop.sha256(raw).hexdigest() == job['capture']['sha256'], 'Refresh changed capture')
    data = json.loads(raw)
    require(isinstance(data, dict) and data.get('playMode') is True, 'Record actual Play Mode evidence')
    dt, tolerance = objects.vector([job.get('dt'), job.get('tolerance')], 2, 'simulation limits')
    require(dt > 0 and tolerance >= 0 and objects.text(job.get('version')) and objects.text(job.get('action'))
            and all(data.get(k) == job[k] for k in ('source', 'candidate', 'version', 'dt', 'action'))
            and job['source']['path'] != job['candidate']['path'], 'Refresh scene and simulation identity')
    steps = job.get('steps')
    require(isinstance(steps, list) and len(steps) >= 3 and all(type(s) is int and s >= 0 for s in steps)
            and sorted(set(steps)) == steps, 'Specify ordered simulation steps')
    origins, actors, consumers = (job.get(k) for k in ('origins', 'actors', 'links'))
    require(all(isinstance(m, dict) and m and all(map(objects.text, m)) for m in (origins, actors, consumers))
            and all(map(objects.text, consumers.values())), 'Review rigs and consumers')
    for pos in origins.values():
        objects.vector(pos, 3, 'origin')
    for actor in actors.values():
        require(isinstance(actor, dict) and objects.text(actor.get('from')) and actor['from'] in origins,
                'Identify the original rig')
        objects.vector(actor.get('root'), 3, 'placement')
    added, removed = actors.keys()-origins.keys(), origins.keys()-actors.keys()
    moved = {k for k in origins.keys() & actors.keys() if origins[k] != actors[k]['root']}
    action = job['action']
    require(all(actors[k]['from'] == k for k in origins.keys() & actors.keys())
            and (len(added), len(removed)) == {'move': (0, 0), 'rearrange': (0, 0), 'copy': (1, 0),
                'delete': (0, 1), 'replace': (1, 1)}.get(action)
            and (len(moved) >= 2 if action == 'rearrange' else len(moved) == int(action == 'move')),
            'Reconcile the edit and surviving actors')

    def frames(run, role):
        require(isinstance(run, dict) and run.get('scene') == job[role], 'Refresh reopened scene identity')
        rows = run.get('frames')
        require(isinstance(rows, list) and all(isinstance(row, dict) and type(row.get('step')) is int
                for row in rows) and [r['step'] for r in rows] == steps, 'Match simulation steps')
        for row in rows:
            require(all(isinstance(row.get(k), dict) for k in ('links', 'rigs', 'unrelated')),
                    'Capture links, actors and unchanged neighbors')
        return rows

    before = frames(data.get('before'), 'source')
    restored = frames(data.get('restored'), 'source')
    require(isinstance(data.get('trials'), list) and len(data['trials']) >= 2, 'Repeat Play Mode playback')
    trials = [frames(run, 'candidate') for run in data['trials']]
    issues, maximum = [], 0.
    positions = ('root', 'limb', 'attachment')
    bindings = ('joint', 'link', 'target')
    for i, original in enumerate(before):
        require(original['rigs'].keys() == origins.keys() and original['links'].keys() == consumers.keys()
                and original['unrelated'] and all(map(objects.text, original['links'].values())),
                'Capture the entire baseline')
        for k, body in original['rigs'].items():
            require(isinstance(body, dict) and all(objects.text(body.get(f)) and body[f] != 'null' for f in bindings)
                    and body.get('contact') is True, 'Establish constrained rigs and stable support')
            for field in positions:
                objects.vector(body.get(field), 3, field)
            require(dist(body['root'], origins[k]) <= tolerance, 'Check original root placement')
        for run, row in [('restore', restored[i]), *[(str(j), rows[i]) for j, rows in enumerate(trials)]]:
            restore = run == 'restore'

            def issue(name, field):
                issues.append(dict(run=run, object=name, step=steps[i], field=field))

            def compare(name, field, actual, expected):
                nonlocal maximum
                if actual is None:
                    issue(name, field)
                    return
                error = dist(objects.vector(actual, 3, field), expected)
                maximum = max(maximum, error)
                if error > tolerance:
                    issue(name, field)

            for field, expected in [('links', original['links'] if restore else consumers),
                                    ('unrelated', original['unrelated'])]:
                for name in sorted(row[field].keys() | expected.keys()):
                    if name not in expected or name not in row[field]:
                        issue(name, field)
                    elif field == 'links':
                        if row[field][name] != expected[name]:
                            issue(name, field)
                    else:
                        compare(name, field, row[field][name], objects.vector(expected[name], 3, field))
            expected = origins if restore else actors
            for name in sorted(row['rigs'].keys() | expected.keys()):
                body = row['rigs'].get(name)
                if name not in expected or not isinstance(body, dict):
                    issue(name, 'rig')
                    continue
                ref = original['rigs'][name if restore else actors[name]['from']]
                for field in bindings:
                    if body.get(field) != ref[field]:
                        issue(name, field)
                if body.get('contact') is not True:
                    issue(name, 'contact')
                for field in positions:
                    value = ref[field] if restore or field != 'root' else actors[name]['root']
                    compare(name, field, body.get(field), value)
                    if not restore and run != '0':
                        first = trials[0][i]['rigs'].get(name)
                        if isinstance(first, dict) and first.get(field) is not None:
                            compare(name, 'repeat-'+field, body.get(field), first[field])
    for name in origins:
        require(any(row['rigs'][name]['limb'] != before[0]['rigs'][name]['limb'] for row in before[1:]),
                'Capture animated limb motion')
    return dict(verified=not issues, issues=issues, action=action, version=data['version'], steps=steps,
                capture=job['capture'], trials=len(trials), maxDrift=maximum, tolerance=tolerance, promoted=False)


OBJECT_OPERATIONS['physics'] = physics_playback


def neutral_fit(targets, measured):
    """Only a measured surface separation can disambiguate a projected overlap."""
    if not named_map(measured, targets):
        return "inspect missing body or equipment"
    for part, shots in targets.items():
        if not named_map(measured[part], shots):
            return f"inspect missing calibration for {part}"
        for shot, target in shots.items():
            row = measured[part][shot]
            if (not isinstance(row, dict) or row.get("target") != target
                    or type(row.get("overlap")) is not bool
                    or not all(number(row.get(k)) for k in ("mount_mm", "clearance_mm"))):
                return f"inspect depth and references for {part}/{shot}"
            if abs(row["mount_mm"]) > .01:
                return f"restore mount on {part}/{shot}"
            if row["clearance_mm"] < 0:
                return f"collision outside mount on {part}/{shot}"
    return None


def verify_assembly(root, attempt, artifacts, observations, workshop, read_pin, load_pins, fixture):
    """Verify local part receipts and the actual assembled object observations together."""
    require = workshop.require
    spec = attempt["packet"]["assembly"]
    pins = {"assembly": observations.get("assembly")}
    report = read_pin(root, pins["assembly"], "assembly")
    require(report.get("origin") in ({"fixture", "blender"} if fixture else {"blender"})
            and report.get("attempt") == attempt["id"] and report.get("blend") == artifacts["blend"]
            and named_map(report.get("objects"), spec["objects"]) and named_map(report.get("views"), spec["views"])
            and named_map(report.get("results"), attempt["components"]), "Restore the complete current assembly")

    def matched(a, b):
        return (isinstance(a, list) and len(a) == len(b)
                and all(number(x) and abs(x-y) <= 1e-5 for x, y in zip(a, b)))

    meshes, identities = {}, set()
    for i, (name, child) in enumerate(attempt["components"].items()):
        result_pin = report["results"][name]
        receipt = read_pin(root, result_pin, "component-result")
        mesh = receipt.get("mesh")
        require(receipt.get("component") == name and receipt.get("job") == child["id"]
                and isinstance(mesh, str) and mesh.strip() and mesh not in meshes.values()
                and matched(receipt.get("size"), spec["sizes"][name]), f"Stale, merged or resized model {name}")
        pins[f"result-{i}"] = result_pin
        pins[f"model-{i}"] = receipt.get("model")
        if "provider-operation" in child:
            operation = child["provider-operation"]
            require(receipt.get("glb") == operation["artifacts"]["glb"]
                    and receipt.get("request_sha256") == operation["request_sha256"]
                    and receipt.get("task_id") == operation["task_id"], f"Wrong external model for {name}")
        meshes[name] = mesh
    load_pins(root, pins)
    for name, expected in spec["objects"].items():
        row = report["objects"][name]
        key = expected["component"]
        require(named_map(row, {*expected, "object", "mesh", "job", "size", "contact"})
                and all(row[k] == expected[k] for k in ("component", "layer", "parent"))
                and type(row["layer"]) is int and row["mesh"] == meshes[key]
                and row["job"] == attempt["components"][key]["id"]
                and isinstance(row["object"], str) and row["object"].strip() and row["object"] not in identities
                and matched(row["size"], spec["sizes"][key]) and matched(row["position"], expected["position"])
                and matched(row["contact"], expected["position"]) and number(row["yaw"])
                and abs((row["yaw"] - expected["yaw"] + 180) % 360 - 180) <= 1e-4,
                f"Resolve placement, contact, layer or mount on {name}")
        identities.add(row["object"])
    if "neutral-fit" in spec:
        issue = neutral_fit(spec["neutral-fit"], report.get("neutral-fit"))
        require(issue is None, issue or "Inspect neutral fit")
    for shot, view in spec["views"].items():
        require(shot in artifacts and report["views"][shot] == dict(view, render=artifacts[shot]),
                f"Restore matching assembly observations for {shot}")
    return pins
