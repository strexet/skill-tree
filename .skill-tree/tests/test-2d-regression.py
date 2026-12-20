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


    def test_blind_reference_controls(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            baseline = self.generate(root, "original")
            def call(status=0, **kw):
                request = root / "request.json"
                request.write_text(json.dumps(dict(kind="reference-v1", **kw)))
                result = subprocess.run([sys.executable, str(ROUTER), str(root), "--regression",
                                         "--input", str(request)], text=True, capture_output=True)
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                return json.loads(result.stdout)
            a = call(output="test")
            self.assertEqual(a["cohort"], "synthetic")
            self.assertEqual(a, call(manifest=a["manifest"]))
            self.assertEqual(a["manifest"]["sha256"], call(output="other")["manifest"]["sha256"])
            self.assertEqual(self.generate(root, "original"), baseline)
            self.assertEqual(len(baseline["pilot"]["paired_cases"]), 9)
            folder = root / "test/blind"
            private = root / "test/private"
            packet = json.loads((folder/"choices.json").read_bytes())
            key = private / "labels.json"
            labels = json.loads(key.read_bytes())
            self.assertEqual(set(packet), set(labels))
            self.assertEqual({v["edit"] for v in labels.values()}, {"stylization", "mirrored", "hidden",
                             "small", "wrong-mask", "undersized", "translucent", "interacting", "omission"})
            self.assertGreater(len({v["correct"] for v in labels.values()}), 1)
            for name, row in packet.items():
                self.assertEqual(set(row), {"choices","candidate","target"})
                label = labels[name]
                self.assertEqual(label["source"], label["order"][label["correct"]-1])
                self.assertEqual(len(row["choices"]), 3)
                for pin in row["choices"]+[row["candidate"]]:
                    self.assertTrue(pin["path"].startswith(name))
                    self.assertEqual(hashlib.sha256((folder/pin["path"]).read_bytes()).hexdigest(), pin["sha256"])
                source = read_fixture(folder/row["choices"][label["correct"]-1]["path"])
                candidate = read_fixture(folder/row["candidate"]["path"])
                delta = {(x,y) for y,line in enumerate(source) for x,pixel in enumerate(line) if candidate[y][x] != pixel}
                def support(key):
                    return {(x,y) for left,top,w,h in label[key] for x in range(left,left+w) for y in range(top,top+h)}
                self.assertEqual(delta, support("expected"))
                self.assertEqual(delta <= support("proposed"), label["edit"] not in ("wrong-mask", "undersized"))
            call(2, output="leak", correct=1)
            def tamper(path):
                old = path.read_bytes() if path.exists() else None
                path.write_bytes(b"answer")
                call(2, manifest=a["manifest"])
                if old is not None:
                    path.write_bytes(old)
                else:
                    path.unlink()
            for item in (key, folder/"correct.txt", folder/"choices.json", folder/row["candidate"]["path"]):
                tamper(item)

            # Offline contract for a local cohort. Fixture permission has no authority outside this directory.
            def pin(path):
                return dict(path=str(path.relative_to(root)), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            name = next(k for k in labels if labels[k]["edit"] == "stylization")
            row, label = packet[name], labels[name]
            choices = {k:pin(folder/v["path"]) for k,v in zip(label["order"], row["choices"])}
            truth = {k:v for k,v in label.items() if k not in ("order","identity","correct")}
            group = dict(choices=choices, truth=truth, candidate=pin(folder/row["candidate"]["path"]))
            permit = root / "permission.json"
            def authorize(excluded):
                permit.write_text(json.dumps(dict(kind="local-evaluation", authority="offline fixture",
                                                  excluded=excluded, groups=[group])))
                return pin(permit)
            call(2, output="development", authorization=authorize([label["source"]]))
            grant = authorize(["unused"])
            result = call(output="private-local", authorization=grant)
            self.assertEqual(result, call(manifest=result["manifest"]))
            self.assertNotIn("group-", (root/result["blind"]["path"]).read_text())
            self.assertNotEqual(result["cohort"], a["cohort"])
            original = folder/row["choices"][0]["path"]
            data = original.read_bytes()
            original.write_bytes(b"changed")
            call(2, manifest=result["manifest"])
            original.write_bytes(data)
            truth["source"] = label["order"][label["correct"] % 3]
            authorize(["unused"])
            call(2, manifest=result["manifest"])


if __name__ == "__main__":
    unittest.main()
