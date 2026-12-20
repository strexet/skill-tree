"""Camera geometry and per-sample playback coverage on synthetic stage captures."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name("test-3d-stages.py")))
stages = fixture["stages"]
checks = stages.stage_checks


class CameraChecks(unittest.TestCase):
    def setUp(self):
        self.art = fixture["ArtStages"]()
        self.art.setUp()
        self.addCleanup(self.art.doCleanups)
        self.art.init("motion", motion=True, diagnostic=True, temporal=True)
        self.scope = self.art.plan["motion"]["requirements"]["temporal-review"]
        self.shots = self.scope["views"]
        self.rig = self.scope["rigs"]["walk"]
        self.artifacts = {shot: self.art.artifact(shot.encode()) for shot in self.shots.values()}
        self.views = {}
        for role, shot in self.shots.items():
            row = self.views[role] = {"shot": shot}
            for speed, stride in checks.MOTION_SAMPLE_STEP.items():
                key = role + speed
                video = self.artifacts[key] = self.art.artifact(key.encode(), "mp4")
                row[speed] = deepcopy(fixture["footage"](self.scope, shot, video, list(range(4, 21, stride))))
        self.clip = {"views": self.views, "action": "Turn", "fps": 30, "initial": deepcopy(self.rig["initial"])}

    def valid(self, rig):
        return checks.valid_camera_rig(rig, self.shots, "blender")

    def playback(self):
        return checks.ordered_playback(self.art.root, stages.workshop, {"walk": self.clip}, self.scope,
                                       self.artifacts, verify_media=False)

    def test_role_geometry_even_if_relative_dots_pass(self):
        self.assertTrue(self.valid(self.rig))
        for swap in ("overhead", "profiles", "oblique", "away"):
            with self.subTest(swap=swap):
                rig = deepcopy(self.rig)
                cameras = rig["cameras"]
                left, right, under, oblique = (self.shots[r] for r in ("left", "right", "underside", "oblique"))
                if swap == "profiles":
                    cameras[left], cameras[right] = cameras[right], cameras[left]
                elif swap == "oblique":
                    cameras[oblique] = dict(cameras[left], name="another")
                elif swap == "overhead":
                    cameras[under].update(position=[0, 0, 200], **{"z-axis": [0, 0, 1]})
                else:
                    cameras[left]["z-axis"] = [1, 0, 0]
                self.assertFalse(self.valid(rig))

    def test_fixed_views_and_mirrored_hierarchy(self):
        self.assertTrue(self.playback())
        for space in ("unity", "blender"):
            rig = fixture["camera_rig"](self.shots, space, mirror=-1)
            self.assertTrue(checks.valid_camera_rig(rig, self.shots, space))
            self.assertFalse(checks.valid_camera_rig(rig, self.shots, "unity" if space == "blender" else "blender"))
        self.clip["initial"]["pose"] = "previous-take"
        self.assertFalse(self.playback())

    def test_stale_camera_or_incomplete_speed(self):
        for speed in ("normal", "slow"):
            capture = self.views["left"][speed]
            old = capture["samples"][1]
            capture["samples"][1] = {**old, "camera": dict(old["camera"], position=[-100, 0, 0])}
            self.assertFalse(self.playback())
            capture["samples"][1] = old
            last = capture["ticks"].pop()
            self.assertFalse(self.playback())
            capture["ticks"].append(last)
            self.assertTrue(self.playback())

    def test_complementary_coverage_before_presentation(self):
        self.art.through_detail()
        for row in self.views.values():
            row["slow"]["samples"][3]["visible"] = ["paw"]
        self.assertFalse(self.playback())
        self.views["oblique"]["slow"]["samples"][3]["visible"] = ["tail"]
        self.assertTrue(self.playback())
        self.views["oblique"]["slow"]["samples"][3]["visible"] = ["paw"]
        artifacts = self.artifacts
        for shot in self.art.plan["motion"]["shots"]:
            artifacts.setdefault(shot, self.art.artifact(shot.encode()))
        artifacts["blend"] = self.art.artifact(b"scene", "blend")
        artifacts["clip"] = self.art.artifact(b"turn")
        capture = self.art.artifact({"kind": "temporal-motion-capture", "scene": "Scene",
                                     "blend": artifacts["blend"], "clip": artifacts["clip"],
                                     "clips": {"walk": self.clip}})
        clips = {"walk": {"sample_count": 17, "between_keys": True, "loop_ok": True,
                          "intersections": 0, "penetrations": 0, "max_slip_m": 0}}
        result = self.art.submit(self.art.begin("motion"), {"clips": clips, "temporal-motion-capture": capture},
                                 artifacts=artifacts)
        self.assertEqual(result["status"], "repair")
        self.assertIn("technical-complementary-view/walk/slow/7/tail", result["failures"])


if __name__ == "__main__":
    unittest.main()
