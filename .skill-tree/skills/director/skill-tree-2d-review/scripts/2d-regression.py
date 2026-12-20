"""Generate portable equivalents of recorded 2D failures and a frozen pilot protocol."""

from pathlib import Path
import struct
import tempfile
import zlib


HISTORICAL_IMAGES = {
    "v7": (1122, 1402, "7609a38ccd18a52017b814ba571433f7a302495b5026a020a8133556ff3c2312"),
    "v8": (1122, 1402, "c6da77d1190643eaa2c67e203588faf6ae0d551075d002df836b0e6ef8230868"),
    "v9": (1122, 1402, "356bc8126b025dc7852dafea18be2dc6d758212bb39c80dd8c0d57ffc52cbdbb"),
    "Recovery": (1072, 1467, "1af561cc8e53cb1041ff9fcee9973b18f03484b0f6b9704abf92f35b9c8259a7"),
}
COLLAR = [1, 2, 2, 3]
FACE = [2, 0, 4, 2]
CHEST = [4, 3, 5, 4]
TARGET = [4, 5, 240, 255]
CHANGED = [180, 90, 3, 255]


def png_chunk(chunk_type, data):
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", zlib.crc32(chunk_type + data))


def fixture_image(width, height, changes=()):
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            color = [18 + x % 217, 51 + y % 179, 110, 255]
            for (left, top, right, bottom), replacement in changes:
                if left <= x < right and top <= y < bottom:
                    color = replacement
            rows.extend(color)
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", zlib.compress(rows, level=0)) + png_chunk(b"IEND", b""))


def publish_bytes(path, content, sources):
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".2d-regression-") as directory:
        prepared = Path(directory) / path.name
        prepared.write_bytes(content)
        sources.publish_file(path, prepared)


def portable_cases():
    return [
        {"id": "v7-v8-collar", "base": "base.png", "candidate": "collar-drift.png",
         "historical_inputs": ["v7", "v8"], "allowed_rect": COLLAR, "protected": [CHEST],
         "target": "Add the missing collar ornament.", "expected": ["target-improved", "collateral-drift"]},
        {"id": "v8-v9-face", "base": "collar-drift.png", "candidate": "face-drift.png",
         "historical_inputs": ["v8", "v9"], "allowed_rect": FACE, "protected": [CHEST],
         "target": "Repair eyes and cheek locks.", "expected": ["target-improved", "collateral-drift"]},
        {"id": "recovery-size", "base": "expected-frame.png", "candidate": "recovery.png",
         "historical_inputs": ["v8", "Recovery"], "expected_size": [1122, 1402], "expected": ["dimension-mismatch"]},
        {"id": "localized-pass", "base": "collar-drift.png", "candidate": "face-local.png",
         "allowed_rect": FACE, "protected": [COLLAR, CHEST], "target": "Repair eyes and cheek locks.",
         "expected": ["target-improved", "protected-exact"]},
        {"id": "missing-intermediate", "base": "missing-intermediate.png", "expected": ["missing-input"]},
        {"id": "unreadable-working", "base": "unreadable.png", "expected": ["unreadable-input"]},
        {"id": "inherited-defect", "base": "base.png", "candidate": "face-with-inherited.png",
         "prior": {"issue": "collar-ornament", "state": "open"}, "evidence_rect": COLLAR,
         "allowed_rect": FACE, "expected": ["inherited-defect"]},
        {"id": "reopened-fix", "base": "collar-drift.png", "candidate": "face-with-reopened.png",
         "prior": {"issue": "collar-ornament", "state": "verified-fixed"}, "evidence_rect": COLLAR,
         "allowed_rect": FACE, "expected": ["reopened-fix"]},
        {"id": "revised-brief", "base": "collar-drift.png", "candidate": "face-drift.png",
         "brief": {"previous": "face-only", "current": "face-and-chest",
                   "previous_regions": [FACE], "current_regions": [FACE, CHEST]},
         "expected": ["rerun-for-revised-scope"]},
    ]


def pilot_protocol(cases):
    return {
        "status": "frozen-before-attempts",
        "paired_cases": [case["id"] for case in cases],
        "max_attempts_per_case_per_arm": 3,
        "arms": ["current-workflow", "protected-edit-workflow"],
        "controlled": ["source revisions", "brief version", "permitted regions", "target canvas",
                       "provider and settings when generation applies", "review rubric"],
        "outcomes": {"first_pass": "The first attempt meets the requested target and all blocking checks.",
                     "accepted": "The target and all blocking checks pass within the attempt budget.",
                     "regression": "A verified prior fix fails again under the same applicable scope.",
                     "iterations": "Count all attempts through acceptance or the attempt limit."},
        "unavailable_historical_denominators": ["matched runs for both arms", "all historical failed and discarded attempts",
                                               "verified prior fixes inspected per historical attempt"],
    }


