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
import zlib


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

    def test_strict_edit_review_reuses_decodes_only_inside_an_operation(self):
        profile = runpy.run_path(str(Path(__file__).with_name("profile-2d-decodes.py")))
        root = self.root.resolve()
        request = profile["control"](root, 5, 4)
        uncached, before = profile["measure"](root, request, 0)
        cached, after = profile["measure"](root, request, 4096)
        self.assertEqual(uncached, cached)
        self.assertEqual(cached["pixel_protection"]["status"], "passed")
        self.assertEqual((after["ffprobe"], after["ffmpeg"]), (3, 3))
        self.assertLess(after["ffprobe"], before["ffprobe"])
        self.assertEqual(after["protected_scans"], 1)

    def test_cache_eviction_pin_recheck_constraints_and_mutation(self):
        workflow = runpy.run_path(str(SCRIPTS / "2d-workflow.py"))
        root = self.root.resolve()
        spec = dict(path="base.png", sha256=self.sha)
        with workflow["image_operation"](48):
            images = workflow["load_resource"]("2d-images")
            def read(pin):
                return images.image(root, pin, "base", workflow["sources"])
            first, data = read(spec)
            data["size"][0] = 100
            first["color"]["dummy"] = "altered"
            facts, _ = read(spec)
            self.assertEqual(facts["size"], [4, 3])
            self.assertNotIn("dummy", facts["color"])
            for other in [dict(size=[2, 6]), dict(color_sha256="0"*64), dict(pixel_format="gray")]:
                with self.assertRaises(ValueError):
                    read(dict(spec, **other))
            (root / "base.png").write_bytes(FIXTURE(4, 3, [([0, 0, 1, 1], [1, 3, 5, 7])]))
            with self.assertRaisesRegex(ValueError, "SHA-256 changed"):
                read(spec)
            updated, _ = read(dict(path="base.png"))
            self.assertNotEqual(updated["sha256"], self.sha)
            self.assertEqual(len(images.operation_cache.entries), 1)
            self.assertEqual(images.operation_cache.retained, 48)
            self.assertEqual(next(iter(images.operation_cache.entries))[0], updated["sha256"])
        self.assertIsNone(images.operation_cache)
        with workflow["image_operation"](47):
            images = workflow["load_resource"]("2d-images")
            read(dict(path="base.png"))
            self.assertFalse(images.operation_cache.entries)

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

    def test_exact_png_stream_and_critical_chunks(self):
        size, = struct.unpack_from(">I", self.base, 33)
        compressed = self.base[41:41 + size]
        end = self.base[45 + size:]
        cases = {
            "missing-trailer": (self.base[:33] + CHUNK(b"IDAT", compressed[:-4]) + end, "incomplete PNG data"),
            "extra-scanlines": (self.base[:33] + CHUNK(b"IDAT", zlib.compress(zlib.decompress(compressed) * 2)) + end,
                                "excess PNG data"),
            "extra-stream": (self.base[:33] + CHUNK(b"IDAT", compressed * 2) + end, "excess PNG data"),
            "unknown-critical": (self.base[:33] + CHUNK(b"ABCD", b"odd") + self.base[33:], "unknown critical PNG"),
        }
        for name, (content, message) in cases.items():
            with self.subTest(case=name):
                (self.root / (name + ".png")).write_bytes(content)
                code, error = self.run_request({"images": {"input": {"path": name + ".png"}}})
                self.assertEqual(code, 2, error)
                self.assertIn(message, error["error"])
        split = len(compressed) // 2
        (self.root / "split.png").write_bytes(self.base[:33] + CHUNK(b"IDAT", compressed[:split])
                                             + CHUNK(b"IDAT", compressed[split:]) + end)
        code, result = self.run_request({"images": {"input": {"path": "split.png", "size": [4, 3]}}})
        self.assertEqual(code, 0, result)

    def test_interlaced_png_exact_scanline_length(self):
        header = struct.pack(">IIBBBBB", 3, 2, 8, 6, 0, 0, 1)
        opaque = bytes([4, 8, 12, 255])
        passes = b"".join(b"\x00" + opaque * count for count in (1, 1, 1, 3))
        data = (b"\x89PNG\r\n\x1a\n" + CHUNK(b"IHDR", header)
                + CHUNK(b"IDAT", zlib.compress(passes)) + CHUNK(b"IEND", b""))
        (self.root / "interlaced.png").write_bytes(data)
        code, result = self.run_request({"images": {"input": {
            "path": "interlaced.png", "size": [3, 2], "alpha": True, "native_png": True}}})
        self.assertEqual(code, 0, result)

    def test_palette_alpha_describes_source_transparency(self):
        header = struct.pack(">IIBBBBB", 2, 1, 1, 3, 0, 0, 0)
        prefix = b"\x89PNG\r\n\x1a\n" + CHUNK(b"IHDR", header) + CHUNK(b"PLTE", b"\x00\x22\xff\xff\x22\x00")
        pixels = CHUNK(b"IDAT", zlib.compress(b"\x00\x40")) + CHUNK(b"IEND", b"")
        for transparency, expected in [(None, False), (b"\xff\xff", False), (b"\xff\x00", True)]:
            with self.subTest(transparency=transparency):
                chunk = b"" if transparency is None else CHUNK(b"tRNS", transparency)
                (self.root / "palette.png").write_bytes(prefix + chunk + pixels)
                code, result = self.run_request({"images": {"input": {"path": "palette.png", "alpha": expected}}})
                self.assertEqual(code, 0, result)
                self.assertEqual(result["images"]["input"]["pixel_format"], "rgba" if expected else "rgb24")

    def test_only_rendered_markdown_anchors_are_evidence(self):
        (self.root / "review.md").write_text(
            "# Pose\n\n```markdown\n# Hidden by fence\n<!-- sample text with no end\n```\n\n"
            "~~~\n<a id='inside-fence'>\n~~~\n\n<!--\n# Hidden by comment\n-->\n"
            "# Pose\n<a id='evidence-note'>\n\n"
            "| Case | Finding |\n| --- | --- |\n| <a id='r14'></a>R14 | Reopened fix |\n\n"
            "Literal `<a id='inside-inline-code'>` stays text.\n\n"
            "Literal `` begins on one line\n<a id='inside-multiline-code'>\nthen ends ``.\n"
            + "\nEven escaping: " + chr(92) * 2 + "`<a id='escaped-code'>` stays code.\n\n"
            + "Odd escaping: " + chr(92) + "`<a id='real-after-escape'>` is an anchor.\n\n"
            + "Escaped tag: " + chr(92) + "<a id='escaped-tag'> is literal.\n\n"
            + "Even escaping: " + chr(92) * 2 + "<a id='real-after-slashes'> is an anchor.\n"
        )
        request = {"images": {"base": {"path": "base.png"}}}
        for anchor in ["pose", "pose-1", "evidence-note", "r14", "real-after-escape", "real-after-slashes"]:
            with self.subTest(anchor=anchor):
                code, result = self.run_request(request | {"evidence": [{"path": "review.md", "anchor": anchor}]})
                self.assertEqual(code, 0, result)
        for anchor in ["hidden-by-fence", "inside-fence", "hidden-by-comment", "inside-inline-code", "inside-multiline-code", "escaped-code", "escaped-tag"]:
            with self.subTest(anchor=anchor):
                code, error = self.run_request(request | {"evidence": [{"path": "review.md", "anchor": anchor}]})
                self.assertEqual(code, 2, error)
                self.assertIn("Missing evidence anchor", error["error"])

    def test_embedded_jpeg_and_webp_profiles_are_color_constraints(self):
        profile = bytearray(132)
        profile[:4] = struct.pack(">I", len(profile))
        profile[8:12] = b"\x04\x30\x00\x00"
        profile[12:24] = b"mntrRGB XYZ "
        profile[36:40] = b"acsp"
        a = bytes(profile)
        profile[80:84] = b"othr"
        b = bytes(profile)

        def jpeg_with_profile(raw, icc):
            parts = [icc[:66], icc[66:]]
            encoded = []
            for sequence in [2, 1]:
                payload = b"ICC_PROFILE\x00" + bytes([sequence, 2]) + parts[sequence - 1]
                encoded.append(b"\xff\xe2" + struct.pack(">H", len(payload) + 2) + payload)
            return raw[:2] + b"".join(encoded) + raw[2:]

        def webp_with_profile(raw, icc):
            chunk = b"ICCP" + struct.pack("<I", len(icc)) + icc
            if raw[12:16] == b"VP8X":
                extended = bytes([raw[20] | 0x20]) + raw[21:30]
                frames = raw[30:]
            else:
                extended = b"\x20\x00\x00\x00\x03\x00\x00\x02\x00\x00"
                frames = raw[12:]
            contents = b"WEBPVP8X" + struct.pack("<I", len(extended)) + extended + chunk + frames
            return b"RIFF" + struct.pack("<I", len(contents)) + contents

        for extension, encoder, add_profile in [
            ("jpeg", "mjpeg", jpeg_with_profile), ("webp", "libwebp", webp_with_profile),
        ]:
            with self.subTest(extension=extension):
                raw_path = self.root / ("raw." + extension)
                subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.root / "base.png"), "-frames:v", "1",
                                "-c:v", encoder, str(raw_path)], check=True)
                payload = raw_path.read_bytes()
                left, right = "a." + extension, "b." + extension
                (self.root / left).write_bytes(add_profile(payload, a))
                (self.root / right).write_bytes(add_profile(payload, b))
                request = {"images": {"left": {"path": left}, "right": {"path": right}}}
                code, result = self.run_request(request)
                self.assertEqual(code, 0, result)
                self.assertEqual(result["images"]["left"]["embedded_icc_sha256"], hashlib.sha256(a).hexdigest())
                self.assertEqual(result["images"]["right"]["embedded_icc_sha256"], hashlib.sha256(b).hexdigest())
                code, error = self.run_request(request | {"compatible": [["left", "right"]]})
                self.assertEqual(code, 2, error)
                self.assertIn("Incompatible comparison color_sha256", error["error"])


if __name__ == "__main__":
    unittest.main()
