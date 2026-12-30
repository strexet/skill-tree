"""Decode actual media produced from the public review route."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import json
import runpy
import subprocess
import unittest
from unittest.mock import patch

base = runpy.run_path(str(Path(__file__).with_name("test-animation-sprites.py")))
workflow = base["workflow"]


class Media(base["Export"]):
    def take(self, rate, count, hold, gif=False):
        self.seq = self.clip()
        self.seq.update(duration=str(Fraction(count*hold, rate)), rate=rate, loop=gif)
        frames = []
        for i in range(count):
            frame = deepcopy(self.seq["frames"][0])
            regions = [([0, 0, 40, 16], [25, 30, 45, 255]), ([0, 0, 5, 2], [40+i*6, 90, 60, 255])]
            if gif:
                regions.append(([10, 0, 40, 1], [0, 0, 0, 0]))
            for o in frame["observations"]:
                regions.append((o["region"], dict(red=[220,30,40,255], blue=[20,45,205,255],
                               gold=[230,160,15,255], white=[245]*3+[255])[o["feature"]]))
            frame["image"] = self.pin(f"s{i}.png", self.png(40, 16, regions))
            for j in range(hold):
                frames.append(dict(frame, time=str(Fraction(len(frames), rate))))
        self.seq["frames"] = frames
        self.seq["events"] = [dict(kind="hold", index=i) for i in range(len(frames)) if i % hold]
        self.seq = json.loads(json.dumps(self.seq, sort_keys=True))
        self.spec.update(shot="take", layer="actors", duration=self.seq["duration"], loop=gif,
                         generation_rate=rate//hold, playback_rate=rate)
        session = workflow["route"](self.root, self.request)
        order = {k: self.seq[k] for k in ("shot", "view", "layer", "loop", "duration", "rate")}
        order.update(revision=session["animation"]["revision"],
                     frames=[dict(time=f["time"], image=f["image"]) for f in frames])
        self.options = dict(author="creator", packet="review.html", order=self.pin("order.json", order),
                            session=self.pin("take.json", session))
        review = self.check(self.seq, "review", **self.options)
        self.assertEqual(review["technical"], "pass", review["findings"])
        self.job = dict(action="media", sequence=self.seq, **self.options,
                        visual=base["base"]["Playback"].note(self, review),
                        output="media", format="gif" if gif else "mp4", alpha=gif)

    def test_comparison(self):
        self.take(24, 4, 1)
        load = workflow["load_resource"]
        self.assertTrue(hasattr(load("2d-playback"), "verify_comparison"))
        expected = [0, 1, 0, 1, 0, 0, 1, 1]
        colors = [[255, 0, 0, 255], [0, 130, 0, 255]]
        refs = [self.pin(f"tile{i}.png", self.png(40, 16, [
            ([0, 0, 20, 16], colors[i]), ([20, 0, 40, 16], [20+i*200]*3+[255])])) for i in (0, 1)]
        def review(name, order, swap=False):
            for j, index in enumerate(order):
                path = self.root / f"pos{j}.png"
                path.write_bytes((self.root/refs[index]["path"]).read_bytes())
            cmd = ["ffmpeg", "-v", "error", "-framerate", "24", "-i", str(self.root/"pos%d.png")]
            if swap:
                cmd.extend(["-vf", "hflip"])
            movie = self.root / (name+".mp4")
            subprocess.run([*cmd, "-c:v", "libx264rgb", "-crf", "0", "-movflags", "faststart", str(movie)], check=True)
            data = dict(movie=self.pin(movie.name, movie.read_bytes()), order=self.options["order"],
                        panels={"left": [0, 0, 20, 16], "right": [20, 0, 20, 16]}, references=refs, exposures=expected)
            result = self.check(self.seq, "review", **dict(self.options, packet=name+".html",
                                comparison=self.pin(name+".json", data)))
            self.assertEqual(result["review_identity"]["comparison"]["movie"], data["movie"])
        review("normal", expected)
        for name, sequence in (("freeze", [0]*8), ("shift", expected[1:]+[0]), ("swap", expected)):
            with self.assertRaisesRegex(ValueError, "left.*exposure"):
                review(name, sequence, name == "swap")
            self.assertTrue((self.root/(name+".mp4")).exists())
        (self.root/"tile1.png").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Changed"):
            self.check(self.seq, "review", **dict(self.options, packet="again.html",
                       comparison=workflow["sources"].file_pin(self.root, "normal.json", "comparison")))

    def test_video(self):
        self.take(24, 12, 2)
        report = self.invoke()
        self.assertEqual(report["unique_images"], 12)
        self.assertEqual((report["drawings"], report["exposures"]), (12, 24))
        self.invoke(verify=True)
        file = self.root / "media/animation.mp4"
        for count, reason in ((24, "pixels"), (25, "coverage")):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "24", "-i",
                            str(self.root / "s0.png"), "-frames:v", str(count), "-c:v", "libx264rgb",
                            "-crf", "0", "-movflags", "faststart", str(file)], check=True)
            self.assertIn(reason, self.invoke(error=True, verify=True)["error"])
        (self.root / "s0.png").write_bytes(self.png(40, 16))
        self.invoke(error=True, verify=True)

    def test_distinct(self):
        self.take(24, 24, 1)
        self.assertEqual(self.invoke()["unique_images"], 24)

    def test_fast(self):
        self.take(60, 4, 1)
        self.assertIn("Unsupported", self.invoke(error=True, fps=30)["error"])
        self.assertIn("alpha", self.invoke(error=True, alpha=True)["error"])
        self.assertEqual(self.invoke()["exposures"], 4)

    def test_preview(self):
        self.take(10, 4, 1, True)
        with patch("shutil.which", return_value=None):
            self.assertIn("unavailable", self.invoke(error=True)["error"])
        self.assertIn("alpha", self.invoke(error=True, format="mp4", alpha=False)["error"])
        self.invoke()
        self.assertTrue(self.invoke(verify=True)["verified"])


if __name__ == "__main__":
    unittest.main()
