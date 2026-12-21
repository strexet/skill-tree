"""Build and reopen inspection-ready creation and edit briefs."""

import json


DIRECTION_FIELDS = ("subject", "scene", "composition", "camera", "size", "priorities")
SOURCE_ROLES = {"subject", "base", "master", "material", "style", "composition", "donor", "annotation"}


def list_of_text(value, label, sources):
    sources.require(isinstance(value, list) and all(sources.identifier(item) for item in value),
                    f"{label} requires an ordered list of descriptions")
    return value


def reference_record(root, intent, route, item, sources):
    sources.require(isinstance(item, dict) and item.keys() <= {"role", "path", "revision", "region", "note", "missing"}
                    and isinstance(item.get("role"), str) and item["role"] in SOURCE_ROLES,
                    "Unrecognized brief reference")
    role = item["role"]
    if "note" in item:
        sources.require(sources.identifier(item["note"]), f"{role} note requires descriptive text")
    if item.get("missing") is not None:
        sources.require(set(item) <= {"role", "missing", "note"} and role not in {"subject", "base", "master", "donor"}
                        and sources.identifier(item["missing"]), f"Invalid unavailable {role} reference")
        return item
    if role == "base":
        sources.require(set(item) <= {"role", "note"} and route["source_image"], "Base role uses the selected working image")
        revision = intent.get("working_revision", intent.get("indexed_revision"))
        return item | {"path": route["source_image"], "sha256": route["source_sha256"], "revision": revision}
    revisions = intent.get("revisions", {})
    revision = item.get("revision")
    path = item.get("path")
    if revision is not None:
        sources.require(path is None and sources.identifier(revision) and revision in revisions,
                        f"{role} requires an exact saved revision")
        path = revisions[revision]["image"]
    if role == "master":
        sources.require(revision is not None and revision == intent.get("master_revision"),
                        "Master role requires the selected whole-image approval")
    if role == "donor":
        sources.require(revision is not None and intent.get("donor") == {"revision": revision, "region": item.get("region")},
                        "Donor role requires the approved revision and named region")
    if "region" in item:
        sources.require(sources.identifier(item["region"]), f"{role} requires a named region")
    sources.require(path is not None, f"{role} requires a pinned path or revision")
    pin = sources.file_pin(root, path, f"{role} reference")
    if path == route["source_image"]:
        sources.require(route["source_sha256"] == pin["sha256"],
                        "Reference bytes changed while preparing the brief")
    return item | pin


def previous_record(root, path, current, sources):
    if path is None:
        return None
    pin = sources.file_pin(root, path, "previous brief")
    previous = sources.object_record(sources.file_path(root, path, "previous brief").read_bytes(), "previous brief")
    sources.require(previous.get("kind") == "2d-art-brief"
                    and all(previous.get("intent", {}).get(key) == current["intent"].get(key)
                            for key in ("asset", "operation", "target_use"))
                    and sources.identifier(previous.get("revision")) and previous["revision"] != current["revision"],
                    "Previous brief must name an earlier revision of the same asset, operation and target use")
    sources.require(sources.file_pin(root, path, "previous brief") == pin, "Previous brief bytes changed")
    if "subject_profile" in previous:
        sources.require(previous["subject_profile"] == current.get("subject_profile"),
                        "A revised brief must retain the original inspected subject")
    return pin | {"revision": previous["revision"]}


def prompt_for(intent, direction, references, scope, canon):
    prompt = [f"Operation: {intent['operation']}", f"Target use: {intent['target_use']}"]
    for field in DIRECTION_FIELDS:
        if field in direction:
            value = direction[field]
            if field == "size":
                value = f"{value[0]} × {value[1]} pixels"
            elif field == "priorities":
                value = ", ".join(value)
            prompt.append(f"{field.title()}: {value}")
    if intent.get("change_request"):
        prompt.append(f"Requested change: {intent['change_request']}")
    for item in canon:
        if item["status"] == "resolved":
            prompt.append(f"Canon {item['property']}: {json.dumps(item['value'], ensure_ascii=False, sort_keys=True)}")
    for item in references:
        if item.get("missing"):
            prompt.append(f"Unavailable {item['role']} reference: {item['missing']}")
        elif item["role"] == "annotation":
            text = item.get("region") or item.get("note") or "marked area"
            prompt.append(f"Target locator: {text}. Keep annotation marks outside artwork content.")
        else:
            description = item.get("revision") or item["path"]
            if item.get("region"):
                description += f", region {item['region']}"
            prompt.append(f"{item['role'].title()} reference: {description}")
    for field, heading in (("allowed", "Allowed changes"), ("protected", "Protected details")):
        if scope[field]:
            prompt.append(f"{heading}: {', '.join(scope[field])}")
    if scope["criterion"]:
        prompt.append(f"Success criterion: {scope['criterion']}")
    return "\n".join(prompt)


