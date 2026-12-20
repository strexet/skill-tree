"""Public coordinator and exact timing controls in a temporary project."""
from pathlib import Path
import runpy
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
workflow = runpy.run_path(str(SCRIPTS / "2d-workflow.py"))
sources = workflow["sources"]
route = workflow["route"]
load = workflow["load_resource"]


class Project(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.png = load("2d-regression").fixture_image
        self.pin("base.png", self.png(8, 8))
        self.spec = dict(subject="fox", layer="body", camera="front", shot="walk", duration=1,
                         generation_rate=12, playback_rate=24, loop=True, mode="video",
                         keys=[{"time": 0}], events=[])
        self.request = dict(operation="animate", asset="fox", source_image="base.png",
                            target_use="study", timeline=self.spec)

    def pin(self, name, content):
        (self.root / name).write_bytes(content if isinstance(content, bytes) else sources.record_content(content))
        return sources.file_pin(self.root, name, "fixture")

    def plan(self):
        return route(self.root, self.request)["animation"]


class Timeline(Project):
    def test_sparse(self):
        self.spec.update(mode="reference", keys=[{"time": f"{i}/100"} for i in (0, 3, 10, 25, 30, 60, 67, 94)])
        plan = self.plan()
        self.assertEqual(len(plan["slots"]), 8)
        self.assertEqual(plan["frames"], [])
        self.assertEqual(plan["slots"][-1]["duration"], "3/50")

    def test_rates_and_ending(self):
        self.assertEqual(self.plan()["frames"], [i // 2 for i in range(24)])
        self.spec.update(generation_rate=24, loop=False, keys=[{"time": 0, "hold_until": "1/2"},
                                                              {"time": "23/24"}])
        plan = self.plan()
        self.assertEqual(plan["frames"][:12], [0] * 12)
        self.assertEqual(plan["frames"][-1], 12)
        self.assertEqual(plan["slots"][-1]["time"], "23/24")
        self.spec.update(playback_rate="24000/1001", generation_rate="12000/1001",
                         duration="1001/1000", keys=[{"time": 0}])
        self.assertEqual(len(self.plan()["frames"]), 24)

    def test_boundaries(self):
        for changes in (dict(keys=[{"time": 0}, {"time": 1}]), dict(generation_rate=0),
                        dict(playback_rate="1/0"), dict(duration=-1), dict(events=[dict(kind="cut", time="1/2")]),
                        dict(keys=[dict(time=0, hold_until="3/4"), dict(time="1/2")])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                route(self.root, dict(self.request, timeline=self.spec | changes))

    def test_reopen(self):
        session = route(self.root, self.request)
        self.assertEqual(route(self.root, {}, "animate", session), session)
        session["animation"]["frames"].pop()
        with self.assertRaises(ValueError):
            route(self.root, {}, saved=session)
        session = route(self.root, self.request)
        self.pin("base.png", b"changed")
        with self.assertRaises(ValueError):
            route(self.root, {}, saved=session)
        self.assertEqual(route(self.root, dict(asset="a", operation="create", target_use="icon"))["next_input"], "brief")


if __name__ == "__main__":
    unittest.main()
