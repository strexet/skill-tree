"""Recorded controls against the real motion submission path. No native claims."""
from copy import deepcopy
from fractions import Fraction
from math import cos, radians, sin
from pathlib import Path
import runpy
import unittest

phases = runpy.run_path(str(Path(__file__).with_name("test-art-handoff-phases.py")))
stages = phases["stages"]


def project(point, camera):
    angle = radians(camera["yaw"])
    x, y, z = point
    u, v = camera["origin"]
    return [u + camera["scale"]*(x*cos(angle)+z*sin(angle)), v-camera["scale"]*y]


def trace(schedule):
    samples = []
    for tick in range(17):
        phase = schedule["phases"][int(tick == 8)]
        markers = deepcopy(phase["pose"]["markers"])
        markers["eye"][2] = min(tick, 16-tick)/16
        skin = {name: {marker: project(point, camera) for marker, point in markers.items()
                       if marker not in phase["pose"]["hidden"].get(name, [])}
                for name, camera in schedule["views"].items()}
        samples.append(dict(time=str(Fraction(tick, 16)), markers=markers, bindings=deepcopy(schedule["limbs"]),
                            support=["left"], visible=skin))
    return samples


class Bake(unittest.TestCase):
    def setUp(self):
        src, contract, job, self.schedule = phases["fixture"](self)
        self.runner, request = phases["plan"](self, src.root, contract, phases["binding"](src, job, self.schedule))
        self.runner.call("init", **request)
        self.runner.through_detail()
        self.attempt = self.runner.begin("motion")
        self.artifacts = {k: self.runner.artifact(k.encode()) for k in ("clip", "front", "side", "top")}
        self.takes = {}
        for role in ("authored", "baked"):
            key = "blend" if role == "authored" else "baked-blend"
            self.artifacts[key] = self.runner.artifact(role.encode(), "blend")
            self.takes[role] = dict(source=self.artifacts[key], action="Walk", samples=trace(self.schedule))
        self.data = dict(schedule=stages.digest(self.schedule), state="loaded", subject="fox",
                         clock=dict(start=0, end=4, fps=4, loop=True), surface="ground-y0-m",
                         cameras=self.schedule["views"], takes=self.takes)
        self.clips = dict(walk=dict(sample_count=17, between_keys=True, loop_ok=True, intersections=0,
                                    penetrations=0, max_slip_m=0))

    def submit(self):
        proof = self.runner.artifact(dict(kind="phase-takes", origin="fixture", clip=self.artifacts["clip"],
                                          attempt=self.attempt["id"], clips=dict(walk=self.data)))
        return self.runner.submit(self.attempt, {"clips": self.clips, "phase-takes": proof},
                                  artifacts=self.artifacts)

    def test_matched(self):
        result = self.submit()
        self.assertEqual(result["status"], "review")
        self.assertIn("phase-takes", result.get("observation_pins", {}))
        self.runner.review(result)
        path = self.runner.root/result["observation_pins"]["phase-takes"]["path"]
        path.write_text("{}")
        self.assertEqual(self.runner.call("inspect")["stages"]["motion"], "stale")

    def test_swap(self):
        self.takes["authored"]["samples"][3]["bindings"]["left"]["side"] = "right"
        result = self.submit()
        self.assertEqual(result["status"], "repair")
        fault = result["phase-finding"]
        self.assertEqual((fault["stage"], fault["interval"], fault["view"], fault["reason"]),
                         ("authored", ["1/8", "3/16"], "oblique", "identity"))

    def test_sparse_bake_drift(self):
        # Blender 5.3 control, metres. All five integer frames agree.
        measured = [0, .02148437, .07812499, .15820313, .25, .34179688, .421875, .47851563, .5]
        for i, z in enumerate(measured + measured[-2::-1]):
            row = self.takes["authored"]["samples"][i]
            row["markers"]["eye"][2] = z
            for view in row["visible"]:
                row["visible"][view]["eye"] = project(row["markers"]["eye"], self.data["cameras"][view])
        fault = self.submit()["phase-finding"]
        self.assertEqual((fault["reason"], fault["stage"], fault["interval"], fault["marker"]),
                         ("transfer", "baked", ["0", "1/16"], "eye"))

    def test_slide(self):
        row = self.takes["authored"]["samples"][6]
        row["markers"]["left"][0] += .005
        for view in row["visible"]:
            row["visible"][view]["left"] = project(row["markers"]["left"], self.data["cameras"][view])
        self.assertEqual(self.submit().get("phase-finding", {}).get("reason"), "slide")

    def test_bake_time(self):
        self.takes["baked"]["samples"][5]["time"] = "1/3"
        fault = self.submit().get("phase-finding", {})
        self.assertEqual((fault.get("stage"), fault.get("reason")), ("baked", "timing"))

    def test_missing(self):
        del self.takes["authored"]
        self.assertEqual(self.submit()["status"], "repair")

    def test_seam(self):
        self.takes["baked"]["samples"][-1]["visible"]["side"]["eye"][0] += 2
        fault = self.submit().get("phase-finding", {})
        self.assertEqual((fault.get("stage"), fault.get("view"), fault.get("interval")),
                         ("baked", "side", ["15/16", "1"]))


if __name__ == "__main__":
    unittest.main()
