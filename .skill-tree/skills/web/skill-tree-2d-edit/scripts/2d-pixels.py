"""Composite allowed pixels and verify the protected base after lossless export."""

import json
from pathlib import Path
import struct
import tempfile
import zlib


MASKED = "masked"
EXPAND = "expand"
PNG_COLOR_TYPES = {"gray": 0, "rgb24": 2, "ya8": 4, "rgba": 6}


def exact_input(root, spec, label, images, sources):
    sources.require(isinstance(spec, dict) and isinstance(spec.get("sha256"), str),
                    f"Pin the exact SHA-256 for {label}")
    facts, image = images.image(root, spec, label, sources)
    sources.require(image["native_png"], f"{label} requires an 8-bit native PNG sample format")
    return facts, image


def pin(facts):
    return {key: facts[key] for key in ("path", "sha256", "size", "pixel_format", "color_sha256")}


def check_representation(base_facts, other_facts, label, sources):
    for key in ("pixel_format", "color_sha256"):
        sources.require(base_facts[key] == other_facts[key], f"{label} differs from the base {key}")


def read_mask(root, spec, label, canvas, images, sources):
    facts, image = exact_input(root, spec, label, images, sources)
    sources.require(image["pixel_format"] == "gray" and image["size"] == canvas,
                    f"{label} needs native grayscale PNG samples in the exact output dimensions")
    return pin(facts), image["pixels"]


def geometry(root, request, base_facts, images, sources):
    mode = request.get("mode")
    canvas = request.get("canvas")
    offset = request.get("base_offset", [0, 0])
    sources.require(mode in (MASKED, EXPAND) and images.pair(canvas, 1)
                    and canvas[0] * canvas[1] <= images.MAX_PIXELS and images.pair(offset),
                    "Select masked or expand, a bounded canvas and an integer base offset")
    base_width, base_height = base_facts["size"]
    canvas_width, canvas_height = canvas
    x, y = offset
    mask = coverage = None
    scope = {"mode": mode, "canvas": canvas, "base": pin(base_facts), "base_offset": offset}
    if mode == MASKED:
        sources.require(canvas == base_facts["size"] and offset == [0, 0],
                        "A masked edit requires the original canvas dimensions and an identity mapping")
        scope["mask"], mask = read_mask(root, request.get("mask"), "approved mask", canvas, images, sources)
        sources.require(set(mask) == {0, 255}, "An approved mask must contain binary editable and protected pixels")
        if "coverage" in request:
            scope["coverage"], coverage = read_mask(root, request["coverage"], "blend coverage", canvas, images, sources)
            sources.require(not any(weight and not permitted for permitted, weight in zip(mask, coverage)),
                            "Blend coverage extends outside the approved mask")
    else:
        sources.require("base_offset" in request and canvas != base_facts["size"]
                        and x + base_width <= canvas_width and y + base_height <= canvas_height
                        and "mask" not in request and "coverage" not in request,
                        "Expansion requires a larger canvas and a contained, explicit original rectangle")
    scope_sha = sources.digest(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode())
    sources.require("scope_sha256" not in request or request["scope_sha256"] == scope_sha,
                    "Approved geometry, mask or base changed")
    return scope, mask, coverage, scope_sha


def scan_base(base, export, mask, offset, channels):
    base_width, base_height = base["size"]
    output_width, _ = export["size"]
    x_offset, y_offset = offset
    checked = mismatched = 0
    examples = []
    original = base["pixels"]
    rendered = export["pixels"]
    for y in range(base_height):
        for x in range(base_width):
            index = (y + y_offset) * output_width + x + x_offset
            if mask is not None and mask[index]:
                continue
            checked += 1
            base_start = (y * base_width + x) * channels
            output_start = index * channels
            if original[base_start:base_start + channels] != rendered[output_start:output_start + channels]:
                mismatched += 1
                if len(examples) < 16:
                    examples.append({"base": [x, y], "output": [x + x_offset, y + y_offset]})
    return {"preserved": mismatched == 0, "protected_pixels": checked, "mismatched_pixels": mismatched,
            "mismatch_examples": examples}


def candidate_placement(candidate, scope, fragment, images, sources):
    cw, ch = candidate["size"]
    ow, oh = scope["canvas"]
    if fragment is None:
        sources.require(candidate["size"] == scope["canvas"],
                        "Candidate requires the exact output dimensions or an explicit equal-size fragment placement")
        return (0, 0, cw, ch, 0, 0)
    sources.require(isinstance(fragment, dict) and set(fragment) == {"source_origin", "size", "destination"}
                    and images.pair(fragment["source_origin"]) and images.pair(fragment["size"], 1)
                    and images.pair(fragment["destination"]), "A fragment requires integer origins and native size")
    sx, sy = fragment["source_origin"]
    width, height = fragment["size"]
    dx, dy = fragment["destination"]
    sources.require(sx + width <= cw and sy + height <= ch and dx + width <= ow and dy + height <= oh,
                    "Candidate fragment is outside the source or output canvas")
    return (sx, sy, width, height, dx, dy)


