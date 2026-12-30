#!/usr/bin/env python3
"""Coordinate revision-bound ArtWorkshop stages and scoped review repairs."""
import argparse
from copy import deepcopy
import importlib.util
from pathlib import Path
from math import isfinite
import sys
from uuid import uuid4
import json

source = Path(__file__).resolve()
spec = importlib.util.spec_from_file_location("art_workshop_stages", source.with_name("3d-workshop.py"))
workshop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workshop)
checks_spec = importlib.util.spec_from_file_location("art_workshop_stage_checks", source.with_name("3d-stage-checks.py"))
stage_checks = importlib.util.module_from_spec(checks_spec)
checks_spec.loader.exec_module(stage_checks)
rules_spec = importlib.util.spec_from_file_location("art_workshop_validation_rules",
                                                   source.with_name("3d-validation-rules.py"))
validation_rules = importlib.util.module_from_spec(rules_spec)
rules_spec.loader.exec_module(validation_rules)
providers_spec = importlib.util.spec_from_file_location("art_workshop_model_providers",
                                                       source.with_name("3d-model-providers.py"))
providers = importlib.util.module_from_spec(providers_spec)
providers_spec.loader.exec_module(providers)
require = workshop.require
digest = workshop.digest
def require_id(value):
    return workshop.matches(workshop.ID, value)

# Dependency order also determines the default dispatch order.
DEPENDENCIES = {
    "references": (), "clay": ("references",), "blockout": ("clay",),
    "detail": ("blockout", "clay"), "texture": ("detail", "references"),
    "motion": ("detail", "clay"), "export": ("texture",), "unity": ("export",),
    "delivery": ("unity",),
}
APPROVAL = {"references": "G1", "clay": "G2", "blockout": "G3", "texture": "G4", "unity": "G5"}
ARTIFACTS = {
    "references": "color", "clay": "clay", "blockout": "blend", "detail": "blend",
    "texture": "blend", "motion": "clip", "export": "export", "unity": "scene", "delivery": "delivery",
}
CHECKS = {
    "references": ("consistent-views",), "clay": ("matched-views", "clay-only"),
    "blockout": ("protected-form",), "detail": ("protected-form",),
    "texture": ("surface-only",), "motion": ("continuous-motion",),
    "export": ("round-trip",), "unity": ("playable-scene", "scene-artifacts"),
    "delivery": ("preserved-overrides",),
}
VISUAL = set(DEPENDENCIES) - {"export", "delivery"}
SURFACE_REVIEW = {"blockout", "detail", "motion"}
VIEW_NAMES = ("front", "side", "top")
SYMMETRY_STAGES = {"references", "clay", "blockout", "detail"}
NEUTRAL_POSES = {"humanoid-t", "humanoid-arms-down", "quadruped-square", "species-neutral", "object-neutral"}
COMMANDS = ("model-job", "route-references", "compare-references", "reference-pack", "batch-preview", "renders", "compare", "project", "movement", "objects", "init", "inspect", "next", "begin", "submit", "review", "approve",
            "repair", "reconcile", "revise", "rules", "style", "provider-handoff", *sorted(providers.ACTIONS))


def dependencies(plan, stage):
    return DEPENDENCIES[stage] + (("motion",) if stage == "export" and "motion" in plan else ())


def load_pins(root, pins):
    require(isinstance(pins, dict) and pins, "A nonempty artifact map is required")
    for name, pin in pins.items():
        require(require_id(name) and isinstance(pin, dict) and set(pin) == {"path", "sha256"},
                "Artifact requires a named path and SHA-256 pin")
        path = workshop.rooted(root, pin["path"])
        require(path.is_file() and workshop.matches(workshop.SHA, pin["sha256"]) and
                workshop.file_hash(path) == pin["sha256"], f"Artifact bytes changed: {name}")


def symmetry_scope(root, request, plan, new_run):
    scope = request.get("neutral-symmetry")
    if scope is None:
        require(not new_run or request.get("fixture", False),
                "New live plans require resolved neutral symmetry intent")
        return None
    require(isinstance(scope, dict), "Neutral symmetry intent must be an object")
    kind = scope.get("kind")
    require(kind in {"mirrored", "asymmetric", "not-applicable"},
            "Resolve uncertain neutral symmetry intent with the owner before planning")
    load_pins(root, {"symmetry-basis": scope.get("basis")})
    if kind != "mirrored":
        if kind == "asymmetric":
            require(set(scope) == {"kind", "basis", "scope"} and isinstance(scope["scope"], str)
                    and bool(scope["scope"].strip()), "Asymmetry requires the exact owner scope")
            decision = workshop.read_record(workshop.rooted(root, scope["basis"]["path"]), "asymmetry decision")
            require(decision.get("origin") == "owner" and decision.get("choice") == "asymmetric"
                    and decision.get("scope") == scope["scope"] and isinstance(decision.get("observation"), str)
                    and bool(decision["observation"].strip()), "Asymmetry requires an observed owner instruction")
        else:
            require(set(scope) == {"kind", "basis", "asset_class"} and scope.get("asset_class") in {"location", "effect"},
                    "The not-applicable route is for location or effect layouts without a modeled subject")
        return scope
    require(set(scope) == {"kind", "basis", "scene", "symmetry_frame", "axes", "subjects",
                          "closed_subjects", "pose", "state"},
            "Mirrored intent requires a frame, planes, subject scope and neutral state")
    axes = workshop.text_list(scope["axes"], "symmetry axes")
    subjects = workshop.text_list(scope["subjects"], "symmetry subjects")
    closed = workshop.text_list(scope["closed_subjects"], "closed symmetry subjects")
    require(axes and set(axes) <= {"X", "Y", "Z"} and subjects and set(closed) <= set(subjects)
            and all(isinstance(scope[name], str) and scope[name].strip() for name in ("symmetry_frame", "scene")),
            "Freeze explicit reflection axes, coordinate frame, Blender scene and mesh names")
    require(scope["pose"] in NEUTRAL_POSES and require_id(scope["state"]), "Freeze a named neutral pose")
    states = plan["references"].get("requirements", {}).get("shot-states", {})
    require(set(VIEW_NAMES) <= set(states) and set(states.values()) == {scope["state"]},
            "Mirrored modeling references require front, side and top in the same neutral state")
    if "clay" in plan:
        require(set(plan["clay"]["shots"]) == set(states),
                "Mirrored clay requires the same neutral modeling shots as color")
    return scope


def motion_sources(root, asset, scope, fixture):
    """Rebuild the approved motion input independently of neutral model references."""
    from fractions import Fraction
    requirements = scope["requirements"]
    contracts = requirements.get("motion-contracts")
    source_pin = scope["inputs"].get("motion-sources")
    if fixture and contracts is None and source_pin is None:
        return None
    require(isinstance(contracts, dict) and contracts.keys() == requirements["clips"].keys() and source_pin,
            "Specify a motion contract and pinned sources for every clip")
    records = read_pin(root, source_pin, "motion-sources").get("clips")
    require(isinstance(records, dict) and records.keys() == contracts.keys(), "Match the planned motion clips")
    result = {}
    for clip, contract in contracts.items():
        link = records[clip]
        require(isinstance(link, dict) and isinstance(contract, dict)
                and all(require_id(contract.get(key)) for key in ("subject", "state")),
                "Identify the subject and state for each motion clip")
        if contract.get("route") == "import":
            require(set(contract) == {"route", "subject", "state"}
                    and set(link) == {"source", "take", "provenance", "limitations"}
                    and all(isinstance(link[k], str) and link[k].strip() for k in ("take", "provenance", "limitations")),
                    "Describe the imported take, provenance and evidence limits")
            load_pins(root, {"imported-clip": link["source"]})
            result[clip] = dict(contract, **link, asset=asset, clip=clip)
            continue
        if "travel-m" in contract:
            travel = contract["travel-m"]
            require(isinstance(travel, list) and len(travel) == 2 and
                    all(type(x) in (float, int) and isfinite(x) and abs(x) < 1e9 for x in travel),
                    "Specify constant tracked displacement in ground XZ metres")
        require(set(contract) - {"travel-m"} == {"route", "subject", "state", "views", "limbs"}
                and contract["route"] == "animate"
                and set(link) == {"job", "manifest", "approval"} | (set() if fixture else {"host"}),
                "Use the reviewed Animate phase manifest or identify an imported clip")
        job = read_pin(root, link["job"], "phase-job")
        manifest = read_pin(root, link["manifest"], "phase-manifest")
        approval = read_pin(root, link["approval"], "phase-approval")
        require(approval.get("kind") == "motion-approval" and approval.get("answer") == "accept"
                and approval.get("origin") == ("fixture" if fixture else "owner")
                and approval.get("manifest") == link["manifest"]
                and (fixture or isinstance(approval.get("quote"), str) and approval["quote"].strip()),
                "Obtain the owner decision for the exact phase manifest")
        if not fixture:
            host = read_pin(root, link["host"], "phase-host")
            require(require_id(approval.get("reference")) and host == dict(
                schema=1, origin="skill-tree-host", approval=link["approval"], asset=asset, clip=clip,
                manifest=link["manifest"], reference=approval["reference"]),
                "Verify the independent host receipt for the approved motion revision")
        require(job.get("action") == "phases" and job.get("step") == "manifest",
                "Only reopen reviewed phases during motion planning")
        for name in ("2d-workflow", "2d-animation", "2d-brief", "2d-provider"):
            require(source.with_name(name + ".py").is_file(), f"Restore {name}.py in the installed 3D operation")
        workflow = reference_resource("2d-workflow")
        with workflow.image_operation():
            current = workflow.load_resource("2d-animation").produce(
                root.resolve(), job, workflow.route, workflow.load_resource, workflow.sources)
        require(digest(current) == digest(manifest), "Phase schedule or review changed")
        views = contract["views"]
        require(current["asset"] == asset and current["clip"] == clip and isinstance(views, list)
                and all(require_id(v) for v in views) and len(views) == len(set(views))
                and current["views"].keys() == set(views)
                and all(current[k] == contract[k] for k in ("subject", "state", "limbs")),
                "Match the planned character, state, anatomical bindings, clip and cameras")
        if "temporal-review" in requirements:
            span = requirements["temporal-review"]["ranges"][clip]
            require(Fraction(current["duration"]) * Fraction(str(span["fps"])) == span["end"] - span["start"]
                    and current["loop"] == span["loop"], "Match the clip clock and loop to the phases")
        result[clip] = current
    return result


