"""Gate a working revision on candidate evidence, regressions and owner approval."""

import json


def owner_decision(root, request, identity, findings, sources):
    supplied = request.get("approval")
    if supplied is None:
        return {"status": "missing"}
    approval = findings.json_record(root, supplied, "owner art approval", sources)
    expected = {key: value for key, value in identity.items() if key != "candidate_sha256"}
    expected.update(kind="owner-approval", image_sha256=identity["candidate_sha256"])
    if any(approval.get(key) != value for key, value in expected.items()):
        return {"status": "scope-mismatch", "evidence": supplied}
    scope = approval.get("scope")
    if scope == "whole-image":
        return {"status": "whole-image", "evidence": supplied}
    if isinstance(scope, dict) and set(scope) == {"region"} and sources.identifier(scope["region"]):
        return {"status": "region", "region": scope["region"], "evidence": supplied}
    return {"status": "scope-mismatch", "evidence": supplied}


def visual_record(root, pin, label, findings, sources):
    def unique_fields(pairs):
        record = {}
        for key, value in pairs:
            sources.require(key not in record, f"Duplicate field in {label}: {key}")
            record[key] = value
        return record

    raw = findings.pinned(root, pin, label, sources).read_bytes()
    sources.require(sources.digest(raw) == pin["sha256"], f"Changed bytes for {label}")
    record = json.loads(raw, object_pairs_hook=unique_fields)
    sources.require(isinstance(record, dict), f"{label} must be a JSON object")
    return record


def visual_verdict(root, request, identity, properties, images, findings, sources):
    supplied = request.get("visual")
    if supplied is None:
        return {"status": "missing"}
    observed = visual_record(root, supplied, "visual review", findings, sources)
    sources.require(observed.get("kind") == "2d-visual-verdict"
                    and all(observed.get(key) == value for key, value in identity.items()),
                    "Visual verdict does not match the candidate, base and reviewed scope")
    panels = observed.get("checks")
    names = {"target", "seam", "neighbors", "full-frame", "thumbnail"}
    if properties:
        names.update("property:" + item for item in properties)
    sources.require(isinstance(panels, dict) and set(panels) == names, "Visual review requires every requested panel and property")
    for value in panels.values():
        sources.require(value in ("pass", "fail"), "Visual review checks require pass or fail")
    evidence = observed.get("evidence")
    sources.require(isinstance(evidence, list) and evidence, "Visual verdict requires pinned review evidence")
    # A report is either one named panel or a montage indexed by check.
    # Read it once even when several checks share the same report.
    observations = {}
    seen = set()
    for pin in evidence:
        report = visual_record(root, pin, "review panel", findings, sources)
        rows = report.get("panels")
        sources.require(report.get("identity") == identity and isinstance(rows, dict) and rows,
                        "Panel evidence requires the exact review identity and named panels")
        for name, row in rows.items():
            sources.require(name in names and name not in observations and isinstance(row, dict)
                            and row.get("check") == name and row.get("result") == panels[name],
                            "Duplicate, unrelated or mismatched review panel")
            note = row.get("observation")
            normalized = " ".join(note.casefold().split()) if isinstance(note, str) else ""
            sources.require(sum(c.isalnum() for c in normalized) >= 6
                            and normalized not in {name.casefold(), "passed", "failed", "looks good", "no issues"}
                            and normalized not in seen,
                            "Each panel requires a distinct visual observation")
            seen.add(normalized)
            observations[name] = {"observation": note, "report": pin, "label": name}
    sources.require(set(observations) == names, "Missing evidence for a requested panel or property")
    failed = sorted(name for name, result in panels.items() if result == "fail")
    return {"status": "failed" if failed else "passed", "failed": failed, "checks": panels,
            "evidence": supplied, "panels": evidence, "observations": observations}


def verify_protection(root, request, base, candidate, images, pixels, sources):
    protection = request.get("protection")
    if not isinstance(protection, dict) or not isinstance(protection.get("scope_sha256"), str):
        return {"status": "missing"}
    allowed = {"mode", "canvas", "mask", "coverage", "base_offset", "scope_sha256"}
    sources.require(protection.keys() <= allowed, "Invalid stored pixel protection scope")
    try:
        evidence = pixels.operate(root, protection | {"action": "verify", "base": base, "export": candidate}, images, sources)
    except (OSError, ValueError) as error:
        return {"status": "failed", "error": str(error)}
    return {"status": "passed" if evidence["preserved"] else "failed", "report": evidence}


