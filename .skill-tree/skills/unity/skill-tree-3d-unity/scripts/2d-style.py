"""Prepare style experiments and verify the exact scope of a transfer."""

import json


def operate(root, request, provider, images, findings, sources):
    mode = request.get("mode")
    fields = {"mode", "base", "subject", "camera", "scope"}
    origin = request.get("subject_origin")
    if origin is not None:
        fields.update({"subject_origin", "subject_base"})
    if mode == "transfer":
        fields.update({"sample", "approval"})
    sources.require(mode in ("trial", "transfer") and set(request) in (fields, fields | {"result", "checks"})
                    and all(sources.identifier(request[k]) for k in ("subject", "camera")),
                    "Provide a fixed subject and camera. Transfer requires a sample and scoped approval")
    scope = request["scope"]
    sources.require(isinstance(scope, dict) and set(scope) == {"apply", "exclude"}
                    and isinstance(scope["apply"], dict) and scope["apply"]
                    and isinstance(scope["exclude"], list) and all(map(sources.identifier, scope["exclude"])),
                    "Declare the selected properties and exclusions")
    selected, excluded = scope["apply"], scope["exclude"]
    sources.require(len(set(excluded)) == len(excluded) and not selected.keys() & set(excluded),
                    "A property cannot be both transferred and excluded")
    for key, rule in selected.items():
        sources.require(sources.identifier(key) and isinstance(rule, dict) and set(rule) == {"region", "treatment"}
                        and all(map(sources.identifier, rule.values())), "Describe each treatment and target region")

    findings.pinned(root, request["base"], "style base", sources)
    sources.require(provider.managed_origin(root, request["base"], sources) == origin,
                    "Preserve the subject origin of the selected output")
    facts, base = images.image(root, request["base"], "style base", sources)
    inputs = [{"role": "base", "file": request["base"]}]
    if mode == "transfer":
        sample = request["sample"]
        findings.pinned(root, sample, "style sample", sources)
        images.image(root, sample, "style sample", sources)
        approval = findings.json_record(root, request["approval"], "style approval", sources)
        sources.require(approval == {"kind": "owner-style-approval", "sample": sample, "scope": scope},
                        "The approval must match the sample, treatments, regions and exclusions")
        inputs.append({"role": "style", "file": sample})
    instruction = "Explore a draft treatment" if mode == "trial" else "Transfer only the approved sample properties"
    prompt = (instruction + " for " + request["subject"] + " at camera " + request["camera"]
              + ". Preserve identity, pose, prop function and required contacts. Scope: "
              + json.dumps(scope, sort_keys=True, ensure_ascii=False))
    spec = {"images": inputs, "prompt": prompt}
    evidence = {}
    if origin is not None:
        brief = findings.json_record(root, origin, "subject brief", sources)
        profile = brief.get("subject_profile")
        sources.require(brief.get("kind") == "2d-art-brief" and brief.get("ready") is True and profile
                        and request["camera"] == brief["direction"]["camera"]
                        and request["subject"] == brief["direction"]["subject"],
                        "Keep subject and camera fixed. Request a new pose through creation")
        forbidden = {"identity", "pose", "camera"} | {r["trait"].casefold() for r in profile["traits"]}
        sources.require(not forbidden.intersection(k.strip().casefold() for k in selected),
                        "Style transfer cannot change subject traits, pose or camera")
        selection = request["subject_base"]
        if isinstance(selection, dict) and set(selection) == {"asset", "revision"}:
            previous_origin = provider.indexed_subject(root, selection, request["base"], sources)
        else:
            previous, _ = provider.selected_output(root, selection, images, findings, sources)
            sources.require(selection["image"] == request["base"], "Use the selected provider image")
            previous_origin = previous["brief"] or previous.get("subject_origin")
        sources.require(previous_origin == origin, "Style base must trace back to the original subject")
        evidence["subject_evidence"] = provider.carry_subject(spec, brief, origin)
        if mode == "transfer":
            spec["style_approval"] = request["approval"]
    if "result" not in request:
        return {"stage": "prepare", "spec": spec, **evidence}
    actual, output = provider.selected_output(root, request["result"], images, findings, sources)
    sources.require(actual["prompt"] == spec["prompt"] and actual.get("subject_origin") == origin
                    and actual.get("style_approval") == spec.get("style_approval") and actual["mask"] is None and actual["brief"] is None
                    and [{k: v for k, v in row.items() if k != "size"} for row in actual["images"]] == inputs
                    and output["size"] == facts["size"] and output["samples_sha256"] != sources.digest(base["pixels"]),
                    "Use a changed, matched-size output from the exact style request")
    checks = dict.fromkeys(("identity", "camera", "pose", "prop-function", "contacts"), "pass")
    checks.update(visible=dict.fromkeys(selected, "pass"), excluded=dict.fromkeys(excluded, "pass"))
    observed = request["checks"]
    if origin is not None:
        observed = provider.scene_checks(observed, evidence["subject_evidence"], request["result"]["image"], sources)
    sources.require(observed == checks, "Resolve drift, missing treatments or leaked exclusions")
    return {"kind": "2d-style", "stage": mode + "-draft", **request, **evidence}
