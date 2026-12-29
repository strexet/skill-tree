"""Known clip-space controls in both native coordinate conventions."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-timeline.py")))
I = [[int(i == j) for j in range(4)] for i in range(4)]


class Capture(base["Project"]):
    def setUp(self):
        super().setUp()
        self.frame = dict(host="unity", target="fox", clip="walk", camera="front", time="1/2", units=1,
                          frame=[200, 120], crop=[10, 10, 180, 100], scene=self.pin("scene", b"v1"),
                          render=self.pin("frame.png", self.png(180, 100)), revision="rig-v1",
                          view=I, projection=I, root=[0.1, 0, 0], mirrored=False)
        self.points = {k: dict(kind=kind, binding=k + "-retarget", local=[0.2, 0.5, 0.25],
                               world=I, evaluated=True, visible=True)
                       for k, kind in (("left", "joint"), ("pouch", "attachment"), ("nose", "surface"))}

    def job(self):
        cap = dict(schema=1, frame=self.frame, points=self.points)
        return dict(schema=1, expected=self.frame, capture=self.pin("captured.json", cap))

    def cmd(self, request, error=None, action="project"):
        self.pin("job.json", request)
        r = subprocess.run([sys.executable, "-B", str(base["SCRIPTS"] / "3d-stages.py"), "--root", self.root,
                            "--run", "fox", action, "--input", "job.json"], text=True, capture_output=True)
        self.assertEqual(r.returncode, 2 if error else 0, r.stderr)
        if error:
            self.assertIn(error, r.stderr)
        else:
            return json.loads(r.stdout)

    def test_projection(self):
        point = self.cmd(self.job())["points"]["left"]
        self.assertEqual(point["pixel"], [110, 20])
        self.assertEqual(point["relative"], [0.1, 0.5, 0.25])
        self.frame.update(host="blender", mirrored=True, units=0.5)
        self.points["left"]["world"] = [[-1, 0, 0, 0.1], *I[1:]]
        sample = self.cmd(self.job())["points"]["left"]
        self.assertAlmostEqual(sample["pixel"][0], 80, places=6)
        self.assertEqual(sample["relative"], [-0.1, 0.125, 0.25])
        self.frame["projection"] = I[:3] + [[0, 0, 1, 1]]
        self.assertAlmostEqual(self.cmd(self.job())["points"]["left"]["pixel"][0], 82, places=6)

    def test_boundaries(self):
        for k, v in (("time", "3/4"), ("revision", "rig2"), ("units", 2), ("camera", "other")):
            job = self.job()
            job["expected"] = dict(self.frame, **{k: v})
            self.cmd(job, "identity")
        self.points["nose"]["evaluated"] = False
        report = self.cmd(self.job())
        self.assertEqual(report["unresolved"], ["nose"])
        self.assertNotIn("pixel", report["points"]["nose"])
        (self.root / "frame.png").write_bytes(b"replaced")
        self.cmd(self.job(), "render")


if __name__ == "__main__":
    unittest.main()
