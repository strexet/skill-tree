"""Plan, execute and reopen exact provider attempts without implicit resubmission."""

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import signal
import subprocess
import tempfile
from threading import Thread
import time


ROUTES = {"generate", "image-conditioned", "masked-edit", "crop-only"}
ATTEMPTS = ".skill-tree/art-2d/provider-attempts"
STATES = {"succeeded", "failed", "interrupted"}


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def verify_crop(root, source, crop, fragment, facts, images, findings, sources):
    findings.pinned(root, source, "crop source", sources)
    original_facts, original = images.image(root, source, "crop source", sources)
    x, y = crop["origin"]
    width, height = crop["size"]
    full_width, full_height = original["size"]
    sources.require(crop["frame"] == "top-left source pixels" and x + width <= full_width and y + height <= full_height
                    and facts["pixel_format"] == original_facts["pixel_format"]
                    and facts["color_sha256"] == original_facts["color_sha256"],
                    "Crop provenance requires a compatible rectangle in top-left source pixels")
    channels = images.PIXEL_CHANNELS[original["pixel_format"]]
    for row in range(height):
        offset = ((y + row) * full_width + x) * channels
        step = width * channels
        sources.require(original["pixels"][offset:offset + step] == fragment["pixels"][row * step:(row + 1) * step],
                        "Materialized crop differs from the declared source rectangle")


