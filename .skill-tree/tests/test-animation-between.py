"""Interval selection, timing and actual recorded conditioning inputs."""
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-keys.py")))


class Intervals(base["Drawings"]):
    def setUp(self):
        super().setUp()
        self.spec.update(mode="video", generation_rate=8, playback_rate=16)
        self.options.update(method="midpoint", max_inputs=3)
        self.options["limits"]["calls"] = 8
        self.freeze()

    def test_irregular_and_wrap(self):
        self.spec["keys"][1]["time"] = "5/8"
        self.freeze()
        bounds = self.call("estimate")["bounds"]
        self.assertEqual(bounds["1/4"], ["0", "5/8"])
        self.assertEqual(bounds["3/8"], ["1/4", "5/8"])
        self.assertEqual(bounds["7/8"], ["3/4", "0"])
        self.spec["keys"][0]["hold_until"] = "1/2"
        self.freeze()
        self.assertEqual(self.call("estimate")["calls"], 5)

    def test_capacity(self):
        self.spec.update(generation_rate=60, playback_rate=60)
        self.freeze()
        with self.assertRaisesRegex(ValueError, "budget"):
            self.call("claim", reference="host")
        self.options["limits"]["calls"] = 60
        with self.assertRaisesRegex(ValueError, "both bounds"):
            self.call("claim", reference="host", max_inputs=2)
        plan = self.call("estimate", method="full")
        self.assertEqual((plan["calls"], plan["key_count"], len(plan["bounds"])), (60, 2, 58))
        self.assertEqual(plan["exposures"], list(range(60)))
        self.assertFalse((self.root / base["sources"].INDEX).exists())

    def test_original_and_accepted_bounds(self):
        first = self.draw(0)["accepted"]
        with self.assertRaisesRegex(ValueError, "bounding"):
            self.call("claim", "1/4", reference="host")
        next_pose = self.draw("1/2")["accepted"]
        row = self.call("prepare", "3/4")["provider"]["request"]
        self.assertEqual([x["file"]["sha256"] for x in row["images"]],
                         [self.session["source_sha256"], next_pose["image"]["sha256"], first["image"]["sha256"]])
        self.assertEqual(self.call("reopen", "1/2")["accepted"], next_pose)
        self.pin(first["image"]["path"], b"drift")
        with self.assertRaises(ValueError):
            self.call("prepare", "3/4")

    def test_rejection_and_cut(self):
        self.draw(0, False)
        self.draw("1/2")
        with self.assertRaisesRegex(ValueError, "bounding"):
            self.call("prepare", "1/4")
        self.spec["events"] = [dict(kind="cut", time="1/2")]
        self.freeze()
        with self.assertRaisesRegex(ValueError, "cut"):
            self.call("estimate")


if __name__ == "__main__":
    unittest.main()
