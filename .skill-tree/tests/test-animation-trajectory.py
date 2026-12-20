"""Projected motion on irregular samples, including cyclic derivatives."""
from pathlib import Path
import runpy
import unittest

Sequence = runpy.run_path(str(Path(__file__).with_name("test-animation-tracks.py")))["Sequence"]


class Motion(Sequence):
    def moving(self, xs):
        seq = self.clip()
        seq["identities"] = {"paw": seq["identities"]["paw"]}
        seq["frames"] = seq["frames"][:len(xs)]
        seq["duration"] = f"{len(xs)}/12"
        for f, x in zip(seq["frames"], xs):
            f["observations"] = f["observations"][:1]
            f["observations"][0].update(xy=[x, 6], region=[x, 5, x+1, 7])
        return seq

    def test_derivatives_and_seam(self):
        seq = self.moving([6, 8, 8, 6])
        seq["loop"] = True
        report = self.check(seq, "trajectory")
        fault = next(f for f in report["findings"] if f["kind"] == "seam")
        self.assertEqual((fault["pair"], fault["units"], fault["threshold"]), ([3, 0], "px/s", 16))
        self.assertEqual(report["depth"], "unverified")
        self.assertIn("direction", self.kinds(self.moving([5, 6, 5]), "trajectory"))
        seq = self.moving([5, 6, 7])
        seq["frames"][1]["time"] = "1/100"
        self.assertTrue({"acceleration", "speed", "unobserved"} <= self.kinds(seq, "trajectory"))

    def test_exceptions(self):
        for kind in ("cut", "pivot", "impact", "turn"):
            seq = self.moving([6, 7, 2, 1])
            seq.update(events=[dict(kind=kind, index=2)])
            self.assertFalse(self.kinds(seq, "trajectory"))
        for issue in ("camera", "hold", "transfer", "turn", "contact"):
            self.assertFalse(self.kinds(self.clip(issue), "trajectory"), issue)
        self.assertFalse(self.kinds(self.moving([3, 5, 6, 6, 6]), "trajectory"))

    def test_contact_and_attachment(self):
        self.assertIn("contact", self.kinds(self.clip("contact", True), "trajectory"))
        seq = self.clip("contact")
        seq["frames"][6]["observations"][0].update(xy=[11, 6], region=[10, 5, 12, 8])
        self.assertTrue({"attachment", "slide"} <= self.kinds(seq, "trajectory"))
        self.assertIn("speed", self.kinds(self.clip("camera", True), "trajectory"))

    def test_long_range(self):
        seq = self.clip("drift", True)
        seq["identities"]["paw"]["stationary"] = True
        self.assertIn("drift", self.kinds(seq, "trajectory"))
        seq = self.moving([5, 6, 7])
        for i, f in enumerate(seq["frames"]):
            f.update(root=[i, 0])
        seq["identities"]["paw"]["stationary"] = True
        seq["limits"] = {"paw": {"drift": 0}}
        self.assertFalse(self.kinds(seq, "trajectory"))
        seq["sparse"] = True
        self.assertIn("unobserved", self.kinds(seq, "trajectory"))


if __name__ == "__main__":
    unittest.main()