def normalize(root, spec, images, findings, sources, load=None):
    allowed = {"provider", "route", "prompt", "images", "mask", "settings", "brief", "timeout_seconds", "placement_confirmation", "repair_adapter", "repair_plan", "subject_origin", "style_approval"}
    sources.require(isinstance(spec, dict) and spec.keys() <= allowed and sources.identifier(spec.get("prompt")),
                    "Provide the exact provider request and prompt")
    provider = spec.get("provider")
    sources.require(isinstance(provider, dict) and set(provider) == {"id", "routes", "settings"}
                    and sources.identifier(provider["id"]) and isinstance(provider["routes"], list)
                    and all(isinstance(route, str) and route in ROUTES for route in provider["routes"])
                    and isinstance(provider["settings"], list)
                    and all(sources.identifier(name) for name in provider["settings"]), "Invalid provider capabilities")
    sources.require(len(set(provider["routes"])) == len(provider["routes"])
                    and len(set(provider["settings"])) == len(provider["settings"]), "Duplicate provider capabilities")
    settings = spec.get("settings", {})
    sources.require(isinstance(settings, dict) and settings.keys() <= set(provider["settings"]),
                    "Requested settings exceed the provider capabilities")
    timeout = spec.get("timeout_seconds", 120)
    sources.require(type(timeout) is int and 1 <= timeout <= 600, "Provider timeout requires 1–600 seconds")
    inputs = spec.get("images", [])
    sources.require(isinstance(inputs, list), "Provide ordered provider image inputs")
    ordered = []
    for item in inputs:
        sources.require(isinstance(item, dict) and item.keys() <= {"role", "file", "crop", "source"}
                        and sources.identifier(item.get("role")), "Invalid provider image role")
        pin = item.get("file")
        findings.pinned(root, pin, item["role"], sources)
        facts, fragment = images.image(root, pin, item["role"], sources)
        row = {"role": item["role"], "file": pin, "size": facts["size"]}
        if "crop" in item:
            crop = sources.crop_record(item["crop"])
            sources.require(crop["size"] == facts["size"], "Crop-only inputs must name the materialized crop pixels")
            row["crop"] = crop
        if "source" in item:
            sources.require("crop" in row, "A crop source requires the recorded source rectangle")
            verify_crop(root, item["source"], row["crop"], fragment, facts, images, findings, sources)
            row["source"] = item["source"]
        ordered.append(row)
    mask = spec.get("mask")
    if mask is not None:
        mask_path = findings.pinned(root, mask, "provider mask", sources)
        edits = sources.local_path(root, ".skill-tree/art-2d/edits", "edit storage")
        if edits.is_dir() and any(parent.samefile(edits) for parent in mask_path.parents):
            sources.require("repair_plan" in spec, "An indexed mask requires the approved repair plan")
        facts, _ = images.image(root, mask, "provider mask", sources)
        bases = [row for row in ordered if row["role"] == "base" and "crop" not in row]
        sources.require(len(bases) == 1 and facts["native_png"] and facts["pixel_format"] == "gray"
                        and facts["size"] == bases[0]["size"], "The provider mask must match a single full-size base")
        inferred = "masked-edit"
    elif not ordered:
        inferred = "generate"
    elif all("crop" in item for item in ordered):
        inferred = "crop-only"
    else:
        inferred = "image-conditioned"
    route = spec.get("route", "auto")
    sources.require(route in ("auto", inferred) and inferred in provider["routes"],
                    f"The selected provider does not support the required {inferred} route")
    subject_inputs = [r for r in ordered if r["role"] == "subject"]
    brief = spec.get("brief")
    origin = spec.get("subject_origin")
    if subject_inputs or origin is not None:
        sources.require((brief is None) != (origin is None) and subject_inputs
                        and all("crop" not in r for r in subject_inputs),
                        "Subject inputs require the complete inspected views and one ready brief")
    if brief is not None or origin is not None:
        record = findings.json_record(root, brief if origin is None else origin, "art brief", sources)
        sources.require(record.get("kind") == "2d-art-brief" and record.get("ready") is True,
                        "Use a ready pinned brief")
        if origin is None:
            sources.require(record.get("draft_prompt") == spec["prompt"],
                            "The provider prompt differs from the ready pinned brief")
        else:
            guide = record.get("subject_guidance")
            roles = [r["role"] for r in ordered if r["role"] != "subject"]
            sources.require(roles in (["base"], ["base", "style"])
                            and ordered[len(roles):] == subject_inputs and sources.identifier(guide)
                            and guide in spec["prompt"] and record.get("subject_profile"),
                            "Derived requests must retain the inspected subject and original guidance")
        references = record.get("references")
        sources.require(isinstance(references, list) and all(isinstance(item, dict) for item in references),
                        "The ready brief requires ordered reference roles")
        expected = [(item.get("role"), item.get("sha256")) for item in references if "path" in item]
        supplied = [(item["role"], item.get("source", item["file"])["sha256"]) for item in ordered]
        subjects = [item for item in references if item.get("role") == "subject"]
        if subjects or "subject_profile" in record:
            profile = record.get("subject_profile")
            sources.require(subjects and isinstance(profile, dict) and not profile.get("questions")
                            and profile.get("sha256") == sources.digest(sources.record_content(
                                {k: v for k, v in profile.items() if k != "sha256"}))
                            and isinstance(profile.get("images"), list)
                            and all(isinstance(p, dict) for p in profile["images"])
                            and [(p.get("path"), p.get("sha256")) for p in profile["images"]]
                            == [(p.get("path"), p.get("sha256")) for p in subjects]
                            == [(r["file"]["path"], r["file"]["sha256"]) for r in subject_inputs],
                            "Provider requires the current inspected subject profile")
            for ref in subjects:
                findings.pinned(root, {k: ref[k] for k in ("path", "sha256")}, "subject reference", sources)
        route_base = record.get("route", {}).get("source_sha256")
        sources.require(origin is not None or (supplied == expected and
                        (route_base is None or ("base", route_base) in supplied)),
                        "Provider images differ from the ordered inputs of the ready brief")
    binding = {} if origin is None else {"subject_origin": origin}
    if origin is not None:
        sources.require(managed_origin(root, ordered[0]["file"], sources) == origin,
                        "The derived base must be an output of the original subject")
        if roles == ["base", "style"]:
            approval = findings.json_record(root, spec.get("style_approval"), "style approval", sources)
            sources.require(approval.get("kind") == "owner-style-approval"
                            and approval.get("sample") == ordered[1]["file"]
                            and "Scope: " + json.dumps(approval.get("scope"), sort_keys=True,
                                                       ensure_ascii=False) in spec["prompt"],
                            "Select the approved style sample and treatment")
            binding["style_approval"] = spec["style_approval"]
    sources.require("style_approval" not in spec or "style_approval" in binding,
                    "Style approval requires a scoped subject transfer")
    if "repair_adapter" in spec:
        sources.require("repair_plan" in spec, "Bind adapter settings to an exact plan")
    if "repair_plan" in spec:
        pin = spec["repair_plan"]
        record = findings.repair_record(root, pin, "repair plan", sources)
        plan = record.get("plan")
        bases = [row for row in ordered if row["role"] == "base"]
        sources.require(record.get("kind") == "2d-edit-plan" and isinstance(plan, dict)
                        and plan.get("mode") == "repair" and len(bases) == 1
                        and isinstance(plan.get("repair_bounds"), list), "Select one planned repair base")
        sources.require(load is not None, "Reopen the original edit plan before dispatch")
        directory = sources.local_path(root, ".skill-tree/art-2d/edits/" + sources.identity_key(record["edit"], "edit"),
                                       "repair workspace")
        edit = load("2d-edit-candidate")
        canonical = directory / "plan.json"
        if "repair" in plan:
            binding["repair_clearance"] = findings.clearance(root, pin, record, sources)
        else:
            sources.require(pin["path"] == canonical.relative_to(root).as_posix(), "Use the original indexed plan")
        sources.require(edit.edit_plan(root, record["source"], directory, images, load("2d-pixels"), findings,
                                       sources, load("2d-outpaint")) == plan, "Stale repair plan")
        base = bases[0]
        crop = base.get("crop")
        sources.require((crop is None or "source" in base)
                        and base.get("source", base["file"]) == plan["base"]["image"],
                        "Repair source differs from the planned base")
        approved = plan["protection"]["mask"]
        findings.pinned(root, approved, "repair mask", sources)
        facts, decoded = images.image(root, approved, "repair mask", sources)
        sources.require(facts["native_png"] and facts["pixel_format"] == "gray"
                        and facts["size"] == plan["protection"]["canvas"]
                        and set(decoded["pixels"]) == {0, 255}
                        and images.mask_bounds(decoded["pixels"], facts["size"]) == plan["repair_bounds"],
                        "Planned repair bounds differ from the actual mask")
        sources.require(mask is None or mask == approved, "Provider attempt used a different mask")
        fragment = plan.get("repair_crop", {}).get("fragment")
        if crop and fragment is None:
            fragment = dict(source_origin=[0, 0], size=crop["size"], destination=crop["origin"])
        images.repair_placement(plan, crop, fragment, base["size"])
        adapter = repair_adapter(base, mask)
        sources.require(spec.get("repair_adapter") == adapter and images.pair(spec["repair_adapter"]["size"], 1)
                        and len(ordered) == 1 and not settings and brief is None
                        and spec["prompt"] == plan["change_request"],
                        "Match the repair prompt, native grid, straight alpha and mask polarity without adapter overrides")
        if "description" in plan["destination"] and "repair" not in plan:
            sources.require("placement_confirmation" in spec, "Confirm placement before provider dispatch")
            proof = findings.repair_record(root, spec["placement_confirmation"], "placement confirmation", sources)
            sources.require(proof == dict(kind="owner-placement-confirmation", edit=record["edit"],
                            plan_sha256=pin["sha256"], mask_sha256=approved["sha256"]), "Placement confirmation differs")
            binding["placement_confirmation"] = spec["placement_confirmation"]
        binding.update(repair_plan=pin, repair_mask=approved, repair_adapter=adapter,
                       repair_target=repair_target(plan))
        if "coverage" in plan["protection"]:
            binding["repair_coverage"] = plan["protection"]["coverage"]
    sources.require("placement_confirmation" not in spec or "placement_confirmation" in binding,
                    "Use a placement pin only for described rectangles")
    return {**binding, "provider": provider, "route": inferred, "prompt": spec["prompt"], "images": ordered,
            "mask": mask, "settings": settings, "brief": brief, "timeout_seconds": timeout}


