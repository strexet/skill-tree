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


def pixel(image, x, y):
    mode = image["pixel_format"]
    n = {"gray": 1, "ya8": 2, "rgb24": 3, "rgba": 4}[mode]
    start = n * (y*image["size"][0] + x)
    raw = image["pixels"][start:start+n]
    if n < 3:
        return (raw[0],)*3 + (raw[-1] if n == 2 else 255,)
    return (*raw[:3], raw[3] if n == 4 else 255)


def crop(image, box):
    x, y, r, b = box
    if not (0 <= x < r <= image["size"][0] and 0 <= y < b <= image["size"][1]):
        raise ValueError("Measured region outside decoded frame")
    w, h = r-x, b-y
    return [pixel(image, x+(2*i+1)*w//32, y+(2*j+1)*h//32) for j in range(16) for i in range(16)]


def sprite_coverage(root, frame, image, images, sources):
    """Compare every alpha sample against a pinned foreground coverage pass."""
    _, matte = images.image(root, frame["foreground"], "foreground", sources)
    sources.require(matte["size"] == image["size"] and matte["pixel_format"] == "gray"
                    and image["pixel_format"] in ("rgba", "ya8"), "Match a grayscale matte to an alpha sprite")
    coverage = matte["pixels"]
    sources.require(0 in coverage and any(coverage), "Require foreground and transparent background")
    stride = 4 if image["pixel_format"] == "rgba" else 2
    sources.require(coverage == image["pixels"][stride-1::stride], "Sprite alpha differs from foreground coverage")
    return coverage


def background(frame, row, image, coverage=None):
    w, h = image["size"]
    ox, oy = frame["camera"]
    scale = frame.get("scale", 1)
    boxes = [o["region"] for o in row.values() if o["visible"]]
    result = {}
    for j in range(min(h, 32)):
        for i in range(min(w, 32)):
            x = round(i*max(w/32, 1)*scale + ox)
            y = round(j*max(h/32, 1)*scale + oy)
            if (0 <= x < w and 0 <= y < h
                    and (coverage is None or coverage[y*w+x] == 0)
                    and not any(l <= x < r and t <= y < b for l, t, r, b in boxes)):
                result[i, j] = pixel(image, x, y)
    return result


def compare_regions(a, b, flags):
    old, new = a["pixels"], b["pixels"]
    alpha = sum(abs(x[3]-y[3]) for x, y in zip(old, new))/256
    color = [max(abs(x[j]*x[3]-y[j]*y[3])/255 for j in range(3)) for x, y in zip(old, new)]
    change = sum(color)/256
    # Short-lived intent raises only the corresponding tolerance.
    soft = bool(flags & {"blur", "stylization"})
    brightness = 85 if "light" in flags else 74 if soft else 25
    if alpha > (80 if soft else 16):
        yield "alpha", alpha, 80 if soft else 16
    if change > brightness:
        yield "appearance", change, brightness
    fraction = sum(d > max(brightness, 48) for d in color)/256
    if fraction > (.45 if soft else .12):
        yield "marking", fraction, .45 if soft else .12
    ratio = max(abs(x/y-1) for x, y in zip(a["size"], b["size"]))
    tolerance = 2 if flags & {"perspective", "turn", "stylization", "blur"} else .35
    if ratio > tolerance:
        yield "shape", ratio, tolerance


def appearance(root, seq, rows, report, images, sources, finding, *, sprites=False):
    frames, issues = seq["frames"], report["findings"]
    baseline, previous, cache = {}, {}, {}
    backdrop = initial = last_pixels = None
    for i, (frame, row) in enumerate(zip(frames, rows)):
        pin = frame["image"]
        if pin["sha256"] not in cache:
            _, decoded = images.image(root, pin, "frame", sources)
            if sum(len(x["pixels"]) for x in cache.values()) + len(decoded["pixels"]) > 64*1024**2:
                cache.clear()
            cache[pin["sha256"]] = decoded
        image = cache[pin["sha256"]]
        flags = events(seq, None, i)
        if flags & {"cut", "layer"}:
            previous.clear()
            baseline.clear()
            initial = backdrop = None
        moving = False
        for key, obs in row.items():
            intent = events(seq, key, i)
            if not obs["visible"] or obs.get("aligned") is False:
                issues.append(finding(seq, "alignment", key, i, i, "unresolved"))
                previous.pop(key, None)
                continue
            box = obs["region"]
            current = dict(index=i, pixels=crop(image, box), box=box, xy=obs["xy"], flags=intent,
                           size=[(box[j+2]-box[j])/frame.get("scale", 1) for j in (0, 1)])
            if intent & {"cut", "layer"}:
                previous.pop(key, None)
                baseline.pop(key, None)
            old = previous.get(key)
            if old and "hold" not in intent and (old["xy"] != obs["xy"] or "motion" in intent):
                moving = True
            for other in (old, baseline.get(key)):
                if not other:
                    continue
                for kind, value, limit in compare_regions(other, current, intent | other["flags"]):
                    issues.append(finding(seq, kind, key, other["index"], i, crops=[other["box"], box],
                                          value=value, threshold=limit))
                if old is baseline.get(key):
                    break
            baseline.setdefault(key, current)
            previous[key] = current
        if moving and image["pixels"] == last_pixels and "hold" not in flags:
            issues.append(finding(seq, "frozen", None, i-1, i))
        last_pixels = image["pixels"]
        coverage = None
        if sprites and "foreground" not in frames[0]:
            stride = {"rgba": 4, "ya8": 2}.get(image["pixel_format"])
            if stride:
                alpha = image["pixels"][stride-1::stride]
                sources.require(alpha.count(255) == len(alpha), "Provide coverage for every transparent sprite")
        if "foreground" in frames[0]:
            sources.require("foreground" in frame, "Provide coverage for every sprite")
            coverage = sprite_coverage(root, frame, image, images, sources)
        else:
            sources.require("foreground" not in frame, "Provide coverage for every sprite")
        samples = background(frame, row, image, coverage)
        for ref in (backdrop, initial):
            if ref is None:
                continue
            start, pixels = ref
            shared = pixels.keys() & samples.keys()
            if not shared:
                issues.append(finding(seq, "background", None, start, i, "unresolved"))
                break
            value = sum(max(abs(a-b) for a, b in zip(pixels[k], samples[k])) for k in shared)/len(shared)
            limit = 80 if "light" in flags | events(seq, None, start) else 12
            if value > limit:
                issues.append(finding(seq, "background", None, start, i, value=value, threshold=limit))
            if backdrop is initial:
                break
        backdrop = i, samples
        initial = initial or backdrop
