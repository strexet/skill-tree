"""Approved synthetic sheets for an equipped pilot and a standing animal."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-art-handoff-contract.py")))
sources = base["sources"]
pack = base["workflow"]["load_resource"]("2d-reference-pack")


def pin(value):
    return sources.digest(sources.record_content(value))


class Character(base["Workshop"]):
    def build(self, animal=False):
        points = {"head": [0, 1, .6], "tail": [0, 1, -.6]} if animal else {"head": [0, 1.8, 0]}
        for side, sign in (("left", -1), ("right", 1)):
            if animal:
                points[side+"-fore"] = [sign*.2, 0, .4]
                points[side+"-hind"] = [sign*.2, 0, -.4]
            else:
                points[side+"-foot"] = [sign*.2, 0, 0]
                points[side+"-shoulder"] = [sign*.2, 1.5, 0]
                points[side+"-hand"] = [sign*.9, 1.5, 0]
        parts = {}
        if not animal:
            for i, (name, kind, contact) in enumerate((
                    ("shirt", "garment", [0, 1.4, 0]), ("jacket", "garment", [0, 1.4, .1]),
                    ("case", "accessory", [-.3, .9, 0]), ("wand", "tool", [.9, 1.5, 0]))):
                parts[name] = dict(kind=kind, anchor=contact, layer=i+1, parent="jacket" if name == "case" else "body",
                                   side="center" if i < 2 else "left" if i == 2 else "right",
                                   covers=["waist"] if i < 3 else [], extra=["mount"] if i == 2 else [])
        plan = dict(species="quadruped" if animal else "humanoid", pose="square" if animal else "t-pose",
                    scale=4, points=points, parts=parts, markings={"left-ear": "amber"},
                    hidden={} if animal else {"waist": "continue the visible torso contour"})
        self.request["character"] = plan
        self.panel("original", "concept", "sample", inventory_sha256=pin(plan))
        for name in ("body", *parts, "outfit"):
            spec = parts.get(name)
            anchors = {name: spec["anchor"]} if spec else {k: v["anchor"] for k, v in parts.items()}
            kind = "component" if spec else "body" if name == "body" else "assembly"
            for shot in [*pack.PLANES, *(spec["extra"] if spec else [])]:
                marks = {"origin": [6, 3]}
                for key, pt in (anchors if spec else points | anchors).items():
                    marks[key] = [o+4*pt[j] for o, j in zip(marks["origin"], pack.PLANES.get(shot, (0, 1)))]
                row = self.panel(name+"-"+shot, part=kind, shot=shot, instance=name,
                                 side=spec["side"] if spec else "both", pose=plan["pose"], scale=4,
                                 landmarks=marks, attachments=anchors, markings={} if spec else plan["markings"])
                self.assertEqual(row["panel"]["part"], kind)
        return plan, {r["panel"]["id"]: r["panel"] for r in self.request["panels"]}

    def test_equipment(self):
        self.assertTrue(hasattr(pack, "character"))
        plan, panels = self.build()
        result = self.produce()
        self.assertEqual(result["status"], "ready", result["issues"])
        rig = self.consume(self.put(result))["character"]
        self.assertEqual(rig["parts"]["case"]["parent"], "jacket")
        self.assertEqual(rig["parts"]["case"]["views"]["mount"], "case-mount")
        self.assertEqual(rig["markings"], plan["markings"])
        for name, action in (
                ("missing layer", lambda p, v: p["parts"].pop("shirt")),
                ("mount", lambda p, v: v.pop("case-mount")),
                ("unpairable", lambda p, v: v["case-mount"].update(role="detail")),
                ("hidden", lambda p, v: p["hidden"].clear()),
                ("swapped", lambda p, v: v["case-side"].update(side="right")),
                ("pose", lambda p, v: v["body-front"].update(pose="wave")),
                ("mark", lambda p, v: v["outfit-side"].update(markings={})),
                ("layer", lambda p, v: p["parts"]["case"].update(layer=1)),
                ("fit", lambda p, v: v["case-front"]["attachments"].update(case=[0, 0, 0])),
                ("shift", lambda p, v: v["wand-top"]["landmarks"].update(wand=[0, 0])),
                ("asymmetric", lambda p, v: p["points"].update({"right-hand": [.8, 1.5, 0]}))):
            a, b = deepcopy((plan, panels))
            action(a, b)
            b["original"]["inventory_sha256"] = pin(a)
            with self.subTest(name=name), self.assertRaises(ValueError):
                pack.character(a, b, sources)

    def test_clearance(self):
        plan, panels = self.build()
        data = pack.character(plan, panels, sources)
        check = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                  "common/scripts/3d-stage-checks.py")).get("neutral_fit")
        self.assertTrue(callable(check))
        spec = pack.fit_targets(data)
        rows = {k: {shot: dict(target=target, mount_mm=0, clearance_mm=2, overlap=True)
                    for shot, target in views.items()} for k, views in spec.items()}
        self.assertIsNone(check(spec, rows))
        for field, value, reason in (("clearance_mm", -1, "collision"), ("clearance_mm", None, "inspect"),
                                     ("mount_mm", 5, "mount")):
            copy = deepcopy(rows)
            copy["case"]["front"][field] = value
            self.assertIn(reason, check(spec, copy))
        for key in ("scale", "anchor", "body"):
            copy = deepcopy(rows)
            del copy["case"]["side"]["target"][key]
            self.assertIn("inspect", check(spec, copy))
        del rows["case"]["top"]
        self.assertIn("inspect", check(spec, rows))

    def test_quadruped(self):
        self.assertTrue(hasattr(pack, "character"))
        plan, panels = self.build(True)
        result = self.produce()
        self.assertEqual(result["status"], "ready", result["issues"])
        self.assertEqual(self.consume(self.put(result))["character"]["parts"], {})
        for fault in ([.2, .1, .4], [.2, 0, .1], [.2, 0, -.4]):
            plan["points"]["right-fore"] = fault
            panels["original"]["inventory_sha256"] = pin(plan)
            with self.assertRaises(ValueError):
                pack.character(plan, panels, sources)


if __name__ == "__main__":
    unittest.main()
