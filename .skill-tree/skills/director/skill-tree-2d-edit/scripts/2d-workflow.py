#!/usr/bin/env python3
"""Route 2D art requests and reopen an exact project-local session."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile


STAGE_INPUTS = {
    "create": "brief",
    "stylize": "style_direction",
    "edit": "change_request",
    "review": "review_criteria",
}
REVISION_STATUSES = {"proposed", "working", "accepted", "rejected"}
REQUEST_FIELDS = {
    "asset", "target_use", "operation", "source_image", "revisions", "working_revision",
    "decisions", "master_revision", "donor", *STAGE_INPUTS.values(),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identifier(value):
    return isinstance(value, str) and bool(value.strip())


def local_path(root, value, label):
    require(identifier(value), f"{label} requires a project-relative path")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts, f"{label} requires a project-relative path")
    resolved = (root / path).resolve()
    require(resolved.is_relative_to(root) and resolved != root, f"{label} must stay inside the project")
    return resolved


def file_path(root, value, label):
    path = local_path(root, value, label)
    require(path.is_file(), f"Missing {label}: {value}")
    return path


def object_record(content, label):
    value = json.loads(content)
    require(isinstance(value, dict), f"{label} must be a JSON object")
    return value


def digest(content):
    return hashlib.sha256(content).hexdigest()


def image_digest(path):
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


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
            and revisions[revision]["status"] != "rejected",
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
            require(field == stage_input and identifier(intent[field]), f"Invalid {field} for the selected operation")
    source, pins, approved_images = resolve_selection(root, intent)
    require(saved is None or saved.get("approval_sha256") == pins, "Saved approval evidence changed")
    require(operation == "create" or source is not None, f"{operation} requires source_image or working_revision")
    source_path = file_path(root, source, "source image") if source is not None else None
    source_sha = image_digest(source_path) if source_path is not None else None
    require(all(approved_images.get(source_key, source_sha) == source_sha for source_key in (source, source_path)),
            "Approved source image changed")
    require(saved is None or saved.get("source_sha256") == source_sha, "Saved source image changed")
    return {
        "schema": 1,
        "session": intent,
        "approval_sha256": pins,
        "source_image": source,
        "source_sha256": source_sha,
        "next_input": None if stage_input in intent else stage_input,
    }


def save_session(path, response):
    """Publish a complete immutable record, including on concurrent retries."""
    content = (json.dumps(response, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    require(not path.exists() or path.is_file(), "Session output must be a file")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        prepared = Path(directory) / "session.json"
        prepared.write_bytes(content)
        try:
            os.link(prepared, path)
        except FileExistsError:
            require(path.read_bytes() == content, "Session already exists with different content")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--operation", choices=STAGE_INPUTS)
    parser.add_argument("--resume")
    parser.add_argument("--save")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        require(root.is_dir(), "Select a project directory")
        request = object_record(args.input.read_bytes(), "2D request")
        saved = None
        if args.resume:
            saved = object_record(file_path(root, args.resume, "saved session").read_bytes(), "saved session")
        response = route(root, request, args.operation, saved)
        if args.save:
            save_session(local_path(root, args.save, "session output"), response)
    except (OSError, ValueError, RuntimeError) as error:
        print(json.dumps({"error": str(error)}))
        return 2
    print(json.dumps(response, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