def blend_samples(original, patch, alpha):
    if alpha == 255:
        return patch
    return bytes((a * (255 - alpha) + b * alpha + 127) // 255 for a, b in zip(original, patch))


def composite(base, candidate, scope, mask, softness, placement, channels):
    width, height = scope["canvas"]
    base_width, base_height = base["size"]
    bx, by = scope["base_offset"]
    data = bytearray(width * height * channels)
    old_stride = base_width * channels
    for y in range(base_height):
        start = ((y + by) * width + bx) * channels
        data[start:start + old_stride] = base["pixels"][y * old_stride:(y + 1) * old_stride]
    sx, sy, fw, fh, dx, dy = placement
    candidate_stride = candidate["size"][0] * channels
    patch = candidate["pixels"]
    for y in range(height):
        for x in range(width):
            index = y * width + x
            if mask is None:
                if bx <= x < bx + base_width and by <= y < by + base_height:
                    continue
                weight = 255
            else:
                weight = mask[index] if softness is None else softness[index]
                if not weight:
                    continue
            if not (dx <= x < dx + fw and dy <= y < dy + fh):
                raise ValueError(f"Candidate fragment does not cover editable output pixel [{x}, {y}]")
            target = index * channels
            origin = (sy + y - dy) * candidate_stride + (sx + x - dx) * channels
            data[target:target + channels] = blend_samples(
                data[target:target + channels], patch[origin:origin + channels], weight)
    return data


def png_chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def encode_png(base, canvas, samples, channels, images):
    width, height = canvas
    stride = width * channels
    header = struct.pack(">IIBBBBB", width, height, 8, PNG_COLOR_TYPES[base["pixel_format"]], 0, 0, 0)
    metadata = b"".join(png_chunk(name, value) for name, value in base["color_chunks"].items())
    compressor = zlib.compressobj()
    compressed = bytearray()
    for y in range(height):
        compressed.extend(compressor.compress(b"\x00" + samples[y * stride:(y + 1) * stride]))
    compressed.extend(compressor.flush())
    return images.SIGNATURE + png_chunk(b"IHDR", header) + metadata + png_chunk(b"IDAT", compressed) + png_chunk(b"IEND", b"")


def review_regions(scope, mask):
    width, height = scope["canvas"]
    if mask is not None:
        left, top, right, bottom = width, height, 0, 0
        for y in range(height):
            row = mask[y * width:(y + 1) * width]
            first = row.find(255)
            if first >= 0:
                left, top = min(left, first), min(top, y)
                right, bottom = max(right, row.rfind(255) + 1), y + 1
        seam_x, seam_y = max(left - 1, 0), max(top - 1, 0)
        return {"regions": [[left, top, right - left, bottom - top]],
                "transition": [[seam_x, seam_y, min(right + 1, width) - seam_x, min(bottom + 1, height) - seam_y]],
                "boundary_mask": scope["mask"]}
    x, y = scope["base_offset"]
    bw, bh = scope["base"]["size"]
    right, bottom = x + bw, y + bh
    added = [[0, 0, width, y], [0, bottom, width, height - bottom],
             [0, y, x, bh], [right, y, width - right, bh]]
    transition = [[x, y - 1, bw, 2] if y else None,
                  [x, bottom - 1, bw, 2] if bottom < height else None,
                  [x - 1, y, 2, bh] if x else None,
                  [right - 1, y, 2, bh] if right < width else None]
    return {"regions": [rect for rect in added if rect[2] and rect[3]],
            "transition": [rect for rect in transition if rect is not None]}


def operate(root, request, images, sources):
    action = request.get("action")
    common = {"action", "mode", "base", "canvas", "base_offset", "mask", "coverage", "scope_sha256"}
    fields = {"candidate", "fragment", "output"} if action == "compose" else {"export"}
    sources.require(action in ("compose", "verify") and request.keys() <= common | fields,
                    "Select compose or verify with an exact protected-pixel request")
    base_facts, base = exact_input(root, request.get("base"), "pinned base", images, sources)
    scope, mask, softness, scope_sha = geometry(root, request, base_facts, images, sources)
    channels = images.PIXEL_CHANNELS[base["pixel_format"]]
    report = {"schema": 1, "kind": "2d-protected-pixels", "scope": scope, "scope_sha256": scope_sha}
    review = review_regions(scope, mask)
    if action == "compose":
        candidate_facts, candidate = exact_input(root, request.get("candidate"), "candidate", images, sources)
        check_representation(base_facts, candidate_facts, "Candidate", sources)
        placement = candidate_placement(candidate, scope, request.get("fragment"), images, sources)
        raw = composite(base, candidate, scope, mask, softness, placement, channels)
        encoded = encode_png(base, scope["canvas"], raw, channels, images)
        output = sources.local_path(root, request.get("output"), "lossless output")
        inputs = [base_facts["path"], candidate_facts["path"]]
        inputs.extend(scope[key]["path"] for key in ("mask", "coverage") if key in scope)
        sources.require(all(output != sources.local_path(root, name, "input") for name in inputs),
                        "A composed result requires a separate output path")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as temp:
            prepared = Path(temp) / "export.png"
            prepared.write_bytes(encoded)
            internal = {"path": prepared.relative_to(root).as_posix(), "sha256": sources.digest(encoded)}
            export_facts, export = exact_input(root, internal, "prepared export", images, sources)
            check_representation(base_facts, export_facts, "Export", sources)
            verdict = scan_base(base, export, mask, scope["base_offset"], channels)
            sources.require(verdict["preserved"], "Prepared export changed protected pixels")
            sources.publish_file(output, prepared)
        export_facts["path"] = request["output"]
        report.update(candidate=pin(candidate_facts), fragment=request.get("fragment"))
    else:
        export_facts, export = exact_input(root, request.get("export"), "export", images, sources)
        sources.require(export["size"] == scope["canvas"], "Export dimensions differ from the approved canvas")
        check_representation(base_facts, export_facts, "Export", sources)
        verdict = scan_base(base, export, mask, scope["base_offset"], channels)
    report.update(verdict, review=review | {"frame": pin(export_facts), "coordinate_frame": "top-left output pixels"})
    return report
