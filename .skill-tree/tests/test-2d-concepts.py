"""Use the public host handoff with deterministic PNG responses."""

import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
fixture = runpy.run_path(str(SCRIPTS / "2d-regression.py"))
PNG = fixture["fixture_image"]


class ArtCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.provider = {"id": "fixture", "routes": ["generate", "image-conditioned"], "settings": []}

    def write(self, name, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        (self.root / name).write_bytes(raw)
        return {"path": name, "sha256": hashlib.sha256(raw).hexdigest()}

    def call(self, operation, request, status=0, *flags):
        self.write("input.json", request)
        result = subprocess.run([sys.executable, str(SCRIPTS / "2d-workflow.py"), str(self.root),
                                 "--input", str(self.root / "input.json"), "--" + operation, *flags],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def generate(self, attempt, spec, colors):
        def step(action, **fields):
            return self.call("provider-run", {"action": action, "attempt": attempt, **fields})
        prepared = step("prepare", spec=spec | {"provider": self.provider})
        sha = prepared["request_sha256"]
        step("claim", request_sha256=sha, reference="fixture-host")
        outputs = []
        for i, color in enumerate(colors):
            path = prepared["output_directory"] + f"/{i}.png"
            data = PNG(8, 6, [([2, 1, 4, 5], [abs(color), 51, 100, 255])])
            if color < 0:
                data = data[:-12] + fixture["png_chunk"](b"tEXt", b"Note\x00same pixels") + data[-12:]
            self.write(path, data)
            outputs.append(path)
        outcome = step("record", request_sha256=sha, result={"status": "succeeded", "outputs": outputs,
                                                            "reference": "fixture-host"})["outcome"]
        return [{"attempt": attempt, "request_sha256": sha, "output": i, "image": image}
                for i, image in enumerate(outcome["outputs"])]


class ConceptTests(ArtCase):
    def develop(self, subject):
        brief = self.call("brief", {"revision": "b1", "intent": {"asset": subject, "target_use": "card"},
            "direction": {"subject": subject, "scene": "Cross the river", "composition": "diagonal",
                          "camera": "side", "size": [8, 6], "priorities": ["silhouette"]},
            "scope": {"criterion": "Clear side view at card size"}}, 0, "--operation", "create")
        pin = self.write(subject + ".json", brief)
        first, second = self.generate(subject, {"brief": pin, "prompt": brief["draft_prompt"]}, [15, 55])
        def option(item, shape):
            return item | {"notes": {"silhouette": shape, "action": "forward", "composition": "diagonal",
                                     "value": "dark foreground", "color": "blue", "focus": "leading edge"}}
        request = {"brief": pin, "subject": subject, "options": [option(first, "square"), option(second, "round")],
                   "selected": 1, "reason": "Round leading edge reads at small size"}
        draft = self.call("concepts", request)
        self.assertEqual(draft["refine"]["images"][0]["file"], second["image"])
        final, = self.generate(subject + "-detail", draft["refine"], [82])
        checks = dict.fromkeys(["silhouette", "focus", "material", "contact", "detail"], "pass")
        if subject == "character":
            checks["anatomy"] = "pass"
        full = request | {"final": final, "checks": checks}
        self.assertEqual(self.call("concepts", full)["stage"], "detailed-draft")
        self.call("concepts", full | {"checks": checks | {"focus": "fail"}}, 2)
        self.call("concepts", full | {"selected": 0}, 2)
        self.call("concepts", request | {"options": [request["options"][0]] * 2}, 2)
        if subject == "object":
            copy, = self.generate("copy", {"brief": pin, "prompt": brief["draft_prompt"]}, [-15])
            self.assertNotEqual(copy["image"]["sha256"], first["image"]["sha256"])
            self.call("concepts", request | {"options": [request["options"][0], option(copy, "round")]}, 2)
            same, = self.generate("unchanged", draft["refine"], [-55])
            self.call("concepts", full | {"final": same}, 2)
        self.write(first["image"]["path"], PNG(3, 5))
        self.call("concepts", full, 2)

    def test_character(self):
        self.develop("character")

    def test_object(self):
        self.develop("object")


if __name__ == "__main__":
    unittest.main()
