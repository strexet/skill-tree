"""Public sequence repair controls using indexed PNGs and local recorded inputs."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-tracks.py")))
load, sources = base["load"], base["sources"]


class Project(base["Sequence"]):
    def make_view(self, view, faults, count=48):
        seq = self.clip("seam")
        seq.update(view=view, duration=f"{count}/12")
        frame = seq["frames"][0]
        self.good = frame["image"]
        seq["frames"] = [dict(frame, time=f"{i}/12", revision=f"frame-{i}",
                              image=self.bad if i in faults else self.good) for i in range(count)]
        order = {k: seq[k] for k in ("shot", "view", "layer", "loop", "duration", "rate")}
        order.update(revision="initial", frames=[dict(time=f["time"], image=f["image"]) for f in seq["frames"]])
        return self.pin(view+".json", dict(action="review", sequence=seq, author="creator",
                        order=self.pin(view+"-order.json", order), packet=view+".html"))

    def setup_repair(self, faults=(18, 19, 35), paired=False, count=48):
        self.bad = self.pin("bad.png", self.png(40, 16, [
            ([7, 5, 10, 8], [0, 0, 0, 255]), ([18, 11, 21, 14], [20, 45, 205, 255]),
            ([17, 2, 20, 5], [230, 160, 15, 255]), ([7, 8, 10, 11], [245, 245, 245, 255])]))
        views = [self.make_view("front", faults, count)]
        if paired:
            views.append(self.make_view("side", (), count))
        self.base = dict(asset="paw", revision="original")
        sources.register(self.root, self.base | dict(status="working", image="bad.png", target_use="clip"))
        self.mask = self.mask_at(7)
        self.repair = dict(action="repair", cause="drawing", views=views, budget=1, attempt=1, edits=[
            dict(view="front", frame=i, track="paw", finding="appearance", reason="Restore left paw",
                 base=self.base, candidate=self.good, mask=self.mask) for i in faults])

    def mask_at(self, x):
        region = {"rectangle": [x, 5, 3, 3]}
        samples = load("2d-pixels").raster_regions([region], [40, 16], sources).to_bytes(40 * 16, "little")
        return self.pin(f"mask{x}.png", load("2d-pixels").encode_png(
            {"pixel_format": "gray", "color_chunks": {}}, [40, 16], samples, 1, load("2d-images")))

    def call_repair(self, **kw):
        return load("2d-recovery").sequence(self.root, self.repair | kw, base["base"]["route"], load, sources)

    def visual_notes(self, result):
        return {v: self.pin(v+"-visual.json", dict(identity=r["review_identity"], reviewer="artist",
                checks={k: dict(result="pass", observation="Consistent paws") for k in r["panels"]}))
                for v, r in result["reports"].items()}


class Repair(Project):
    def prepare_recorded_drawing(self):
        self.setup_repair([1], count=4)
        task = self.repair["edits"][0]
        task.pop("candidate")
        planned = self.call_repair(action="plan-repair")
        self.assertEqual(planned["remaining"], 1)
        plan = planned["plans"][0]["plan"]
        spec = dict(provider=dict(id="fixture", routes=["masked-edit"], settings=[]),
                    prompt=task["reason"], images=[dict(role="base", file=self.bad)], mask=self.mask,
                    repair_plan=plan, repair_adapter=dict(frame="top-left source pixels", alpha="straight",
                                                         size=[40, 16], polarity="white-edits"))

        def call(action, **data):
            return load("2d-provider").operate(self.root, dict(action=action, attempt="paw", **data),
                    load("2d-images"), load("2d-findings"), sources, load=load)

        attempt = call("prepare", spec=spec)
        sha = attempt["request_sha256"]
        call("claim", request_sha256=sha, reference="fixture")
        output = attempt["output_directory"] + "/restored.png"
        pin = self.pin(output, (self.root / self.good["path"]).read_bytes())
        call("record", request_sha256=sha, result=dict(status="succeeded", reference="fixture", outputs=[output]))
        task["provider"] = dict(attempt="paw", request_sha256=sha, output=0, image=pin)
        return plan

    def test_recorded_provider_drawing(self):
        plan = self.prepare_recorded_drawing()
        result = self.call_repair()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["intervals"][0]["edit"]["plan"], plan)
        self.assertEqual(result["intervals"][0]["edit"]["protection"]["mismatched_pixels"], 0)

    def test_drawing_coverage(self):
        self.setup_repair([1], count=4)
        task = self.repair["edits"][0]
        task["coverage"] = self.mask_at(6)
        with self.assertRaisesRegex(ValueError, "coverage"):
            self.call_repair(action="plan-repair")
        layer = bytearray(40 * 16)
        layer[5 * 40 + 8] = 128
        pixels, images = load("2d-pixels"), load("2d-images")
        raw = pixels.encode_png({"pixel_format": "gray", "color_chunks": {}}, [40, 16], layer, 1, images)
        task["coverage"] = self.pin("weight.png", raw)
        task["candidate"] = self.pin("white.png", self.png(40, 16, [([0, 0, 40, 16], [255, 255, 255, 255])]))
        plan = self.call_repair(action="plan-repair")["plans"][0]["plan"]
        self.assertEqual(json.loads((self.root / plan["path"]).read_bytes())["plan"]["coverage"], task["coverage"])
        result = self.call_repair()["intervals"][0]["edit"]
        _, decoded = images.image(self.root, result["candidate"], "result", sources)
        offset = (5 * 40 + 7) * 4
        self.assertEqual(decoded["pixels"][offset:offset+8], bytes([0, 0, 0, 255, 128, 128, 128, 255]))

    def test_scoped(self):
        self.setup_repair(paired=True)
        self.pin("request.json", self.repair)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(base["base"]["workflow"]["main"]([str(self.root), "--recover-sequence", "--input",
                             str(self.root / "request.json"), "--save", "report.json"]), 0)
        report = json.loads((self.root / "report.json").read_bytes())
        self.assertEqual(report["status"], "review")
        self.assertEqual(set(report["reports"]), {"front", "side"})
        self.assertEqual([x["frame"] for x in report["intervals"]], [18, 19, 35])
        self.assertEqual(report["intervals"][0]["neighbors"], [17, 19])
        for item in report["intervals"]:
            proof = item["edit"]["protection"]
            self.assertEqual((proof["mismatched_pixels"], proof["protected_pixels"]), (0, 631))
        for view, candidate in report["candidates"].items():
            old = json.loads((self.root / (view+".json")).read_bytes())["sequence"]["frames"]
            changed = [i for i, f in enumerate(candidate["sequence"]["frames"]) if f != old[i]]
            self.assertEqual(changed, [] if view == "side" else [18, 19, 35])
            self.assertEqual(report["reports"][view]["observed"], 48)
            self.assertIn("loop-twice", report["reports"][view]["panels"])

    def test_exhaustion(self):
        self.setup_repair([1], count=4)
        self.repair["edits"][0]["candidate"] = self.bad
        report = self.call_repair()
        self.assertEqual(report["status"], "rejected")
        self.assertTrue(report["reports"]["front"]["findings"])
        stopped = self.call_repair(attempt=2)
        self.assertEqual(stopped["status"], "exhausted")
        self.assertEqual(stopped["history"], [report["decision"]])
        sources.verify_source_image(self.root, self.good, "unchanged")
        with self.assertRaises(ValueError):
            self.call_repair(attempt=2, budget=2)

    def test_authority(self):
        self.setup_repair([1], count=4)
        task = self.repair["edits"][0]
        for cause, producer in (("3d", "3d"), ("guide", "source-key")):
            self.assertEqual(self.call_repair(cause=cause, target="step")["producer"], producer)
        with self.assertRaisesRegex(ValueError, "localized"):
            self.call_repair(edits=[dict(task, frame=0)])
        with self.assertRaisesRegex(ValueError, "outside"):
            self.call_repair(edits=[dict(task, mask=self.mask_at(6))])
        with self.assertRaisesRegex(ValueError, "Ineligible"):
            self.call_repair(edits=[dict(task, donor=dict(revision=self.base))])
        view = json.loads((self.root / "front.json").read_bytes())
        order = json.loads((self.root / "front-order.json").read_bytes())
        view["order"] = self.pin("render-order.json", dict(order, origin="rendered"))
        self.assertEqual(self.call_repair(views=[self.pin("render.json", view)])["producer"], "3d")

    def test_explicit_approval(self):
        self.prepare_recorded_drawing()
        notes = self.visual_notes(self.call_repair())
        reviewed = self.call_repair(visual=notes)
        self.assertEqual(reviewed["status"], "awaiting-owner")
        identity = reviewed["approval_identity"]
        accepted = self.pin("owner.json", dict(identity, owner="fixture", decision="accept"))
        self.assertEqual(self.call_repair(visual=notes, approval=accepted)["status"], "accepted")
        with self.assertRaisesRegex(ValueError, "Approval"):
            self.call_repair(visual=notes, approval=self.pin("stale.json", dict(identity, revision="old",
                             owner="fixture", decision="accept")))


if __name__ == "__main__":
    unittest.main()
