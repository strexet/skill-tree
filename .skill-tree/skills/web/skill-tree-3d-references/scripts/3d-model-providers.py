"""Manage ArtWorkshop provider operations and describe exact native host calls."""

import mimetypes
import re
import struct
from uuid import uuid4


LOCAL_PROVIDER = "blender"
EXTERNAL_PROVIDERS = {"meshy-cli", "tripo-studio-mcp"}
EXTERNAL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,159}")
RESOLUTIONS = {"standard": "2k", "detailed": "4k", "extreme": "8k"}
ACTIONS = {"provider-prepare", "provider-claim", "provider-record"}
UNSETTLED = {"submitted", "pending", "unknown"}


def selection(name, require):
    require(isinstance(name, str) and (name == LOCAL_PROVIDER or name in EXTERNAL_PROVIDERS),
            "Unknown model provider")
    return name


def frozen_settings(settings, operation, require):
    allowed = {"model", "texture", "texture_quality", "pbr"} if operation == "generate" else {
        "model", "texture_quality", "prompt", "delight",
    }
    require(isinstance(settings, dict) and set(settings) <= allowed, "Unsupported provider settings")
    settings = {"texture_quality": "standard", **settings}
    require(settings["texture_quality"] in RESOLUTIONS, "Unsupported provider texture quality")
    if operation == "generate":
        require("model" in settings, "Select the exact provider model before estimating cost")
    if "model" in settings:
        require(isinstance(settings["model"], str) and EXTERNAL_ID.fullmatch(settings["model"]),
                "Invalid provider model version")
    for flag in ("texture", "pbr", "delight"):
        if flag in settings:
            require(type(settings[flag]) is bool, f"Provider {flag} must be a boolean")
    if operation == "retexture":
        require(isinstance(settings.get("prompt"), str) and 0 < len(settings["prompt"].strip()) <= 800,
                "Provider retexture requires a bounded style prompt")
    return settings


def prepare(root, state, attempt, request, workshop, load_pins):
    require = workshop.require
    packet = attempt["packet"]
    provider = state.get("provider", LOCAL_PROVIDER)
    require(provider in EXTERNAL_PROVIDERS, "The local Blender route does not dispatch a provider job")
    operation = request["operation"]
    stage = packet["stage"]
    require((stage, operation) in {("blockout", "generate"), ("texture", "retexture")},
            "The provider operation is unsupported for this stage")
    account = request.get("account")
    require(isinstance(account, str) and EXTERNAL_ID.fullmatch(account),
            "Bind an opaque account identifier for the selected provider")
    estimate = request.get("estimate")
    require(isinstance(estimate, dict) and set(estimate) == {"credits", "basis"}
            and type(estimate["credits"]) is int and estimate["credits"] >= 0
            and estimate["basis"] in ("documented", "preview"),
            "Provider operation requires a documented or preview credit estimate")
    settings = frozen_settings(request["settings"], operation, require)
    if operation == "generate":
        require(settings.get("texture", True) or not settings.get("pbr"),
                "PBR requires texture generation")
    elif provider == "meshy-cli":
        require("delight" not in settings, "Meshy retexture does not support delight")
    else:
        require("model" not in settings, "Tripo retexture uses the source model")
    arguments = {"provider": provider, "operation": operation, "account": account,
                 "estimate": estimate, "settings": settings, "attempt": attempt["id"],
                 "packet_sha256": workshop.digest(packet), "run": state["run"]}
    if operation == "generate":
        name = request.get("input")
        if "component" in packet:
            require(request.get("component") == packet["component"] and not settings.get("texture", True),
                    "Select only the reviewed component and geometry settings")
            arguments.update(component=packet["component"], target=packet["target"])
            clay = packet["clay"]
        else:
            clay = packet["supplied"]["clay"]
        require(isinstance(name, str) and name in clay and name != "clay",
                "Select an approved clay view for the provider upload")
        pin = clay[name]
        load_pins(root, {"provider-input": pin})
        mime, _ = mimetypes.guess_type(pin["path"])
        require(state["fixture"] or mime in {"image/jpeg", "image/png", "image/webp"},
                "Provider input requires a supported local reference image")
        arguments["input"] = {"pin": pin, "content_type": mime or "image/png",
                              "size_bytes": workshop.rooted(root, pin["path"]).stat().st_size}
    else:
        require("input" not in request, "Text retexture accepts the approved source asset without uploads")
        blockout = state["stages"]["blockout"]["current"]
        source = blockout.get("provider-operation", {})
        basis = source.get("request", {})
        require(source.get("state") == "delivered" and basis.get("account") == account
                and basis.get("provider") == provider,
                "Provider edit requires an accepted asset from this account and provider")
        arguments["source"] = {"task_id": source["task_id"], "asset_id": source["asset_id"],
                               "glb": source["artifacts"]["glb"],
                               "detail_seal": packet["predecessors"]["detail"]}
    original = attempt.get("provider-operation")
    if original and original["request"] == arguments:
        return {"operation": original}
    require(original is None or original["state"] == "prepared",
            "A dispatched provider operation belongs to the original request")
    operation_id = "provider-" + uuid4().hex
    fingerprint = workshop.digest({"request": arguments, "id": operation_id})
    prepared = {"id": operation_id, "request": arguments, "request_sha256": fingerprint,
                "state": "prepared", "records": {}}
    attempt["provider-operation"] = prepared
    return {"operation": prepared}


