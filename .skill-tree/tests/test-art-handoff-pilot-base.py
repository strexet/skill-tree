"""Check tracked motion on the active submission path and verify retained native evidence."""
from pathlib import Path
from copy import deepcopy
import os
import struct
import zlib
import runpy
import unittest

here = Path(__file__).resolve()
recipe = here.parents[1] / "examples/3d/recipes/gait-pilot"
bake = runpy.run_path(str(here.with_name("test-art-handoff-bake.py")))
stages = bake["stages"]


class Startup(unittest.TestCase):
    def test_isolated_launches(self):
        classify = runpy.run_path(str(recipe/"verify.py")).get("classify_launch")
        self.assertTrue(callable(classify))
        launch = dict(attempt=2, started=100, elapsed=4, exit_code=0)
        warning = "ILPPTrigger: Can't find file /tmp/ilpp.sock-test"
        xml = ('<test-run result="Passed" total="1"><test-case fullname="R017Walk.Capture" '
               'result="Passed" start-time="1970-01-01T00:01:41Z" end-time="1970-01-01T00:01:42Z"/>'
               '</test-run>')
        self.assertEqual(classify(launch, warning+" Retrying."+warning, None), "startup-interrupted")
        self.assertEqual(classify(launch, warning, None), "missing-result")
        self.assertEqual(classify(launch, warning, xml), "passed-with-warning")
        self.assertEqual(classify(launch, "", xml), "passed")
        self.assertEqual(classify(launch, "", xml.replace("Passed", "Failed")), "test-failed")
        with self.assertRaisesRegex(ValueError, "Stale"):
            classify(dict(launch, started=110), "", xml)
        with self.assertRaisesRegex(ValueError, "Stale"):
            classify(launch, "", xml, [99])


class PoseClock(unittest.TestCase):
    def test_hold_duration(self):
        check = stages.stage_checks
        span = dict(fps=24, start=0, end=48, loop=True)
        views = {"side": "left"}
        samples = [dict(tick=i, engine=i, time=i/96, refreshed=i/96,
                        views={"side": dict(shot="left", projected=[4, 7], visible=[4, 7])}) for i in range(193)]
        clock = dict(seconds=1, samples=samples)
        hold = dict(basis="weight", samples=[dict(tick=i, phases=[i/96]*2, value=.5) for i in range(193)])
        self.assertTrue(check.settled_blend(hold, span, .5, "weight"))
        self.assertEqual(check.pose_clock_failure(clock, span, views), "loop-duration")
        self.assertIsNone(check.pose_clock_failure(clock, span, views, kind="hold"))
        samples[-1]["refreshed"] = 1
        self.assertIn("clock", check.pose_clock_failure(clock, span, views, kind="hold"))

    def test_decoded_viewport(self):
        import hashlib
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            movie = root/"video.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=16x16:r=24",
                            "-frames:v", "1", "-c:v", "ffv1", str(movie)], check=True)
            clip = {"views": {"left": {"slow": {"video": {"path": movie.name}}}}}
            pixels = bytes([0, 0, 0, 255])*256
            view = dict(projected=[3, 5], visible=[3, 5], rgba_sha256=hashlib.sha256(pixels).hexdigest())
            clock = dict(samples=[dict(tick=0, views={"left": view})])
            check = stages.stage_checks.rendered_clock
            self.assertIsNone(check(root, stages.workshop, clip, clock))
            part = dict(projected=[15, 15], visible=[15, 15])
            clock["samples"][0]["attachments"] = {"case": dict(views={"left": part})}
            self.assertIsNone(check(root, stages.workshop, clip, clock))
            for key in ("projected", "visible"):
                for point in ([16, 5], [2, 16], [-1, 0]):
                    part[key] = point
                    self.assertEqual(check(root, stages.workshop, clip, clock), "left/0/equipment/case")
                part[key] = [15, 15]
            clock["samples"][0]["attachments"]["case"]["views"]["left"] = None
            self.assertIsNone(check(root, stages.workshop, clip, clock))
            view["visible"][0] = 16
            self.assertEqual(check(root, stages.workshop, clip, clock), "left/0/render")
            view.update(visible=[3, 5], rgba_sha256="a"*64)
            self.assertEqual(check(root, stages.workshop, clip, clock), "left/0/render")

    def test_comparison(self):
        check = getattr(stages.stage_checks, "pose_clock_failure", None)
        self.assertIsNotNone(check, "Check visible motion after skin evaluation")
        span = {"fps": 24, "start": 0, "end": 1, "loop": True}
        views = {"side": "left", "front": "near"}
        points = [0, 3, 3, 6, 0]
        rows = [dict(tick=i, engine=i + 10, time=i/4, refreshed=i/4,
                     views={v: {"shot": shot, "projected": [x, 7], "visible": [x, 7]}
                            for v, shot in views.items()}) for i, x in enumerate(points)]
        capture = {"seconds": 1/24, "samples": rows}
        self.assertIsNone(check(capture, span, views))
        for bad in (0, float("inf"), float("nan"), -1, None):
            self.assertTrue(check(dict(capture, seconds=bad), span, views))
        self.assertEqual(check(dict(capture, seconds=2), span, views), "loop-duration")
        offscreen = deepcopy(capture)
        offscreen["samples"][0]["views"]["side"].update(visible=[-1, 0], projected=[-1, 0])
        self.assertIn("side/0", check(offscreen, span, views))
        for attr, value in (("engine", 11), ("refreshed", 0), ("time", 1), ("views", {})):
            wrong = deepcopy(capture)
            wrong["samples"][2][attr] = value
            self.assertTrue(check(wrong, span, views))
        rows[-1]["views"]["front"]["visible"] = [6, 7]
        self.assertEqual(check(capture, span, views), "front/4/adjacent-pose")
        rows[-1]["views"]["front"]["visible"] = [23, 7]
        self.assertEqual(check(capture, span, views), "front/4/mismatch")


