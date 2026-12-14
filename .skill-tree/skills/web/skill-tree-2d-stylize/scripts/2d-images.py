"""Decode and validate pinned still images and the evidence used to compare them."""

import json
import re
import struct
import subprocess
import zlib


SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 32 * 1024 * 1024
PNG_MODES = {0: "gray", 2: "rgb24", 4: "ya8", 6: "rgba"}
PIXEL_CHANNELS = {"gray": 1, "ya8": 2, "rgb24": 3, "rgba": 4}
COLOR_CHUNKS = {b"cHRM", b"gAMA", b"iCCP", b"sRGB", b"cICP", b"mDCv", b"cLLi"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bounded_bytes(path, label):
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE_BYTES + 1)
    require(0 < len(raw) <= MAX_FILE_BYTES, f"{label} is empty or exceeds the supported file size")
    return raw


def pair(value, minimum=0):
    return isinstance(value, list) and len(value) == 2 and all(type(n) is int and n >= minimum for n in value)


def orientation_is_normal(exif):
    if len(exif) < 8 or exif[:2] not in {b"II", b"MM"}:
        return False
    endian = "<" if exif[:2] == b"II" else ">"
    marker, offset = struct.unpack_from(endian + "HI", exif, 2)
    if marker != 42 or not 8 <= offset <= len(exif) - 2:
        return False
    count, = struct.unpack_from(endian + "H", exif, offset)
    start = offset + 2
    if start + count * 12 > len(exif):
        return False
    for at in range(start, start + count * 12, 12):
        tag, kind, length = struct.unpack_from(endian + "HHI", exif, at)
        if tag == 274 and (kind != 3 or length != 1 or struct.unpack_from(endian + "H", exif, at + 8)[0] != 1):
            return False
    return True


def png_facts(raw, label):
    require(len(raw) >= 33, f"{label} has an incomplete PNG header")
    size, name = struct.unpack_from(">I4s", raw, 8)
    require(size == 13 and name == b"IHDR", f"{label} has an invalid PNG header")
    width, height, depth, color_type = struct.unpack_from(">IIBB", raw, 16)
    cursor = 8
    color = {}
    seen_idat = False
    native = PNG_MODES.get(color_type) if depth == 8 else None
    while cursor <= len(raw) - 12:
        size, name = struct.unpack_from(">I4s", raw, cursor)
        end = cursor + 8 + size
        require(end + 4 <= len(raw), f"{label} has a truncated PNG chunk")
        crc, = struct.unpack_from(">I", raw, end)
        require(zlib.crc32(memoryview(raw)[cursor + 4:end]) == crc, f"{label} has a corrupt PNG chunk")
        if name == b"IDAT":
            seen_idat = True
        if name == b"IEND":
            require(seen_idat and size == 0 and end + 4 == len(raw), f"{label} has invalid PNG termination")
            return [width, height], native, color
        require(name != b"acTL", f"{label} must be a single-frame image")
        if name == b"tRNS":
            native = None
        if name == b"eXIf":
            require(orientation_is_normal(raw[cursor + 8:end]), f"{label} has unsupported EXIF orientation")
        if name in COLOR_CHUNKS:
            require(name not in color and not seen_idat, f"{label} has inconsistent PNG color metadata")
            color[name] = raw[cursor + 8:end]
        cursor = end + 4
    raise ValueError(f"{label} is missing the PNG end marker")


def run_decoder(argv, raw, label):
    try:
        process = subprocess.run(argv, input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    except FileNotFoundError as error:
        raise ValueError(f"{label} requires {argv[0]} on PATH") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"{label} exceeded the decode time limit") from error
    if process.returncode or process.stderr:
        detail = process.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise ValueError(f"{label} could not decode: {detail[0] if detail else 'decoder failed'}")
    return process.stdout


def input_format(raw, label):
    if raw.startswith(SIGNATURE):
        return "png_pipe"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpeg_pipe"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "webp_pipe"
    raise ValueError(f"{label} is neither a supported PNG, JPEG nor WebP still image")