def attempt_dir(root, attempt, sources):
    key = sources.identity_key(attempt, "provider attempt")
    return sources.local_path(root, f"{ATTEMPTS}/{key}", "provider attempt")


def repair_adapter(base, mask):
    return dict(frame="top-left source pixels", alpha="straight", size=base["size"],
                polarity="white-edits" if mask else "local-only")


def repair_target(plan):
    return {k: plan[k] for k in ("brief", "view", "revision")} | dict(
        asset=plan["base"]["selection"]["asset"], target_use=plan["base"]["target_use"],
        canvas=plan["protection"]["canvas"], scope=plan["protection"]["scope_sha256"])


def source_pins_current(root, spec, findings, sources):
    if "operation" in spec:
        spending_scope(root, spec, findings, sources)
    if "repair_clearance" in spec:
        pin = spec["repair_plan"]
        record = findings.repair_record(root, pin, "repair plan", sources)
        sources.require(findings.clearance(root, pin, record, sources) == spec["repair_clearance"],
                        "Changed repair clearance")
    if "repair_plan" in spec:
        record = findings.repair_record(root, spec["repair_plan"], "repair plan", sources)
        plan = record["plan"]
        base = spec["images"][0]
        mask = spec["mask"]
        scope = plan["protection"]
        sources.require(len(spec["images"]) == 1 and base["role"] == "base"
                        and base.get("source", base["file"]) == plan["base"]["image"]
                        and spec["prompt"] == plan["change_request"] and spec["brief"] is None
                        and not spec["settings"] and spec.get("repair_target") == repair_target(plan)
                        and spec.get("repair_adapter") == repair_adapter(base, mask)
                        and spec.get("repair_mask") == scope["mask"] and (mask is None or mask == scope["mask"])
                        and spec.get("repair_coverage") == scope.get("coverage")
                        and ("repair" in plan) == ("repair_clearance" in spec),
                        "Stale repair binding. Prepare the current approved plan")
        if "description" in plan["destination"] and "repair" not in plan:
            proof = findings.repair_record(root, spec.get("placement_confirmation"), "placement confirmation", sources)
            sources.require(proof == dict(kind="owner-placement-confirmation", edit=record["edit"],
                            plan_sha256=spec["repair_plan"]["sha256"], mask_sha256=scope["mask"]["sha256"]),
                            "Placement confirmation differs")
        opened = sources.reopen(root, plan["base"]["selection"])
        sources.require(opened["reproducible"] and opened["record_sha256"] == plan["base"]["record_sha256"],
                        "The repair base changed")
    for key in ("repair_plan", "repair_mask", "repair_coverage", "placement_confirmation", "subject_origin", "style_approval"):
        if key in spec:
            findings.pinned(root, spec[key], key, sources)
    for image in spec["images"]:
        findings.pinned(root, image["file"], image["role"], sources)
        if "source" in image:
            findings.pinned(root, image["source"], "crop source", sources)
    for name in ("mask", "brief"):
        if spec[name] is not None:
            findings.pinned(root, spec[name], name, sources)


def read_attempt_record(root, path, label, sources):
    raw = path.read_bytes()
    pin = {"path": path.relative_to(root).as_posix(), "sha256": sources.digest(raw)}
    return sources.object_record(raw, label), pin


def prepared(root, path, attempt, sources):
    record, pin = read_attempt_record(root, path / "request.json", "prepared provider request", sources)
    sources.require(record.get("kind") == "2d-provider-request" and record.get("attempt") == attempt
                    and record.get("request_sha256") == sources.digest(encode(record.get("request"))),
                    "The stored provider request is inconsistent")
    return record, pin


def staged_input(root, directory, source, label, findings, sources):
    original = findings.pinned(root, source, label, sources)
    directory.mkdir(parents=True, exist_ok=True)
    suffix = original.suffix.lower()
    suffix = suffix if suffix.isascii() and suffix.lstrip(".").isalnum() and len(suffix) <= 8 else ""
    target = directory / (source["sha256"] + suffix)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        prepared = Path(temp) / "input"
        shutil.copyfile(original, prepared)
        sources.require(sources.image_digest(prepared) == source["sha256"], f"Changed bytes while staging {label}")
        prepared.chmod(0o444)
        sources.publish_file(target, prepared)
    return {"path": target.relative_to(root).as_posix(), "sha256": source["sha256"]}