def approval_for(root, pin, fingerprint, fixture, workshop, read_pin):
    proof = read_pin(root, pin, "provider-approval")
    require = workshop.require
    require(set(proof) == {"schema", "origin", "decision", "request_sha256", "presentation", "response"}
            and proof["origin"] == ("fixture" if fixture else "skill-tree-host")
            and proof["decision"] == "approve" and proof["request_sha256"] == fingerprint
            and all(isinstance(proof[name], str) and EXTERNAL_ID.fullmatch(proof[name])
                    for name in ("presentation", "response")),
            "Provider approval must bind the exact displayed request and observed owner response")
    return pin


def tripo_create(operation, args, key):
    settings = args["settings"]
    quality = settings["texture_quality"]
    if operation == "generate":
        data = {"idempotency_key": key, "family": "hd", "image_key": {"from": "upload-object-key"},
                "texture": settings.get("texture", True)}
        if "model" in settings:
            data["model_version"] = settings["model"]
        if data["texture"]:
            data.update(texture_quality=quality, pbr=settings.get("pbr", False))
        return "tripo_image_to_model", data
    return "tripo_texture_model", {
        "idempotency_key": key, "source_model_id": args["source"]["asset_id"],
        "prompt_text": settings["prompt"], "texture_quality": quality,
        "delight": settings.get("delight", False),
    }


def dispatch(operation, action, fixture):
    args = operation["request"]
    provider = args["provider"]
    kind = args["operation"]
    settings = args["settings"]
    task = operation.get("task_id")
    call = {"provider": provider, "account": args["account"], "action": action, "fixture": fixture,
            "request_sha256": operation["request_sha256"]}
    if action == "submit" and "input" in args:
        call["input"] = args["input"]["pin"]
    if provider == "meshy-cli":
        resource = "image-to-3d" if kind == "generate" else "retexture"
        base = ["meshy", resource]
        if action == "submit":
            cmd = [*base, "create", "--async", "--format", "json"]
            if kind == "generate":
                cmd += ["--image-url", "{verified-reference}", "--should-texture",
                        str(settings.get("texture", True)).lower()]
                if settings.get("pbr"):
                    cmd += ["--enable-pbr", "true"]
            else:
                cmd += ["--input-task-id", args["source"]["task_id"], "--text-style-prompt",
                        settings["prompt"], "--enable-original-uv", "true"]
            if settings.get("texture", True):
                cmd += ["--texture-resolution", RESOLUTIONS[settings["texture_quality"]]]
            if "model" in settings:
                cmd += ["--ai-model", settings["model"]]
        elif action == "status":
            cmd = [*base, "get", task, "--format", "json"] if task else [*base, "list", "--format", "json"]
        else:
            # Read result metadata. The host downloads the existing GLB and thumbnail from that result.
            cmd = [*base, "get", task, "--format", "json"]
        call["argv"] = cmd
    else:
        create, args_for_create = tripo_create(kind, args, operation["id"])
        if action == "submit":
            call.update(tool=create, arguments=args_for_create)
            if kind == "generate":
                reference = args["input"]
                call["upload"] = {"tool": "tripo_create_image_upload_grant", "arguments": {
                    "content_type": reference["content_type"], "size_bytes": reference["size_bytes"]}}
        elif action == "status":
            if task:
                call.update(tool="tripo_get_model_task", arguments={"task_id": task})
            else:
                call.update(tool="tripo_get_model_task_by_idempotency_key",
                            arguments={"creation_tool": create, "idempotency_key": operation["id"]})
        else:
            call.update(tool="tripo_get_model_asset", arguments={"model_id": operation["asset_id"]})
    return call


