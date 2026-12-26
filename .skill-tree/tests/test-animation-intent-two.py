"""Movement decisions drive timed guides and independent observed drawings."""
import json
from pathlib import Path
import runpy
import unittest

keys = runpy.run_path(str(Path(__file__).with_name("test-animation-keys.py")))
play = runpy.run_path(str(Path(__file__).with_name("test-animation-playback.py")))


def brief(case, name, state, gait, branch="east"):
    record = dict(kind="narrative-character-movement", work="trail", period="late", continuity="book",
                  character="fox", branch=branch, state=state, revision=name, facts=[
                      dict(property="gait", value=gait, authority="accepted", decision="walk"),
                      dict(property="grip", value="left", authority="accepted", decision="carry"),
                      dict(property="grip", value="right", authority="accepted", decision="switch",
                           scope=dict(scene="bridge"), exception_of="carry")])
    case.pin(name + ".json", record)
    query = dict(work="trail", continuity="book", period="late", branch=branch, state=state, scene="bridge",
                 subject=dict(kind="character", id="fox"), properties=["gait", "grip"],
                 movement=["gait", "grip"], records=[name + ".json"])
    result = keys["load"]("2d-canon").resolve(case.root, query, keys["sources"])
    return case.pin(name + "-brief.json", result)


class Guides(keys["Drawings"]):
    def test_selective(self):
        limp = dict(side="right", contact="short", pace="slow")
        self.spec["movement"] = [dict(start=0, end="1/2", brief=brief(self, "a", "hurt", limp)),
                                 dict(start="1/2", end=1, brief=brief(self, "b", "well", "normal"))]
        try:
            self.freeze()
        except ValueError as exc:
            self.fail(str(exc))
        old = self.call("checkpoint")
        first = json.dumps(self.call("prepare")["provider"]["request"])
        self.assertIn("short", first)
        self.assertNotIn("short", json.dumps(self.call("prepare", "1/2")["provider"]["request"]))
        self.spec["movement"][0]["brief"] = brief(self, "c", "hurt", dict(limp, pace="steady"))
        self.freeze()
        self.assertEqual(self.call("checkpoint", previous=old["checkpoint"])["invalidated"]["drawings"], ["0"])
        self.spec["movement"][0]["locks"] = {"grip": "left"}
        with self.assertRaisesRegex(ValueError, "constraint"):
            self.freeze()
        self.spec.pop("movement")
        self.freeze()
        self.assertNotIn("movement", self.session["animation"])


class Review(play["Sequence"]):
    def test_observed(self):
        seq = self.clip()
        seq.update(duration="1/4", frames=seq["frames"][:3])
        self.spec.update(duration="1/4", loop=False, shot="take", layer="actors", playback_rate=12,
                         movement=[dict(start=0, end="1/6", brief=brief(self, "a", "hurt", "limp-right")),
                                   dict(start="1/6", end="1/4", brief=brief(self, "b", "well", "normal"))])
        try:
            take = keys["route"](self.root, self.request)
        except ValueError as exc:
            self.fail(str(exc))
        order = {k: seq[k] for k in ("shot", "view", "layer", "loop", "duration", "rate")}
        order.update(revision=take["animation"]["revision"],
                     frames=[dict(time=f["time"], image=f["image"]) for f in seq["frames"]])
        options = dict(session=self.pin("take.json", take), order=self.pin("order.json", order),
                       author="artist", packet="review.html")
        before = (self.root / "a.json").read_bytes()
        for i, frame in enumerate(seq["frames"]):
            note = dict(subject="fox", image=frame["image"], time=frame["time"], reviewer="observer",
                        observed=dict(gait="limp-right" if i < 2 else "normal", grip="right"))
            frame["movement"] = self.pin(f"note-{i}.json", note)
        self.assertEqual(self.check(seq, "review", **options)["technical"], "pass")
        for change in (dict(gait="limp-left"), dict(grip="left")):
            note = json.loads((self.root / "note-0.json").read_text())
            note["observed"].update(change)
            seq["frames"][0]["movement"] = self.pin("wrong.json", note)
            with self.assertRaisesRegex(ValueError, "movement"):
                self.check(seq, "review", **options)
        self.assertEqual(before, (self.root / "a.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