def dispatch_file(path):
    return path / "dispatch.json"


def read_dispatch(root, path, record, sources):
    dispatch, pin = read_attempt_record(root, dispatch_file(path), "provider dispatch", sources)
    sources.require(dispatch.get("attempt") == record["attempt"] and dispatch.get("request_sha256") == record["request_sha256"]
                    and dispatch.get("executor") in ("command", "host")
                    and dispatch.get("execution_sha256") == sources.digest(encode(dispatch.get("execution"))),
                    "Stored provider dispatch differs from the prepared attempt")
    return dispatch, pin


def reopen(root, path, attempt, findings, sources):
    record, request_pin = prepared(root, path, attempt, sources)
    evidence = {"request": request_pin}
    issues = []
    try:
        source_pins_current(root, record["request"], findings, sources)
    except (OSError, ValueError) as error:
        issues.append(str(error))
    if dispatch_file(path).is_file():
        record["dispatch"], evidence["dispatch"] = read_dispatch(root, path, record, sources)
        try:
            source_pins_current(root, record["dispatch"]["execution"], findings, sources)
        except (OSError, ValueError) as error:
            issues.append(str(error))
    outcome_path = path / "outcome.json"
    if (path / "settled.json").exists():
        if outcome_path.exists():
            record["interruption"], evidence["interruption"] = read_attempt_record(
                root, outcome_path, "original interruption", sources)
        outcome_path = path / "settled.json"
    if outcome_path.is_file():
        outcome, evidence["outcome"] = read_attempt_record(root, outcome_path, "provider outcome", sources)
        sources.require(outcome.get("kind") == "2d-provider-outcome" and outcome.get("attempt") == attempt
                        and outcome.get("request_sha256") == record["request_sha256"]
                        and outcome.get("status") in STATES and isinstance(outcome.get("outputs"), list)
                        and "dispatch" in record and outcome.get("dispatch_sha256") == evidence["dispatch"]["sha256"],
                        "Provider outcome does not match the prepared attempt and its exact dispatch")
        if outcome_path.name == "settled.json":
            evidence["resolution"] = outcome["resolution"]
            proof = findings.repair_record(root, evidence["resolution"], "provider reconciliation", sources)
            sources.require(outcome["prior"] == evidence.get("interruption") and proof["dispatch"] == evidence["dispatch"]
                            and proof["result"]["status"] == outcome["status"]
                            and proof["result"].get("outputs", []) == [item["path"] for item in outcome["outputs"]],
                            "Reconciliation or interruption evidence changed")
        for item in outcome["outputs"]:
            try:
                findings.pinned(root, item, "provider output", sources)
            except (OSError, ValueError) as error:
                issues.append(str(error))
        record.update(status=outcome["status"], outcome=outcome)
    else:
        record["status"] = "in-progress-or-interrupted" if "dispatch" in record else "prepared"
    for action, state in (("cancel", "cancelled"), ("reject", "rejected")):
        if (path / (action + ".json")).is_file():
            proof, pin = read_attempt_record(root, path / (action + ".json"), action, sources)
            sources.require(proof["evidence"] == evidence and proof["request_sha256"] == record["request_sha256"],
                            "Disposition no longer matches attempt history")
            evidence[action] = pin
            record.update(status=state, reason=proof["reason"])
    if issues:
        record.update(status="stale", issues=issues)
    return record | {"evidence": evidence}



def spending_scope(root, spec, findings, sources):
    """Match the normalized, preflighted request against one owner-authorized operation."""
    scope = spec["operation"]
    require = sources.require
    require(isinstance(scope, dict) and set(scope) == {"authorization", "lane", "retry_of"}
            and sources.identifier(scope["lane"]) and (scope["retry_of"] is None or sources.identifier(scope["retry_of"])),
            "Specify an operation grant, work lane and previous attempt if retrying")
    grant = findings.repair_record(root, scope["authorization"], "operation permission", sources)
    limits = {"attempts", "parallel", "stop_after", "units", "per_attempt"}
    require(set(grant) == limits | {"kind", "operation", "owner", "lanes", "unit"}
            and grant["kind"] == "owner-generation-budget"
            and all(sources.identifier(grant[k]) for k in ("operation", "owner", "unit"))
            and all(type(grant[k]) is int and grant[k] > 0 for k in limits)
            and grant["parallel"] <= grant["attempts"] and isinstance(grant["lanes"], dict)
            and all(sources.identifier(k) and isinstance(v, list) and v and all(map(sources.identifier, v))
                    for k, v in grant["lanes"].items()), "Use a bounded owner generation grant")
    keys = [key for choices in grant["lanes"].values() for key in choices]
    digest = sources.digest(encode({k: v for k, v in spec.items() if k != "operation"}))
    require(len(keys) == len(set(keys)) and digest in grant["lanes"].get(scope["lane"], []),
            "Authorize the exact current method, provider settings and inputs")
    path = sources.local_path(root, sources.INDEX + "/operations/" +
                              sources.identity_key(grant["operation"], "operation"), "operation")
    return grant, path, digest


def transaction(root, sources):
    # Serialize short local decisions, never the provider call. SQLite releases the lock on process exit.
    import sqlite3
    from contextlib import contextmanager, closing

    @contextmanager
    def guard():
        path = sources.local_path(root, sources.INDEX + "/attempt-lock.sqlite", "attempt lock")
        with closing(sqlite3.connect(path, timeout=30)) as db:
            db.execute("BEGIN IMMEDIATE")
            yield
    return guard()


