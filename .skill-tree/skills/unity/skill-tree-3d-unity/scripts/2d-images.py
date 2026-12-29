"""Decode and validate pinned still images and the evidence used to compare them."""

from bisect import bisect_right
from collections import OrderedDict
from copy import deepcopy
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


def expected_scanline_bytes(width, height, depth, color_type, interlace, label):
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
    require(width > 0 and height > 0 and width * height <= MAX_PIXELS, f"{label} exceeds the supported canvas")
    require(depth in depths.get(color_type, set()) and interlace in {0, 1}, f"{label} has an invalid PNG sample format")
    passes = [(0, 0, 1, 1)] if not interlace else [
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2),
    ]
    total = 0
    for x, y, dx, dy in passes:
        columns = max(0, (width - x + dx - 1) // dx)
        rows = max(0, (height - y + dy - 1) // dy)
        if columns and rows:
            total += ((columns * depth * channels[color_type] + 7) // 8 + 1) * rows
    return total


def consume_idat(decoder, compressed, remaining, label):
    block_size = 64 * 1024
    for start in range(0, len(compressed), block_size):
        block = compressed[start:start + block_size]
        while block:
            try:
                produced = decoder.decompress(block, min(block_size, remaining + 1))
            except zlib.error as error:
                raise ValueError(f"{label} has an invalid PNG data stream") from error
            remaining -= len(produced)
            require(remaining >= 0 and not decoder.unused_data, f"{label} has excess PNG data")
            block = decoder.unconsumed_tail
    return remaining


def png_facts(raw, label):
    require(len(raw) >= 33, f"{label} has an incomplete PNG header")
    size, name = struct.unpack_from(">I4s", raw, 8)
    require(size == 13 and name == b"IHDR", f"{label} has an invalid PNG header")
    width, height, depth, color_type, compression, filtering, interlace = struct.unpack_from(">IIBBBBB", raw, 16)
    require(compression == 0 and filtering == 0, f"{label} has invalid PNG compression or filtering")
    remaining = expected_scanline_bytes(width, height, depth, color_type, interlace, label)
    decoder = zlib.decompressobj()
    cursor = 8
    color = {}
    seen_idat = seen_transparency = False
    previous = None
    palette_count = 0
    alpha = color_type in {4, 6}
    native = PNG_MODES.get(color_type) if depth == 8 else None
    while cursor <= len(raw) - 12:
        size, name = struct.unpack_from(">I4s", raw, cursor)
        end = cursor + 8 + size
        require(end + 4 <= len(raw), f"{label} has a truncated PNG chunk")
        crc, = struct.unpack_from(">I", raw, end)
        require(zlib.crc32(memoryview(raw)[cursor + 4:end]) == crc, f"{label} has a corrupt PNG chunk")
        require(re.fullmatch(b"[A-Za-z]{4}", name) is not None, f"{label} has an invalid PNG chunk name")
        require(name[0] & 32 or name in {b"IHDR", b"PLTE", b"IDAT", b"IEND"},
                f"{label} has an unknown critical PNG chunk")
        require(name != b"IHDR" or cursor == 8, f"{label} has a repeated PNG header")
        payload = memoryview(raw)[cursor + 8:end]
        if name == b"PLTE":
            require(not palette_count and not seen_idat and 0 < size <= 768 and size % 3 == 0 and color_type not in {0, 4},
                    f"{label} has an invalid PNG palette")
            palette_count = size // 3
            require(color_type != 3 or palette_count <= 1 << depth, f"{label} palette exceeds the indexed PNG depth")
        if name == b"IDAT":
            require(not seen_idat or previous == b"IDAT", f"{label} has nonconsecutive PNG data chunks")
            require(color_type != 3 or palette_count, f"{label} is missing the indexed PNG palette")
            seen_idat = True
            remaining = consume_idat(decoder, payload, remaining, label)
        if name == b"IEND":
            require(seen_idat and size == 0 and end + 4 == len(raw), f"{label} has invalid PNG termination")
            require(decoder.eof and remaining == 0, f"{label} has an incomplete PNG data stream")
            return [width, height], native, color, alpha
        require(name != b"acTL", f"{label} must be a single-frame image")
        if name == b"tRNS":
            valid_size = (color_type == 0 and size == 2 or color_type == 2 and size == 6
                          or color_type == 3 and 0 < size <= palette_count)
            require(valid_size and not seen_transparency and not seen_idat, f"{label} has invalid PNG transparency")
            seen_transparency = True
            native = None
            alpha = color_type != 3 or any(value < 255 for value in payload)
        if name == b"eXIf":
            require(orientation_is_normal(bytes(payload)), f"{label} has unsupported EXIF orientation")
        if name in COLOR_CHUNKS:
            require(name not in color and not seen_idat, f"{label} has inconsistent PNG color metadata")
            color[name] = bytes(payload)
        cursor = end + 4
        previous = name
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


def jpeg_icc(raw, label):
    signature = b"ICC_PROFILE\x00"
    cursor = 2
    count = None
    segments = {}
    while cursor < len(raw) and raw[cursor] == 255:
        while cursor < len(raw) and raw[cursor] == 255:
            cursor += 1
        require(cursor < len(raw), f"{label} has a truncated JPEG header")
        marker = raw[cursor]
        cursor += 1
        if marker in {0xDA, 0xD9}:
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        require(cursor + 2 <= len(raw), f"{label} has a truncated JPEG segment")
        length, = struct.unpack_from(">H", raw, cursor)
        require(length >= 2 and cursor + length <= len(raw), f"{label} has an invalid JPEG segment")
        end = cursor + length
        start = cursor + 2
        if marker == 0xE2 and raw.startswith(signature, start, end):
            offset = start + len(signature)
            require(offset + 2 < end, f"{label} has an empty JPEG ICC segment")
            index, total = raw[offset:offset + 2]
            require(1 <= index <= total and (count is None or total == count) and index not in segments,
                    f"{label} has inconsistent JPEG ICC segments")
            count = total
            segments[index] = raw[offset + 2:end]
        cursor = end
    if count is None:
        return None
    require(len(segments) == count, f"{label} is missing JPEG ICC segments")
    return b"".join(segments[index] for index in range(1, count + 1))


def check_webp(raw, label):
    require(len(raw) >= 20 and int.from_bytes(raw[4:8], "little") + 8 == len(raw),
            f"{label} has an invalid WebP container")
    cursor = 12
    profile = None
    has_icc = False
    while cursor <= len(raw) - 8:
        name, size = struct.unpack_from("<4sI", raw, cursor)
        start = cursor + 8
        end = start + size
        require(end + (size & 1) <= len(raw), f"{label} has a truncated WebP chunk")
        require(name not in {b"ANIM", b"ANMF"}, f"{label} must be a single-frame image")
        if name == b"VP8X":
            require(cursor == 12 and size == 10 and not raw[start] & 2, f"{label} has unsupported WebP frame flags")
            has_icc = bool(raw[start] & 0x20)
        if name == b"ICCP":
            require(profile is None and size > 0, f"{label} has invalid WebP ICC data")
            profile = raw[start:end]
        if name == b"EXIF":
            exif = raw[start:end].removeprefix(b"Exif\x00\x00")
            require(orientation_is_normal(exif), f"{label} has unsupported EXIF orientation")
        cursor = end + (size & 1)
    require(cursor == len(raw), f"{label} has an incomplete WebP chunk")
    require(has_icc == (profile is not None), f"{label} has inconsistent WebP ICC flags")
    return profile


def decode(raw, label):
    container = input_format(raw, label)
    native = None
    alpha = None
    profile = None
    color_chunks = {}
    if container == "png_pipe":
        declared_size, native, color_chunks, alpha = png_facts(raw, label)
    elif container == "jpeg_pipe":
        profile = jpeg_icc(raw, label)
    else:
        profile = check_webp(raw, label)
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
    if alpha is None:
        alpha = sample_format.startswith(("rgba", "bgra", "argb", "abgr", "ya", "yuva", "gbrap"))
    pixel_format = native or ("rgba" if alpha else "rgb24")
    pixels = run_decoder(["ffmpeg", "-v", "error", "-xerror", "-err_detect", "explode", "-noautorotate",
                          "-threads", "1", *argv, "-frames:v", "1", "-threads", "1", "-f", "rawvideo",
                          "-pix_fmt", pixel_format, "pipe:1"], raw, label)
    require(len(pixels) == width * height * PIXEL_CHANNELS[pixel_format], f"{label} has an incomplete decoded image")
    color = {key: stream[key] for key in ("color_range", "color_space", "color_transfer", "color_primaries") if key in stream}
    return {"size": size, "format": container.split("_")[0], "pixel_format": pixel_format, "native_png": native is not None,
            "alpha": pixel_format in {"ya8", "rgba"}, "orientation": 1, "color": color,
            "color_chunks": color_chunks, "embedded_profile": profile, "pixels": pixels}


def pinned_bytes(root, spec, label, sources):
    require(isinstance(spec, dict) and "path" in spec, f"{label} requires a file path")
    path = sources.file_path(root, spec["path"], label)
    raw = bounded_bytes(path, label)
    sha = sources.digest(raw)
    require("sha256" not in spec or spec["sha256"] == sha, f"{label} SHA-256 changed: {spec['path']}")
    return raw, sha


class DecodeCache:
    """One operation, bounded by retained payload bytes and entry count."""

    def __init__(self, budget=64 * 1024 * 1024):
        self.budget = budget
        self.entries = OrderedDict()
        self.retained = 0

    def read(self, raw, sha, label):
        # The file digest includes orientation, color chunks and embedded profiles.
        # All consumers use native PNG or RGB(A), one frame, no autorotation.
        key = (sha, "native-or-rgb", "normal-orientation", "preserve-profile", 1)
        if key in self.entries:
            self.entries.move_to_end(key)
            return deepcopy(self.entries[key][0])
        decoded = decode(raw, label)
        size = len(decoded["pixels"]) + len(decoded["embedded_profile"] or b"")
        size += sum(map(len, decoded["color_chunks"].values()))
        if size <= self.budget:
            while self.retained + size > self.budget or len(self.entries) >= 64:
                self.retained -= self.entries.popitem(last=False)[1][1]
            # bytes are immutable and shared. Lists and metadata need private copies.
            self.entries[key] = (deepcopy(decoded), size)
            self.retained += size
        return decoded


# The router creates a private module for an operation. Standalone calls stay uncached.
operation_cache = None


def image(root, spec, label, sources):
    require(isinstance(spec, dict) and spec.keys() <= {"path", "sha256", "size", "alpha", "native_png", "pixel_format", "color_sha256", "regions"},
            f"{label} has unknown image constraints")
    raw, sha = pinned_bytes(root, spec, label, sources)
    decoded = operation_cache.read(raw, sha, label) if operation_cache is not None else decode(raw, label)
    color_pins = {name.decode("ascii"): sources.digest(data) for name, data in decoded["color_chunks"].items()}
    color_inputs = {"decoded": decoded["color"], "png": color_pins}
    profile = decoded["embedded_profile"]
    if profile is not None:
        color_inputs["embedded_icc"] = sources.digest(profile)
    color_sha = sources.digest(json.dumps(color_inputs, sort_keys=True).encode())
    facts = {key: value for key, value in decoded.items() if key not in {"pixels", "color_chunks", "embedded_profile"}}
    facts.update(path=spec["path"], sha256=sha, color_sha256=color_sha, png_color=color_pins)
    if profile is not None:
        facts["embedded_icc_sha256"] = color_inputs["embedded_icc"]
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


def escaped_at(text, position):
    start = position
    while start and text[start - 1] == "\\":
        start -= 1
    return (position - start) % 2 == 1


def inline_code_spans(text):
    runs = [match.span() for match in re.finditer(r"\x60+", text)]
    by_length = {}
    for index, (start, end) in enumerate(runs):
        by_length.setdefault(end - start, []).append(index)
    index = 0
    while index < len(runs):
        start, end = runs[index]
        opener = start + escaped_at(text, start)
        closers = by_length.get(end - opener, ())
        following = bisect_right(closers, index)
        if following < len(closers):
            index = closers[following]
            yield opener, runs[index][1]
        index += 1


def rendered_markdown_anchors(body):
    visible = []
    headings = set()
    fence = None
    in_comment = False
    for line in body.splitlines():
        if fence is not None:
            marker = re.fullmatch(r" {0,3}(`{3,}|~{3,})[ \t]*", line)
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = None
            continue
        if in_comment:
            _, end, line = line.partition("-->")
            if not end:
                continue
            in_comment = False
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if marker and (marker[1][0] != "`" or "`" not in marker[2]):
            fence = marker[1]
            visible.append("")
            continue
        while "<!--" in line:
            visible_start, hidden = line.split("<!--", 1)
            _, end, remainder = hidden.partition("-->")
            line = visible_start + remainder
            if not end:
                in_comment = True
                break
        visible.append("" if line.startswith(("    ", "\t")) else line)
        heading = re.match(r"^ {0,3}#{1,6}[ \t]+(.+?)[ \t]*$", line)
        if heading:
            title = re.sub(r"[ \t]+#+$", "", heading[1]).strip().casefold()
            base = re.sub(r"[^\w-]", "", title.replace(" ", "-"))
            if not base:
                continue
            slug = base
            suffix = 1
            while slug in headings:
                slug = f"{base}-{suffix}"
                suffix += 1
            headings.add(slug)
    explicit = set()
    for paragraph in re.split(r"\n[ \t]*\n", "\n".join(visible)):
        spans = inline_code_spans(paragraph)
        code = next(spans, None)
        for anchor in re.finditer(r"""<a\s+(?:id|name)=(["'])([^"']+)\1\s*>""", paragraph):
            while code is not None and code[1] <= anchor.start():
                code = next(spans, None)
            if (code is None or anchor.end() <= code[0]) and not escaped_at(paragraph, anchor.start()):
                explicit.add(anchor[2])
    return explicit | headings


def evidence_anchor(root, spec, sources):
    require(isinstance(spec, dict) and spec.keys() <= {"path", "sha256", "anchor"}, "Invalid evidence target")
    raw, sha = pinned_bytes(root, spec, "evidence target", sources)
    if "anchor" in spec:
        anchor = spec["anchor"]
        require(sources.identifier(anchor), "Evidence requires an explicit anchor")
        anchors = rendered_markdown_anchors(raw.decode("utf-8"))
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


def mask_bounds(mask, canvas):
    width, height = canvas
    left, top, right, bottom = width, height, 0, 0
    for y in range(height):
        row = mask[y * width:(y + 1) * width]
        first = row.find(255)
        if first >= 0:
            left, top = min(left, first), min(top, y)
            right, bottom = max(right, row.rfind(255) + 1), y + 1
    return [left, top, right - left, bottom - top]


def candidate_placement(candidate, scope, fragment):
    cw, ch = candidate["size"]
    ow, oh = scope["canvas"]
    if fragment is None:
        require(candidate["size"] == scope["canvas"],
                "Candidate requires the exact output dimensions or an explicit equal-size fragment placement")
        return (0, 0, cw, ch, 0, 0)
    require(isinstance(fragment, dict) and set(fragment) == {"source_origin", "size", "destination"}
            and pair(fragment["source_origin"]) and pair(fragment["size"], 1)
            and pair(fragment["destination"]), "A fragment requires integer origins and native size")
    sx, sy = fragment["source_origin"]
    width, height = fragment["size"]
    dx, dy = fragment["destination"]
    require(sx + width <= cw and sy + height <= ch and dx + width <= ow and dy + height <= oh,
            "Candidate fragment is outside the source or output canvas")
    return (sx, sy, width, height, dx, dy)


def repair_placement(plan, crop, fragment, size):
    """Map a verified native input crop into the protected output canvas."""
    scope = plan["protection"]
    origin = crop["origin"] if crop else [0, 0]
    expected = crop["size"] if crop else scope["canvas"]
    require(size == expected, "Repair output dimensions differ from the input grid")
    sx, sy, width, height, dx, dy = candidate_placement({"size": size}, scope, fragment)
    explicit = plan.get("repair_crop")
    if explicit is not None:
        require(explicit == {"crop": crop, "fragment": fragment}, "Repair differs from the planned transform")
    else:
        require([dx - sx, dy - sy] == origin, "Repair placement differs from the verified crop origin")
    left, top, w, h = plan["repair_bounds"]
    require(dx <= left and dy <= top and left + w <= dx + width and top + h <= dy + height,
            "Repair fragment does not cover the editable mask")
