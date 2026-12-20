#!/usr/bin/env python3
"""Verify provider routing, execution and recoverable attempts through the 2D entry point."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
PNG = runpy.run_path(str(SCRIPTS / "2d-regression.py"))["fixture_image"]


class ProviderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = PNG(4, 3)
        self.write("base.png", self.base)
        self.write("donor.png", PNG(2, 1))
        self.capabilities = {"id": "fixture", "routes": ["generate", "image-conditioned", "crop-only"],
                             "settings": ["seed"]}
        self.spec = {"provider": self.capabilities, "prompt": "Repair only the selected object.",
                     "settings": {"seed": 8}, "images": [
                         {"role": "base", "file": self.pin("base.png")},
                         {"role": "donor", "file": self.pin("donor.png")},
                     ]}

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        return path

    def pin(self, name):
        return {"path": name, "sha256": hashlib.sha256((self.root / name).read_bytes()).hexdigest()}

    def call(self, payload, expected=0, adapter=None):
        path = self.write("input.json", payload)
        env = os.environ.copy()
        if adapter:
            env["SKILL_TREE_2D_PROVIDER_EXECUTABLE"] = str(adapter)
        result = subprocess.run([sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root),
                                 "--provider-run", "--input", str(path)], env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_exact_local_attempt_and_ordered_input_payload(self):
        adapter = self.write("adapter", f"""#!{sys.executable}
