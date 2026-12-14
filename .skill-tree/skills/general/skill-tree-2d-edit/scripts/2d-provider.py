"""Plan, execute and reopen exact provider attempts without implicit resubmission."""

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import time


ROUTES = {"generate", "image-conditioned", "masked-edit", "crop-only"}
STATES = {"succeeded", "failed", "interrupted"}


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def normalize(root, spec, images, findings, sources):
    allowed = {"provider", "route", "prompt", "images", "mask", "settings", "brief", "timeout_seconds"}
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
        sources.require(isinstance(item, dict) and item.keys() <= {"role", "file", "crop"}
                        and sources.identifier(item.get("role")), "Invalid provider image role")
        pin = item.get("file")
        findings.pinned(root, pin, item["role"], sources)
        facts, _ = images.image(root, pin, item["role"], sources)
        row = {"role": item["role"], "file": pin, "size": facts["size"]}
        if "crop" in item:
            crop = sources.crop_record(item["crop"])
            sources.require(crop["size"] == facts["size"], "Crop-only inputs must name the materialized crop pixels")
            row["crop"] = crop
        ordered.append(row)
    mask = spec.get("mask")
    if mask is not None:
        findings.pinned(root, mask, "provider mask", sources)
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
    brief = spec.get("brief")
    if brief is not None:
        record = findings.json_record(root, brief, "art brief", sources)
        sources.require(record.get("kind") == "2d-art-brief" and record.get("ready") is True
                        and record.get("draft_prompt") == spec["prompt"], "The provider prompt differs from the ready pinned brief")
    return {"provider": provider, "route": inferred, "prompt": spec["prompt"], "images": ordered,
            "mask": mask, "settings": settings, "brief": brief, "timeout_seconds": timeout}


def attempt_dir(root, attempt, sources):
    key = sources.identity_key(attempt, "provider attempt")
    return sources.local_path(root, f".skill-tree/art-2d/provider-attempts/{key}", "provider attempt")


def source_pins_current(root, spec, findings, sources):
    for image in spec["images"]:
        findings.pinned(root, image["file"], image["role"], sources)
    for name in ("mask", "brief"):
        if spec[name] is not None:
            findings.pinned(root, spec[name], name, sources)


def prepared(root, path, attempt, sources):
    record = sources.object_record((path / "request.json").read_bytes(), "prepared provider request")
    sources.require(record.get("kind") == "2d-provider-request" and record.get("attempt") == attempt
                    and record.get("request_sha256") == sources.digest(encode(record.get("request"))),
                    "The stored provider request is inconsistent")
    return record


def reopen(root, path, attempt, findings, sources):
    record = prepared(root, path, attempt, sources)
    issues = []
    try:
        source_pins_current(root, record["request"], findings, sources)
    except (OSError, ValueError) as error:
        issues.append(str(error))
    dispatch_path = path / "claimed" / "dispatch.json"
    if dispatch_path.is_file():
        dispatch = sources.object_record(dispatch_path.read_bytes(), "provider dispatch")
        sources.require(dispatch.get("attempt") == attempt and dispatch.get("request_sha256") == record["request_sha256"],
                        "Stored provider dispatch differs from the prepared attempt")
        record["dispatch"] = dispatch
    outcome_path = path / "outcome.json"
    if outcome_path.is_file():
        outcome = sources.object_record(outcome_path.read_bytes(), "provider outcome")
        sources.require(outcome.get("kind") == "2d-provider-outcome" and outcome.get("attempt") == attempt
                        and outcome.get("request_sha256") == record["request_sha256"]
                        and outcome.get("status") in STATES and isinstance(outcome.get("outputs"), list)
                        and "dispatch" in record, "Provider outcome does not match the prepared attempt")
        for item in outcome["outputs"]:
            try:
                findings.pinned(root, item, "provider output", sources)
            except (OSError, ValueError) as error:
                issues.append(str(error))
        record.update(status=outcome["status"], outcome=outcome)
    else:
        record["status"] = "in-progress-or-interrupted" if (path / "claimed").is_dir() else "prepared"
    if issues:
        record.update(status="stale", issues=issues)
    return record


