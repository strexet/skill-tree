#!/usr/bin/env python3
"""Exercise the public edit lifecycle with real PNG samples."""

import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib


SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
FIXTURES = runpy.run_path(str(SCRIPTS / "2d-regression.py"))
PNG = FIXTURES["fixture_image"]
CHUNK = FIXTURES["png_chunk"]


class EditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.write("base.png", PNG(5, 4))
        self.base_revision = {"asset": "merchant", "revision": "v1"}
        self.call(("--sources", "register"), self.base_revision | {
            "status": "working", "image": "base.png", "target_use": "model"})
        self.spec = {"mode": "repair", "base": self.base_revision, "view": "front", "revision": "v2",
                     "brief": "b1", "change_request": "Repair a clasp and a buckle."}

    def write(self, name, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        (self.root / name).write_bytes(raw)
        return {"path": name, "sha256": hashlib.sha256(raw).hexdigest()}

    def gray(self, name, permitted):
        rows = b"".join(bytes([0, *(255 if (x, y) in permitted else 0 for x in range(5))]) for y in range(4))
        return self.write(name, b"\x89PNG\r\n\x1a\n" + CHUNK(b"IHDR", struct.pack(">IIBBBBB", 5, 4, 8, 0, 0, 0, 0))
                          + CHUNK(b"IDAT", zlib.compress(rows)) + CHUNK(b"IEND", b""))

    def call(self, flags, request, status=0, save=None):
        self.write("request.json", request)
        args = [sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root), *flags,
                "--input", str(self.root / "request.json")]
        if save is not None:
            args += ["--save", save]
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def edit(self, action, edit="edit1", status=0, **payload):
        return self.call(("--edit-candidate",), {"action": action, "edit": edit, **payload}, status)

    def rgba(self, path):
        return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(self.root / path), "-f", "rawvideo",
                                        "-pix_fmt", "rgba", "-threads", "1", "pipe:1"])

    def approvals(self, result, scope="whole-image", **properties):
        fields = result["identity"]
        checks = {key: "pass" for key in ["target", "seam", "neighbors", "full-frame", "thumbnail"]}
        checks.update(properties)
        rows = {k: dict(check=k, result=v, observation=f"Reviewed {k} against the donor outline")
                for k, v in checks.items()}
        panel = self.write("proof.json", dict(identity=fields, panels=rows))
        visual = self.write("visual.json", fields | {"kind": "2d-visual-verdict", "checks": checks, "evidence": [panel]})
        owner = self.write("owner.json", {key: value for key, value in fields.items() if key != "candidate_sha256"}
                           | {"kind": "owner-approval", "scope": scope, "image_sha256": fields["candidate_sha256"]})
        return {"visual": visual, "approval": owner}

    def proposal(self, name="ear"):
        scope = dict(base=self.base_revision, image=self.base, view="front", brief="b1", canvas=[5, 4],
                     frame="top-left source pixels", change=self.spec["change_request"])
        self.eye = {"rectangle": [1, 2, 1, 1]}
        self.ring = {"rectangle": [3, 2, 1, 1]}
        self.finding = dict(kind="repair-finding", scope=scope, id=name, side="left", criterion="Extend upward",
                            current=[{"circle": [2, 2, 1]}],
                            intended=[{"polygon": [[1, 0], [4, 0], [4, 2], [1, 2]]}])
        self.grant = dict(kind="repair-authority", scope=scope, id=name, side="left",
                          allowed=[{"rectangle": [1, 0, 4, 4]}], limit=12,
                          locks={"eye": [self.eye], "ring": [self.ring]}, movable=[], constraints=["Keep pose"])
        return dict(finding=self.write(name+".json", self.finding), authority=self.write(name+"-authority", self.grant),
                    transition=[], context=[{"rectangle": [0, 0, 1, 4]}], holes=[self.eye, self.ring], moves=[])

    def geometry_plan(self, name, proposal, status=0):
        destination = dict(description=self.spec["change_request"], proposal=proposal)
        return self.edit("plan", edit=name, spec=dict(self.spec, destination=destination), status=status)

    def test_upward_repair_locks_and_overlay(self):
        proposal = self.proposal()
        plan = self.geometry_plan("up", proposal)
        result = plan["plan"]
        mask = self.rgba(result["protection"]["mask"]["path"])[::4]
        overlay = self.rgba(result["repair"]["overlay"]["path"])[3::4]
        expected = {1, 2, 3, 6, 7, 8, 12, 17}
        for data in (mask, overlay):
            self.assertEqual({i for i, n in enumerate(data) if n}, expected)
        self.assertEqual(result["repair"]["counts"]["writes"], 8)
        self.assertIn("confirmation", self.edit("compose", edit="up", plan=plan["file"], status=2)["error"])
        for i, change in enumerate([{"holes": []}, {"moves": ["ring"]},
                                    {"holes": [self.eye, self.ring, {"rectangle": [2, 0, 1, 1]}]},
                                    {"transition": [{"circle": [0, 0, 1]}]},
                                    {"transition": [{"rectangle": [0, 2, 1, 1]}]},
                                    {"transition": [{"polygon": [[0, 0], [0, 2], [6, 1]]}]}]):
            self.geometry_plan(f"wrong{i}", dict(proposal, **change), 2)
        duplicate = json.dumps(self.grant)[:-1] + ', "locks": {}}'
        bad = dict(proposal, holes=[], authority=self.write("duplicate", duplicate.encode()))
        self.assertIn("Duplicate", self.geometry_plan("duplicate", bad, 2)["error"])
        nested = json.dumps(self.finding).replace('"side":', '"side": "right", "side":')
        bad = dict(proposal, finding=self.write("repeated", nested.encode()))
        self.assertIn("Duplicate", self.geometry_plan("repeated", bad, 2)["error"])
        revised = self.write("move", dict(self.grant, movable=["ring"]))
        moved = self.geometry_plan("move", dict(proposal, authority=revised, moves=["ring"], holes=[self.eye]))
        self.assertEqual(moved["plan"]["repair"]["counts"]["moved"], 1)
        self.write("ear.json", {})
        self.edit("compose", edit="up", plan=plan["file"], status=2)

    def test_missing_and_removed_extents(self):
        proposal = dict(self.proposal("detail"), holes=[])
        tooth = {"rectangle": [2, 0, 1, 1]}
        shadow = {"rectangle": [4, 3, 1, 1]}
        reflection = {"rectangle": [4, 1, 1, 1]}
        def detail(key, current, intended, status=0, **changes):
            pin = self.write(key+".json", dict(self.finding, current=current, intended=intended, **changes))
            return self.geometry_plan(key, dict(proposal, finding=pin), status)
        self.assertEqual(detail("fang", [], [tooth])["plan"]["repair"]["counts"]["writes"], 1)
        bottle = detail("remove", [tooth], [tooth, shadow, reflection])
        self.assertEqual(bottle["plan"]["repair"]["counts"]["writes"], 3)
        detail("empty", [], [], 2)
        detail("mirrored", [], [tooth], 2, side="right")
        detail("misaligned", [], [tooth], 2, scope=dict(self.finding["scope"], canvas=[4, 5]))
        proposal["authority"] = self.write("small", dict(self.grant, limit=1))
        detail("excess", [tooth], [shadow], 2)

    def exchange(self, edit, plan, previous, verdict, status=0, **extra):
        role = previous["status"] if previous else "artist"
        decision = dict(role=role, actor=role+"-one", verdict=verdict, reason="Checked against left ear")
        if "proposal" in extra:
            decision["proposal"] = extra.pop("proposal")
        if previous:
            extra.update(previous=previous["file"])
        return self.edit("feasibility", edit=edit, plan=plan, decision=decision, status=status, **extra)

    def adapter(self, size=None):
        return dict(frame="top-left source pixels", alpha="straight", size=size or [5, 4],
                    polarity="local-only" if size else "white-edits")

    def prepare_mask(self, edit, plan, status=0):
        mask = json.loads((self.root / plan["path"]).read_text())["plan"]["protection"]["mask"]
        spec = dict(provider=dict(id="fixture", routes=["masked-edit"], settings=[]),
                    prompt=self.spec["change_request"], images=[dict(role="base", file=self.base)],
                    mask=mask, repair_plan=plan, repair_adapter=self.adapter())
        return self.call(("--provider-run",), dict(action="prepare", attempt=edit, spec=spec), status)

    def confirm(self, edit, plan, state, selected, status=0):
        mask = json.loads((self.root / selected["path"]).read_text())["plan"]["protection"]["mask"]
        owner = self.write(edit+selected["sha256"], dict(kind="owner-placement-confirmation", edit=edit,
                           plan_sha256=selected["sha256"], mask_sha256=mask["sha256"]))
        return self.edit("feasibility", edit=edit, plan=plan, previous=state["file"],
                         placement_confirmation=owner, status=status)

    def test_mask_feasibility_and_signed_changes(self):
        proposal = self.proposal()
        narrow = dict(proposal, finding=self.write("initial", dict(self.finding, intended=[])),
                      transition=[{"rectangle": [4, 2, 1, 1]}])
        plan = self.geometry_plan("grow", narrow)["file"]
        self.prepare_mask("grow", plan, 2)
        excess = dict(proposal, authority=self.write("expand", dict(self.grant, limit=17)))
        self.exchange("grow", plan, None, "revise", 2, proposal=excess)
        proposed = self.exchange("grow", plan, None, "revise", proposal=proposal)
        self.assertEqual([proposed["delta"][k]["count"] for k in ("added", "removed")], [5, 1])
        selected = proposed["selected"]
        self.prepare_mask("grow", selected, 2)
        for actor in (" artist-one ", "ARTIST-ONE"):
            self.edit("feasibility", edit="grow", plan=plan, previous=proposed["file"], status=2,
                      decision=dict(role="reviewer", actor=actor, verdict="accept", reason="Looks good"))
        checked = self.exchange("grow", plan, proposed, "accept")
        self.prepare_mask("grow", selected, 2)
        self.confirm("grow", plan, checked, plan, 2)
        final = self.confirm("grow", plan, checked, selected)
        self.assertEqual(final["status"], "ready")
        self.prepare_mask("grow", plan, 2)
        prepared = self.prepare_mask("grow", selected)
        saved = (self.root / "initial").read_bytes()
        self.write("initial", {})
        claim = dict(action="claim", attempt="grow", request_sha256=prepared["request_sha256"], reference="fixture-host")
        self.call(("--provider-run",), claim, 2)
        self.write("initial", saved)
        self.write("ear.json", {})
        self.call(("--provider-run",), claim, 2)
        self.assertFalse(list(self.root.rglob("dispatch.json")))

    def test_feasibility_stops_and_independent_resolution(self):
        proposal = self.proposal()
        for edit, verdict, answer, expected in [("false", "contest", "false-alarm", "closed"),
                                                ("side", "wrong-side", "accept", "independent"),
                                                ("limit", "impossible", "revise", "independent"),
                                                ("intent", "changed-intent", None, "owner")]:
            plan = self.geometry_plan(edit, proposal)["file"]
            result = self.exchange(edit, plan, None, verdict, limit=1)
            if answer:
                result = self.exchange(edit, plan, result, answer)
            self.assertEqual(result["status"], expected)
            if expected == "independent":
                result = self.exchange(edit, plan, result, "disagree")
                self.assertEqual(result["status"], "owner")
            self.assertEqual(result["generation_attempts"], 0)
            self.prepare_mask(edit, plan, 2)
        self.assertFalse(list(self.root.rglob("dispatch.json")))
        plan = self.geometry_plan("accept", proposal)["file"]
        artist = self.exchange("accept", plan, None, "accept")
        retry = self.exchange("accept", plan, artist, "revise")
        artist = self.exchange("accept", plan, retry, "accept")
        review = self.exchange("accept", plan, artist, "disagree")
        final = self.exchange("accept", plan, review, "accept")
        self.assertEqual(final["round"], 2)
        ready = self.confirm("accept", plan, final, plan)
        prepared = self.prepare_mask("accept", plan)
        claim = dict(action="claim", attempt="accept", request_sha256=prepared["request_sha256"], reference="fixture")
        dispatch = self.call(("--provider-run",), claim)["dispatch"]
        self.assertNotIn("repair_clearance", dispatch["execution"])
        candidate = self.write("redraw.png", PNG(5, 4, [([0, 0, 5, 4], [85, 99, 50, 255])]))
        proof = self.edit("compose", edit="accept", plan=plan, candidate=candidate,
                          placement_confirmation=ready["evidence"][-1])
        self.assertTrue(proof["protection"]["preserved"])

    def test_extract_rotate_scale_occlude_and_review_whole_object(self):
        red, blue = [210, 0, 0, 255], [0, 0, 210, 255]
        donor = self.write("donor.png", PNG(4, 2, (([0, 0, 4, 2], [90, 91, 92, 0]),
                                                      ([1, 0, 2, 1], red), ([2, 0, 3, 1], blue))))
        revision = {"asset": "tool", "revision": "d1"}
        self.call(("--sources", "register"), revision | {"status": "working", "image": donor["path"], "target_use": "model"})
        request = self.spec | {"mode": "insert", "donor": {"revision": revision, "mask": None},
                               "destination": {"description": "Left of the merchant", "rectangle": [1, 0, 2, 4]},
                               "placement": {"origin": [1, 0], "size": [2, 4], "rotation": 90,
                                             "occlusion": self.gray("occlusion.png", {(2, 0)})}}
        plan = self.edit("plan", spec=request)["file"]
        self.assertIn("owner placement confirmation", self.edit("compose", status=2, plan=plan)["error"])
        stored = json.loads((self.root / plan["path"]).read_text())
        confirmation = self.write("placement.json", {"kind": "owner-placement-confirmation", "edit": "edit1",
            "plan_sha256": plan["sha256"], "mask_sha256": stored["plan"]["protection"]["mask"]["sha256"]})
        artifact = self.edit("compose", plan=plan, placement_confirmation=confirmation)
        self.assertTrue(artifact["protection"]["preserved"])
        self.assertEqual(artifact["protection"]["protected_pixels"], 12)
        unpacked = self.rgba(artifact["candidate"]["path"])
        original = self.rgba("base.png")
        self.assertEqual(unpacked[4:8], bytes(red))
        self.assertEqual(unpacked[8:12], original[8:12])
        self.assertEqual(unpacked[44:48], bytes(blue))
        self.assertEqual(unpacked[-4:], original[-4:])
        self.assertEqual(self.edit("reopen", plan=plan), artifact)
        preview = self.edit("review", plan=plan)
        rejected = self.edit("review", plan=plan, **self.approvals(preview, seam="fail"))
        self.assertFalse(rejected["promotable"])
        self.assertEqual(rejected["next_base"], self.base)
        self.assertTrue(self.call(("--sources", "reopen"), self.base_revision)["reproducible"])
        promoted = self.edit("review", plan=plan, **self.approvals(preview))
        self.assertTrue(promoted["promotable"])
        self.assertTrue(promoted["registered"]["reproducible"])
        self.assertEqual(promoted["registered"]["record"]["parent"]["revision"], "v1")
        route = self.call(("--operation", "edit"), {"asset": "merchant", "target_use": "model",
                           "indexed_revision": "v2", "change_request": "Adjust another detail."})
        self.assertEqual(route["source_sha256"], artifact["candidate"]["sha256"])
        (self.root / "proof.json").unlink()
        reopened = self.call(("--sources", "reopen"), self.base_revision | {"revision": "v2"})
        self.assertTrue(reopened["reproducible"])
        panel = next(v for v in reopened["record"]["inputs"] if v["role"] == "visual-panel-1")
        self.write(panel["file"]["path"], b"stale retained observations")
        stale = self.call(("--sources", "reopen"), self.base_revision | {"revision": "v2"})
        self.assertFalse(stale["reproducible"])
        self.assertIn("visual-panel-1", " ".join(stale["issues"]))
        self.write("donor.png", PNG(4, 2))
        reopened = self.call(("--sources", "reopen"), self.base_revision | {"revision": "v2"})
        self.assertFalse(reopened["reproducible"])
        self.assertIn("donor-source", " ".join(reopened["issues"]))
        self.assertIn("Changed bytes for revision image", self.edit("reopen", status=2, plan=plan)["error"])

    def test_provider_repair_on_disjoint_mask_and_inherited_regression(self):
        mask = self.gray("mask.png", {(0, 0), (3, 1)})
        plan = self.edit("plan", spec=self.spec | {"destination": {"mask": mask}})["file"]
        spec = {"provider": {"id": "fixture", "routes": ["masked-edit"], "settings": []},
                "images": [{"role": "base", "file": self.base}], "mask": mask, "prompt": self.spec["change_request"],
                "repair_plan": plan, "repair_adapter": self.adapter()}
        prepared = self.call(("--provider-run",), {"action": "prepare", "attempt": "repair1", "spec": spec})
        selection = {"attempt": "repair1", "request_sha256": prepared["request_sha256"]}
        self.call(("--provider-run",), selection | {"action": "claim", "reference": "fixture-host"})
        raw = prepared["output_directory"] + "/fixture.png"
        changed = [80, 90, 50, 255]
        returned = self.write(raw, PNG(5, 4, (([0, 0, 5, 4], changed),)))
        self.call(("--provider-run",), selection | {"action": "record",
                  "result": {"status": "succeeded", "reference": "fixture-host", "outputs": [raw]}})
        self.edit("compose", plan=plan, provider=dict(selection, output=0, image=self.base), status=2)
        artifact = self.edit("compose", plan=plan, provider=selection | {"output": 0, "image": returned})
        pixels = self.rgba(artifact["candidate"]["path"])
        original = self.rgba("base.png")
        self.assertEqual(pixels, bytes(changed) + original[4:32] + bytes(changed) + original[36:])
        preview = self.edit("review", plan=plan)
        finding = {"id": "clasp", "asset": "merchant", "view": "front", "region": "clasp", "severity": "blocking",
                   "brief": "b1", "before": self.base, "after": artifact["candidate"],
                   "check": {"kind": "exact-region", "rectangle": [0, 0, 1, 1]}}
        self.assertTrue(self.edit("review", plan=plan, findings={"new": [finding]}, **self.approvals(preview))["promotable"])

        second = self.edit("plan", edit="next", spec=self.spec | {"base": self.base_revision | {"revision": "v2"},
                           "revision": "v3", "destination": {"mask": mask}})["file"]
        self.edit("compose", edit="next", plan=second, candidate=self.base)
        preview = self.edit("review", edit="next", plan=second)
        result = self.edit("review", edit="next", plan=second, **self.approvals(preview))
        self.assertEqual(result["findings"]["findings"][0]["state"], "reopened")
        self.assertEqual(result["blockers"], ["visual-regressions"])
        self.assertEqual(result["next_base"], artifact["candidate"])

    def test_cropped_provider_handoff_and_replaced_outcome_record(self):
        plan = self.edit("plan", spec=self.spec | {"destination": {"mask": self.gray("mask.png", {(2, 1)})}})["file"]
        crop_pin = self.write("crop.png", PNG(1, 1, (([0, 0, 1, 1], [20, 52, 110, 255]),)))
        crop = {"name": "clasp", "frame": "top-left source pixels", "origin": [2, 1], "size": [1, 1]}
        spec = {"provider": {"id": "fixture", "routes": ["crop-only"], "settings": []}, "prompt": self.spec["change_request"],
                "repair_plan": plan, "repair_adapter": self.adapter([1, 1]),
                "images": [{"role": "base", "file": crop_pin, "source": self.base, "crop": crop}]}
        prepared = self.call(("--provider-run",), {"action": "prepare", "attempt": "crop1", "spec": spec})
        selection = {"attempt": "crop1", "request_sha256": prepared["request_sha256"]}
        self.call(("--provider-run",), selection | {"action": "claim", "reference": "fixture-host"})
        raw = prepared["output_directory"] + "/fixture.png"
        changed = [80, 90, 50, 255]
        returned = self.write(raw, PNG(1, 1, (([0, 0, 1, 1], changed),)))
        recorded = self.call(("--provider-run",), selection | {"action": "record",
                             "result": {"status": "succeeded", "reference": "fixture-host", "outputs": [raw]}})
        fragment = {"source_origin": [0, 0], "size": [1, 1], "destination": [2, 1]}
        result = self.edit("compose", plan=plan, provider=selection | {"output": 0, "image": returned}, fragment=fragment)
        self.assertEqual(self.rgba(result["candidate"]["path"])[28:32], bytes(changed))
        self.assertEqual(result["provider_evidence"], recorded["evidence"])
        outcome = recorded["evidence"]["outcome"]["path"]
        self.write(outcome, recorded["outcome"] | {"reference": "replacement-record"})
        self.assertIn("provider output or execution evidence changed",
                      self.edit("reopen", plan=plan, status=2)["error"])

    def test_crop_preflight_padding_and_explicit_translation(self):
        def plan(name, points, **kw):
            return self.edit("plan", edit=name, spec=dict(self.spec, destination={
                "mask": self.gray(name+".png", points)}, **kw))["file"]

        crop = dict(name="ear", frame="top-left source pixels", origin=[2, 1], size=[2, 2])
        material = self.write("ear.png", PNG(2, 2, [
            ([x, y, x+1, y+1], [20+x, 52+y, 110, 255]) for x in range(2) for y in range(2)]))
        spec = dict(provider=dict(id="fixture", routes=["crop-only"], settings=[]), prompt=self.spec["change_request"],
                    images=[dict(role="base", file=material, source=self.base, crop=crop)])
        flag = ("--provider-run",)

        def prepare(name, binding, status=0):
            request = dict(spec, repair_plan=binding, repair_adapter=self.adapter([2, 2])) if binding else spec
            return self.call(flag, dict(action="prepare", attempt=name, spec=request), status)

        def produce(name, binding=None, width=2):
            prepared = prepare(name, binding)
            key = dict(attempt=name, request_sha256=prepared["request_sha256"])
            claim = self.call(flag, dict(key, action="claim", reference="fixture-host"))
            self.assertNotIn("repair_plan", claim["dispatch"]["execution"])
            output = prepared["output_directory"] + "/fixture.png"
            returned = self.write(output, PNG(width, 2, [([0, 0, width, 2], [180, 90, 8, 255])]))
            self.call(flag, dict(key, action="record", result=dict(
                status="succeeded", reference="fixture-host", outputs=[output])))
            return dict(key, output=0, image=returned)

        wrong = plan("shift", {(0, 0)})
        partial = plan("partial", {(2, 1), (4, 1)})
        for name, binding in [("shift", wrong), ("partial", partial)]:
            self.assertIn("cover", prepare(name, binding, 2)["error"])
        self.assertFalse(list(self.root.rglob("dispatch.json")))
        original = produce("generic")
        shifted = dict(source_origin=[0, 0], size=[1, 1], destination=[0, 0])
        self.assertIn("pinned edit plan", self.edit("compose", edit="shift", plan=wrong, provider=original,
                                           fragment=shifted, status=2)["error"])
        generic = self.call(flag, dict(action="reopen", attempt="generic"))
        managed = generic["outcome"]["outputs"][0]
        (self.root / "alias.png").symlink_to(self.root / managed["path"])
        aliases = [managed, dict(managed, path="alias.png")]
        alternate = managed["path"].replace(".skill-tree/", ".SKILL-TREE/")
        if (self.root / alternate).exists():
            self.assertTrue((self.root / alternate).samefile(self.root / managed["path"]))
            aliases.append(dict(managed, path=alternate))
        for raw in aliases:
            error = self.edit("compose", edit="shift", plan=wrong, candidate=raw, fragment=shifted, status=2)
            self.assertIn("provider selection", error["error"])
        padded = plan("padded", {(3, 2)})
        fragment = dict(shifted, source_origin=[1, 1], destination=[3, 2])
        resized = produce("resized", padded, 3)
        self.assertIn("dimensions", self.edit("compose", edit="padded", plan=padded, provider=resized,
                                              fragment=fragment, status=2)["error"])
        aligned = produce("padded", padded)
        for offset in [[0, 1], [1.0, 1]]:
            self.edit("compose", edit="padded", plan=padded, provider=aligned,
                      fragment=dict(fragment, source_origin=offset), status=2)
        translated = plan("translated", {(0, 0)}, repair_crop=dict(crop=crop, fragment=shifted))
        moved = produce("translated", translated)
        for name, pin, attempt, mapping, pixel in [("padded", padded, aligned, fragment, 13),
                                                   ("translated", translated, moved, shifted, 0)]:
            result = self.edit("compose", edit=name, plan=pin, provider=attempt, fragment=mapping)
            self.assertEqual(self.edit("reopen", edit=name, plan=pin), result)
            expected = bytearray(self.rgba("base.png"))
            expected[4*pixel:4*pixel+4] = bytes([180, 90, 8, 255])
            self.assertEqual(self.rgba(result["candidate"]["path"]), expected)
            result["fragment"]["size"] = [2, 1]
            self.write(str(Path(pin["path"]).with_name("candidate.json")), result)
            self.assertIn("placement", self.edit("reopen", edit=name, plan=pin, status=2)["error"])

    def test_incompatible_prepared_repair(self):
        plan = self.edit("plan", spec=dict(self.spec, destination={"mask": self.gray("m.png", {(2, 1)})}))["file"]
        self.prepare_mask("legacy", plan)
        path, = self.root.rglob("provider-attempts/*/request.json")
        record = json.loads(path.read_bytes())
        spec = record["request"]
        spec.pop("repair_adapter")
        spec.pop("repair_target")
        spec["prompt"] = "Unrelated work"
        encoded = json.dumps(spec, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        record["request_sha256"] = hashlib.sha256(encoded).hexdigest()
        self.write(path, record)
        claim = dict(action="claim", attempt="legacy", request_sha256=record["request_sha256"], reference="fixture")
        self.assertIn("Stale repair binding", self.call(("--provider-run",), claim, 2)["error"])
        self.assertFalse(list(self.root.rglob("dispatch.json")))
        opened = self.call(("--provider-run",), dict(action="reopen", attempt="legacy"))
        self.assertEqual(opened["status"], "stale")

    def test_hostile_redraw_and_native_coverage(self):
        mask = self.gray("allowed.png", {(1, 1), (2, 1)})
        rows = b"".join(bytes([0, *(128 if (x, y) == (1, 1) else 0 for x in range(5))]) for y in range(4))
        coverage = self.write("coverage.png", b"\x89PNG\r\n\x1a\n" +
            CHUNK(b"IHDR", struct.pack(">IIBBBBB", 5, 4, 8, 0, 0, 0, 0)) +
            CHUNK(b"IDAT", zlib.compress(rows)) + CHUNK(b"IEND", b""))
        spec = dict(self.spec, destination={"mask": mask}, coverage=coverage)
        self.edit("plan", status=2, spec=dict(spec, coverage=self.gray("escaped.png", {(0, 0)})))
        plan = self.edit("plan", spec=spec)["file"]
        provider = dict(provider=dict(id="fixture", routes=["masked-edit"], settings=[]),
                        prompt=spec["change_request"], images=[dict(role="base", file=self.base)], mask=mask,
                        repair_plan=plan, repair_adapter=self.adapter())
        for wrong in [dict(polarity="black-edits"), dict(frame="bottom-left"), dict(alpha="premultiplied"),
                      dict(size=[4, 5])]:
            self.call(("--provider-run",), dict(action="prepare", attempt="wrong", spec=dict(
                provider, repair_adapter=dict(self.adapter(), **wrong))), 2)
        self.call(("--provider-run",), dict(action="prepare", attempt="wrong", spec=dict(provider, prompt="swap")), 2)
        prepared = self.prepare_mask("paint", plan)
        self.assertEqual(prepared["request"]["repair_coverage"], coverage)
        self.assertEqual(prepared["request"]["repair_target"]["brief"], spec["brief"])
        claim = dict(attempt="paint", request_sha256=prepared["request_sha256"])
        self.call(("--provider-run",), dict(claim, action="claim", reference="fixture"))
        output = prepared["output_directory"]+"/changed.png"
        patch = self.write(output, PNG(5, 4, [([0, 0, 5, 4], [239, 20, 0, 255])]))
        self.call(("--provider-run",), dict(claim, action="record", result=dict(
            status="succeeded", reference="fixture", outputs=[output])))
        result = self.edit("compose", plan=plan, provider=dict(claim, image=patch, output=0))
        self.assertEqual(self.edit("reopen", plan=plan), result)
        expected = bytearray(self.rgba("base.png"))
        expected[24:28] = bytes([129, 36, 55, 255])
        self.assertEqual(self.rgba(result["candidate"]["path"]), expected)
        self.assertEqual(result["protection"]["mismatched_pixels"], 0)
        review = self.edit("review", plan=plan)
        rejected = self.edit("review", plan=plan, **self.approvals(review, seam="fail"))
        self.assertEqual(rejected["next_action"], "review-mask")
        self.assertEqual(rejected["next_base"], self.base)
        self.write(result["candidate"]["path"], PNG(5, 4))
        self.edit("reopen", plan=plan, status=2)

    def test_legacy_accepted_base_requires_matching_whole_image_approval(self):
        base = self.base_revision | {"revision": "legacy"}
        self.call(("--sources", "register"), base | {"status": "accepted", "image": "base.png", "target_use": "model"})
        spec = self.spec | {"base": base, "destination": {"mask": self.gray("mask.png", {(1, 0)})}}
        self.assertIn("requires exact whole-image approval", self.edit("plan", status=2, spec=spec)["error"])
        decision = base | {"kind": "owner-approval", "target_use": "model", "image_sha256": self.base["sha256"]}
        wrong = self.write("legacy-region.json", decision | {"scope": {"region": "clasp"}})
        self.assertIn("requires exact whole-image approval",
                      self.edit("plan", status=2, spec=spec | {"base_approval": wrong})["error"])
        approved = self.write("legacy-whole.json", decision | {"scope": "whole-image"})
        self.assertEqual(self.edit("plan", spec=spec | {"base_approval": approved})["plan"]["base"]["approval"], approved)

    def test_promotion_registers_only_the_reviewed_fingerprints(self):
        index = runpy.run_path(str(SCRIPTS / "2d-sources.py"))
        opened = self.call(("--sources", "reopen"), self.base_revision)
        replacement = self.write("replacement.png", PNG(6, 4))
        evidence = self.write("evidence.md", b"reviewed evidence")
        registration = {"asset": "merchant", "revision": "v2", "status": "accepted", "target_use": "model",
                        "image": replacement["path"], "parent": "v1",
                        "inputs": [{"role": "edit-review", "path": evidence["path"]}]}
        expected = {"image": self.base["sha256"], "parent": opened["record_sha256"],
                    "inputs": {"edit-review": evidence["sha256"]}}
        with self.assertRaisesRegex(ValueError, "differ from the reviewed image"):
            index["register"](self.root.resolve(), registration, expected=expected)
        self.assertIn("Missing indexed revision", self.call(("--sources", "reopen"),
                      self.base_revision | {"revision": "v2"}, status=2)["error"])

    def test_broad_change_and_changed_pinned_inputs(self):
        plan = self.edit("plan", spec=self.spec | {"mode": "broad", "brief": "b2",
                         "change": {"previous_brief": "b1", "reason": "Palette study.", "properties": ["palette"]}})["file"]
        alternative = self.write("broad.png", PNG(6, 4))
        self.edit("compose", plan=plan, candidate=alternative)
        preview = self.edit("review", plan=plan)
        self.assertIn("visual-review", self.edit("review", plan=plan,
                      **self.approvals(preview, **{"property:palette": "fail"}))["blockers"])
        self.assertTrue(self.edit("review", plan=plan,
                        **self.approvals(preview, **{"property:palette": "pass"}))["promotable"])
        self.write("base.png", PNG(6, 4))
        self.assertIn("Ineligible indexed revision", self.edit("reopen", plan=plan, status=2)["error"])


    def test_batch(self):
        import os
        from unittest.mock import patch
        base = dict(self.base_revision, revision="approved")
        self.call(("--sources", "register"), base | dict(status="accepted", image="base.png", target_use="model"))
        approved = self.write("accepted", base | dict(kind="owner-approval", target_use="model",
                              image_sha256=self.base["sha256"], scope="whole-image"))
        names = ["ear", "fang", "clothing", "overlap"]
        specs, lanes = {}, {}

        def run(action, **kw):
            return self.call(("--provider-run",), dict(action=action, **kw))

        for i, name in enumerate(names):
            mask = self.gray(name+".png", {(i % 3, 0)})
            plan = self.edit("plan", edit=name, spec=dict(self.spec, base=base, change_request=name,
                             destination=dict(mask=mask), base_approval=approved))["file"]
            specs[name] = dict(provider=dict(id="fixture", routes=["masked-edit"], settings=[]),
                               prompt=name, images=[dict(role="base", file=self.base)], mask=mask,
                               repair_plan=plan, repair_adapter=self.adapter())
            lanes[name] = [run("preflight", spec=specs[name])["method"]]
            self.write(name+".output", PNG(5, 4, (([0, 0, 5, 4], [100+i, 60, 90, 255]),)))
        # One lock inside the proposed extent, another outside. Exercise both lane orders.
        self.base_revision = base
        self.spec.update(base=base, base_approval=approved)
        self.proposal("guarded")
        locks = dict(eye=[dict(rectangle=[1, 0, 1, 1])], ring=[dict(rectangle=[0, 0, 1, 1])])
        finding = self.write("guarded.json", dict(self.finding, current=[dict(rectangle=[1, 0, 3, 1])], intended=[]))
        permission = self.write("guarded-authority", dict(self.grant, locks=locks))
        proposal = dict(finding=finding, authority=permission, transition=[], context=[], holes=locks["eye"], moves=[])
        record = self.geometry_plan("guarded", proposal)
        plan = record["file"]
        accepted = self.exchange("guarded", plan, None, "accept")
        checked = self.exchange("guarded", plan, accepted, "accept")
        self.confirm("guarded", plan, checked, plan)
        specs["eye"] = dict(specs["ear"], prompt=self.spec["change_request"],
                            mask=record["plan"]["protection"]["mask"], repair_plan=plan)
        lanes["eye"] = [run("preflight", spec=specs["eye"])["method"]]
        command = self.root / "offline"
        command.write_text(f"#!{sys.executable}\n" + """
import json, sys, pathlib, time, shutil
job = json.load(sys.stdin)
lane = job["request"]["prompt"]
attempt = job["attempt"]
start = time.monotonic()
time.sleep(float(pathlib.Path(lane+".delay").read_text()))
out = job["output_directory"]+"/patch.png"
shutil.copyfile(lane+".output", out)
with open("runs","a") as log:
    print(json.dumps([attempt,start,time.monotonic()]), file=log)
print(json.dumps(dict(status="interrupted") if attempt=="a-clothing" else dict(status="succeeded",outputs=[out])))
""")
        command.chmod(0o700)
        outputs = []
        for prefix in ("a", "b"):
            grant = self.write(prefix, dict(kind="owner-generation-budget", operation=prefix, owner="fixture",
                               unit="credits", attempts=5, parallel=3, stop_after=2, units=5, per_attempt=1, lanes=lanes))
            def prepare(lane, previous=None):
                attempt = prefix+"-"+lane+("-2" if previous else "")
                row = run("prepare", attempt=attempt, spec=specs[lane],
                          operation=dict(authorization=grant, lane=lane, retry_of=previous))
                return dict(attempt=attempt, request_sha256=row["request_sha256"], output=0, context=[],
                            occlusion=[], lighting=[], semantic=[])
            jobs = {k: prepare(k) for k in names[:3]}
            if prefix == "a":
                guarded = prepare("eye")
                for lane in ("ear", "fang"):
                    for action in ("dispatch", "assemble"):
                        error = self.edit(action, jobs={lane: jobs[lane], "eye": guarded}, status=2)["error"]
                        self.assertIn("protected feature", error)
            with patch.dict(os.environ, SKILL_TREE_2D_PROVIDER_EXECUTABLE=str(command)):
                for key in ("lighting", "semantic", "occlusion"):
                    coupled = {k: dict(v, **{key: ["hand-holding-object"]}) for k, v in jobs.items()}
                    self.assertIn("joint", self.edit("dispatch", jobs=coupled, status=2)["error"])
                related = dict(jobs, ear=dict(jobs["ear"], context=[dict(rectangle=[1, 0, 1, 1])]))
                self.assertIn("joint", self.edit("dispatch", jobs=related, status=2)["error"])
                self.assertIn("Overlapping", self.edit("dispatch", jobs=dict(jobs, overlap=prepare("overlap")), status=2)["error"])
                for i, lane in enumerate(names[:3]):
                    (self.root / (lane+".delay")).write_text(str(.55 + .35*(i if prefix=="a" else 2-i)))
                first = self.edit("dispatch", jobs=jobs)["attempts"]
                runs = [json.loads(v) for v in (self.root/"runs").read_text().splitlines()][-3:]
                self.assertLess(max(v[1] for v in runs), min(v[2] for v in runs))
                self.assertEqual([v[0] for v in runs], [prefix+"-"+k for k in (names[:3] if prefix=="a" else names[2::-1])])
                if prefix == "a":
                    self.assertEqual(first["clothing"]["status"], "interrupted")
                    self.assertEqual(self.edit("dispatch", jobs=jobs)["attempts"], first)
                    proof = dict(kind="provider-reconciliation", dispatch=first["clothing"]["evidence"]["dispatch"],
                                 result=dict(status="failed", reference="verified offline"))
                    run("reconcile", attempt="a-clothing", request_sha256=jobs["clothing"]["request_sha256"],
                        evidence=self.write("settlement", proof))
                    self.edit("assemble", jobs=jobs, status=2)
                    jobs["clothing"] = prepare("clothing", "a-clothing")
                    second = self.edit("dispatch", jobs=jobs)["attempts"]
                    self.assertEqual(second["ear"], first["ear"])
                    self.assertEqual(self.edit("dispatch", jobs=jobs)["attempts"], second)
                    self.assertEqual(len((self.root/"runs").read_text().splitlines()), 4)
                    self.assertEqual(run("reopen", attempt="a-clothing")["status"], "failed")
            result = self.edit("assemble", jobs=jobs)
            outputs.append(self.rgba(result["candidate"]["path"]))
            self.assertEqual(outputs[-1][12:], self.rgba("base.png")[12:])
            self.assertEqual(outputs[-1][:12:4], bytes([100,101,102]))
            self.assertFalse(result["promotable"])
            self.edit("assemble", jobs=jobs, status=2, **self.approvals(result))
        self.assertEqual(outputs[0], outputs[1])
        ear = jobs["ear"]
        rejected = run("reject", attempt=ear["attempt"], request_sha256=ear["request_sha256"], reason="bad background")
        self.edit("assemble", jobs=jobs, status=2)
        ear["donor"] = self.write("reuse", dict(kind="owner-approval", scope={"region":"ear"}, parent=base,
            rejection=rejected["evidence"]["reject"], image=rejected["outcome"]["outputs"][0],
            mask=specs["ear"]["mask"], revision="v2"))
        result = self.edit("assemble", jobs=jobs)
        verdict = self.approvals(result, **{"property:interactions":"pass"})
        self.assertTrue(self.edit("assemble", jobs=jobs, **verdict)["promotable"])
        self.write("base.png", PNG(6,4))
        self.edit("assemble", jobs=jobs, status=2)


if __name__ == "__main__":
    unittest.main()
