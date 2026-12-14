#!/usr/bin/env python3
"""Exercise the 2D candidate gate and enforce independent owner and image checks."""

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
REGRESSION = runpy.run_path(str(SCRIPTS / "2d-regression.py"))
PNG = REGRESSION["fixture_image"]
CHUNK = REGRESSION["png_chunk"]


class ArtReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.write("base.png", PNG(4, 3))
        self.candidate = self.write("candidate.png", PNG(4, 3, (([1, 0, 3, 1], [190, 62, 18, 255]),)))
        rows = b"\x00\x00\xff\xff\x00" + bytes(10)
        mask = (b"\x89PNG\r\n\x1a\n" + CHUNK(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 8, 0, 0, 0, 0))
                + CHUNK(b"IDAT", zlib.compress(rows)) + CHUNK(b"IEND", b""))
        mask_pin = self.write("mask.png", mask)
        geometry = {"mode": "masked", "canvas": [4, 3], "mask": mask_pin}
        checked = self.run_cli("--pixels", geometry | {"action": "verify", "base": self.base, "export": self.candidate})
        self.request = {"mode": "strict", "asset": "merchant", "view": "front", "target_use": "model",
                        "brief": "b1", "revision": "v2", "base": self.base, "candidate": self.candidate,
                        "protection": geometry | {"scope_sha256": checked["scope_sha256"]}}

    def write(self, name, payload):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        (self.root / name).write_bytes(raw)
        return self.pin(name)

    def pin(self, name):
        return {"path": name, "sha256": hashlib.sha256((self.root / name).read_bytes()).hexdigest()}

    def run_cli(self, flag, payload, output=None):
        self.write("request.json", payload)
        args = [sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root),
                flag, "--input", str(self.root / "request.json")]
        if output:
            args += ["--save", output]
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def reviewed(self, request, checks=None, approval="whole-image"):
        undecided = self.run_cli("--review-art", request)
        proof = {"kind": "2d-visual-verdict", **undecided["identity"],
                 "checks": {key: "pass" for key in ["target", "seam", "neighbors", "full-frame", "thumbnail"]},
                 "evidence": [self.write("panel.md", b"# Visual panels\n") | {"anchor": "visual-panels"}]}
        if checks:
            proof["checks"].update(checks)
        decision = {key: request[key] for key in ("asset", "target_use", "revision", "brief")}
        decision.update(kind="owner-approval", image_sha256=request["candidate"]["sha256"], scope=approval)
        return request | {"visual": self.write("visual.json", proof), "approval": self.write("owner.json", decision)}

    def test_promotion_requires_independent_visual_and_owner_records(self):
        missing = self.run_cli("--review-art", self.request)
        self.assertEqual(missing["pixel_protection"]["status"], "passed")
        self.assertEqual(missing["files"]["status"], "passed")
        self.assertEqual(set(missing["blockers"]), {"visual-review", "owner-whole-image-approval"})
        reviewed = self.reviewed(self.request)
        accepted = self.run_cli("--review-art", reviewed)
        self.assertTrue(accepted["promotable"])
        self.assertEqual(accepted["next_base"], self.candidate)
        wrong = self.write("wrong-owner.json", {"kind": "owner-approval", "asset": "merchant",
                                                "target_use": "model", "revision": "v2", "brief": "earlier",
                                                "image_sha256": self.candidate["sha256"], "scope": "whole-image"})
        blocked = self.run_cli("--review-art", reviewed | {"approval": wrong})
        self.assertFalse(blocked["promotable"])
        self.assertEqual(blocked["next_base"], self.base)
        self.assertEqual(blocked["approval"]["status"], "scope-mismatch")

    def test_rejects_spill_visible_seam_and_unchanged_target(self):
        seam = self.run_cli("--review-art", self.reviewed(self.request, {"seam": "fail"}, {"region": "eyes"}))
        self.assertIn("visual-review", seam["blockers"])
        self.assertEqual(seam["donor"], {"image": self.candidate, "region": "eyes"})
        spill = self.write("spill.png", PNG(4, 3, (([0, 2, 1, 3], [220, 90, 71, 0]),)))
        rejected = self.run_cli("--review-art", self.reviewed(self.request | {"candidate": spill}))
        self.assertIn("pixel-protection", rejected["blockers"])
        self.assertEqual(rejected["candidate"], spill)
        self.assertEqual(rejected["next_base"], self.base)
        self.assertIn("unchanged-candidate",
                      self.run_cli("--review-art", self.reviewed(self.request | {"candidate": self.base}))["blockers"])

    def test_reopened_fix_blocks_a_protected_edit(self):
        prior = {"id": "ornament", "asset": "merchant", "view": "front", "region": "collar", "severity": "blocking",
                 "brief": "b1", "before": self.candidate, "after": self.base,
                 "check": {"kind": "exact-region", "rectangle": [1, 0, 2, 1]}}
        self.run_cli("--findings", {"scope": {"asset": "merchant", "view": "front"}, "brief": "b1",
                                    "candidate": self.base, "new": [prior]}, "prior.json")
        blocked = self.run_cli("--review-art", self.reviewed(self.request | {"findings": {"prior": self.pin("prior.json")}}))
        self.assertEqual(blocked["pixel_protection"]["status"], "passed")
        self.assertEqual(blocked["findings"]["findings"][0]["state"], "reopened")
        self.assertEqual(blocked["blockers"], ["visual-regressions"])

    def test_broad_change_requires_property_result(self):
        broad = {key: value for key, value in self.request.items() if key != "protection"}
        broad.update(mode="broad", brief="b2", change={"previous_brief": "b1", "properties": ["palette"],
                                                        "reason": "Approved palette study."})
        reviewed = self.reviewed(broad, {"property:palette": "pass"})
        self.assertTrue(self.run_cli("--review-art", reviewed)["promotable"])
        reviewed = self.reviewed(broad, {"property:palette": "fail"})
        self.assertIn("visual-review", self.run_cli("--review-art", reviewed)["blockers"])


if __name__ == "__main__":
    unittest.main()