import json
from pathlib import Path
import sys
request=json.load(sys.stdin)
assert request["request"]["settings"] == {{"seed": 8}}
assert request["request"]["prompt"] == "Repair only the selected object."
assert [row["role"] for row in request["request"]["images"]] == ["base", "donor"]
assert request["request"]["route"] == "image-conditioned"
base = Path(request["request"]["images"][0]["file"]["path"])
assert base.parent.name == "inputs"
original = Path("base.png").read_bytes()
Path("base.png").write_bytes(b"Changed original during provider execution")
assert base.read_bytes() == original
Path("base.png").write_bytes(original)
output=Path(request["output_directory"]) / "response.png"
output.write_bytes(Path(request["request"]["images"][0]["file"]["path"]).read_bytes())
print(json.dumps({{"status":"succeeded","outputs":[output.as_posix()],"usage":{{"images":1}}}}))
""".encode())
        adapter.chmod(0o700)
        request = {"action": "execute", "attempt": "edit-1", "spec": self.spec}
        result = self.call(request, adapter=adapter)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["outcome"]["usage"], {"images": 1})
        self.assertEqual(result["outcome"]["outputs"][0]["sha256"], self.pin("base.png")["sha256"])
        opened = self.call({"action": "reopen", "attempt": "edit-1"})
        self.assertEqual(opened["request"], result["request"])
        self.assertEqual(opened["outcome"], result["outcome"])
        self.assertIn("already dispatched", self.call(request, expected=2, adapter=adapter)["error"])
        self.write(result["outcome"]["outputs"][0]["path"], PNG(3, 3))
        stale = self.call({"action": "reopen", "attempt": "edit-1"})
        self.assertEqual(stale["status"], "stale")
        self.assertIn("Changed bytes for provider output", stale["issues"][0])
        self.assertEqual(stale["outcome"], result["outcome"])

    def test_prepare_claim_interruption_and_no_implicit_retry(self):
        request = {"action": "prepare", "attempt": "create-1", "spec": self.spec | {"images": []}}
        prepared = self.call(request)
        self.assertEqual(prepared["request"]["route"], "generate")
        sha = prepared["request_sha256"]
        self.assertEqual(self.call(request), prepared)
        claim = {"action": "claim", "attempt": "create-1", "request_sha256": sha, "reference": "fixture-host"}
        self.assertEqual(self.call(claim)["status"], "dispatched")
        self.assertEqual(self.call({"action": "reopen", "attempt": "create-1"})["status"], "in-progress-or-interrupted")
        self.assertIn("already dispatched", self.call(claim, expected=2)["error"])
        response = {"action": "record", "attempt": "create-1", "request_sha256": sha,
                    "result": {"status": "interrupted", "reference": "fixture-host-timeout", "duration_ms": 90}}
        first = self.call(response)
        self.assertEqual(first["status"], "interrupted")
        self.assertEqual(self.call(response)["outcome"], first["outcome"])

    def test_crop_only_and_unsupported_or_changed_inputs(self):
        crop = {"name": "head", "frame": "top-left source pixels", "origin": [1, 1], "size": [2, 1]}
        spec = self.spec | {"images": [{"role": "donor", "file": self.pin("donor.png"), "crop": crop}]}
        request = {"action": "prepare", "attempt": "crop-1", "spec": spec}
        self.assertEqual(self.call(request)["request"]["route"], "crop-only")
        invalid = spec | {"provider": self.capabilities | {"routes": ["generate"]}}
        self.assertIn("crop-only route", self.call(request | {"attempt": "bad", "spec": invalid}, expected=2)["error"])
        self.assertIn("exceed the provider",
                      self.call(request | {"attempt": "bad", "spec": spec | {"settings": {"wrong": True}}}, expected=2)["error"])
        self.write("donor.png", PNG(5, 1))
        stale = self.call({"action": "reopen", "attempt": "crop-1"})
        self.assertEqual(stale["status"], "stale")
        self.assertIn("Changed bytes", stale["issues"][0])

    def test_concurrent_claim_and_drift_keep_exact_dispatched_bytes(self):
        attempt = "host-race"
        prepared = self.call({"action": "prepare", "attempt": attempt, "spec": self.spec})
        keys = {"attempt": attempt, "request_sha256": prepared["request_sha256"]}
        path = self.write("same-claim.json", {"action": "claim", "reference": "fixture-host"} | keys)
        argv = [sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root), "--provider-run", "--input", str(path)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: subprocess.run(argv, capture_output=True, text=True), range(2)))
        self.assertEqual(sorted(result.returncode for result in outcomes), [0, 2])
        claim = json.loads(next(result.stdout for result in outcomes if result.returncode == 0))
        staged = claim["dispatch"]["execution"]["images"][0]["file"]
        self.write("base.png", PNG(3, 3))
        self.assertEqual((self.root / staged["path"]).read_bytes(), self.base)
        recorded = self.call({"action": "record", "result": {"status": "failed", "reference": "provider отказ"}} | keys)
        self.assertEqual(recorded["status"], "stale")
        self.assertEqual(recorded["outcome"]["status"], "failed")

    def test_ready_brief_binds_ordered_reference_roles(self):
        brief = {"kind": "2d-art-brief", "ready": True, "draft_prompt": self.spec["prompt"],
                 "route": {"source_sha256": self.pin("base.png")["sha256"]},
                 "references": [row["file"] | {"role": row["role"]} for row in self.spec["images"]]}
        self.write("brief.json", brief)
        spec = self.spec | {"brief": self.pin("brief.json")}
        request = {"action": "prepare", "attempt": "brief-matched", "spec": spec}
        self.assertEqual(self.call(request)["status"], "prepared")
        request.update(attempt="brief-mismatch", spec=spec | {"images": list(reversed(spec["images"]))})
        self.assertIn("ordered inputs", self.call(request, expected=2)["error"])

    def test_ready_brief_accepts_verified_crop_without_dispatching_full_source(self):
        crop = {"name": "clasp", "frame": "top-left source pixels", "origin": [1, 0], "size": [2, 1]}
        original = self.pin("base.png")
        self.write("crop.png", PNG(2, 1, (([0, 0, 1, 1], [19, 51, 110, 255]), ([1, 0, 2, 1], [20, 51, 110, 255]))))
        cropped = {"role": "base", "file": self.pin("crop.png"), "crop": crop, "source": original}
        self.write("brief.json", {"kind": "2d-art-brief", "ready": True, "draft_prompt": self.spec["prompt"],
                                 "references": [original | {"role": "base"}], "route": {"source_sha256": original["sha256"]}})
        spec = self.spec | {"brief": self.pin("brief.json"), "images": [cropped]}
        prepared = self.call({"action": "prepare", "attempt": "verified-crop", "spec": spec})
        self.assertEqual(prepared["request"]["route"], "crop-only")
        self.assertEqual(prepared["request"]["images"][0]["source"], original)
        claimed = self.call({"action": "claim", "attempt": "verified-crop", "reference": "fixture",
                             "request_sha256": prepared["request_sha256"]})
        execution = claimed["dispatch"]["execution"]["images"][0]
        self.assertEqual(execution["file"]["sha256"], cropped["file"]["sha256"])
        self.assertNotIn("source", execution)
        bad = cropped | {"file": self.pin("donor.png")}
        self.assertIn("declared source rectangle",
                      self.call({"action": "prepare", "attempt": "bad-crop", "spec": spec | {"images": [bad]}}, expected=2)["error"])

    def test_interrupted_and_failed_command_attempts_keep_terminal_evidence(self):
        for attempt, driver_code, expected in [
            ("timed", "import time; time.sleep(8)", "interrupted"),
            ("exited", "raise SystemExit(4)", "interrupted"),
            ("oversized", "import sys; sys.stdout.write('a' * 1000000)", "interrupted"),
        ]:
            with self.subTest(attempt=attempt):
                adapter = self.write(attempt + "-adapter", f"#!{sys.executable}\n{driver_code}\n".encode())
                adapter.chmod(0o700)
                spec = self.spec | {"images": [], "timeout_seconds": 1}
                started = time.monotonic()
                first = self.call({"action": "execute", "attempt": attempt, "spec": spec}, adapter=adapter)
                self.assertLess(time.monotonic() - started, 5)
                self.assertEqual(first["status"], expected)
                if attempt == "oversized":
                    self.assertIn("metadata limit", first["outcome"]["message"])
                invalid = {"action": "record", "attempt": attempt, "request_sha256": first["request_sha256"],
                           "result": {"status": "failed", "reference": "host"}}
                self.assertIn("original dispatch channel", self.call(invalid, expected=2)["error"])
                self.assertEqual(self.call({"action": "reopen", "attempt": attempt})["outcome"], first["outcome"])


if __name__ == "__main__":
    unittest.main()
