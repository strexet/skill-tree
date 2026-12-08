"""Resolve visual properties through a standalone copy of the 2D entry point."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"


class CanonTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        parent = Path(workspace.name).resolve()
        self.root = parent / "project"
        self.root.mkdir()
        self.package = parent / "installed"
        self.package.mkdir()
        for script in ("2d-workflow.py", "2d-sources.py", "2d-canon.py"):
            if (SCRIPTS / script).is_file():
                shutil.copyfile(SCRIPTS / script, self.package / script)

    def cli(self, request, *args, error=None):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as payload:
            json.dump(request, payload)
            payload.flush()
            run = subprocess.run([sys.executable, "-B", str(self.package / "2d-workflow.py"),
                                  str(self.root), "--input", payload.name, *args],
                                 capture_output=True, text=True)
        self.assertEqual(run.returncode, 2 if error else 0, run.stderr or run.stdout)
        output = json.loads(run.stdout)
        if error:
            self.assertIn(error, output["error"])
        return output

    def write(self, name, record):
        path = self.root / (name + ".json")
        path.write_text(json.dumps(record), encoding="utf-8")
        return path.name

    def image_revision(self, asset, revision, status="working"):
        file = f"{asset}-{revision}.png"
        (self.root / file).write_bytes(file.encode())
        self.cli({"asset": asset, "target_use": "concept", "status": status, "revision": revision,
                  "image": file}, "--sources", "register")
        return {"asset": asset, "revision": revision}, file

    def fact(self, prop, value, decision=None, **extra):
        record = {"property": prop, "value": value, "authority": "accepted" if decision else "proposed", **extra}
        if decision:
            record["decision"] = decision
        return record

    def local(self, name, *facts, **context):
        return self.write(name, {"kind": "project-visual-facts", "revision": name, "work": "boat",
                                 "facts": list(facts), **context})

    def narrative(self, name, *facts):
        return self.write(name, {"kind": "narrative-character-appearance", "revision": name,
                                 "work": "boat", "period": "launch", "character": "merchant",
                                 "state": "maskless", "facts": list(facts)})

    def subject(self, name="merchant", kind="character"):
        return {"kind": kind, "id": name}

    def selection(self, records, *properties, **changes):
        return {"work": "boat", "period": "launch", "subject": self.subject(), "state": "maskless",
                "roles": ["merchant"], "properties": list(properties), "records": records, **changes}

    def properties(self, response):
        return {entry["property"]: entry for entry in response["properties"]}

    def test_equivalent_narrative_and_local_facts_keep_color_and_composition_separate(self):
        palette, _ = self.image_revision("merchant", "shoulder-chest")
        master, _ = self.image_revision("merchant", "approved-floor-chest")
        facts = [
            self.fact("palette", "wheat ochre", "take-color-only", source=palette),
            self.fact("chest_placement", "floor right", "approve-composition", source=master),
        ]
        narrative = self.narrative("appearance", *facts)
        scope = {"subject": self.subject(), "state": "maskless"}
        local = self.local("local", *[{**fact, "scope": scope} for fact in facts], period="launch")
        for record in (narrative, local):
            result = self.properties(self.cli(self.selection([record], "palette", "chest_placement", "grip"), "--canon"))
            self.assertEqual(result["palette"]["value"], "wheat ochre")
            self.assertEqual(result["chest_placement"]["value"], "floor right")
            self.assertEqual(result["grip"]["status"], "unknown")
            palette_evidence = result["palette"]["evidence"][0]
            self.assertEqual(palette_evidence["decision"], "take-color-only")
            self.assertEqual(palette_evidence["scope"], {"work": "boat", "period": "launch", **scope})
            self.assertEqual(palette_evidence["source"]["revision"], "shoulder-chest")
            self.assertEqual(len(palette_evidence["source"]["sha256"]), 64)
            self.assertEqual(result["chest_placement"]["evidence"][0]["source"]["revision"], "approved-floor-chest")
            self.assertEqual(palette_evidence["record"]["path"], record)

    def test_group_sheet_resolves_only_named_roles_and_traits(self):
        head, _ = self.image_revision("maskless-group", "sheet8", status="proposed")
        group = self.local("head-choice",
                           self.fact("head_shape", "number 8", "group-sheet-heads", source=head,
                                     scope={"roles": ["merchant", "herbalist"]}))
        broad = self.local("world", self.fact("head_shape", "cat silhouette", "world-head"))
        for role, expected in (("merchant", "number 8"), ("herbalist", "number 8"),
                               ("blacksmith", "cat silhouette")):
            request = self.selection([broad, group], "head_shape", "eye_color",
                                     subject=self.subject(role), roles=[role])
            result = self.properties(self.cli(request, "--canon"))
            self.assertEqual(result["head_shape"]["value"], expected)
            self.assertEqual(result["eye_color"]["status"], "unknown")
        outsider = self.selection([broad, group], "head_shape", work="another-world")
        self.assertEqual(self.properties(self.cli(outsider, "--canon"))["head_shape"]["status"], "unknown")

    def test_conflicts_keep_both_references_and_periods_separate(self):
        red, _ = self.image_revision("beacon", "red")
        gold, _ = self.image_revision("beacon", "gold")
        scope = {"subject": self.subject("harbor", "location")}
        plan = self.local("harbor-plan", self.fact("beacon", "red", "red-design", scope=scope, source=red),
                          self.fact("walls", "slate", "wall-design", scope=scope), period="launch")
        sketch = self.local("harbor-sketch", self.fact("beacon", "gold", "gold-design", scope=scope, source=gold),
                            self.fact("walls", "slate", "second-wall-design", scope=scope), period="launch")
        older = self.local("historic-harbor", self.fact("roof", "green", "old-roof"), period="before-launch")
        for paths in ([plan, sketch, older], [older, sketch, plan]):
            query = self.selection(paths, "beacon", "walls", "roof", subject=self.subject("harbor", "location"))
            found = self.properties(self.cli(query, "--canon"))
            conflict = found["beacon"]
            self.assertEqual(conflict["status"], "conflict")
            self.assertEqual({row["source"]["revision"] for row in conflict["evidence"]}, {"red", "gold"})
            self.assertEqual({row["decision"] for row in conflict["evidence"]}, {"red-design", "gold-design"})
            self.assertIn("beacon", conflict["question"])
            self.assertEqual(found["walls"]["value"], "slate")
            self.assertEqual(len(found["walls"]["evidence"]), 2)
            self.assertEqual(found["roof"]["status"], "unknown")

    def test_missing_image_preserves_the_decision_question_for_conflicting_records(self):
        first, first_image = self.image_revision("merchant", "first-palette")
        second, _ = self.image_revision("merchant", "second-palette")
        red = self.local("first-decision", self.fact("palette", "ochre", "first-palette", source=first))
        blue = self.local("second-decision", self.fact("palette", "blue", "second-palette", source=second),
                          self.fact("posture", "upright", "posture-approved"))
        (self.root / first_image).unlink()
        query = self.selection([red, blue], "palette", "posture")
        result = self.properties(self.cli(query, "--canon"))

        palette = result["palette"]
        self.assertEqual(palette["status"], "unknown")
        self.assertIn("palette", palette["question"])
        self.assertIn("unavailable indexed evidence", palette["reason"])
        self.assertEqual({row["decision"]: row["source"]["revision"] for row in palette["evidence"]},
                         {"first-palette": "first-palette", "second-palette": "second-palette"})
        lost = next(row for row in palette["evidence"] if row["decision"] == "first-palette")
        self.assertIn(first_image, lost["issue"])
        self.assertEqual(result["posture"]["value"], "upright")

    def test_scoped_exception_and_proposal_preserve_saved_revision(self):
        base = self.local("world-identity", self.fact("coat", "ochre", "coat-base"),
                          self.fact("posture", "upright", "posture-base"))
        scope = {"state": "maskless", "subject": self.subject()}
        update = self.local("merchants-coat", self.fact("coat", "linen", "port-exception",
                                                        scope=scope, exception_of="coat-base"))
        trial = self.local("test-redesign", self.fact("coat", "chrome", scope=scope))
        old = self.cli(self.selection([base], "coat", "posture"), "--canon", "--save", "prior-resolution.json")
        next_root = self.root.with_name("relocated")
        self.root.rename(next_root)
        self.root = next_root
        query = self.selection([base, update, trial], "coat", "posture")
        result = self.properties(self.cli(query, "--canon"))
        self.assertEqual(result["coat"]["value"], "linen")
        self.assertEqual(result["coat"]["evidence"][0]["exception_of"], "coat-base")
        self.assertEqual({row["value"] for row in result["coat"]["alternatives"]}, {"ochre", "chrome"})
        self.assertEqual(result["posture"]["value"], "upright")
        for change in ({"state": "maskbound"}, {"subject": self.subject("herbalist"), "roles": ["herbalist"]}):
            other = self.properties(self.cli({**query, **change}, "--canon"))
            self.assertEqual(other["coat"]["value"], "ochre")
        self.assertEqual(self.cli({}, "--canon", "--resume", "prior-resolution.json"), old)
        (self.root / base).write_bytes((self.root / base).read_bytes() + b"\n")
        self.cli({}, "--canon", "--resume", "prior-resolution.json", error="Saved visual canon evidence changed")

    def test_empty_role_scope_cannot_widen_a_group_decision(self):
        sheet = self.local("broken-sheet", self.fact("outline", "cat", "sheet-choice", scope={"roles": []}))
        self.cli(self.selection([sheet], "outline"), "--canon", error="Fact role scope requires a role")
        result = self.properties(self.cli(self.selection([], "outline", roles=[]), "--canon"))
        self.assertEqual(result["outline"]["status"], "unknown")

    def test_same_record_through_two_relative_paths_does_not_duplicate_a_baseline(self):
        scope = {"subject": self.subject(), "state": "maskless"}
        base = self.local("previous", self.fact("coat", "ochre", "baseline", scope=scope))
        new = self.local("next", self.fact("coat", "linen", "exception", scope=scope, exception_of="baseline"))
        os.link(self.root / base, self.root / "same-file.json")
        for alias in ("./" + base, "same-file.json"):
            query = self.selection([base, alias, new], "coat")
            self.cli(query, "--canon", error=f"Duplicate visual record file: {alias}")

    def test_explicit_exception_for_same_exact_scope_requires_recorded_baseline(self):
        scope = {"subject": self.subject(), "state": "maskless"}
        base = self.local("previous", self.fact("coat", "ochre", "coat-base", scope=scope))
        new = self.local("requested", self.fact("coat", "linen", "coat-next", scope=scope, exception_of="coat-base"))
        paths = [base, new]
        self.assertEqual(self.properties(self.cli(self.selection(paths, "coat"), "--canon"))["coat"]["value"], "linen")
        orphaned = self.properties(self.cli(self.selection([new], "coat"), "--canon"))
        self.assertEqual(orphaned["coat"]["status"], "unknown")
        self.assertIn("coat-base", orphaned["coat"]["alternatives"][0]["issue"])

    def test_unavailable_indexed_evidence_never_hides_the_affected_property(self):
        ref, path = self.image_revision("merchant", "faded-palette")
        scope = {"subject": self.subject(), "state": "maskless"}
        file = self.local("palette-review", self.fact("palette", "ochre", "palette-approved", scope=scope, source=ref),
                          self.fact("posture", "upright", "posture-approved"))
        broad = self.local("palette-default", self.fact("palette", "brown", "world-palette"))
        (self.root / path).write_bytes(b"later bytes")
        query = self.selection([broad, file], "palette", "posture")
        result = self.properties(self.cli(query, "--canon"))
        self.assertEqual(result["palette"]["status"], "unknown")
        self.assertIn(path, result["palette"]["evidence"][0]["issue"])
        self.assertEqual(result["posture"]["value"], "upright")

    def test_unapproved_or_undeclared_properties_are_never_inferred(self):
        experiment, _ = self.image_revision("new-shape", "experiment", status="accepted")
        authored = self.local("experiments", self.fact("outline", "cubist", source=experiment))
        query = self.selection([authored], "outline")
        result = self.properties(self.cli(query, "--canon"))["outline"]
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("value", result)
        self.assertEqual(result["alternatives"][0]["source"]["revision"], "experiment")
        empty = self.properties(self.cli(self.selection([], "outline"), "--canon"))
        self.assertEqual(empty["outline"]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