def plan_for(root, request, *, new_run=True):
    goal = request.get("goal", "delivery")
    require(goal in DEPENDENCIES, "Unknown goal stage")
    motion = request.get("motion", goal == "motion")
    require(type(motion) is bool and (goal != "motion" or motion), "Invalid motion route")
    routes = dict(DEPENDENCIES)
    if motion:
        routes["export"] += ("motion",)
    selected = set()

    def include(stage):
        if stage not in selected:
            selected.add(stage)
            for predecessor in routes[stage]:
                include(predecessor)

    include(goal)
    plan = request["stages"]
    require(isinstance(plan, dict) and set(plan) == selected, "Plan must cover the exact dependency closure")
    for stage, row in plan.items():
        require(isinstance(row, dict) and {"inputs", "allowed", "protected", "shots"} <= set(row)
                and not set(row) - {"inputs", "allowed", "protected", "shots", "requirements"},
                f"Invalid stage scope: {stage}")
        inputs = row["inputs"]
        require(isinstance(inputs, dict), "Inputs require a named artifact map")
        if inputs:
            load_pins(root, inputs)
        for key in ("allowed", "protected", "shots"):
            require(isinstance(row[key], list), f"Invalid stage field: {key}")
            workshop.text_list(row[key], key)
        require(row["allowed"] and not set(row["allowed"]) & set(row["protected"]),
                f"Allowed and protected changes overlap or describe no writable scope: {stage}")
        require(all(require_id(shot) for shot in row["shots"]) and (stage not in VISUAL or row["shots"])
                and not set(row["shots"]) & {*ARTIFACTS.values(), "review-input"},
                f"Visual stage requires distinct named shots: {stage}")
        requirements = row.get("requirements", {})
        require(isinstance(requirements, dict), "Stage requirements must be an object")
        permitted = {"references": {"shot-states", "motion-phases", "garments"}, "motion": {"clips", "motion-contracts", "temporal-review", "bone-segments", "bone-length-exceptions"},
                     "unity": {"controls", "unity-motion-review", "garment-target"},
                     "blockout": {"protected-values", "inventory"}, "detail": {"protected-values"}}.get(stage, set())
        if stage in SURFACE_REVIEW:
            permitted.add("diagnostic-shots")
            if (new_run and not request.get("fixture", False)) or "diagnostic-shots" in requirements:
                diagnostic = workshop.text_list(requirements.get("diagnostic-shots"), "diagnostic shots")
                require(len(diagnostic) >= 2 and set(diagnostic) < set(row["shots"]),
                        "Surface review needs at least two additional diagnostic shots and a presentation shot")
        require(set(requirements) <= permitted, f"Unknown requirement for {stage}")
        if stage in {"references", "clay", "blockout", "detail", "texture"} and request.get("orthographic"):
            require(set(VIEW_NAMES) <= set(row["shots"]), "Primary orthographic coverage is missing")
        if stage == "blockout":
            kind = requirements.get("inventory")
            require(kind in (None, "character", "location"), "Select a character or location inventory")
            require(not (new_run and not request.get("fixture", False) and
                         request.get("asset-family") in ("humanoid", "quadruped")) or kind == "character",
                    "Plan the live character inventory before blockout")
        if stage == "references":
            states = requirements.get("shot-states", {})
            require(isinstance(states, dict) and set(states) == set(row["shots"])
                    and all(require_id(value) for value in states.values()), "Freeze a state for every reference shot")
            if "motion-phases" in requirements or (motion and len(set(states.values())) > 1):
                require(stage_checks.phase_plan_valid(requirements.get("motion-phases"), states),
                        "Freeze anatomical bindings and contact schedules for each motion phase")
                require("clay" not in plan or set(plan["clay"]["shots"]) == set(states),
                        "Match every motion phase in color and clay")
            if request.get("orthographic"):
                require(len({states[shot] for shot in VIEW_NAMES}) == 1,
                        "The primary orthographic set requires a single neutral state")
        if stage in {"blockout", "detail"}:
            constraints = requirements.get("protected-values", {})
            require(isinstance(constraints, dict) and set(constraints) == set(row["protected"]),
                    "Freeze the baseline for every protected feature")
            for rule in constraints.values():
                require(isinstance(rule, dict) and (set(rule) == {"value"}
                        or set(rule) == {"value", "tolerance", "unit"}), "Invalid protected feature baseline")
        if stage == "motion":
            clips = requirements.get("clips")
            require(isinstance(clips, dict) and clips, "Freeze the required motion clips")
            for name, limits in clips.items():
                require(isinstance(name, str) and name and isinstance(limits, dict)
                        and set(limits) == {"minimum-samples", "max-slip-m"}
                        and type(limits["minimum-samples"]) is int and limits["minimum-samples"] > 1
                        and type(limits["max-slip-m"]) in {int, float} and isfinite(limits["max-slip-m"])
                        and limits["max-slip-m"] >= 0, "Motion clip requires checked coverage and slip limits")
            temporal = requirements.get("temporal-review")
            if (new_run and not request.get("fixture", False)) or "temporal-review" in requirements:
                require(stage_checks.temporal_scope_valid(temporal, clips, row["shots"]),
                        "Motion requires a frozen full clip range and left, right, underside and oblique playback")
            if new_run or "motion-contracts" in requirements or "motion-sources" in inputs:
                motion_sources(root, request["asset"], row, request.get("fixture", False))
        if stage == "unity":
            controls = requirements.get("controls", [])
            require(isinstance(controls, list), "Unity controls require a list")
            workshop.text_list(controls, "Unity controls")
            require(not motion or controls, "Animated Unity review needs required controls")
            scope = requirements.get("unity-motion-review")
            require(not (motion and new_run and not request.get("fixture", False)) or scope is not None,
                    "Animated Unity review requires frozen movement scenarios")
            if scope is not None:
                clips = plan.get("motion", {}).get("requirements", {}).get("clips", {})
                require(stage_checks.unity_motion_scope(scope, clips, row["shots"])
                        and all(require_id(name) for name in scope["cases"]),
                        "Unity motion requires clips, scenario ranges, diagnostic views, regions and contact policy")
    reference = plan["references"]["requirements"]
    unity = plan.get("unity", {}).get("requirements", {})
    if "garments" in reference:
        stage_checks.garment_plan(reference["garments"], workshop)
        if "blockout" in plan:
            require(plan["blockout"].get("requirements", {}).get("inventory") == "character",
                    "Model the reviewed garment inventory")
    if "garment-target" in unity:
        require("garments" in reference, "Declare garment zones at reference review")
        stage_checks.garment_target(unity["garment-target"], require)
    scope = symmetry_scope(root, request, plan, new_run)
    if scope is not None:
        plan = deepcopy(plan)
        for stage in SYMMETRY_STAGES & set(plan):
            plan[stage].setdefault("requirements", {})["neutral-symmetry"] = deepcopy(scope)
    return {stage: plan[stage] for stage in DEPENDENCIES if stage in selected}


def stage_rules(root, state, stage, overrides=None):
    context = state.get("rule-context")
    if context is None:
        return None
    if overrides is None:
        overrides = validation_rules.read_configuration(root, workshop, DEPENDENCIES)
    snapshot = validation_rules.effective(stage, context, overrides, workshop)
    requirements = state["plan"][stage].get("requirements", {})
    if validation_rules.LENGTH_RULE in snapshot["rules"]:
        require("temporal-review" in requirements, "Protected motion requires exact clip sample ranges")
        pairs = validation_rules.motion_exceptions(root, requirements, state["asset"], workshop, load_pins)
        snapshot.pop("revision")
        snapshot["motion-exceptions"] = [list(pair) for pair in pairs]
        snapshot["motion-requirements"] = digest(requirements)
        snapshot["revision"] = digest(snapshot)
    else:
        require(not {"bone-segments", "bone-length-exceptions"}.intersection(requirements),
                "Bone measurements and exceptions require an applicable biological motion rule")
    return snapshot


