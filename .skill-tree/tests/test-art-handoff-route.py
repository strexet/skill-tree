"""Both 3D entries reach the shared 2D router. No live dispatch or art decisions."""
from pathlib import Path
import json
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch

folder = Path(__file__).parent
base = runpy.run_path(str(folder/"test-art-handoff-contract.py"))
fixture = runpy.run_path(str(folder/"test-3d-stages.py"))
stages = fixture["stages"]
pack = base["workflow"]["load_resource"]("2d-reference-pack")


class Route(base["Workshop"]):
    def setUp(self):
        super().setUp()
        self.assertIn("route-references", stages.COMMANDS)

    def test_supplement_and_reuse(self):
        first = self.panel("key")
        receipt = self.produce()
        selector = dict(schema=1, packet=self.put(receipt), asset="pilot", target_use="model", selectors=["key"])
        source = first["panel"]["image"]
        request = dict(schema=1, asset="pilot", target_use="model", style={"mode": "realistic"},
                       views={"front": dict(state="neutral", role="color", reuse=selector, panel="key"),
                              "stride": dict(state="walk", role="motion", source=source, issue="lift paw"),
                              "back": dict(state="neutral", role="detail")})
        query = self.put(request)
        def run(script, *args):
            return json.loads(subprocess.check_output([sys.executable, "-B", script, *args]))
        one = run(base["SCRIPTS"]/"2d-workflow.py", self.root, "--route-references", "--input", self.root/query["path"])
        two = run(base["SCRIPTS"]/"3d-stages.py", "--root", self.root, "--run", "study",
                  "route-references", "--input", query["path"])
        self.assertEqual(one, two)
        self.assertEqual(one["front"]["status"], "reuse")
        self.assertEqual(one["stride"]["session"]["session"]["operation"], "edit")
        self.assertEqual(one["back"]["session"]["session"]["operation"], "create")
        load = base["workflow"]["load_resource"]
        def offline(name):
            if name == "2d-workflow":
                raise FileNotFoundError(name)
            return load(name)
        with self.assertRaisesRegex(ValueError, "2D"):
            pack.route_views(self.root, request, offline)
        request["views"] = {"front": request["views"]["front"]}
        self.assertEqual(pack.route_views(self.root, request, offline)["front"], one["front"])
        (self.root/first["approval"]["path"]).write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "front"):
            pack.route_views(self.root, request, offline)

    def test_stage_and_targeted_revision(self):
        case = fixture["ArtStages"]()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.init(goal="clay")
        first = case.begin("references")
        jobs = first["packet"]["reference-production"]
        self.assertEqual(first, case.begin("references"))
        self.assertEqual(set(jobs), {"front", "side", "top"})
        submitted = case.submit(first, case.references())
        case.review(submitted)
        case.approve(submitted)
        accepted = case.call("inspect")["state"]["stages"]["references"]["current"]
        self.assertEqual(accepted["status"], "accepted")
        state = case.call("inspect")["state"]
        legacy = json.loads(json.dumps(state))
        prior = legacy["stages"]["references"]["current"]
        prior["packet"].pop("reference-production")
        stages.accept(prior)
        with patch.object(stages, "reference_resource", side_effect=AssertionError("unexpected generation")):
            self.assertEqual(stages.stage_status(case.root, legacy, "references"), "accepted")
        clay = case.begin("clay")
        for shot, job in clay["packet"]["reference-production"].items():
            self.assertEqual(job["session"]["session"]["operation"], "edit")
            self.assertEqual(job["source"], accepted["candidate"]["artifacts"][shot])
        source = accepted["candidate"]["artifacts"]["front"]
        revision = case.artifact(dict(views={"front": dict(source=source, issue="restore left ear")}))
        case.call("revise", stage="references", attempt=first["id"],
                  resolution=dict(method="correct", reason="ear", inputs={"reference-request": revision}))
        after = case.begin("references")["packet"]["reference-production"]
        self.assertEqual(after["front"]["previous"], jobs["front"]["id"])
        self.assertEqual(after["front"]["session"]["session"]["operation"], "edit")
        for shot in ("side", "top"):
            self.assertEqual(after[shot]["status"], "reuse")
            self.assertEqual(after[shot]["image"], accepted["candidate"]["artifacts"][shot])
        with self.assertRaisesRegex(ValueError, "reuse"):
            case.submit(case.begin("references"), case.references(), revision="r2")

    def test_capabilities(self):
        image = self.put(base["png"](8, 8), ".png")
        request = dict(schema=1, asset="pilot", target_use="model", style={"mode": "stylized"},
                       views={"face": dict(state="smile", role="motion", source=image),
                              "top": dict(state="neutral", role="color", source=image, inspect=True)})
        data = pack.route_views(self.root, request, base["workflow"]["load_resource"])
        self.assertEqual(data["face"]["session"]["session"]["operation"], "stylize")
        self.assertEqual(data["top"]["session"]["session"]["operation"], "review")
        request["views"]["top"]["source"] = dict(image, sha256="0"*64)
        with self.assertRaisesRegex(ValueError, "top"):
            pack.route_views(self.root, request, base["workflow"]["load_resource"])


if __name__ == "__main__":
    unittest.main()
