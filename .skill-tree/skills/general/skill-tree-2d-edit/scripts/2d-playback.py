"""Pinned playback review for supplied exposures or an existing rendered clip."""
from base64 import b64encode
from fractions import Fraction
import json


def verify_comparison(root, spec, rate, load, sources):
    """Match decoded half-scale RGB tiles to pinned uncompressed composite exposures."""
    from math import dist, sqrt

    images, findings = load("2d-images"), load("2d-findings")
    require = sources.require
    order, refs, panels = spec["exposures"], spec["references"], spec["panels"]
    require(isinstance(refs, list) and refs and isinstance(order, list) and order
            and all(type(i) is int and 0 <= i < len(refs) for i in order)
            and set(order) == set(range(len(refs))) and isinstance(panels, dict) and len(panels) >= 2,
            "Match comparison panels and exposure positions")
    movie = spec["movie"]
    findings.pinned(root, movie, "comparison movie", sources)
    raw, _ = images.pinned_bytes(root, movie, "comparison", sources)
    args = ["-protocol_whitelist", "pipe", "-i", "pipe:0"]
    probe = json.loads(images.run_decoder(["ffprobe", "-v", "error", *args, "-select_streams", "v",
                       "-show_entries", "stream=width,height,time_base:frame=pts,duration", "-of", "json"],
                       raw, "comparison clock"))
    require(len(probe["streams"]) == 1 and len(probe["frames"]) == len(order), "Comparison coverage")
    stream = probe["streams"][0]
    width, height = stream["width"], stream["height"]
    tick = Fraction(stream["time_base"])
    for i, frame in enumerate(probe["frames"]):
        require(frame["pts"]*tick == i/rate and frame["duration"]*tick == 1/rate,
                f"Comparison time at exposure {i}")
    stride = width*height*3//4
    require(width % 2 == height % 2 == 0 and stride*len(order) <= 256*1024*1024,
            "Use even dimensions and a bounded comparison")
    regions = {}
    for key, rect in panels.items():
        require(isinstance(rect, list) and len(rect) == 4 and all(type(x) is int and x % 2 == 0 for x in rect),
                "Use even panel coordinates")
        x, y, w, h = rect
        require(min(x, y) >= 0 and min(w, h) > 0 and x+w <= width and y+h <= height
                and rect not in regions.values(), "Check panel bounds")
        regions[key] = rect

    def decode(data, count):
        pixels = images.run_decoder(["ffmpeg", "-v", "error", "-xerror", "-threads", "1", *args,
            "-map", "0:v:0", "-vf", "scale=iw/2:ih/2:flags=area", "-frames:v", str(count),
            "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], data, "comparison")
        require(len(pixels) == count*stride, "Incomplete comparison pixels")
        return pixels

    def tile(pixels, offset, rect):
        x, y, w, h = rect
        start = offset*stride + 3*x//2
        return b"".join(pixels[i:i+3*w//2] for i in
                        (start + j*width*3//2 for j in range(y//2, (y+h)//2)))

    library = {key: [] for key in regions}
    for ref in refs:
        findings.pinned(root, ref, "comparison source", sources)
        data, _ = images.pinned_bytes(root, ref, "comparison source", sources)
        require(data.startswith(images.SIGNATURE) and int.from_bytes(data[16:20], "big") == width
                and int.from_bytes(data[20:24], "big") == height, "Match PNG composite dimensions")
        decoded = decode(data, 1)
        for key, rect in regions.items():
            library[key].append(tile(decoded, 0, rect))
    movie_bytes = decode(raw, len(order))
    peak = 0
    for i, index in enumerate(order):
        for key, rect in regions.items():
            target = library[key][index]
            actual = tile(movie_bytes, i, rect)
            error = dist(actual, target)
            rms = error/sqrt(len(target))
            # The sampled distance is a lower bound. Resolve close candidates on every channel.
            match = rms <= 5 and not any(
                other != target and dist(actual[::17], other[::17]) <= error and dist(actual, other) <= error
                for other in library[key])
            require(match, f"Comparison {movie['sha256']} panel {key} at exposure {i} expected source {index}")
            peak = max(peak, rms)
    return dict(movie=movie, panels=len(panels), exposures=len(order), peak_rgb_rmse=round(peak, 4))


def verify_clip(root, pin, frames, rate, size, load, sources):
    images = load("2d-images")
    path = load("2d-findings").pinned(root, pin, "clip", sources)
    raw = images.bounded_bytes(path, "clip")
    sources.require(sources.digest(raw) == pin["sha256"], "Clip changed")
    args = ["-protocol_whitelist", "pipe", "-i", "pipe:0"]
    probe = json.loads(images.run_decoder(["ffprobe", "-v", "error", *args, "-select_streams", "v",
                       "-show_entries", "stream=width,height,time_base:frame=pts,duration", "-of", "json"],
                       raw, "clip timing"))
    sources.require(len(probe["streams"]) == 1 and len(probe["frames"]) == len(frames), "Incomplete clip")
    stream = probe["streams"][0]
    sources.require([stream["width"], stream["height"]] == size, "Clip dimensions differ")
    tick = Fraction(stream["time_base"])
    for i, frame in enumerate(probe["frames"]):
        sources.require(frame["pts"]*tick == i/rate and frame["duration"]*tick == 1/rate,
                        "Wrong decoded presentation time or duration")
    hashes = images.run_decoder(["ffmpeg", "-v", "error", "-xerror", "-threads", "1", *args, "-map", "0:v:0",
                  "-fps_mode", "passthrough", "-pix_fmt", "rgba", "-threads", "1", "-f", "framehash",
                  "-hash", "sha256", "pipe:1"], raw, "clip pixels").decode().splitlines()
    actual = [line.split(",")[-1].strip() for line in hashes if line and not line.startswith("#")]
    sources.require(actual == frames, "Decoded clip content differs from ordered images")


def rgba(image):
    if image["pixel_format"] == "rgba":
        return image["pixels"]
    buf = bytearray()
    mode = image["pixel_format"]
    n = {"rgb24": 3, "gray": 1, "ya8": 2}[mode]
    data = image["pixels"]
    for i in range(0, len(data), n):
        buf.extend(data[i:i+3] if n == 3 else data[i:i+1]*3)
        buf.append(data[i+1] if n == 2 else 255)
    return bytes(buf)


PLAYER = """<!doctype html><meta charset="utf-8"><title>Sequence review</title>
<style>body{background:#16191d;color:white;font:16px system-ui;margin:2em}
canvas{max-width:90vw;background:#383f46}button,select{margin:4px;padding:8px}#detail{height:150px}</style>
<h1>Sequence review</h1><p id="label"></p>
<button id="play">Normal</button><button id="slow">Quarter speed</button>
<button id="pause">Pause</button><button id="prev">Previous</button><button id="next">Next</button>
<label><input type="checkbox" id="overlay">Adjacent overlay</label>
<select id="track"></select><output id="count"></output><p><canvas id="scene"></canvas></p>
Previous and current crops<p><canvas id="detail" width="300" height="150"></canvas></p>
<script>
const data=PAYLOAD, by=id=>document.getElementById(id), frames=data.frames, n=frames.length
const canvas=by("scene"), ctx=canvas.getContext("2d"), crop=by("detail").getContext("2d")
by("label").textContent=data.label
for(const key of data.keys) by("track").add(new Option(key,key))
const images=data.images.map(url=>{let img=new Image();img.src=url;return img})
let pos=0, timer
function draw(i){
  pos=i
  const p=i?i-1:data.loop?n-1:0, image=images[frames[i].img]
  canvas.width=image.width;canvas.height=image.height
  ctx.drawImage(image,0,0)
  if(by("overlay").checked){ctx.globalAlpha=.5;ctx.drawImage(images[frames[p].img],0,0)}
  by("count").textContent=" Frame "+i+" / "+(n-1)+" at "+frames[i].time+" s"
  crop.clearRect(0,0,300,150)
  for(const [j,k] of [p,i].entries()){
    const b=frames[k].boxes[by("track").value]
    if(b)crop.drawImage(images[frames[k].img],b[0],b[1],b[2]-b[0],b[3]-b[1],150*j,0,150,150)
  }
}
function stop(){clearInterval(timer)}
function play(speed){
  stop();draw(0)
  const start=performance.now()
  timer=setInterval(()=>{
    let i=Math.floor((performance.now()-start)*speed*data.rate/1000)
    if(i>=n&&!data.loop){stop();draw(n-1);return}
    if(i%n!==pos)draw(i%n)
  },8)
}
Promise.all(images.map(img=>img.decode())).then(()=>{
 draw(0);by("play").onclick=()=>play(1);by("slow").onclick=()=>play(.25)
 by("pause").onclick=stop
 by("next").onclick=()=>{stop();draw((pos+1)%n)}
 by("prev").onclick=()=>{stop();draw((pos+n-1)%n)}
 by("overlay").onchange=by("track").onchange=()=>draw(pos)
})
</script>"""


def review(root, request, report, session, times, end, rate, load, sources):
    require, seq = sources.require, request["sequence"]
    frames = seq["frames"]
    require(len(times) == end*rate and all(t == i/rate for i, t in enumerate(times)), "Missing or unordered frames")
    require(sources.identifier(request.get("author")), "Identify the creator")
    scope = {k: seq[k] for k in ("shot", "view", "layer", "loop", "duration", "rate")}
    ordered = [dict(time=f["time"], image=f["image"]) for f in frames]
    order = load("2d-findings").json_record(root, request["order"], "ordered exposures", sources)
    require(all(order.get(k) == v for k, v in scope.items()) and order["frames"] == ordered
            and sources.identifier(order["revision"]), "Wrong drawing order or scope")
    if session:
        slots = session["animation"]["frames"]
        require(order["revision"] == session["animation"]["revision"] and len(slots) == len(times),
                "Require a complete playback timeline")
        for i, slot in enumerate(slots):
            time = session["animation"]["slots"][slot]["time"]
            cue = session["animation"].get("movement", {}).get(time)
            if not cue:
                continue
            note = load("2d-findings").json_record(root, frames[i].get("movement"), "movement observation", sources)
            reviewer = note.get("reviewer")
            require(sources.identifier(reviewer) and reviewer.strip().casefold() != request["author"].strip().casefold()
                    and note.get("subject") == cue["subject"] and note.get("image") == ordered[i]["image"]
                    and note.get("time") == ordered[i]["time"] and note.get("observed") == cue["expected"],
                    f"Review movement at exposure {i} against the selected anatomical cues")
        for i in range(1, len(slots)):
            if slots[i] == slots[i-1]:
                require(ordered[i]["image"] == ordered[i-1]["image"], "Changed held exposure")
    label = request.get("render_label", "2D exposures")
    if "samples" in request:
        trace = load("2d-findings").json_record(root, request["samples"], "render samples", sources)
        require(trace["order"] == request["order"] and sources.identifier(trace["renderer"])
                and len(trace["samples"]) == len(frames), "Missing render sample coverage")
        load_time = load("2d-animation").rational
        source_rate = load_time(trace["base_rate"])
        require(0 < source_rate < rate and all(s["image"] == f["image"] and
                load_time(s["scene_frame"]) == t*source_rate for s, t, f in zip(trace["samples"], times, frames))
                and any((t*source_rate).denominator != 1 for t in times), "Require distinct scene subframes")
        label = "3D subframes per supplied render trace"
    library, entries, hashes = {}, [], []
    size = None
    images = load("2d-images")
    for f in frames:
        pin = f["image"]
        if pin["sha256"] not in library:
            _, decoded = images.image(root, pin, "playback", sources)
            size = size or decoded["size"]
            require(decoded["size"] == size, "Inconsistent frame dimensions")
            raw, _ = images.pinned_bytes(root, pin, "playback", sources)
            url = "data:image/" + decoded["format"] + ";base64," + b64encode(raw).decode()
            library[pin["sha256"]] = (len(library), url, sources.digest(rgba(decoded)))
        index, _, digest = library[pin["sha256"]]
        hashes.append(digest)
        entries.append(dict(img=index, time=f["time"], boxes={o["id"]: o["region"] for o in f["observations"]}))
    comparison = None
    if "comparison" in request:
        spec = load("2d-findings").json_record(root, request["comparison"], "comparison", sources)
        require(spec["order"] == request["order"], "Comparison belongs to another review")
        comparison = dict(verify_comparison(root, spec, rate, load, sources), manifest=request["comparison"])
    if "clip" in request:
        verify_clip(root, request["clip"], hashes, rate, size, load, sources)
    data = dict(label=" / ".join([scope["shot"], scope["view"], scope["layer"], str(rate)+" fps", label]),
                rate=float(rate), frames=entries, loop=seq["loop"], keys=sorted(seq["identities"]),
                images=[item[1] for item in library.values()])
    content = PLAYER.replace("PAYLOAD", json.dumps(data).replace("<", "\\u003c")).encode()
    path = sources.local_path(root, request["packet"], "review packet")
    require(path.suffix == ".html", "Choose an HTML review packet")
    path.parent.mkdir(parents=True, exist_ok=True)
    load("2d-regression").publish_bytes(path, content, sources)
    packet = sources.file_pin(root, request["packet"], "packet")
    panels = ["normal", "slow", "adjacent", "overlay"] + (["loop-twice"] if seq["loop"] else [])
    identity = dict(**scope, revision=report["revision"], order=request["order"], packet=packet,
                    clip=request.get("clip"), samples=request.get("samples"), author=request["author"],
                    coverage=len(entries), source=label)
    if comparison:
        identity["comparison"] = comparison
    if "render_capture" in request:
        identity["render_capture"] = request["render_capture"]
    visual = load("2d-art-review").sequence_verdict(root, request, identity, panels, load("2d-findings"), sources)
    report.update(review_identity=identity, panels=panels, visual=visual, owner="unreviewed",
                  presentation=report["technical"] == "pass" and visual["status"] == "passed")


def review_revision(root, directory, source, revision, visual, router, load, sources):
    """Rebuild the order and inspect every exposure, including unchanged paired views."""
    seq = source["sequence"]
    order = {k: seq[k] for k in ("shot", "view", "layer", "loop", "duration", "rate")}
    order.update(revision=revision, frames=[dict(time=f["time"], image=f["image"]) for f in seq["frames"]])
    sources.publish_record(directory / "order.json", order)
    prefix = directory.relative_to(root).as_posix()
    request = dict(action="review", sequence=seq, author=source["author"], packet=prefix + "/review.html",
                   order=sources.file_pin(root, prefix + "/order.json", "new order"))
    if visual is not None:
        request["visual"] = visual
    result = load("2d-tracks").inspect(root, request, router, load, sources)
    return request, result


def verify_media(raw, manifest, drawings, images, sources):
    """Check all delivered exposures against the reviewed source, including both sides of a loop."""
    require = sources.require
    fmt = manifest["format"]
    args = ["-protocol_whitelist", "pipe", "-f", "gif" if fmt == "gif" else "mov", "-i", "pipe:0"]
    result = json.loads(images.run_decoder(["ffprobe", "-v", "error", *args, "-show_entries",
        "stream=codec_name,width,height,time_base:frame=pts,duration", "-of", "json"], raw, "media timing"))
    frames = result.get("frames", [])
    require(len(result.get("streams", [])) == 1 and len(frames) == len(manifest["frames"]),
            "Wrong exposure coverage or duplicate endpoint")
    stream = result["streams"][0]
    require(stream.get("codec_name") == ("gif" if fmt == "gif" else "h264")
            and [stream.get("width"), stream.get("height")] == manifest["canvas"], "Wrong format or canvas")
    if fmt == "gif":
        require((b"NETSCAPE2.0\x03\x01\x00\x00" in raw) == manifest["loop"], "Wrong GIF loop setting")
    tick, period = Fraction(stream["time_base"]), Fraction(manifest["frame_duration"])
    require(period * len(frames) == Fraction(manifest["duration"]), "Wrong clip duration")
    for i, frame in enumerate(frames):
        require(frame.get("pts", -1)*tick == period*i and frame.get("duration", -1)*tick == period,
                "Unexpected frame timestamp or duration")
    decoded = images.run_decoder(["ffmpeg", "-v", "error", "-xerror", "-threads", "1", *args,
                "-frames:v", str(len(frames)), "-fps_mode", "passthrough", "-pix_fmt", "rgba",
                "-threads", "1", "-f", "rawvideo", "pipe:1"], raw, "delivered frames")
    size = len(drawings[0])
    require(len(decoded) == size*len(frames), "Missing decoded frames")
    for i, index in enumerate(manifest["frames"]):
        source, actual = drawings[index], decoded[i*size:(i+1)*size]
        if source != actual:
            require(source[3::4] == actual[3::4] and all(source[k-3:k] == actual[k-3:k]
                    for k in range(3, size, 4) if source[k]), f"Changed pixels or alpha at exposure {i}")


def compare_phase_takes(schedule, evidence, slip_limit, expected_span, digest, travel=None):
    """Report the earliest faulty source and elapsed interval in a pair of recorded takes."""
    from math import cos, dist, isfinite, radians, sin

    def vector(value, n):
        return isinstance(value, list) and len(value) == n and all(
            type(x) in (float, int) and isfinite(x) and abs(x) < 1e9 for x in value)

    def project(xyz, camera):
        x, y, z = xyz
        angle = radians(camera["yaw"])
        u, v = camera["origin"]
        return (u + camera["scale"]*(x*cos(angle) + z*sin(angle)), v - camera["scale"]*y)

    def fault(reason, marker=None):
        return dict(clip=schedule["clip"], stage=stage, view=view, interval=[str(previous), str(t)],
                    marker=marker, reason=reason)

    stage, view = "authored", "all"
    t = previous = Fraction(0)
    try:
        if (evidence["schedule"] != digest(schedule) or evidence["state"] != schedule["state"]
                or evidence["subject"] != schedule["subject"] or evidence["surface"] != "ground-y0-m"
                or digest(evidence["cameras"]) != digest(schedule["views"])):
            return fault("scope")
        if travel is None:
            if "travel-m" in evidence:
                return fault("trajectory")
            travel = [0, 0]
        elif not vector(travel, 2) or not vector(evidence.get("travel-m"), 2) or travel != evidence["travel-m"]:
            return fault("trajectory")
        span = evidence["clock"]
        if (expected_span is not None and digest(span) != digest(expected_span)
                or type(span["start"]) is not int or type(span["end"]) is not int
                or type(span["fps"]) not in (int, float) or span["fps"] <= 0
                or span["loop"] is not schedule["loop"]):
            return fault("clock")
        fps = Fraction(str(span["fps"]))
        duration = Fraction(schedule["duration"])
        count = (span["end"] - span["start"]) * 4
        if not 0 < count <= 400000 or count != 4*fps*duration:
            return fault("clock")
        phases = {Fraction(x["time"]): x for x in schedule["phases"]}
        panels = {(Fraction(p["time"]), p["view"]): p for p in schedule["panels"] if p["finish"] == "color"}
        # Also sample approved keys off the quarter-frame grid. Never infer a drawing between them.
        times = sorted({Fraction(i, 4)/fps for i in range(count+1)} | phases.keys())
        limbs = schedule["limbs"]
        names = phases[0]["pose"]["markers"].keys()
        views = schedule["views"]
        takes = evidence["takes"]
        for stage in ("authored", "baked"):
            t = previous = Fraction(0)
            view = "all"
            if stage not in takes or not isinstance(takes[stage], dict):
                return fault("missing-take")
            take = takes[stage]
            samples = take["samples"]
            if not isinstance(take["action"], str) or not take["action"].strip() or not isinstance(samples, list):
                return fault("take")
            plants = {}
            for i, t in enumerate(times):
                view = "all"
                if i >= len(samples) or samples[i]["time"] != str(t):
                    return fault("timing")
                row = samples[i]
                markers, visible, support = row["markers"], row["visible"], row["support"]
                if (markers.keys() != names or visible.keys() != views.keys()
                        or not all(vector(p, 3) for p in markers.values())
                        or not isinstance(support, list) or set(support) - limbs.keys()
                        or len(set(support)) != len(support)):
                    return fault("coverage")
                phase_time = 0 if t == duration and span["loop"] else t
                phase = phases.get(phase_time)
                seen = set()
                for view in sorted(views):
                    points = visible[view]
                    panel = panels[phase_time, view] if phase else None
                    if not points or points.keys() - names or panel and points.keys() != panel["observed"].keys():
                        return fault("visibility")
                    for name, point in points.items():
                        seen.add(name)
                        if name in limbs and row["bindings"].get(name) != limbs[name]:
                            return fault("identity", name)
                        if not vector(point, 2) or dist(point, project(markers[name], views[view])) > .5:
                            return fault("skin", name)
                        if panel and dist(point, panel["observed"][name]) > .5:
                            return fault("projection", name)
                view = "all"
                if row["bindings"] != limbs or not limbs.keys() <= seen:
                    return fault("unresolved-identity")
                if phase and set(support) != set(phase["contacts"]):
                    return fault("support")
                if stage == "baked" and set(support) != set(takes["authored"]["samples"][i]["support"]):
                    return fault("support-transfer")
                for name, point in markers.items():
                    view = next((v for v in sorted(views) if name in visible[v]), "all")
                    if name in limbs:
                        if point[1] < -.002 or (name in support and abs(point[1]) > .002):
                            return fault("ground", name)
                        if name in support:
                            # The camera follows the subject. Measure planted feet in the ground frame.
                            foot = [x + delta * float(t / duration) for x, delta in zip(point[::2], travel)]
                            if dist(foot, plants.setdefault(name, foot)) > slip_limit:
                                return fault("slide", name)
                        else:
                            plants.pop(name, None)
                    if phase and dist(point, phase["pose"]["markers"][name]) > .002:
                        return fault("pose", name)
                    if stage == "baked":
                        original = takes["authored"]["samples"][i]
                        if dist(point, original["markers"][name]) > .002:
                            return fault("transfer", name)
                    if (span["loop"] and t == duration and name in support
                            and dist(plants[name], [x + d for x, d in zip(
                                samples[0]["markers"][name][::2], travel)]) > slip_limit):
                        return fault("seam-slide", name)
                    if span["loop"] and t == duration and dist(point, samples[0]["markers"][name]) > .002:
                        return fault("seam", name)
                previous = t
            if len(samples) != len(times):
                return fault("timing")
            if span["loop"]:
                # A continuous plant crossing the seam uses the original touchdown
                # as its reference, including the first samples of the next cycle.
                previous = Fraction(0)
                continuing = dict(plants)
                for row, t in zip(samples, times):
                    if not continuing or t == duration:
                        break
                    for name in sorted(continuing):
                        if name not in row["support"]:
                            del continuing[name]
                            continue
                        point = row["markers"][name]
                        ground = [x + d * (1 + float(t/duration)) for x, d in zip(point[::2], travel)]
                        if dist(continuing[name], ground) > slip_limit:
                            view = next(v for v in sorted(views) if name in row["visible"][v])
                            return fault("seam-slide", name)
                    previous = t
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError):
        return fault("malformed")
    return None
