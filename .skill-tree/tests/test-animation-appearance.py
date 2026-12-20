"""Use decoded images rather than motion metadata to test appearance."""
from pathlib import Path
import runpy
import unittest

Sequence = runpy.run_path(str(Path(__file__).with_name("test-animation-tracks.py")))["Sequence"]


class Visual(Sequence):
    def visual(self, seq):
        return self.kinds(seq, "appearance")

    def test_pairs(self):
        for name in ("flash", "light", "skin", "stylization", "hold"):
            self.assertFalse(self.visual(self.clip(name)), name)
            findings = self.check(self.clip(name, True), "appearance")["findings"]
            self.assertTrue(any(f["pair"] == [5, 6] and f.get("crops") and f["severity"] == "error"
                                for f in findings), name)

    def test_freeze_and_uncertainty(self):
        seq = self.clip("frozen", True)
        seq["events"] = [dict(kind="motion", index=6)]
        self.assertIn("frozen", self.visual(seq))
        self.assertIn("alignment", self.visual(self.clip("occlusion")))
        seq = self.clip()
        seq["frames"][3]["observations"][0]["aligned"] = False
        self.assertIn("alignment", self.visual(seq))

    def test_shape_and_attachment(self):
        seq = self.clip()
        seq["frames"][6]["observations"][0]["region"][2] += 4
        seq["frames"][7]["observations"][3].update(xy=[18, 9], region=[17, 8, 20, 11])
        self.assertTrue({"shape", "attachment"} <= self.visual(seq))

    def test_background_and_alpha(self):
        seq = self.clip()
        seq["frames"][3]["image"] = self.pin("shift.png", self.png(40, 16, [([0, 0, 40, 16], [0, 0, 0, 0])]))
        self.assertTrue({"alpha", "background"} <= self.visual(seq))
        seq = self.clip("light")
        seq["events"][0]["kind"] = "blur"
        self.assertFalse(self.visual(seq))


if __name__ == "__main__":
    unittest.main()
