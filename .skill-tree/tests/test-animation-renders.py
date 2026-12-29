"""Standalone 3D stage bridge with pinned per-sample host records."""
from pathlib import Path
from fractions import Fraction
import json
import runpy
import shutil
import sys
import subprocess
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-playback.py")))


class Bridge(base["Sequence"]):
    def setUp(self):
        super().setUp()
        self.seq = self.clip()
        self.seq.update(duration="1/4", frames=self.seq["frames"][:3])
        self.order = base["Playback"].order(self)
        self.package = self.root / "installed"
        self.package.mkdir()
        src = base["base"]["base"]["SCRIPTS"]
        mapping = json.loads((src.parents[1] / "config/resource-map.json").read_text())
        for name, config in mapping.items():
            scripts = config.get("scripts", {})
            if "3d-stages.py" not in scripts:
                continue
            required = {"2d-" + k + ".py" for k in ("sources", "tracks", "images", "animation", "continuity",
                                                    "playback", "findings", "art-review", "regression")}
            self.assertTrue(required <= scripts.keys())
            if name == "skill-tree-3d":
                for file, path in scripts.items():
                    if path.startswith("common/scripts/") and file.endswith(".py"):
                        target = self.package/file
                        target.parent.mkdir(exist_ok=True, parents=True)
                        shutil.copyfile(src.parents[1]/path, target)

    def capture(self, host, case, speed="1", fail=None):
        trace = dict(schema=1, host=host, case=case, shot=self.seq["shot"], camera="front", action="walk", speed=speed, base_rate=12,
                     scene=self.pin("source", b"scene"), order=self.order,
                     samples=[dict(time=f["time"], scene_frame=str(Fraction(f["time"])*12*Fraction(speed)),
                                   image=f["image"]) for f in self.seq["frames"]])
        checks = ["reference", "authored", "baked"] + (["runtime"] if host == "unity" else [])
        trace["checks"] = {k: self.pin(k+".json", dict(schema=1, stage=k, scene=trace["scene"], order=self.order,
                           case=case, action="walk", speed=speed, camera="front", shot=self.seq["shot"], host=host, results={v: "fail" if k == fail and v == "rig" else "pass"
                           for v in ("contacts", "geometry", "skin", "rig", "blends", "controls")})) for k in checks}
        return self.pin("capture.json", trace)

    def call(self, capture, error=None, **extra):
        self.pin("job.json", dict(schema=1, capture=capture, sequence=self.seq, order=self.order,
                                  author="artist", packet="review.html", **extra))
        r = subprocess.run([sys.executable, "-B", str(self.package / "3d-stages.py"), "--root", self.root,
                            "--run", "fox", "renders", "--input", "job.json"], text=True, capture_output=True)
        self.assertEqual(r.returncode, 2 if error else 0, r.stderr)
        if error:
            self.assertIn(error, r.stderr)
        else:
            return json.loads(r.stdout)

    def test_cases(self):
        for host, case, speed in [("blender", "clip", "1"), ("blender", "clip", "1/4"),
                                  *(("unity", k, "1") for k in ("clip", "held-blend", "transition", "interruption"))]:
            pin = self.capture(host, case, speed)
            result = self.call(pin)
            self.assertFalse(result["presentation"])
            note = base["Playback"].note(self, result)
            self.assertTrue(self.call(pin, visual=note)["presentation"])
            (self.root / "review.html").unlink()

    def test_earliest(self):
        for stage in ("reference", "authored", "baked", "runtime"):
            pin = self.capture("unity", "clip", fail=stage)
            note = base["Playback"].note(self, self.call(pin))
            result = self.call(pin, visual=note)
            self.assertEqual(result["return_to"], stage)
            self.assertFalse(result["presentation"])
            self.assertTrue(result["recapture"])
        changed = self.capture("unity", "clip")
        self.call(changed, "independent", visual=note)
        report = self.call(changed)
        failed = base["Playback"].note(self, report)
        note = json.loads((self.root / failed["path"]).read_text())
        note["checks"]["normal"]["result"] = "fail"
        rejected = self.call(changed, visual=self.pin("rejected.json", note))
        self.assertTrue(rejected["recapture"])
        self.assertEqual(rejected["technical"], "blocked")
        (self.root / "source").write_bytes(b"edited")
        self.call(changed, "scene")


if __name__ == "__main__":
    unittest.main()
