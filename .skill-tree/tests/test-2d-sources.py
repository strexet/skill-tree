"""Exercise the shared 2D entry point with portable revision fixtures."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"


class SourceTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        project = Path(workspace.name).resolve()
        self.root = project / "art"
        self.root.mkdir()
        self.package = project / "installed"
        self.package.mkdir()
        shutil.copyfile(SCRIPTS / "2d-workflow.py", self.package / "2d-workflow.py")
        if (SCRIPTS / "2d-sources.py").is_file():
            shutil.copyfile(SCRIPTS / "2d-sources.py", self.package / "2d-sources.py")
        for name in ("base", "master", "rejected", "edit", "color", "mask", "intermediate"):
            (self.root / (name + ".png")).write_bytes(name.encode())

    def cli(self, request, *args, error=None):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as payload:
            json.dump(request, payload)
            payload.flush()
            run = subprocess.run([sys.executable, "-B", str(self.package / "2d-workflow.py"), str(self.root),
                                  "--input", payload.name, *args], capture_output=True, text=True)
        if error:
            self.assertEqual(run.returncode, 2, run.stdout or run.stderr)
        else:
            self.assertEqual(run.returncode, 0, run.stdout or run.stderr)
        result = json.loads(run.stdout)
        if error:
            self.assertIn(error, result["error"])
        return result

    def make(self, revision, **changes):
        return {"asset": "merchant", "revision": revision, "target_use": "concept",
                "status": "working", "image": f"{revision}.png", **changes}

    def register(self, revision, **changes):
        return self.cli(self.make(revision, **changes), "--sources", "register")

    def reopen(self, **selection):
        return self.cli({"asset": "merchant", **selection}, "--sources", "reopen")

    def test_import_reopen_and_move_exact_inputs(self):
        base = self.register("base")
        reference = {"asset": "merchant", "revision": "base"}
        crop = {"name": "cheek", "frame": "top-left pixels", "origin": [4, 6], "size": [12, 14]}
        request = self.make("edit", parent="base", aliases=["Portrait"], prompt="Keep the coat.", inputs=[
            {"role": "pose", "path": "base.png", "source_revision": reference, "crop": crop, "mask": "mask.png"},
            {"role": "palette", "path": "color.png"},
            {"role": "intermediate", "path": "intermediate.png", "retain": True},
        ])
        registered = self.cli(request, "--sources", "register")
        self.assertEqual(registered, self.cli(request, "--sources", "register"))
        moved = self.root.with_name("moved")
        self.root.rename(moved)
        self.root = moved
        (self.root / "intermediate.png").unlink()
        reopened = self.reopen(alias="Portrait")
        self.assertTrue(reopened["reproducible"])
        self.assertEqual(registered, reopened)
        self.assertEqual(registered, self.cli(request, "--sources", "register"))
        changed = {**request, "prompt": "Replace the coat."}
        self.cli(changed, "--sources", "register", error="already exists")
        (self.root / "intermediate.png").write_bytes(b"replacement")
        self.cli(request, "--sources", "register", error="already exists")
        record = reopened["record"]
        self.assertEqual(record["parent"]["sha256"], base["record_sha256"])
        self.assertEqual(record["prompt"], "Keep the coat.")
        self.assertEqual([r["role"] for r in record["inputs"]], ["pose", "palette", "intermediate"])
        self.assertEqual(record["inputs"][0]["source_revision"]["sha256"], base["record_sha256"])
        self.assertEqual(record["inputs"][0]["crop"], crop)
        self.assertEqual(record["inputs"][0]["mask"]["sha256"], hashlib.sha256(b"mask").hexdigest())
        self.assertEqual((self.root / record["inputs"][2]["file"]["path"]).read_bytes(), b"intermediate")
        staged = self.cli({"asset": "merchant", "target_use": "concept", "operation": "edit",
                           "indexed_revision": "edit"}, "--save", "session.json")
        self.assertEqual(staged, self.cli({}, "--resume", "session.json"))
        self.assertEqual(staged["source_image"], "edit.png")
        self.assertEqual(staged["revision_inputs"], reopened)
        (self.root / "color.png").write_bytes(b"new color")
        bad = self.reopen(revision="edit")
        self.assertFalse(bad["reproducible"])
        self.assertIn("input 2 (palette)", bad["issues"][0])
        self.cli({}, "--resume", "session.json", error="Changed bytes for input 2 (palette)")

    def test_ambiguity_and_incomplete_historical_reopen(self):
        self.register("base", aliases=["Portrait"])
        self.register("edit", aliases=["Portrait"], inputs=[{"role": "intermediate", "missing": "Image 2"}])
        self.cli({"asset": "merchant", "alias": "Portrait"}, "--sources", "reopen", error="Ambiguous source alias")
        self.assertTrue(self.reopen(revision="base")["reproducible"])
        old = self.reopen(revision="edit")
        self.assertFalse(old["reproducible"])
        self.assertIn("Image 2", old["issues"][0])

    def test_rejected_review_and_working_restore_preserve_other_revisions(self):
        base = self.register("base")
        master = self.register("master", status="accepted")
        rejected = self.register("rejected", status="rejected", parent="base")
        (self.root / "rejected.png").write_bytes(b"a later iteration")
        self.assertEqual(self.reopen(revision="rejected"), rejected)
        self.assertEqual((self.root / rejected["record"]["image"]["path"]).read_bytes(), b"rejected")
        intent = {"asset": "merchant", "target_use": "concept", "indexed_revision": "rejected"}
        review = self.cli({**intent, "operation": "review"})
        self.assertEqual(review["revision_inputs"], rejected)
        self.cli({**intent, "operation": "edit"}, error="working_revision must be working or accepted")
        approval = {"kind": "owner-approval", "asset": "merchant", "target_use": "concept", "revision": "master",
                    "scope": "whole-image", "image_sha256": master["record"]["image"]["sha256"]}
        (self.root / "approval.json").write_text(json.dumps(approval), encoding="utf-8")
        restored = self.cli({**intent, "operation": "edit", "indexed_revision": "base", "master_revision": "master",
                             "revisions": {"master": {"image": "master.png", "status": "accepted"}},
                             "decisions": ["approval.json"]})
        self.assertEqual(restored["revision_inputs"], base)
        self.assertEqual(restored["session"]["master_revision"], "master")
        self.assertEqual(self.reopen(revision="master"), master)
        self.assertEqual(self.reopen(revision="rejected"), rejected)

    def test_review_can_reopen_verified_output_with_unavailable_inputs(self):
        rejected = self.register("rejected", status="rejected", inputs=[{"role": "donor", "path": "color.png"}])
        self.register("edit", inputs=[{"role": "donor", "path": "color.png"}])
        intent = {"asset": "merchant", "target_use": "concept", "indexed_revision": "rejected",
                  "operation": "review"}
        self.cli(intent, "--save", "review.json")
        (self.root / "rejected.png").write_bytes(b"next iteration")
        (self.root / "color.png").unlink()

        review = self.cli(intent)
        self.assertEqual(self.cli({}, "--resume", "review.json"), review)
        self.assertEqual((self.root / review["source_image"]).read_bytes(), b"rejected")
        self.assertEqual(review["revision_inputs"]["record_sha256"], rejected["record_sha256"])
        self.assertFalse(review["revision_inputs"]["reproducible"])
        self.assertEqual(review["revision_inputs"]["issues"], ["Missing input 1 (donor): color.png"])
        self.cli({**intent, "operation": "edit", "indexed_revision": "edit"}, error="Missing input 1 (donor)")

        (self.root / review["source_image"]).write_bytes(b"changed archived image")
        self.cli(intent, error="Indexed source image changed")

    def test_crop_rejects_replaced_source_and_checks_reference_after_registration(self):
        self.register("base")
        exact_source = {"asset": "merchant", "revision": "base"}
        crop = {"name": "collar", "frame": "top-left pixels", "origin": [1, 2], "size": [8, 8]}
        self.register("master", inputs=[{"role": "materialized crop", "path": "color.png",
                                         "source_revision": exact_source, "crop": crop}])
        (self.root / "base.png").write_bytes(b"a newer revision")
        self.cli(self.make("edit", inputs=[{"role": "collar source", "path": "base.png",
                                           "source_revision": exact_source, "crop": crop}]),
                 "--sources", "register", error="source revision for input 1 (collar source)")
        restored = self.reopen(revision="master")
        self.assertFalse(restored["reproducible"])
        self.assertIn("source revision for input 1 (materialized crop)", restored["issues"][0])

    def test_archived_source_rejects_reuse_of_overwritten_original_path(self):
        rejected = self.register("rejected", status="rejected")
        (self.root / "rejected.png").write_bytes(b"later edit")
        source = {"asset": "merchant", "revision": "rejected"}
        request = self.make("edit", inputs=[{"role": "local donor", "path": "rejected.png", "source_revision": source}])
        self.cli(request, "--sources", "register", error="Bytes differ from source revision for input 1 (local donor)")
        request["inputs"][0]["path"] = rejected["record"]["image"]["path"]
        self.assertTrue(self.cli(request, "--sources", "register")["reproducible"])

    def test_mask_only_records_source_revision_and_coordinates(self):
        base = self.register("base")
        source = {"asset": "merchant", "revision": "base"}
        masked = self.register("edit", inputs=[{"role": "repair", "path": "base.png", "mask": "mask.png",
                                                "source_revision": source}])
        self.assertEqual(masked["record"]["inputs"][0]["mask"]["origin"], [0, 0])
        self.assertEqual(masked["record"]["inputs"][0]["source_revision"]["sha256"], base["record_sha256"])
        self.cli(self.make("master", inputs=[{"role": "repair", "path": "base.png", "mask": "mask.png"}]),
                 "--sources", "register", error="Mask requires a source revision")

    def test_invalid_revision_leaves_the_asset_index_available(self):
        for invalid in (None, "", 42):
            self.cli({**self.make("base"), "revision": invalid}, "--sources", "register",
                     error="Missing or invalid revision")
        self.assertTrue(self.register("base")["reproducible"])
        self.assertEqual(self.reopen(revision="base")["record"]["revision"], "base")

    def test_conflicting_registrations_do_not_replace_original(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            # Both workers submit the same complete revision before any later edit.
            a, b = [future.result() for future in [pool.submit(self.register, "base") for _ in range(2)]]
        self.assertEqual(a, b)
        self.cli(self.make("base", image="edit.png"), "--sources", "register", error="already exists")
        self.assertEqual(self.reopen(revision="base"), a)

    def test_handoff_rejects_source_changed_after_index_verification(self):
        self.register("base")
        spec = importlib.util.spec_from_file_location("source_route", self.package / "2d-workflow.py")
        route = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(route)
        intent = {"asset": "merchant", "target_use": "concept", "operation": "edit", "indexed_revision": "base"}
        replacement_digest = hashlib.sha256(b"a different working image").hexdigest()
        with patch.object(route, "image_digest", return_value=replacement_digest):
            with self.assertRaisesRegex(ValueError, "Indexed source image changed"):
                route.route(self.root, intent)

    def test_interruption_before_publish_leaves_no_partial_revision(self):
        spec = importlib.util.spec_from_file_location("source_index", self.package / "2d-sources.py")
        index = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(index)
        request = self.make("edit", inputs=[{"role": "intermediate", "path": "intermediate.png", "retain": True}])
        with patch.object(index, "publish_record", side_effect=OSError("stop before publication")):
            with self.assertRaisesRegex(OSError, "stop before publication"):
                index.register(self.root, request)
        self.cli({"asset": "merchant", "revision": "edit"}, "--sources", "reopen", error="Missing indexed revision")
        self.assertTrue(self.cli(request, "--sources", "register")["reproducible"])


if __name__ == "__main__":
    unittest.main()
