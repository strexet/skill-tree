"""Gate a working revision on candidate evidence, regressions and owner approval."""

import json


def owner_decision(root, request, identity, findings, sources):
    supplied = request.get("approval")
    if supplied is None:
        return {"status": "missing"}
    approval = findings.json_record(root, supplied, "owner art approval", sources)
    expected = {"kind": "owner-approval", "asset": identity["asset"], "target_use": identity["target_use"],
                "revision": identity["revision"], "brief": identity["brief"],
                "image_sha256": identity["candidate_sha256"]}
    if any(approval.get(key) != value for key, value in expected.items()):
        return {"status": "scope-mismatch", "evidence": supplied}
    scope = approval.get("scope")
    if scope == "whole-image":
        return {"status": "whole-image", "evidence": supplied}
    if isinstance(scope, dict) and set(scope) == {"region"} and sources.identifier(scope["region"]):
        return {"status": "region", "region": scope["region"], "evidence": supplied}
    return {"status": "scope-mismatch", "evidence": supplied}


def visual_verdict(root, request, identity, properties, images, findings, sources):
    supplied = request.get("visual")
    if supplied is None:
        return {"status": "missing"}
    observed = findings.json_record(root, supplied, "visual review", sources)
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
    verified = [images.evidence_anchor(root, item, sources) for item in evidence]
    failed = sorted(name for name, result in panels.items() if result == "fail")
    return {"status": "failed" if failed else "passed", "failed": failed, "checks": panels,
            "evidence": supplied, "panels": verified}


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


def review(root, request, images, pixels, findings, sources):
    allowed = {"mode", "asset", "view", "target_use", "brief", "revision", "base", "candidate", "protection",
               "change", "findings", "visual", "approval"}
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

    regression = request.get("findings", {})
    sources.require(isinstance(regression, dict) and regression.keys() <= {"prior", "new", "observations", "exceptions"},
                    "Review findings may supply a prior report and current finding evidence")
    findings_report = findings.evaluate(root, regression | {"scope": {"asset": identity["asset"], "view": identity["view"]},
                                        "brief": identity["brief"], "candidate": candidate_pin}, images, sources)
    visual = visual_verdict(root, request, identity, properties, images, findings, sources)
    approval = owner_decision(root, request, identity, findings, sources)
    blockers = []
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
            "visual": visual, "findings": findings_report, "approval": approval, "blockers": blockers,
            "candidate": candidate_pin, "next_base": base_pin if blockers else candidate_pin,
            "donor": {"image": candidate_pin, "region": approval["region"]} if approval["status"] == "region" else None,
            "promotable": not blockers}
