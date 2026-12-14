#!/usr/bin/env python3
"""Check the real decoded comparison artifacts through the 2D entry point."""

import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
REGRESSION = runpy.run_path(str(SCRIPTS / "2d-regression.py"))
FIXTURE = REGRESSION["fixture_image"]
CHUNK = REGRESSION["png_chunk"]


class ImageValidationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.request_file = self.root / "request.json"
        self.base = FIXTURE(4, 3)
        (self.root / "base.png").write_bytes(self.base)
        self.sha = hashlib.sha256(self.base).hexdigest()

    def run_request(self, request, mode="--validate-images"):
        self.request_file.write_text(json.dumps(request))
        result = subprocess.run([sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root),
                                 mode, "--input", str(self.request_file)], text=True, capture_output=True)
        return result.returncode, json.loads(result.stdout)

    def test_pins_crops_compatible_frames_and_evidence(self):
        (self.root / "edited.png").write_bytes(FIXTURE(4, 3, (([0, 0, 1, 1], [70, 50, 20, 0]),)))
        evidence = b"# Accepted detail\n"
        (self.root / "review.md").write_bytes(evidence)
        spec = {"path": "base.png", "sha256": self.sha, "size": [4, 3], "alpha": True, "native_png": True,
                "regions": [{"name": "collar", "frame": "top-left source pixels", "origin": [1, 1], "size": [2, 2]}]}
        code, result = self.run_request({"images": {"base": spec, "export": {"path": "edited.png"}},
                                         "compatible": [["base", "export"]],
                                         "evidence": [{"path": "review.md", "anchor": "accepted-detail",
                                                       "sha256": hashlib.sha256(evidence).hexdigest()}]})
        self.assertEqual(code, 0, result)
        self.assertEqual(result["images"]["base"]["pixel_format"], "rgba")
        self.assertEqual(result["images"]["base"]["regions"], spec["regions"])
        self.assertEqual(result["images"]["export"]["color_sha256"], result["images"]["base"]["color_sha256"])

    def test_recovery_dimensions_and_zero_byte_corpus_input(self):
        self.assertEqual(self.run_request({"output": "corpus"}, "--regression")[0], 0)
        code, error = self.run_request({"images": {"export": {"path": "corpus/recovery.png", "size": [1122, 1402]}}})
        self.assertEqual(code, 2)
        self.assertIn("decoded [1072, 1467]", error["error"])
        code, error = self.run_request({"images": {"working": {"path": "corpus/unreadable.png"}}})
        self.assertEqual(code, 2)
        self.assertIn("empty", error["error"])

    def test_rejects_integrity_geometry_orientation_and_evidence_errors(self):
        (self.root / "review.md").write_text("# Accepted detail\n")
        broken = bytearray(self.base)
        broken[-5] ^= 1
        (self.root / "broken.png").write_bytes(broken)
        exif = b"II" + struct.pack("<HIHHHIH", 42, 8, 1, 274, 3, 1, 6) + b"\x00" * 6
        (self.root / "rotated.png").write_bytes(self.base[:33] + CHUNK(b"eXIf", exif) + self.base[33:])
        (self.root / "profile.png").write_bytes(self.base[:33] + CHUNK(b"sRGB", b"\x00") + self.base[33:])
        cases = [
            ({"images": {"root": {"path": "base.png", "sha256": "0" * 64}}}, "SHA-256 changed"),
            ({"images": {"root": {"path": "broken.png"}}}, "corrupt PNG chunk"),
            ({"images": {"root": {"path": "rotated.png"}}}, "unsupported EXIF orientation"),
            ({"images": {"root": {"path": "base.png", "alpha": False}}}, "alpha mismatch"),
            ({"images": {"root": {"path": "base.png", "regions": [
                {"name": "outside", "frame": "top-left source pixels", "origin": [3, 2], "size": [2, 2]}]}}},
             "out-of-bounds region"),
            ({"images": {"root": {"path": "base.png"}}, "evidence": [{"path": "review.md", "anchor": "missing"}]},
             "Missing evidence anchor"),
            ({"images": {"root": {"path": "base.png"}, "export": {"path": "profile.png"}},
              "compatible": [["root", "export"]]}, "Incompatible comparison color_sha256"),
        ]
        for request, message in cases:
            with self.subTest(message=message):
                code, error = self.run_request(request)
                self.assertEqual(code, 2, error)
                self.assertIn(message, error["error"])

    def test_jpeg_and_webp_references_are_decoded(self):
        for extension, encoder in [("jpeg", "mjpeg"), ("webp", "libwebp")]:
            with self.subTest(extension=extension):
                subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.root / "base.png"), "-frames:v", "1",
                                "-c:v", encoder, str(self.root / ("reference." + extension))], check=True)
                code, result = self.run_request({"images": {"reference": {"path": "reference." + extension,
                                                                           "size": [4, 3]}}})
                self.assertEqual(code, 0, result)
                self.assertFalse(result["images"]["reference"]["native_png"])


if __name__ == "__main__":
    unittest.main()