def inherited_findings(root, request, identity, findings, sources):
    regression = request.get("findings", {})
    sources.require(isinstance(regression, dict) and regression.keys() <= {"prior", "new", "observations", "exceptions"},
                    "Review findings may supply a prior report and current finding evidence")
    baseline = request.get("base_revision")
    selected = regression.get("prior")
    if baseline is not None:
        sources.require(isinstance(baseline, dict) and set(baseline) == {"asset", "revision"}
                        and baseline["asset"] == identity["asset"], "Select the exact indexed review base")
        opened = sources.reopen(root, baseline)
        record = opened["record"]
        sources.require(opened["reproducible"] and record["status"] in {"working", "accepted"}
                        and record["target_use"] == identity["target_use"]
                        and record["image"]["sha256"] == identity["base_sha256"], "Indexed review base differs from the selected input")
        if record["status"] == "accepted":
            sources.verified_whole_approval(root, record, request.get("base_approval"))
        inputs = [row["file"] for row in record["inputs"] if row["role"] == "accepted-findings"]
        sources.require(len(inputs) <= 1, "The indexed base has more than one accepted findings report")
        if inputs:
            automatic = {key: inputs[0][key] for key in ("path", "sha256")}
            sources.require(selected is None or selected == automatic, "Prior findings differ from the accepted base")
            selected = automatic
    if selected is not None:
        prior = findings.json_record(root, selected, "accepted baseline findings", sources)
        sources.require(isinstance(prior.get("candidate"), dict) and prior["candidate"].get("sha256") == identity["base_sha256"],
                        "Prior findings do not belong to the exact review base")
        regression = regression | {"prior": selected}
    return regression


