"""Public exports from independently reviewed local playback fixtures."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import contextlib
import io
import json
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-playback.py")))
workflow = base["base"]["base"]["workflow"]


class Export(base["Sequence"]):
    def prepare(self, loop=False, rate=12, hold=2, count=3):
        self.seq = self.clip()
        self.seq.update(duration=str(Fraction(count*hold, rate)), rate=rate, loop=loop)
        frames = []
        for i in range(count):
            frame = deepcopy(self.seq["frames"][i])
            facts, image = workflow["load_resource"]("2d-images").image(
                self.root, frame["image"], "frame", base["sources"])
            samples = bytearray(image["pixels"])
            samples[3:40*4:4] = bytes(40)
            samples[40*4+3] = 128
            raw = workflow["load_resource"]("2d-pixels").encode_png(
                image, facts["size"], samples, 4, workflow["load_resource"]("2d-images"))
            frame["image"] = self.pin(f"drawing{i}.png", raw)
            matte = workflow["load_resource"]("2d-pixels").encode_png(
                {"pixel_format": "gray", "color_chunks": {}}, facts["size"], samples[3::4], 1,
                workflow["load_resource"]("2d-images"))
            frame["foreground"] = self.pin(f"coverage{i}.png", matte)
            for j in range(hold):
                frames.append(dict(frame, time=str(Fraction(len(frames), rate))))
        self.seq["frames"] = frames
        self.seq["events"] = [dict(kind="hold", index=i) for i in range(len(frames)) if i % hold]
        if loop:
            self.seq["events"].append(dict(kind="cut", index=0))
        self.spec.update(shot="take", layer="actors", duration=self.seq["duration"], loop=loop, mode="sprites",
                         generation_rate=rate//hold, playback_rate=rate, events=[dict(kind="beat", time=0)])
        self.spec["keys"][0].update(image=frames[0]["image"], revision="take-alpha", origin="supplied")
        frozen = workflow["route"](self.root, self.request)
        order = {k: self.seq[k] for k in ("shot", "view", "layer", "loop", "duration", "rate")}
        order.update(revision=frozen["animation"]["revision"],
                     frames=[dict(time=f["time"], image=f["image"]) for f in frames])
        self.options = dict(author="creator", packet="review.html", order=self.pin("order.json", order),
                            session=self.pin("take.json", frozen))
        self.seq = json.loads(json.dumps(self.seq, sort_keys=True))
        report = self.check(self.seq, "review", **self.options)
        self.assertEqual(report["technical"], "pass", report["findings"])
        self.job = dict(action="sprites", sequence=self.seq, **self.options, visual=base["Playback"].note(self, report),
                        output="export", pivot=[20, 15])

    def invoke(self, error=False, **more):
        self.pin("job.json", dict(self.job, **more))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = workflow["main"]([str(self.root), "--animate", "--input", str(self.root / "job.json")])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 2 if error else 0, data)
        return data


class Sprites(Export):
    def test_missing_coverage(self):
        self.prepare()
        for frame in self.seq["frames"]:
            frame.pop("foreground")
        with self.assertRaisesRegex(ValueError, "coverage"):
            self.check(self.seq, "review", **self.options)
        self.invoke(error=True)
        self.assertFalse((self.root / "export").exists())

    def test_roundtrip(self):
        self.prepare()
        self.invoke(error=True, visual=None)
        self.assertFalse((self.root / "export").exists())
        self.invoke()
        self.invoke(verify=True)
        path = self.root / "export/manifest.json"
        m = json.loads(path.read_text())
        self.assertEqual(m["frames"], [0, 0, 1, 1, 2, 2])
        self.assertEqual(m["drawings"][0]["source_revision"], "take-alpha")
        self.assertEqual(m["events"], self.spec["events"])
        self.assertEqual(m["drawings"][0]["offset"], [0, 1])
        self.assertEqual(m["drawings"][0]["pivot"], [20, 14])
        self.assertEqual(m["drawings"][-1]["duration"], "1/6")
        self.assertFalse(m["loop"])
        for field in ("offset", "duration", "pivot", "frames"):
            bad = deepcopy(m)
            if field == "frames":
                bad[field].reverse()
            else:
                del bad["drawings"][0][field]
            self.pin("export/manifest.json", bad)
            self.invoke(error=True, verify=True)
        self.pin("export/manifest.json", m)
        atlas = self.root / "export/atlas.png"
        images = workflow["load_resource"]("2d-images")
        image = images.decode(atlas.read_bytes(), "atlas")
        rgba = bytearray(image["pixels"])
        rgba[3] = 0
        atlas.write_bytes(workflow["load_resource"]("2d-pixels").encode_png(
            image, m["atlas_size"], rgba, 4, images))
        self.invoke(error=True, verify=True)

    def test_padding(self):
        self.prepare(count=5)
        self.invoke()
        atlas = self.root / "export/atlas.png"
        images = workflow["load_resource"]("2d-images")
        image = images.decode(atlas.read_bytes(), "atlas")
        rgba = bytearray(image["pixels"])
        self.assertEqual(rgba[-1], 0)
        rgba[-1] = 255
        atlas.write_bytes(workflow["load_resource"]("2d-pixels").encode_png(
            image, image["size"], rgba, 4, images))
        self.invoke(error=True, verify=True)

    def test_loop(self):
        self.prepare(loop=True)
        self.job["pivot"] = [0.1, 0.1]
        self.invoke()
        self.assertEqual(self.invoke(verify=True)["exposures"], 6)
        (self.root / "drawing1.png").write_bytes(self.png(40, 16))
        self.invoke(error=True, verify=True)


if __name__ == "__main__":
    unittest.main()
