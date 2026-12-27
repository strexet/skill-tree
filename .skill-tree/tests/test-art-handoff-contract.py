"""Local synthetic decisions only. No live approval or model operation."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import runpy

SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
workflow = runpy.run_path(str(SCRIPTS / "2d-workflow.py"))
sources = workflow["sources"]
png = workflow["load_resource"]("2d-regression").fixture_image
stages = workflow["load_resource"]("3d-stages")


class Workshop(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.request = dict(asset="pilot", target_use="model", panels=[])
        self.index = 0

    def put(self, value, suffix=".json"):
        self.index += 1
        path = self.root / (str(self.index) + suffix)
        path.write_bytes(value if isinstance(value, bytes) else sources.record_content(value))
        return sources.file_pin(self.root, path.name, "control")

    def panel(self, name, role="color", part="body", shot="front", *, pair=None,
              scope="whole-image", unresolved=False, fail=None, pose="neutral", paint=False,
              changes=None, origin=None, style="realistic", **extra):
        shade = 20 + self.index % 180
        tone = [shade]*3 if role == "clay" and not paint else [shade, 200, 15]
        image = self.put(png(12, 12, [([0, 0, 12, 12], tone+[255]),
                                     ([3, 3, 9, 9], [shade+10]*3+[255])]), ".png")
        inputs = []
        if pair:
            source = (origin or pair)["panel"]
            inputs.append(dict(role="color", path=source["image"]["path"],
                               source_revision=dict(asset="pilot", revision=source["revision"])))
        record = sources.register(self.root, dict(asset="pilot", revision=name, target_use="model",
                                                  image=image["path"], status="accepted", inputs=inputs))
        meta = dict(id=name, role=role, part=part, instance="a", shot=shot, style=style,
                    camera=shot, scale=1, framing=[0, 0, 12, 12], coordinates="xyz-up-y",
                    pose=pose, side="left", attachments={"belt": [0, 1, 0]},
                    landmarks={"mid": [6, 6]}, protected=["outline"], revision=name,
                    record_sha256=record["record_sha256"], image=image, changes=changes or {},
                    comparison="unresolved" if unresolved else "matched")
        if pair:
            meta["color"] = {k: pair["panel"][k] for k in ("id", "revision", "record_sha256", "image")}
        meta.update(extra)
        identity = dict(asset="pilot", target_use="model", view=shot, revision=name,
                        panel_sha256=sources.digest(sources.record_content(meta)), candidate_sha256=image["sha256"])
        checks = ["target", "seam", "full-frame", "thumbnail", "neighbors", "property:outline"]
        checks.extend("property:fix-" + key for key in meta["changes"])
        if role == "clay":
            checks += ["property:relief", "property:no-paint"]
        verdict = {k: "fail" if k == fail else "pass" for k in checks}
        observations = {k: dict(check=k, result=v, observation=f"Examined the visible rim for {k}")
                        for k, v in verdict.items()}
        report = self.put(dict(identity=identity, panels=observations))
        visual = self.put(dict(identity, kind="2d-visual-verdict", checks=verdict, evidence=[report]))
        owner = self.put(dict(identity, kind="owner-approval", image_sha256=image["sha256"], scope=scope))
        row = dict(panel=meta, approval=owner, visual=visual)
        self.request["panels"].append(row)
        return row

    def produce(self):
        return workflow["load_resource"]("2d-reference-pack").produce(
            self.root, self.request, sources, workflow["load_resource"])

    def consume(self, packet, **overrides):
        params = dict(schema=1, asset="pilot", target_use="model", packet=packet,
                      selectors=[row["panel"]["id"] for row in self.request["panels"]])
        return stages.execute(self.root, "study", "reference-pack", params | overrides)


class Exchange(Workshop):
    def test_round_trip(self):
        self.assertIn("reference-pack", stages.COMMANDS)
        self.panel("example", "concept", "sample")
        color = self.panel("front")
        self.panel("matched", "clay", pair=color)
        self.panel("outfit", "color", "complete", "side", style="stylized")
        self.panel("top", "detail", "component", "top")
        self.panel("step", "motion", "assembly", "rear", pose="stride")
        self.panel("ground", "color", "terrain", "plan")
        question = self.put(self.request)
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS/"2d-workflow.py"), str(self.root),
                                 "--reference-pack", "--input", str(self.root/question["path"]),
                                 "--save", "pack.json"], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        packet = sources.file_pin(self.root, "pack.json", "response")
        selection = self.put(dict(schema=1, asset="pilot", target_use="model", packet=packet,
                                  selectors=[row["panel"]["id"] for row in self.request["panels"]]))
        delivery = subprocess.run([sys.executable, "-B", str(SCRIPTS/"3d-stages.py"), "--root", str(self.root),
                                   "--run", "study", "reference-pack", "--input", selection["path"]],
                                  capture_output=True)
        self.assertEqual(delivery.returncode, 0, delivery.stderr)
        received = self.consume(packet)
        self.assertEqual(received, json.loads(delivery.stdout))
        self.assertEqual(received, json.loads(result.stdout))
        self.assertEqual(received["status"], "ready")
        self.assertEqual(received["request"], self.request)
        for kwargs in (dict(schema=False), dict(asset="other"), dict(target_use="texture"), dict(selectors=["matched"])):
            with self.assertRaises(ValueError):
                self.consume(packet, **kwargs)
        with self.assertRaises(ValueError):
            self.consume(dict(packet, sha256="0"*64))
        (self.root/color["panel"]["image"]["path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "front"):
            self.consume(packet)

    def test_blockers(self):
        self.assertIn("reference-pack", stages.COMMANDS)
        base = self.panel("base")
        self.panel("region", scope={"region": "eye"})
        self.panel("pose", "clay", pair=base, pose="step")
        self.panel("wrong", "clay", pair=self.panel("side", shot="side"))
        self.panel("origin", "clay", pair=base, origin=self.panel("alternate", shot="rear"))
        self.panel("fix", changes={"hem": "applied"}, fail="property:fix-hem")
        self.panel("relief", "clay", pair=base, fail="property:relief")
        self.panel("paint", "clay", pair=base, paint=True)
        self.panel("change", changes={"hem": "pending"})
        self.panel("angle", shot="oblique", unresolved=True)
        self.panel("missing").pop("approval")
        self.panel("changed")["panel"]["record_sha256"] = "0"*64
        self.panel("rescope")["panel"]["side"] = "right"
        result = self.produce()
        self.assertEqual(result["status"], "correction")
        self.assertEqual({r["id"] for r in result["issues"]},
                         {"region", "pose", "wrong", "origin", "fix", "relief", "paint", "change", "angle", "missing",
                          "changed", "rescope"})
        self.assertIn("oblique", [r["shot"] for r in result["issues"]])
        with self.assertRaises(ValueError):
            self.consume(self.put(result))

    def test_saved_response_reopens_reviews(self):
        self.assertIn("reference-pack", stages.COMMANDS)
        row = self.panel("sample")
        result = self.produce()
        self.assertEqual(result["status"], "ready")
        packet = self.put(result)
        altered = copy.deepcopy(result)
        altered["request"]["panels"][0]["panel"]["pose"] = "turn"
        with self.assertRaises(ValueError):
            self.consume(self.put(altered))
        (self.root/row["visual"]["path"]).write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "sample"):
            self.consume(packet)


if __name__ == "__main__":
    unittest.main()
