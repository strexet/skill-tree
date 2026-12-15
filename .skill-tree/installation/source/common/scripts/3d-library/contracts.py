"""Resolve exact ArtWorkshop library records and reviewed evidence."""

import importlib.util
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve()
WORKSHOP_SCRIPT = HERE.parents[1] / "3d-workshop.py"
SPEC = importlib.util.spec_from_file_location("art_workshop_contract", WORKSHOP_SCRIPT)
workshop = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workshop)
require = workshop.require


def exact_path(root, relative, label):
    path = root
    for part in workshop.path_parts(relative):
        require(path.is_dir(), f"Missing parent for {label}")
        expected = workshop.path_key((part,))
        spelling = [item.name for item in path.iterdir() if workshop.path_key((item.name,)) == expected]
        require(spelling == [part], f"Missing or ambiguous path spelling for {label}: {relative}")
        path /= part
        require(not path.is_symlink(), f"Symbolic link in {label}: {relative}")
    return path


def read(root, relative, label):
    return workshop.read_record(exact_path(root, relative, label), label)


def artifact_path(root, pointer, label):
    require(isinstance(pointer, dict) and set(pointer) == {"path", "sha256"}
            and workshop.matches(workshop.SHA, pointer.get("sha256")), f"Invalid {label} artifact pointer")
    path = exact_path(root, pointer["path"], label)
    require(path.is_file(), f"A regular file is required for {label}")
    return path


def artifact(root, pointer, label):
    path = artifact_path(root, pointer, label)
    require(workshop.file_hash(path) == pointer["sha256"], f"The {label} bytes differ from the pin")
    return path


def pinned_record(path, expected_sha, label):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected_sha, f"The {label} bytes differ from the pin")
    value = json.loads(raw, object_pairs_hook=workshop.unique_fields, parse_constant=workshop.invalid_number)
    require(isinstance(value, dict) and type(value.get("schema")) is int and value["schema"] == 1,
            f"Unsupported {label} schema")
    return value


def read_artifact(root, pointer, label):
    return pinned_record(artifact_path(root, pointer, label), pointer["sha256"], label)


def identity(value, label):
    require(workshop.matches(workshop.ID, value), f"Invalid {label} identity")
    return value


def pin(value, label):
    require(isinstance(value, str), f"An exact {label} revision is required")
    name, separator, revision = value.partition("@")
    require(separator and workshop.matches(workshop.ID, name) and workshop.matches(workshop.REVISION, revision),
            f"Invalid exact {label} revision")
    return value


def text(value, label):
    require(isinstance(value, str) and value.strip(), f"A nonempty {label} is required")
    return value
