"""Time-domain checks on observed projected positions, in camera-corrected pixels."""
from math import dist, hypot, isfinite

LIMITS = dict(speed=42, acceleration=350, direction=6, attachment=2, slide=1, drift=2, seam=16)


def diff(a, b, dt=1):
    return [(x-y)/float(dt) for x, y in zip(a, b)]


def events(seq, key, index):
    return {e["kind"] for e in seq.get("events", []) if e["index"] == index and e.get("track") in (key, None)}


def motion(seq, rows, report, times, end, rate, session, sources, finding):
    frames, issues = seq["frames"], report["findings"]
    report.update(depth="unverified", gaps=[], limits={}, units=dict(speed="px/s", acceleration="px/s²",
                  direction="px/s", attachment="px", slide="px", drift="px", seam="px/s"))
    sparse = seq.get("sparse") or (session and session["session"]["timeline"]["mode"] == "reference")
    for i, t in enumerate(times):
        stop = times[i+1] if i+1 < len(times) else end
        if sparse or stop - t > 1/rate:
            report["gaps"].append([str(t), str(stop)])
            issues.append(finding(seq, "unobserved", None, i, min(i+1, len(times)-1), "unresolved", stop=str(stop)))
    for key, spec in seq["identities"].items():
        limits = LIMITS | seq.get("limits", {}).get(key, {})
        sources.require(limits.keys() == LIMITS.keys() and all(type(x) in (float, int) and isfinite(x) and x >= 0
                        for x in limits.values()), "Invalid motion limits")
        report["limits"][key] = dict(shot=seq["shot"], thresholds=limits)

        def measure(metric, value, a, b):
            if value > limits[metric]:
                issues.append(finding(seq, metric, key, a, b, value=value,
                                      threshold=limits[metric], units=report["units"][metric]))

        points, ground = [], []
        for i, frame in enumerate(frames):
            obs = rows[i].get(key)
            scale = frame.get("scale", 1)
            sources.require(all(isinstance(frame[k], list) and len(frame[k]) == 2 and
                            all(type(n) in (int, float) and isfinite(n) for n in frame[k]) for k in ("camera", "root"))
                            and type(scale) in (int, float) and isfinite(scale) and scale > 0, "Invalid transforms")
            world = diff(obs["xy"], frame["camera"], scale) if obs and obs["visible"] else None
            ground.append(world)
            points.append(diff(world, frame["root"]) if world else None)
        velocity = previous_dt = anchor = offset = planted = contact = None
        for i, pos in enumerate(points):
            flags = events(seq, key, i)
            parent_id = rows[i].get(key, {}).get("attachment")
            if parent_id in rows[i]:
                flags |= events(seq, parent_id, i) & {"turn", "impact", "pivot", "hold"}
            if pos is None or flags & {"cut", "transfer"}:
                velocity = anchor = offset = planted = contact = None
                if pos is None:
                    report["gaps"].append(dict(track=key, time=str(times[i])))
                    continue
            obs = rows[i][key]
            if anchor is None or flags & {"pivot", "impact", "turn"}:
                anchor = i
            if spec.get("stationary") or "target" in obs:
                target = obs.get("target", points[anchor])
                sources.require(len(target) == 2 and all(isfinite(x) for x in target), "Invalid target")
                measure("drift", dist(pos, target), anchor, i)
            parent = rows[i].get(obs["attachment"])
            if parent and parent["visible"]:
                delta = diff(obs["xy"], parent["xy"], frames[i].get("scale", 1))
                if offset is None or flags & {"turn", "pivot"}:
                    offset = (i, delta)
                measure("attachment", dist(delta, offset[1]), offset[0], i)
            current = obs.get("contact")
            if contact and contact != current and not flags & {"release", "impact", "pivot"}:
                issues.append(finding(seq, "contact", key, i-1, i, expected=contact, observed=current))
            if current:
                if contact != current or "pivot" in flags:
                    planted = i
                measure("slide", dist(ground[i], ground[planted]), planted, i)
            contact = current
            if i == 0 or points[i-1] is None or flags & {"cut", "impact", "pivot", "turn", "transfer"}:
                velocity = None
                continue
            dt = times[i]-times[i-1]
            v = diff(pos, points[i-1], dt)
            measure("speed", hypot(*v), i-1, i)
            if velocity is not None and not flags & {"hold", "ease"}:
                measure("acceleration", dist(v, velocity) / float((dt+previous_dt)/2), i-2, i)
                if sum(x*y for x, y in zip(v, velocity)) < 0:
                    measure("direction", min(hypot(*v), hypot(*velocity)), i-1, i)
            velocity, previous_dt = (None if "hold" in flags else v), dt
        if not seq["loop"] or "cut" in events(seq, key, 0):
            continue
        last = len(points)-1
        if last < 2 or any(points[j] is None for j in (0, 1, -2, -1)):
            issues.append(finding(seq, "unobserved-seam", key, last, 0, "unresolved"))
            continue
        wrap = diff(points[0], points[-1], end-times[-1])
        measure("speed", hypot(*wrap), last, 0)
        incoming = diff(points[-1], points[-2], times[-1]-times[-2])
        outgoing = diff(points[1], points[0], times[1]-times[0])
        if not events(seq, key, 0) & {"impact", "pivot", "hold"}:
            measure("seam", max(dist(incoming, wrap), dist(wrap, outgoing), dist(incoming, outgoing)), last, 0)
