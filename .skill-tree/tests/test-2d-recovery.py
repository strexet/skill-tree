"""Reopen failed visual attempts and check bounded recovery."""

from pathlib import Path
import runpy
import json
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name("test-2d-concepts.py")))


class RecoveryTests(helpers["ArtCase"]):
    def setUp(self):
        super().setUp()
        base = self.write("merchant.png", helpers["PNG"](8, 6))
        selection = {"asset": "merchant", "revision": "v1"}
        self.call("sources", selection | {"target_use": "card", "status": "accepted",
                                          "image": base["path"]}, 0, "register")
        approval = self.write("owner.json", selection | {"kind": "owner-approval", "target_use": "card",
            "image_sha256": base["sha256"], "scope": "whole-image"})
        prompt = "Fix the grip without losing the buckle."
        brief = self.write("brief.json", {"kind": "2d-art-brief", "ready": True, "draft_prompt": prompt,
            "references": [base | {"role": "base"}], "route": {"source_sha256": base["sha256"]}})
        spec = {"images": [{"role": "base", "file": base}], "brief": brief, "prompt": prompt}
        self.spec = spec
        attempts = []
        for n in (1, 2):
            item, = self.generate(f"repair-{n}", spec, [n])
            rejection = {"kind": "visual-rejection", "output": item, "brief": brief, "feature": "grip",
                         "method": "full frame", "reason": "Thumb intersects handle", "useful": ["buckle"]}
            attempts.append(self.write(f"reject-{n}.json", rejection))
        self.request = {"base": selection, "approval": approval, "brief": brief, "attempts": attempts,
                        "budget": {"attempts": 3, "stop_after": 2},
                        "alternative": {"method": "smaller mask", "minutes": 5, "effort": "isolate thumb"}}

    def test_bounded_recovery(self):
        result = self.call("recovery", self.request)
        self.assertEqual(result["next_base"]["revision"], "v1")
        self.assertEqual(result["comparison_limit"], 1)
        self.assertEqual(result["action"], "compare")
        self.assertEqual(result["rejections"][0]["useful"], ["buckle"])
        self.assertEqual(result, self.call("recovery", self.request))
        self.assertTrue(self.call("sources", self.request["base"], 0, "reopen")["reproducible"])
        self.request["budget"]["attempts"] = 2
        stopped = self.call("recovery", self.request)
        self.assertEqual(stopped["comparison_limit"], 0)
        self.assertIn("grip", stopped["question"])

    def test_reordered_attempts_cannot_hide_a_repeated_failure(self):
        first, second = self.request["attempts"]
        row = json.loads((self.root / first["path"]).read_text())
        third, = self.generate("repair-3", self.spec, [4])
        last = self.write("reject-3.json", row | {"output": third})
        chain = self.write("chain.json", row | {"feature": "chain"})
        ordered = self.request | {"attempts": [chain, second, last], "budget": {"attempts": 4, "stop_after": 2}}
        self.assertEqual(self.call("recovery", ordered)["action"], "compare")
        self.call("recovery", ordered | {"attempts": [second, chain, last]}, 2)

    def test_invalid_budget_evidence_and_method(self):
        self.call("recovery", self.request | {"budget": {"attempts": 5}}, 2)
        self.call("recovery", self.request | {"attempts": self.request["attempts"][:1] * 2}, 2)
        self.call("recovery", self.request | {"brief": self.request["approval"]}, 2)
        same = self.request["alternative"] | {"method": "Full Frame"}
        self.assertEqual(self.call("recovery", self.request | {"alternative": same})["action"], "ask-owner")
        self.write("reject-1.json", {})
        self.call("recovery", self.request, 2)


if __name__ == "__main__":
    unittest.main()
