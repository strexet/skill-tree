"""Reopen the original Animate sessions and pose reviews through motion dispatch."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

views = runpy.run_path(str(Path(__file__).with_name("test-animation-views.py")))
art = runpy.run_path(str(Path(__file__).with_name("test-3d-stages.py")))
stages = art["stages"]


def fixture(case):
    src = views["Views"]()
    case.addCleanup(src.doCleanups)
    src.setUp()
    src.spec["keys"] = [src.spec["keys"][i] for i in (0, 4)]
    src.options.update(clay=False, poses={t: src.options["poses"][t] for t in ("0", "1/2")})
    src.freeze()
    for i, row in enumerate(src.invoke("plan")["panels"]):
        src.capture(row, i)
    contract = dict(route="animate", subject="fox", state="loaded", views=["side", "oblique"],
                    limbs={side: dict(side=side, chain="fore", anchor=side+"-pad") for side in ("left", "right")})
    job = dict(src.options, action="phases", step="manifest", state="loaded", limbs=contract["limbs"])
    schedule = src.invoke("manifest", state="loaded", limbs=contract["limbs"])
    return src, contract, job, schedule


def binding(src, job, schedule):
    manifest = src.pin("manifest.json", schedule)
    approval = src.pin("owner.json", dict(schema=1, kind="motion-approval", origin="fixture",
                                          answer="accept", manifest=manifest))
    return dict(job=src.pin("phase-job.json", dict(job, schema=1)), manifest=manifest, approval=approval)


def plan(case, root, contract, link):
    runner = art["ArtStages"]()
    case.addCleanup(runner.doCleanups)
    runner.setUp()
    runner.init("motion", motion=True)
    runner.root = root
    motion = runner.plan["motion"]
    motion["requirements"]["motion-contracts"] = {"walk": contract}
    motion["inputs"]["motion-sources"] = runner.artifact(dict(clips=dict(walk=link)))
    return runner, dict(schema=1, asset="fox", target="target.test", goal="motion", motion=True,
                        fixture=True, stages=runner.plan)


class Motion(unittest.TestCase):
    def test_handoff(self):
        src, contract, job, schedule = fixture(self)
        runner, request = plan(self, src.root, contract, binding(src, job, schedule))
        runner.call("init", **request)
        runner.through_detail()
        attempt = runner.begin("motion")
        packet = attempt["packet"]
        self.assertEqual(packet["motion-evidence"]["walk"], schedule)
        self.assertNotIn("motion-evidence", packet["supplied"]["clay"])
        self.assertEqual([x["time"] for x in schedule["phases"]], ["0", "1/2"])
        self.assertEqual(schedule["phases"][1]["contacts"], ["left"])
        self.assertEqual(runner.begin("motion")["id"], attempt["id"])
        image = src.root / schedule["panels"][0]["accepted"]["image"]["path"]
        original = image.read_bytes()
        image.write_bytes(b"edited")
        self.assertEqual(runner.call("inspect")["stages"]["motion"], "stale")
        self.assertEqual(runner.call("inspect")["stages"]["detail"], "accepted")
        with self.assertRaises(ValueError):
            runner.begin("motion")

        image.write_bytes(original)
        self.assertEqual(runner.begin("motion")["id"], attempt["id"])
        # A reviewed update replaces only motion inputs while the detail seal remains valid.
        updated = deepcopy(schedule)
        updated["phases"][0]["contacts"] = ["right"]
        bad = binding(src, job, updated)
        resolution = dict(method="replace", reason="New stride", evidence=runner.artifact(dict(reconciled=True)),
                          inputs={"motion-sources": runner.artifact(dict(clips=dict(walk=bad)))})
        with self.assertRaises(ValueError):
            runner.call("reconcile", stage="motion", actor="author", attempt=attempt["id"], resolution=resolution)
        src.options["poses"]["0"]["markers"]["eye"][1] = 3
        for i, row in enumerate(src.invoke("plan")["panels"]):
            if row["time"] == "0":
                src.capture(row, i+17)
        revision = src.invoke("manifest", state="loaded", limbs=contract["limbs"])
        link = binding(src, job, revision)
        resolution["inputs"]["motion-sources"] = runner.artifact(dict(clips=dict(walk=link)))
        runner.call("reconcile", stage="motion", actor="author", attempt=attempt["id"], resolution=resolution)
        replacement = runner.begin("motion")["packet"]
        self.assertEqual(replacement["predecessors"], packet["predecessors"])
        self.assertNotEqual(replacement["motion-evidence"], packet["motion-evidence"])

    def test_live_decision_and_clock(self):
        src, contract, job, schedule = fixture(self)
        link = binding(src, job, schedule)
        runner, request = plan(self, src.root, contract, link)
        scope = runner.plan["motion"]
        with self.assertRaises(ValueError):
            stages.motion_sources(src.root, "fox", scope, False)
        # Simulated host input in a temporary project. No real approval is created.
        link["approval"] = runner.artifact(dict(kind="motion-approval", origin="owner", answer="accept",
            manifest=link["manifest"], quote="Simulated fixture", reference="review-1"))
        link["host"] = runner.artifact(dict(origin="skill-tree-host", approval=link["approval"], asset="fox",
            clip="walk", manifest=link["manifest"], reference="review-1"))
        scope["inputs"]["motion-sources"] = runner.artifact(dict(clips=dict(walk=link)))
        span = dict(start=1, end=25, fps=24, loop=True)
        scope["requirements"]["temporal-review"] = dict(ranges=dict(walk=span))
        self.assertEqual(stages.motion_sources(src.root, "fox", scope, False)["walk"], schedule)
        span["end"] -= 1
        with self.assertRaisesRegex(ValueError, "clock"):
            stages.motion_sources(src.root, "fox", scope, False)

    def test_wrong_binding(self):
        src, contract, job, schedule = fixture(self)
        for field, value in (("subject", "dog"), ("state", "changed"), ("views", ["front"])):
            runner, request = plan(self, src.root, dict(contract, **{field: value}), binding(src, job, schedule))
            with self.assertRaises(ValueError):
                runner.call("init", **request)
        for fault in ("time", "missing", "contact", "camera", "identity", "trajectory"):
            changed = deepcopy(schedule)
            if fault == "time":
                changed["phases"].reverse()
            if fault == "missing":
                changed["phases"].pop()
            if fault == "contact":
                changed["phases"][0]["contacts"] = ["right"]
            if fault == "camera":
                changed["panels"].pop()
            if fault == "identity":
                changed["limbs"]["left"]["side"] = "right"
            if fault == "trajectory":
                changed["phases"][0]["guide"]["trajectory"] = "west"
            runner, request = plan(self, src.root, contract, binding(src, job, changed))
            with self.assertRaises(ValueError, msg=fault):
                runner.call("init", **request)
        link = binding(src, job, schedule)
        link["approval"] = src.pin("other.json", dict(schema=1, kind="motion-approval", origin="fixture",
                                                      answer="accept", manifest=link["job"]))
        runner, request = plan(self, src.root, contract, link)
        with self.assertRaises(ValueError):
            runner.call("init", **request)

    def test_import(self):
        src = views["base"]["Drawings"]()
        self.addCleanup(src.doCleanups)
        src.setUp()
        contract = dict(route="import", subject="fox", state="loaded")
        link = dict(source=src.pin("walk.fbx", b"fixture clip"), take="Walk-1",
                    provenance="Local clip from rig A", limitations="No paired drawing")
        runner, request = plan(self, src.root, contract, link)
        runner.call("init", **request)
        runner.through_detail()
        self.assertEqual(runner.begin("motion")["packet"]["motion-evidence"]["walk"]["take"], "Walk-1")
        (src.root / "walk.fbx").unlink()
        self.assertEqual(runner.call("inspect")["stages"]["motion"], "stale")


if __name__ == "__main__":
    unittest.main()
