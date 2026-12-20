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

    def test_subject_refinement_and_style(self):
        for kind, title, cues in [
                ("character", "cat mage", {"ear": "folded", "fang": "one tooth"}),
                ("object", "shop bottle", {"outline": "sloping shoulders", "label": "oval"})]:
            with self.subTest(subject=title):
                pin = self.write(kind+".png", PNG(8, 6))
                observations = [dict(trait=k, value=v, region=[1, 0, 3, 4], side="none",
                                     visibility="visible", confidence="high", importance=4,
                                     kind="identity", adaptation="round the outline") for k, v in cues.items()]
                data = dict(revision="initial", intent=dict(asset=kind, target_use="card", operation="create"),
                            direction=dict(subject=title, scene="At the counter", camera="front",
                                           composition="center", size=[8, 6], priorities=["readability"]),
                            scope=dict(criterion="Readable at card size", allowed=["costume", "pose"]),
                            references=[dict(role="subject", path=pin["path"])],
                            likeness=dict(views=[dict(view="front", image_sha256=pin["sha256"],
                                                      orientation="normal", observations=observations)]))
                brief = self.call("brief", data)
                origin = self.write(kind+"-brief.json", brief)
                disconnected = dict(data, revision="lost", previous=origin["path"], references=[])
                disconnected.pop("likeness")
                self.call("brief", disconnected, 2)
                request = dict(brief=origin, prompt=brief["draft_prompt"], images=[dict(role="subject", file=pin)])
                options = self.generate(kind+"-drafts", request, [30, 65])
                notes = dict(silhouette="round", action="sit", composition="center", color="blue",
                             value="dark foreground", focus="outline")
                comparison = dict(brief=origin, selected=1, reason="Readable shape", subject=kind,
                                  options=[dict(row, notes=notes) for row in options])
                selected = self.call("concepts", comparison)
                self.assertEqual(selected["subject_evidence"]["required"], sorted(cues))
                self.assertEqual(selected["refine"]["images"][1], request["images"][0])
                self.assertNotIn("approval", selected)
                wrong = dict(selected["refine"], provider=self.provider, images=list(reversed(selected["refine"]["images"])))
                wrong["images"][0] = dict(wrong["images"][0], role="style")
                self.call("provider-run", dict(action="prepare", attempt="wrong", spec=wrong), 2)
                final, = self.generate(kind+"-detail", selected["refine"], [82])

                def scene(output):
                    keys = ["readability", "occlusion", "lighting", "contact", "style", *["trait:"+k for k in cues]]
                    return dict(image_sha256=output["image"]["sha256"],
                                profile_sha256=brief["subject_profile"]["sha256"], observations={
                        k: dict(result="pass", observation="Fixture observation for "+k) for k in keys})

                checks = dict.fromkeys(["silhouette", "focus", "material", "contact", "detail"], "pass")
                if kind == "character":
                    checks["anatomy"] = "pass"
                self.call("concepts", dict(comparison, final=final, checks=checks), 2)
                checks["scene"] = scene(final)
                detailed = self.call("concepts", dict(comparison, final=final, checks=checks))
                self.assertEqual(detailed["stage"], "detailed-draft")
                style = dict(mode="trial", base=final["image"], subject=title, subject_origin=origin,
                             subject_base=final, camera="front", scope=dict(exclude=["identity"],
                             apply=dict(brush=dict(region="surface", treatment="fantasy ink"))))
                self.call("style", dict(style, camera="side"), 2)
                self.call("style", {k: v for k, v in style.items() if k not in ("subject_origin", "subject_base")}, 2)
                self.call("style", dict(style, scope=dict(exclude=[], apply={
                    next(iter(cues)): dict(region="head", treatment="erase")})), 2)
                prep = self.call("style", style)
                trial, = self.generate(kind+"-style", prep["spec"], [109])
                verdict = dict.fromkeys(["identity", "camera", "pose", "prop-function", "contacts"], "pass")
                verdict.update(visible={"brush": "pass"}, excluded={"identity": "pass"}, scene=scene(trial))
                styled = self.call("style", dict(style, result=trial, checks=verdict))
                self.assertEqual(styled["subject_evidence"], selected["subject_evidence"])
                edit = dict(data, revision="scene", intent=dict(data["intent"], operation="edit",
                            source_image=final["image"]["path"], change_request="Replace background"),
                            scope=dict(allowed=["background"], protected=["identity"], criterion="New sky"))
                self.assertTrue(self.call("brief", edit)["ready"])
                self.call("brief", dict(edit, references=[], likeness=None), 2)
                for prop in ("pose", next(iter(cues))):
                    self.call("brief", dict(edit, scope=dict(edit["scope"], allowed=[prop])), 2)
                sample = trial["image"]
                approval = self.write(kind+"-approval.json", dict(kind="owner-style-approval",
                                                                  sample=sample, scope=style["scope"]))
                transfer = dict(style, mode="transfer", sample=sample, approval=approval)
                plan = self.call("style", transfer)["spec"]
                swapped = [dict(v) for v in plan["images"]]
                swapped[0]["file"], swapped[1]["file"] = swapped[1]["file"], swapped[0]["file"]
                self.call("provider-run", dict(action="prepare", attempt="wrong-style",
                          spec=dict(plan, provider=self.provider, images=swapped)), 2)
                applied, = self.generate(kind+"-transfer", plan, [114])
                approved = self.call("style", dict(transfer, result=applied,
                                                   checks=dict(verdict, scene=scene(applied))))
                self.assertEqual(approved["stage"], "transfer-draft")
                verdict["scene"]["observations"]["style"]["result"] = "fail"
                self.call("style", dict(style, result=trial, checks=verdict), 2)

    def test_character(self):
        self.develop("character")

    def test_object(self):
        self.develop("object")


if __name__ == "__main__":
    unittest.main()