def stage_status(root, state, stage):
    slot = state["stages"].get(stage, {})
    current = slot.get("current")
    if current is None:
        return "pending"
    try:
        if current["packet"].get("validation-rules") != stage_rules(root, state, stage):
            return "stale"
        if stage == "delivery" and current["status"] == "accepted":
            baseline = current["packet"]["inputs"].get("receiver-baseline")
            if not baseline or current.get("observation_pins", {}).get("receiver-baseline") != baseline:
                return "stale"
        if stage == "export" and current["status"] == "accepted":
            if not {"round-trip", "source", "settings", "control"} <= current.get("observation_pins", {}).keys():
                return "stale"
        if stage == "unity":
            review = current["packet"].get("requirements", {}).get("unity-motion-review")
            if review and current["status"] == "accepted" and not state["fixture"]:
                pins = current.get("proof", {})
                owner = current.get("owner", {})
                if (not {"motion-input", "motion-host", "trusted-host", "review-input"} <= pins.keys()
                        or not owner.get("motion") or owner.get("evidence") != digest(pins)):
                    return "stale"
            if review and not stage_checks.unity_motion_scope(review, {}, current["packet"]["shots"]):
                return "stale"
        if stage == "motion" and ("motion-evidence" in current["packet"]
                                  or "motion-contracts" in state["plan"][stage]["requirements"]):
            if current["packet"].get("motion-evidence") != motion_sources(
                    root, state["asset"], state["plan"][stage], state["fixture"]):
                return "stale"
        check_components(root, current)
        verify_reference_jobs(root, slot, current["packet"], current.get("candidate", {}).get("artifacts"))
        sealed_inputs = current["packet"]["inputs"]
        if sealed_inputs:
            load_pins(root, sealed_inputs)
        scope = current["packet"].get("requirements", {}).get("neutral-symmetry")
        if scope is not None:
            load_pins(root, {"symmetry-basis": scope["basis"]})
        for dep, seal in current["packet"]["predecessors"].items():
            if stage_status(root, state, dep) != "accepted" or state["stages"][dep]["current"]["seal"] != seal:
                return "stale"
        candidate = current.get("candidate")
        if candidate:
            load_pins(root, candidate["artifacts"])
            load_pins(root, {"technical": candidate["technical"]})
            if current.get("observation_pins"):
                load_pins(root, current["observation_pins"])
        if (stage == "motion" and candidate and current["status"] in {"review", "accepted"}
                and any(v.get("kind") == "motion-phases" for v in current["packet"].get("motion-evidence", {}).values())
                and "phase-takes" not in current.get("observation_pins", {})):
            return "stale"
        if current.get("review"):
            load_pins(root, {"review": current["review"]})
        if current.get("proof"):
            load_pins(root, current["proof"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "stale"
    return current["status"]


def geometry_plan_hold(stage, scope, policy):
    rule = policy["rules"].get("protected-form") if policy else None
    if rule and rule["enabled"] and rule["severity"] == "required":
        minimum = rule["parameters"]["minimum-features"]
        if len(scope["protected"]) < minimum:
            return f"{stage} requires at least {minimum} planned protected geometry features"
    return None


def motion_handoff_hold(state, stage):
    if state["fixture"]:
        return None
    plan = state["plan"]
    if stage == "motion":
        if "rule-context" not in state:
            return "Replan unfinished live motion with an asset family and current protection rules"
        if "rigs" not in plan[stage].get("requirements", {}).get("temporal-review", {}):
            return "Replan unfinished live motion with frozen temporal review coverage"
        if "motion-contracts" not in plan[stage]["requirements"]:
            return "Replan unfinished live motion with clip sources and decisions"
    if stage not in {"export", "unity", "delivery"}:
        return None
    motion = state["stages"].get("motion", {}).get("current")
    if motion is not None:
        rule_context = state.get("rule-context")
        pins = motion.get("observation_pins", {})
        if not (rule_context and "validation-rules" in motion.get("packet", {})
                and "temporal-motion-capture" in pins
                and "rigs" in motion["packet"].get("requirements", {}).get("temporal-review", {})):
            return "Requalify legacy live motion with current rules and temporal playback before downstream execution"
        if "motion-evidence" not in motion["packet"]:
            return "Requalify live motion with approved phases or explicit import provenance"
        if rule_context["asset-family"] in validation_rules.BIOLOGICAL:
            result = motion.get("rule-results", {}).get(validation_rules.LENGTH_RULE, {})
            if result.get("result") != "pass" or not {"bone-bind-lengths", "bone-lengths"} <= pins.keys():
                return "Requalify biological motion with protected length evidence before downstream execution"
    if stage in {"unity", "delivery"} and "motion" in plan:
        if "rigs" not in plan.get("unity", {}).get("requirements", {}).get("unity-motion-review", {}):
            return "Replan unfinished animated Unity review with frozen motion scenarios"
    return None


def frontier(root, state):
    pending = []
    for stage in DEPENDENCIES:
        if stage not in state["plan"]:
            continue
        status = stage_status(root, state, stage)
        if status == "accepted":
            continue
        if all(stage_status(root, state, dep) == "accepted" for dep in dependencies(state["plan"], stage)):
            step = {"stage": stage, "status": status}
            provider = state.get("provider", providers.LOCAL_PROVIDER)
            if stage == "blockout" and provider in providers.EXTERNAL_PROVIDERS:
                step["provider"] = provider
            current = state["stages"].get(stage, {}).get("current", {})
            if "components" in current:
                step["components"] = {name: {"id": child["id"], "state": child.get(
                    "provider-operation", {}).get("state", child["status"])}
                    for name, child in current["components"].items()}
            if operation := current.get("provider-operation"):
                step["provider_state"] = operation["state"]
                if current.get("return-to"):
                    step["return-to"] = current["return-to"]
                if operation.get("claim"):
                    step["outstanding_provider_call"] = operation["claim"]["id"]
                if operation.get("task_id"):
                    step["provider_task"] = operation["task_id"]
            if status in {"pending", "building", "review", "owner-review"}:
                reason = motion_handoff_hold(state, stage)
                if reason is None and status == "pending" and stage in {"blockout", "detail"}:
                    try:
                        reason = geometry_plan_hold(stage, state["plan"][stage], stage_rules(root, state, stage))
                    except (OSError, ValueError) as error:
                        reason = str(error)
                if reason:
                    step.update(status="blocked", reason=reason)
            pending.append(step)
    return pending


def workflow_artifacts(attempt):
    return digest({name: pin for name, pin in attempt["candidate"]["artifacts"].items()
                   if name != "review-input"})


def owner_proof(root, state, stage, attempt, request):
    if state["fixture"]:
        proof = request["decision"]
        require(proof == {"origin": "fixture", "candidate": attempt["candidate_digest"], "answer": "accept"},
                "Fixture approval must match this candidate")
        return proof, {}
    primary = attempt["candidate"]["artifacts"]["review-input"]
    proof, evidence = owner_stage_proof(root, state, stage, attempt, APPROVAL[stage],
                                        primary, request["trusted_host"])
    pins = {"review-input": primary, "trusted-host": request["trusted_host"], **evidence}
    if stage == "unity" and attempt["packet"]["requirements"].get("unity-motion-review"):
        document = request.get("motion_review_input")
        host = request.get("motion_trusted_host")
        require(document and host, "Animated Unity acceptance requires the G6 packet and trusted host")
        motion, evidence = owner_stage_proof(root, state, stage, attempt, "G6", document, host)
        pins.update({"motion-input": document, "motion-host": host, **evidence})
        proof = dict(proof, motion=motion, evidence=digest(pins))
    return proof, pins


def motion_intervals(scope, checks, primary):
    requested = {(case["sequence"][0], scope["ranges"][key]["start"], scope["ranges"][key]["end"])
                 for key, case in scope["cases"].items() if case["kind"] == "clip"}
    approved = {(row["id"], row["start"], row["end"]) for check in checks
                if check["kind"] == "motion" and check["required"] and check["producer"] == "unity"
                and check["environment_id"] == primary and check["motion"]["coverage"] == "full"
                for row in check["motion"]["clips"]}
    return bool(requested) and requested == approved


def owner_stage_proof(root, state, stage, attempt, gate, review_input, host):
    package_review = source.parent / "3d-review" / "review.py"
    review_script = package_review if package_review.is_file() else (
        source.parents[2] / "examples/3d/workshop/review/review.py")
    sys.path.insert(0, str(review_script.parent))
    try:
        review_spec = importlib.util.spec_from_file_location("art_workshop_stage_review", review_script)
        review = importlib.util.module_from_spec(review_spec)
        review_spec.loader.exec_module(review)
    finally:
        sys.path.remove(str(review_script.parent))
    pins = {"review-input": review_input, "trusted-host": host}
    load_pins(root, pins)
    doc = workshop.read_record(workshop.rooted(root, review_input["path"]), "review input")
    candidate = doc["candidate"]
    require(doc["operation"] == "owner-decision" and candidate["asset_id"] == state["asset"]
            and candidate["revision"] == attempt["candidate"]["revision"]
            and candidate["stage"] == gate and candidate["target"] == state["target"],
            "Approval refers to a different stage candidate")
    require(candidate["components"].get("workflow-artifacts") == workflow_artifacts(attempt)
            and "workflow-artifacts" in candidate["stage_inputs"][candidate["stage"]],
            "Owner packet does not bind the exact stage artifacts")
    if gate == "G6":
        cases = attempt["packet"]["requirements"]["unity-motion-review"]["cases"]
        required_clips = {row["sequence"][0] for row in cases.values() if row["kind"] == "clip"}
        require(motion_intervals(attempt["packet"]["requirements"]["unity-motion-review"],
                                 doc["checks"], review.assignment(candidate)[1]),
                "Motion approval must match each full receiver interval")
        require(required_clips and required_clips == set(candidate.get("required_clips", ())),
                "Motion approval must cover every receiver clip")
    context = review.trusted_context(root, host["path"], host["sha256"], False, review_input["path"])
    required = {"clay": ("references",), "blockout": ("clay",), "texture": ("clay", "blockout"),
                "unity": ("clay", "blockout", "texture")}.get(stage, ())
    scope = review.require_scope(candidate)
    fingerprints = review.stage_fingerprints(candidate, scope, review.input_fingerprints(candidate))
    for predecessor in required:
        require(stage_status(root, state, predecessor) == "accepted", "An approved predecessor is stale")
        accepted = state["stages"][predecessor]["current"]
        previous = accepted["owner"]
        rows = [row for row in context.get("previous", []) if row.get("stage") == APPROVAL[predecessor]
                and row.get("status") == "accepted" and row.get("asset_id") == state["asset"]
                and row.get("scope_digest") == scope]
        matches = [row for row in rows if all(row.get(key) == previous[key]
                                             for key in ("packet_digest", "stage_fingerprint"))]
        require(len(matches) == 1, "Host history does not match the accepted graph predecessor")
        artifacts = workflow_artifacts(accepted)
        require(matches[0].get("workflow_artifacts", artifacts) == artifacts,
                "Host history differs from the accepted stage artifacts")
        matches[0]["workflow_artifacts"] = artifacts
        require(review.accepted_stage(context, candidate, scope, APPROVAL[predecessor], fingerprints)
                is matches[0], "Approved predecessor inputs changed or history is ambiguous")
    proof = review.transition(root, doc, context, False)
    require(proof["status"] == "owner-decision-verified", proof.get("reason", "Owner approval remains open"))
    evidence = {}
    if stage == "unity":
        for i, row in enumerate([doc["agent_review"], *doc["evidence"]]):
            for field in ("artifact", "receipt", "binding", "request"):
                if field + "_path" in row:
                    evidence[f"{gate.lower()}-{field}-{i}"] = {"path": row[field + "_path"],
                                                        "sha256": row[field + "_sha256"]}
        if "presentation" in context:
            preview = context["presentation"].get("preview")
            if preview:
                evidence[gate.lower() + "-preview"] = {key: preview[key] for key in ("path", "sha256")}
        if evidence:
            load_pins(root, evidence)
    return proof, evidence


def read_pin(root, pin, name):
    load_pins(root, {name: pin})
    return workshop.read_record(workshop.rooted(root, pin["path"]), name)


def observed_style_direction(root, request, fixture, scope):
    pin = request["directive"]
    record = read_pin(root, pin, "style-directive")
    direction = {"evidence": pin, "record": record}
    if not fixture:
        host = request.get("trusted-host")
        require(host is not None, "Live style needs separate host evidence for the exact owner directive")
        proof = read_pin(root, host, "style-host-evidence")
        require(not workshop.rooted(root, host["path"]).samefile(workshop.rooted(root, pin["path"]))
                and proof == {"schema": 1, "origin": "skill-tree-host", "directive": pin, "project": scope,
                              "receipt_reference": record.get("reference")},
                "Live style needs separate host evidence for the exact owner directive")
        direction["trusted-host"] = host
    return direction


def project_style(root, request):
    require(set(request) <= {"schema", "target", "fixture", "directive", "trusted-host"}
            and type(request.get("fixture", False)) is bool, "Style requires a target and optional owner directive")
    target, fixture = request.get("target"), request.get("fixture", False)
    if "directive" not in request:
        require("trusted-host" not in request, "Host evidence requires the exact style directive")
        scope = workshop.style_scope(root, target, fixture)
        return workshop.style_history(root, scope)[1][-1]
    with workshop.writer(root):
        scope = workshop.style_scope(root, target, fixture)
        return workshop.write_style(root, scope, observed_style_direction(root, request, fixture, scope))


def reference_style_intent(request):
    require(isinstance(request, dict) and set(request) <= {"mode", "scene", "directive", "trusted-host"},
            "Reference style requires a mode and optional local direction")
    intent = {"mode": "stylized", **request}
    require(intent["mode"] in {"stylized", "realistic"}, "Unknown reference style mode")
    if "scene" in intent:
        require(require_id(intent["scene"]), "Reference scene needs a stable ID")
    require(intent["mode"] != "realistic" or "directive" not in intent,
            "A realistic study omits stylization overrides")
    require("trusted-host" not in intent or "directive" in intent, "Host evidence requires the exact style directive")
    return intent


def freeze_reference_style(root, state, intent, previous=None):
    snapshot = {"scope": None, "mode": intent["mode"], "effective": {}, "project-revision": None}
    if intent["mode"] == "stylized":
        scope = workshop.style_scope(root, state["target"], state["fixture"])
        current = workshop.style_history(root, scope)[1][-1]
        snapshot.update(scope=scope, effective=current["effective"], **{"project-revision": current["revision"]})
        if "directive" in intent:
            direction = previous.get("local-direction") if previous else None
            if direction is not None:
                require(previous["scope"] == scope, "Project scope changed; renew or remove the local style directive")
            else:
                direction = observed_style_direction(root, intent, state["fixture"], scope)
                record = direction["record"]
                allowed = [{"kind": "asset", "id": state["asset"]}]
                if "scene" in intent:
                    allowed.append({"kind": "scene", "id": intent["scene"]})
                require(record.get("scope") in allowed, "Local style directive names a different asset or scene")
                workshop.style_direction(record, record["scope"])
            snapshot["local-direction"] = direction
            snapshot["effective"] = workshop.apply_style(snapshot["effective"], direction["record"])
    return {**snapshot, "digest": digest(snapshot)}


def phase_takes(root, attempt, artifacts, observations, fixture):
    packet = attempt["packet"]
    schedules = {k: v for k, v in packet["motion-evidence"].items() if v.get("kind") == "motion-phases"}
    pin = observations.get("phase-takes")
    record = read_pin(root, pin, "phase-takes")
    require(record.get("kind") == "phase-takes" and record.get("attempt") == attempt["id"]
            and record.get("clip") == artifacts["clip"] and isinstance(record.get("clips"), dict)
            and record["clips"].keys() == schedules.keys()
            and record.get("origin") == ("fixture" if fixture else "blender"),
            "Bind both phase takes to the current motion candidate")
    requires = packet["requirements"]
    compare = reference_resource("2d-playback").compare_phase_takes
    for name, schedule in schedules.items():
        evidence = record["clips"][name]
        require(isinstance(evidence, dict) and isinstance(evidence.get("takes"), dict),
                "Provide the recorded native takes for each phase schedule")
        takes = evidence["takes"]
        for stage, key in (("authored", "blend"), ("baked", "baked-blend")):
            source = artifacts.get(key)
            if (not source or not source["path"].lower().endswith(".blend")
                    or not isinstance(takes.get(stage), dict) or takes[stage].get("source") != source
                    or stage == "baked" and source["sha256"] == artifacts["blend"]["sha256"]):
                return dict(clip=name, stage=stage, view="all", interval=["0", "0"], reason="missing-take")
        span = requires.get("temporal-review", {}).get("ranges", {}).get(name)
        travel = requires["motion-contracts"][name].get("travel-m")
        finding = compare(schedule, evidence, requires["clips"][name]["max-slip-m"], span, digest, travel)
        if finding:
            return finding
    return None


def review_garments(root, packet, artifacts, observations, *, verify_media=True):
    pin = observations.get("garment-assessment")
    report = read_pin(root, pin, "garment-assessment")
    study = report["study"]
    require(report["scene"] == artifacts["scene"] and report["export"] == packet["supplied"]["export"]["export"]
            and study["garments"] == packet["garments"], "Restore the planned garments, scene and export")
    outcome = stage_checks.cloth_study(root, study, None, workshop, verify_media=verify_media)
    target = packet["requirements"].get("garment-target", {})
    for trial in study["trials"].values():
        require(trial["inputs"]["export"] == report["export"]
                and (not packet.get("garment-motion") or packet["garment-motion"] == trial["inputs"]["motion"])
                and trial["inputs"]["scene"] == artifacts["scene"] and trial.get("target", {}) == target,
                "Match the reviewed scene and planned garment target")
    scene = read_pin(root, observations.get("scene-receipt"), "scene-receipt")
    require(scene["scene"] == report["scene"] and scene["export"] == report["export"]
            and scene.get("garments") == report["installed"], "Reopen the installed garment modes")
    require(report["installed"] == {k: v["choice"] for k, v in outcome["pieces"].items()},
            "Restore the per-piece garment choices before Unity review")
    return outcome["pieces"], {"garment-assessment": pin, **outcome["evidence"]}


def submit(root, state, stage, attempt, request):
    candidate = request["candidate"]
    require(isinstance(candidate, dict) and set(candidate) == {"revision", "artifacts", "technical"},
            "Candidate requires a revision, artifacts and technical report")
    require(workshop.matches(workshop.REVISION, candidate["revision"]), "Invalid candidate revision")
    artifacts = candidate["artifacts"]
    load_pins(root, artifacts)
    if stage in {"motion", "unity"}:
        failed_media = {item for prior in state["stages"][stage]["history"]
                        for item in prior.get("failed_playback", [])}
        require(not failed_media.intersection(pin["sha256"] for pin in artifacts.values()),
                "Previously rejected playback must be recaptured after repair")
    require(ARTIFACTS[stage] in artifacts, "The stage output artifact is missing")
    verify_reference_jobs(root, state["stages"][stage], attempt["packet"], artifacts)
    providers.verify_candidate(root, state, stage, attempt, artifacts, workshop, read_pin, load_pins)
    require(state["fixture"] or stage not in APPROVAL or "review-input" in artifacts,
            "Live owner gate requires the ArtWorkshop review input")
    packet = attempt["packet"]
    require(stage not in VISUAL or set(packet["shots"]) <= set(artifacts),
            "The candidate is missing planned visual artifacts")
    diagnostic = set(packet.get("requirements", {}).get("diagnostic-shots", ()))
    if diagnostic:
        diagnostic_digests = {artifacts[shot]["sha256"] for shot in diagnostic}
        presentation_digests = {artifacts[shot]["sha256"] for shot in set(packet["shots"]) - diagnostic}
        require(len(diagnostic_digests) == len(diagnostic) and not diagnostic_digests & presentation_digests,
                "Diagnostic shots require distinct captured evidence")
    check = read_pin(root, candidate["technical"], "technical")
    require(check.get("attempt") == attempt["id"] and check.get("stage") == stage
            and check.get("artifacts") == digest(artifacts), "Technical report refers to another candidate")
    results = check.get("checks", {})
    policy = packet.get("validation-rules")
    managed = policy["rules"] if policy else {}
    require(isinstance(results, dict) and set(CHECKS[stage]) - managed.keys() <= results.keys()
            and all(type(value) is bool for value in results.values()), "The stage checks are incomplete")
    results = {name: ok for name, ok in results.items() if name not in managed}
    analysis = review_checks(root, stage, attempt, candidate, check, verify_media=not state["fixture"])
    pin_keys = {"texture": ("baseline-lock", "candidate-lock"), "unity": ("scene-receipt",)}.get(stage, ())
    pin_keys += tuple(key for key in ("neutral-reference-symmetry", "neutral-geometry-symmetry",
                                      "temporal-motion-capture", "unity-motion-capture")
                      if key in analysis)
    observation_pins = {key: check["observations"][key] for key in pin_keys if key in check.get("observations", {})}
    if stage == "motion" and any(v.get("kind") == "motion-phases"
                                 for v in packet.get("motion-evidence", {}).values()):
        fault = phase_takes(root, attempt, artifacts, check["observations"], state["fixture"])
        analysis["phase-takes"] = fault is None
        if fault:
            attempt["phase-finding"] = fault
        else:
            observation_pins["phase-takes"] = check["observations"]["phase-takes"]
    if "components" in attempt:
        observation_pins.update(stage_checks.verify_assembly(root, attempt, artifacts, check.get("observations", {}),
                                                           workshop, read_pin, load_pins, state["fixture"]))
    if stage == "unity" and "garments" in packet:
        choices, pins = review_garments(root, packet, artifacts, check.get("observations", {}),
                                        verify_media=not state["fixture"])
        attempt["garment-choices"] = choices
        observation_pins.update(pins)
    if stage == "delivery" and analysis["preserved-overrides"]:
        observation_pins["receiver-baseline"] = packet["inputs"]["receiver-baseline"]
    if stage == "export" and analysis["round-trip"]:
        pin = check["observations"]["round-trip"]
        receipt = read_pin(root, pin, "round-trip")
        observation_pins["round-trip"] = pin
        observation_pins.update({key: receipt[key] for key in ("source", "control", "settings")})
    if all(analysis.values()) and observation_pins:
        load_pins(root, observation_pins)
        attempt["observation_pins"] = observation_pins
    failed = {name for outcome in (results, analysis) for name, ok in outcome.items() if not ok}
    if policy:
        outcomes, pins = stage_checks.evaluate_managed(root, packet, candidate, check, workshop)
        attempt["rule-results"] = outcomes
        if pins:
            attempt.setdefault("observation_pins", {}).update(pins)
        failed.update(name for name, row in outcomes.items()
                      if row["severity"] == "required" and row["result"] == "fail")
    attempt["candidate"] = candidate
    attempt["candidate_digest"] = digest(candidate)
    previous = [
        item["candidate"]["revision"] for item in state["stages"][stage]["history"] if "candidate" in item
    ]
    require(candidate["revision"] not in previous, "Use a new candidate revision after a rejected attempt")
    if failed:
        findings(attempt, ["technical-" + name for name in failed])
        if stage == "texture" and attempt.get("provider-operation") and "surface-only" in failed:
            attempt["return-to"] = "detail"
        attempt["motion_findings"] = sorted(name for name in attempt["failures"]
                                             if name.startswith(("technical-unity-contact-", "technical-unity-hold-",
                                                                 "technical-unity-equipment-")))
    elif stage in VISUAL:
        attempt["status"] = "review"
    elif stage in APPROVAL:
        attempt["status"] = "owner-review"
    else:
        accept(attempt)


def review_checks(root, stage, attempt, candidate, check, *, verify_media):
    return stage_checks.evaluate(root, stage, attempt["packet"], candidate, check, workshop, verify_media=verify_media)


def findings(attempt, failures):
    attempt["failures"] = sorted(failures)
    attempt["status"] = "repair"


def accept(attempt):
    attempt["seal"] = digest({"packet": attempt["packet"], "candidate": attempt["candidate"],
                              "review": attempt.get("review"), "owner": attempt.get("owner")})
    attempt["status"] = "accepted"


def route_unity_motion_repair(root, state, attempt, resolution):
    """Reopen the earliest source with a reproduced defect and preserve dependent attempts."""
    diagnosis = read_pin(root, resolution["evidence"], "unity-motion-diagnosis")
    require(diagnosis.get("kind") == "unity-motion-diagnosis" and diagnosis.get("attempt") == attempt["id"]
            and diagnosis.get("candidate") == attempt["candidate_digest"]
            and diagnosis.get("findings") == attempt["motion_findings"], "Diagnosis must match the current failures")
    blender = diagnosis.get("blender-stage")
    require(blender in {"detail", "motion"} and blender in state["plan"], "Choose the evaluated Blender source stage")
    records = {"unity": attempt["candidate"]["artifacts"]["scene"]}
    for stage, key in ((blender, "blender"), ("references", "references")):
        require(stage_status(root, state, stage) == "accepted", "Repair source is stale or unavailable")
        records[key] = state["stages"][stage]["current"]["candidate"]["artifacts"][ARTIFACTS[stage]]
    for source, pin in records.items():
        row = diagnosis.get(source)
        require(isinstance(row, dict) and row.get("artifact") == pin
                and row.get("result") in {"pass", "fail"} and (source != "unity" or row["result"] == "fail")
                and isinstance(row.get("observation"), str) and row["observation"].strip(),
                "Compare the exact references, evaluated Blender source and Unity candidate")
        load_pins(root, {"diagnostic-comparison": row.get("comparison")})
    earliest = ("references" if diagnosis["references"]["result"] == "fail" else
                blender if diagnosis["blender"]["result"] == "fail" else "unity")
    resolution["return-to"] = earliest
    if earliest != "unity":
        slot = state["stages"][earliest]
        previous = slot.pop("current")
        previous["resolution"] = {**resolution, "reported-by": "unity", "unity-attempt": attempt["id"]}
        previous["failures"] = attempt["motion_findings"]
        slot["history"].append(previous)
    return earliest


def prior_reference(root, previous):
    require(previous["status"] == "accepted" and "owner" in previous, "Reopen the approved reference first")
    require(previous["seal"] == digest({"packet": previous["packet"], "candidate": previous["candidate"],
                                        "review": previous["review"], "owner": previous["owner"]}),
            "Recheck the prior reference seal")
    load_pins(root, previous["candidate"]["artifacts"])
    load_pins(root, {"review": previous["review"], "technical": previous["candidate"]["technical"]})
    if previous.get("proof"):
        load_pins(root, previous["proof"])


def reference_jobs(root, state, slot, packet):
    stage = packet["stage"]
    style = state.get("reference-style", {"mode": "stylized"})
    plan = state["plan"]["references"]["requirements"]
    states = plan["shot-states"]
    pin = packet["inputs"].get("reference-request")
    options = read_pin(root, pin, "reference-request") if pin else {"views": {}}
    views = options.get("views")
    require(set(options) <= {"schema", "target_use", "views"} and isinstance(views, dict)
            and views.keys() <= set(packet["shots"]), "Select only planned reference shots")
    target = options.get("target_use", "3d-reference")
    previous = slot["history"][-1] if slot["history"] else None
    old = previous["packet"] if previous else {}
    same = previous and previous["status"] == "accepted" and stage == "references" and views and all(
        old.get(k) == packet.get(k) for k in ("asset", "target", "requirements", "allowed", "protected", "reference-style"))
    if same:
        basis = lambda scope: {k: v for k, v in scope["inputs"].items() if k != "reference-request"}
        same = basis(old) == basis(packet)
        if same:
            prior_reference(root, previous)
    ready, pending = {}, {}
    for shot in packet["shots"]:
        instructions = views.get(shot, {})
        require(isinstance(instructions, dict) and "state" not in instructions and "previous" not in instructions,
                "Preserve the frozen state and prior revision")
        phase = "motion-phases" in plan
        view = dict(role="motion" if phase else "color", state=states.get(shot, "neutral"))
        view.update(instructions)
        old_job = old.get("reference-production", {}).get(shot)
        if same and shot not in views and old_job and old_job["scope"]["target_use"] == target:
            ready[shot] = dict(id=old_job["id"], status="reuse", scope=old_job["scope"],
                               image=previous["candidate"]["artifacts"][shot], prior_seal=previous["seal"])
            continue
        if stage == "clay":
            source = packet["supplied"]["references"].get(shot)
            require(source and not instructions.keys() & {"source", "role"}, "Use the accepted color shot for clay")
            view["role"] = "clay"
            if "reuse" not in view:
                view["source"] = source
            else:
                saved = reference_resource("2d-reference-pack").consume(root, view["reuse"], reference_resource)
                panels = [r["panel"] for r in saved["request"]["panels"] if r["panel"]["id"] == view.get("panel")]
                require(panels and panels[0].get("color", {}).get("image") == source,
                        f"Reopen clay paired with the current G1 image for {shot}")
        elif view["role"] == "clay":
            raise ValueError("Select the clay stage for a paired clay shot")
        elif "issue" in view and old_job:
            require(previous.get("candidate") and view.get("source") == previous["candidate"]["artifacts"][shot],
                    f"Correct the exact previous view: {shot}")
            view["previous"] = old_job["id"]
        pending[shot] = view
    if pending:
        request = dict(schema=1, asset=state["asset"], target_use=target, style=style, views=pending)
        ready.update(reference_resource("2d-reference-pack").route_views(root, request, reference_resource))
    return ready


def verify_reference_jobs(root, slot, packet, artifacts=None):
    for shot, job in packet.get("reference-production", {}).items():
        scope = job["scope"]
        if job.get("source"):
            load_pins(root, {"source": job["source"]})
        if job["status"] != "reuse":
            if artifacts is None and not source.with_name("2d-workflow.py").is_file():
                raise ValueError("Restore the shared 2D production capability")
            continue
        load_pins(root, {"image": job["image"]})
        if "prior_seal" in job:
            previous = slot["history"][-1]
            prior_reference(root, previous)
            require(previous["seal"] == job["prior_seal"]
                    and previous["candidate"]["artifacts"][shot] == job["image"], "Stale prior view")
        else:
            request = dict(schema=1, asset=scope["asset"], target_use=scope["target_use"], style=scope["style"],
                           views={shot: scope["view"]})
            current = reference_resource("2d-reference-pack").route_views(root, request, reference_resource)
            require(current[shot] == job, f"Stale panel: {shot}")
        if artifacts is not None:
            require(artifacts.get(shot) == job["image"], f"Preserve the approved reuse of {shot}")


def component_jobs(root, state, attempt):
    packet = attempt["packet"]
    pin = packet["inputs"].get("model-comparison")
    if not pin:
        require(not packet.get("requirements", {}).get("inventory"), "Missing model comparison")
        return
    request = read_pin(root, pin, "model-comparison")
    require(request.get("selection", {}).get("asset") == state["asset"], "Match the reviewed asset")
    require(set(request) == {"schema", "selection", "baseline", "approval", "reports"},
            "Supply the reviewed comparison request")
    approved = {name: state["stages"][name]["current"]["candidate"]["artifacts"]
                for name in ("references", "clay")}
    models, pins, inventory_kind, spec = reference_resource("2d-reference-pack").model_inputs(
        root.resolve(strict=True), request, reference_resource, approved)
    require(packet.get("requirements", {}).get("inventory", inventory_kind) == inventory_kind,
            "The reviewed inventory must match the planned asset kind")
    require(spec["views"].keys() <= set(packet["shots"]), "Plan all assembled views before modeling")
    packet["assembly"] = spec
    packet["model-evidence"] = pins
    jobs = {}
    garments = packet.get("garments", {})
    if garments:
        require(set(garments) == {key for key, model in models.items()
                                  if model["measurements"].get("kind") == "garment"},
                "Match each garment to a reviewed component")
    for name, spec in models.items():
        require(require_id(name), "Component requires a stable ID")
        job = dict(spec, asset=state["asset"], target=state["target"], provider=packet["provider"],
                   stage="blockout", producer=packet["producer"])
        if name in garments:
            job["garment"] = deepcopy(garments[name])
        job_id = "model-" + digest(job)
        jobs[name] = dict(id=job_id, packet=job, status="building")
        history = state["stages"]["blockout"]["history"]
        if history:
            old = history[-1].get("components", {}).get(name)
            if old and old["id"] == job_id and old.get("provider-operation", {}).get("state") == "delivered":
                jobs[name] = deepcopy(old)
    packet["model-jobs"] = {name: child["id"] for name, child in jobs.items()}
    attempt["components"] = jobs


def check_components(root, attempt):
    packet = attempt["packet"]
    if "model-comparison" not in packet["inputs"] or packet["stage"] != "blockout":
        return
    pins = packet.get("model-evidence")
    children = attempt.get("components")
    require(pins and children and packet.get("model-jobs") == {
        key: child["id"] for key, child in children.items()}, "Restore the reviewed component set")
    load_pins(root, {f"input-{i}": pin for i, pin in enumerate(pins)})
    for name, child in children.items():
        require(child["id"] == "model-" + digest(child["packet"]) and child["packet"]["component"] == name,
                f"Restore the reviewed component: {name}")


def select_job(attempt, request):
    if "components" not in attempt:
        require("component" not in request, "Unexpected component on a single model")
        return attempt
    key = request.get("component")
    require(isinstance(key, str) and key in attempt["components"], "Select one reviewed component")
    return attempt["components"][key]


def patch(root, path, state, action, request):
    stage = request.get("stage")
    require(stage in state["plan"], "Stage is outside the selected plan")
    temporal = state["plan"][stage].get("requirements", {}).get("temporal-review")
    unity_motion = state["plan"].get("unity", {}).get("requirements", {}).get("unity-motion-review")
    if action in {"begin", "submit", "review", "approve"}:
        reason = motion_handoff_hold(state, stage)
        require(reason is None, reason)
    slot = state["stages"].setdefault(stage, {"history": []})
    status = stage_status(root, state, stage)
    current = slot.get("current")
    if action in providers.ACTIONS:
        require(current is not None and request.get("attempt") == current["id"]
                and request.get("actor") == current["packet"]["producer"],
                "Use the original provider attempt and producer")
        current = select_job(current, request)
        if action == "provider-prepare":
            require(status == "building", "Provider preparation requires current approved predecessors")
            outcome = providers.prepare(root, state, current, request, workshop, load_pins)
        else:
            require("provider-operation" in current, "Prepare the provider operation before dispatch")
            if action == "provider-claim":
                outcome = providers.claim(root, state, current, request, workshop, read_pin, load_pins,
                                          current=status == "building")
            else:
                outcome = providers.record(root, state, current, request, workshop, read_pin, load_pins)
        workshop.atomic_record(path, state)
        return outcome
    if action == "begin":
        if stage == "motion" and status == "stale" and "motion-evidence" in current["packet"]:
            # Inspection summarizes drift. Explain the underlying input failure on a resume request.
            motion_sources(root, state["asset"], state["plan"][stage], state["fixture"])
        if status == "building":
            require(request["actor"] == current["packet"]["producer"], "Original producer must reconcile the attempt")
            if "model-comparison" in request:
                require(current["packet"]["inputs"].get("model-comparison") == request["model-comparison"],
                        "Reconcile a changed model comparison before resuming")
            return {"status": "existing", "attempt": current}
        require(status == "pending", "Reconcile, repair or revise the original attempt before beginning")
        require(all(stage_status(root, state, dep) == "accepted"
                    for dep in dependencies(state["plan"], stage)), "Required predecessor is missing or stale")
        actor = request["actor"]
        require(require_id(actor), "Producer needs a stable actor identity")
        scope = state["plan"][stage]
        if scope["inputs"]:
            load_pins(root, scope["inputs"])
        symmetry = scope.get("requirements", {}).get("neutral-symmetry")
        if symmetry is not None:
            load_pins(root, {"symmetry-basis": symmetry["basis"]})
        preds = {dep: state["stages"][dep]["current"] for dep in dependencies(state["plan"], stage)}
        supplied = {}
        for dep, item in preds.items():
            artifacts = item["candidate"]["artifacts"]
            if stage in {"blockout", "detail", "motion"}:
                if dep == "clay":
                    keys = {"clay", *item["packet"]["shots"]}
                else:
                    keys = {"blend"}
                supplied[dep] = {key: artifacts[key] for key in keys}
            else:
                supplied[dep] = {key: pin for key, pin in artifacts.items() if key != "review-input"}
        packet = {"asset": state["asset"], "target": state["target"], "stage": stage, "producer": actor,
                  **deepcopy(scope), "predecessors": {dep: item["seal"] for dep, item in preds.items()},
                  "supplied": supplied}
        garments = state["plan"]["references"]["requirements"].get("garments")
        if garments and stage in ("blockout", "unity"):
            packet["garments"] = deepcopy(garments)
            if stage == "unity":
                packet["garment-motion"] = preds["export"]["packet"]["export-inputs"]["motion"]
        if stage == "motion":
            evidence = motion_sources(root, state["asset"], scope, state["fixture"])
            if evidence is not None:
                packet["motion-evidence"] = evidence
        if "model-comparison" in request:
            require(stage == "blockout" and packet["inputs"].setdefault("model-comparison", request["model-comparison"])
                    == request["model-comparison"], "Keep the planned comparison")
        if stage == "export":
            packet["export-inputs"] = {
                "asset": state["asset"], "target": state["target"],
                "geometry": state["stages"]["detail"]["current"]["candidate"]["artifacts"]["blend"],
                "texture": supplied["texture"]["blend"],
                "motion": supplied.get("motion", {}).get("clip"),
                "clips": sorted(preds["motion"]["packet"]["requirements"]["clips"]) if "motion" in preds else [],
                "inputs": packet["inputs"], "predecessors": packet["predecessors"]}
        if stage == "clay":
            reference = preds["references"]["packet"]["requirements"]
            if "motion-phases" in reference:
                packet.setdefault("requirements", {}).update(
                    {key: deepcopy(reference[key]) for key in ("shot-states", "motion-phases")})
        if stage == "references" and "reference-style" in state:
            packet["reference-style"] = deepcopy(state["reference-style"])
        if stage in {"blockout", "texture"} and "provider" in state:
            packet["provider"] = state["provider"]
        policy = stage_rules(root, state, stage)
        reason = geometry_plan_hold(stage, scope, policy)
        require(reason is None, reason)
        if policy is not None:
            packet["validation-rules"] = policy
        if slot["history"]:
            previous = slot["history"][-1]
            packet["repair"] = previous.get("resolution")
            packet["findings"] = previous.get("failures", [])
            if previous.get("review"):
                packet["review"] = previous["review"]
        if stage in ("references", "clay"):
            packet["reference-production"] = reference_jobs(root, state, slot, packet)
        attempt = {"id": "attempt-" + uuid4().hex, "packet": packet, "status": "building"}
        if stage == "blockout":
            component_jobs(root, state, attempt)
            if "model-comparison" in request:
                # A late comparison becomes a plan input after the component checks pass.
                scope["inputs"]["model-comparison"] = deepcopy(packet["inputs"]["model-comparison"])
        if stage == "blockout" and slot["history"]:
            prior = slot["history"][-1]
            operation = None if "components" in attempt else prior.get("provider-operation")
            frozen = ("provider", "target", "inputs", "supplied", "predecessors", "allowed", "protected", "shots", "requirements", "validation-rules")
            if (prior["status"] == "repair" and operation and operation["state"] == "delivered"
                    and all(prior["packet"].get(key) == packet.get(key) for key in frozen)):
                packet["provider-repair-basis"] = {"attempt": prior["id"], "request_sha256": operation["request_sha256"],
                                                   "glb": operation["artifacts"]["glb"]}
                attempt["provider-operation"] = deepcopy(operation)
        slot["current"] = attempt
    else:
        require(current is not None and request.get("attempt") == current["id"], "Use the exact current attempt")
        attempt = current
        if action == "submit":
            require(status == "building" and request["actor"] == attempt["packet"]["producer"],
                    "Candidate must come from the original producer in the current attempt")
            submit(root, state, stage, attempt, request)
        elif action == "review":
            require(status == "review", "Candidate is not ready for visual review")
            record = read_pin(root, request["review"], "review")
            reviewer = record["reviewer"]
            require(require_id(reviewer) and reviewer != attempt["packet"]["producer"], "Independent reviewer required")
            require(record["attempt"] == attempt["id"] and record["candidate"] == attempt["candidate_digest"],
                    "Visual review refers to another candidate")
            require(set(record["shots"]) == set(attempt["packet"]["shots"]), "Visual review must cover every planned shot")
            rejected = []
            for shot, row in record["shots"].items():
                require(isinstance(row, dict) and row.get("result") in {"pass", "fail"}
                        and isinstance(row.get("observation"), str) and row["observation"].strip()
                        and row.get("artifact") == attempt["candidate"]["artifacts"][shot],
                        f"Visual review lacks a current observation: {shot}")
                if row["result"] == "fail":
                    require(all(isinstance(row.get(key), str) and row[key].strip()
                                for key in ("region", "expected")) and require_id(row.get("finding")),
                            "A failed shot needs a location, expected result and stable finding identity")
                    rejected.append(row["finding"])
            if temporal is not None:
                capture = read_pin(root, attempt["observation_pins"]["temporal-motion-capture"], "temporal-motion-capture")
                playback_findings, failed_media = stage_checks.temporal_review(
                    record, temporal, capture, require, require_id)
                rejected.extend(playback_findings)
                if failed_media:
                    attempt["failed_playback"] = sorted(failed_media)
            if stage == "unity" and unity_motion is not None:
                capture = read_pin(root, attempt["observation_pins"]["unity-motion-capture"], "unity-motion-capture")
                playback_findings, failed_media = stage_checks.temporal_review(
                    record, unity_motion, capture, require, require_id, unity=True)
                rejected.extend(playback_findings)
                attempt["motion_findings"] = sorted(set(playback_findings))
                if failed_media:
                    attempt["failed_playback"] = sorted(failed_media)
            attempt["review"] = request["review"]
            if rejected:
                findings(attempt, sorted(set(rejected)))
            elif stage in APPROVAL:
                attempt["status"] = "owner-review"
            else:
                accept(attempt)
        elif action == "approve":
            require(status == "owner-review", "Only a reviewed candidate can advance an owner gate")
            proof, pins = owner_proof(root, state, stage, attempt, request)
            attempt["owner"], attempt["proof"] = proof, pins
            accept(attempt)
        elif action in {"repair", "reconcile", "revise"}:
            allowed = {"repair": {"repair"}, "reconcile": {"building", "stale"},
                       "revise": {"owner-review", "accepted"}}
            require(status in allowed[action], "The selected attempt does not admit this action")
            providers.assert_can_reset(attempt, require)
            resolution = request["resolution"]
            require(isinstance(resolution, dict) and require_id(resolution.get("method"))
                    and isinstance(resolution.get("reason"), str) and resolution["reason"].strip(),
                    "A bounded resolution method and reason are required")
            if action == "reconcile":
                read_pin(root, resolution["evidence"], "reconciliation")
                require(request.get("actor") == attempt["packet"]["producer"],
                        "Original producer must reconcile a pending side effect")
            if action == "repair":
                recurring = [past for past in slot["history"]
                             if set(past.get("failures", [])) & set(attempt["failures"])]
                if recurring and recurring[-1].get("resolution", {}).get("method") == resolution["method"]:
                    require(False, "Unchanged finding requires a distinct repair method")
                if len(recurring) >= 2:
                    diagnostic = resolution.get("evidence")
                    require(diagnostic not in [past["resolution"].get("evidence") for past in recurring],
                            "Repeated finding needs distinct diagnostic evidence or an owner decision")
                    read_pin(root, diagnostic, "repair-diagnostic")
                if stage == "unity" and attempt.get("motion_findings"):
                    route_unity_motion_repair(root, state, attempt, resolution)
            if "inputs" in resolution:
                require(action != "repair", "Replan changed authority or source inputs explicitly")
                require("model-comparison" not in attempt["packet"]["inputs"] or "model-comparison" in resolution["inputs"],
                        "Retain the reviewed model inventory")
                load_pins(root, resolution["inputs"])
                if stage == "motion":
                    updated = dict(state["plan"][stage], inputs=resolution["inputs"])
                    motion_sources(root, state["asset"], updated, state["fixture"])
                state["plan"][stage]["inputs"] = resolution["inputs"]
            if action == "revise" and stage == "references":
                if "reference-style" in resolution:
                    intent = reference_style_intent(resolution["reference-style"])
                    previous_style = None
                else:
                    intent = state.get("current-style-intent", state.get("style-intent", {"mode": "stylized"}))
                    previous_style = attempt["packet"].get("reference-style")
                state["reference-style"] = freeze_reference_style(root, state, intent, previous_style)
                state["current-style-intent"] = intent
            else:
                require("reference-style" not in resolution, "Only an explicit reference revision can change style")
            attempt["resolution"] = resolution
            slot["history"].append(attempt)
            del slot["current"]
        else:
            require(False, "Unsupported stage command")
    workshop.atomic_record(path, state)
    outcome = {"status": stage_status(root, state, stage), "attempt": attempt}
    if action == "submit" and attempt.get("return-to"):
        outcome["return-to"] = attempt["return-to"]
    if stage == "unity" and action == "repair" and attempt.get("motion_findings"):
        outcome["return-to"] = attempt["resolution"]["return-to"]
        outcome["steps"] = frontier(root, state)
    return outcome


def batch_preview(root, run, request):
    """Compare explicit fixture decisions without opening a stage writer or a receiver."""
    require(set(request) <= {"schema", "stage", "receiver", "catalog", "variants", "consumed", "decision"}
            and request.get("stage") == "references" and request.get("receiver") == "sandbox.preview",
            "Use offline reference previews and the simulated receiver")
    catalog = read_pin(root, request["catalog"], "catalog")
    rows = catalog.get("members")
    require(catalog.get("fixture") is True and isinstance(rows, list) and 2 <= len(rows) <= 3,
            "Select a fixture with two or three current revisions")
    current = {}
    for member in rows:
        require(isinstance(member, dict) and set(member) == {
                    "variant", "revision", "stage", "receiver", "fixture", "review"}
                and member["fixture"] is True and member["stage"] == request["stage"]
                and member["receiver"] == request["receiver"] and require_id(member["variant"])
                and require_id(member["revision"]) and member["variant"] not in current,
                "Check the exact stage, receiver and variant membership")
        review = read_pin(root, member["review"], "review")
        require(review.get("fixture") is True and review.get("result") == "pass"
                and all(review.get(k) == member[k] for k in ("variant", "revision", "stage", "receiver")),
                "Refresh stale review evidence")
        load_pins(root, {"preview": review["preview"]})
        current[member["variant"]] = dict(member, preview=review["preview"])
    names = request.get("variants", list(current))
    require(isinstance(names, list) and names and all(require_id(k) and k in current for k in names)
            and len(set(names)) == len(names), "Enumerate distinct current variants")
    packet = dict(schema=1, fixture=True, run=run, stage=request["stage"], receiver=request["receiver"],
                  catalog=request["catalog"], members=[current[k] for k in names])
    key = digest(packet)
    spent = request.get("consumed")
    require(isinstance(spent, list) and all(workshop.matches(workshop.SHA, value) for value in spent)
            and key not in spent, "Check the fixture replay history")
    status = "pending"
    if "decision" in request:
        decision = request["decision"]
        require(isinstance(decision, dict) and set(decision) == {"digest", "answer"}
                and decision["digest"] == key and decision["answer"] in ("accept", "decline"),
                "Show the changed packet and request a new decision")
        status = "matched" if decision["answer"] == "accept" else "declined"
    return dict(packet=packet, digest=key, status=status, authorized=False, advanced=False)


def reference_resource(name):
    module_spec = importlib.util.spec_from_file_location(name, source.with_name(name + ".py"))
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def execute(root, run, action, request):
    require(require_id(run), "Run requires an exact stable ID")
    if action == "batch-preview":
        return batch_preview(root, run, request)
    if action in ("project", "compare", "movement", "renders", "reference-pack", "compare-references", "route-references"):
        load = reference_resource
        if action == "route-references":
            return load("2d-reference-pack").route_views(root, request, load)
        if action == "compare-references":
            return load("2d-reference-pack").compare(root, request, load)
        if action == "reference-pack":
            return load("2d-reference-pack").consume(root, request, load)
        if action == "renders":
            return stage_checks.render_review(root, request, workshop, load)
        if action == "project":
            return load("3d-projection").project(root, request, workshop, stage_checks)
        if action == "compare":
            return load("3d-projection").compare(root, request, workshop, stage_checks, load)

        def resolve(brief):
            require(stage_checks.verified_pin(root, workshop, brief), "Stale movement brief")
            record = workshop.read_record(workshop.rooted(root, brief["path"]), "movement brief")
            require(record.get("motion") and load("2d-canon").resolve(
                root, record["selection"], load("2d-sources")) == record, "Check current movement decisions")
            return record

        return stage_checks.movement(root, workshop, request, resolve)
    if action == "objects":
        spec = importlib.util.spec_from_file_location("object_editing", source.with_name("object-editing.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for resource in (workshop, stage_checks, validation_rules, providers):
            handler = getattr(resource, "OBJECT_OPERATIONS", {}).get(request.get("step"))
            if handler:
                return handler(root, request, module, workshop)
        return module.operate(root, request, scene=True)
    if action == "style":
        return project_style(root, request)
    path = workshop.rooted(root, f"{workshop.LOCAL}/stages/{run}.json")
    if action in {"inspect", "next", "rules", "provider-handoff", "model-job"}:
        state = workshop.read_record(path, "stage workflow")
        if action in ("provider-handoff", "model-job"):
            stage = request.get("stage")
            require(stage in {"blockout", "texture"} and stage in state["plan"],
                    "Select the exact provider stage")
            require(stage_status(root, state, stage) == "building", "The provider handoff requires a current attempt")
            attempt = state["stages"][stage]["current"]
            require(request.get("attempt") == attempt["id"], "Use the exact provider attempt")
            child = select_job(attempt, request)
            if action == "model-job":
                require(child is not attempt, "Select a decomposed model")
                return dict(child["packet"], id=child["id"])
            return providers.handoff(root, child, workshop, load_pins)
        if action == "rules":
            stage = request.get("stage")
            require(set(request) <= {"stage"} and (stage is None or stage in state["plan"]),
                    "Rule preview requires a stage in the selected plan")
            overrides = validation_rules.read_configuration(root, workshop, DEPENDENCIES)
            selected = (stage,) if stage is not None else state["plan"]
            return {"rules": {name: stage_rules(root, state, name, overrides) for name in selected}}
        next_steps = frontier(root, state)
        if action == "next":
            status = "continue" if next_steps else "complete"
            return {"status": status, "steps": next_steps}
        return {"state": state, "stages": {stage: stage_status(root, state, stage) for stage in state["plan"]},
                "steps": next_steps}
    with workshop.writer(root):
        if action == "init":
            require(require_id(request.get("asset")), "Asset requires a stable ID")
            require(type(request.get("fixture", False)) is bool, "Invalid fixture mode")
            target = request.get("target")
            if request.get("fixture", False):
                require(require_id(target), "Fixture target requires a stable ID")
            else:
                require(isinstance(target, dict) and set(target) == {"id", "revision", "checkout_id"}
                        and require_id(target["id"]) and require_id(target["checkout_id"])
                        and workshop.matches(workshop.REVISION, target["revision"]),
                        "Live target requires the exact ID, revision and checkout")
            provider = providers.selection(request.get("provider", providers.LOCAL_PROVIDER), require)
            plan = plan_for(root, request, new_run=not path.exists())
            require(provider == providers.LOCAL_PROVIDER or "blockout" in plan,
                    "A model provider requires a blockout stage")
            state = {"schema": 1, "run": run, "asset": request["asset"], "target": target,
                     "fixture": request.get("fixture", False), "plan": plan, "stages": {}, "provider": provider}
            previous = workshop.read_record(path, "stage workflow") if path.exists() else None
            if previous is None or "rule-context" in previous:
                context = validation_rules.context(request, "motion" in plan, workshop)
                state["rule-context"] = context
                overrides = validation_rules.read_configuration(root, workshop, DEPENDENCIES)
                for stage in (stage for stage in plan if stage in {"blockout", "detail", "motion"}):
                    policy = stage_rules(root, state, stage, overrides)
                    reason = geometry_plan_hold(stage, plan[stage], policy)
                    require(reason is None, reason)
            intent = reference_style_intent(request.get("reference-style", {}))
            require("references" in plan or "reference-style" not in request,
                    "Reference style requires a references stage")
            if previous is not None:
                prior_plan = {"provider": providers.LOCAL_PROVIDER, **previous, "stages": {}}
                for field in ("reference-style", "current-style-intent", "style-intent"):
                    prior_plan.pop(field, None)
                require(prior_plan == state, "Run already belongs to another plan")
                require(intent == previous.get("style-intent", {"mode": "stylized"}),
                        "Run already belongs to another reference style request")
                return {"status": "existing", "steps": frontier(root, previous)}
            if "references" in plan:
                state["style-intent"] = intent
                state["reference-style"] = freeze_reference_style(root, state, intent)
            path.parent.mkdir(exist_ok=True)
            workshop.atomic_record(path, state)
            return {"status": "created", "steps": frontier(root, state)}
        state = workshop.read_record(path, "stage workflow")
        return patch(root, path, state, action, request)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--run", required=True)
    parser.add_argument("action", choices=COMMANDS)
    parser.add_argument("--input")
    args = parser.parse_args()
    try:
        root = args.root.resolve(strict=True)
        require(root.is_dir(), "Workshop root must be an existing directory")
        request = workshop.read_record(workshop.rooted(root, args.input), "operation input") if args.input else {}
        print(json.dumps(execute(root, args.run, args.action, request), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        print(f"3D stages: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
