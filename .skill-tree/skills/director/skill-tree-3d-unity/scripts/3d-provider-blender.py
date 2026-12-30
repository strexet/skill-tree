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


def occurrence(obj):
    return obj.get('occurrence_id') or obj.name_full


def inspect_objects():
    return {occurrence(o): dict(name=o.name, world=[list(row) for row in o.matrix_world],
                                parent=occurrence(o.parent) if o.parent else None,
                                data=o.data.name if o.data else None,
                                materials=[slot.material.name if slot.material else None for slot in o.material_slots],
                                action=o.animation_data.action.name if o.animation_data and o.animation_data.action else None,
                                targets={c.name: occurrence(c.target) if c.target else None
                                         for c in o.constraints if hasattr(c, 'target')})
            for o in bpy.context.scene.objects}


def duplicate_tree(source, ownership, require):
    members = [source, *source.children_recursive]
    clones, meshes, materials, actions = {}, {}, {}, {}
    for original in members:
        require(not original.library and not original.override_library, 'Open the local editable source')
        clone = original.copy()
        for collection in original.users_collection:
            collection.objects.link(clone)
        clone['occurrence_id'] = clone.name_full
        clones[original] = clone
        if original.data and ownership['mesh'] == 'independent':
            if original.data not in meshes:
                meshes[original.data] = original.data.copy()
            clone.data = meshes[original.data]
        if ownership['material'] == 'independent':
            for slot in clone.material_slots:
                material = slot.material
                if material:
                    if material not in materials:
                        materials[material] = material.copy()
                    slot.link = 'OBJECT'
                    slot.material = materials[material]
        if clone.animation_data and ownership['animation'] == 'independent':
            animation = clone.animation_data
            require(not animation.nla_tracks and not animation.drivers, 'Review animation dependencies')
            if animation.action:
                if animation.action not in actions:
                    actions[animation.action] = animation.action.copy()
                animation.action = actions[animation.action]
    for original, clone in clones.items():
        if original.parent in clones:
            clone.parent = clones[original.parent]
        for c in clone.constraints:
            if getattr(c, 'target', None) in clones:
                c.target = clones[c.target]
        for mod in clone.modifiers:
            if getattr(mod, 'object', None) in clones:
                mod.object = clones[mod.object]
    return clones


def apply_edit(job, require):
    plan = job['plan']
    edit, = plan['edits']
    action = edit['action']
    scene = list(bpy.context.scene.objects)
    by_id = {occurrence(o): o for o in scene}
    require(len(by_id) == len(scene), 'Resolve duplicate occurrence IDs')
    require(edit['id'] in by_id, 'Refresh the occurrence inventory')
    obj = by_id[edit['id']]
    members = {obj, *obj.children_recursive}
    require(not any(o.library or o.override_library or o.instance_collection for o in members),
            'Resolve linked or instanced data in the authoring source')
    matrix = obj.matrix_world.copy()
    require((matrix.translation - Vector(edit['origin'])).length < 1e-5, 'Refresh stale object origin')
    links = {}
    if action in ('delete', 'replace'):
        for node in scene:
            if node in members:
                continue
            for constraint in node.constraints:
                if getattr(constraint, 'target', None) in members:
                    links[occurrence(node)+'.'+constraint.name] = constraint
        require(set(links) == set(job['remap']), 'Resolve incoming consumer links')
        # Other dependency types need a host-specific remapping policy before removal.
        for member, users in bpy.data.user_map(subset=members).items():
            for user in users:
                if user in members or isinstance(user, bpy.types.Collection):
                    continue
                if (user == bpy.context.scene and member.name in user.collection.objects
                        and user.camera != member and user.user_of_id(member) == 2):
                    continue
                require(isinstance(user, bpy.types.Object) and user in scene
                        and any(c.target == member for c in links.values() if c.id_data == user)
                        and not any(getattr(m, 'object', None) == member for m in user.modifiers),
                        'Resolve unsupported incoming consumer type')
    clones = {}
    target = obj
    if action in ('copy', 'replace'):
        donor = obj if action == 'copy' else by_id.get(edit['with'])
        require(donor is not None and (action == 'copy' or not members.intersection({donor, *donor.children_recursive})),
                'Choose a separate donor hierarchy')
        clones = duplicate_tree(donor, job['ownership'], require)
        target = clones[donor]
    if action != 'delete':
        destination = Vector(edit['target'])
        if job['space'] == 'parent' and obj.parent:
            destination = matrix.translation + obj.parent.matrix_world.to_3x3() @ (destination-matrix.translation)
        expected = target.matrix_world.copy()
        expected.translation = destination
        target.matrix_world = expected
        bpy.context.view_layer.update()
        require(all(abs(a-b) < 1e-5 for x,y in zip(expected,target.matrix_world) for a,b in zip(x,y)),
                'Constraint or animation changed the target transform')
    for key, link in links.items():
        replacement = job['remap'][key]
        require(replacement is None or by_id.get(replacement) in clones, 'Map to a donor part')
        link.target = clones[by_id[replacement]] if replacement else None
    if action in ('delete', 'replace'):
        for member in members:
            bpy.data.objects.remove(member, do_unlink=True)
    bpy.context.view_layer.update()
    return {occurrence(old): occurrence(new) for old, new in clones.items()}


