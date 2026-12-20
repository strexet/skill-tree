#!/usr/bin/env python3
"""Exercise focused 2D brief, exact source and prompt handoffs."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROUTER = Path(__file__).resolve().parents[1] / "common/scripts/2d-workflow.py"


class BriefTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.intent = {"asset": "merchant", "target_use": "model-reference"}
        self.direction = {"subject": "merchant", "scene": "stands at the counter", "composition": "full body",
                          "camera": "front orthographic", "size": [1122, 1402], "priorities": ["clear silhouette"]}
        self.request_file = self.root / "brief-request.json"

    def run_brief(self, payload, *flags, expected=0):
        self.request_file.write_text(json.dumps(payload))
        result = subprocess.run([sys.executable, str(ROUTER), str(self.root), "--brief", "--input",
                                 str(self.request_file), *flags], text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def pins(self, key, status, scope=None):
        image = f"{key}.png"
        content = key.encode()
        (self.root / image).write_bytes(content)
        if scope:
            record = {"kind": "owner-approval", **self.intent, "revision": key,
                      "image_sha256": hashlib.sha256(content).hexdigest(), "scope": scope}
            (self.root / f"{key}-approval.json").write_text(json.dumps(record))
        return {"image": image, "status": status}

    def fixture_edit(self):
        revisions = {
            "rev2": self.pins("rev2", "accepted", "whole-image"),
            "v8": self.pins("v8", "working"),
            "v9": self.pins("v9", "proposed", {"region": "eyes and cheek locks"}),
        }
        intent = self.intent | {"revisions": revisions, "working_revision": "v8", "master_revision": "rev2",
                                "donor": {"revision": "v9", "region": "eyes and cheek locks"},
                                "change_request": "Repair eyes and cheek locks",
                                "decisions": ["rev2-approval.json", "v9-approval.json"]}
        return {"intent": intent, "direction": self.direction, "revision": "edit-1",
                "references": [{"role": "material", "revision": "rev2"}, {"role": "base"},
                               {"role": "donor", "revision": "v9", "region": "eyes and cheek locks"}],
                "scope": {"allowed": ["eyes and cheek locks"], "protected": ["collar", "scales", "chest"],
                          "criterion": "Iris color matches the reference and the cheek locks retain their shape."}}

    def subject_request(self, names):
        from runpy import run_path
        fixture = run_path(str(ROUTER.with_name("2d-regression.py")))["fixture_image"]
        raw = fixture(8, 8)
        (self.root / "subject.png").write_bytes(raw)
        rows = [dict(trait=k, value=v, region=[1, 0, 3, 4], side="none", visibility="visible",
                     confidence="high", importance=3, kind="identity", adaptation="round the outline")
                for k, v in names.items()]
        view = dict(image_sha256=hashlib.sha256(raw).hexdigest(), view="front",
                    orientation="normal", observations=rows)
        return dict(intent=dict(self.intent, operation="create"), revision="b1", direction=self.direction,
                    references=[dict(role="subject", path="subject.png")],
                    scope=dict(criterion="Keep the distinctive outline."), likeness=dict(views=[view]))

    def test_subject_profile_and_reopen(self):
        request = self.subject_request(dict(ear="folded tip", fang="single tooth", markings="uneven stripes",
                                            gaze="half closed", light="blue rim"))
        rows = request["likeness"]["views"][0]["observations"]
        rows[0]["side"] = "left"
        rows[3]["kind"], rows[4]["kind"] = "expression", "lighting"
        request["likeness"]["owner_cues"] = {"fang": "single tooth"}
        brief = self.run_brief(request, "--operation", "create", "--save", "inspected.json")
        self.assertTrue(brief["ready"])
        profile = brief["subject_profile"]
        self.assertEqual(profile["mode"], "recognizable")
        self.assertEqual(profile["traits"][0]["trait"], "fang")
        self.assertEqual([r["trait"] for r in profile["traits"] if r["required"]], ["fang", "ear", "markings"])
        self.assertNotIn("blue rim", brief["draft_prompt"])
        self.assertIn("subject left", brief["draft_prompt"])
        self.assertEqual(self.run_brief({}, "--resume", "inspected.json"), brief)
        (self.root / "subject.png").write_bytes(b"replaced")
        self.run_brief({}, "--resume", "inspected.json", expected=2)

    def test_subject_inspection_modes_and_conflicts(self):
        request = self.subject_request(dict(neck="short", shoulders="sloping", closure="ceramic",
                                            label="octagonal", vane="off-center notch"))
        rows = request["likeness"]["views"][0]["observations"]
        rows[0]["importance"], rows[1]["importance"], rows[2]["importance"] = 1, 2, 4
        for mode, count in [("loose", 1), ("recognizable", 3), ("close", 4), ("faithful", 5)]:
            request["likeness"]["mode"] = mode
            profile = self.run_brief(request)["subject_profile"]
            self.assertEqual(sum(r["required"] for r in profile["traits"]), count)
        draft = self.run_brief(dict(request, likeness={}))
        self.assertFalse(draft["ready"])
        self.assertEqual(draft["subject_profile"]["images"][0]["size"], [8, 8])
        request["likeness"]["owner_cues"] = {"closure": "cork"}
        self.assertFalse(self.run_brief(request)["ready"])
        rows[0]["region"] = [7, 1, 3, 4]
        self.run_brief(request, expected=2)

    def test_subject_roles_at_provider_entry(self):
        request = self.subject_request(dict(ear="folded"))
        brief = self.run_brief(request, "--save", "inspected.json")

        def pin(name):
            return dict(path=name, sha256=hashlib.sha256((self.root / name).read_bytes()).hexdigest())

        def prepare(role, status):
            spec = dict(provider=dict(id="fixture", routes=["image-conditioned"], settings=[]),
                        prompt=brief["draft_prompt"], brief=pin("inspected.json"),
                        images=[dict(role=role, file=pin("subject.png"))])
            self.request_file.write_text(json.dumps(dict(action="prepare", attempt="test", spec=spec)))
            result = subprocess.run([sys.executable, str(ROUTER), str(self.root), "--provider-run",
                                     "--input", str(self.request_file)], text=True, capture_output=True)
            self.assertEqual(result.returncode, status, result.stdout + result.stderr)
            return json.loads(result.stdout)
        self.assertIn("error", prepare("style", 2))
        self.assertEqual(prepare("subject", 0)["request"]["images"][0]["role"], "subject")

    def test_unavailable_canon_source_blocks_only_established_properties(self):
        request = self.subject_request(dict(material="felt", ear="folded"))
        request["canon"] = dict(work="boat", period="sail", subject=dict(kind="character", id="merchant"),
                                properties=["material", "ear"], records=["facts.json"])
        fact = dict(property="material", value="brass", authority="accepted", decision="brass",
                    source=dict(asset="merchant", revision="missing"))
        (self.root / "facts.json").write_text(json.dumps(dict(kind="project-visual-facts", work="boat",
                                                              revision="r1", facts=[fact])))
        brief = self.run_brief(request)
        self.assertFalse(brief["ready"])
        self.assertTrue(any("material" in q for q in brief["questions"]))
        self.assertNotIn("felt", brief["draft_prompt"])
        self.assertIn("folded", brief["draft_prompt"])

    def test_multiple_subject_views_and_canon(self):
        request = self.subject_request(dict(ear="folded", eye="green", fang="visible", material="felt"))
        view = request["likeness"]["views"][0]
        rows = view["observations"]
        rows[0]["side"], rows[2]["visibility"] = "left", "occluded"
        view["orientation"] = "mirrored"
        other = json.loads(json.dumps(view))
        other["view"] = "profile"
        other["observations"][1]["value"] = "blue"
        request["likeness"]["views"].append(other)
        request["references"] *= 2
        request["canon"] = dict(work="boat", period="sail", subject=dict(kind="character", id="merchant"),
                                properties=["material"], records=["facts.json"])
        (self.root / "facts.json").write_text(json.dumps(dict(kind="project-visual-facts", work="boat",
            revision="r1", facts=[dict(property="material", value="brass", authority="accepted", decision="d1")])))
        brief = self.run_brief(request)
        traits = {r["trait"]: r["status"] for r in brief["subject_profile"]["traits"]}
        self.assertEqual(traits, dict(ear="unverified", eye="conflict", fang="unverified", material="canon-conflict"))
        self.assertFalse(brief["ready"])
        self.assertIn("brass", brief["draft_prompt"])
        self.assertNotIn("felt", brief["draft_prompt"])

    def test_text_only_with_resolved_canon(self):
        context = {"work": "boat", "period": "sail", "subject": {"kind": "character", "id": "merchant"},
                   "properties": ["material"], "records": ["visual.json"]}
        (self.root / "visual.json").write_text(json.dumps({"kind": "project-visual-facts", "work": "boat", "revision": "r1",
            "facts": [{"property": "material", "value": "brass", "authority": "accepted", "decision": "brass-1"}]}))
        request = {"intent": self.intent, "direction": self.direction, "revision": "b1", "canon": context,
                   "scope": {"criterion": "A full-body front view shows both hands at rest."}}
        brief = self.run_brief(request, "--operation", "create")
        self.assertTrue(brief["ready"])
        self.assertEqual(brief["direction"], self.direction)
        self.assertEqual(brief["reference_status"], "intentionally-unspecified")
        self.assertEqual(brief["intent"]["target_use"], "model-reference")
        self.assertIn('Canon material: "brass"', brief["draft_prompt"])
        self.assertIn("1122 × 1402 pixels", brief["draft_prompt"])

    def test_edit_source_roles_and_reopen_older_scope(self):
        request = self.fixture_edit()
        (self.root / "face-markup.png").write_bytes(b"markup")
        request["references"].append({"role": "annotation", "path": "face-markup.png", "region": "marked eyelids"})
        first = self.run_brief(request, "--operation", "edit", "--save", "brief-1.json")
        self.assertTrue(first["ready"])
        self.assertEqual([item["role"] for item in first["references"]], ["material", "base", "donor", "annotation"])
        self.assertEqual([item.get("revision") for item in first["references"][:3]], ["rev2", "v8", "v9"])
        for item in first["references"]:
            self.assertEqual(item["sha256"], hashlib.sha256((self.root / item["path"]).read_bytes()).hexdigest())
        self.assertEqual(first["scope"]["protected"], ["collar", "scales", "chest"])
        self.assertIn("Donor reference: v9, region eyes and cheek locks", first["draft_prompt"])
        self.assertIn("Target locator: marked eyelids", first["draft_prompt"])
        self.assertNotIn("face-markup.png", first["draft_prompt"])
        second_request = request | {"previous": "brief-1.json", "revision": "edit-2",
                                    "scope": request["scope"] | {"protected": ["collar", "linen"]}}
        second = self.run_brief(second_request, "--operation", "edit", "--save", "brief-2.json")
        self.assertEqual(second["previous"]["revision"], "edit-1")
        self.assertNotEqual(second["draft_prompt"], first["draft_prompt"])
        self.assertEqual(self.run_brief({}, "--operation", "edit", "--resume", "brief-1.json"), first)
        (self.root / "face-markup.png").write_bytes(b"changed")
        self.assertIn("inputs or evidence changed",
                      self.run_brief({}, "--resume", "brief-1.json", expected=2)["error"])

    def test_underspecified_tattoo_keeps_the_rest_of_the_brief(self):
        request = self.fixture_edit()
        request["scope"] = {"property": "forearm tattoo", "allowed": ["tattoo"],
                            "protected": ["eyes", "scales"]}
        request["intent"]["change_request"] = "Fix the tattoo"
        brief = self.run_brief(request, "--operation", "edit")
        self.assertFalse(brief["ready"])
        self.assertEqual(brief["questions"], ["What observable outcome confirms the requested work on forearm tattoo?"])
        self.assertEqual(brief["scope"]["protected"], ["eyes", "scales"])
        self.assertEqual(brief["route"]["source_image"], "v8.png")

    def test_canon_matches_the_selected_subject_or_an_explicit_variant_binding(self):
        request = self.fixture_edit()
        (self.root / "visual.json").write_text(json.dumps({
            "kind": "project-visual-facts", "work": "boat", "revision": "captain-r1",
            "facts": [{"property": "material", "value": "copper", "authority": "accepted",
                       "decision": "captain-only", "scope": {"subject": {"kind": "character", "id": "captain"}}}],
        }))
        request["canon"] = {"work": "boat", "period": "sail", "subject": {"kind": "character", "id": "captain"},
                            "properties": ["material"], "records": ["visual.json"]}
        error = self.run_brief(request, "--operation", "edit", expected=2)
        self.assertIn("Canon subject must match", error["error"])
        request = {"intent": self.intent | {"asset": "captain-neutral"}, "direction": self.direction | {
            "subject": "captain-neutral", "canon_subject": {"kind": "character", "id": "captain"}},
            "revision": "neutral-1", "canon": request["canon"], "scope": {"criterion": "Both hands are visible."}}
        self.assertIn('Canon material: "copper"', self.run_brief(request, "--operation", "create")["draft_prompt"])

    def test_edit_requires_an_explicit_requested_change(self):
        request = self.fixture_edit()
        del request["intent"]["change_request"]
        brief = self.run_brief(request, "--operation", "edit")
        self.assertEqual(brief["route"]["next_input"], "change_request")
        self.assertFalse(brief["ready"])
        self.assertEqual(brief["questions"], ["What change should the edit make?"])


if __name__ == "__main__":
    unittest.main()
