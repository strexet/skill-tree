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


def materialize(root, request, sources, load=None):
    if request.get("kind") == "recognition-v1":
        return recognition(root, request, sources, load)
    if request.get("kind") == "reference-v1":
        return references(root, request, sources, load)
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


def reference_rubric():
    return dict(
        review=["adaptive", "full"],
        recognition="Choose one anonymous source or mark uncertain before seeing traits.",
        traits="Judge each visible trait at target size as preserved, lost or uncertain. Exclude hidden traits.",
        repair="Compare proposed and expected native xywh regions. Record omissions and any reopened prior fix.",
        human=["source_choice", "visible", "traits", "critical_omissions", "preserved_fixes", "uncertainty"],
        judgments=["accepted", "false_pass", "needless_repair", "reopened", "mask_verdict"],
        resource=["attempt", "status", "local_ms", "provider_ms", "agent_calls", "tokens", "cost", "unit"],
        missing="Keep unknown measurements null. Report numerators and eligible denominators by cohort and category.")


def reference_controls():
    """Abstract pixel controls only. Never count fixture labels as human recognition."""
    for index, (category, feature, detail) in enumerate((
        ("cat", "folded ear", "stylization"), ("cat", "fang", "mirrored"), ("cat", "eye", "hidden"),
        ("bottle", "stopper", "small"), ("bottle", "label", "wrong-mask"), ("bottle", "rim", "translucent"),
        ("unfamiliar-prop", "fin", "undersized"), ("unfamiliar-prop", "grip", "interacting"),
        ("unfamiliar-prop", "loop", "omission"),
    )):
        expected = [[4, 5, 6, 4]]
        if detail == "mirrored":
            expected.append([22, 5, 6, 4])
        proposed = {"wrong-mask": [[20, 5, 6, 4]], "undersized": [[4, 6, 3, 2]]}.get(detail, expected)
        variants = {}
        for variant in range(3):
            markers = (([0, 0, 32, 24], [80, 90 + index * 6, 60, 255]),
                       ([4, 5, 10, 9], [255, 140, 16, 96 if detail == "translucent" else 255]),
                       ([3 + variant, 13, 9, 17], [30, 50, 90, 255]))
            variants[f"group-{index}-{variant}"] = fixture_image(32, 24, markers)
        changes = [([0, 0, 32, 24], [80, 90 + index * 6, 60, 255]),
                   ([3 + index % 3, 13, 9, 17], [30, 50, 90, 255])]
        if detail not in ("hidden", "omission"):
            changes.append(([22, 5, 28, 9] if detail == "mirrored" else [4, 5, 10, 9],
                            [248, 125, 24, 96 if detail == "translucent" else 255]))
        truth = dict(category=category, edit=detail, source=f"group-{index}-{index % 3}",
                     target=[8, 6] if detail == "small" else [32, 24], canvas=[32, 24],
                     traits={feature: {"hidden": "hidden", "mirrored": "mirrored",
                                       "omission": "missing"}.get(detail, "preserved")},
                     critical=[] if detail == "hidden" else [feature],
                     omitted=[feature] if detail == "omission" else [], prior=["body color"],
                     expected=expected, proposed=proposed, coupled=["hand"] if detail == "interacting" else [])
        yield truth, variants, fixture_image(32, 24, changes)