def review(root, request, images, pixels, findings, sources, *, subject=None, original=None, assembly=False):
    if request.get("action") == "prepare-observations" and original is None:
        return prepare_observations(root, request, images, pixels, findings, sources)
    allowed = {"mode", "asset", "view", "target_use", "brief", "revision", "base", "candidate", "protection",
               "change", "findings", "visual", "approval", "base_revision", "base_approval", "plan_sha256"}
    if subject:
        allowed.add("subject_review")
    mode = request.get("mode")
    names = ("asset", "view", "target_use", "brief", "revision")
    sources.require(request.keys() <= allowed and mode in ("strict", "broad")
                    and all(sources.identifier(request.get(name)) for name in names),
                    "Art review requires an asset, view, target use, brief, candidate revision and explicit mode")
    base_pin, candidate_pin = request.get("base"), request.get("candidate")
    findings.pinned(root, base_pin, "review base", sources)
    findings.pinned(root, candidate_pin, "review candidate", sources)
    base_facts, base = images.image(root, base_pin, "review base", sources)
    candidate_facts, candidate = images.image(root, candidate_pin, "review candidate", sources)
    identity = {name: request[name] for name in names}
    identity.update(mode=mode, base_sha256=base_facts["sha256"], candidate_sha256=candidate_facts["sha256"])
    if "plan_sha256" in request:
        plan_sha = request["plan_sha256"]
        sources.require(isinstance(plan_sha, str) and len(plan_sha) == 64
                        and set(plan_sha) <= set("0123456789abcdef"), "Provide an exact edit plan hash")
        identity["plan_sha256"] = plan_sha

    likeness = None
    if subject:
        series, provider, reopen = subject
        origins = [provider.managed_origin(root, pin, sources) for pin in (base_pin, candidate_pin, original) if pin]
        if request.get("base_revision"):
            baseline = request["base_revision"]
            sources.require(isinstance(baseline, dict) and set(baseline) == {"asset", "revision"},
                            "Select the exact indexed review base")
            record, _ = sources.read_revision(root, **baseline)
            origins.extend(item["file"] for item in record["inputs"] if item["role"] == "subject-origin")
        if "subject_review" in request:
            pin = request["subject_review"]
            report = series.reopen_comparison(pin, root, provider, images, findings, sources, reopen)
            likeness = next((p for p in report["panels"] if p["candidate"] == candidate_pin), None)
            sources.require(likeness and all(identity[k] == v for k, v in likeness["scope"].items()),
                            "Use a comparison for the current candidate, brief, target and view")
            for origin in filter(None, origins):
                brief = reopen(findings.json_record(root, origin, "original subject", sources))
                sources.require(brief["subject_profile"]["sha256"] == report["profile_sha256"],
                                "Keep the original subject profile through local edits")
            likeness = dict(likeness, comparison=pin, origin=report["origin"])
            identity["subject_review_sha256"] = pin["sha256"]
        elif any(origins):
            likeness = {"eligible": False, "status": "missing"}

    properties = ["interactions"] if assembly else []
    if mode == "strict":
        sources.require("change" not in request, "Use a separate broad review for intentional full-frame changes")
        protection = verify_protection(root, request, base_pin, candidate_pin, images, pixels, sources)
    else:
        change = request.get("change")
        sources.require(isinstance(change, dict) and set(change) == {"previous_brief", "properties", "reason"}
                        and sources.identifier(change["previous_brief"]) and change["previous_brief"] != identity["brief"]
                        and sources.identifier(change["reason"]) and "protection" not in request,
                        "Broad review requires a revised brief, the affected properties and an explicit reason")
        properties = change["properties"]
        sources.require(isinstance(properties, list) and properties and all(sources.identifier(p) for p in properties)
                        and len(set(properties)) == len(properties), "Broad review requires distinct affected properties")
        protection = {"status": "intentional-broad-change", "change": change}
    if mode == "strict":
        requested_scope = request.get("protection")
        identity["scope_sha256"] = requested_scope.get("scope_sha256") if isinstance(requested_scope, dict) else None
    else:
        identity["scope_sha256"] = sources.digest(json.dumps(request["change"], sort_keys=True, ensure_ascii=False).encode())

    regression = inherited_findings(root, request, identity, findings, sources)
    offset = protection["report"]["scope"]["base_offset"] if protection["status"] == "passed" else [0, 0]
    mapped = base["size"] == candidate["size"] or protection["status"] == "passed"
    findings_report = findings.evaluate(root, regression | {"scope": {"asset": identity["asset"], "view": identity["view"]},
                                        "brief": identity["brief"], "candidate": candidate_pin}, images, sources,
                                        offset=offset if mapped else None)
    visual = visual_verdict(root, request, identity, properties, images, findings, sources)
    approval = owner_decision(root, request, identity, findings, sources)
    blockers = []
    if likeness and not likeness["eligible"]:
        blockers.append("subject-likeness")
    if base["size"] == candidate["size"] and base["pixel_format"] == candidate["pixel_format"] and base["pixels"] == candidate["pixels"]:
        blockers.append("unchanged-candidate")
    if protection["status"] in ("missing", "failed"):
        blockers.append("pixel-protection")
    if visual["status"] != "passed":
        blockers.append("visual-review")
    if findings_report["blocking"]:
        blockers.append("visual-regressions")
    if approval["status"] != "whole-image":
        blockers.append("owner-whole-image-approval")
    return {"schema": 1, "kind": "2d-art-acceptance", "identity": identity,
            "files": {"status": "passed", "base": base_facts, "candidate": candidate_facts}, "pixel_protection": protection,
            "visual": visual, "subject_review": likeness, "findings": findings_report, "approval": approval, "blockers": blockers,
            "candidate": candidate_pin, "next_base": base_pin if blockers else candidate_pin,
            "donor": {"image": candidate_pin, "region": approval["region"]} if approval["status"] == "region" else None,
            "promotable": not blockers}