def build(root, request, focused, router, canon_resolver, sources, load):
    sources.require(request.keys() <= {"intent", "revision", "direction", "references", "scope", "canon", "previous", "likeness"}
                    and isinstance(request.get("intent"), dict) and sources.identifier(request.get("revision"))
                    and isinstance(request.get("direction"), dict),
                    "A brief requires a revision, intent and direction")
    route = router(root, request["intent"], focused)
    intent = route["session"]
    sources.require(intent["operation"] in {"create", "edit"}, "Briefs serve creation and edits")
    direction = request["direction"]
    sources.require(direction.keys() <= set(DIRECTION_FIELDS) | {"canon_subject"}
                    and all(sources.identifier(direction.get(key)) for key in ("subject", "scene", "composition", "camera")),
                    "Direction requires subject, scene or action, composition and camera")
    size = direction.get("size")
    sources.require(isinstance(size, list) and len(size) == 2 and all(type(value) is int and value > 0 for value in size),
                    "Direction requires positive target dimensions")
    list_of_text(direction.get("priorities"), "Visual priorities", sources)

    scope = request.get("scope", {})
    sources.require(isinstance(scope, dict) and scope.keys() <= {"allowed", "protected", "criterion", "property"},
                    "Brief scope requires allowed changes, protected details and a success criterion")
    scope = {"allowed": list_of_text(scope.get("allowed", []), "Allowed scope", sources),
             "protected": list_of_text(scope.get("protected", []), "Protected details", sources),
             "criterion": scope.get("criterion"), "property": scope.get("property")}
    for field in ("criterion", "property"):
        sources.require(scope[field] is None or sources.identifier(scope[field]), f"Scope {field} requires descriptive text")

    inputs = request.get("references", [])
    sources.require(isinstance(inputs, list), "References require an ordered array")
    references = [reference_record(root, intent, route, item, sources) for item in inputs]
    base_count = sum(item["role"] == "base" for item in references)
    sources.require(base_count <= 1, "The brief has multiple working bases")
    if route["source_image"] and not base_count:
        references.insert(0, reference_record(root, intent, route, {"role": "base"}, sources))
    if intent.get("master_revision"):
        sources.require(any(item.get("revision") == intent["master_revision"] and item["role"] in {"master", "material"}
                            for item in references), "Record the selected master as a master or material reference")
    if intent.get("donor"):
        sources.require(any(item["role"] == "donor" for item in references), "Record the selected donor and approved region")
    canon_request = request.get("canon")
    binding = direction.get("canon_subject")
    if "canon" in request:
        sources.require(isinstance(canon_request, dict) and isinstance(canon_request.get("subject"), dict),
                        "A canon request requires a selected subject")
        subject = canon_request["subject"]
        if "canon_subject" not in direction:
            sources.require(subject.get("id") == intent["asset"], "Canon subject must match the selected brief asset")
        else:
            sources.require(isinstance(binding, dict) and set(binding) == {"kind", "id"}
                            and all(sources.identifier(value) for value in binding.values()) and binding == subject,
                            "Canon subject must match the explicit direction binding")
        status = canon_resolver(root, canon_request, sources)
    else:
        sources.require("canon_subject" not in direction, "Canon subject binding requires a canon request")
        status = None
    facts = status["properties"] if status else []
    questions = [item["question"] for item in facts if item.get("question")]
    profile = None
    if "likeness" in request or any(ref["role"] == "subject" for ref in references):
        subject = load("2d-subject")
        profile = subject.build(root, request.get("likeness"), references, facts, load("2d-images"), sources)
        if profile:
            questions.extend(profile["questions"])
    if intent["operation"] == "edit":
        base = next(ref for ref in references if ref["role"] == "base")
        origin = load("2d-provider").managed_origin(root, base, sources)
        if origin:
            original = load("2d-findings").json_record(root, origin, "original subject brief", sources)
            sources.require(profile and original.get("subject_profile") == profile,
                            "Preserve the original subject views and traits on scene edits")
        if profile:
            changes = {key.strip().casefold() for key in scope["allowed"]}
            if scope["property"]:
                changes.add(scope["property"].strip().casefold())
            fixed = {"identity", "camera", "pose"} | {row["trait"].casefold() for row in profile["traits"]
                                                        if row["required"]}
            sources.require(not changes & fixed, "Protect identity in scene edits. Route a new pose through creation")
    if intent["operation"] == "edit" and route["next_input"] == "change_request":
        questions.append("What change should the edit make?")
    if not scope["criterion"]:
        prop = scope["property"] or (intent.get("change_request") if intent["operation"] == "edit" else direction["subject"])
        questions.append(f"What observable outcome confirms the requested work on {prop}?")
    if intent["operation"] == "edit" and not scope["allowed"]:
        questions.append("Which region or property may change?")
    if intent["operation"] == "edit" and not scope["protected"]:
        questions.append("Which details must be preserved?")

    sources.require(router(root, intent, focused) == route, "Approved source evidence changed while preparing the brief")

    response = {
        "schema": 1, "kind": "2d-art-brief", "revision": request["revision"], "intent": intent,
        "direction": direction, "scope": scope, "canon": status, "references": references,
        "reference_status": "recorded" if references else "intentionally-unspecified",
        "route": route, "questions": questions, "ready": not questions,
        "draft_prompt": prompt_for(intent, direction, references, scope, facts),
        "request": request | {"intent": intent},
    }
    if profile:
        response["subject_profile"] = profile
        response["subject_guidance"] = subject.guidance(profile)
        response["draft_prompt"] += "\n" + response["subject_guidance"]
    response["previous"] = previous_record(root, request.get("previous"), response, sources)
    return response


def open_brief(root, request, saved, focused, router, canon_resolver, sources, load):
    if saved is None:
        return build(root, request, focused, router, canon_resolver, sources, load)
    sources.require(not request and saved.get("kind") == "2d-art-brief" and isinstance(saved.get("request"), dict),
                    "Reopen a saved brief with an empty request")
    current = build(root, saved["request"], focused, router, canon_resolver, sources, load)
    sources.require(saved == current, "Saved brief inputs or evidence changed")
    return current
