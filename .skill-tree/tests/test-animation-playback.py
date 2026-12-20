"""Lossless footage and independent review on exact ordered controls."""
from pathlib import Path
import runpy
import subprocess
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-tracks.py")))
Sequence, sources = base["Sequence"], base["sources"]


class Playback(Sequence):
    def setUp(self):
        super().setUp()
        self.seq = self.clip()
        self.seq.update(duration="1/4", frames=self.seq["frames"][:3])
        self.options = dict(author="creator", packet="review.html", order=self.order())

    def order(self):
        order = {k: self.seq[k] for k in ("shot", "view", "layer", "loop", "duration", "rate")}
        order.update(revision="v1", frames=[dict(time=f["time"], image=f["image"]) for f in self.seq["frames"]])
        return self.pin("order.json", order)

    def review(self, **kw):
        return self.check(self.seq, "review", **(self.options | kw))

    def note(self, report, reviewer="second", skip=None):
        return self.pin("review.json", dict(identity=report["review_identity"], reviewer=reviewer,
                        checks={name: dict(result="pass", observation="Continuous left marking")
                                for name in report["panels"] if name != skip}))

    def movie(self, name, order, fps=12):
        data = b"".join((self.root / self.seq["frames"][i]["image"]["path"]).read_bytes() for i in order)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "image2pipe", "-framerate", str(fps), "-i", "pipe:0",
                        "-c:v", "png", "-movflags", "faststart", str(self.root / name)], input=data, check=True)
        return sources.file_pin(self.root, name, "clip")

    def test_existing_clip(self):
        clip = self.movie("good.mov", [0, 1, 2])
        result = self.review(clip=clip)
        self.assertFalse(result["presentation"])
        self.assertEqual(result["review_identity"]["source"], "2D exposures")
        page = (self.root / "review.html").read_text()
        self.assertIn("Adjacent overlay", page)
        self.assertIn("data:image/png", page)
        verified = self.review(clip=clip, visual=self.note(result))
        self.assertTrue(verified["presentation"])
        self.assertEqual(verified["owner"], "unreviewed")
        with self.assertRaisesRegex(ValueError, "content"):
            self.review(clip=self.movie("wrong.mov", [2, 1, 0]))
        with self.assertRaisesRegex(ValueError, "time"):
            self.review(clip=self.movie("timing.mov", [0, 1, 2], 24))

    def test_coverage(self):
        frames = self.seq["frames"]
        fault = self.note(self.review())
        frames[1]["observations"][0]["confidence"] = .9
        with self.assertRaisesRegex(ValueError, "independent"):
            self.review(visual=fault)
        frames[0]["image"], frames[2]["image"] = frames[2]["image"], frames[0]["image"]
        with self.assertRaisesRegex(ValueError, "order"):
            self.review()
        frames.pop()
        with self.assertRaisesRegex(ValueError, "Missing"):
            self.review()

    def test_loop(self):
        self.seq = self.clip("seam")
        self.options["order"] = self.order()
        review = self.review()
        self.assertEqual(review["technical"], "pass")
        with self.assertRaisesRegex(ValueError, "panel"):
            self.review(visual=self.note(review, skip="loop-twice"))
        with self.assertRaisesRegex(ValueError, "independent"):
            self.review(visual=self.note(review, reviewer="Creator"))
        self.assertTrue(self.review(visual=self.note(review))["presentation"])

    def test_unresolved(self):
        obs = self.seq["frames"][2]["observations"]
        obs[0]["confidence"] = .4
        obs[1]["side"] = "left"
        report = self.review()
        self.assertGreaterEqual(len(report["findings"]), 2)
        self.assertFalse(self.review(visual=self.note(report))["presentation"])

    def test_subframes(self):
        trace = dict(renderer="fixture", order=self.options["order"], base_rate=6,
                     samples=[dict(image=f["image"], scene_frame=f"{i}/2") for i, f in enumerate(self.seq["frames"])])
        result = self.review(samples=self.pin("trace.json", trace))
        self.assertIn("3D subframes", result["review_identity"]["source"])
        trace["samples"][1]["scene_frame"] = 0
        with self.assertRaisesRegex(ValueError, "subframes"):
            self.review(samples=self.pin("trace.json", trace))


if __name__ == "__main__":
    unittest.main()