def sequence_verdict(root, request, identity, panels, findings, sources):
    """External visual judgment is specific to one immutable playback packet."""
    if "visual" not in request:
        return dict(status="missing")
    pin = request["visual"]
    note = findings.json_record(root, pin, "sequence verdict", sources)
    sources.require(note.get("identity") == identity and sources.identifier(note.get("reviewer"))
                    and note["reviewer"].strip().casefold() != request["author"].strip().casefold(),
                    "Supply an independent review of the current sequence")
    checks = note["checks"]
    sources.require(isinstance(checks, dict) and set(checks) == set(panels)
                    and all(c["result"] in ("pass", "fail") and sources.identifier(c["observation"])
                            for c in checks.values()), "Review every playback panel")
    return dict(status="passed" if all(c["result"] == "pass" for c in checks.values()) else "failed",
                reviewer=note["reviewer"], evidence=pin, checks=checks)


def observation_scope(root, inputs, images, pixels, findings, sources):
    """Fingerprint observations using actual context pixels and upstream dependencies."""
    require = sources.require
    labels = {"asset", "scope", "view", "model", "prompt", "target_use"}
    require(isinstance(inputs, dict) and set(inputs) == labels | {"reference", "candidate", "mask", "regions"}
            and all(sources.identifier(inputs[k]) for k in labels)
            and isinstance(inputs["regions"], dict) and inputs["regions"], "Declare exact review inputs")
    decoded, colors = {}, {}
    for key in ("reference", "candidate"):
        findings.pinned(root, inputs[key], key, sources)
        info, decoded[key] = images.image(root, inputs[key], key, sources)
        colors[key] = info["color_sha256"]
    if inputs["mask"] is not None:
        findings.pinned(root, inputs["mask"], "review mask", sources)
        _, mask = pixels.read_mask(root, inputs["mask"], "review mask", decoded["candidate"]["size"], images, sources)
        require(set(mask) == {0, 255}, "Use the approved binary mask")
    common = {k: inputs[k] for k in labels | {"mask"}}
    signature = {}
    regions = inputs["regions"]
    boxes = {}
    pending = dict(regions)
    independent = set()
    for name, row in regions.items():
        require(sources.identifier(name) and isinstance(row, dict)
                and set(row) == {"source", "box", "context", "depends", "risk", "question"}
                and row["source"] in ("candidate", "reference")
                and row["risk"] in ("routine", "identity", "ambiguous", "conflict")
                and sources.identifier(row["question"]) and type(row["context"]) is int and row["context"] >= 1
                and isinstance(row["depends"], list) and all(sources.identifier(k) and k in regions for k in row["depends"])
                and len(set(row["depends"])) == len(row["depends"])
                and isinstance(row["box"], list) and len(row["box"]) == 4 and all(type(n) is int for n in row["box"]),
                "Describe the observation, dependencies, risk and native context")
    while pending:
        for name, row in list(pending.items()):
            if not all(dep in signature for dep in row["depends"]):
                continue
            src = row["source"]
            frame = decoded[src]
            width, height = frame["size"]
            x, y, w, h = row["box"]
            require(0 <= x < x+w <= width and 0 <= y < y+h <= height, "Observation outside the current image")
            pad = row["context"]
            box = [max(0, x-pad), max(0, y-pad), min(width, x+w+pad), min(height, y+h+pad)]
            boxes[name] = box
            samples, _, _ = panel_samples(frame, box, 1, images)
            if row["risk"] != "routine" or independent.intersection(row["depends"]):
                independent.add(name)
            facts = dict(common, name=name, region=row, size=frame["size"], format=frame["pixel_format"],
                         color=colors[src],
                         pixels=sources.digest(samples), depends=[signature[k] for k in row["depends"]],
                         reference=inputs["reference"]["sha256"] if src == "reference" else None)
            signature[name] = sources.digest(sources.record_content(facts))
            del pending[name]
            break
        else:
            raise ValueError("Observation dependencies form a cycle")
    return signature, boxes, independent, decoded


def panel_samples(frame, box, step, images):
    x, y, end_x, end_y = box
    n = images.PIXEL_CHANNELS[frame["pixel_format"]]
    data = frame["pixels"]
    stride = frame["size"][0] * n
    rows = range(y, end_y, step)
    columns = range(x, end_x, step)
    if step == 1:
        samples = b"".join(data[i*stride+x*n:i*stride+end_x*n] for i in rows)
    else:
        samples = b"".join(data[i*stride+j*n:i*stride+(j+1)*n] for i in rows for j in columns)
    return samples, [len(columns), len(rows)], n


