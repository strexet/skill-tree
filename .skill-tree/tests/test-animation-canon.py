"""Optional explicit movement evidence from read-only supplied character records."""
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-2d-canon.py")))["CanonTests"]


class Motion(unittest.TestCase):
    setUp, cli, write, local, subject, selection, fact, image_revision = (
        getattr(base, k) for k in ("setUp", "cli", "write", "local", "subject", "selection", "fact", "image_revision"))

    def query(self, *facts):
        scope = dict(subject=self.subject(), continuity="book")
        record = self.local("route", self.fact("gait", "walk", "normal", scope=scope),
                            self.fact("gait", "limp-right", "sprain", exception_of="normal",
                                      scope=dict(scope, branch="east", state="injured", scene="entry")),
                            self.fact("injury", "left", authority="observed"),
                            self.fact("injury", "right"), *facts)
        return self.selection([record], "gait", "injury", state="injured", continuity="book",
                              branch="east", scene="entry", movement=["gait"])

    def test_scoped(self):
        query = self.query()
        before = (self.root / "route.json").read_bytes()
        answer = self.cli(query, "--canon", "--save", "accepted.json")
        cue = answer["motion"]["gait"]
        self.assertEqual(cue["value"], "limp-right")
        self.assertEqual(cue["evidence"][0]["decision"], "sprain")
        self.assertEqual(cue["evidence"][0]["record"], answer["records"][0])
        self.assertEqual({a["authority"] for a in answer["properties"][1]["alternatives"]},
                         {"proposed", "observed"})
        for change in (dict(state="well"), dict(state="healed"), dict(branch="west"), dict(scene="exit")):
            self.assertEqual(self.cli(dict(query, **change), "--canon")["motion"]["gait"]["value"], "walk")
        self.assertEqual(before, (self.root / "route.json").read_bytes())
        self.query(self.fact("pace", "slow"))
        self.cli({}, "--canon", "--resume", "accepted.json", error="changed")

    def test_evidence(self):
        query = self.query(self.fact("personality", "stubborn", "author"))
        self.cli(dict(query, movement=["injury"]), "--canon", error="injury")
        self.cli(dict(query, continuity="alternate"), "--canon", error="gait")
        self.cli(dict(query, scene=""), "--canon", error="scene")
        conflict = self.query(self.fact("gait", "limp-left", "other",
                              scope=dict(subject=self.subject(), continuity="book",
                                         branch="east", state="injured", scene="entry")))
        self.cli(conflict, "--canon", error="conflict")
        ref, path = self.image_revision("sleeve", "v1")
        stale = self.query(self.fact("grip", "left", "carry", source=ref,
                                    scope=dict(subject=self.subject(), continuity="book")))
        (self.root / path).write_bytes(b"edited")
        self.cli(dict(stale, properties=["grip"], movement=["grip"]), "--canon", error="grip")

    def test_supplied_character_state(self):
        names = ["posture", "gait", "pace", "handedness", "injury", "equipment", "grip", "gesture", "intent"]
        values = ["upright", "walk", "steady", "left", "none", "lantern", "left", "wave", "signal"]
        facts = [self.fact(k, v, "approved-" + k) for k, v in zip(names, values)]
        record = self.write("state", dict(kind="narrative-character-movement", revision="selected-state",
                            character="merchant", work="boat", continuity="book", period="launch",
                            state="healed", branch="east", scene="return", facts=facts))
        request = self.selection([record], *names, state="healed", branch="east", continuity="book",
                                 scene="return", movement=names)
        answer = self.cli(request, "--canon")
        self.assertEqual([answer["motion"][k]["value"] for k in names], values)
        self.cli(dict(request, branch="west"), "--canon", error="unknown")

    def test_no_story(self):
        self.assertNotIn("motion", self.cli(self.selection([], "coat"), "--canon"))
        self.cli(dict(operation="create", asset="fox", target_use="study"), "--operation", "create")


del base

if __name__ == "__main__":
    unittest.main()
