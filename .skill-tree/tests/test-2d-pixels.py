#!/usr/bin/env python3
"""Verify protected image samples with independent PNG and RGBA byte probes."""

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib


ROUTER = Path(__file__).resolve().parents[1] / "common/scripts/2d-workflow.py"


def png(width, height, samples, alpha=True, channels=None):
    channels = channels or (4 if alpha else 1)
    mode = {1: 0, 2: 4, 3: 2, 4: 6}[channels]
    chunks = [b"\x89PNG\r\n\x1a\n"]
    stride = width * channels
    data = b"".join(b"\x00" + samples[y * stride:(y + 1) * stride] for y in range(height))
    for name, value in [(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, mode, 0, 0, 0)),
                        (b"IDAT", zlib.compress(data)), (b"IEND", b"")]:
        chunks.extend([struct.pack(">I", len(value)), name, value, struct.pack(">I", zlib.crc32(name + value))])
    return b"".join(chunks)


def pixels(path, fmt="rgba"):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1",
                                    "-f", "rawvideo", "-pix_fmt", fmt, "pipe:1"])


def reference(before, after, coverage):
    if coverage in (0, 255):
        return after if coverage else before
    def rounded(value):
        return int(value + Fraction(1, 2))
    t = Fraction(coverage, 255)
    if len(before) in (1, 3):
        return bytes(rounded(a*(1-t) + b*t) for a, b in zip(before, after))
    opacity = before[-1]*(1-t) + after[-1]*t
    if rounded(opacity) == 0:
        return bytes(len(before))
    ratio = after[-1]*t / opacity
    return bytes([rounded(a*(1-ratio) + b*ratio) for a, b in zip(before[:-1], after[:-1])]
                 + [rounded(opacity)])


class PixelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base_samples = bytes([13, 30, 2, 0, 20, 60, 10, 255, 31, 24, 78, 93,
                                   21, 22, 23, 200, 150, 100, 50, 180, 95, 190, 37, 255])
        self.base = self.write("base.png", png(3, 2, self.base_samples))
        self.mask = self.mask_image("approved.png", [0, 255, 255, 0, 0, 0])
        self.local = {"mode": "masked", "base": self.base, "canvas": [3, 2], "mask": self.mask}

    def write(self, name, content):
        (self.root / name).write_bytes(content)
        return {"path": name, "sha256": hashlib.sha256(content).hexdigest()}

    def mask_image(self, name, samples):
        return self.write(name, png(3, 2, bytes(samples), alpha=False))

    def execute(self, payload, expected=0, *flags):
        request = self.root / "request.json"
        request.write_text(json.dumps(payload))
        result = subprocess.run([sys.executable, str(ROUTER), str(self.root), "--pixels", "--input",
                                 str(request), *flags], text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_masked_full_frame_discards_collateral_drift(self):
        candidate = self.write("candidate.png", png(3, 2, bytes([240, 160, 80, 66]) * 6))
        report = self.execute(self.local | {"action": "compose", "candidate": candidate, "output": "result.png"})
        expected = self.base_samples[:4] + bytes([240, 160, 80, 66]) * 2 + self.base_samples[12:]
        self.assertEqual(pixels(self.root / "result.png"), expected)
        self.assertTrue(report["preserved"])
        self.assertEqual(report["protected_pixels"], 4)
        self.assertEqual(report["review"]["regions"], [[1, 0, 2, 1]])
        self.assertEqual(report["review"]["frame"]["path"], "result.png")
        checked = self.execute(self.local | {"action": "verify", "export": report["review"]["frame"],
                                             "scope_sha256": report["scope_sha256"]})
        self.assertTrue(checked["preserved"])

    def test_cropped_donor_with_soft_coverage_and_no_resampling(self):
        coverage = self.mask_image("coverage.png", [0, 255, 128, 0, 0, 0])
        donor = bytes([250, 140, 70, 155])
        candidate = self.write("fragment.png", png(4, 1, bytes([0, 0, 0, 0]) + donor * 2 + bytes([1, 2, 3, 4])))
        geometry = {"source_origin": [1, 0], "size": [2, 1], "destination": [1, 0]}
        request = self.local | {"action": "compose", "candidate": candidate, "fragment": geometry,
                                "coverage": coverage, "output": "inserted.png"}
        result = self.execute(request)
        mixed = reference(self.base_samples[8:12], donor, 128)
        self.assertEqual(pixels(self.root / "inserted.png"),
                         self.base_samples[:4] + donor + mixed + self.base_samples[12:])
        self.assertEqual(result["fragment"], geometry)
        outside = self.mask_image("bad-coverage.png", [1, 255, 0, 0, 0, 0])
        failure = self.execute(request | {"coverage": outside, "output": "rejected.png"}, 2)
        self.assertIn("outside the approved mask", failure["error"])
        self.assertFalse((self.root / "rejected.png").exists())
        self.assertIn("dimensions or an explicit", self.execute(request | {"fragment": None}, 2)["error"])

    def test_hidden_rgb_spill_and_stale_scope_are_detected(self):
        rgba = bytearray(self.base_samples)
        rgba[0] ^= 1
        export = self.write("hidden-rgb.png", png(3, 2, rgba))
        failed = self.execute(self.local | {"action": "verify", "export": export}, 2, "--save", "mismatch.json")
        self.assertEqual(failed["mismatched_pixels"], 1)
        self.assertEqual(failed["mismatch_examples"], [{"base": [0, 0], "output": [0, 0]}])
        self.assertEqual(failed, json.loads((self.root / "mismatch.json").read_text()))
        stale = self.mask_image("same-size.png", [255, 0, 255, 0, 0, 0])
        changed = self.execute(self.local | {"action": "verify", "mask": stale, "export": export,
                                            "scope_sha256": failed["scope_sha256"]}, 2)
        self.assertIn("geometry, mask or base changed", changed["error"])
        self.write("approved.png", png(3, 2, bytes([255, 0, 255, 0, 0, 0]), alpha=False))
        self.assertIn("approved mask SHA-256 changed", self.execute(self.local | {"action": "verify", "export": export}, 2)["error"])

    def test_native_feather_export_and_hidden_channels(self):
        weights = [0, 128, 64, 128, 255, 0]
        mask = self.mask_image("binary.png", [0, 255, 255, 255, 255, 255])
        coverage = self.mask_image("soft.png", weights)
        for channels, fmt in enumerate(["gray", "ya8", "rgb24", "rgba"], 1):
            with self.subTest(format=fmt):
                before = [bytes(row[-channels:]) for row in [
                    [30, 40, 50, 0], [0, 0, 255, 0], [60, 2, 100, 87],
                    [90, 1, 230, 0], [10, 20, 33, 155], [19, 20, 2, 0]]]
                after = [bytes(row[-channels:]) for row in [
                    [11, 12, 13, 100], [255, 0, 0, 255], [95, 4, 180, 201],
                    [63, 23, 12, 0], [19, 21, 233, 0], [12, 122, 245, 255]]]
                base = self.write("native.png", png(3, 2, b"".join(before), channels=channels))
                patch = self.write("patch.png", png(3, 2, b"".join(after), channels=channels))
                report = self.execute(dict(self.local, base=base, mask=mask, coverage=coverage, action="compose",
                                           candidate=patch, output=fmt+".png"))
                actual = pixels(self.root / (fmt+".png"), fmt)
                self.assertEqual(actual, b"".join(reference(a, b, w) for a, b, w in zip(before, after, weights)))
                self.assertEqual(report["scope"]["base"]["color_sha256"], report["review"]["frame"]["color_sha256"])
                if fmt == "rgba":
                    self.assertEqual(actual[4:8], bytes([255, 0, 0, 128]))

    def test_asymmetric_expansion_protects_the_entire_original(self):
        width, height = 6, 5
        fill = bytes([107, 95, 72, 179])
        candidate = self.write("expand.png", png(width, height, fill * (width * height)))
        plan = {"mode": "expand", "base": self.base, "base_offset": [2, 1], "canvas": [width, height]}
        result = self.execute(plan | {"action": "compose", "candidate": candidate, "output": "expanded.png"})
        actual = pixels(self.root / "expanded.png")
        expected = bytearray(fill * (width * height))
        for y in range(2):
            start = ((y + 1) * width + 2) * 4
            expected[start:start + 12] = self.base_samples[y * 12:(y + 1) * 12]
        self.assertEqual(actual, expected)
        self.assertEqual(result["protected_pixels"], 6)
        self.assertEqual(len(result["review"]["regions"]), 4)
        expected[(width + 2) * 4 + 3] ^= 1
        bad = self.write("one-pixel-spill.png", png(width, height, expected))
        checked = self.execute(plan | {"action": "verify", "export": bad, "scope_sha256": result["scope_sha256"]}, 2)
        self.assertEqual(checked["mismatch_examples"], [{"base": [0, 0], "output": [2, 1]}])
        self.assertIn("geometry, mask or base changed",
                      self.execute(plan | {"action": "verify", "export": bad, "base_offset": [1, 1],
                                          "scope_sha256": result["scope_sha256"]}, 2)["error"])
        self.assertIn("larger canvas and a contained",
                      self.execute(plan | {"action": "verify", "export": bad, "base_offset": [4, 1]}, 2)["error"])
        self.assertIn("output dimensions", self.execute(plan | {"action": "compose", "candidate": self.base,
                                                              "output": "cannot-resize.png"}, 2)["error"])


if __name__ == "__main__":
    unittest.main()