def accounting(record):
    outcome = record.get("outcome", {})
    usage = (record.get("interruption", {}).get("usage") or {}) | (outcome.get("usage") or {})
    elapsed = None
    if "dispatch" in record and "ended_at" in outcome:
        elapsed = max(0, round((datetime.fromisoformat(outcome["ended_at"]) -
                               datetime.fromisoformat(record["dispatch"]["dispatched_at"])).total_seconds() * 1000))
    return dict(attempt_ms=elapsed, provider_ms=outcome.get("duration_ms"), local_ms=record.get("dispatch", {}).get("local_ms"),
                agent_ms=usage.get("agent_ms"), tokens=usage.get("tokens"), spend=usage.get("spend"),
                interrupted_usage=record.get("interruption", {}).get("usage"),
                unmatched={k: v for k, v in usage.items() if k not in ("agent_ms", "tokens", "spend")})


def reservations(root, spec, findings, sources):
    grant, directory, digest = spending_scope(root, spec, findings, sources)
    scope = spec["operation"]
    slots = []
    for path in sorted(directory.glob("slot-*.json")):
        slot = sources.object_record(path.read_bytes(), "reservation")
        sources.require(slot["authorization"] == scope["authorization"], "Operation budget changed")
        attempt = slot["attempt"]
        row = reopen(root, attempt_dir(root, attempt, sources), attempt, findings, sources)
        sources.require(row["request_sha256"] == slot["request_sha256"] and row["status"] != "stale",
                        "Reconcile changed evidence before reserving another attempt")
        slots.append(dict(slot, status=row["status"], observed=accounting(row)))
    return grant, directory, digest, slots


def reserve(root, path, record, findings, sources):
    spec = record["request"]
    if "operation" not in spec:
        return
    scope = spec["operation"]
    grant, directory, digest, slots = reservations(root, spec, findings, sources)
    active = [s for s in slots if s["status"] != "cancelled"]
    require = sources.require
    require(not any(s["status"] in ("interrupted", "prepared") for s in active),
            "Reconcile interrupted effects or cancel the incomplete reservation first")
    require(sum(s["status"] == "in-progress-or-interrupted" for s in active) < grant["parallel"],
            "Parallel limit reached. Reconcile outstanding work")
    prior = [s for s in active if s["lane"] == scope["lane"]]
    require(not prior or prior[-1]["status"] in ("failed", "rejected"),
            "Reopen the existing result or reconcile outstanding effects before retry")
    require(scope["retry_of"] == (prior[-1]["attempt"] if prior else None),
            "Retry only the most recent rejected or failed attempt")
    require(sum(s["method"] == digest for s in prior) < grant["stop_after"],
            "Repeated failure limit reached. Select an authorized alternative")
    units = sum(max(grant["per_attempt"], s["observed"]["spend"] or grant["per_attempt"]) for s in active)
    require(len(active) < grant["attempts"] and units + grant["per_attempt"] <= grant["units"],
            "Operation budget exhausted. Obtain additional authorization")
    slot = dict(scope, method=digest, attempt=record["attempt"], request_sha256=record["request_sha256"])
    sources.publish_record(directory / f"slot-{len(slots):09}.json", slot)


def claim(root, path, record, reference, executor, findings, sources):
    started = time.monotonic()
    with transaction(root, sources):
        sources.require(not (path / "cancel.json").exists(), "Attempt was cancelled")
        return dispatch_once(root, path, record, reference, executor, findings, sources, started)


def disposition(root, request, path, images, findings, sources):
    action = request["action"]
    with transaction(root, sources):
        row = reopen(root, path, request["attempt"], findings, sources)
        sources.require(row["request_sha256"] == request["request_sha256"], "Wrong attempt identity")
        if action == "account":
            report = dict(status=row["status"], observed=accounting(row))
            if "operation" in row["request"]:
                grant, _, _, slots = reservations(root, row["request"], findings, sources)
                totals = {}
                for key in ("tokens", "spend"):
                    values = [s["observed"][key] for s in slots if s["status"] != "cancelled"]
                    totals[key] = sum(values) if values and None not in values else None
                report.update(unit=grant["unit"], reservations=slots, totals=totals)
            return report
        if action == "reconcile":
            sources.require(row["status"] in ("interrupted", "in-progress-or-interrupted"),
                            "Reconcile only an unresolved dispatch")
            proof = findings.repair_record(root, request["evidence"], "provider reconciliation", sources)
            sources.require(set(proof) == {"kind", "dispatch", "result"} and proof["kind"] == "provider-reconciliation"
                            and proof["dispatch"] == row["evidence"]["dispatch"] and isinstance(proof["result"], dict)
                            and proof["result"].get("status") in ("succeeded", "failed"),
                            "Reconciliation must settle the original dispatch")
            known = row.get("outcome", {}).get("usage") or {}
            reported = proof["result"].get("usage") or {}
            sources.require(isinstance(reported, dict) and all(known[k] == reported[k] for k in known.keys() & reported.keys()),
                            "Resolve conflicting usage before settling the dispatch")
            return record_outcome(root, path, row, proof["result"], row["dispatch"]["executor"],
                                  images, findings, sources, resolution=request["evidence"])
        expected = "prepared" if action == "cancel" else "succeeded"
        sources.require(row["status"] == expected and sources.identifier(request["reason"]),
                        "Cancel only unclaimed work or reject a current successful result with a reason")
        sources.publish_record(path / (action + ".json"), dict(request, evidence=row["evidence"]))
        return reopen(root, path, request["attempt"], findings, sources)