def claim(path, record, reference, sources):
    sources.require(sources.identifier(reference), "Dispatch requires a traceable executor reference")
    try:
        (path / "claimed").mkdir()
    except FileExistsError as error:
        raise ValueError("Provider attempt was already dispatched. Reopen the exact attempt.") from error
    proof = {"attempt": record["attempt"], "request_sha256": record["request_sha256"],
             "dispatched_at": now(), "executor_reference": reference}
    sources.publish_record(path / "claimed" / "dispatch.json", proof)
    return proof


def record_outcome(root, path, record, response, images, findings, sources):
    dispatch = sources.object_record((path / "claimed" / "dispatch.json").read_bytes(), "provider dispatch")
    sources.require(dispatch["request_sha256"] == record["request_sha256"]
                    and dispatch["attempt"] == record["attempt"], "Provider response lacks the original dispatch")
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
               **response, "outputs": pins}
    sources.publish_record(path / "outcome.json", outcome)
    return record | {"status": status, "dispatch": dispatch, "outcome": outcome}


def execute(root, path, record, images, findings, sources):
    choice = os.environ.get("SKILL_TREE_2D_PROVIDER_EXECUTABLE")
    sources.require(choice and Path(choice).is_absolute(), "Select the provider adapter via SKILL_TREE_2D_PROVIDER_EXECUTABLE")
    adapter = Path(choice).resolve()
    sources.require(adapter.is_file() and os.access(adapter, os.X_OK), "The selected provider adapter is unavailable")
    reference = adapter.name + " sha256:" + sources.image_digest(adapter)
    claim(path, record, reference, sources)
    started = time.monotonic()
    try:
        with subprocess.Popen([str(adapter)], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, start_new_session=(os.name == "posix")) as process:
            try:
                raw, _ = process.communicate(encode(record), timeout=record["request"]["timeout_seconds"])
            except subprocess.TimeoutExpired:
                try:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                except ProcessLookupError:
                    pass
                process.communicate()
                raise
        sources.require(process.returncode == 0, f"Provider adapter exited with code {process.returncode}")
        sources.require(len(raw) <= 64 * 1024, "Provider response exceeded the metadata limit")
        response = sources.object_record(raw, "provider adapter response")
        response.setdefault("reference", reference)
        response.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
        source_pins_current(root, record["request"], findings, sources)
        return record_outcome(root, path, record, response, images, findings, sources)
    except subprocess.TimeoutExpired:
        status, message = "interrupted", "The provider adapter exceeded the dispatch time limit"
    except (OSError, ValueError) as error:
        status, message = "failed", str(error)
    return record_outcome(root, path, record, {"status": status, "reference": reference, "message": message,
                              "duration_ms": int((time.monotonic() - started) * 1000)}, images, findings, sources)


def operate(root, request, images, findings, sources):
    action = request.get("action")
    attempt = request.get("attempt")
    additions = {"prepare": {"spec"}, "execute": {"spec"}, "reopen": set(),
                 "claim": {"request_sha256", "reference"}, "record": {"request_sha256", "result"}}
    sources.require(isinstance(action, str) and action in additions
                    and request.keys() == {"action", "attempt"} | additions[action], "Select an exact provider attempt operation")
    path = attempt_dir(root, attempt, sources)
    if action in ("prepare", "execute"):
        spec = normalize(root, request["spec"], images, findings, sources)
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
        record = prepared(root, path, attempt, sources)
        source_pins_current(root, record["request"], findings, sources)
        sources.require(request["request_sha256"] == record["request_sha256"], "The declared provider request fingerprint changed")
        if action == "claim":
            return record | {"status": "dispatched", "dispatch": claim(path, record, request["reference"], sources)}
        return record_outcome(root, path, record, request["result"], images, findings, sources)
    return reopen(root, path, attempt, findings, sources)