def check_webp(raw, label):
    require(len(raw) >= 20 and int.from_bytes(raw[4:8], "little") + 8 == len(raw),
            f"{label} has an invalid WebP container")
    cursor = 12
    while cursor <= len(raw) - 8:
        name, size = struct.unpack_from("<4sI", raw, cursor)
        start = cursor + 8
        end = start + size
        require(end + (size & 1) <= len(raw), f"{label} has a truncated WebP chunk")
        require(name not in {b"ANIM", b"ANMF"}, f"{label} must be a single-frame image")
        if name == b"VP8X":
            require(size == 10 and not raw[start] & 2, f"{label} must be a single-frame image")
        if name == b"EXIF":
            exif = raw[start:end].removeprefix(b"Exif\x00\x00")
            require(orientation_is_normal(exif), f"{label} has unsupported EXIF orientation")
        cursor = end + (size & 1)
    require(cursor == len(raw), f"{label} has an incomplete WebP chunk")


def decode(raw, label):
    container = input_format(raw, label)
    native = None
    color_chunks = {}
    if container == "png_pipe":
        declared_size, native, color_chunks = png_facts(raw, label)
        require(0 < declared_size[0] * declared_size[1] <= MAX_PIXELS, f"{label} exceeds the supported canvas")
    if container == "webp_pipe":
        check_webp(raw, label)
    argv = ["-protocol_whitelist", "pipe", "-f", container, "-i", "pipe:0"]
    probe = json.loads(run_decoder(["ffprobe", "-v", "error", *argv, "-show_streams", "-of", "json"], raw, label))
    streams = probe.get("streams", [])
    require(len(streams) == 1, f"{label} must have exactly one still-image stream")
    stream = streams[0]
    width, height = stream.get("width"), stream.get("height")
    require(type(width) is int and type(height) is int and width > 0 and height > 0 and width * height <= MAX_PIXELS,
            f"{label} has invalid or unsupported dimensions")
    size = [width, height]
    if container == "png_pipe":
        require(size == declared_size, f"{label} decoded dimensions differ from the PNG header")
    else:
        frame_probe = json.loads(run_decoder(["ffprobe", "-v", "error", "-read_intervals", "%+#2", *argv,
                                              "-show_frames", "-of", "json"], raw, label))
        frames = frame_probe.get("frames", [])
        require(len(frames) == 1, f"{label} must have exactly one decoded frame")
        for record in [stream, frames[0]]:
            require(str(record.get("tags", {}).get("Orientation", "1")).strip() == "1"
                    and all(item.get("rotation", 0) == 0 for item in record.get("side_data_list", [])),
                    f"{label} has unsupported EXIF orientation")
    sample_format = stream.get("pix_fmt", "")
    alpha = sample_format.startswith(("rgba", "bgra", "argb", "abgr", "ya", "yuva", "gbrap")) or sample_format == "pal8"
    pixel_format = native or ("rgba" if alpha else "rgb24")
    pixels = run_decoder(["ffmpeg", "-v", "error", "-xerror", "-err_detect", "explode", "-noautorotate",
                          "-threads", "1", *argv, "-frames:v", "1", "-threads", "1", "-f", "rawvideo",
                          "-pix_fmt", pixel_format, "pipe:1"], raw, label)
    require(len(pixels) == width * height * PIXEL_CHANNELS[pixel_format], f"{label} has an incomplete decoded image")
    color = {key: stream[key] for key in ("color_range", "color_space", "color_transfer", "color_primaries") if key in stream}
    return {"size": size, "format": container.split("_")[0], "pixel_format": pixel_format, "native_png": native is not None,
            "alpha": pixel_format in {"ya8", "rgba"}, "orientation": 1, "color": color,
            "color_chunks": color_chunks, "pixels": pixels}


def pinned_bytes(root, spec, label, sources):
    require(isinstance(spec, dict) and "path" in spec, f"{label} requires a file path")
    path = sources.file_path(root, spec["path"], label)
    raw = bounded_bytes(path, label)
    sha = sources.digest(raw)
    require("sha256" not in spec or spec["sha256"] == sha, f"{label} SHA-256 changed: {spec['path']}")
    return raw, sha


