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


def blend_samples(original, patch, coverage):
    """Mix straight samples through premultiplied weights, rounding half up."""
    if coverage == 0:
        return original
    if coverage == 255:
        return patch
    left, right = 255 - coverage, coverage
    if len(original) in (2, 4):
        left *= original[-1]
        right *= patch[-1]
        total = left + right
        opacity = (total + 127) // 255
        if not opacity:
            return bytes(len(original))
        colors = ((a * left + b * right + total // 2) // total
                  for a, b in zip(original[:-1], patch[:-1]))
        return bytes(colors) + bytes([opacity])
    return bytes((a * left + b * right + 127) // 255 for a, b in zip(original, patch))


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


def review_regions(scope, mask, images):
    width, height = scope["canvas"]
    if mask is not None:
        left, top, w, h = images.mask_bounds(mask, scope["canvas"])
        right, bottom = left + w, top + h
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
    review = review_regions(scope, mask, images)
    if action == "compose":
        candidate_facts, candidate = exact_input(root, request.get("candidate"), "candidate", images, sources)
        check_representation(base_facts, candidate_facts, "Candidate", sources)
        placement = images.candidate_placement(candidate, scope, request.get("fragment"))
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


def raster_regions(shapes, canvas, sources):
    """Union native, top-left pixel regions. Each byte represents one full binary sample."""
    from math import isqrt, ceil
    from fractions import Fraction

    width, height = canvas
    require = sources.require
    require(isinstance(shapes, list), "Supply a list of native shapes")
    if not shapes:
        return 0
    data = bytearray(width * height)

    def span(y, left, end):
        require(0 <= y < height and 0 <= left < end <= width, "Shape clipped at canvas edge")
        start = y * width + left
        data[start:start + end - left] = b"\xff" * (end - left)

    def numbers(value, count):
        return isinstance(value, list) and len(value) == count and all(type(v) is int for v in value)

    for shape in shapes:
        require(isinstance(shape, dict) and len(shape) == 1, "Use a circle, polygon or rectangle")
        kind, points = next(iter(shape.items()))
        if kind == "rectangle":
            require(numbers(points, 4), "Use integer rectangle coordinates")
            x, y, w, h = points
            require(0 <= y < y + h <= height, "Empty or clipped rectangle")
            for row in range(y, y + h):
                span(row, x, x + w)
        elif kind == "circle":
            require(numbers(points, 3), "Use an integer pixel center and radius")
            x, y, radius = points
            require(radius > 0 and radius <= x < width-radius and radius <= y < height-radius, "Empty or clipped circle")
            for dy in range(-radius, radius+1):
                dx = isqrt(radius*radius - dy*dy)
                span(y+dy, x-dx, x+dx+1)
        else:
            require(kind == "polygon" and isinstance(points, list) and 3 <= len(points) <= 256
                    and all(numbers(p, 2) and 0 <= p[0] <= width and 0 <= p[1] <= height for p in points),
                    "A polygon requires native vertices inside canvas edges")
            # Even-odd fill at pixel centers with left-inclusive, right-exclusive edges.
            edges = [(a, b) if a[1] < b[1] else (b, a) for a, b in zip(points, points[1:] + points[:1])]
            filled = False
            for y in range(min(p[1] for p in points), max(p[1] for p in points)):
                stops = sorted(ceil(x1 + Fraction((2*y+1-2*y1)*(x2-x1), 2*(y2-y1)) - Fraction(1, 2))
                               for (x1, y1), (x2, y2) in edges if y1 <= y < y2)
                for left, end in zip(stops[::2], stops[1::2]):
                    if left < end:
                        span(y, left, end)
                        filled = True
            require(filled, "Empty polygon")
    return int.from_bytes(data, "little")


def repair_geometry(finding, grant, proposal, canvas, sources):
    """Rasterize proposed writes against the independent grant, never against a previous proposal."""
    require = sources.require
    area = canvas[0] * canvas[1]
    require(set(proposal) == {"finding", "authority", "transition", "context", "holes", "moves"}
            and isinstance(grant["locks"], dict) and isinstance(grant["movable"], list)
            and all(sources.identifier(k) for k in grant["locks"])
            and all(sources.identifier(k) for k in grant["movable"])
            and isinstance(proposal["moves"], list) and all(sources.identifier(k) for k in proposal["moves"])
            and set(proposal["moves"]) <= set(grant["movable"]) <= grant["locks"].keys(),
            "Moving a locked feature requires revised permission")
    require(type(grant["limit"]) is int and 0 < grant["limit"] < area, "Set a local pixel limit below the canvas area")

    def render(shapes):
        return raster_regions(shapes, canvas, sources)

    current = render(finding["current"])
    intended = render(finding["intended"])
    require(current or intended, "Locate the defect or intended silhouette")
    transition = render(proposal["transition"])
    context = render(proposal["context"])
    holes = render(proposal["holes"])
    locks = moving = 0
    for name, regions in grant["locks"].items():
        selection = render(regions)
        require(selection, "Empty lock")
        if name in proposal["moves"]:
            moving |= selection
        else:
            locks |= selection
    support = current | intended | transition
    require(not holes & ~support and not holes & ~locks, "Holes must cover declared locks within the proposal")
    writable = support & ~holes
    require(writable and not writable & (locks | context) and not moving & ~writable,
            "Protect locked features and read-only context. Include each authorized move in full")
    require(all(not selection or selection & writable for selection in (current, intended)),
            "A hole eliminates the entire defect or intended extent")
    require(not writable & ~render(grant["allowed"]) and writable.bit_count() // 8 <= grant["limit"],
            "Proposed mask exceeds the original grant or pixel limit")
    samples = writable.to_bytes(area, "little")
    return samples, {k: v.bit_count() // 8 for k, v in
                     dict(current=current, intended=intended, transition=transition, context=context,
                          holes=holes, protected=locks, moved=moving, writes=writable).items()}


def mask_overlay(samples, canvas, images, color=(255, 64, 32)):
    """A transparent overlay for display directly above the unmodified base."""
    layer = bytearray(4 * len(samples))
    for channel, intensity in enumerate((*color, 176)):
        layer[channel::4] = samples.translate(bytes.maketrans(b"\xff", bytes([intensity])))
    return encode_png({"pixel_format": "rgba", "color_chunks": {}}, canvas, layer, 4, images)


def object_export(root, load, base, data, name, gray=False):
    """Write a content-addressed PNG and verify decoded native samples before returning a pin."""
    sources, images = load('2d-sources'), load('2d-images')
    folder = sources.local_path(root, sources.INDEX + '/objects', 'object candidates')
    fmt = dict(base, pixel_format='gray', color_chunks={}) if gray else base
    encoded = encode_png(fmt, base['size'], data, 1 if gray else 4, images)
    saved = load('2d-edit-candidate').image_file(root, folder, name, encoded, sources)
    _, reopened = exact_input(root, saved, name, images, sources)
    sources.require(reopened['pixels'] == data and reopened['size'] == base['size'], 'Native samples changed')
    return saved


def extract(root, request, load, objects):
    sources, images = load('2d-sources'), load('2d-images')
    require = sources.require
    require(set(request) <= {'step', 'source', 'shapes', 'mask', 'reference', 'scope', 'add', 'erase',
                             'foreground', 'shadow', 'exact', 'hidden', 'refinement'}, 'Unknown extraction option')
    objects.pinned(root, request.get('source'))
    _, base = exact_input(root, request['source'], 'source', images, sources)
    require(base['pixel_format'] in ('rgb24', 'rgba'), 'Use an RGB or RGBA still')
    size = base['size']
    n = size[0]*size[1]

    def matte(key):
        objects.pinned(root, request[key], key)
        return read_mask(root, request[key], key, size, images, sources)[1]

    def shapes(key):
        return raster_regions(request.get(key, []), size, sources).to_bytes(n, 'little')

    require(('mask' in request) != ('shapes' in request), 'Propose one native matte or region')
    mask = bytearray(matte('mask') if 'mask' in request else shapes('shapes'))
    scope = matte('scope') if 'scope' in request else bytes([255])*n
    if 'refinement' in request:
        require('scope' in request, 'Limit refinement to an approved scope')
        refined = matte('refinement')
        for i, allowed in enumerate(scope):
            if allowed:
                mask[i] = refined[i]
    add, erase = shapes('add'), shapes('erase')
    hidden = matte('foreground') if 'foreground' in request else bytes(n)
    shadow = matte('shadow') if 'shadow' in request else bytes(n)
    occluded = effects = 0
    for i in range(n):
        if add[i] or erase[i]:
            require(scope[i] and not (add[i] and erase[i]), 'Resolve conflicting or unauthorized correction')
            mask[i] = add[i]
        if mask[i] and (hidden[i] or shadow[i]):
            occluded += int(bool(hidden[i]))
            effects += int(bool(shadow[i]))
            mask[i] = 0
    ref = matte('reference') if 'reference' in request else None
    missed = sum(a == 255 and b != 255 for a, b in zip(ref, mask)) if ref is not None else None
    excess = sum(a == 0 and b > 0 for a, b in zip(ref, mask)) if ref is not None else None
    mixed = sum(0 < a < 255 for a in mask)
    exact = bool(mask == ref and any(mask) and not mixed and not occluded and not request.get('hidden'))
    remedy = 'Use contour correction, another view or scoped reconstruction'
    require(not request.get('exact') or exact, remedy)
    cutout = bytearray(4*n)
    dark, light = bytearray(b'\0\0\0\xff'*n), bytearray(b'\xff'*4*n)
    channels = images.PIXEL_CHANNELS[base['pixel_format']]
    for i, alpha in enumerate(mask):
        if not alpha:
            continue
        j = i*channels
        color = base['pixels'][j:j+channels]
        require(channels == 3 or color[3] == 255, 'Use original layers for translucent source pixels')
        rgba = color[:3]+bytes([alpha])
        cutout[i*4:i*4+4] = rgba
        for canvas in (dark, light):
            sources.over_rgba(canvas, i*4, rgba)
    result = dict(source=request['source'], selection=request, exact=exact, missed=missed, excess=excess,
                  core=mask.count(255), inferred=mixed, hidden=occluded, shadow=effects,
                  hidden_unknown=bool(request.get('hidden')), next_action=None if exact else remedy)
    for name, data in [('cutout', cutout), ('light', light), ('dark', dark), ('mask', mask)]:
        result[name] = object_export(root, load, dict(base, pixel_format='rgba'), data, name, name == 'mask')
    return result


OBJECT_OPERATIONS = {'extract': extract}


def matte(root, job, load, objects):
    """Solve straight foreground on registered plates in the input sample space."""
    sources, images = load('2d-sources'), load('2d-images')
    require = sources.require
    require(set(job) <= {'step', 'material', 'source', 'background', 'mask', 'scope', 'layer',
                         'pair', 'correction', 'truth', 'exact'}, 'Unknown matte option')
    material = job.get('material')
    require(material in ('hair', 'fur', 'fabric', 'glass'), 'Select a coverage material')
    objects.pinned(root, job.get('source'))
    facts, base = exact_input(root, job['source'], 'source', images, sources)
    size = base['size']
    flat = base['pixels']
    require(base['pixel_format'] == 'rgba' and min(flat[3::4]) == 255, 'Select an opaque native RGBA plate')

    def raster(pin, label, opaque=True):
        objects.pinned(root, pin, label)
        other, plate = exact_input(root, pin, label, images, sources)
        check_representation(facts, other, label, sources)
        require(plate['size'] == size and (not opaque or min(plate['pixels'][3::4]) == 255),
                'Register the '+label+' to the source')
        return plate['pixels']

    def gray(key):
        objects.pinned(root, job.get(key), key)
        return read_mask(root, job[key], key, size, images, sources)[1]

    initial, scope = gray('mask'), gray('scope')
    require(any(scope) and set(scope) <= {0, 255}, 'Mark the editable area')
    correction = gray('correction') if 'correction' in job else None
    bg = raster(job['background'], 'background') if 'background' in job else None
    layer = raster(job['layer'], 'layer', False) if 'layer' in job else None
    require(layer is None or bg and correction is None and 'pair' not in job,
            'Use a retained layer with a matching plate')
    if 'pair' in job:
        pair = job['pair']
        require(bg and isinstance(pair, dict), 'Supply both backgrounds')
        other, back = (raster(pair.get(k), 'paired '+k) for k in ('source', 'background'))
    raw = bytearray(len(flat))
    result = bytearray(len(flat))
    doubt = bytearray(len(initial))
    light = bytearray(b'\xff'*len(flat))
    dark = bytearray(b'\0\0\0\xff'*len(initial))

    def clamp(v):
        return min(255, max(0, round(v)))

    for i, old in enumerate(initial):
        j = i*4
        color = flat[j:j+3]
        if old:
            raw[j:j+4] = color+bytes([old])
        a = old
        uncertain = False
        if not scope[i]:
            require(correction is None or correction[i] == old, 'Do not change locked coverage')
            rgba = raw[j:j+4]
            uncertain = bool(old and old != 255)
            if layer is not None:
                uncertain |= layer[j+3] != old or (old and layer[j:j+4] != rgba)
        elif layer is not None:
            rgba = layer[j:j+4]
            check = bytearray(bg[j:j+4])
            sources.over_rgba(check, 0, rgba)
            require(check == flat[j:j+4], 'Retained layer differs from source')
        else:
            if 'pair' in job:
                delta = [back[j+c]-bg[j+c] for c in range(3)]
                norm = sum(v*v for v in delta)
                if norm >= 32**2:
                    transmission = sum(v*(other[j+c]-color[c]) for c, v in enumerate(delta))/norm
                    a = clamp(255*(1-transmission))
                else:
                    uncertain = True
            else:
                uncertain = True
            if correction is not None and correction[i] != old:
                a = correction[i]
            rgb = color
            if a and bg:
                rgb = bytes(clamp((255*color[c]-(255-a)*bg[j+c])/a) for c in range(3))
            rgba = rgb+bytes([a]) if a else bytes(4)
            if bg:
                tests = [(flat, bg)]
                if 'pair' in job:
                    tests.append((other, back))
                for observed, clean in tests:
                    predicted = bytearray(clean[j:j+4])
                    sources.over_rgba(predicted, 0, rgba)
                    uncertain |= any(abs(predicted[c]-observed[j+c]) > 2 for c in range(3))
            uncertain |= 0 < a < 12
        doubt[i] = 255 if uncertain or (material == 'glass' and (rgba[3] or scope[i])) else 0
        result[j:j+4] = rgba
        if rgba[3]:
            sources.over_rgba(dark, j, rgba)
            sources.over_rgba(light, j, rgba)
    truth = raster(job['truth'], 'held out layer', False) if 'truth' in job else None

    def compare(data):
        lost = opaque = error = edge = count = 0
        for i, expected in enumerate(truth[3::4]):
            j = 4*i
            actual = data[j+3]
            lost += int(expected > 0 and not actual)
            opaque += int(0 < expected < 255 and actual == 255)
            error += abs(expected-actual)
            if 0 < expected < 255:
                # The largest residual on black or white also detects baked-in background.
                count += 1
                edge += max(abs((actual*data[j+c]-expected*truth[j+c])/255+(expected-actual)*white)
                            for c in range(3) for white in (0, 1))
        return dict(lost=lost, opaque=opaque, alphaError=error/len(initial), edgeError=edge/max(1, count))

    before, after = (compare(raw), compare(result)) if truth else (None, None)
    if truth:
        for i in range(len(initial)):
            j = i*4
            a, b = result[j+3], truth[j+3]
            if abs(a-b) > 2 or any(abs(a*result[j+c]-b*truth[j+c]) > 2*255 for c in range(3)):
                doubt[i] = 255
    alpha = result[3::4]
    mixed = sum(0 < a < 255 for a in alpha)
    verified = bool(mixed and not any(doubt) and (layer or truth) and material != 'glass'
                    and (not after or not (after['lost'] or after['opaque'] or after['alphaError'])))
    if job.get('exact'):
        require(material != 'glass', 'Cannot transfer refraction as alpha')
        require(verified and (not after or not after['edgeError']), 'Reject opaque or uncertain extraction')
    response = dict(selection=job, status='checked' if verified else 'review', approved=False, mixed=mixed,
                    uncertain=doubt.count(255), before=before, after=after, refractionSupported=False)
    for name, data in [('cutout', result), ('light', light), ('dark', dark), ('mask', alpha), ('uncertainty', doubt)]:
        response[name] = object_export(root, load, base, data, name, name in ('mask', 'uncertainty'))
    return response


OBJECT_OPERATIONS['matte'] = matte
