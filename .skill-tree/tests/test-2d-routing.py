"""Exercise the shared image workflow through the standalone command."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "common/scripts/2d-workflow.py"


class RoutingTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.intent = {"asset": "merchant", "target_use": "character art"}
        for name in ("master.png", "base.png", "donor.png", "Final.png"):
            (self.root / name).write_bytes(b"fixture image")
        self.revisions = {
            "master": {"image": "master.png", "status": "accepted"},
            "v8": {"image": "base.png", "status": "working"},
            "v9": {"image": "donor.png", "status": "working"},
            "new": {"image": "Final.png", "status": "proposed"},
            "retry": {"image": "Final.png", "status": "rejected"},
        }

    def cli(self, request, *args, error=None):
        request_file = self.root / "request.json"
        request_file.write_text(json.dumps(request), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(self.root), "--input", str(request_file), *args],
            capture_output=True, text=True, check=False,
        )
        self.assertTrue(result.stdout, result.stderr)
        response = json.loads(result.stdout)
        if error:
            self.assertEqual(result.returncode, 2, response)
            self.assertIn(error, response["error"])
        else:
            self.assertEqual(result.returncode, 0, response)
        return response

    def decision(self, filename, revision, scope):
        image = self.root / self.revisions[revision]["image"]
        evidence = {**self.intent, "kind": "owner-approval", "revision": revision, "scope": scope,
                    "image_sha256": hashlib.sha256(image.read_bytes()).hexdigest()}
        (self.root / filename).write_text(json.dumps(evidence), encoding="utf-8")
        return filename

    def test_coordinator_and_focused_routes_share_dispatch(self):
        self.assertEqual(self.cli({**self.intent, "operation": "create", "brief": "A merchant"})["next_input"], None)
        for operation, next_input in (("stylize", "style_direction"), ("edit", "change_request"), ("review", "review_criteria")):
            request = {**self.intent, "source_image": "base.png"}
            focused = self.cli(request, "--operation", operation)
            coordinator = self.cli({**request, "operation": operation})
            self.assertEqual(focused, coordinator)
            intent = focused["session"]
            self.assertEqual((intent["asset"], intent["target_use"], intent["operation"]), ("merchant", "character art", operation))
            self.assertEqual(focused["next_input"], next_input)
        self.cli({**self.intent, "operation": "edit"}, error="source_image or working_revision")
        self.cli({**self.intent, "operation": "edit"}, "--operation", "review", error="operation")

    def test_resume_keeps_working_base_separate_from_master_and_donor(self):
        approval = self.decision("full.json", "master", "whole-image")
        donor = self.decision("face.json", "v9", {"region": "eyes-and-cheeks"})
        request = {
            **self.intent, "operation": "edit", "revisions": self.revisions, "working_revision": "v8",
            "decisions": [approval, donor], "master_revision": "master",
            "donor": {"revision": "v9", "region": "eyes-and-cheeks"},
        }
        first = self.cli(request, "--save", "session.json")
        later = self.cli({}, "--resume", "session.json")
        self.assertEqual(first, later)
        self.assertEqual(later["source_image"], "base.png")
        self.assertEqual(later["session"]["revisions"], self.revisions)
        self.assertEqual(later["session"]["master_revision"], "master")
        self.assertEqual(later["session"]["donor"], request["donor"])
        self.assertEqual(later["session"]["decisions"], ["full.json", "face.json"])
        self.cli({"asset": "other"}, "--resume", "session.json", error="asset")
        self.cli({}, "--resume", "session.json", "--operation", "review", error="operation")
        self.cli(request, "--save", "session.json")
        self.cli({**request, "change_request": "change"}, "--save", "session.json", error="already exists")

    def test_resume_rejects_replaced_working_image_at_the_same_path(self):
        request = {**self.intent, "operation": "edit", "revisions": {"v8": self.revisions["v8"]}, "working_revision": "v8"}
        self.cli(request, "--save", "working.json")
        (self.root / "base.png").write_bytes(b"a different working image")
        self.cli({}, "--resume", "working.json", error="Saved source image changed")

    def test_active_approved_image_requires_one_consistent_digest(self):
        spec = importlib.util.spec_from_file_location("art_route", SCRIPT)
        art_route = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(art_route)
        approval = self.decision("full.json", "master", "whole-image")
        request = {
            **self.intent, "operation": "edit", "revisions": self.revisions,
            "working_revision": "master", "master_revision": "master", "decisions": [approval],
        }
        approved = hashlib.sha256((self.root / "master.png").read_bytes()).hexdigest()
        replacement = hashlib.sha256(b"a different source image").hexdigest()
        with patch.object(art_route, "image_digest", side_effect=[approved, replacement]):
            with self.assertRaisesRegex(ValueError, "Approved source image changed"):
                art_route.route(self.root.resolve(), request)

    def test_whole_image_and_region_decisions_do_not_transfer_authority(self):
        approval = self.decision("full.json", "master", "whole-image")
        donor = self.decision("face.json", "v9", {"region": "eyes"})
        request = {**self.intent, "operation": "review", "working_revision": "v8", "revisions": self.revisions, "decisions": [approval, donor]}
        for revision in ("new", "retry", "v8", "v9"):
            with self.subTest(revision=revision):
                self.cli({**request, "master_revision": revision, "review_criteria": "full review complete"}, error="whole-image approval")
        self.cli({**request, "donor": {"revision": "v9", "region": "coat"}}, error="region approval")
        first = self.cli({**request, "master_revision": "master"}, "--save", "stable.json")
        self.assertEqual(first["session"]["master_revision"], "master")
        self.decision("full.json", "v9", "whole-image")
        self.cli({}, "--resume", "stable.json", error="approval")


if __name__ == "__main__":
    unittest.main()
