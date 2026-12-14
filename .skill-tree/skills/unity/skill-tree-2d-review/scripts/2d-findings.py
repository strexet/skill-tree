"""Carry pinned art findings and verified fixes forward to the next candidate."""


def pinned(root, value, label, sources):
    sources.require(isinstance(value, dict) and set(value) == {"path", "sha256"}
                    and isinstance(value["sha256"], str), f"{label} requires an exact file pin")
    path = sources.file_path(root, value["path"], label)
    sources.require(sources.image_digest(path) == value["sha256"], f"Changed bytes for {label}")
    return path


def json_record(root, value, label, sources):
    path = pinned(root, value, label, sources)
    body = path.read_bytes()
    sources.require(sources.digest(body) == value["sha256"], f"Changed bytes for {label}")
    return sources.object_record(body, label)


def finding_record(root, record, scope, sources):
    fields = {"id", "asset", "view", "region", "severity", "brief", "before", "after", "check"}
    sources.require(isinstance(record, dict) and set(record) == fields
                    and all(sources.identifier(record[key]) for key in ("id", "region", "brief"))
                    and all(record[key] == scope[key] for key in ("asset", "view"))
                    and record["severity"] in ("blocking", "advisory"), "Finding has an invalid identity or scope")
    for key in ("before", "after"):
        pinned(root, record[key], f"{record['id']} {key} evidence", sources)
    check = record["check"]
    sources.require(isinstance(check, dict) and (set(check) == {"kind", "rectangle"} and check["kind"] == "exact-region"
                    or set(check) == {"kind", "criterion"} and check["kind"] == "visual"
                    and sources.identifier(check["criterion"])), f"Invalid check for finding {record['id']}")
    return record


def region_matches(current_facts, current, expected_pin, rectangle, root, images, sources):
    expected_facts, expected = images.image(root, expected_pin, "accepted region image", sources)
    sources.require(current_facts["size"] == expected_facts["size"]
                    and current_facts["pixel_format"] == expected_facts["pixel_format"]
                    and current_facts["color_sha256"] == expected_facts["color_sha256"],
                    "Region regression requires equal size, samples and color evidence")
    sources.require(isinstance(rectangle, list) and len(rectangle) == 4 and all(type(n) is int for n in rectangle),
                    "Finding rectangle requires four integer coordinates")
    x, y, width, height = rectangle
    canvas_w, canvas_h = current["size"]
    sources.require(x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= canvas_w and y + height <= canvas_h,
                    "Finding rectangle is outside the comparison frame")
    channels = images.PIXEL_CHANNELS[current["pixel_format"]]
    for row in range(y, y + height):
        start = (row * canvas_w + x) * channels
        end = start + width * channels
        if current["pixels"][start:end] != expected["pixels"][start:end]:
            return "fail"
    return "pass"


def read_observations(root, files, kind, scope, brief, candidate, sources):
    sources.require(isinstance(files, list), f"{kind} requires a list of pinned records")
    output = {}
    for file in files:
        record = json_record(root, file, kind, sources)
        identity = record.get("finding")
        sources.require(record.get("kind") == kind and sources.identifier(identity) and identity not in output
                        and record.get("scope") == scope and record.get("brief") == brief
                        and record.get("candidate_sha256") == candidate, f"{kind} does not match the candidate scope")
        output[identity] = (file, record)
    return output


def evaluate(root, request, images, sources):
    keys = {"scope", "brief", "candidate", "prior", "new", "observations", "exceptions"}
    scope, brief = request.get("scope"), request.get("brief")
    sources.require(request.keys() <= keys and isinstance(scope, dict) and set(scope) == {"asset", "view"}
                    and all(sources.identifier(v) for v in scope.values()) and sources.identifier(brief),
                    "Findings require an exact asset, view and brief")
    candidate = request.get("candidate")
    pinned(root, candidate, "findings candidate", sources)
    facts, image = images.image(root, candidate, "findings candidate", sources)
    sha = facts["sha256"]
    prior_pin = request.get("prior")
    old = {}
    if prior_pin is not None:
        previous = json_record(root, prior_pin, "prior findings", sources)
        sources.require(previous.get("kind") == "2d-art-findings" and previous.get("scope") == scope
                        and isinstance(previous.get("findings"), list), "Prior findings do not match the selected asset and view")
        for row in previous["findings"]:
            sources.require(isinstance(row, dict) and type(row.get("was_fixed")) is bool,
                            "Prior findings have invalid verified-fix state")
            record = finding_record(root, row.get("finding"), scope, sources)
            sources.require(record["id"] not in old, "Prior findings contain repeated identities")
            old[record["id"]] = (record, row["was_fixed"])

    additions = request.get("new", [])
    sources.require(isinstance(additions, list), "New findings require a list")
    records = {key: pair[0] for key, pair in old.items()}
    for value in additions:
        item = finding_record(root, value, scope, sources)
        sources.require(item["brief"] == brief and item["id"] not in records, "New findings require an unused ID and the current brief")
        records[item["id"]] = item
    observations = read_observations(root, request.get("observations", []), "visual-finding-observation",
                                     scope, brief, sha, sources)
    exceptions = read_observations(root, request.get("exceptions", []), "owner-finding-exception",
                                   scope, brief, sha, sources)
    sources.require(observations.keys() <= records.keys() and exceptions.keys() <= old.keys(),
                    "Finding evidence names an unknown finding")
    results = []
    for identity, item in records.items():
        was_fixed = old.get(identity, (None, False))[1]
        exception = exceptions.get(identity)
        observation = observations.get(identity)
        if exception:
            proof = exception[1]
            sources.require(brief != item["brief"] and proof.get("from_brief") == item["brief"]
                            and proof.get("region") == item["region"] and sources.identifier(proof.get("reason")),
                            "A finding exception requires the original brief, exact affected region and a reason")
            verdict, state = "exception", "intentional-brief-change"
        else:
            check = item["check"]
            if check["kind"] == "exact-region":
                sources.require(not observation, "A visual observation cannot override executable findings")
                verdict = region_matches(facts, image, item["after"], check["rectangle"], root, images, sources)
            elif observation:
                proof = observation[1]
                verdict = proof.get("verdict")
                sources.require(verdict in ("pass", "fail") and proof.get("region") == item["region"]
                                and proof.get("criterion") == check["criterion"], "Visual finding observation differs from the check")
            else:
                verdict = "unverified"
            if verdict == "fail":
                state = "reopened" if was_fixed else ("persistent" if identity in old else "new")
            else:
                state = {"pass": "fixed", "unverified": "unverified"}[verdict]
        results.append({"finding": item, "state": state, "verdict": verdict,
                        "was_fixed": was_fixed or verdict == "pass",
                        "observation": observation[0] if observation else None,
                        "exception": exception[0] if exception else None})
    blocking = [row["finding"]["id"] for row in results
                if row["finding"]["severity"] == "blocking" and row["verdict"] in ("fail", "unverified")]
    return {"schema": 1, "kind": "2d-art-findings", "scope": scope, "brief": brief, "candidate": candidate,
            "prior": prior_pin, "findings": results, "blocking": blocking}