def image(root, spec, label, sources):
    require(isinstance(spec, dict) and spec.keys() <= {"path", "sha256", "size", "alpha", "native_png", "pixel_format", "color_sha256", "regions"},
            f"{label} has unknown image constraints")
    raw, sha = pinned_bytes(root, spec, label, sources)
    decoded = decode(raw, label)
    color_pins = {name.decode("ascii"): sources.digest(data) for name, data in decoded["color_chunks"].items()}
    color_sha = sources.digest(json.dumps({"decoded": decoded["color"], "png": color_pins}, sort_keys=True).encode())
    facts = {key: value for key, value in decoded.items() if key not in {"pixels", "color_chunks"}}
    facts.update(path=spec["path"], sha256=sha, color_sha256=color_sha, png_color=color_pins)
    supported_constraints = {
        "size": pair(spec.get("size"), 1),
        "alpha": type(spec.get("alpha")) is bool,
        "native_png": type(spec.get("native_png")) is bool,
        "pixel_format": isinstance(spec.get("pixel_format"), str),
        "color_sha256": isinstance(spec.get("color_sha256"), str),
    }
    for key, valid in supported_constraints.items():
        if key in spec:
            require(valid and facts[key] == spec[key],
                    f"{label} {key} mismatch: expected {spec[key]}, decoded {facts[key]}")
    regions = spec.get("regions", [])
    require(isinstance(regions, list), f"{label} regions must be an array")
    names = set()
    for region in regions:
        crop = sources.crop_record(region)
        x, y = crop["origin"]
        width, height = crop["size"]
        require(crop["name"] not in names and crop["frame"] == "top-left source pixels"
                and x + width <= facts["size"][0] and y + height <= facts["size"][1],
                f"{label} has an ambiguous or out-of-bounds region: {crop['name']}")
        names.add(crop["name"])
    return facts | {"regions": regions}, decoded


def evidence_anchor(root, spec, sources):
    require(isinstance(spec, dict) and spec.keys() <= {"path", "sha256", "anchor"}, "Invalid evidence target")
    raw, sha = pinned_bytes(root, spec, "evidence target", sources)
    if "anchor" in spec:
        anchor = spec["anchor"]
        require(sources.identifier(anchor), "Evidence requires an explicit anchor")
        body = raw.decode("utf-8")
        explicit = re.findall(r'<a\s+(?:id|name)="([^"]+)"\s*>', body)
        titles = re.findall(r"^#{1,6}\s+(.+?)\s*#*\s*$", body, re.MULTILINE)
        anchors = explicit + [re.sub(r"[^\w-]", "", title.casefold().replace(" ", "-")) for title in titles]
        require(anchor in anchors, f"Missing evidence anchor: {spec['path']}#{anchor}")
    return spec | {"sha256": sha}


def validate(root, request, sources):
    require(request.keys() <= {"images", "compatible", "evidence"} and isinstance(request.get("images"), dict)
            and request["images"], "Image validation requires named image specifications")
    images = {name: image(root, spec, name, sources)[0] for name, spec in request["images"].items()}
    comparisons = request.get("compatible", [])
    require(isinstance(comparisons, list), "Comparison pairs must be an array")
    for pair_ in comparisons:
        require(isinstance(pair_, list) and len(pair_) == 2 and all(isinstance(name, str) and name in images for name in pair_),
                "Compatibility checks require two named images")
        first, second = (images[name] for name in pair_)
        for key in ("size", "pixel_format", "alpha", "color_sha256", "orientation"):
            require(first[key] == second[key], f"Incompatible comparison {key}: {pair_[0]} and {pair_[1]}")
    evidence = request.get("evidence", [])
    require(isinstance(evidence, list), "Evidence targets must be an array")
    return {"schema": 1, "kind": "2d-image-validation", "images": images,
            "evidence": [evidence_anchor(root, item, sources) for item in evidence]}