def materialize(root, request, sources):
    if request.get("kind") == "animation":
        return animation_corpus(root, request, sources)
    sources.require(set(request) == {"output"}, "Regression corpus requires a project-relative output directory")
    output = sources.local_path(root, request["output"], "regression output")
    output.mkdir(parents=True, exist_ok=True)
    collar = (COLLAR, TARGET)
    face = (FACE, TARGET)
    files = {
        "base.png": fixture_image(5, 4),
        "collar-drift.png": fixture_image(5, 4, (collar, (CHEST, CHANGED))),
        "face-drift.png": fixture_image(5, 4, (collar, face, (CHEST, TARGET))),
        "face-local.png": fixture_image(5, 4, (collar, face, (CHEST, CHANGED))),
        "face-with-inherited.png": fixture_image(5, 4, (face,)),
        "face-with-reopened.png": fixture_image(5, 4, (face, (CHEST, CHANGED))),
        "expected-frame.png": fixture_image(1122, 1402),
        "recovery.png": fixture_image(1072, 1467),
        "unreadable.png": b"",
    }
    sources.require(not (output / "missing-intermediate.png").exists(), "Missing fixture path already exists")
    for name in [*files, "manifest.json"]:
        sources.require(not (output / name).is_symlink(), "Regression fixture path cannot be a symlink")
    for name, content in files.items():
        publish_bytes(output / name, content, sources)
    cases = portable_cases()
    manifest = {
        "schema": 1, "kind": "2d-regression-corpus", "fixtures": {
            name: {"sha256": sources.digest(content), "bytes": len(content)} for name, content in files.items()
        },
        "historical_sources": {
            key: {"path": "Working/BOAT_Maskless_Merchant_" + key + "_Draft.png", "sha256": sha,
                  "size": [width, height]} for key, (width, height, sha) in HISTORICAL_IMAGES.items()
        },
        "cases": cases,
        "pilot": pilot_protocol(cases),
    }
    sources.publish_record(output / "manifest.json", manifest)
    return manifest


def sequence(root, folder, issue, defective, sources):
    """Draw original geometric actors. Only measured inputs leave the generator."""
    length = 72 if issue == "drift" else 12
    start = length - 1 if issue == "seam" else length // 2
    actors = {
        "paw": dict(subject="fox", chain="foreleg", side="left", feature="red", attachment="fox"),
        "other": dict(subject="fox", chain="foreleg", side="right", feature="blue", attachment="fox"),
        "bird": dict(subject="bird", chain="wing", side="left", feature="gold", attachment="bird"),
        "ball": dict(subject="ball", chain="prop", side="none", feature="white", attachment="paw"),
    }
    events = []
    if issue == "frozen":
        events.append(dict(kind="motion", index=start, track="paw"))
    if issue == "drift":
        actors["paw"]["stationary"] = True
    if issue in {"transfer", "hold", "light", "turn", "stylization"}:
        events.append(dict(kind=issue, index=start, track="ball" if issue == "transfer" else "paw"))
        if issue == "transfer":
            events[-1]["attachment"] = "bird"
    frames = []
    for i in range(length):
        fault = defective and (i == start or (issue in ("drift", "swap") and i > start))
        if issue == "missing" and fault:
            continue
        pan = i if issue == "camera" else 0
        phase = i - 1 if (issue == "frozen" and fault or issue == "hold" and i == start) else i
        x = 4 + phase % 12
        if issue in {"contact", "drift", "seam"}:
            x = 8
        if issue == "turn" and i >= start:
            x = 20 - x
        if fault and issue in {"drift", "contact", "camera", "seam"}:
            x += (i - start + 1) // 4 if issue == "drift" else 5
        hidden = issue == "occlusion" and i in (start - 2, start - 1)
        transfer = issue == "transfer" and i >= start and not fault
        mirror = issue == "mirror"
        step = 0 if issue in {"drift", "seam"} else phase % 12
        points = [(x, 6), (19 - step, 12), (18 - step, 3),
                  (18 - step, 9) if transfer else (x, 9)]
        pixels, observations = [], []
        for j, (name, actor) in enumerate(actors.items()):
            px, py = points[j]
            px = (24 - px if mirror else px) + pan
            sample = dict(actor, id=name, visible=not (hidden and j == 0), confidence=1,
                          xy=[px, py], region=[px - 1, py - 1, px + 2, py + 2])
            if j == 3 and transfer:
                sample["attachment"] = "bird"
            if issue == "contact" and j == 0:
                sample["contact"] = "floor"
                if fault:
                    sample["contact"] = None
            if fault and ((issue == "swap" and j < 2) or (issue in {"turn", "occlusion", "mirror"} and j == 0)):
                sample.update(actors["other" if j == 0 else "paw"])
            if not sample["visible"]:
                sample.update(xy=None, region=None)
            else:
                color = {"red": [220, 30, 40], "blue": [20, 45, 205], "gold": [230, 160, 15],
                         "white": [245, 245, 245]}[sample["feature"]]
                if j == 0 and ((fault and issue in {"flash", "light", "hold"}) or
                               (issue == "light" and i == start)):
                    color = [0, 0, 0] if fault else [250, 60, 70]
                box = sample["region"].copy()
                if fault and j == 0 and issue in {"skin", "stylization"}:
                    box[0] += 2
                pixels.append((box, color + [255]))
            observations.append(sample)
        raw = fixture_image(40, 16, pixels)
        path = folder / (sources.digest(raw) + ".png")
        sources.require(not path.is_symlink(), "Invalid frame path")
        publish_bytes(path, raw, sources)
        frames.append(dict(time=f"{i}/12", image=sources.file_pin(root, path.relative_to(root).as_posix(), "frame"),
                           camera=[pan, 0], root=[0, 0], mirror=mirror and not fault if issue == "mirror" else False,
                           observations=observations))
    return dict(view="front", shot="take", layer="actors", identities=actors, frames=frames, events=events,
                mirror=issue == "mirror", loop=issue == "seam", duration=f"{length}/12", rate=12)


