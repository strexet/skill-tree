#!/usr/bin/env python3
"""Preserve and verify the exact inputs of a project-local 2D revision."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile


INDEX = ".skill-tree/art-2d"
REVISION_STATUSES = {"proposed", "working", "accepted", "rejected"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identifier(value):
    return isinstance(value, str) and bool(value.strip())


def local_path(root, value, label):
    require(identifier(value), f"{label} requires a project-relative path")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts, f"{label} requires a project-relative path")
    resolved = (root / path).resolve()
    require(resolved.is_relative_to(root) and resolved != root, f"{label} must stay inside the project")
    return resolved


def file_path(root, value, label):
    path = local_path(root, value, label)
    require(path.is_file(), f"Missing {label}: {value}")
    return path


def object_record(content, label):
    value = json.loads(content)
    require(isinstance(value, dict), f"{label} must be a JSON object")
    return value


def digest(content):
    return hashlib.sha256(content).hexdigest()


def image_digest(path):
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def publish_file(path, prepared):
    """Publish complete bytes once, accepting identical concurrent writers."""
    try:
        os.link(prepared, path)
    except FileExistsError:
        require(path.is_file() and image_digest(path) == image_digest(prepared),
                f"{path.name} already exists with different content")


def record_content(response):
    return (json.dumps(response, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def publish_record(path, response):
    content = record_content(response)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        prepared = Path(directory) / "record.json"
        prepared.write_bytes(content)
        publish_file(path, prepared)


def identity_key(value, label):
    require(identifier(value), f"Missing or invalid {label}")
    return digest(value.encode("utf-8"))


def revision_directory(asset):
    return Path(INDEX) / "revisions" / identity_key(asset, "asset")


def revision_file(root, asset, revision):
    path = revision_directory(asset) / (identity_key(revision, "revision") + ".json")
    return local_path(root, path.as_posix(), "revision index")


def read_revision(root, asset, revision):
    path = revision_file(root, asset, revision)
    require(path.is_file(), f"Missing indexed revision: {asset} / {revision}")
    raw = path.read_bytes()
    record = object_record(raw, "indexed revision")
    require(record.get("schema") == 1 and record.get("asset") == asset and record.get("revision") == revision,
            f"Indexed revision identity changed: {asset} / {revision}")
    return record, digest(raw)


def revision_reference(root, identity):
    require(isinstance(identity, dict) and set(identity) == {"asset", "revision"},
            "A revision reference requires the exact asset and revision")
    record, fingerprint = read_revision(root, identity["asset"], identity["revision"])
    return {**identity, "sha256": fingerprint}, record["image"]


def verify_source_image(root, image, label):
    fingerprint = artifact_digest(root, image, label)
    require(fingerprint == image["sha256"], f"Changed bytes for {label}: {image['path']}")


def verify_shared_source_path(root, supplied, reference, label):
    supplied_name = supplied.get("original_path", supplied["path"])
    reference_name = reference.get("original_path", reference["path"])
    supplied_paths = {local_path(root, path, label) for path in (supplied["path"], supplied_name)}
    reference_paths = {local_path(root, path, label) for path in (reference["path"], reference_name)}
    require(supplied_paths.isdisjoint(reference_paths) or supplied["sha256"] == reference["sha256"],
            f"Bytes differ from {label}: {supplied_name}")


def file_pin(root, path, label, retain=False, previous=None):
    file = local_path(root, path, label) if retain else file_path(root, path, label)
    if not retain:
        return {"path": path, "sha256": image_digest(file)}

    if not file.exists() and previous and previous.get("original_path") == path:
        archived = file_path(root, previous["path"], f"retained {label}")
        require(image_digest(archived) == previous["sha256"], f"Changed bytes for retained {label}: {previous['path']}")
        return previous
    require(file.is_file(), f"Missing {label}: {path}")
    blobs = local_path(root, f"{INDEX}/blobs", "retained inputs")
    blobs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=blobs) as directory:
        staged = Path(directory) / "input"
        shutil.copyfile(file, staged)
        fingerprint = image_digest(staged)
        blob = blobs / fingerprint
        publish_file(blob, staged)
    return {"path": blob.relative_to(root).as_posix(), "sha256": fingerprint, "original_path": path}


def crop_record(value):
    require(isinstance(value, dict) and set(value) == {"name", "frame", "origin", "size"}
            and identifier(value["name"]) and identifier(value["frame"]),
            "A crop requires a name, coordinate frame, origin and size")
    for key, minimum in (("origin", 0), ("size", 1)):
        pair = value[key]
        require(isinstance(pair, list) and len(pair) == 2 and all(type(n) is int and n >= minimum for n in pair),
                f"Invalid crop {key}")
    return value


def mask_pin(root, mask, label):
    if isinstance(mask, str):
        mask = {"path": mask, "frame": "top-left source pixels", "origin": [0, 0]}
    require(isinstance(mask, dict) and set(mask) == {"path", "frame", "origin"}
            and identifier(mask["frame"]), f"Invalid mask coordinates for {label}")
    origin = mask["origin"]
    require(isinstance(origin, list) and len(origin) == 2 and all(type(n) is int and n >= 0 for n in origin),
            f"Invalid mask origin for {label}")
    return {**file_pin(root, mask["path"], f"mask for {label}"), "frame": mask["frame"], "origin": origin}


def pin_input(root, item, index, previous):
    label = f"input {index + 1}"
    require(isinstance(item, dict) and set(item) <= {"role", "path", "missing", "retain", "crop", "mask", "source_revision"}
            and identifier(item.get("role")), f"Invalid source {label}")
    label += f" ({item['role']})"
    require(("path" in item) != ("missing" in item), f"Provide a path or a missing-input label for {label}")
    entry = {"role": item["role"]}
    if "missing" in item:
        require(identifier(item["missing"]) and "retain" not in item, f"Invalid missing source {label}")
        entry["missing"] = item["missing"]
    else:
        retain = item.get("retain", False)
        require(type(retain) is bool, f"Invalid retain flag for {label}")
        entry["file"] = file_pin(root, item["path"], label, retain, previous.get("file"))
    if "source_revision" in item:
        entry["source_revision"], reference_image = revision_reference(root, item["source_revision"])
        if "file" in entry:
            source_label = f"source revision for {label}"
            verify_source_image(root, reference_image, source_label)
            verify_shared_source_path(root, entry["file"], reference_image, source_label)
    if "crop" in item:
        require("source_revision" in entry, f"Crop requires a source revision for {label}")
        entry["crop"] = crop_record(item["crop"])
    if "mask" in item:
        require("source_revision" in entry, f"Mask requires a source revision for {label}")
        entry["mask"] = mask_pin(root, item["mask"], label)
    return entry


def verified_whole_approval(root, record, supplied=None):
    if supplied is not None:
        require(isinstance(supplied, dict) and set(supplied) == {"path", "sha256"},
                "A base approval requires an exact record pin")
        options = [supplied]
    else:
        options = [item["file"] for item in record["inputs"] if item.get("role") == "owner-approval" and "file" in item]
    expected = {key: record[key] for key in ("asset", "target_use", "revision")}
    expected.update(kind="owner-approval", scope="whole-image", image_sha256=record["image"]["sha256"])
    for item in options:
        raw = file_path(root, item["path"], "owner approval").read_bytes()
        require(digest(raw) == item["sha256"], "Indexed owner approval bytes changed")
        decision = object_record(raw, "owner approval")
        if all(decision.get(key) == value for key, value in expected.items()):
            return {key: item[key] for key in ("path", "sha256")}
    raise ValueError("An accepted base requires exact whole-image approval")


def register(root, request, *, expected=None):
    required = {"asset", "revision", "status", "target_use", "image"}
    require(required <= request.keys() <= required | {"aliases", "parent", "prompt", "inputs"},
            "Registration requires asset, revision, status, target_use and image")
    asset, revision = request["asset"], request["revision"]
    path = revision_file(root, asset, revision)
    status = request["status"]
    require(isinstance(status, str) and status in REVISION_STATUSES, "Invalid revision status")
    require(identifier(request["target_use"]), "Select a target use for the revision")
    aliases, inputs, prompt = request.get("aliases", []), request.get("inputs", []), request.get("prompt")
    require(isinstance(aliases, list) and all(identifier(alias) for alias in aliases), "Invalid source aliases")
    require(len(aliases) == len(set(aliases)), "Duplicate source alias")
    require(isinstance(inputs, list), "Source inputs require an ordered list")
    require(prompt is None or isinstance(prompt, str), "Prompt requires literal text")
    parent = request.get("parent")
    require(parent is None or (identifier(parent) and parent != revision), "Invalid parent revision")
    previous = read_revision(root, asset, revision)[0] if path.is_file() else {}
    existing_inputs = previous.get("inputs", [])
    pinned = [pin_input(root, item, index, existing_inputs[index] if index < len(existing_inputs) else {})
              for index, item in enumerate(inputs)]
    record = {
        "schema": 1, "asset": asset, "revision": revision, "status": status, "target_use": request["target_use"],
        "image": file_pin(root, request["image"], "revision image", status == "rejected", previous.get("image")),
        "aliases": sorted(aliases), "prompt": prompt,
        "parent": revision_reference(root, {"asset": asset, "revision": parent})[0] if parent is not None else None,
        "inputs": pinned,
    }
    if expected is not None:
        observed = {"image": record["image"]["sha256"], "parent": record["parent"]["sha256"],
                    "inputs": {item["role"]: item["file"]["sha256"] for item in record["inputs"]}}
        observed.update({item["role"]: item["source_revision"]["sha256"] for item in record["inputs"]
                         if "source_revision" in item})
        require(observed == expected, "Accepted revision bytes differ from the reviewed image, parent or evidence")
    publish_record(path, record)
    return reopen(root, {"asset": asset, "revision": revision})


def resolve_alias(root, asset, alias):
    require(identifier(alias), "Provide an exact alias")
    matches = []
    directory = local_path(root, revision_directory(asset).as_posix(), "revision index")
    for path in directory.glob("*.json"):
        record = object_record(path.read_bytes(), "indexed revision")
        require(path == revision_file(root, asset, record.get("revision")) and record.get("asset") == asset,
                "Indexed revision identity changed")
        if alias in record.get("aliases", []):
            matches.append(record["revision"])
    require(matches, f"Unknown source alias: {alias}")
    require(len(matches) == 1, f"Ambiguous source alias {alias}: select an exact revision from {', '.join(sorted(matches))}")
    return matches[0]


def verify_pin(root, pin, label, read_digest, issues):
    try:
        require(isinstance(pin, dict) and identifier(pin.get("sha256")), f"Invalid pin for {label}")
        observed = read_digest(root, pin, label)
        reference = pin.get("path") or pin.get("revision")
        require(observed == pin["sha256"], f"Changed bytes for {label}: {reference}")
    except (ValueError, OSError) as error:
        issues.append(str(error))


def artifact_digest(root, pin, label):
    return image_digest(file_path(root, pin.get("path"), label))


def recorded_revision_digest(root, pin, label):
    require(identifier(pin.get("asset")) and identifier(pin.get("revision")), f"Invalid {label}")
    return read_revision(root, pin["asset"], pin["revision"])[1]


def verify_input_revision(root, item, label, issues):
    pin = item["source_revision"]
    try:
        record, fingerprint = read_revision(root, pin["asset"], pin["revision"])
        require(fingerprint == pin["sha256"], f"Changed bytes for {label}: {pin['revision']}")
        image = record["image"]
        verify_source_image(root, image, label)
        if "file" in item:
            verify_shared_source_path(root, item["file"], image, label)
    except (ValueError, OSError, KeyError, TypeError) as error:
        issues.append(f"{label}: {error}")


def reopen(root, request):
    require(set(request) in ({"asset", "revision"}, {"asset", "alias"}),
            "Reopen requires an asset and either an exact revision or an alias")
    asset = request["asset"]
    revision = request["revision"] if "revision" in request else resolve_alias(root, asset, request["alias"])
    record, fingerprint = read_revision(root, asset, revision)
    issues = []
    verify_pin(root, record.get("image"), "revision image", artifact_digest, issues)
    if record.get("parent") is not None:
        verify_pin(root, record["parent"], "parent revision", recorded_revision_digest, issues)
    inputs = record.get("inputs")
    require(isinstance(inputs, list) and all(isinstance(item, dict) for item in inputs), "Invalid indexed inputs")
    for index, item in enumerate(inputs, 1):
        label = f"input {index} ({item.get('role')})"
        if "missing" in item:
            issues.append(f"Missing historical {label}: {item['missing']}")
        else:
            verify_pin(root, item.get("file"), label, artifact_digest, issues)
        if "source_revision" in item:
            verify_input_revision(root, item, f"source revision for {label}", issues)
        if "mask" in item:
            verify_pin(root, item["mask"], f"mask for {label}", artifact_digest, issues)
    return {"record": record, "record_sha256": fingerprint, "reproducible": not issues, "issues": issues}


def over_rgba(canvas, offset, rgba, coverage=255):
    alpha = (rgba[3]*coverage + 127)//255
    if not alpha:
        return
    under = canvas[offset+3]*(255-alpha)
    total = 255*alpha + under
    for channel in range(3):
        value = rgba[channel]*255*alpha + canvas[offset+channel]*under
        canvas[offset+channel] = (value + total//2)//total
    canvas[offset+3] = (total+127)//255


def layers(root, request, load, objects):
    """Retain the creation inputs by content and measure a fresh source-over assembly."""
    images = load('2d-images')
    opening = 'manifest' in request
    if opening:
        require(set(request) == {'step', 'manifest'}, 'Reopen a single pinned composition')
        original = object_record(objects.pinned(root, request['manifest']).read_bytes(), 'composition')
        request = original
    require(identifier(request.get('revision')), 'Select a creation revision')

    def retain(pin, gray=False):
        objects.pinned(root, pin, 'layer')
        archived = file_pin(root, pin['path'], 'layer', retain=not opening)
        require(archived['sha256'] == pin['sha256'], 'Layer changed while archiving')
        archived.pop('original_path', None)
        facts, raster = images.image(root, archived, 'layer', load('2d-sources'))
        require(facts['native_png'] and facts['pixel_format'] == ('gray' if gray else 'rgba'),
                'Use native straight RGBA and grayscale mask PNGs')
        archived.update({k: facts[k] for k in ('color_sha256', 'size', 'pixel_format')})
        archived['samples'] = digest(raster['pixels'])
        return archived, raster['pixels']

    source, frame = retain(request.get('source'))
    rows = request.get('layers', [])
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), 'Supply ordered layers')
    order = [row.get('id') for row in rows]
    objects.names(order)
    require(order == request.get('order', []), 'Confirm the original layer order')
    result = dict(revision=request['revision'], source=source, order=order, layers=[], exact=False,
                  different=None, unavailable=['layers', 'hidden background'])
    if rows:
        require(request.get('alpha') == 'straight', 'Use straight alpha')
        plate, samples = retain(request.get('plate'))
        require(all(plate[k] == source[k] for k in ('size', 'color_sha256')), 'Plate representation differs')
        result.update(plate=plate, alpha='straight', unavailable=[])
        width, height = source['size']
        canvas = bytearray(samples)
        ids = {row['id'] for row in rows if row.get('kind') == 'object'}
        for row in rows:
            require(row.get('provenance') in ('original', 'separate', 'inferred'), 'Identify layer provenance')
            if row.get('kind') != 'object':
                require(row.get('kind') in ('shadow', 'reflection', 'contact', 'foreground')
                        and row.get('owners') and objects.names(row['owners']) <= ids, 'Identify effect owners')
            image, data = retain(row.get('image'))
            require(image['color_sha256'] == source['color_sha256'], 'Layer color metadata differs')
            item = dict(row, image=image)
            w, h = image['size']
            x, y = objects.vector(row.get('at'), 2, 'placement', True)
            ax, ay = objects.vector(row.get('anchor'), 2, 'anchor', True)
            require(0 <= ax < w and 0 <= ay < h and 0 <= x <= width-w and 0 <= y <= height-h,
                    'Layer or anchor out of bounds')
            mask = None
            if 'mask' in row:
                item['mask'], mask = retain(row['mask'], True)
                require(item['mask']['size'] == image['size'], 'Match mask dimensions')
            for i in range(w*h):
                offset = 4*((y+i//w)*width+x+i%w)
                over_rgba(canvas, offset, data[4*i:4*i+4], mask[i] if mask else 255)
            result['layers'].append(item)
            if row['provenance'] == 'inferred':
                result['unavailable'].append(row['id'])
        result['different'] = sum(frame[i:i+4] != canvas[i:i+4] for i in range(0, len(frame), 4))
        result['exact'] = not result['different'] and not result['unavailable']
    if opening:
        require(result == original, 'Composition metadata changed')
    path = local_path(root, f"{INDEX}/compositions/{digest(record_content(result))}.json", 'composition')
    publish_record(path, result)
    return dict(result, manifest=file_pin(root, path.relative_to(root).as_posix(), 'composition'))


OBJECT_OPERATIONS = {'layers': layers}