def dispatch_once(root, path, record, reference, executor, findings, sources, started):
    sources.require(sources.identifier(reference), "Dispatch requires a traceable executor reference")
    sources.require(not dispatch_file(path).exists(), "Provider attempt was already dispatched. Reopen the exact attempt.")
    spec = record["request"]
    source_pins_current(root, spec, findings, sources)
    directory = sources.local_path(root, (path / "inputs").relative_to(root).as_posix(), "attempt inputs")
    inputs = [{key: value for key, value in row.items() if key != "source"}
              | {"file": staged_input(root, directory, row["file"], row["role"], findings, sources)}
              for row in spec["images"]]
    execution = spec | {"images": inputs}
    # Keep local plan and permission evidence out of the provider payload.
    execution.pop("operation", None)
    execution.pop("subject_origin", None)
    execution.pop("style_approval", None)
    execution.pop("repair_clearance", None)
    execution.pop("repair_plan", None)
    execution.pop("repair_mask", None)
    execution.pop("repair_coverage", None)
    execution.pop("repair_target", None)
    execution.pop("placement_confirmation", None)
    for key in ("mask", "brief"):
        if spec[key] is not None:
            execution[key] = staged_input(root, directory, spec[key], key, findings, sources)
    source_pins_current(root, execution, findings, sources)
    reserve(root, path, record, findings, sources)
    proof = {"local_ms": round((time.monotonic()-started)*1000), "attempt": record["attempt"], "request_sha256": record["request_sha256"], "executor": executor,
             "dispatched_at": now(), "executor_reference": reference, "execution": execution,
             "execution_sha256": sources.digest(encode(execution))}
    with tempfile.TemporaryDirectory(dir=path) as temp:
        prepared = Path(temp) / "dispatch.json"
        prepared.write_bytes(encode(proof))
        try:
            os.link(prepared, dispatch_file(path))
        except FileExistsError as error:
            raise ValueError("Provider attempt was already dispatched. Reopen the exact attempt.") from error
    return proof


def record_outcome(root, path, record, response, executor, images, findings, sources, resolution=None):
    dispatch, dispatch_pin = read_dispatch(root, path, record, sources)
    sources.require(dispatch["executor"] == executor, "Provider response must use the original dispatch channel")
    fields = {"status", "outputs", "reference", "usage", "duration_ms", "message"}
    sources.require(isinstance(response, dict) and response.keys() <= fields
                    and isinstance(response.get("status"), str) and response["status"] in STATES
                    and sources.identifier(response.get("reference")), "Invalid provider response")
    outputs = response.get("outputs", [])
    status = response["status"]
    sources.require(isinstance(outputs, list) and (bool(outputs) if status == "succeeded" else not outputs),
                    "A successful provider attempt requires output images")
    pins = []
    for name in outputs:
        output = sources.file_path(root, name, "provider output")
        sources.require(output.is_relative_to(path / "outputs"), "Provider outputs belong to the exact attempt directory")
        pin = sources.file_pin(root, name, "provider output")
        images.image(root, pin, "provider output", sources)
        sources.require(pin not in pins, "Provider response repeats an output")
        pins.append(pin)
    usage = response.get("usage")
    sources.require(usage is None or isinstance(usage, dict) and
                    all(type(value) in (float, int) and 0 <= value and math.isfinite(value) for value in usage.values()),
                    "Provider usage must contain nonnegative numeric measurements")
    duration = response.get("duration_ms")
    sources.require(duration is None or type(duration) is int and duration >= 0, "Invalid provider duration")
    outcome = {"kind": "2d-provider-outcome", "attempt": record["attempt"], "request_sha256": record["request_sha256"],
               "dispatch_sha256": dispatch_pin["sha256"], **response, "outputs": pins}
    dest = path / ("settled.json" if resolution else "outcome.json")
    if resolution:
        outcome.update(resolution=resolution, prior=record["evidence"].get("outcome"))
    else:
        sources.require(not (path / "settled.json").exists(), "Already reconciled")
    outcome["ended_at"] = sources.object_record(dest.read_bytes(), "prior result").get("ended_at") if dest.exists() else now()
    sources.publish_record(dest, outcome)
    return reopen(root, path, record["attempt"], findings, sources)


def run_command(adapter, root, payload, timeout):
    limit = 64 * 1024
    started = time.monotonic()
    with tempfile.TemporaryFile() as prompt:
        prompt.write(encode(payload))
        prompt.seek(0)
        process = subprocess.Popen([str(adapter)], cwd=root, stdin=prompt, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, bufsize=0, start_new_session=(os.name == "posix"))
        result = Queue(maxsize=1)

        def collect():
            raw = bytearray()
            try:
                while len(raw) <= limit:
                    chunk = process.stdout.read(min(8192, limit + 1 - len(raw)))
                    if not chunk:
                        break
                    raw.extend(chunk)
                result.put(raw)
            except OSError as error:
                result.put(error)

        reader = Thread(target=collect, daemon=True)
        reader.start()
        try:
            try:
                raw = result.get(timeout=max(0, timeout - (time.monotonic() - started)))
            except Empty as error:
                raise subprocess.TimeoutExpired(adapter, timeout) from error
            if isinstance(raw, OSError):
                raise raw
            if len(raw) > limit:
                raise ValueError("Provider response exceeded the metadata limit")
            process.wait(timeout=max(0, timeout - (time.monotonic() - started)))
            if process.returncode:
                raise ValueError(f"Provider adapter exited with code {process.returncode}")
            return raw
        finally:
            if reader.is_alive() or process.poll() is None:
                try:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    pass
            process.stdout.close()


