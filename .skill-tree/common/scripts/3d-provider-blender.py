#!/usr/bin/env python3
"""Observe the native Blender handoff for a pinned 3D provider result."""

import importlib.util
import json
from math import isfinite
from pathlib import Path
import struct
import sys

import bpy
from mathutils import Vector


def sibling_workshop():
    path = Path(__file__).with_name("3d-workshop.py")
    spec = importlib.util.spec_from_file_location("provider_blender_workshop", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pin(workshop, root, file):
    return {"path": file.relative_to(root).as_posix(), "sha256": workshop.file_hash(file)}


def output_path(workshop, root, relative, suffix):
    file = workshop.rooted(root, relative)
    workshop.require(file.suffix.lower() == suffix and not file.exists()
                     and file.is_relative_to(root / workshop.LOCAL),
                     f"Use a new {suffix} output under the workshop-local directory")
    return file


def validate_glb(workshop, root, source_pin):
    require = workshop.require
    source = workshop.rooted(root, source_pin["path"])
    require(source.is_file() and source.suffix.lower() == ".glb" and
            workshop.file_hash(source) == source_pin["sha256"], "Provider GLB bytes changed")
    with source.open("rb") as stream:
        header = stream.read(12)
        chunk = stream.read(8)
        require(len(header) == 12 and len(chunk) == 8 and
                struct.unpack("<4sII", header) == (b"glTF", 2, source.stat().st_size),
                "Provider source must be a binary glTF 2.0 file")
        size, tag = struct.unpack("<I4s", chunk)
        require(tag == b"JSON" and 0 < size <= source.stat().st_size - 20,
                "Provider GLB lacks a valid scene document")
        document = json.loads(stream.read(size), object_pairs_hook=workshop.unique_fields)
    remaining = [document]
    while remaining:
        value = remaining.pop()
        if isinstance(value, dict):
            if "uri" in value:
                require(isinstance(value["uri"], str) and value["uri"].startswith("data:"),
                        "Provider GLB must embed all asset dependencies")
            remaining.extend(value.values())
        elif isinstance(value, list):
            remaining.extend(value)
    return source


def import_candidate(root, handoff_path, destination_rel, receipt_rel, previous_receipt_rel=None):
    workshop = sibling_workshop()
    require = workshop.require
    handoff = workshop.read_record(workshop.rooted(root, handoff_path), "provider handoff")
    operation = handoff["operation"]
    require(operation in {"generate", "retexture"}, "Unsupported Blender provider handoff")
    source_pin = handoff["glb"]
    source = validate_glb(workshop, root, source_pin)
    receipt = output_path(workshop, root, receipt_rel, ".json")
    require(receipt.parent.is_dir(), "Prepare the draft output directory")
    original_candidate = None
    lineage = ("operation", "request_sha256", "task_id", "asset_id", "glb")
    if previous_receipt_rel:
        require(operation == "generate", "An earlier import receipt applies to a geometry copy")
        previous = workshop.rooted(root, previous_receipt_rel)
        previous_report = workshop.read_record(previous, "previous provider import")
        require(previous_report.get("origin") == "blender" and
                all(previous_report.get(key) == handoff[key] for key in lineage),
                "Previous Blender receipt belongs to another provider result")
        baseline = previous_report["blend"]
    elif operation == "retexture":
        baseline = handoff["baseline"]
    fresh_import = operation == "generate" and previous_receipt_rel is None
    if fresh_import:
        destination = output_path(workshop, root, destination_rel, ".blend")
        require(destination.parent.is_dir(), "Prepare the draft output directory")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        require("FINISHED" in bpy.ops.import_scene.gltf(filepath=str(source)), "Blender could not import the GLB")
    else:
        baseline_path = workshop.rooted(root, baseline["path"])
        destination = workshop.rooted(root, destination_rel)
        require(baseline_path.is_file() and pin(workshop, root, baseline_path) == baseline,
                "The accepted detail Blender baseline changed")
        require(destination.suffix.lower() == ".blend" and destination.is_file()
                and destination.is_relative_to(root / workshop.LOCAL)
                and not destination.samefile(baseline_path), "Use a separate editable Blender candidate")
        original_candidate = pin(workshop, root, destination)
        require("FINISHED" in bpy.ops.wm.open_mainfile(filepath=str(destination), load_ui=False, use_scripts=False),
                "Blender could not open the edited candidate")
    scene = bpy.context.scene
    if fresh_import:
        scene.unit_settings.system = "METRIC"
        scene.unit_settings.scale_length = 1.0
    meshes = [obj for obj in scene.objects if obj.type == "MESH" and obj.data.polygons]
    require(meshes, "The imported provider asset has no editable mesh faces")
    corners = [obj.matrix_world @ Vector(corner) for obj in meshes for corner in obj.bound_box]
    require(all(isfinite(coordinate) for corner in corners for coordinate in corner),
            "The imported provider asset has non-finite world bounds")
    dimensions = [max(corner[axis] for corner in corners) - min(corner[axis] for corner in corners)
                  for axis in range(3)]
    require(max(dimensions) > 0, "The imported provider asset has degenerate bounds")
    materials = sorted({slot.material.name for obj in meshes for slot in obj.material_slots if slot.material})
    material_names = set(materials)
    images = sorted({node.image.name for material in bpy.data.materials
                     if material.name in material_names and material.node_tree
                     for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image})
    if fresh_import:
        bpy.ops.file.pack_all()
        require("FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(destination)),
                "Blender could not save the candidate")
    else:
        require(pin(workshop, root, destination) == original_candidate
                and pin(workshop, root, baseline_path) == baseline,
                "The edited Blender candidate or original baseline changed")
    require(pin(workshop, root, source) == source_pin, "The provider source changed during inspection")
    data = {key: handoff[key] for key in lineage}
    if not fresh_import:
        data["baseline"] = baseline
    data.update(schema=1, origin="blender", blend=pin(workshop, root, destination),
                blender_version=bpy.app.version_string, units="m", up_axis="+Z",
                dimensions_m=[dimension * scene.unit_settings.scale_length for dimension in dimensions], mesh_objects=len(meshes),
                vertices=sum(len(obj.data.vertices) for obj in meshes),
                faces=sum(len(obj.data.polygons) for obj in meshes),
                materials=materials, images=images)
    workshop.atomic_record(receipt, data)
    print(json.dumps({"blend": data["blend"], "provider-import": pin(workshop, root, receipt)}))


if __name__ == "__main__":
    marker = sys.argv.index("--")
    root, handoff, destination, output, *original = sys.argv[marker + 1:]
    import_candidate(Path(root).resolve(strict=True), handoff, destination, output, *original)