def prepare_observations(root, request, images, pixels, findings, sources):
    """Return observation work only. No verdict or approval can be carried by a packet."""
    import tempfile
    from pathlib import Path

    require = sources.require
    require(set(request) in ({"action", "inputs"}, {"action", "inputs", "prior"}), "Use a separate analysis request")
    inputs = request["inputs"]
    keys, boxes, independent, decoded = observation_scope(root, inputs, images, pixels, findings, sources)
    reused = {}
    if "prior" in request:
        previous = visual_record(root, request["prior"], "observation evidence", findings, sources)
        require(set(previous) == {"kind", "inputs", "observations", "reviewer"}
                and previous["kind"] == "region-observations" and sources.identifier(previous["reviewer"])
                and isinstance(previous["observations"], dict), "Only regional observations support analysis reuse")
        old, _, _, _ = observation_scope(root, previous["inputs"], images, pixels, findings, sources)
        for name, note in previous["observations"].items():
            require(name in old and isinstance(note, dict) and set(note) == {"signature", "verified", "observation"}
                    and note["signature"] == old[name] and type(note["verified"]) is bool
                    and sources.identifier(note["observation"]), "Invalid or substituted observation evidence")
        for name in keys:
            note = previous["observations"].get(name)
            if (name not in independent and note and note["verified"] and note["signature"] == keys[name]
                    and all(k in reused for k in inputs["regions"][name]["depends"])):
                reused[name] = note["observation"]

    directory = sources.local_path(root, sources.INDEX + "/review-inputs", "observation inputs")
    directory.mkdir(parents=True, exist_ok=True)

    def store(name, data):
        path = directory / (sources.digest(data) + name)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            file = Path(tmp) / "prepared"
            file.write_bytes(data)
            sources.publish_file(path, file)
        return sources.file_pin(root, path.relative_to(root).as_posix(), "review input")

    evidence = store(".json", sources.record_content(dict(inputs=inputs, signatures=keys, prior=request.get("prior"))))

    def crop(src, box, step=1):
        frame = decoded[src]
        raw, size, channels = panel_samples(frame, box, step, images)
        return store(".png", pixels.encode_png(frame, size, raw, channels, images))

    regions = inputs["regions"]
    needed = [k for k in keys if k not in reused]
    width, height = decoded["candidate"]["size"]
    overview = crop("candidate", [0, 0, width, height], max(1, (max(width, height)+255)//256)) if needed else None
    crops = {k: crop(regions[k]["source"], boxes[k]) for k in needed}

    def packet(names, attachments, scoped=False):
        files = list({f["sha256"]: f for f in attachments}.values())
        body = dict(evidence=evidence, questions={k: regions[k]["question"] for k in names},
                    independent=sorted(independent.intersection(names)), attachments=files)
        if scoped and names:
            body.update(overview=overview["sha256"], crops={k: v["sha256"] for k, v in crops.items()})
        payload = len(sources.record_content(body))
        media = sum(sources.file_path(root, pin["path"], "packet image").stat().st_size for pin in files)
        return dict(request=body, payload_bytes=payload, attachment_bytes=media, total_bytes=payload+media,
                    attachments=len(files), planned_calls=int(bool(names)) + int(bool(body["independent"])), tokens=None)

    full = packet(list(keys), [inputs["reference"], inputs["candidate"]])
    adaptive = packet(needed, [overview, *crops.values()] if needed else [], scoped=True)
    return dict(kind="review-preparation", signatures=keys, reused=reused, required=needed, full=full, adaptive=adaptive,
                recommended="adaptive" if (adaptive["planned_calls"], adaptive["total_bytes"]) <=
                (full["planned_calls"], full["total_bytes"]) else "full",
                independent=sorted(independent), evidence=evidence, promotable=False,
                fresh_checks=["target", "seam", "neighbors", "full-frame", "thumbnail", "regressions", "pixels", "owner"])


def verify_placement(root, request, load, objects):
    """Measure reopened samples independently of the compositor and its internal mapping."""
    images, sources, pixels = (load('2d-'+k) for k in ('images', 'sources', 'pixels'))
    require = sources.require
    intent = request.get('intent')
    require(isinstance(intent, dict) and intent.get('step', 'plan') == 'plan', 'Supply original intent')
    plan = objects.operate(root, intent)
    inventory = {o['id']: o for o in plan['objects']}
    order = request.get('order')
    require(objects.names(order) == inventory.keys(), 'Review the full depth order')
    donors = request.get('donors')
    require(isinstance(donors, dict) and donors.keys() == inventory.keys(), 'Supply original donor mappings')
    issues = set()
    reports = {key: dict(opaque=0, mixed=0, unknown=0, occluded=0, changed=0, issues=[]) for key in inventory}

    def flag(issue, keys):
        issues.add(issue)
        for key in keys:
            if issue not in reports[key]['issues']:
                reports[key]['issues'].append(issue)

    def image(pin):
        objects.pinned(root, pin)
        facts, raster = pixels.exact_input(root, pin, 'review input', images, sources)
        require(facts['pixel_format'] == 'rgba', 'Verify native RGBA inputs')
        return facts, raster['pixels']

    def sample(data, i):
        return data[4*i:4*i+4]

    original, base = image(plan['source'])
    observed, output = image(request.get('output'))
    reference, expected = image(request.get('expected'))
    require(observed['path'] != reference['path'], 'Use an independently prepared reference')
    if request.get('actual_order') != order:
        flag('order', order)
    for facts in (reference, observed):
        if facts['size'] != original['size']:
            flag('dimensions', order)
        if facts['color_sha256'] != original['color_sha256']:
            flag('color', order)
    if 'dimensions' in issues:
        return dict(objects=reports, exact=False, issues=sorted(issues), accepted=False)
    width, height = original['size']

    def mask(name):
        objects.pinned(root, request.get(name), name)
        return pixels.read_mask(root, request[name], name, original['size'], images, sources)[1]

    allow = mask('allow')
    foreground = mask('foreground') if 'foreground' in request else bytes(width*height)
    outside = different = 0
    for i, permitted in enumerate(allow):
        actual = sample(output, i)
        outside += int((not permitted or foreground[i]) and actual != sample(base, i))
        different += int(actual != sample(expected, i))
    if outside:
        flag('protected', order)
    if different:
        issues.add('reference')
    edits = {e['id']: e for e in plan['edits']}
    # Traverse front to back so only the topmost fully visible samples require byte identity.
    covered = bytearray(width*height)
    for key in reversed(order):
        edit = edits.get(key, {})
        action = edit.get('action')
        if not edit.get('exact', True):
            flag('redraw', [key])
        placements = []
        if action in (None, 'copy'):
            placements.append((key, inventory[key]['anchor']))
        if action and action != 'delete':
            placements.append((edit['with'] if action == 'replace' else key, edit['target']))
        if action in ('move', 'delete', 'replace', 'rearrange'):
            x, y = map(int, inventory[key]['anchor'])
            i = y*width+x
            if (0 <= x < width and 0 <= y < height and sample(output, i) == sample(base, i)
                    and sample(output, i) != sample(expected, i)):
                flag('duplicate', [key])
        report = reports[key]
        for donor, target in reversed(placements):
            row = donors[donor]
            require(isinstance(row, dict), 'Identify the donor and local anchor')
            meta, data = image(row.get('image'))
            w, h = meta['size']
            require([w, h] == inventory[donor]['size'], 'Match the native donor dimensions')
            ax, ay = objects.vector(row.get('anchor'), 2, 'donor anchor', True)
            x, y = int(target[0])-ax, int(target[1])-ay
            alpha_verified = False
            if 'reference_alpha' in row:
                objects.pinned(root, row['reference_alpha'], 'alpha reference')
                alpha_verified = pixels.read_mask(root, row['reference_alpha'], 'alpha', [w, h],
                                                  images, sources)[1] == data[3::4]
                if not alpha_verified:
                    flag('alpha', [key])
            if not (0 <= ax < w and 0 <= ay < h and 0 <= x <= width-w and 0 <= y <= height-h):
                flag('clipping', [key])
                continue
            visible = 0
            for i, alpha in enumerate(data[3::4]):
                if not alpha:
                    continue
                j = (y+i//w)*width+x+i%w
                if foreground[j] or covered[j] == 255:
                    report['occluded'] += 1
                    continue
                visible += 1
                actual = sample(output, j)
                if alpha == 255 and not covered[j]:
                    report['opaque'] += 1
                    wanted = sample(data, i)
                else:
                    report['mixed'] += 1
                    wanted = sample(expected, j)
                    if alpha < 255 and not alpha_verified:
                        report['unknown'] += 1
                        flag('unknown-edge', [key])
                if actual != wanted:
                    report['changed'] += 1
                    flag('missing' if actual == sample(base, j) else 'identity', [key])
                covered[j] = max(covered[j], alpha)
            if not visible:
                flag('incomplete', [key])
    visual = {}
    if 'visual' in request:
        visual = sources.object_record(objects.pinned(root, request['visual']).read_bytes(), 'visual review')
        require(visual.get('image_sha256') == observed['sha256'], 'Refresh stale visual review')
    inspected = all(visual.get(k) == 'pass' for k in
                    ('seams', 'contacts', 'neighbors', 'prior_fixes', 'full_frame', 'display_size'))
    decision = owner_decision(root, request, dict(candidate_sha256=observed['sha256'], revision=plan['revision']),
                              load('2d-findings'), sources)
    return dict(objects=reports, outside=outside, different=different, issues=sorted(issues),
                output=request['output'], exact=not issues, visual_review=inspected, approval=decision,
                accepted=not issues and inspected and decision['status'] == 'whole-image')


OBJECT_OPERATIONS = {'verify': verify_placement}


def benchmark_pair(root, request, load, objects):
    """Keep unknown measurements distinct from zero observed errors."""
    sources, pixels, images = (load('2d-'+k) for k in ('sources', 'pixels', 'images'))
    require = sources.require
    require(request.get('action') in ('move', 'copy', 'delete', 'replace', 'rearrange'), 'Name one action')
    require(request.get('method') in ('layers', 'flat', 'local', 'whole'), 'Select a comparison method')
    require(type(request.get('attempts')) is int and request['attempts'] > 0, 'Count real attempts')
    for key in ('source', 'output', 'allow', 'restored', 'core'):
        if key in request:
            objects.pinned(root, request[key], key)
    original, result = [images.image(root, request[k], k, sources)[1] for k in ('source', 'output')]
    size = original['size']
    issues = [v for k, v in [('inferred', 'estimated'), ('hidden', 'hidden'), ('perspective', 'perspective')]
              if request.get(k)]
    report = dict(inputs=request, size=size, output_size=result['size'], issues=issues,
                  outside=None, core=None, lost=None, recovered=None, visual='independent review required')
    if 'restored' in request:
        report['recovered'] = request['restored']['sha256'] == request['source']['sha256']
        if not report['recovered']:
            issues.append('recovery')
    if result['size'] != size or result['pixel_format'] != original['pixel_format']:
        issues.append('dimensions' if result['size'] != size else 'format')
        return report
    allow = pixels.read_mask(root, request['allow'], 'allowed union', size, images, sources)[1]
    n = images.PIXEL_CHANNELS[result['pixel_format']]

    def differs(i, j):
        return original['pixels'][n*i:n*i+n] != result['pixels'][n*j:n*j+n]

    report['outside'] = sum(not a and differs(i, i) for i,a in enumerate(allow))
    if report['outside']:
        issues.append('collateral')
    if 'core' in request:
        core = pixels.read_mask(root, request['core'], 'visible core', size, images, sources)[1]
        dx, dy = objects.vector(request.get('offset'), 2, 'translation', True)
        w, h = size
        lost = clipped = 0
        for i, a in enumerate(core):
            if a != 255:
                continue
            x, y = i%w+dx, i//w+dy
            if 0 <= x < w and 0 <= y < h:
                lost += differs(i, y*w+x)
            else:
                clipped += 1
        report.update(core=core.count(255), lost=lost, clipped=clipped)
        if clipped:
            issues.append('clipping')
        if lost:
            issues.append('identity')
    return report


OBJECT_OPERATIONS['benchmark'] = benchmark_pair
