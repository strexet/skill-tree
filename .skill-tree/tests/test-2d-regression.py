#!/usr/bin/env python3
"""Exercise the generated 2D fixture corpus through the public entry point."""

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


def read_fixture(path):
    data = path.read_bytes()
    width, height = struct.unpack_from(">II", data, 16)
    cursor = 8
    compressed = bytearray()
    while cursor < len(data):
        size, chunk = struct.unpack_from(">I4s", data, cursor)
        if chunk == b"IDAT":
            compressed.extend(data[cursor + 8:cursor + 8 + size])
        cursor += size + 12
    raw = zlib.decompress(compressed)
    stride = 4 * width + 1
    pixels = [
        [raw[y * stride + 1 + x * 4:y * stride + 1 + (x + 1) * 4] for x in range(width)]
        for y in range(height)
    ]
    return pixels


class CorpusTests(unittest.TestCase):
    def generate(self, root, output):
        request = root / "request.json"
        request.write_text(json.dumps({"output": output}))
        result = subprocess.run([sys.executable, str(ROUTER), str(root), "--regression", "--input", str(request)],
                                text=True, capture_output=True, check=True)
        return json.loads(result.stdout)

    def test_portable_and_deterministic(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.generate(root, "first")
            self.assertEqual(self.generate(root, "first"), manifest)
            self.assertEqual(self.generate(root, "second"), manifest)
            for name, info in manifest["fixtures"].items():
                a = (root / "first" / name).read_bytes()
                self.assertEqual(a, (root / "second" / name).read_bytes())
                self.assertEqual(hashlib.sha256(a).hexdigest(), info["sha256"])
            self.assertEqual(json.loads((root / "first/manifest.json").read_text()), manifest)
            self.assertEqual(manifest["historical_sources"]["Recovery"]["size"], [1072, 1467])

    def test_independent_pixels_and_failure_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.generate(root, "fixtures")
            fixtures = root / "fixtures"
            cases = {case["id"]: case for case in manifest["cases"]}
            for name, drift in [("v7-v8-collar", True), ("v8-v9-face", True), ("localized-pass", False)]:
                case = cases[name]
                before = read_fixture(fixtures / case["base"])
                after = read_fixture(fixtures / case["candidate"])
                left, top, right, bottom = case["allowed_rect"]
                changed = {(x, y) for y in range(len(before)) for x in range(len(before[y]))
                           if before[y][x] != after[y][x]}
                permitted = {(x, y) for y in range(top, bottom) for x in range(left, right)}
                self.assertTrue(changed & permitted)
                self.assertEqual(bool(changed - permitted), drift)
            self.assertEqual(struct.unpack_from(">II", (fixtures / "recovery.png").read_bytes(), 16), (1072, 1467))
            self.assertEqual(cases["recovery-size"]["expected_size"], [1122, 1402])
            self.assertFalse((fixtures / cases["missing-intermediate"]["base"]).exists())
            self.assertEqual((fixtures / cases["unreadable-working"]["base"]).stat().st_size, 0)
            self.assertNotEqual(cases["inherited-defect"]["prior"]["state"], cases["reopened-fix"]["prior"]["state"])
            inherited = cases["inherited-defect"]
            self.assertEqual(read_fixture(fixtures / inherited["base"])[2][1],
                             read_fixture(fixtures / inherited["candidate"])[2][1])
            reopened = cases["reopened-fix"]
            before = read_fixture(fixtures / reopened["base"])
            after = read_fixture(fixtures / reopened["candidate"])
            self.assertNotEqual(before[2][1], after[2][1])
            self.assertEqual(before[3][4], after[3][4])
            brief = cases["revised-brief"]["brief"]
            self.assertNotEqual(brief["previous_regions"], brief["current_regions"])
            self.assertEqual(manifest["pilot"]["paired_cases"], list(cases))
            self.assertEqual(manifest["pilot"]["max_attempts_per_case_per_arm"], 3)
            self.assertTrue(manifest["pilot"]["unavailable_historical_denominators"])


if __name__ == "__main__":
    unittest.main()