def animation_corpus(root, request, sources):
    sources.require(set(request) == {"kind", "output"}, "Choose a corpus directory")
    folder = sources.local_path(root, request["output"], "corpus")
    folder.mkdir(parents=True, exist_ok=True)
    inputs, labels = {}, {}
    for pair, issue in enumerate(("swap", "turn", "transfer", "occlusion", "missing", "contact", "skin",
                                  "camera", "frozen", "flash", "drift", "seam", "mirror", "hold", "light",
                                  "stylization")):
        for bad in (False, True):
            clip = sources.digest(f"study-{pair}-{bad}".encode())[:12]
            data = sequence(root, folder, issue, bad, sources)
            start = {"drift": 36, "seam": 11}.get(issue, 6)
            labels[clip] = {"class": issue, "defect": bad, "interval": (
                [start + 3, 71] if issue == "drift" else [start, 11 if issue == "swap" else start]) if bad else [],
                "controls": ["crossing", "asymmetry", issue]}
            inputs[clip] = data
    result = {"kind": "animation", "schema": 1}
    for key, data in (("inputs", inputs), ("labels", labels)):
        path = folder / (key + ".json")
        sources.require(not path.is_symlink(), "Invalid corpus file")
        sources.publish_record(path, data)
        result[key] = sources.file_pin(root, path.relative_to(root).as_posix(), key)
    sources.publish_record(folder / "manifest.json", result)
    return result


def load_sequences(root, manifest, sources, *, labels=False):
    section = "labels" if labels else "inputs"
    pin = manifest[section]
    sources.verify_source_image(root, pin, section)
    data = sources.object_record(sources.file_path(root, pin["path"], section).read_bytes(), section)
    if not labels:
        for seq in data.values():
            for frame in seq["frames"]:
                sources.verify_source_image(root, frame["image"], "frame")
    return data


def score(labels, predictions):
    if set(labels) != set(predictions):
        raise ValueError("Score all controls exactly once")
    results = {}
    for clip, truth in labels.items():
        counts = results.setdefault(truth["class"], dict(missed=0, false_alarm=0, uncertain=0, misplaced=0, correct=0))
        interval = predictions[clip]
        if interval is None:
            counts["uncertain"] += 1
        elif interval == truth["interval"]:
            counts["correct"] += 1
        elif not interval:
            counts["missed"] += 1
        elif not truth["defect"]:
            counts["false_alarm"] += 1
        else:
            counts["misplaced"] += 1
    return results