def claim(root, state, attempt, request, workshop, read_pin, load_pins, *, current):
    require = workshop.require
    operation = attempt["provider-operation"]
    args = operation["request"]
    require(request.get("account") == args["account"], "Provider account differs from the approved scope")
    require(request.get("available") is True, "The explicitly selected provider is unavailable")
    require("claim" not in operation, "The original provider call is outstanding")
    action = request.get("action")
    if action == "submit":
        require(operation["state"] == "prepared", "Provider operation has already been dispatched")
        require(current and attempt["status"] == "building", "Provider input is stale")
        require("approval" in request, "Submit requires a current owner approval")
        operation["approval"] = approval_for(root, request["approval"], operation["request_sha256"],
                                             state["fixture"], workshop, read_pin)
        if "input" in args:
            load_pins(root, {"provider-input": args["input"]["pin"]})
        if "source" in args:
            load_pins(root, {"provider-source": args["source"]["glb"]})
    elif action == "status":
        require(operation["state"] in UNSETTLED, "Provider status does not require a remote read")
    elif action == "retrieve":
        require(operation["state"] in {"succeeded", "delivered"}, "Provider result has no successful task to retrieve")
    else:
        require(False, "Unknown provider action")
    reserved = {"id": "dispatch-" + uuid4().hex, "action": action}
    operation["claim"] = reserved
    if action == "submit":
        operation["state"] = "submitted"
    call = dispatch(operation, action, state["fixture"])
    if action == "submit":
        call["approval"] = operation["approval"]
    return {"id": reserved["id"], "dispatch": call}


def verify_glb(root, pin, workshop, load_pins):
    load_pins(root, {"provider-glb": pin})
    file = workshop.rooted(root, pin["path"])
    with file.open("rb") as stream:
        header = stream.read(12)
    workshop.require(file.suffix.lower() == ".glb" and len(header) == 12
                     and struct.unpack("<4sII", header) == (b"glTF", 2, file.stat().st_size),
                     "Provider result must be a pinned binary glTF 2.0 file")


def record(root, state, attempt, request, workshop, read_pin, load_pins):
    require = workshop.require
    operation = attempt["provider-operation"]
    result = request.get("result")
    require(isinstance(result, dict) and "outcome" in result
            and set(result) <= {"outcome", "task_id", "asset_id", "observed_credits", "artifacts", "recovery"},
            "Provider result requires normalized data without raw responses or credentials")
    token = request.get("claim")
    claim = operation.get("claim")
    fingerprint = workshop.digest(result)
    if isinstance(token, str) and token in operation["records"]:
        require(operation["records"][token] == fingerprint, "Provider receipt differs from the original result")
        return {"operation": operation}
    require(claim and claim["id"] == token, "Provider result must match the outstanding lease")
    outcome = result["outcome"]
    provider = operation["request"]["provider"]
    task_id = result.get("task_id", operation.get("task_id"))
    for identifier in (task_id, result.get("asset_id")):
        require(identifier is None or (isinstance(identifier, str) and EXTERNAL_ID.fullmatch(identifier)),
                "Invalid provider task or asset ID")
    require("task_id" not in operation or task_id == operation["task_id"],
            "Provider result refers to another task ID")
    if provider == "meshy-cli" and claim["action"] == "status" and not operation.get("task_id") and task_id:
        require("recovery" in result, "Recovered Meshy task requires original dispatch evidence")
        recovered = read_pin(root, result["recovery"], "meshy-recovery")
        require(recovered.get("request_sha256") == operation["request_sha256"]
                and recovered.get("task_id") == task_id
                and recovered.get("origin") == ("fixture" if state["fixture"] else "skill-tree-host")
                and isinstance(recovered.get("receipt_reference"), str)
                and EXTERNAL_ID.fullmatch(recovered["receipt_reference"]),
                "Recovered Meshy task does not match the original dispatch evidence")
        operation["recovery"] = result["recovery"]
    else:
        require("recovery" not in result, "This result does not require a Meshy recovery artifact")
    if claim["action"] == "retrieve":
        require(outcome in {"delivered", "unavailable"}, "Retrieval requires a download result")
        if outcome == "delivered":
            pins = result.get("artifacts")
            require(isinstance(pins, dict) and "glb" in pins and set(pins) <= {"glb", "preview"},
                    "Provider delivery requires the original GLB and optional preview")
            require(result.get("asset_id", operation["asset_id"]) == operation["asset_id"],
                    "Provider download refers to another asset ID")
            if operation["state"] == "delivered":
                require(pins == operation["artifacts"], "Restored provider output must match the recorded artifact pins")
            verify_glb(root, pins["glb"], workshop, load_pins)
            if "preview" in pins:
                load_pins(root, {"provider-preview": pins["preview"]})
            operation.update(artifacts=pins, state="delivered")
    else:
        require("artifacts" not in result and outcome in {"unknown", "pending", "succeeded", "failed"},
                "Provider status requires a task outcome")
        if outcome in {"pending", "succeeded"} or (claim["action"] == "status" and outcome == "failed"):
            require(task_id is not None, "Provider task outcome requires the original task ID")
        if outcome == "succeeded":
            asset = result.get("asset_id") if provider == "tripo-studio-mcp" else task_id
            require(asset is not None, "Successful provider task requires a delivered asset ID")
            operation["asset_id"] = asset
        if outcome != "unknown" or operation["state"] == "submitted":
            operation["state"] = outcome
    if task_id is not None:
        operation["task_id"] = task_id
    if "observed_credits" in result:
        charge = result["observed_credits"]
        require(type(charge) is int and charge >= 0, "Observed provider charge must be an integer")
        require(operation.get("observed_credits", charge) == charge, "Observed provider charge changed")
        operation["observed_credits"] = charge
    operation["records"][token] = fingerprint
    del operation["claim"]
    return {"operation": operation}