def uncertain_result(response, reference, message, duration=None):
    """Preserve provider receipts even if local validation fails after dispatch."""
    response = response if isinstance(response, dict) else {}
    reported = response.get("reference")
    result = dict(status="interrupted", message=message, reference=reported if isinstance(reported, str)
                  and reported.strip() else reference)
    elapsed = response.get("duration_ms", duration)
    if type(elapsed) is int and elapsed >= 0:
        result["duration_ms"] = elapsed
    usage = response.get("usage")
    if isinstance(usage, dict):
        result["usage"] = {k: v for k, v in usage.items()
                           if type(v) in (float, int) and v >= 0 and math.isfinite(v)}
    return result


def execute(root, path, record, images, findings, sources):
    choice = os.environ.get("SKILL_TREE_2D_PROVIDER_EXECUTABLE")
    sources.require(choice and Path(choice).is_absolute(), "Select the provider adapter via SKILL_TREE_2D_PROVIDER_EXECUTABLE")
    adapter = Path(choice).resolve()
    sources.require(adapter.is_file() and os.access(adapter, os.X_OK), "The selected provider adapter is unavailable")
    reference = adapter.name + " sha256:" + sources.image_digest(adapter)
    dispatch = claim(root, path, record, reference, "command", findings, sources)
    started = time.monotonic()
    response = None
    try:
        payload = record | {"request": dispatch["execution"], "execution_sha256": dispatch["execution_sha256"]}
        raw = run_command(adapter, root, payload, record["request"]["timeout_seconds"])
        response = sources.object_record(raw, "provider adapter response")
        response.setdefault("reference", reference)
        response.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
        with transaction(root, sources):
            return record_outcome(root, path, record, response, "command", images, findings, sources)
    except subprocess.TimeoutExpired:
        message = "The provider adapter exceeded the dispatch time limit"
    except (OSError, ValueError) as error:
        message = str(error)
    result = uncertain_result(response, reference, message, int((time.monotonic() - started) * 1000))
    with transaction(root, sources):
        return record_outcome(root, path, record, result, "command", images, findings, sources)


def operate(root, request, images, findings, sources, *, load=None):
    action = request.get("action")
    attempt = request.get("attempt")
    if action == "preflight":
        sources.require(set(request) == {"action", "spec"}, "Use a single proposed request")
        checked = normalize(root, request["spec"], images, findings, sources, load)
        return dict(method=sources.digest(encode(checked)), route=checked["route"])
    additions = {"prepare": {"spec"}, "execute": {"spec"}, "reopen": set(),
                 "claim": {"request_sha256", "reference"}, "record": {"request_sha256", "result"}}
    for key in ("reject", "cancel"):
        additions[key] = {"request_sha256", "reason"}
    additions.update(reconcile={"request_sha256", "evidence"}, account={"request_sha256"})
    if action in ("prepare", "execute") and "operation" in request:
        additions[action].add("operation")
    sources.require(isinstance(action, str) and action in additions
                    and request.keys() == {"action", "attempt"} | additions[action], "Select an exact provider attempt operation")
    path = attempt_dir(root, attempt, sources)
    if action in ("cancel", "reject", "account", "reconcile"):
        sources.require(path.is_dir(), "Select an existing attempt")
        return disposition(root, request, path, images, findings, sources)
    if action in ("prepare", "execute"):
        spec = normalize(root, request["spec"], images, findings, sources, load)
        if "operation" in request:
            spec["operation"] = request["operation"]
            spending_scope(root, spec, findings, sources)
        path.mkdir(parents=True, exist_ok=True)
        output = path / "outputs"
        sources.require(not output.is_symlink(), "Provider attempt output directory cannot be a symlink")
        output.mkdir(exist_ok=True)
        record = {"schema": 1, "kind": "2d-provider-request", "attempt": attempt, "request": spec,
                  "request_sha256": sources.digest(encode(spec)), "output_directory": output.relative_to(root).as_posix()}
        sources.publish_record(path / "request.json", record)
        if action == "execute":
            return execute(root, path, record, images, findings, sources)
    if action in ("claim", "record"):
        record, _ = prepared(root, path, attempt, sources)
        sources.require(request["request_sha256"] == record["request_sha256"], "The declared provider request fingerprint changed")
        if action == "claim":
            return record | {"status": "dispatched", "dispatch": claim(root, path, record, request["reference"],
                                                                     "host", findings, sources)}
        with transaction(root, sources):
            try:
                return record_outcome(root, path, record, request["result"], "host", images, findings, sources)
            except (OSError, ValueError) as error:
                if ("operation" not in record["request"] or (path / "outcome.json").exists()
                        or not isinstance(request["result"], dict) or request["result"].get("status") != "succeeded"):
                    raise
                result = uncertain_result(request["result"], "unverified host result", str(error))
                return record_outcome(root, path, record, result, "host", images, findings, sources)
    return reopen(root, path, attempt, findings, sources)


