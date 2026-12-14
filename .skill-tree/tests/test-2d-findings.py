#!/usr/bin/env python3
"""Exercise visual regression tracking through the saved 2D findings records."""

import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
PNG = runpy.run_path(str(SCRIPTS / "2d-regression.py"))["fixture_image"]


class FindingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.scope = {"asset": "merchant", "view": "front"}
        self.before = self.write("before.png", PNG(4, 3))
        self.after = self.write("after.png", PNG(4, 3, (([1, 0, 3, 1], [190, 62, 18, 255]),)))
        self.finding = {"id": "collar", **self.scope, "region": "ornament", "severity": "blocking", "brief": "b1",
                        "before": self.before, "after": self.after,
                        "check": {"kind": "exact-region", "rectangle": [1, 0, 2, 1]}}

    def write(self, name, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        (self.root / name).write_bytes(raw)
        return self.pin(name)

    def pin(self, name):
        return {"path": name, "sha256": hashlib.sha256((self.root / name).read_bytes()).hexdigest()}

    def evaluate(self, request, name=None, code=0):
        self.write("input.json", request)
        args = [sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root),
                "--findings", "--input", str(self.root / "input.json")]
        if name:
            args += ["--save", name]
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_new_persistent_fixed_and_reopened_with_pinned_evidence(self):
        request = {"scope": self.scope, "brief": "b1", "candidate": self.before, "new": [self.finding]}
        self.assertEqual(self.evaluate(request, "new.json")["findings"][0]["state"], "new")
        request.pop("new")
        request["prior"] = self.pin("new.json")
        self.assertEqual(self.evaluate(request)["findings"][0]["state"], "persistent")
        fixed = self.evaluate(request | {"candidate": self.after}, "fixed.json")
        self.assertEqual(fixed["blocking"], [])
        self.assertTrue(fixed["findings"][0]["was_fixed"])
        reopened = self.evaluate(request | {"prior": self.pin("fixed.json")}, "reopened.json")
        self.assertEqual(reopened["blocking"], ["collar"])
        self.assertEqual(reopened["findings"][0]["state"], "reopened")
        self.assertEqual(self.evaluate(request | {"prior": self.pin("reopened.json")})["findings"][0]["state"], "reopened")
        self.write("after.png", PNG(4, 3))
        self.assertIn("Changed bytes for collar after", self.evaluate(request, code=2)["error"])

    def test_scope_and_explicit_revised_brief_exception(self):
        original = {"scope": self.scope, "brief": "b1", "candidate": self.after, "new": [self.finding]}
        self.evaluate(original, "accepted.json")
        changed = {"scope": self.scope, "brief": "b2", "candidate": self.before, "prior": self.pin("accepted.json")}
        self.assertEqual(self.evaluate(changed)["blocking"], ["collar"])
        decision = {"kind": "owner-finding-exception", "finding": "collar", "scope": self.scope,
                    "brief": "b2", "from_brief": "b1", "candidate_sha256": self.before["sha256"],
                    "region": "ornament", "reason": "The specified new uniform omits the ornament."}
        exception = self.write("exception.json", decision)
        accepted = self.evaluate(changed | {"exceptions": [exception]}, "exception-result.json")
        self.assertEqual(accepted["findings"][0]["state"], "intentional-brief-change")
        self.assertEqual(accepted["blocking"], [])
        wrong = self.write("wrong.json", decision | {"region": "sleeve"})
        self.assertIn("exact affected region", self.evaluate(changed | {"exceptions": [wrong]}, code=2)["error"])
        self.assertIn("selected asset and view",
                      self.evaluate(changed | {"scope": self.scope | {"view": "side"}}, code=2)["error"])

    def test_visual_check_binds_real_candidate_and_region(self):
        finding = self.finding | {"id": "hand", "region": "right hand",
                                  "check": {"kind": "visual", "criterion": "Count four fingers and a thumb."}}
        request = {"scope": self.scope, "brief": "b1", "candidate": self.after, "new": [finding]}
        self.assertEqual(self.evaluate(request)["findings"][0]["state"], "unverified")
        observed = {"kind": "visual-finding-observation", "finding": "hand", "scope": self.scope, "brief": "b1",
                    "candidate_sha256": self.after["sha256"], "region": "right hand",
                    "criterion": "Count four fingers and a thumb.", "verdict": "pass"}
        self.evaluate(request | {"observations": [self.write("observed.json", observed)]}, "fixed-hand.json")
        changed = {"scope": self.scope, "brief": "b1", "candidate": self.before, "prior": self.pin("fixed-hand.json")}
        observed |= {"candidate_sha256": self.before["sha256"], "verdict": "fail"}
        result = self.evaluate(changed | {"observations": [self.write("observed-reopened.json", observed)]})
        self.assertEqual(result["findings"][0]["state"], "reopened")


if __name__ == "__main__":
    unittest.main()
