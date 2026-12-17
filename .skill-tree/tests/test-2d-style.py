"""Check selective style transfer against a matched trial."""

from pathlib import Path
import runpy
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name("test-2d-concepts.py")))


class StyleTests(helpers["ArtCase"]):
    def setUp(self):
        super().setUp()
        self.base = self.write("merchant.png", helpers["PNG"](8, 6))
        self.scope = {"apply": {"tattoo": {"region": "left arm", "treatment": "angular ink"}},
                      "exclude": ["faceted anatomy"]}
        self.request = {"mode": "trial", "base": self.base, "subject": "merchant", "camera": "front",
                        "scope": self.scope}
        self.checks = dict.fromkeys(["identity", "pose", "prop-function", "contacts", "camera"], "pass")
        self.checks.update(visible={"tattoo": "pass"}, excluded={"faceted anatomy": "pass"})

    def test_selective_transfer(self):
        plan = self.call("style", self.request)
        trial, = self.generate("trial", plan["spec"], [11])
        draft = self.call("style", self.request | {"result": trial, "checks": self.checks})
        self.assertEqual(draft["stage"], "trial-draft")
        sample = draft["result"]["image"]
        transfer = self.request | {"mode": "transfer", "sample": sample}
        self.call("style", transfer, 2)
        approval = {"kind": "owner-style-approval", "sample": sample, "scope": self.scope}
        transfer["approval"] = self.write("approval.json", approval)
        spec = self.call("style", transfer)["spec"]
        self.assertEqual(spec["images"][1], {"role": "style", "file": sample})
        output, = self.generate("transfer", spec, [30])
        review = transfer | {"result": output, "checks": self.checks}
        self.assertEqual(self.call("style", review)["stage"], "transfer-draft")
        for changed in ({"pose": "fail"}, {"contacts": "fail"}, {"camera": "fail"}, {"visible": {}},
                        {"excluded": {"faceted anatomy": "fail"}}):
            self.call("style", review | {"checks": self.checks | changed}, 2)
        self.call("style", review | {"camera": "profile"}, 2)
        self.call("style", review | {"result": trial}, 2)
        self.call("style", review | {"scope": self.scope | {"exclude": []}}, 2)
        self.write("approval.json", approval | {"scope": {}})
        self.call("style", review, 2)

    def test_trial_rejects_unchanged_or_conflicting_input(self):
        self.call("style", self.request | {"scope": self.scope | {"exclude": ["tattoo"]}}, 2)
        spec = self.call("style", self.request)["spec"]
        output, = self.generate("same", spec, [25])
        self.call("style", self.request | {"result": output, "checks": self.checks | {"identity": "fail"}}, 2)
        base = self.write("other.png", helpers["PNG"](8, 6, [([2, 1, 4, 5], [25, 51, 100, 255])]))
        request = self.request | {"base": base}
        copy, = self.generate("copy", self.call("style", request)["spec"], [-25])
        self.call("style", request | {"result": copy, "checks": self.checks}, 2)


if __name__ == "__main__":
    unittest.main()
