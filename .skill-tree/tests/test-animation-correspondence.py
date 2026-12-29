"""Pixels picked by independent colors, including a real left-right crossing."""
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-project.py")))


class Matching(base["Capture"]):

    def sample(self, name="main", moved=None, reverse=False, host="blender", hidden=None):
        colors = dict(left=[250, 1, 0], right=[1, 250, 0], nose=[1, 0, 250], origin=[255]*3)
        xy = dict(left=120 if reverse else 30, right=30 if reverse else 120, nose=90, origin=60)
        self.frame.update(host=host, camera=name, time="3/4" if reverse else "1/2")
        self.points = {k: dict(kind="surface" if k == "nose" else "attachment" if k == "origin" else "joint",
                               binding=k+"-mapped", evaluated=True, visible=k != hidden,
                               local=[(x+10.5)/100-1, 1-50.5/60, 0], world=base["I"])
                       for k, x in xy.items()}
        def image(values):
            return self.png(180, 100, [([x, 40, x+1, 41], colors[k]+[255]) for k, x in values.items()])
        prefix = name+host
        self.frame["render"] = self.pin(prefix+".png", image(dict(xy, **(moved or {}))))
        expected = dict(self.frame)
        capture = self.pin(prefix+"-data.json", dict(schema=1, frame=expected, points=self.points))
        truth = self.pin(prefix+"-truth.png", image(xy))
        scope = {k: expected[k] for k in ("target", "clip", "time", "camera", "crop")}
        phase = self.pin(prefix+"-phase.json", dict(schema=1, scope=scope, reference=truth, colors=colors,
                                                   controls=["origin"], phase="pass" if reverse else "strike"))
        return dict(expected=expected, capture=capture, phase=phase)

    def verify(self, *samples, error=None):
        return self.cmd(dict(schema=1, samples=samples, tolerance=0.1), error, "compare")

    def test_isolate(self):
        for move, cause in [({"left": 120, "right": 30}, "rig"), ({"nose": 97}, "surface"),
                            ({"origin": 65}, "camera")]:
            result = self.verify(self.sample(moved=move))
            self.assertEqual(result["findings"][0]["source"], cause)
            self.assertEqual(len(result["findings"][0]["crops"]), 2)
        clean = self.sample()
        runtime = self.sample(host="unity", moved={"nose": 98})
        runtime["phase"] = clean["phase"]
        self.assertEqual(self.verify(clean, runtime)["findings"][0]["source"], "runtime")
        self.cmd(dict(schema=1, samples=[clean], tolerance=0.1, packet="review.html"), action="compare")
        self.assertEqual((self.root / "review.html").read_text().count("<img "), 8)

    def test_ambiguous(self):
        sample = self.sample()
        data = self.png(180, 100, [([30, 40, 31, 41], [250, 1, 0, 255]),
                                   ([35, 40, 36, 41], [250, 1, 0, 255])])
        self.frame["render"] = self.pin("ambiguous.png", data)
        job = dict(self.job(), phase=sample["phase"])
        result = self.verify(job)
        self.assertIn("left", [k[-1] for k in result["unresolved"]])

    def test_other_scene_cannot_resolve_occlusion(self):
        first = self.sample(hidden="left")
        self.frame["scene"] = self.pin("another-scene", b"v2")
        result = self.verify(first, self.sample("other"))
        self.assertEqual(result["status"], "needs-evidence")
        self.assertIn("left", [k[-1] for k in result["unresolved"]])

    def test_crossing(self):
        self.assertEqual(self.verify(self.sample(), self.sample("later", reverse=True))["status"], "checked")
        occluded = self.sample(hidden="left")
        self.assertEqual(self.verify(occluded)["status"], "needs-evidence")
        self.assertEqual(self.verify(occluded, self.sample("other"))["status"], "checked")
        occluded["phase"] = occluded["capture"]
        self.verify(occluded, error="phase")


if __name__ == "__main__":
    unittest.main()
