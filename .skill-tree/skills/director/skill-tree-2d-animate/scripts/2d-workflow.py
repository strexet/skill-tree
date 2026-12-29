#!/usr/bin/env python3
"""Route 2D art requests and reopen an exact project-local session."""

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
import importlib.util
import json
from pathlib import Path
import sys


STAGE_INPUTS = {
    "animate": "timeline",
    "create": "brief",
    "stylize": "style_direction",
    "edit": "change_request",
    "review": "review_criteria",
}


_operation = ContextVar("2d_operation", default=None)


@contextmanager
def image_operation(budget=None):
    state = {"budget": budget}
    token = _operation.set(state)
    try:
        yield
    finally:
        _operation.reset(token)
        if "images" in state:
            state["images"].operation_cache = None


def load_resource(name):
    state = _operation.get() if name == "2d-images" else None
    if state is not None and "images" in state:
        return state["images"]
    path = Path(__file__).with_name(name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if state is not None:
        state["images"] = module
        budget = state["budget"]
        module.operation_cache = module.DecodeCache() if budget is None else module.DecodeCache(budget)
    return module


sources = load_resource("2d-sources")
require = sources.require
identifier = sources.identifier
local_path = sources.local_path
file_path = sources.file_path
object_record = sources.object_record
digest = sources.digest
image_digest = sources.image_digest
REVISION_STATUSES = sources.REVISION_STATUSES
REQUEST_FIELDS = {
    "asset", "target_use", "operation", "source_image", "revisions", "working_revision",
    "decisions", "master_revision", "donor", "indexed_revision", *STAGE_INPUTS.values(),
}


def region_scope(scope):
    return isinstance(scope, dict) and set(scope) == {"region"} and identifier(scope["region"])


def approval_decisions(root, intent, revisions):
    paths = intent.get("decisions", [])
    require(isinstance(paths, list) and all(identifier(path) for path in paths), "decisions requires approval record paths")
    require(len(paths) == len(set(paths)), "Duplicate approval record path")
    accepted = set()
    pins = {}
    approved_images = {}
    for path in paths:
        raw = file_path(root, path, "approval evidence").read_bytes()
        pins[path] = digest(raw)
        decision = object_record(raw, "approval evidence")
        revision = decision.get("revision")
        scope = decision.get("scope")
        require(
            decision.get("kind") == "owner-approval"
            and all(decision.get(key) == intent[key] for key in ("asset", "target_use"))
            and identifier(revision) and revision in revisions
            and (revisions[revision]["status"] != "rejected" or region_scope(scope)),
            f"Approval evidence does not match the selected asset, target use and eligible revision: {path}",
        )
        require(scope == "whole-image" or region_scope(scope), f"Invalid approval scope: {path}")
        image_name = revisions[revision]["image"]
        image = file_path(root, image_name, "approved revision image")
        observed = image_digest(image)
        require(observed == decision.get("image_sha256"),
                f"Approval evidence does not match the exact revision image: {path}")
        for source_key in (image_name, image):
            require(approved_images.setdefault(source_key, observed) == observed, "Approved source image changed")
        accepted.add((revision, None if scope == "whole-image" else scope["region"]))
    return accepted, pins, approved_images


def resolve_selection(root, intent):
    revisions = intent.get("revisions", {})
    require(isinstance(revisions, dict), "revisions must identify saved image revisions")
    for key, record in revisions.items():
        require(identifier(key) and isinstance(record, dict) and set(record) == {"image", "status"}
                and isinstance(record["status"], str) and record["status"] in REVISION_STATUSES,
                f"Invalid revision: {key}")
        local_path(root, record["image"], "revision image")

    approved, pins, approved_images = approval_decisions(root, intent, revisions)
    master = intent.get("master_revision")
    if master is not None:
        require(identifier(master) and (master, None) in approved and revisions[master]["status"] == "accepted",
                "master_revision requires whole-image approval of the exact accepted revision")
    for revision, record in revisions.items():
        require(record["status"] != "accepted" or (revision, None) in approved,
                f"Accepted revision requires whole-image approval: {revision}")

    donor = intent.get("donor")
    if donor is not None:
        require(isinstance(donor, dict) and set(donor) == {"revision", "region"}
                and all(identifier(value) for value in donor.values())
                and (donor["revision"], donor["region"]) in approved,
                "donor requires region approval of the exact revision and named region")

    source = intent.get("source_image")
    working = intent.get("working_revision")
    if working is not None:
        require(source is None and identifier(working) and working in revisions,
                "Select one source_image or an exact working_revision")
        eligible = intent["operation"] == "review" or revisions[working]["status"] in {"working", "accepted"}
        require(eligible, "working_revision must be working or accepted for creation, stylization or edits")
        source = revisions[working]["image"]
    return source, pins, approved_images


def route(root, request, focused_operation=None, saved=None):
    if saved is not None:
        require(saved.get("schema") == 1 and isinstance(saved.get("session"), dict), "Invalid saved 2D session")
        intent = saved["session"]
        require(set(request) <= {"asset", "target_use", "operation"}, "Resume accepts only session identity fields")
        for field in request:
            require(request[field] == intent.get(field), f"Requested {field} does not match the saved session")
    else:
        intent = dict(request)
        if focused_operation:
            intent.setdefault("operation", focused_operation)
    require(set(intent) <= REQUEST_FIELDS, "Unknown 2D request field")
    for field in ("asset", "target_use", "operation"):
        require(identifier(intent.get(field)), f"Select the {field} for the 2D request")
    operation = intent["operation"]
    require(operation in STAGE_INPUTS and focused_operation in {None, operation}, "Selected operation conflicts with the 2D route")
    stage_input = STAGE_INPUTS[operation]
    for field in STAGE_INPUTS.values():
        if field in intent:
            require(field == stage_input and (field == "timeline" or identifier(intent[field])), f"Invalid {field} for the selected operation")
    selected, indexed = indexed_selection(root, intent)
    source, pins, approved_images = resolve_selection(root, selected)
    require(saved is None or saved.get("approval_sha256") == pins, "Saved approval evidence changed")
    require(operation == "create" or source is not None, f"{operation} requires source_image or working_revision")
    source_path = file_path(root, source, "source image") if source is not None else None
    source_sha = image_digest(source_path) if source_path is not None else None
    require(all(approved_images.get(source_key, source_sha) == source_sha for source_key in (source, source_path)),
            "Approved source image changed")
    require(indexed is None or indexed["record"]["image"]["sha256"] == source_sha, "Indexed source image changed")
    require(saved is None or saved.get("source_sha256") == source_sha, "Saved source image changed")
    response = {
        "schema": 1,
        "session": intent,
        "approval_sha256": pins,
        "source_image": source,
        "source_sha256": source_sha,
        "next_input": None if stage_input in intent else stage_input,
    }
    if indexed is not None:
        if saved is not None:
            previous = saved.get("revision_inputs")
            if operation == "review":
                require(isinstance(previous, dict)
                        and previous.get("record_sha256") == indexed["record_sha256"]
                        and previous.get("record") == indexed["record"], "Saved indexed revision changed")
            else:
                require(previous == indexed, "Saved indexed revision changed")
        response["revision_inputs"] = indexed
    if operation == "animate" and "timeline" in intent:
        response["animation"] = load_resource("2d-animation").compile_timeline(root, response, sources, load_resource)
        require(saved is None or saved == response, "Saved animation timeline changed")
    return response


def indexed_selection(root, intent):
    if "indexed_revision" not in intent:
        return intent, None
    require("working_revision" not in intent and "source_image" not in intent,
            "Select an indexed revision or a direct image source")
    selected = sources.reopen(root, {"asset": intent["asset"], "revision": intent["indexed_revision"]})
    require(intent["operation"] == "review" or selected["reproducible"], "; ".join(selected["issues"]))
    record = selected["record"]
    require(record["target_use"] == intent["target_use"], "Indexed revision has a different target use")
    revision = record["revision"]
    revisions = intent.get("revisions", {})
    require(isinstance(revisions, dict), "revisions must identify saved image revisions")
    entry = {"image": record["image"]["path"], "status": record["status"]}
    require(revisions.get(revision, entry) == entry, "Direct revision conflicts with the indexed revision")
    resolved = {**intent, "revisions": {**revisions, revision: entry}, "working_revision": revision}
    pinned_approvals = [item["file"] for item in record["inputs"] if item.get("role") == "owner-approval" and "file" in item]
    if record["status"] == "accepted" and pinned_approvals:
        approvals = intent.get("decisions", [])
        require(isinstance(approvals, list), "decisions requires approval record paths")
        for item in pinned_approvals:
            sources.verify_source_image(root, item, "indexed owner approval")
        resolved["decisions"] = approvals + [item["path"] for item in pinned_approvals if item["path"] not in approvals]
    return resolved, selected


def main(argv=None, *, decode_budget=None):
    with image_operation(decode_budget):
        return run_operation(argv)


def run_operation(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--operation", choices=STAGE_INPUTS)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--sources", choices=("register", "reopen"))
    modes.add_argument("--canon", action="store_true")
    modes.add_argument("--regression", action="store_true")
    modes.add_argument("--validate-images", action="store_true")
    modes.add_argument("--brief", action="store_true")
    modes.add_argument("--pixels", action="store_true")
    modes.add_argument("--findings", action="store_true")
    modes.add_argument("--review-art", action="store_true")
    modes.add_argument("--provider-run", action="store_true")
    modes.add_argument("--style", action="store_true")
    modes.add_argument("--recovery", action="store_true")
    modes.add_argument("--recover-sequence", action="store_true")
    modes.add_argument("--review-sequence", action="store_true")
    modes.add_argument("--animate", action="store_true")
    modes.add_argument("--route-references", action="store_true")
    modes.add_argument("--compare-references", action="store_true")
    modes.add_argument("--reference-pack", action="store_true")
    modes.add_argument("--series", action="store_true")
    modes.add_argument("--concepts", action="store_true")
    modes.add_argument("--objects", action="store_true")
    modes.add_argument("--edit-candidate", action="store_true")
    parser.add_argument("--resume")
    parser.add_argument("--save")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        require(root.is_dir(), "Select a project directory")
        request = object_record(args.input.read_bytes(), "2D request")
        production = next((name for name in ("style", "series", "recovery") if getattr(args, name)), None)
        def subject_brief(saved):
            return load_resource("2d-brief").open_brief(
                root, {}, saved, None, route, load_resource("2d-canon").resolve, sources, load_resource)

        if args.route_references:
            require(not (args.operation or args.resume), "Use exact reference views")
            response = load_resource("2d-reference-pack").route_views(root, request, load_resource)
            if args.save:
                sources.publish_record(local_path(root, args.save, "reference sessions"), response)
        elif args.compare_references:
            require(not (args.operation or args.resume), "Select comparison separately")
            response = load_resource("2d-reference-pack").compare(root, request, load_resource)
            if args.save:
                sources.publish_record(local_path(root, args.save, "comparison output"), response)
        elif args.reference_pack:
            require(not (args.operation or args.resume), "Reopen panels through their exact revision selectors")
            response = load_resource("2d-reference-pack").produce(root, request, sources, load_resource)
            if args.save:
                sources.publish_record(local_path(root, args.save, "reference packet"), response)
        elif args.objects:
            require(not (args.operation or args.resume or args.save), "Use a separate object request")
            objects = load_resource("object-editing")
            step = request.get("step", "plan")
            require(isinstance(step, str), "Select an object operation")
            handler = None
            for name in ("2d-sources", "2d-pixels", "2d-edit-candidate", "2d-art-review"):
                handler = getattr(load_resource(name), "OBJECT_OPERATIONS", {}).get(step)
                if handler:
                    break
            response = handler(root, request, load_resource, objects) if handler else objects.operate(root, request)
        elif production == "series" and "action" in request:
            require(not (args.operation or args.resume), "Use a separate comparison request")
            response = load_resource("2d-series").compare(
                root, request, load_resource("2d-provider"), load_resource("2d-images"),
                load_resource("2d-findings"), sources, subject_brief)
            if args.save:
                sources.publish_record(local_path(root, args.save, "comparison record"), response)
        elif args.recover_sequence:
            require(not (args.operation or args.resume), "Use exact sequence recovery inputs")
            response = load_resource("2d-recovery").sequence(root, request, route, load_resource, sources)
            if args.save:
                sources.publish_record(local_path(root, args.save, "recovery report"), response)
        elif args.review_sequence:
            require(not (args.operation or args.resume), "Use a separate sequence review request")
            response = load_resource("2d-tracks").inspect(root, request, route, load_resource, sources)
            if args.save:
                sources.publish_record(local_path(root, args.save, "sequence report"), response)
        elif args.animate:
            require(not (args.operation or args.resume), "Use a pinned animation session")
            response = load_resource("2d-animation").produce(root, request, route, load_resource, sources)
            if args.save:
                sources.publish_record(local_path(root, args.save, "animation result"), response)
        elif production:
            require(not (args.operation or args.resume), "Select a separate production operation")
            response = load_resource("2d-" + production).operate(
                root, request, load_resource("2d-provider"), load_resource("2d-images"),
                load_resource("2d-findings"), sources)
            if args.save:
                sources.publish_record(local_path(root, args.save, "production report"), response)
        elif args.concepts:
            require(not (args.operation or args.resume), "Select concept comparison separately from routing")

            def reopen_creation(saved):
                return load_resource("2d-brief").open_brief(
                    root, {}, saved, "create", route, load_resource("2d-canon").resolve, sources, load_resource)

            response = load_resource("2d-concepts").develop(
                root, request, load_resource("2d-provider"), load_resource("2d-images"),
                load_resource("2d-findings"), sources, reopen_creation)
            if args.save:
                sources.publish_record(local_path(root, args.save, "concept comparison"), response)
        elif args.edit_candidate:
            require(not (args.operation or args.resume), "Select candidate editing separately from stage routing")
            modules = tuple(load_resource(name) for name in
                            ("2d-images", "2d-pixels", "2d-findings", "2d-art-review", "2d-provider", "2d-outpaint"))
            response = load_resource("2d-edit-candidate").operate(
                root, request, modules, sources, subject=(load_resource("2d-series"), load_resource("2d-provider"), subject_brief))
            if args.save:
                sources.publish_record(local_path(root, args.save, "edit operation report"), response)
        elif args.provider_run:
            require(not (args.operation or args.resume), "Select provider attempts separately from a stage handoff")
            response = load_resource("2d-provider").operate(root, request, load_resource("2d-images"),
                load_resource("2d-findings"), sources, load=load_resource)
            if args.save:
                sources.publish_record(local_path(root, args.save, "provider attempt report"), response)
        elif args.review_art:
            require(not (args.operation or args.resume), "Select candidate review separately from a stage handoff")
            response = load_resource("2d-art-review").review(root, request, load_resource("2d-images"),
                load_resource("2d-pixels"), load_resource("2d-findings"), sources,
                subject=(load_resource("2d-series"), load_resource("2d-provider"), subject_brief))
            if args.save:
                sources.publish_record(local_path(root, args.save, "art acceptance report"), response)
        elif args.findings:
            require(not (args.operation or args.resume), "Select findings separately from a stage handoff")
            response = load_resource("2d-findings").evaluate(root, request, load_resource("2d-images"), sources)
            if args.save:
                sources.publish_record(local_path(root, args.save, "art findings report"), response)
        elif args.pixels:
            require(not (args.operation or args.resume), "Select pixel protection separately from a stage handoff")
            response = load_resource("2d-pixels").operate(root, request, load_resource("2d-images"), sources)
            if args.save:
                sources.publish_record(local_path(root, args.save, "pixel check report"), response)
        elif args.validate_images:
            require(not (args.operation or args.resume), "Select image validation separately from a stage handoff")
            response = load_resource("2d-images").validate(root, request, sources)
            if args.save:
                sources.publish_record(local_path(root, args.save, "image validation output"), response)
        elif args.regression:
            require(not (args.operation or args.resume or args.save), "Select a separate regression corpus operation")
            response = load_resource("2d-regression").materialize(root, request, sources, load_resource)
        elif args.sources:
            require(not (args.operation or args.resume or args.save), "Select a source operation separately from a stage handoff")
            action = sources.register if args.sources == "register" else sources.reopen
            if args.sources == "register" and "composition" in request:
                composition = request.pop("composition")
                require(isinstance(composition, dict) and "manifest" not in composition,
                        "Supply creation layers for the registered frame")
                require(isinstance(request.get("inputs", []), list) and "image" in request and "revision" in request,
                        "Supply creation image, revision and ordered inputs")
                pin = sources.file_pin(root, request["image"], "created frame")
                layers = sources.layers(root, dict(composition, source=pin, revision=request["revision"]),
                                        load_resource, load_resource("object-editing"))
                request.setdefault("inputs", []).append({"role": "composition", "path": layers["manifest"]["path"]})
            response = action(root, request)
        else:
            saved = None
            if args.resume:
                saved = object_record(file_path(root, args.resume, "saved session").read_bytes(), "saved session")
            if args.brief:
                response = load_resource("2d-brief").open_brief(
                    root, request, saved, args.operation, route, load_resource("2d-canon").resolve, sources, load_resource)
            elif args.canon:
                require(args.operation is None, "Select visual canon separately from a stage handoff")
                canon = load_resource("2d-canon")
                if saved is not None:
                    require(not request and saved.get("kind") == "2d-visual-resolution",
                            "Resume visual canon with an empty request and a visual resolution")
                response = canon.resolve(root, request if saved is None else saved.get("selection"), sources)
                require(saved is None or saved == response, "Saved visual canon evidence changed")
            else:
                response = route(root, request, args.operation, saved)
            if args.save:
                sources.publish_record(local_path(root, args.save, "session output"), response)
    except (OSError, ValueError, RuntimeError) as error:
        print(json.dumps({"error": str(error)}))
        return 2
    print(json.dumps(response, sort_keys=True, ensure_ascii=False))
    return 2 if args.pixels and not response["preserved"] else 0


if __name__ == "__main__":
    sys.exit(main())