def reference_groups(root, authorization, load, sources):
    """Permission covers the private cohort and labels together. Strip filenames and image metadata."""
    require = sources.require
    findings, images, pixels = (load("2d-" + name) for name in ("findings", "images", "pixels"))
    record = findings.repair_record(root, authorization, "local evaluation grant", sources)
    require(set(record) == {"kind", "authority", "excluded", "groups"} and record["kind"] == "local-evaluation"
            and sources.identifier(record["authority"]) and isinstance(record["groups"], list) and record["groups"]
            and isinstance(record["excluded"], list) and all(map(sources.identifier, record["excluded"])),
            "Identify the permission, excluded development identities and held-out groups")
    names = {v.strip().casefold() for v in record["excluded"]}
    seen = set()

    def clean(spec, size=None):
        require(isinstance(spec, dict) and set(spec) == {"path", "sha256"}, "Select an exact visual file")
        _, decoded = images.image(root, spec, "local visual", sources)
        require(not size or decoded["size"] == size, "Mismatched candidate canvas")
        mode = decoded["pixel_format"]
        require(mode in ("rgb24", "rgba"), "Use RGB or RGBA visual inputs")
        samples = decoded["pixels"]
        if mode == "rgba":
            require(all(v == 255 for v in samples[3::4]), "Use opaque visual plates")
            rgb = bytearray(len(samples) // 4 * 3)
            for channel in range(3):
                rgb[channel::3] = samples[channel::4]
            samples = rgb
        signature = sources.digest(samples)
        require(signature not in seen, "Repeated or leaked held-out visual")
        seen.add(signature)
        return pixels.encode_png(dict(pixel_format="rgb24", color_chunks={}), decoded["size"], samples, 3, images)

    fields = {"category", "edit", "source", "target", "canvas", "traits", "critical", "omitted", "prior",
              "expected", "proposed", "coupled"}
    for group in record["groups"]:
        require(isinstance(group, dict) and set(group) == {"choices", "truth", "candidate"}, "Use a labeled visual group")
        choices, truth = group["choices"], group["truth"]
        require(isinstance(choices, dict) and len(choices) >= 3 and all(map(sources.identifier, choices))
                and isinstance(truth, dict) and set(truth) == fields and sources.identifier(truth["source"])
                and truth["source"] in choices and truth["category"] in ("cat", "bottle", "unfamiliar-prop", "dog", "stemware")
                and sources.identifier(truth["edit"]) and images.pair(truth["target"], 1)
                and images.pair(truth["canvas"], 1) and truth["canvas"][0]*truth["canvas"][1] <= images.MAX_PIXELS,
                "Label the original choice, intended edit, canvas and target size")
        traits = truth["traits"]
        require(isinstance(traits, dict) and traits and all(sources.identifier(k) and v in
                ("preserved", "missing", "mirrored", "hidden") for k, v in traits.items())
                and all(isinstance(truth[k], list) and all(map(sources.identifier, truth[k]))
                        and len(set(truth[k])) == len(truth[k]) for k in ("critical", "omitted", "prior", "coupled"))
                and set(truth["critical"]) <= {k for k in traits if traits[k] != "hidden"}
                and set(truth["omitted"]) <= {k for k in traits if traits[k] == "missing"}, "Supply valid trait truth")
        for key in ("expected", "proposed"):
            boxes = truth[key]
            require(isinstance(boxes, list) and all(isinstance(b, list) and len(b) == 4 for b in boxes),
                    "Use native xywh regions")
            pixels.raster_regions([dict(rectangle=b) for b in boxes], truth["canvas"], sources)
        for label in choices:
            key = label.strip().casefold()
            require(key not in names, "Keep development and held-out identities disjoint")
            names.add(key)
        yield truth, {k: clean(v) for k, v in choices.items()}, clean(group["candidate"], truth["canvas"])


def references(root, request, sources, load):
    import secrets

    require = sources.require
    verify = "manifest" in request
    if verify:
        require(set(request) == {"kind", "manifest"}, "Reopen one frozen evaluation")
        manifest = load("2d-findings").repair_record(root, request["manifest"], "reference manifest", sources)
        folder = sources.file_path(root, request["manifest"]["path"], "reference manifest").parent
        require(folder.name == "private" and request["manifest"]["path"] == (folder / "manifest.json").relative_to(root).as_posix()
                and manifest.get("kind") == "reference-v1" and "authorization" in manifest
                and sources.identifier(manifest.get("seed")), "Use the frozen reference manifest")
        output, authorization, seed = folder.parent, manifest["authorization"], manifest["seed"]
    else:
        require(set(request) in ({"kind", "output"}, {"kind", "output", "authorization"}),
                "Keep source identities and answers out of reviewer requests")
        output = sources.local_path(root, request["output"], "reference output")
        authorization = request.get("authorization")
        seed = "portable" if authorization is None else secrets.token_hex(32)
        if authorization is not None:
            require(not output.exists(), "Use a fresh private evaluation directory")
    public, private = output / "blind", output / "private"
    files = set()

    def persist(folder, name, data):
        target = folder / name
        require(not folder.is_symlink() and not target.is_symlink(), "Reject linked evaluation files")
        if not verify:
            folder.mkdir(parents=True, exist_ok=True)
            publish_bytes(target, data, sources)
        require(target.is_file() and target.read_bytes() == data, "Missing or changed evaluation evidence")
        if folder == public:
            files.add(name)
        return dict(path=name, sha256=sources.digest(data))

    packet, labels = {}, {}
    cohort = "synthetic" if authorization is None else "local-visual"
    groups = reference_controls() if authorization is None else reference_groups(root, authorization, load, sources)
    for truth, choices, candidate in groups:
        key = sources.digest(sources.record_content(dict(truth=truth, candidate=sources.digest(candidate),
                             choices={k: sources.digest(v) for k, v in choices.items()})))
        order = sorted(choices, key=lambda k: sources.digest((seed + key + k).encode()))
        trial = sources.digest((seed + key).encode())[:16]
        require(trial not in labels, "Duplicate trial")
        packet[trial] = dict(target=truth["target"], candidate=persist(public, trial+".png", candidate),
                             choices=[persist(public, f"{trial}-{i}.png", choices[k]) for i, k in enumerate(order, 1)])
        labels[trial] = dict(truth, identity=key, order=order, correct=order.index(truth["source"]) + 1)
    prompts = persist(public, "choices.json", sources.record_content(packet))
    require({p.name for p in public.iterdir()} == files, "Unexpected files in blind packet")
    answers = persist(private, "labels.json", sources.record_content(labels))
    frozen = dict(kind="reference-v1", cohort=cohort, seed=seed, authorization=authorization, rubric=reference_rubric(),
                  prompts=prompts, labels=answers, count=len(labels))
    require(not verify or frozen == manifest, "Changed evaluation manifest")
    persist(private, "manifest.json", sources.record_content(frozen))

    def locate(path):
        return sources.file_pin(root, path.relative_to(root).as_posix(), "evaluation")
    return dict(cohort=cohort, count=len(labels), manifest=locate(private / "manifest.json"),
                blind=locate(public / "choices.json"))


def judgment_counts(label, human, reviews):
    """Preserve eligible denominators. Uncertain replies are neither successes nor failures."""
    visible = {k for k, v in label["traits"].items() if v != "hidden"}
    states = human["traits"]
    critical = set(label["critical"])
    prior = human["prior"]
    if (set(states) != visible or set(prior) != set(label["prior"])
            or any(v not in ("preserved", "lost", "uncertain") for v in [*states.values(), *prior.values()])
            or human["visible"] not in ("yes", "no", "uncertain")
            or type(human["choice"]) is not int or not 0 <= human["choice"] <= len(label["order"])):
        raise ValueError("Supply the blind choice or zero and each visible human judgment")
    lost = sum(states[k] == "lost" for k in critical)
    certain = sum(states[k] != "uncertain" for k in critical)
    needs = True if lost else False if certain == len(critical) else None
    counts = dict(cases=1, correct=int(human["choice"] == label["correct"]), uncertain=int(not human["choice"]),
                  visible=int(human["visible"] == "yes"), visibility_known=int(human["visible"] != "uncertain"),
                  critical_omitted=lost, critical_known=certain, critical_total=len(critical),
                  traits_preserved=list(states.values()).count("preserved"), traits_total=len(states),
                  traits_uncertain=list(states.values()).count("uncertain"),
                  fixes_preserved=list(prior.values()).count("preserved"), fixes_known=len(prior)-list(prior.values()).count("uncertain"))
    for arm, repair in reviews.items():
        counts[arm+"_false_pass"] = int(needs is True and not repair)
        counts[arm+"_needless"] = int(needs is False and repair)
    counts.update(repair_needed=int(needs is True), repair_unneeded=int(needs is False))
    return counts


def recognition(root, request, sources, load):
    import math
    from collections import Counter

    findings, images, provider, review, series = (load("2d-"+k) for k in
                                                ("findings", "images", "provider", "art-review", "series"))
    require = sources.require

    def read(pin):
        return findings.repair_record(root, pin, "recognition evidence", sources)

    def brief(saved):
        return load("2d-brief").open_brief(root, {}, saved, None, load("2d-workflow").route,
                                           load("2d-canon").resolve, sources, load)

    require(set(request) in ({"kind", "study"}, {"kind", "study", "report"}), "Use one pinned trial ledger")
    study = read(request["study"])
    require(set(study) == {"manifest", "cases", "limitations"} and sources.identifier(study["limitations"]),
            "Record the cohort and interpretation limits")
    frozen = references(root, dict(kind="reference-v1", manifest=study["manifest"]), sources, load)
    folder = sources.file_path(root, study["manifest"]["path"], "manifest").parent
    labels = read(sources.file_pin(root, (folder/"labels.json").relative_to(root).as_posix(), "truth"))
    cases = study["cases"]
    live = frozen["cohort"] == "local-visual"
    require(isinstance(cases, dict) and cases.keys() == labels.keys(), "Include every frozen case exactly once")
    groups = {}
    if live:
        for group in read(read(study["manifest"])["authorization"])["groups"]:
            groups[group["truth"]["source"]] = group
    rows, counts, attempts, batches = {}, {}, set(), {}
    arms = ("full", "adaptive")
    for trial, case in cases.items():
        label = labels[trial]
        require(isinstance(case, dict) and set(case) == ({"measurement", "attempts", "human", *arms} if live
                else {"measurement"}), "Retain exact attempts and paired observations")
        measure = read(case["measurement"])
        packet = read(measure["packet"])
        elapsed = measure["local_ms"]
        require(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0, "Invalid local timing")
        inputs = read(packet["evidence"])["inputs"]
        # JSON pins sort map keys. Recover the actual attachment order used by the observers.
        order = packet["required"]
        require(set(order) == inputs["regions"].keys() and len(order) == len(set(order)),
                "Use the same questions in both arms")
        inputs["regions"] = {key: inputs["regions"][key] for key in order}
        require(review.prepare_observations(root, dict(action="prepare-observations", inputs=inputs),
                                            images, pixels=load("2d-pixels"), findings=findings, sources=sources) == packet,
                "Reproduce both review packets on the same inputs")
        row = dict(category=label["category"], shared_local_ms=elapsed,
                   bytes={arm:packet[arm]["total_bytes"] for arm in arms}, recommended=packet["recommended"])
        rows[trial] = row
        total = counts.setdefault(label["category"], Counter())
        if not live:
            choices = read(frozen["blind"])[trial]
            for key, file in (("reference", choices["choices"][label["correct"]-1]), ("candidate", choices["candidate"])):
                require(inputs[key]["sha256"] == file["sha256"], "Wrong synthetic inputs")
            total.update(cases=1, wrong_or_small=int(label["expected"] != label["proposed"]),
                         deliberate_omissions=len(label["omitted"]))
            continue

        group = groups[label["source"]]
        require(inputs["reference"] == group["choices"][label["source"]] and inputs["candidate"] == group["candidate"],
                "Review the same source and candidate as the evaluator")
        history = case["attempts"]
        require(isinstance(history, list) and history, "Missing generation attempts")
        row["attempts"] = []
        for record_pin in history:
            record = read(record_pin)
            name = record["attempt"]
            actual = provider.reopen(root, provider.attempt_dir(root, name, sources), name, findings, sources)
            require(name not in attempts and record == actual and record["status"] in ("failed", "rejected", "succeeded")
                    and [x["file"] for x in record["request"]["images"] if x["role"] == "subject"] == [inputs["reference"]],
                    "Retain each current matched generation record once")
            attempts.add(name)
            row["attempts"].append(dict(id=name, status=record["status"], observed=provider.accounting(record)))
        require(record["status"] == "succeeded" and inputs["candidate"] in record["outcome"]["outputs"],
                "Use the recorded output for both arms")
        human = read(case["human"])
        require(human["trial"] == trial and human["blind"] == frozen["blind"] and sources.identifier(human["response"])
                and sources.identifier(human["evaluator"]), "Link the actual blind response to the trial")
        choice = read(human["source_response"])
        require(choice["blind"] == frozen["blind"] and choice["evaluator"] == human["evaluator"]
                and sources.identifier(choice["response"]) and isinstance(choice["answers"], dict)
                and [v for v in choice["answers"].values() if v["trial"] == trial]
                == [dict(trial=trial, choice=human["choice"])], "Bind the original blind choice before trait disclosure")
        # Both reviewers must have seen the same views of this exact output.
        check = read(case["full"])["inspection"]
        inspection = read(check)
        original = inputs["candidate"]
        facts, _ = images.image(root, original, "study original", sources)
        require(inspection["original"] == original and inspection["actual"] == facts["size"]
                and inspection["brief"] == record["request"]["brief"] and facts["native_png"]
                and human["target"] == inspection["target"]
                and inspection["resampling"] == "ffmpeg scale lanczos", "Wrong study source or resampling")
        raw, _ = images.pinned_bytes(root, original, "study original", sources)
        for key, size in (("target", label["target"]), ("review", read(inspection["brief"])["direction"]["size"])):
            view, decoded = images.image(root, inspection[key], key, sources)
            require(view["size"] == size and view["pixel_format"] == facts["pixel_format"]
                    and view["native_png"], "Wrong study view dimensions or sample format")
            width, height = view["size"]
            expected = images.run_decoder(
                ["ffmpeg", "-v", "error", "-f", "png_pipe", "-i", "pipe:0", "-vf",
                 f"scale={width}:{height}:flags=lanczos", "-frames:v", "1",
                 "-pix_fmt", view["pixel_format"], "-f", "rawvideo", "pipe:1"], raw, key)
            require(decoded["pixels"] == expected, "Study view differs from the original output")
        verdicts = {}
        for arm in arms:
            result = read(case[arm])
            require(read(result["request"]) == packet[arm]["request"] and sources.identifier(result["reviewer"])
                    and sources.identifier(result["batch"]), "Review input or reviewer is missing")
            batch = (arm, result["reviewer"])
            require(batches.setdefault(result["batch"], batch) == batch, "Do not pool different review calls")
            observed = result["review"]
            require(result["inspection"] == check, "Use a shared verified inspection")
            report = series.reopen_comparison(result["comparison"], root, provider, images, findings, sources, brief)
            require(len(report["panels"]) == 1 and report["panels"][0]["candidate"] == inspection["review"]
                    and report["origin"] == inspection["brief"] and type(observed["repair"]) is bool,
                    "Use matching series evidence")
            reviewed = report["request"]["panels"][0]["traits"]
            require(observed["traits"] == {k:[v["status"], v["observation"]] for k, v in reviewed.items()}
                    and set(reviewed) == set(label["traits"]), "Preserve actual reviewer notes")
            verdicts[arm] = observed["repair"]
        require(read(case["full"])["reviewer"] != read(case["adaptive"])["reviewer"], "Use independent reviewers")
        row["judgments"] = judgment_counts(label, human, verdicts)
        total.update(row["judgments"])
    if live:
        directory = sources.local_path(root, provider.ATTEMPTS, "study attempts")
        require({p.parent for p in directory.glob("*/request.json")} ==
                {provider.attempt_dir(root, name, sources) for name in attempts}, "Missing attempts in isolated study")
    report = dict(kind="recognition-results", cohort=frozen["cohort"], study=request["study"], cases=rows,
                  by_category={k:dict(v) for k,v in counts.items()}, limitations=study["limitations"],
                  attempts=len(attempts), review_calls={a:sum(k == a for k,_ in batches.values()) for a in arms},
                  agent_tokens=None, agent_cost=None, arm_duration_ms=None, metric_weights=None)
    if "report" in request:
        require(sources.record_content(read(request["report"])) == sources.record_content(report),
                "Report denominators or observations differ from retained records")
    return report
