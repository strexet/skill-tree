"""Compare concepts and bind refinement to the selected alternative."""


def develop(root, request, provider, images, findings, sources, open_brief):
    fields = {"brief", "options", "selected", "reason", "subject"}
    options, index = request.get("options"), request.get("selected")
    sources.require(set(request) in (fields, fields | {"final", "checks"})
                    and request["subject"] in ("character", "object", "location")
                    and isinstance(options, list) and len(options) >= 2 and type(index) is int
                    and 0 <= index < len(options) and sources.identifier(request["reason"]),
                    "Compare at least two alternatives and explain one selection")
    brief = findings.json_record(root, request["brief"], "concept brief", sources)
    sources.require(open_brief(brief) == brief and brief["ready"], "Use a current creation brief")
    size = brief["direction"]["size"]
    seen = set()
    for item in options:
        sources.require(isinstance(item, dict) and isinstance(item.get("notes"), dict)
                        and set(item["notes"]) == {"silhouette", "action", "composition", "color", "value", "focus"}
                        and all(sources.identifier(text) for text in item["notes"].values()),
                        "Supply a target-size visual comparison for every option")
        spec, facts = provider.selected_output(root, {k: v for k, v in item.items() if k != "notes"},
                                                images, findings, sources)
        sources.require(spec["brief"] == request["brief"] and facts["size"] == size and facts["samples_sha256"] not in seen,
                        "Use different alternatives from the same brief at the target size")
        seen.add(facts["samples_sha256"])

    selected = options[index]
    notes = selected["notes"]
    prompt = (brief["draft_prompt"] + "\nRefine the selected " + request["subject"] + " at native size. Preserve "
              + notes["silhouette"] + " silhouette and focus on " + notes["focus"]
              + ". Resolve materials, contact, detail and applicable anatomy. Selection reason: " + request["reason"])
    refinement = {"prompt": prompt, "images": [{"role": "base", "file": selected["image"]}]}
    report = {"kind": "2d-concepts", "stage": "selected", "size": size, "refine": refinement, "comparison": request}
    if "subject_profile" in brief:
        report["subject_evidence"] = provider.carry_subject(refinement, brief, request["brief"])
    if "final" not in request:
        return report
    spec, facts = provider.selected_output(root, request["final"], images, findings, sources)
    sources.require(spec["prompt"] == prompt and spec["mask"] is None and spec["brief"] is None
                    and spec.get("subject_origin") == refinement.get("subject_origin")
                    and [{k: v for k, v in row.items() if k != "size"} for row in spec["images"]] == refinement["images"]
                    and facts["size"] == size and facts["samples_sha256"] not in seen,
                    "Refinement requires the selected concept, exact prompt and a new target-size output")
    required = {"silhouette", "focus", "material", "contact", "detail"}
    if request["subject"] == "character":
        required.add("anatomy")
    checks = request["checks"]
    if "subject_evidence" in report:
        checks = provider.scene_checks(checks, report["subject_evidence"], request["final"]["image"], sources)
    sources.require(checks == dict.fromkeys(required, "pass"),
                    "Resolve incomplete or failed detail checks before retaining the detailed draft")
    return report | {"stage": "detailed-draft"}
