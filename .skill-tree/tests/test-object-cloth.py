"""Portable controls. Native motion and performance require separate captures."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1]/"common/scripts/3d-stages.py"
dispatch = runpy.run_path(str(Path(__file__).with_name("test-art-handoff-dispatch.py")))
stages = dispatch["stages"]
PLAN = {"shirt": dict(baseline="skinned", pins=["torso"], free=[]),
        "cape": dict(baseline="skinned", pins=["shoulder"], free=["hem"])}


class Garments(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.request = dict(step="cloth", garments=deepcopy(PLAN), trials={})

    def pin(self, value):
        if isinstance(value, dict):
            value = {"schema": 1, **value}
        raw = json.dumps(value, sort_keys=True).encode()
        digest = sha256(raw).hexdigest()
        path = self.root/(digest+".json")
        path.write_bytes(raw)
        return dict(path=path.name, sha256=digest)

    def call(self, error=False):
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        job = self.pin(dict(self.request, fixture=True))
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--root", str(self.root),
                                 "--run", "outfit", "objects", "--input", job["path"]], capture_output=True)
        self.assertEqual(result.returncode, 2 if error else 0, result.stderr)
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        if not error:
            return json.loads(result.stdout)["pieces"]

    def trial(self, budget=True):
        self.target = dict(hardware="lab-a", visible=8, budget_ms=16.7)
        self.inputs = {k: self.pin(k) for k in ("mesh", "motion", "scene", "camera", "export")}
        self.inputs["constraints"] = self.pin(dict(piece="cape", garment=PLAN["cape"],
            mesh=self.inputs["mesh"], separate=True, vertices=3, max_distances_m=[0, .1, .2], pins={"shoulder": [0]},
            free={"hem": [1, 2]}, colliders=[dict(path="Actor/Back", kind="capsule")]))
        self.trial_data = self.request["trials"]["cape"] = dict(inputs=self.inputs, takes={})
        if budget:
            self.trial_data["target"] = self.target.copy()
        self.refresh()

    def refresh(self, drift=0, step=4, elapsed=12, preference="cloth", clip=0, mismatched=False):
        takes = self.trial_data["takes"]
        for mode in ("skinned", "cloth"):
            sim = mode == "cloth"
            data = dict(host="PlayMode", mode=mode, inputs=deepcopy(self.inputs), fps=30, first=0,
                        capture=self.pin(["playback", mode]), editor="6000.3.27f2",
                        samples=[[drift, 25, clip, step] if sim else [0, 0, 0, 2] for _ in range(32)])
            x = .2 - (clip if sim else 0)/1000
            data["geometry"] = [dict(frame=i, particles=[[0, 2, 0], [x, .04, 0], [2, 0, 0]],
                                     capsules={"Actor/Back": [[0, .04, 0], [0, .7, 0], .2]})
                                for i in range(32)]
            if sim and mismatched:
                data["inputs"]["camera"] = self.pin("other")
            takes[mode] = self.pin(data)
        self.trial_data["review"] = self.pin(dict(takes=takes, reviewer="reviewer", preference=preference))
        self.trial_data["players"] = {m: self.pin(dict(mode=m, inputs=self.inputs, target=self.target,
            build=self.pin(["build", m]), host="Player", warmup=120, frames_ms=[elapsed if m == "cloth" else 10]*120))
            for m in takes}

    def test_body_clock_and_threshold(self):
        self.trial()
        self.refresh(clip=2)
        self.assertEqual(self.call()["cape"]["choice"], "cloth")
        self.trial_data.pop("review")
        takes = self.trial_data["takes"]
        row = json.loads((self.root/takes["cloth"]["path"]).read_bytes())
        row["geometry"][0]["capsules"]["Actor/Back"] = [[10, .04, 0], [10, .7, 0], .2]
        row["samples"][0][2] = 0
        takes["cloth"] = self.pin(row)
        self.call(error=True)

    def test_sampled_depth(self):
        self.trial()
        self.refresh(clip=3)
        result = self.call()["cape"]
        self.assertEqual(result["choice"], "skinned")
        stats = result["measurements"]["cloth"]
        self.assertIn("worst", stats)
        self.assertEqual(stats["worst"]["particle"], 1)
        self.assertAlmostEqual(stats["depth_mm"], 3)
        trial = self.trial_data
        trial.pop("review")
        take = json.loads((self.root/trial["takes"]["cloth"]["path"]).read_bytes())
        for fault in ("zero", "stale", "missing", "incomplete", "capsule"):
            broken = deepcopy(take)
            row = broken["geometry"][-1]
            if fault == "zero":
                broken["samples"][-1][2] = 0
            elif fault == "stale":
                row["frame"] = 0
            elif fault == "missing":
                del broken["geometry"]
            elif fault == "incomplete":
                row["particles"].pop()
            else:
                row["capsules"].clear()
            trial["takes"]["cloth"] = self.pin(broken)
            self.call(error=True)

    def test_reference_and_blockout(self):
        result = self.call()
        self.assertEqual(result["cape"]["reason"], "awaiting-mesh")
        self.assertEqual(result["shirt"]["reason"], "fitted")
        original = stages.execute

        def run(root, name, op, req):
            if op == "init":
                req["stages"]["references"]["requirements"]["garments"] = dict(
                    shirt=PLAN["shirt"], jacket=PLAN["cape"])
            return original(root, name, op, req)

        with patch.object(stages, "execute", run):
            art, _, _ = dispatch["Components"].workshop(self, True, True)
            attempt = art.begin("blockout")
            self.assertEqual(attempt["components"]["jacket"]["packet"]["garment"], PLAN["cape"])
            self.assertNotIn("garment", attempt["components"]["case"]["packet"])

    def test_per_piece_choice_and_fallback(self):
        self.trial()
        self.assertEqual(self.call()["cape"]["choice"], "cloth")
        for options in (dict(elapsed=19), dict(drift=4), dict(clip=6), dict(step=170), dict(preference="skinned")):
            self.refresh(**options)
            pieces = self.call()
            self.assertEqual(pieces["cape"]["choice"], "skinned")
            self.assertEqual(pieces["shirt"]["choice"], "skinned")
        self.request["trials"].clear()
        self.assertEqual(self.call()["cape"]["choice"], "skinned")

    def test_missing_budget_and_player_evidence(self):
        self.trial()
        del self.trial_data["players"]
        self.assertEqual(self.call()["cape"]["reason"], "awaiting-player")
        for key in self.target:
            self.trial_data["target"] = {k: v for k, v in self.target.items() if k != key}
            result = self.call()["cape"]
            self.assertEqual(result["choice"], "skinned")
            self.assertIn(key, result["missing"])

    def test_reject_invalid_bindings_and_player_claims(self):
        self.trial()
        def record(pin):
            return json.loads((self.root/pin["path"]).read_bytes())
        constraint = record(self.inputs["constraints"])
        for override in (dict(separate=False), dict(colliders=[]), dict(pins={"shoulder": [1]}),
                         dict(max_distances_m=[.1, .1, .1]), dict(free={"wrong": [1, 2]})):
            self.inputs["constraints"] = self.pin(constraint | override)
            self.refresh()
            self.call(error=True)
        self.trial()
        trial = self.trial_data
        player = record(trial["players"]["cloth"])
        for override in (dict(host="Editor"), dict(warmup=0), dict(target=dict(self.target, visible=1)),
                         dict(frames_ms=[1]), dict(build=record(trial["players"]["skinned"])["build"])):
            trial["players"]["cloth"] = self.pin(player | override)
            self.call(error=True)
        self.refresh()
        trial.pop("review")
        self.assertEqual(self.call()["cape"]["reason"], "awaiting-review")

    def test_unity_choice_and_stale_capture(self):
        self.trial()
        scene = self.inputs["scene"]
        exported = self.pin("export")
        packet = dict(garments=PLAN, requirements={"garment-target": self.target},
                      supplied={"export": {"export": exported}})
        report = dict(scene=scene, export=exported, study=dict(schema=1, **self.request),
                      installed=dict(shirt="skinned", cape="cloth"))
        def review(live=False):
            receipt = self.pin(dict(scene=scene, export=exported, garments=dict(shirt="skinned", cape="cloth")))
            return stages.review_garments(self.root, packet, dict(scene=scene),
                                          {"garment-assessment": self.pin(report), "scene-receipt": receipt},
                                          verify_media=live)
        pieces, pins = review()
        self.assertEqual(pieces["cape"]["choice"], "cloth")
        with self.assertRaisesRegex(ValueError, "Decode"):
            review(live=True)
        packet["garment-motion"] = self.pin("replacement-motion")
        with self.assertRaises(ValueError):
            review()
        packet["garment-motion"] = self.inputs["motion"]
        packet["supplied"]["export"]["export"] = report["export"] = self.pin("new-export")
        with self.assertRaises(ValueError):
            review()
        packet["supplied"]["export"]["export"] = report["export"] = exported
        report["installed"]["shirt"] = "cloth"
        with self.assertRaises(ValueError):
            review()
        report["installed"]["shirt"] = "skinned"
        report["scene"] = self.pin("replacement")
        with self.assertRaises(ValueError):
            review()
        report["scene"] = scene
        capture = self.pin(["playback", "cloth"])
        self.assertIn(capture, pins.values())
        (self.root/capture["path"]).write_bytes(b"stale")
        with self.assertRaises(ValueError):
            review()

    def test_mismatch_and_staleness(self):
        self.trial()
        self.refresh(mismatched=True)
        self.call(error=True)
        self.refresh()
        self.assertEqual(self.call()["cape"]["choice"], "cloth")
        for key, pin in self.inputs.items():
            path = self.root/pin["path"]
            data = path.read_bytes()
            path.write_bytes(b"changed")
            self.call(error=True)
            path.write_bytes(data)
        self.request["trials"]["shirt"] = self.trial_data
        self.call(error=True)


if __name__ == "__main__":
    unittest.main()
