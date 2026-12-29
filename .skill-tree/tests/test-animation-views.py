"""Registered phase panels through the installed coordinator interface."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import unittest
from fractions import Fraction

base = runpy.run_path(str(Path(__file__).with_name("test-animation-keys.py")))
workflow = base["load"]("2d-workflow")


class Views(base["Drawings"]):
    def setUp(self):
        super().setUp()
        scope = workflow.image_operation()
        scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)
        self.times = [str(Fraction(i, 8)) for i in range(8)]
        self.spec["keys"] = [dict(time=t, guide=self.guide) for t in self.times]
        self.freeze()
        self.options["limits"]["calls"] = 32
        self.options.update(clay=True, views=dict(side=dict(yaw=0, scale=1, origin=[4, 7]),
                            oblique=dict(yaw=45, scale=1, origin=[4, 7])),
                            poses={t: dict(markers=dict(left=[-2, 0, 0], right=[2, 1, 0],
                                           eye=[0, 4, i/8], gaze=[1, 4, 0]), contacts=["left"],
                                           hidden={"side": ["right"]}) for i, t in enumerate(self.times)})

    def invoke(self, step, error=None, **fields):
        self.pin("job.json", dict(self.options, action="phases", step=step, **fields))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = workflow.run_operation([str(self.root), "--animate", "--input", str(self.root / "job.json")])
        data = json.loads(output.getvalue())
        self.assertEqual(code, 2 if error else 0, data)
        if error:
            self.assertRegex(data["error"], error)
        return data

    def capture(self, row, index, duplicate=False):
        target = dict(time=row["time"], view=row["view"], finish=row["finish"])
        claim = self.invoke("claim", reference="fixture", **target)["provider"]
        output = claim["output_directory"] + "/drawing.png"
        self.pin(output, self.png(8, 8, [([0, 0, 1, 1], [index, 0, 20, 255])]))
        if duplicate:
            return self.invoke("record", "Duplicate color", result=dict(
                status="succeeded", reference="fixture", outputs=[output]), **target)
        result = self.invoke("record", result=dict(status="succeeded", reference="fixture", outputs=[output]), **target)
        identity = result["review_identity"]
        checks = dict.fromkeys(["target", "seam", "neighbors", "full-frame", "thumbnail",
                                "property:identity", "property:pose", "property:contacts"], "pass")
        checks["property:finish"] = "pass"
        if row["finish"] == "clay":
            checks["property:clay-pair"] = "pass"
        evidence = self.pin(f"e{index}.json", dict(identity=identity, panels={
            k: dict(check=k, result=v, observation=f"Reviewed panel {index} for {k}") for k, v in checks.items()}))
        visual = self.pin(f"v{index}.json", dict(identity, kind="2d-visual-verdict", checks=checks, evidence=[evidence]))
        points = row["visible"]
        if index in (0, 3):
            self.invoke("review", "projection", visual=visual, observed=dict(points, left=[6, 7]), **target)
        self.invoke("review", visual=visual, observed=points, **target)

    def test_clay_reopens_color_evidence(self):
        color, clay = self.invoke("plan")["panels"][:2]
        self.capture(color, 2)
        target = {key: clay[key] for key in ("time", "view", "finish")}
        path = self.root / "v2.json"
        original = path.read_bytes()
        path.write_bytes(b"{}")
        self.invoke("prepare", ".+", **target)
        path.write_bytes(original)
        record = next(self.root.rglob(color["token"] + ".json"))
        contents = json.loads(record.read_text())
        del contents["observed"]
        record.write_text(json.dumps(contents))
        self.invoke("claim", "projection", reference="fixture", **target)

    def test_registered(self):
        panels = self.invoke("plan")["panels"]
        self.assertEqual(len(panels), 32)
        self.assertEqual(next(p for p in panels if p["view"] == "side")["visible"]["left"], [2, 7])
        self.assertAlmostEqual(next(p for p in panels if p["view"] == "oblique")["visible"]["left"][0],
                               4 - 2**0.5)
        for i, row in enumerate(panels):
            self.capture(row, i)
        ready = self.invoke("sheet", output="walk.html")
        self.assertEqual(len(ready["panels"]), 32)
        self.assertFalse(ready["playback"])
        self.assertEqual((self.root / "walk.html").read_text().count("<img "), 32)
        self.options["poses"]["0"]["markers"]["right"][1] = 2
        changed = self.invoke("plan")["panels"]
        for a, b in zip(panels, changed):
            self.assertEqual(a["token"] != b["token"], a["time"] == "0")
        self.invoke("sheet", "review", output="new.html")
        self.assertFalse((self.root / "new.html").exists())

    def test_revision_and_duplicate(self):
        panels = self.invoke("plan")["panels"]
        pair = self.pin("companion.json", {"revision": "new"})
        changed = self.invoke("plan", dependencies={"paired_views": {"side": pair}})["panels"]
        self.assertTrue(all(a["token"] != b["token"] for a, b in zip(panels, changed)))
        self.spec["duration"] = 2
        self.freeze()
        revised = self.invoke("plan")["panels"]
        self.assertNotEqual(panels[-1]["token"], revised[-1]["token"])
        self.capture(revised[0], 1)
        self.capture(revised[1], 1, duplicate=True)

    def test_controls(self):
        self.invoke("plan")
        self.options["poses"]["0"]["markers"]["left"][1] = 1
        self.invoke("plan", "ground")
        self.options["poses"]["0"]["markers"]["left"][1] = 0
        self.options["views"].pop("oblique")
        self.invoke("plan", "complementary")
        for pose in self.options["poses"].values():
            pose["hidden"] = {}
        self.options.update(clay=False)
        self.assertEqual(len(self.invoke("plan")["panels"]), 8)
        for i, row in enumerate(self.invoke("plan")["panels"]):
            self.capture(row, i)
        ready = self.invoke("sheet", output="single.html")
        self.assertEqual(len(ready["panels"]), 8)
        review = ready["panels"][0]["review"]
        data = json.loads((self.root / review["path"]).read_text())
        data["observed"]["left"] = [5, 4]
        self.pin(review["path"], data)
        self.invoke("sheet", "projection", output="stale.html")
        self.options["views"]["side"]["pose"] = {}
        self.invoke("plan", "camera")


if __name__ == "__main__":
    unittest.main()