def handoff(root, attempt, workshop, load_pins):
    operation = attempt.get("provider-operation")
    workshop.require(operation and operation["state"] == "delivered",
                     "Provider handoff requires the original downloaded result")
    artifacts = operation["artifacts"]
    load_pins(root, artifacts)
    result = {"schema": 1, "operation": operation["request"]["operation"],
              "request_sha256": operation["request_sha256"], "task_id": operation["task_id"],
              "asset_id": operation["asset_id"], **artifacts}
    if result["operation"] == "retexture":
        result["baseline"] = attempt["packet"]["supplied"]["detail"]["blend"]
        load_pins(root, {"baseline": result["baseline"]})
    return result


def assert_can_reset(attempt, require):
    for child in attempt.get("components", {}).values():
        assert_can_reset(child, require)
    operation = attempt.get("provider-operation")
    require(operation is None or ("claim" not in operation and operation["state"] not in UNSETTLED),
            "Reconcile the original provider operation before resetting this stage")


def verify_candidate(root, state, stage, attempt, artifacts, workshop, read_pin, load_pins):
    require = workshop.require
    operation = attempt.get("provider-operation")
    provider = attempt["packet"].get("provider", LOCAL_PROVIDER)
    if "components" in attempt:
        if provider in EXTERNAL_PROVIDERS:
            for name, child in attempt["components"].items():
                result = child.get("provider-operation", {})
                require(result.get("state") == "delivered" and
                        artifacts.get("provider-glb-" + name) == result["artifacts"]["glb"],
                        f"Bind the delivered GLB for {name}")
                verify_glb(root, result["artifacts"]["glb"], workshop, load_pins)
        return
    if (stage == "blockout" and provider in EXTERNAL_PROVIDERS) or operation is not None:
        require(operation and operation["state"] == "delivered", "Provider candidate requires a delivered result")
        require(artifacts.get("provider-glb") == operation["artifacts"]["glb"],
                "Candidate GLB differs from the original provider result")
        if "preview" in operation["artifacts"]:
            require(artifacts.get("provider-preview") == operation["artifacts"]["preview"],
                    "Candidate must retain the original provider preview")
        verify_glb(root, artifacts["provider-glb"], workshop, load_pins)
        receipt = read_pin(root, artifacts.get("provider-import"), "provider-import")
        origins = {"fixture", "blender"} if state["fixture"] else {"blender"}
        require(receipt.get("origin") in origins
                and receipt.get("request_sha256") == operation["request_sha256"]
                and receipt.get("task_id") == operation["task_id"]
                and receipt.get("glb") == artifacts["provider-glb"]
                and receipt.get("blend") == artifacts["blend"]
                and receipt.get("operation") == operation["request"]["operation"]
                and receipt.get("asset_id") == operation["asset_id"],
                "Blender handoff does not bind the provider result and current candidate")
        if stage == "texture":
            require(receipt.get("baseline") == attempt["packet"]["supplied"]["detail"]["blend"],
                    "The provider handoff must bind the accepted detail Blender baseline")
