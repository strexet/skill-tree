"""Reopen synthetic design observations through the two reference commands."""
from copy import deepcopy
from pathlib import Path
import json
import subprocess
import sys
import runpy
import unittest

folder = Path(__file__).parent
character = runpy.run_path(str(folder/"test-art-handoff-character.py"))
location = runpy.run_path(str(folder/"test-art-handoff-location.py"))
pack, sources = character["pack"], character["sources"]
base = character["base"]
pin = character["pin"]


class Match(unittest.TestCase):
    def make(self, actor):
        case = (character["Character"] if actor else location["Location"])()
        case.setUp()
        self.addCleanup(case.doCleanups)
        if actor:
            case.build()
            case.panel("design", "detail", "complete", "design", camera="front", instance="outfit")
        return self.review_packet(case, actor)

    def review_packet(self, case, actor):
        packet = case.produce()
        self.assertEqual(packet["status"], "ready", packet["issues"])
        rows = {r["panel"]["id"]: r for r in case.request["panels"]}
        sample = rows["original"]
        kind = "character" if actor else "location"
        values = dict(dimensions={"height": 1.8, "width": .8, "depth": .4}, landmarks={"eye": [3, 5]}, fit={"offset": 0},
                      identity="amber eyes" if actor else "timber frame", fixes={"edge": "continuous"})
        expected = {}
        for name, row in rows.items():
            meta = row["panel"]
            if name == "original":
                continue
            delta = {key: dict(value=meta[key], reason="approved study") for key in ("pose", "camera", "framing", "scale", "style")
                     if sample["panel"][key] != meta[key]}
            expected[name] = dict(values=deepcopy(values), permitted=delta)
        view = "design" if actor else "scene-front"
        baseline = dict(sample=pin(sample), kind=kind, design=view, expected=expected,
                        series="unresolved" if actor else "consistent", silhouette=[1, 4, 2])
        baseline_pin = case.put(baseline)
        owner = case.put(dict(kind="owner-approval", scope="whole-image", asset="pilot", target_use="model",
                              revision="original", image_sha256=sample["panel"]["image"]["sha256"],
                              baseline_sha256=baseline_pin["sha256"]))
        reports = {}
        for name, target in expected.items():
            report = dict(panel=pin(rows[name]), baseline=baseline_pin, id=name,
                          observation="Measured the approved edge on "+name, values=target["values"])
            if name == view:
                report["silhouette"] = baseline["silhouette"]
            reports[name] = case.put(report)
        selection = dict(schema=1, packet=case.put(packet), asset="pilot", target_use="model", selectors=list(rows))
        request = dict(schema=1, selection=selection, baseline=baseline_pin, approval=owner, reports=reports)
        return case, request, packet

    def test_location(self):
        self.assertIn("compare-references", base["stages"].COMMANDS)
        case, request, packet = self.make(False)
        reply = base["stages"].execute(case.root, "study", "compare-references", request)
        self.assertEqual(reply["status"], "matched")
        query = case.put(request)
        for args in ([base["SCRIPTS"]/"2d-workflow.py", case.root, "--compare-references",
                      "--input", case.root/query["path"]],
                     [base["SCRIPTS"]/"3d-stages.py", "--root", case.root, "--run", "study",
                      "compare-references", "--input", query["path"]]):
            self.assertEqual(json.loads(subprocess.check_output([sys.executable, "-B", *args])), reply)
        pin_path = case.root/request["reports"]["lamp-front"]["path"]
        pin_path.write_bytes(b"{}")
        changed = pack.evaluate(case.root, request, packet, base["workflow"]["load_resource"])
        self.assertEqual([x["id"] for x in changed["issues"]], ["lamp-front"])

    def test_character(self):
        self.assertIn("compare-references", base["stages"].COMMANDS)
        case, request, packet = self.make(True)
        load = base["workflow"]["load_resource"]
        self.assertEqual(pack.compare(case.root, request, load)["status"], "matched")
        original = deepcopy(request)
        def evaluate():
            return pack.evaluate(case.root, request, packet, load)
        for key, value in [("identity", "blue eyes"), ("dimensions", {"height": 1.9}),
                           ("fit", {"offset": .2}), ("landmarks", {"eye": [5, 3]}), ("fixes", {})]:
            report = sources.object_record((case.root/request["reports"]["case-side"]["path"]).read_bytes(), "test")
            report["values"][key] = value
            request["reports"]["case-side"] = case.put(report)
            issue = evaluate()["issues"]
            self.assertEqual([(i["id"], i["shot"]) for i in issue], [("case-side", "side")])
            request = deepcopy(original)
            self.assertEqual(evaluate()["status"], "matched")
        request["reports"].pop("shirt-top")
        self.assertEqual(evaluate()["status"], "correction")
        request = deepcopy(original)
        neutral = next(row for row in packet["request"]["panels"] if row["panel"]["id"] == "body-front")
        neutral["panel"]["pose"] = "jump"
        self.assertIn("presentation", evaluate()["issues"][0]["reason"])
        neutral["panel"]["pose"] = "t-pose"
        design = packet["request"]["panels"][-1]
        design["panel"]["framing"] = [0, 0, 5, 5]
        self.assertEqual(evaluate()["status"], "correction")
        request["approval"] = case.put({"scope": "whole-image"})
        with self.assertRaises(ValueError):
            evaluate()


if __name__ == "__main__":
    unittest.main()
