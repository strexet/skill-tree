"""Reconstruct local reference sheets. No generation or external decisions."""
import copy
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-art-handoff-contract.py")))
sources = base["sources"]
pack = base["workflow"]["load_resource"]("2d-reference-pack")


def pin(value):
    return sources.digest(sources.record_content(value))


class Location(base["Workshop"]):
    def setUp(self):
        super().setUp()
        self.plan = dict(origin=[1, 0, 0], coordinates="xyz-up-y", scale=1, human_m=1.8,
                         assets={}, placements=[], groups=[dict(ids=["west", "east"], distances=[3])])
        for asset, kind, size in (("hill", "terrain", [10, 1, 10]), ("lamp", "prop", [1, 3, 1]),
                                  ("tall", "prop", [1, 4, 1]), ("shed", "building", [3, 3, 2]),
                                  ("pine", "vegetation", [1, 5, 1])):
            self.plan["assets"][asset] = dict(kind=kind, size=size, observed=["front", "side", "top"],
                                              hidden={"back": "assume flat"}, anchor=[0, 0, 0])
        self.points = {}
        for name, asset, x, y, z in (("west", "lamp", 2, 0, 2), ("east", "lamp", 5, 0, 2),
                                      ("beacon", "tall", 8, 1, 2), ("store", "shed", 6, 0, 7),
                                      ("tree", "pine", 3, 0, 6)):
            self.points[name] = [x, y, z]
            self.plan["placements"].append(dict(id=name, asset=asset, purpose="mark " + name,
                                                yaw=90 if name == "east" else 0, position=[x, y, z]))
        for obj in ["scene", *self.plan["assets"]]:
            for shot, axes in (("top", (0, 2)), ("front", (0, 1)), ("side", (2, 1))):
                marks = {"origin": [1, 1]}
                if obj in ("scene", "hill"):
                    marks.update({name: [1 + point[i] - self.plan["origin"][i] for i in axes]
                                  for name, point in self.points.items()})
                if obj == "scene" and shot == "top":
                    for name in self.points:
                        x, z = marks[name]
                        marks["yaw-"+name] = [x+1, z] if name == "east" else [x, z+1]
                if obj != "scene":
                    marks["span"] = [1 + self.plan["assets"][obj]["size"][i] for i in axes]
                part = "complete" if obj == "scene" else "terrain" if obj == "hill" else "component"
                self.panel(obj+"-"+shot, part=part, shot=shot, instance=obj,
                           landmarks=marks, attachments={"mount": [0, 0, 0]})
        self.panel("original", "concept", "sample", inventory_sha256=pin(self.plan))
        self.request["location"] = self.plan

    def test_roundtrip(self):
        self.assertTrue(hasattr(pack, "location"))
        result = self.produce()
        self.assertEqual(result["status"], "ready", result["issues"])
        layout = self.consume(self.put(result))["layout"]
        self.assertEqual(set(layout["models"]), set(self.plan["assets"]))
        self.assertEqual(len(layout["instances"]), 5)
        west, east, beacon = layout["instances"][:3]
        self.assertEqual(west["asset"], east["asset"])
        self.assertNotEqual(west["position"], east["position"])
        self.assertNotEqual(west["yaw"], east["yaw"])
        self.assertNotEqual(west["asset"], beacon["asset"])
        self.assertEqual(beacon["position"], [8, 1, 2])
        self.assertEqual(layout["models"]["lamp"]["views"]["top"], "lamp-top")
        self.request["location"]["placements"].pop()
        self.assertEqual(self.produce()["status"], "correction")

    def test_faults(self):
        self.assertTrue(hasattr(pack, "location"))
        original = {r["panel"]["id"]: r["panel"] for r in self.request["panels"]}
        for name, change in (
                ("missing", lambda p, v: p["placements"].pop()),
                ("duplicate", lambda p, v: p["placements"].append(p["placements"][0])),
                ("orphan", lambda p, v: p["placements"][0].update(asset="none")),
                ("orphan model", lambda p, v: p["placements"][2].update(asset="lamp")),
                ("yaw", lambda p, v: p["placements"][1].update(yaw=0)),
                ("wrong interval", lambda p, v: p["groups"][0].update(distances=[1])),
                ("scale", lambda p, v: v["hill-top"].update(scale=2)),
                ("burial", lambda p, v: v["hill-front"]["landmarks"].update(west=[2, 2])),
                ("unmeasured", lambda p, v: p["assets"]["pine"]["observed"].append("back")),
                ("missing view", lambda p, v: v.pop("tall-side")),
                ("size", lambda p, v: p["assets"]["lamp"].update(size=[1, 4, 1])),
                ("anchor", lambda p, v: v["lamp-top"]["attachments"].update(mount=[1, 0, 0])),
                ("position", lambda p, v: p["placements"][2].update(position=[3, 1, 2]))):
            plan, views = copy.deepcopy((self.plan, original))
            change(plan, views)
            views["original"]["inventory_sha256"] = pin(plan)
            with self.subTest(name=name), self.assertRaises(ValueError):
                pack.location(plan, views, sources)


if __name__ == "__main__":
    unittest.main()
