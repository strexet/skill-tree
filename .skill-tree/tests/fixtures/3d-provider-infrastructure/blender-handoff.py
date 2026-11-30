"""Run a real Blender import and the normal ArtWorkshop blockout submit offline."""

import argparse
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import struct
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
import zlib


REPOSITORY = Path(__file__).resolve().parents[4]
STAGE_TESTS = REPOSITORY / ".skill-tree/tests/test-3d-stages.py"
IMPORTER = REPOSITORY / ".skill-tree/common/scripts/3d-provider-blender.py"


def test_fixture():
    spec = importlib.util.spec_from_file_location("provider_fixture", STAGE_TESTS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ArtStages()


def png_chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload +
            struct.pack(">I", zlib.crc32(kind + payload)))


def glb_fixture(*, external_image=False):
    png = (b"\x89PNG\r\n\x1a\n" +
           png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) +
           png_chunk(b"IDAT", zlib.compress(b"\x00\xde\x9a\x37")) +
           png_chunk(b"IEND", b""))
    points = struct.pack("<9f", 0, 0, 0, 2, 0, 0, 0, 3, 4)
    uvs = struct.pack("<6f", 0, 0, 1, 0, 0, 1)
    data = points + uvs + png
    data += b"\0" * (-len(data) % 4)
    document = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
                "nodes": [{"mesh": 0}], "meshes": [{"name": "Fixture triangle", "primitives": [
                    {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "material": 0}]}],
                "materials": [{"name": "Fixture ochre", "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0}, "metallicFactor": 0}}],
                "textures": [{"source": 0}], "images": [{"bufferView": 2, "mimeType": "image/png"}],
                "buffers": [{"byteLength": len(data)}], "bufferViews": [
                    {"buffer": 0, "byteOffset": 0, "byteLength": len(points), "target": 34962},
                    {"buffer": 0, "byteOffset": len(points), "byteLength": len(uvs), "target": 34962},
                    {"buffer": 0, "byteOffset": len(points) + len(uvs), "byteLength": len(png)}],
                "accessors": [
                    {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                     "min": [0, 0, 0], "max": [2, 3, 4]},
                    {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"}]}
    if external_image:
        document["images"] = [{"uri": "unapproved-texture.png"}]
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 4)
    body = struct.pack("<I4s", len(encoded), b"JSON") + encoded
    body += struct.pack("<I4s", len(data), b"BIN\0") + data
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def blender_call(blender, *arguments, check=True):
    return subprocess.run([blender, "--background", *map(str, arguments)], check=check,
                          capture_output=True, text=True, timeout=45)


def write_pin(root, path):
    return {"path": path.relative_to(root).as_posix(), "sha256": sha256(path.read_bytes()).hexdigest()}


def run(blender):
    fixture = test_fixture()
    with TemporaryDirectory(prefix="artworkshop-provider-blender-") as folder:
        fixture.root = Path(folder)
        fixture.sequence = 0
        root = fixture.root
        attempt = fixture.provider_attempt()
        quote = fixture.prepare_provider(attempt)
        submit = fixture.claim_provider(attempt, "submit", approval=fixture.provider_approval(quote))
        fixture.record_provider(attempt, submit, outcome="succeeded", task_id="offline-meshy-job")
        retrieve = fixture.claim_provider(attempt, "retrieve")
        glb = root / "provider-original.glb"
        glb.write_bytes(glb_fixture())
        source = write_pin(root, glb)
        fixture.record_provider(attempt, retrieve, outcome="delivered", artifacts={"glb": source})
        handoff = fixture.call("provider-handoff", stage="blockout", attempt=attempt["id"])
        (root / "handoff.json").write_text(json.dumps(handoff))

        output = "workshop-local/prop.blend"
        report = "workshop-local/blender-import.json"
        run_import = ("--factory-startup", "--python-exit-code", "3", "--python", IMPORTER,
                      "--", root, "handoff.json", output, report)
        imported = blender_call(blender, *run_import)
        data = json.loads((root / report).read_text())
        assert data["glb"] == source and data["blend"] == write_pin(root, root / output)
        assert data["units"] == "m" and data["up_axis"] == "+Z"
        assert all(abs(found - expected) < 0.001 for found, expected in zip(data["dimensions_m"], (2, 4, 3)))
        assert data["mesh_objects"] == 1 and data["vertices"] == 3 and data["faces"] == 1
        assert data["materials"] == ["Fixture ochre"] and data["images"]
        reopened = blender_call(
            blender, root / output, "--python-exit-code", "3", "--python-expr",
            "import bpy; scene=bpy.context.scene; "
            "assert scene.unit_settings.system=='METRIC' and scene.unit_settings.scale_length==1; "
            "assert any(obj.type=='MESH' and len(obj.data.polygons)==1 for obj in scene.objects); "
            "assert any(image.packed_file for image in bpy.data.images); "
            "print('Verified editable mesh, metric units and packed texture after reopening')",
        )
        artifacts = {"blend": data["blend"], "provider-glb": source,
                     "provider-import": write_pin(root, root / report),
                     **{shot: fixture.artifact(shot.encode()) for shot in fixture.plan["blockout"]["shots"]}}
        candidate = fixture.submit(attempt, {"protected": {}}, artifacts=artifacts)
        assert candidate["status"] == "review"
        fixture.review(candidate, failing="fixture-form-mismatch")
        fixture.repair(candidate)
        repair = fixture.begin("blockout")
        assert repair["provider-operation"]["task_id"] == "offline-meshy-job"
        assert repair["packet"]["provider-repair-basis"]["glb"] == source
        repair_handoff = fixture.call("provider-handoff", stage="blockout", attempt=repair["id"])
        assert repair_handoff == handoff
        fixed_blend = "workshop-local/prop-revision.blend"
        fixed_report = "workshop-local/geometry-repair.json"
        blender_call(blender, root / output, "--python-exit-code", "3", "--python-expr",
                     "import bpy; mesh=next(obj for obj in bpy.context.scene.objects if obj.type=='MESH'); "
                     "mesh.data.vertices[1].co.x += 0.25; "
                     f"bpy.ops.wm.save_as_mainfile(filepath={str(root / fixed_blend)!r})")
        blender_call(blender, "--factory-startup", "--python-exit-code", "3", "--python", IMPORTER,
                     "--", root, "handoff.json", fixed_blend, fixed_report, report)
        fixed_data = json.loads((root / fixed_report).read_text())
        assert fixed_data["baseline"] == data["blend"] and fixed_data["blend"] != data["blend"]
        fixed_candidate = fixture.submit(repair, {"protected": {}}, "r2", {
            **artifacts, "blend": fixed_data["blend"], "provider-import": write_pin(root, root / fixed_report),
        })
        fixture.review(fixed_candidate)
        fixture.approve(fixed_candidate)
        repair_status = fixture.call("inspect")["stages"]["blockout"]
        assert repair_status == "accepted"

        texture_copy = "workshop-local/texture-candidate.blend"
        texture_report = "workshop-local/texture-import.json"
        copyfile(root / output, root / texture_copy)
        texture_handoff = {**handoff, "operation": "retexture", "baseline": data["blend"]}
        (root / "texture-handoff.json").write_text(json.dumps(texture_handoff))
        blender_call(blender, "--factory-startup", "--python-exit-code", "3", "--python", IMPORTER,
                     "--", root, "texture-handoff.json", texture_copy, texture_report)
        edit = json.loads((root / texture_report).read_text())
        assert edit["baseline"] == data["blend"] and edit["glb"] == source
        assert edit["blend"] == write_pin(root, root / texture_copy)

        glb.write_bytes(b"not the approved GLB")
        refusal = blender_call(blender, *run_import, check=False)
        log = refusal.stdout + refusal.stderr
        assert refusal.returncode != 0 and "Provider GLB bytes changed" in log
        glb.write_bytes(glb_fixture(external_image=True))
        (root / "handoff.json").write_text(json.dumps({**handoff, "glb": write_pin(root, glb)}))
        external = blender_call(blender, *run_import, check=False)
        assert external.returncode != 0 and "must embed all asset dependencies" in (external.stdout + external.stderr)
        return {
            "schema": 1, "origin": "offline-provider-fixture", "result": "pass",
            "source_fingerprints": {
                path.relative_to(REPOSITORY).as_posix(): sha256(path.read_bytes()).hexdigest()
                for path in (STAGE_TESTS, IMPORTER, Path(__file__).resolve(),
                             IMPORTER.with_name("3d-stages.py"), IMPORTER.with_name("3d-model-providers.py"))
            },
            "native_blender": data,
            "native_import_completed": imported.returncode == 0,
            "native_reopen_observation": next(line for line in reopened.stdout.splitlines()
                                              if line.startswith("Verified editable mesh")),
            "normal_stage": {"stage": "blockout", "after_submit": candidate["status"],
                             "after_fixture_review_and_approval": "accepted"},
            "native_geometry_repair": {"operation": "offline-meshy-job", "glb": source,
                                       "candidate": fixed_data["blend"],
                                       "status": repair_status},
            "native_texture_receipt": {"baseline": edit["baseline"], "candidate": edit["blend"],
                                       "verdict": "opened separate copy and pinned both files"},
            "negative_control": {"changed_glb_pin": "rejected", "exit_code": refusal.returncode,
                                 "external_image_uri": "rejected", "external_uri_exit_code": external.returncode},
            "limitations": ["Provider traffic used an offline substitute.",
                            "Reference, stage visual review and owner decisions used fixtures.",
                            "Unity runtime and live provider qualification are separate."],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blender")
    parser.add_argument("report", type=Path)
    options = parser.parse_args()
    options.report.parent.mkdir(parents=True, exist_ok=True)
    options.report.write_text(json.dumps(run(options.blender), indent=2, sort_keys=True) + "\n")
