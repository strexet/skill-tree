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

    def run_cli(self, flag, payload, output=None, expected=0):
        self.write("request.json", payload)
        args = [sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root),
                flag, "--input", str(self.root / "request.json")]
        if output:
            args += ["--save", output]
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def reviewed(self, request, checks_override=None, approval="whole-image"):
        undecided = self.run_cli("--review-art", request)
        checks = dict.fromkeys(["target", "seam", "neighbors", "full-frame", "thumbnail"], "pass")
        checks.update(checks_override or {})
        notes = {"target": "Clasp is visible", "seam": "No dark fringe around clasp",
                 "neighbors": "Collar folds remain intact", "full-frame": "Original framing remains intact",
                 "thumbnail": "Clasp silhouette reads at icon size", "property:palette": "Collar uses the new hue"}
        rows = {key: dict(check=key, result=value, observation=notes[key]) for key, value in checks.items()}
        panel = self.write("panel.json", dict(identity=undecided["identity"], panels=rows))
        proof = {"kind": "2d-visual-verdict", **undecided["identity"], "checks": checks, "evidence": [panel]}
        decision = {key: value for key, value in undecided["identity"].items() if key != "candidate_sha256"}
        decision.update(kind="owner-approval", image_sha256=request["candidate"]["sha256"], scope=approval)
        return request | {"visual": self.write("visual.json", proof), "approval": self.write("owner.json", decision)}

    def analysis(self):
        def region(x, source="candidate", depends=None):
            return dict(source=source, box=[x, 20, 6, 8], context=2, depends=depends or [],
                        question=f"Inspect the contour near {x}", risk="routine")
        inputs = dict(asset="cat", scope="portrait", view="front", target_use="card", model="fixture",
                      prompt="Retain asymmetry", candidate=self.write("first.png", PNG(96, 64)),
                      reference=self.write("source.png", PNG(72, 64)), mask=None,
                      regions=dict(source=region(12, "reference"), ear=region(10, depends=["source"]),
                                   fang=region(45, depends=["source"]), lip=region(66, depends=["fang"])))
        result = self.run_cli("--review-art", dict(action="prepare-observations", inputs=inputs))
        notes = {k: dict(signature=v, verified=True, observation="Inspected the contour of "+k)
                 for k, v in result["signatures"].items()}
        prior = dict(kind="region-observations", inputs=inputs, observations=notes, reviewer="fixture")
        return inputs, prior

    def test_overlapping_observations_cannot_swap_names(self):
        inputs, previous = self.analysis()
        inputs["regions"]["lip"] = inputs["regions"]["fang"].copy()
        request = dict(action="prepare-observations", inputs=inputs)
        keys = self.run_cli("--review-art", request)["signatures"]
        self.assertNotEqual(keys["fang"], keys["lip"])
        previous["observations"]["lip"] = previous["observations"]["fang"]
        request["prior"] = self.write("substitution", previous)
        self.assertIn("substituted", self.run_cli("--review-art", request, expected=2)["error"])

    def test_scoped_reuse(self):
        inputs, previous = self.analysis()
        prior = self.write("notes", previous)
        request = dict(action="prepare-observations", inputs=inputs, prior=prior)
        identical = self.run_cli("--review-art", request)
        self.assertEqual(identical["adaptive"]["planned_calls"], 0)
        changed = self.write("next.png", PNG(96, 64, [([44, 21, 45, 22], [8, 24, 90, 225])]))
        result = self.run_cli("--review-art", dict(request, inputs=dict(inputs, candidate=changed)))
        self.assertEqual(set(result["reused"]), {"source", "ear"})
        self.assertEqual(result["required"], ["fang", "lip"])
        self.assertFalse(result["promotable"])
        self.assertIsNone(result["adaptive"]["tokens"])
        self.assertLess(result["adaptive"]["total_bytes"], result["full"]["total_bytes"])
        self.assertEqual(result["adaptive"]["planned_calls"], 1)
        self.assertIn("full-frame", result["fresh_checks"])
        self.assertEqual(len(result["adaptive"]["request"]["crops"]), 2)
        for key in ("view", "model", "prompt", "scope", "target_use"):
            altered = self.run_cli("--review-art", dict(request, inputs=dict(inputs, **{key: "new"})))
            self.assertFalse(altered["reused"])
        mask = b"\x89PNG\r\n\x1a\n" + CHUNK(b"IHDR", struct.pack(">IIBBBBB", 96, 64, 8, 0, 0, 0, 0))
        data = b"\x00\xff" + bytes(97 * 64 - 2)
        pin = self.write("new-mask.png", mask + CHUNK(b"IDAT", zlib.compress(data)) + CHUNK(b"IEND", b""))
        self.assertFalse(self.run_cli("--review-art", dict(request, inputs=dict(inputs, mask=pin)))["reused"])
        inputs["regions"]["ear"]["risk"] = "ambiguous"
        result = self.run_cli("--review-art", request)
        self.assertEqual(result["independent"], ["ear"])
        self.assertEqual(result["adaptive"]["planned_calls"], 2)

    def test_observation_dependencies_and_untrusted_evidence(self):
        inputs, previous = self.analysis()
        previous["observations"]["fang"]["verified"] = False
        request = dict(action="prepare-observations", inputs=inputs, prior=self.write("notes", previous))
        self.assertEqual(self.run_cli("--review-art", request)["required"], ["fang", "lip"])
        inputs["regions"]["fang"]["depends"] = ["lip"]
        self.run_cli("--review-art", request, expected=2)
        inputs["regions"]["fang"]["depends"] = ["source"]
        previous["observations"]["ear"]["signature"] = "forged"
        self.run_cli("--review-art", dict(request, prior=self.write("forged", previous)), expected=2)
        self.run_cli("--review-art", dict(request, prior=self.write("approval", dict(kind="owner-approval"))), expected=2)
        self.write("source.png", PNG(72, 64, [([0, 0, 1, 1], [0, 0, 0, 0])]))
        self.run_cli("--review-art", request, expected=2)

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

    def test_review_pins_nested_evidence_and_routes_rejected_donor_region(self):
        scoped = self.reviewed(self.request, approval={"region": "clasp"})
        result = self.run_cli("--review-art", scoped)
        self.assertEqual(result["donor"]["region"], "clasp")
        route = {"asset": "merchant", "target_use": "model", "operation": "edit", "change_request": "Repair clasp",
                 "revisions": {"v1": {"image": "base.png", "status": "working"},
                               "v2": {"image": "candidate.png", "status": "rejected"}},
                 "working_revision": "v1", "donor": {"revision": "v2", "region": "clasp"}, "decisions": ["owner.json"]}
        self.assertEqual(self.run_cli("--operation=edit", route)["source_image"], "base.png")
        self.assertIn("must be working or accepted",
                      self.run_cli("--operation=edit", route | {"working_revision": "v2"}, expected=2)["error"])
        self.assertIn("whole-image approval",
                      self.run_cli("--operation=edit", route | {"master_revision": "v2"}, expected=2)["error"])
        self.write("panel.json", b"# Visual panels\nChanged evidence")
        self.assertIn("Changed bytes for review panel", self.run_cli("--review-art", scoped, expected=2)["error"])
        visual = json.loads((self.root / "visual.json").read_text())
        visual["evidence"][0].pop("sha256")
        missing = scoped | {"visual": self.write("visual.json", visual)}
        self.assertIn("exact file pin", self.run_cli("--review-art", missing, expected=2)["error"])

    def test_reject_unbound_and_swapped_panel_reports(self):
        scoped = self.reviewed(self.request)
        proof = json.loads((self.root / "visual.json").read_text())
        panel = json.loads((self.root / "panel.json").read_text())
        rows = panel["panels"]
        for invalid in [b"  ", {}, dict(panel, identity=dict(panel["identity"], scope_sha256="0"*64)),
                        dict(panel, panels={k: v for k, v in rows.items() if k != "thumbnail"}),
                        dict(panel, panels=dict(rows, seam=rows["target"], target=rows["seam"])),
                        *[dict(panel, panels=dict(rows, seam=dict(rows["seam"], observation=note)))
                          for note in ("  ", "pass", rows["target"]["observation"])]]:
            bad = dict(proof, evidence=[self.write("bad.json", invalid)])
            self.run_cli("--review-art", dict(scoped, visual=self.write("bad-review.json", bad)), expected=2)
        reports = [self.write(key+".json", dict(panel, panels={key: row})) for key, row in rows.items()]
        for pins, status in [(reports, 0), (reports + [reports[0]], 2)]:
            check = dict(proof, evidence=pins)
            response = self.run_cli("--review-art", dict(scoped, visual=self.write("split.json", check)), expected=status)
            if not status:
                self.assertEqual(set(response["visual"]["observations"]), set(rows))
                self.assertTrue(response["promotable"])

    def test_duplicate_fields_cannot_hide_a_failure(self):
        scoped = self.reviewed(self.request)
        proof = (self.root / "visual.json").read_bytes()
        panel = (self.root / "panel.json").read_bytes()
        for raw, field in [(proof, b'"seam":'), (panel, b'"seam":'), (panel, b'"result":')]:
            conflict = raw.replace(field, field + b' "fail", ' + field, 1)
            self.assertNotEqual(raw, conflict)
            if raw == panel:
                conflict = dict(json.loads(proof), evidence=[self.write("conflict.json", conflict)])
            request = dict(scoped, visual=self.write("conflict-verdict.json", conflict))
            self.assertIn("Duplicate field", self.run_cli("--review-art", request, expected=2)["error"])

    def test_expanded_canvas_uses_the_verified_regression_offset(self):
        prior = {"id": "clasp", "asset": "merchant", "view": "front", "region": "collar", "severity": "blocking",
                 "brief": "b1", "before": self.candidate, "after": self.base,
                 "check": {"kind": "exact-region", "rectangle": [1, 0, 2, 1]}}
        self.run_cli("--findings", {"scope": {"asset": "merchant", "view": "front"}, "brief": "b1",
                                    "candidate": self.base, "new": [prior]}, "prior.json")
        changes = [([x + 1, y + 1, x + 2, y + 2], [18 + x, 51 + y, 110, 255])
                   for y in range(3) for x in range(4)]
        expanded = self.write("expanded.png", PNG(6, 5, changes))
        geometry = {"mode": "expand", "canvas": [6, 5], "base_offset": [1, 1]}
        checked = self.run_cli("--pixels", geometry | {"action": "verify", "base": self.base, "export": expanded})
        request = self.request | {"candidate": expanded, "protection": geometry | {"scope_sha256": checked["scope_sha256"]},
                                  "findings": {"prior": self.pin("prior.json")}}
        accepted = self.run_cli("--review-art", self.reviewed(request))
        self.assertTrue(accepted["promotable"])
        self.assertEqual(accepted["findings"]["findings"][0]["comparison_offset"], [1, 1])
        self.assertEqual(accepted["findings"]["findings"][0]["state"], "fixed")
        unrelated = self.request | {"base": self.candidate, "findings": {"prior": self.pin("prior.json")}}
        self.assertIn("exact review base", self.run_cli("--review-art", unrelated, expected=2)["error"])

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
