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
