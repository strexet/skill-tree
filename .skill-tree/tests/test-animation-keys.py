"""Recorded host dispatch and visual review for sparse poses."""
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-timeline.py")))
load, route, sources = (base[k] for k in ("load", "route", "sources"))


class Drawings(base["Project"]):
    def setUp(self):
        super().setUp()
        self.guide = dict(pose="step", trajectory="east", lighting="day", visibility="both paws", contacts="left")
        self.spec.update(mode="reference", keys=[dict(time=0, guide=self.guide),
                         dict(time="1/2", guide=dict(self.guide, pose="lift", contacts="right"))])
        self.options = dict(provider=dict(id="fixture", routes=["image-conditioned"], settings=[]),
                            limits=dict(calls=2, unit_cost=0, budget=0, authorization=None))
        self.freeze()

    def freeze(self):
        self.session = route(self.root, self.request)
        self.options["session"] = self.pin("take.json", self.session)

    def call(self, action, time=0, **extra):
        return load("2d-animation").produce(self.root, dict(self.options, action=action, time=time, **extra),
                                            route, load, sources)

    def draw(self, time, passed=True):
        claim = self.call("claim", time, reference="local fixture")["provider"]
        output = claim["output_directory"] + "/drawing.png"
        self.pin(output, self.png(8, 8, [([0, 0, 1, 1], [len(str(time)), 0, 40, 255])]))
        row = self.call("record", time, result=dict(status="succeeded", reference="fixture", outputs=[output]))
        panels = dict.fromkeys(["target", "seam", "neighbors", "full-frame", "thumbnail",
                                "property:identity", "property:pose", "property:contacts"], "pass")
        if not passed:
            panels["property:identity"] = "fail"
        rows = {k: dict(check=k, result=v, observation=f"Inspected {k} for pose at {time}")
                for k, v in panels.items()}
        report = self.pin("pose-" + str(time).replace("/", "-") + ".json",
                          dict(identity=row["review_identity"], panels=rows))
        visual = self.pin("review-" + str(time).replace("/", "-") + ".json", dict(
            row["review_identity"], kind="2d-visual-verdict", checks=panels,
            evidence=[report]))
        return self.call("review", time, visual=visual)


class KeyControls(Drawings):
    def test_preflight(self):
        self.assertEqual(self.call("estimate")["calls"], 2)
        for settings in (dict(provider={}), dict(limits=dict(self.options["limits"], calls=1)),
                         dict(limits=dict(self.options["limits"], unit_cost=2, budget=4))):
            with self.assertRaises(ValueError):
                self.call("claim", reference="fixture", **settings)
        self.assertFalse((self.root / sources.INDEX).exists())

    def test_interruption(self):
        self.call("claim", reference="local fixture")
        self.assertEqual(self.call("reopen")["provider"]["status"], "in-progress-or-interrupted")
        with self.assertRaisesRegex(ValueError, "already dispatched"):
            self.call("claim", reference="second host")

    def test_separate_guides_and_rejection(self):
        first = self.draw(0)
        second = self.draw("1/2", False)
        for result, pose in ((first, "step"), (second, "lift")):
            request = result["provider"]["request"]
            self.assertEqual(request["images"][0]["file"]["sha256"], self.session["source_sha256"])
            self.assertIn(pose, request["prompt"])
            self.assertIn("front", request["prompt"])
        self.assertEqual(first["accepted"], self.call("reopen")["accepted"])
        self.assertNotIn("accepted", second)
        self.assertNotIn("accepted", self.call("reopen", "1/2"))


if __name__ == "__main__":
    unittest.main()
