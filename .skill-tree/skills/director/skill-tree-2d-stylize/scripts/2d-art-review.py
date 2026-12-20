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


def review(root, request, images, pixels, findings, sources, *, subject=None, original=None):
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

    properties = []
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