def selected_output(root, item, images, findings, sources):
    """Reopen a specific successful attempt and verify the observed output pin."""
    sources.require(isinstance(item, dict) and set(item) == {"attempt", "request_sha256", "output", "image"}
                    and type(item["output"]) is int and item["output"] >= 0, "Select a recorded provider image")
    record = operate(root, {"action": "reopen", "attempt": item["attempt"]}, images, findings, sources)
    sources.require(record["status"] == "succeeded" and record["request_sha256"] == item["request_sha256"],
                    "The provider attempt is stale or unsuccessful")
    outputs = record["outcome"]["outputs"]
    sources.require(item["output"] < len(outputs) and outputs[item["output"]] == item["image"],
                    "The selected output differs from the recorded image")
    facts, decoded = images.image(root, item["image"], "selected provider image", sources)
    facts["samples_sha256"] = sources.digest(decoded["pixels"])
    facts["dispatched_at"] = record["dispatch"].get("dispatched_at")
    return record["request"], facts


def indexed_subject(root, selection, base, sources):
    """Match the selected revision, exact image and pinned original brief."""
    entry = sources.reopen(root, selection)
    record = entry["record"]
    image = record["image"]
    sources.require(entry["reproducible"] and record["status"] in ("accepted", "working")
                    and image["sha256"] == base["sha256"]
                    and sources.file_path(root, image["path"], "indexed image").samefile(
                        sources.file_path(root, base["path"], "working base")),
                    "Select the exact reproducible subject revision")
    origins = [item["file"] for item in record["inputs"] if item["role"] == "subject-origin"]
    sources.require(len(origins) == 1, "Use a single recorded subject origin")
    return origins[0]


def managed_origin(root, base, sources):
    """Resolve provider outputs and promoted edits even without a revision hint."""
    path = sources.file_path(root, base["path"], "working base")
    origin = provider_origin(root, base, path, sources)
    # Strict edits and assemblies have their own paths. Broad edits can also
    # share a retained blob. Inspect metadata only until the exact path matches.
    index = sources.local_path(root, sources.INDEX + "/revisions", "revision index")
    for item in index.glob("*/*.json"):
        sources.require(not item.is_symlink() and not item.parent.is_symlink(), "Invalid revision index link")
        record = sources.object_record(item.read_bytes(), "indexed revision")
        if record.get("status") not in ("accepted", "working") or not any(
                ref.get("role") == "subject-origin" for ref in record.get("inputs", [])):
            continue
        indexed = sources.local_path(root, record["image"]["path"], "indexed image")
        if not indexed.is_file() or not indexed.samefile(path):
            continue
        selection = {key: record[key] for key in ("asset", "revision")}
        sources.require(sources.revision_file(root, **selection) == item, "Mismatched indexed revision")
        actual = indexed_subject(root, selection, base, sources)
        sources.require(origin is None or actual == origin, "Conflicting subject origins for one image")
        origin = actual
    return origin


def provider_origin(root, base, path, sources):
    attempts = sources.local_path(root, ATTEMPTS, "provider storage")
    if not attempts.is_dir():
        return None
    for directory in path.parents:
        if not directory.parent.samefile(attempts):
            continue
        record = sources.object_record((directory / "request.json").read_bytes(), "input attempt")
        request, _ = prepared(root, directory, record["attempt"], sources)
        spec = request["request"]
        if any(row["role"] == "subject" for row in spec["images"]):
            sources.require(not (directory / "reject.json").exists(), "Do not reuse a rejected subject output")
            path_out = directory / "settled.json"
            if not path_out.exists():
                path_out = directory / "outcome.json"
            outcome = sources.object_record(path_out.read_bytes(), "input outcome")
            _, receipt = read_dispatch(root, directory, record, sources)
            sources.require(outcome["status"] == "succeeded" and outcome["dispatch_sha256"] == receipt["sha256"]
                            and outcome["request_sha256"] == request["request_sha256"]
                            and any(row["sha256"] == base["sha256"] and
                                    path.samefile(sources.file_path(root, row["path"], "output"))
                                    for row in outcome["outputs"]), "Use a recorded subject output")
            return spec["brief"] or spec["subject_origin"]
        break
    return None


def carry_subject(spec, brief, origin):
    """Keep the original views available after selecting a working base."""
    profile = brief["subject_profile"]
    spec["subject_origin"] = origin
    spec["images"].extend({"role": "subject", "file": {k: view[k] for k in ("path", "sha256")}}
                          for view in profile["images"])
    if brief["subject_guidance"] not in spec["prompt"]:
        spec["prompt"] += "\n" + brief["subject_guidance"]
    return dict(brief=origin, profile_sha256=profile["sha256"], views=profile["images"],
                required=[r["trait"] for r in profile["traits"] if r["required"]])


def scene_checks(checks, handoff, output, sources):
    sources.require(isinstance(checks, dict) and isinstance(checks.get("scene"), dict),
                    "Record subject and scene observations at target size")
    scene = checks["scene"]
    names = {"readability", "occlusion", "lighting", "contact", "style"}
    names.update("trait:" + k for k in handoff["required"])
    sources.require(scene.get("image_sha256") == output["sha256"]
                    and scene.get("profile_sha256") == handoff["profile_sha256"]
                    and isinstance(scene.get("observations"), dict) and set(scene["observations"]) == names,
                    "Bind every scene and subject check to the current image and original profile")
    for row in scene["observations"].values():
        sources.require(isinstance(row, dict) and row.get("result") == "pass"
                        and sources.identifier(row.get("observation")), "Resolve missing traits and scene drift")
    return {k: v for k, v in checks.items() if k != "scene"}