class Pilot(unittest.TestCase):
    def setUp(self):
        self.runner = bake["Bake"]()
        self.runner.setUp()
        self.addCleanup(self.runner.doCleanups)
        self.attempt = self.runner.attempt
        packet = self.attempt["packet"]
        packet["requirements"]["motion-contracts"]["walk"]["travel-m"] = [-.16, 0]
        self.data = self.runner.data
        self.data["travel-m"] = [-.16, 0]
        for take in self.data["takes"].values():
            for i, row in enumerate(take["samples"]):
                # The stance intervals at opposite ends belong to one plant.
                if i in (4, 5, 6, 10, 11, 12):
                    row["support"] = []
                dx = (i if i < 4 else i-16 if i > 12 else i-8) * .01
                self.offset(row, dx)

    def offset(self, row, dx):
        row["markers"]["left"][0] += dx
        for key, view in row["visible"].items():
            view["left"] = bake["project"](row["markers"]["left"], self.data["cameras"][key])

    def check_take(self):
        r = self.runner
        proof = r.runner.artifact(dict(kind="phase-takes", origin="fixture", clip=r.artifacts["clip"],
                                attempt=self.attempt["id"], clips=dict(walk=self.data)))
        return stages.phase_takes(r.runner.root, self.attempt, r.artifacts, {"phase-takes": proof}, True)

    def test_follow_camera(self):
        self.assertIsNone(self.check_take())

    def test_missing_and_changed_travel(self):
        for value in (None, [.16, 0], [False, 0], [0]):
            if value is None:
                self.data.pop("travel-m")
            else:
                self.data["travel-m"] = value
            self.assertEqual(self.check_take()["reason"], "trajectory")

    def test_measured_slide(self):
        self.offset(self.data["takes"]["authored"]["samples"][2], .006)
        fault = self.check_take()
        self.assertEqual((fault["reason"], fault["interval"]), ("slide", ["1/16", "1/8"]))

    def test_slide_split_across_loop(self):
        rows = self.data["takes"]["authored"]["samples"]
        self.offset(rows[13], -.0015)
        self.offset(rows[1], .0015)
        fault = self.check_take()
        self.assertEqual((fault["reason"], fault["interval"]), ("seam-slide", ["0", "1/16"]))


class Evidence(unittest.TestCase):
    def test_wrong_capture(self):
        verifier = runpy.run_path(str(recipe/"verify.py"))
        base = verifier["read"](recipe/"receipt.json")
        verifier["inspect_receipt"](base)
        with self.assertRaisesRegex(ValueError, "Frozen frame"):
            verifier["validate_alignment"](base["rejected_delay"])
        for case in ("silhouette", "clock", "endpoint", "missing", "motion", "revision", "view", "delay", "sprite"):
            with self.subTest(case=case):
                study = deepcopy(base)
                frames = study["lanes"]["unity"]["frames"]
                if case == "silhouette":
                    study["silhouettes"]["side"]["unity"][7][0][0] = 8
                elif case == "clock":
                    study["fps"] = 25
                elif case == "endpoint":
                    frames["side"][-1] = frames["side"][0]
                elif case == "missing":
                    del study["lanes"]["unity"]
                elif case == "motion":
                    study["lanes"]["blender/baked"]["slide_mm"] = 4
                elif case == "revision":
                    study["manifest"] = "0"*64
                elif case == "view":
                    frames["front-three-quarter"].pop()
                elif case == "delay":
                    study["alignment"]["side"]["keys"][1]["nearest"] = 4
                elif case == "sprite":
                    study["sprites"]["side"].reverse()
                with self.assertRaises(ValueError):
                    verifier["inspect_receipt"](study)

    def test_sprite_coverage(self):
        tracks = runpy.run_path(str(here.with_name("test-animation-tracks.py")))
        control = tracks["Sequence"]()
        control.setUp()
        self.addCleanup(control.doCleanups)
        load, sources = tracks["load"], tracks["sources"]
        reader = load("2d-continuity")
        images = load("2d-images")
        chunk = tracks["reg"].png_chunk
        gray = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 3, 1, 8, 0, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(bytes([0, 255, 128, 0]))) + chunk(b"IEND", b""))
        frame = dict(foreground=control.pin("coverage.png", gray), camera=[0, 0])
        src = dict(size=[3, 1], pixel_format="rgba", pixels=bytes([77, 22, 33, 255, 55, 66, 77, 128, 0, 0, 0, 0]))
        coverage = reader.sprite_coverage(control.root, frame, src, images, sources)
        self.assertEqual(list(reader.background(frame, {}, src, coverage)), [(2, 0)])
        self.assertEqual(len(reader.background(frame, {}, src)), 3)
        for alpha in ([255, 127, 0], [255, 128, 1], [0, 128, 0]):
            changed = bytearray(src["pixels"])
            changed[3::4] = bytes(alpha)
            with self.assertRaisesRegex(ValueError, "alpha"):
                reader.sprite_coverage(control.root, frame, dict(src, pixels=changed), images, sources)
        (control.root/"coverage.png").write_bytes(b"stale")
        with self.assertRaises(ValueError):
            reader.sprite_coverage(control.root, frame, src, images, sources)

    def test_local_replay(self):
        verifier = runpy.run_path(str(recipe/"verify.py"))
        self.assertIn("verify", verifier)
        root = os.getenv("GAIT_PILOT_ROOT")
        if root:
            self.assertTrue(verifier["verify"](Path(root))["technical"])
        else:
            with self.assertRaises((ValueError, FileNotFoundError)):
                verifier["verify"](recipe)


if __name__ == "__main__":
    unittest.main()
