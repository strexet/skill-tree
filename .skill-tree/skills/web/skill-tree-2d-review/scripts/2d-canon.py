#!/usr/bin/env python3
"""Resolve recorded visual decisions for the selected 2D properties."""

import json
import os


SUBJECT_KINDS = {"world", "location", "faction", "character", "prop"}
SCOPE_FIELDS = {"subject", "state", "roles", "location", "faction", "continuity", "branch", "scene"}
MOVEMENT = {"posture", "gait", "pace", "handedness", "injury", "equipment", "grip", "gesture", "intent"}
AUTHORITIES = {"accepted", "proposed", "observed"}


def fields(record, required, optional, label):
    if not isinstance(record, dict) or not required <= record.keys() <= required | optional:
        raise ValueError(f"Invalid fields for {label}")


def name(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Provide an exact name for {label}")
    return value


def names(items, label):
    if not isinstance(items, list):
        raise ValueError(f"Provide a list for {label}")
    selected = [name(item, label) for item in items]
    if len(set(selected)) != len(selected):
        raise ValueError(f"Duplicate name for {label}")
    return selected


def scope_fields(scope):
    fields(scope, set(), SCOPE_FIELDS, "visual scope")
    result = {}
    for key, value in scope.items():
        if key == "subject":
            fields(value, {"kind", "id"}, set(), "visual subject")
            if name(value["kind"], "subject kind") not in SUBJECT_KINDS:
                raise ValueError("Invalid visual subject kind")
            result[key] = {"kind": value["kind"], "id": name(value["id"], "subject id")}
        elif key == "roles":
            result[key] = names(value, "visual roles")
        else:
            result[key] = name(value, key)
    return result


def selection(request):
    required = {"work", "period", "subject", "properties"}
    fields(request, required, (SCOPE_FIELDS - {"subject"}) | {"records", "movement"}, "visual canon request")
    context = {**scope_fields({key: request[key] for key in SCOPE_FIELDS if key in request}),
               "work": name(request["work"], "work"), "period": name(request["period"], "period")}
    properties = names(request["properties"], "visual properties")
    if not properties:
        raise ValueError("Select at least one visual property")
    if "movement" in request:
        movement = names(request["movement"], "required movement cues")
        if not movement or not set(movement) <= MOVEMENT.intersection(properties):
            raise ValueError("Select named movement properties explicitly")
        if context["subject"]["kind"] != "character" or not {"continuity", "scene", "branch", "state"} <= context.keys():
            raise ValueError("Select an exact character, continuity, branch, state and scene for movement")
        context["movement"] = movement
    return {**context, "properties": properties, "records": names(request.get("records", []), "visual records")}


def record_context(record):
    base = {"kind", "work", "revision", "facts"}
    kind = record.get("kind")
    if kind == "narrative-character-movement":
        fields(record, base | {"period", "character", "state", "continuity", "branch"}, {"scene"}, "movement record")
        scope = {k: name(record[k], k) for k in ("state", "continuity", "branch", "scene") if k in record}
        scope["subject"] = {"kind": "character", "id": name(record["character"], "character")}
    elif kind == "narrative-character-appearance":
        fields(record, base | {"period", "character", "state"}, set(), "character appearance record")
        scope = {"subject": {"kind": "character", "id": name(record["character"], "character")},
                 "state": name(record["state"], "character state")}
    elif kind == "project-visual-facts":
        fields(record, base, {"period"}, "project visual record")
        scope = {}
    else:
        raise ValueError("Unsupported visual record kind")
    scope["work"] = name(record["work"], "record work")
    if "period" in record:
        scope["period"] = name(record["period"], "record period")
    return scope


def matches(scope, context):
    for key, value in scope.items():
        if key == "roles":
            if set(value).isdisjoint(context.get(key, [])):
                return False
        elif value != context.get(key):
            return False
    return True


def within(candidate, baseline):
    """Check that the candidate restricts every selector in the baseline."""
    for key, value in baseline.items():
        if key == "roles":
            if key not in candidate or not set(candidate[key]).issubset(value):
                return False
        elif candidate.get(key) != value:
            return False
    return True


def value_key(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def fact_row(fact, inherited):
    required = {"property", "value", "authority"}
    fields(fact, required, {"scope", "decision", "source", "exception_of"}, "visual fact")
    prop = name(fact["property"], "visual property")
    authority = name(fact["authority"], "visual authority")
    if authority not in AUTHORITIES:
        raise ValueError(f"Invalid visual authority for {prop}")
    value_key(fact["value"])
    scope = scope_fields(fact.get("scope", {}))
    if "roles" in scope and not scope["roles"]:
        raise ValueError(f"Fact role scope requires a role for {prop}")
    if any(key in inherited and inherited[key] != value for key, value in scope.items()):
        raise ValueError(f"Fact scope conflicts with record scope for {prop}")
    row = {**fact, "scope": {**inherited, **scope}}
    if authority == "accepted" or "decision" in fact:
        name(fact.get("decision"), f"decision for {prop}")
    if "exception_of" in fact:
        name(fact["exception_of"], f"baseline decision for {prop}")
        if authority != "accepted" or not {"subject", "state"} <= row["scope"].keys():
            raise ValueError(f"An exception for {prop} requires an accepted exact subject and state")
    if "source" in fact:
        source = fact["source"]
        fields(source, {"asset", "revision"}, set(), f"indexed source for {prop}")
        name(source["asset"], "source asset")
        name(source["revision"], "source revision")
    return row


def pinned_source(root, identity, sources, cache):
    key = (identity["asset"], identity["revision"])
    if key not in cache:
        pin, issue = identity, None
        try:
            pin, image = sources.revision_reference(root, identity)
            pin = {**pin, "image_sha256": image["sha256"]}
            sources.verify_source_image(root, image, "indexed visual source")
        except (ValueError, OSError, KeyError, TypeError) as error:
            issue = str(error)
        cache[key] = pin, issue
    return cache[key]


def read_record(root, path, context, sources, cache, chosen_files):
    file = sources.file_path(root, path, "visual record")
    with file.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        identity = (stat.st_dev, stat.st_ino)
        if identity in chosen_files:
            raise ValueError(f"Duplicate visual record file: {path}")
        chosen_files.add(identity)
        raw = stream.read()
    path = file.relative_to(root).as_posix()
    record = sources.object_record(raw, "visual record")
    inherited = record_context(record)
    pin = {"path": path, "revision": name(record["revision"], "record revision"), "sha256": sources.digest(raw)}
    if not isinstance(record["facts"], list):
        raise ValueError(f"Provide a fact list for visual record {path}")
    applicable = []
    for fact in record["facts"]:
        row = fact_row(fact, inherited)
        if row["property"] not in context["properties"] or not matches(row["scope"], context):
            continue
        row["record"] = pin
        if "source" in row:
            row["source"], issue = pinned_source(root, row["source"], sources, cache)
            if issue:
                row["issue"] = issue
        applicable.append(row)
    return pin, applicable


def accepted_facts(rows):
    accepted = [row for row in rows if row["authority"] == "accepted"]
    baselines = {}
    for row in accepted:
        baselines.setdefault(row["decision"], []).append(row)
    valid = [row for row in accepted if "exception_of" not in row]
    pending = [row for row in accepted if "exception_of" in row]
    while pending:
        ready = []
        for row in pending:
            targets = baselines.get(row["exception_of"], [])
            if len(targets) == 1 and targets[0] in valid and within(row["scope"], targets[0]["scope"]):
                ready.append(row)
        if not ready:
            break
        valid.extend(ready)
        pending = [row for row in pending if row not in ready]
    for row in pending:
        row["issue"] = f"No unique applicable baseline decision: {row['exception_of']}"
    superseded = {row["exception_of"] for row in valid if "exception_of" in row}
    return [row for row in valid if row["decision"] not in superseded]


def resolve_property(prop, rows):
    accepted = accepted_facts(rows)
    strongest = [row for row in accepted if not any(
        within(other["scope"], row["scope"]) and not within(row["scope"], other["scope"]) for other in accepted
    )]
    result = {"property": prop, "status": "unknown", "evidence": strongest,
              "alternatives": [row for row in rows if row not in strongest]}
    competing_values = len({value_key(row["value"]) for row in strongest}) > 1
    if competing_values:
        result["question"] = f"Which recorded value applies to {prop}?"
    if not strongest:
        result["reason"] = "No applicable accepted visual decision"
    elif any("issue" in row for row in strongest):
        result["reason"] = "An applicable accepted decision has unavailable indexed evidence"
    elif competing_values:
        result["status"] = "conflict"
    else:
        result.update(status="resolved", value=strongest[0]["value"])
    return result


def resolve(root, request, sources):
    context = selection(request)
    grouped = {prop: [] for prop in context["properties"]}
    record_pins = []
    cache = {}
    chosen_files = set()
    for path in context["records"]:
        pin, facts = read_record(root, path, context, sources, cache, chosen_files)
        record_pins.append(pin)
        for fact in facts:
            grouped[fact["property"]].append(fact)
    properties = [resolve_property(prop, rows) for prop, rows in grouped.items()]
    resolution = {"schema": 1, "kind": "2d-visual-resolution", "selection": context, "records": record_pins,
                  "properties": properties}
    if "movement" in context:
        motion = {}
        for item in properties:
            prop = item["property"]
            if prop not in context["movement"]:
                continue
            if item["status"] != "resolved":
                raise ValueError(f"Required movement cue {prop} is {item['status']}")
            rows = grouped[prop]
            if any(row["authority"] == "accepted" and "issue" in row for row in rows):
                raise ValueError(f"Check the accepted source or baseline for {prop}")
            if any(not {"subject", "continuity"} <= row["scope"].keys() for row in item["evidence"]):
                raise ValueError(f"Bind {prop} explicitly to the selected character and continuity")
            value = item["value"]
            if value is None or value in ({}, []) or isinstance(value, str) and not value.strip():
                raise ValueError(f"Missing movement value for {prop}")
            motion[prop] = {"value": value, "evidence": item["evidence"]}
        resolution["motion"] = motion
    return resolution
