"""Model and instance bindings at the stage submission boundary."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

dispatch = runpy.run_path(str(Path(__file__).with_name("test-art-handoff-dispatch.py")))
stages = dispatch["stages"]


def submission(art, attempt, revision, previous=None, changed=None):
    spec = attempt["packet"]["assembly"]
    artifacts = {name: art.artifact((revision+name).encode()) for name in ("blend", *spec["views"])}
    results = {}
    for key, job in attempt["components"].items():
        if previous and key != changed:
            results[key] = previous[key]
            continue
        model = art.artifact((revision+"model"+key).encode())
        results[key] = art.artifact(dict(component=key, job=job["id"], model=model,
                                         mesh=key+"-mesh-"+revision, size=spec["sizes"][key]))
    objects = {}
    for name, row in spec["objects"].items():
        key = row["component"]
        record = stages.read_pin(art.root, results[key], "test-model")
        objects[name] = dict(row, object="instance-"+name, mesh=record["mesh"], job=record["job"],
                             size=record["size"], contact=row["position"])
    views = {name: dict(row, render=artifacts[name]) for name, row in spec["views"].items()}
    report = dict(origin="fixture", attempt=attempt["id"], blend=artifacts["blend"],
                  results=results, objects=objects, views=views)
    if "neutral-fit" in spec:
        report["neutral-fit"] = {name: {s: dict(target=t, overlap=True, mount_mm=0, clearance_mm=3)
                                        for s, t in shots.items()} for name, shots in spec["neutral-fit"].items()}
    return report, artifacts


class Assembly(unittest.TestCase):
    def test_repair_keeps_late_comparison(self):
        art, _, comparison = dispatch["Components"].workshop(self, True, False)
        start = art.begin("blockout")
        report, artifacts = submission(art, start, "r1")
        draft = art.submit(start, dict(protected={}, assembly=art.artifact(report)), "r1", artifacts)
        art.review(draft, failing="ridge")
        art.call("repair", stage="blockout", attempt=start["id"],
                 resolution=dict(method="shape", reason="fix ridge"))
        with self.assertRaisesRegex(ValueError, "planned comparison"):
            art.call("begin", stage="blockout", actor="author", **{"model-comparison": art.artifact(comparison)})
        self.assertEqual(art.begin("blockout")["packet"]["inputs"], start["packet"]["inputs"])

    def test_return_and_replace(self):
        self.assertTrue(hasattr(stages.stage_checks, "verify_assembly"))
        for actor in (True, False):
            art, _, _ = dispatch["Components"].workshop(self, actor, False)
            attempt = art.begin("blockout")
            report, artifacts = submission(art, attempt, "r1")
            def submit(value, revision):
                return art.submit(attempt, dict(protected={}, assembly=art.artifact(value)), revision, artifacts)
            if actor:
                bad = deepcopy(report)
                bad["neutral-fit"]["case"]["front"]["clearance_mm"] = -2
                with self.assertRaisesRegex(ValueError, "collision"):
                    submit(bad, "r1")
            key = "case" if actor else "east"
            peer = "wand" if actor else "tree"
            for name, fault in (
                    ("merge", lambda x: x[key].update(mesh=x[peer]["mesh"])),
                    ("identity", lambda x: x[key].update(object=x[peer]["object"])),
                    ("placement", lambda x: x[key].update(position=[4, 4, 4])),
                    ("contact", lambda x: x[key].update(contact=[0, 5, 0])),
                    ("size", lambda x: x[key].update(size=[7, 7, 7])),
                    ("layer", lambda x: x[key].update(layer=42)),
                    ("parent", lambda x: x[key].update(parent="wrong")),
                    ("stale", lambda x: x[key].update(job="superseded")),
                    ("missing", lambda x: x.pop(peer))):
                bad = deepcopy(report)
                fault(bad["objects"])
                with self.subTest(actor=actor, name=name), self.assertRaises(ValueError):
                    submit(bad, "r1")
            bad = deepcopy(report)
            bad["views"]["front"]["landmarks"] = {}
            with self.assertRaises(ValueError):
                submit(bad, "r1")
            valid = submit(report, "r1")
            art.review(valid)
            art.approve(valid)
            initial = art.call("inspect")["state"]["stages"]["blockout"]["current"]
            art.call("revise", stage="blockout", attempt=attempt["id"],
                     resolution=dict(method="replace", reason="one part", inputs=attempt["packet"]["inputs"]))
            attempt = art.begin("blockout")
            changed = "case" if actor else "lamp"
            updated, artifacts = submission(art, attempt, "r2", report["results"], changed)
            self.assertEqual([k for k in updated["results"] if updated["results"][k] != report["results"][k]],
                             [changed])
            with self.assertRaises(ValueError):
                submit(report, "r2")
            prior = art.call("inspect")["state"]["stages"]["blockout"]["history"][-1]
            self.assertEqual(prior["seal"], initial["seal"])
            valid = submit(updated, "r2")
            art.review(valid)
            art.approve(valid)
            self.assertEqual(art.call("inspect")["stages"]["blockout"], "accepted")
            (art.root/updated["results"][changed]["path"]).write_bytes(b"{}")
            self.assertEqual(art.call("inspect")["stages"]["blockout"], "stale")


if __name__ == "__main__":
    unittest.main()
