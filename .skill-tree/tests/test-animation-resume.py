"""Reopen actual recorded attempts and replay approved revisions across interruptions."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import unittest

keys = runpy.run_path(str(Path(__file__).with_name("test-animation-keys.py")))
repair = runpy.run_path(str(Path(__file__).with_name("test-animation-repair.py")))
load, sources = keys["load"], keys["sources"]


class DependencyChecks(keys["Drawings"]):
    def setUp(self):
        super().setUp()
        self.spec.update(mode="video", generation_rate=8, playback_rate=16,
                         keys=[dict(time=t, guide=dict(self.guide, pose=str(t))) for t in (0, "1/4", "1/2", "3/4")])
        self.options.update(method="full", max_inputs=3, dependencies=dict(
            paired_views={"side": self.pin("side.json", dict(camera="left"))},
            masks={"1/4": self.pin("mask.png", self.png(8, 8))},
            motion_plan=self.pin("motion.json", dict(speed=1)), narrative=self.pin("story.json", dict(mood="calm"))))
        self.options["limits"]["calls"] = 8
        self.freeze()

    def checkpoint(self, previous=None):
        data = dict(self.options, action="checkpoint")
        if previous:
            data["previous"] = previous
        self.pin("checkpoint.json", data)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(keys["base"]["workflow"]["main"]([str(self.root), "--animate", "--input",
                             str(self.root / "checkpoint.json")]), 0, out.getvalue())
        return json.loads(out.getvalue())

    def test_selective(self):
        old = self.checkpoint()["checkpoint"]
        self.spec["keys"][1]["guide"]["pose"] = "jump"
        self.freeze()
        changed = self.checkpoint(old)["invalidated"]
        self.assertEqual(changed["drawings"], ["1/8", "1/4", "3/8"])
        self.assertEqual(changed["paired_views"]["side"], changed["drawings"])
        self.assertEqual(changed["findings"], ["0", "1/8", "1/4", "3/8", "1/2"])
        self.assertTrue(changed["export"] and changed["playback"])

    def test_content(self):
        old = self.checkpoint()["checkpoint"]
        deps = self.options["dependencies"]
        deps["paired_views"]["side"] = self.pin("other.json", dict(camera="right"))
        changed = self.checkpoint(old)["invalidated"]
        self.assertFalse(changed["drawings"])
        self.assertEqual(len(changed["paired_views"]["side"]), 8)
        deps["masks"]["1/4"] = self.pin("other.png", self.png(8, 8, [([1, 1, 2, 2], [1, 2, 3, 255])]))
        self.assertEqual(len(self.checkpoint(old)["invalidated"]["drawings"]), 3)
        deps["narrative"] = self.pin("changed.json", dict(mood="hungry"))
        self.assertEqual(len(self.checkpoint(old)["invalidated"]["drawings"]), 8)
        self.pin("motion.json", dict(speed=2))
        with self.assertRaisesRegex(ValueError, "Changed"):
            self.call("reopen")

    def test_rate_and_replay(self):
        old = self.checkpoint()["checkpoint"]
        accepted = self.draw(0)["accepted"]
        self.spec.update(playback_rate=24)
        self.freeze()
        newer = self.checkpoint(old)
        self.assertFalse(newer["invalidated"]["drawings"])
        self.assertTrue(newer["invalidated"]["export"] and newer["invalidated"]["playback"])
        self.assertEqual(self.call("reopen")["accepted"], accepted)
        self.options["dependencies"]["export_settings"] = dict(codec="png")
        changed = self.checkpoint(newer["checkpoint"])["invalidated"]
        self.assertTrue(changed["export"])
        self.assertFalse(changed["drawings"] or changed["playback"])
        self.pin(accepted["image"]["path"], b"stale")
        with self.assertRaises(ValueError):
            self.call("reopen")

    def test_interrupted(self):
        provider = self.call("claim", reference="fixture")["provider"]
        self.assertEqual(self.call("reopen")["provider"]["status"], "in-progress-or-interrupted")
        output = provider["output_directory"] + "/draw.png"
        self.pin(output, self.png(8, 8))
        result = dict(status="succeeded", reference="fixture", outputs=[output])
        observed = self.call("record", result=result)
        self.assertEqual(self.call("record", result=result), observed)
        self.assertEqual(self.call("reopen"), observed)
        self.assertNotIn("accepted", observed)
        with self.assertRaisesRegex(ValueError, "already dispatched"):
            self.call("claim", reference="duplicate")


class Selection(repair["Project"]):
    def approve(self, index):
        self.setup_repair([index], count=4)
        src = json.loads((self.root / "front.json").read_bytes())
        src["order"] = self.pin(f"order{index}.json", (self.root / "front-order.json").read_bytes())
        src["packet"] = f"old{index}.html"
        self.repair["views"] = [self.pin(f"source{index}.json", src)]
        report = self.call_repair()
        note = self.visual_notes(report)["front"]
        visual = dict(front=self.pin(f"proof{index}.json", (self.root / note["path"]).read_bytes()))
        reviewed = self.call_repair(visual=visual)
        pin = self.pin(f"owner{index}.json", dict(reviewed["approval_identity"], decision="accept", owner="fixture"))
        return self.call_repair(visual=visual, approval=pin)["decision"]

    def select(self, **kw):
        return load("2d-recovery").sequence(self.root, dict({"production": "fox", "action": "select"}, **kw),
                                            keys["route"], load, sources)

    def test_rollback(self):
        first = self.approve(1)
        with self.assertRaisesRegex(ValueError, "Unknown sequence recovery action"):
            self.select(action="unexpected", decision=first)
        owner = (self.root / "owner1.json").read_bytes()
        self.pin("owner1.json", b"changed")
        with self.assertRaises(ValueError):
            self.select(decision=first)
        self.pin("owner1.json", owner)
        initial = self.select(decision=first)
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(self.select(decision=first), initial)
        self.assertEqual(after, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        second = self.approve(2)
        original = (self.root / "proof2.json").read_bytes()
        self.pin("proof2.json", b"stale")
        with self.assertRaises(ValueError):
            self.select(current=initial["selection"], decision=second)
        self.assertEqual(self.select(decision=first), initial)
        self.pin("proof2.json", original)
        updated = self.select(current=initial["selection"], decision=second)
        self.assertNotEqual(updated["revision"], initial["revision"])
        self.assertEqual(updated, self.select(current=initial["selection"], decision=second))
        rollback = self.select(action="rollback", current=updated["selection"])
        self.assertEqual(rollback["decision"], first)
        self.assertEqual(rollback["revision"], initial["revision"])
        self.assertFalse(self.select(current=initial["selection"], decision=second)["active"])


if __name__ == "__main__":
    unittest.main()