def edit_candidate(root, request_path, reviewed, destination, receipt):
    workshop = sibling_workshop()
    require = workshop.require
    spec = importlib.util.spec_from_file_location('object_editing', Path(__file__).with_name('object-editing.py'))
    objects = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(objects)
    request = workshop.read_record(workshop.rooted(root, request_path), 'Blender request')
    layout = request.get('step') == 'layout'
    if layout:
        import runpy
        check = runpy.run_path(str(Path(__file__).with_name('3d-stage-checks.py')))['layout']
        job = check(root, request, objects, workshop)
        require(job['host'] == 'blender' and destination == job['destination'], 'Select reviewed layout')
        source = objects.pinned(root, job['pins'][0])
    else:
        require(request.get('step') == 'blender', 'Select a Blender edit')
        job = workshop.blender_job(root, request, objects, workshop)
        source = objects.pinned(root, job['plan']['source'])
    require(reviewed == job['digest'], 'Repeat Blender review')
    original = pin(workshop, root, source)
    path = output_path(workshop, root, destination, '.blend')
    report = output_path(workshop, root, receipt, '.json')
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    before = inspect_objects()
    if layout:
        nodes = {occurrence(o): o for o in bpy.context.scene.objects}
        require(len(nodes) == len(bpy.context.scene.objects), 'Resolve ambiguous IDs')
        selected = {nodes[p['occurrence']] for p in job['placements']}
        for p in job['placements']:
            o = nodes[p['occurrence']]
            require(not o.library and not o.override_library and not o.animation_data
                    and not selected.intersection(o.children_recursive)
                    and (o.matrix_world.translation - Vector(p['origin'])).length < 1e-5,
                    'Select independent editable hierarchies at the reviewed positions')
        for p in job['placements']:
            o = nodes[p['occurrence']]
            transform = o.matrix_world.copy()
            transform.translation = p['target']
            o.matrix_world = transform
            bpy.context.view_layer.update()
            require((o.matrix_world.translation - Vector(p['target'])).length < 1e-5, 'Constrained placement')
        copies = {}
    else:
        copies = apply_edit(job, require)
    after = inspect_objects()
    require(len(after) == len(bpy.context.scene.objects), 'Resolve copy identity collision')
    objects.pinned(root, original)
    path.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    import tempfile
    import os
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.blend', delete=False) as temp:
        draft = Path(temp.name)
    try:
        bpy.context.preferences.filepaths.save_version = 0
        require('FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=str(draft), copy=True,
                                                          relative_remap=True), 'Save failed')
        objects.pinned(root, original)
        os.link(draft, path)
    finally:
        draft.unlink(missing_ok=True)
    workshop.atomic_record(report, dict(schema=1, job=job, before=before, after=after, copies=copies,
                                       candidate=pin(workshop, root, path), version=bpy.app.version_string))


def observe_assembly(root, request_rel, receipt_rel):
    """Sample object transforms and attachment markers from a saved neutral Blender assembly."""
    from math import degrees
    workshop = sibling_workshop()
    require = workshop.require
    request = workshop.read_record(workshop.rooted(root, request_rel), "assembly request")
    receipt = output_path(workshop, root, receipt_rel, ".json")
    blend = workshop.rooted(root, request["blend"]["path"])
    require(pin(workshop, root, blend) == request["blend"] and blend.suffix == ".blend", "Stale assembly scene")
    bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    factor = scene.unit_settings.scale_length
    graph = bpy.context.evaluated_depsgraph_get()

    def point(v):
        return [v.x*factor, v.z*factor, -v.y*factor]

    observed = {}
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        name = obj.get("occurrence_id")
        key = obj.get("component")
        require(name and name not in observed and key in request["results"], "Identify every model instance")
        require(obj.get("result_sha256") == request["results"][key]["sha256"], "Stale imported component")
        evaluated = obj.evaluated_get(graph)
        world = evaluated.matrix_world
        rotation = world.to_euler("XYZ")
        require(abs(rotation.x) < 1e-5 and abs(rotation.y) < 1e-5 and world.to_3x3().determinant() > 0,
                "Use the reviewed upright frame")
        markers = [o for o in obj.children if o.type == "EMPTY" and o.get("support") == name]
        require(len(markers) == 1, "Place one support marker on each model")
        marker = markers[0].evaluated_get(graph).matrix_world.translation
        size = evaluated.dimensions
        parent = obj.parent.get("occurrence_id") if obj.parent else None
        require(not obj.parent or parent, "Identify the actual parent instance")
        observed[name] = dict(component=key, object=obj.name_full, mesh=obj.data.name_full, job=obj.get("model_job"),
                              position=point(world.translation), contact=point(marker), yaw=degrees(rotation.z),
                              size=[size.x*factor, size.z*factor, size.y*factor], layer=obj.get("layer"), parent=parent)
    require(observed and pin(workshop, root, blend) == request["blend"], "Missing or changed assembly")
    report = dict(schema=1, origin="blender", attempt=request["attempt"], blend=request["blend"],
                  objects=observed, results=request["results"], views=request["views"])
    if "neutral-fit" in request:
        report["neutral-fit"] = request["neutral-fit"]
    workshop.atomic_record(receipt, report)
    print(json.dumps({"assembly": pin(workshop, root, receipt)}))


if __name__ == "__main__":
    marker = sys.argv.index("--")
    args = sys.argv[marker+1:]
    if args[0] == 'assembly':
        observe_assembly(Path(args[1]).resolve(strict=True), *args[2:])
    elif args[0] == 'objects':
        edit_candidate(Path(args[1]).resolve(strict=True), *args[2:])
    else:
        root, handoff, destination, output, *original = args
        import_candidate(Path(root).resolve(strict=True), handoff, destination, output, *original)
