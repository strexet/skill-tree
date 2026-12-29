"""Reopen the full inventory. All provider records are local fixtures."""
from pathlib import Path
import runpy
import unittest

folder = Path(__file__).parent
controls = runpy.run_path(str(folder/"test-art-handoff-compare.py"))
fixture = runpy.run_path(str(folder/"test-3d-stages.py"))
stages = fixture["stages"]


class Components(unittest.TestCase):
    def workshop(self, actor, external):
        case = (controls["character"]["Character"] if actor else controls["location"]["Location"])()
        case.setUp()
        self.addCleanup(case.doCleanups)
        if actor:
            case.build()
            case.panel("design", "detail", "complete", "design", camera="front", instance="outfit")
        for entry in list(case.request["panels"]):
            meta = entry["panel"]
            if meta["part"] not in ("terrain", "body", "component"):
                continue
            args = {k: meta[k] for k in ("instance", "scale", "side", "pose", "landmarks", "attachments")}
            case.panel("gray-"+meta["id"], "clay", meta["part"], meta["shot"], pair=entry, **args)
        _, comparison, packet = controls["Match"].review_packet(self, case, actor)
        control = case.put(comparison)
        art = fixture["ArtStages"]()
        art.root, art.sequence = case.root, 0
        shots = ["front", "side", "top"]
        art.plan = {stage: dict(inputs={}, allowed=["shape"], protected=[], shots=shots)
                    for stage in ("references", "clay", "blockout")}
        art.plan["references"]["requirements"] = {"shot-states": dict.fromkeys(shots, "neutral")}
        art.plan["blockout"]["requirements"] = dict(inventory="character" if actor else "location")
        if external:
            art.plan["blockout"]["inputs"]["model-comparison"] = control
        art.call("init", asset="pilot", target="target.test", goal="blockout", fixture=True, stages=art.plan,
                 provider="meshy-cli" if external else "blender", **{"reference-style": {"mode": "realistic"}})
        for stage in ("references", "clay"):
            start = art.begin(stage)
            pins = {k: art.artifact(k.encode()) for k in (stages.ARTIFACTS[stage], *shots)}
            pins.update({f"panel-{i}": r["panel"]["image"] for i, r in enumerate(case.request["panels"])
                         if (stage == "clay") == (r["panel"]["role"] == "clay")})
            candidate = art.submit(start, art.references() if stage == "references" else art.clay(start),
                                   artifacts=pins)
            art.review(candidate)
            art.approve(candidate)
        if not external:
            with self.assertRaisesRegex(ValueError, "Missing model comparison"):
                art.begin("blockout")
            art.call("begin", stage="blockout", actor="author", **{"model-comparison": control})
        return art, case, comparison

    def test_component_jobs(self):
        self.assertIn("model-job", stages.COMMANDS)
        for actor in (False, True):
            for external in (False, True):
                art, case, comparison = self.workshop(actor, external)
                attempt = art.begin("blockout")
                jobs = attempt["components"]
                names = {"body", "shirt", "jacket", "case", "wand"} if actor else {"hill", "pine", "lamp", "tall", "shed"}
                self.assertEqual(set(jobs), names)
                self.assertEqual(len({j["id"] for j in jobs.values()}), len(names))
                self.assertEqual(art.begin("blockout"), attempt)
                key = "case" if actor else "lamp"
                command = dict(stage="blockout", attempt=attempt["id"], component=key)
                with self.assertRaises(ValueError):
                    art.call("model-job", **dict(command, component="unknown"))
                job = art.call("model-job", **command)
                self.assertEqual(job["component"], key)
                self.assertEqual(job["target"], "target.test")
                self.assertEqual(len(job["clay"]), 4 if actor else 3)
                self.assertNotIn("color", job)
                if external:
                    options = dict(component=key, operation="generate", account="studio", input="front",
                                   settings={"model": "meshy-7.1", "texture": False},
                                   estimate={"credits": 30, "basis": "preview"})
                    op = art.provider_call("provider-prepare", attempt, **options)["operation"]
                    self.assertEqual(op, art.provider_call("provider-prepare", attempt, **options)["operation"])
                    self.assertEqual(op["request"]["input"]["pin"], job["clay"]["front"])
                    self.assertEqual(op["request"]["component"], key)
                    with self.assertRaises(ValueError):
                        art.prepare_provider(attempt)
                    grant = art.provider_approval(op)
                    claim = dict(component=key, action="submit", account="studio", available=True, approval=grant)
                    old = case.root/comparison["approval"]["path"]
                    data = old.read_bytes()
                    old.write_bytes(b"{}")
                    with self.assertRaises(ValueError):
                        art.provider_call("provider-claim", attempt, **claim)
                    old.write_bytes(data)
                    with self.assertRaises(ValueError):
                        art.provider_call("provider-claim", attempt, **dict(claim, component="unknown"))
                    lease = art.provider_call("provider-claim", attempt, **claim)
                    self.assertEqual(lease["dispatch"]["input"], job["clay"]["front"])
                    with self.assertRaises(ValueError):
                        art.provider_call("provider-claim", attempt, **claim)
                    art.provider_call("provider-record", attempt, component=key, claim=lease["id"],
                                      result=dict(outcome="pending", task_id="fixture-one"))
                    resumed = art.begin("blockout")["components"][key]["provider-operation"]
                    self.assertEqual(resumed["request"], op["request"])
                    self.assertEqual(resumed["task_id"], "fixture-one")
                for pin in (comparison["baseline"], case.request["panels"][-1]["approval"], job["clay"]["top"]):
                    path = case.root/pin["path"]
                    raw = path.read_bytes()
                    path.unlink()
                    with self.assertRaises(ValueError):
                        art.begin("blockout")
                    with self.assertRaises(ValueError):
                        art.call("model-job", **command)
                    if external:
                        with self.assertRaises(ValueError):
                            art.provider_call("provider-prepare", attempt, **dict(options, component="body" if actor else "hill"))
                    path.write_bytes(raw)
                self.assertEqual(art.call("model-job", **command), job)

    def test_simple_object(self):
        self.assertIn("model-job", stages.COMMANDS)
        case = fixture["ArtStages"]()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.assertNotIn("components", case.provider_attempt())


if __name__ == "__main__":
    unittest.main()
