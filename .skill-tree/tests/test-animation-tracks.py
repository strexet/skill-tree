"""Sequence route on supplied, rendered and annotated frames."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-timeline.py")))
load, sources = base["load"], base["sources"]
reg = load("2d-regression")


class Sequence(base["Project"]):
    def clip(self, issue="swap", bad=False):
        return reg.sequence(self.root, self.root, issue, bad, sources)

    def check(self, seq, action="tracks", **options):
        request = dict(sequence=seq, action=action, **options)
        return load("2d-tracks").inspect(self.root, request, base["route"], load, sources)

    def kinds(self, seq, action="tracks", **options):
        return {f["kind"] for f in self.check(seq, action, **options)["findings"]}


class Tracks(Sequence):
    def test_blind_replay(self):
        manifest = reg.materialize(self.root, {"kind": "animation", "output": "controls"}, sources)
        clips = reg.load_sequences(self.root, manifest, sources)
        predictions = {key: self.check(seq)["findings"] for key, seq in clips.items()}
        for key, truth in reg.load_sequences(self.root, manifest, sources, labels=True).items():
            if truth["class"] in ("swap", "turn", "transfer", "occlusion", "mirror"):
                self.assertEqual(bool(predictions[key]), truth["defect"])
                if truth["defect"]:
                    fault = next(x for x in predictions[key] if x["kind"] == "identity")
                    self.assertEqual((fault["view"], fault["pair"][1]), ("front", 6))
                    if truth["class"] == "occlusion":
                        self.assertEqual(fault["pair"], [3, 6])
                        self.assertEqual(fault["subject"], "fox")

    def test_cli_and_missing(self):
        seq = self.clip()
        observations = seq["frames"][4]["observations"]
        observations[-1] = observations[0]
        self.pin("input.json", dict(sequence=seq))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(base["workflow"]["main"]([str(self.root), "--review-sequence", "--input",
                             str(self.root / "input.json"), "--save", "report.json"]), 0)
        report = json.loads((self.root / "report.json").read_bytes())
        self.assertEqual({f["kind"] for f in report["findings"]}, {"duplicate", "missing"})

    def test_confidence(self):
        seq = self.clip()
        frame = seq["frames"][6]
        obs = frame["observations"][0]
        obs.update(confidence=.5, region=[10, 6, 11, 7])
        self.assertIn("uncertain", self.kinds(seq))
        obs["annotation"] = self.pin("note.json", dict(shot="take", layer="actors", view="front", time=frame["time"],
            image=frame["image"], observation=obs, reviewer="artist", confirmed=True, reason="visible left marking"))
        self.assertFalse(self.kinds(seq))
        obs["side"] = "right"
        with self.assertRaises(ValueError):
            self.check(seq)

    def test_visibility_and_session(self):
        seq = self.clip("occlusion")
        self.spec.update(shot="take", layer="actors", loop=False, playback_rate=12)
        pin = self.pin("plan.json", base["route"](self.root, self.request))
        self.assertFalse(self.kinds(seq, session=pin))
        seq["frames"][4]["required_visible"] = ["paw"]
        self.assertIn("missing", self.kinds(seq))
        seq["view"] = "side"
        with self.assertRaises(ValueError):
            self.check(seq, session=pin)


if __name__ == "__main__":
    unittest.main()
