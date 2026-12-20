"""Verify comparison boundaries with controlled art observations."""

import copy
from pathlib import Path
import runpy
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name("test-2d-concepts.py")))


class SeriesTests(helpers["ArtCase"]):
    def setUp(self):
        super().setUp()
        self.request = {"identities": {}, "panels": [], "target_camera": "front"}
        for n in range(5):
            name = f"merchant-{n}"
            traits = {"face": f"jaw-{n}", "landmarks": "eyes 3px apart", "silhouette": "pear",
                      "clothing": "coat", "materials": "linen", "asymmetry": "left scar",
                      "equipment": "scale", "glow": "none"}
            self.request["identities"][name] = traits
            pin = self.write(name + ".png", helpers["PNG"](8, 6, [([2, 1, 4, 5], [n, 51, 100, 255])]))
            self.request["panels"].append({"identity": name, "state": "day", "image": pin,
                "observed": traits.copy(), "changes": {}, "camera": "front", "pose": "neutral",
                "light": "soft", "scale": 1})
        night = copy.deepcopy(self.request["panels"][0])
        night.update(state="night", changes={"equipment": "lamp", "glow": "blue"},
                     image=self.write("night.png", helpers["PNG"](8, 6)))
        night["observed"].update(night["changes"])
        self.request["panels"].append(night)
        self.night = night

    def test_cast_and_two_states(self):
        self.assertEqual(self.call("series", self.request)["status"], "consistent")
        self.night["observed"]["equipment"] = "scale"
        self.assertIn("equipment", self.call("series", self.request)["panels"][-1]["drift"])
        self.night["observed"]["face"] = "jaw-1"
        result = self.call("series", self.request)
        self.assertEqual(result["status"], "drift")
        self.assertIn("face", result["panels"][-1]["drift"])
        self.night["changes"]["face"] = "jaw-1"
        self.call("series", self.request, 2)

    def test_measurement_needs_comparable_views(self):
        for key, value in (("pose", "jump"), ("scale", 2), ("camera", "side"), ("light", "hard")):
            request = copy.deepcopy(self.request)
            last = request["panels"][-1]
            last[key] = value
            last["observed"]["landmarks"] = "unmeasurable"
            result = self.call("series", request)
            self.assertEqual(result["status"], "unresolved")
            self.assertIn(key, result["panels"][-1]["unmatched"])
            self.assertFalse(result["panels"][-1]["measurable"])
        self.request["target_camera"] = "game"
        self.assertEqual(self.call("series", self.request)["status"], "unresolved")

    def test_distinct_faces_and_source_drift(self):
        self.night["state"] = "day"
        self.call("series", self.request, 2)
        self.night["state"] = "night"
        self.request["identities"]["merchant-1"]["face"] = "jaw-0"
        self.call("series", self.request, 2)
        self.request["identities"]["merchant-1"]["face"] = "jaw-1"
        self.write("night.png", helpers["PNG"](5, 5))
        self.call("series", self.request, 2)



class LikenessTests(helpers["ArtCase"]):
    def setup_subject(self, name="cat", trait="ear"):
        pin = self.write(name+".png", helpers["PNG"](8, 6))
        self.base = pin
        desc = dict(trait=trait, value="folded", region=[1, 0, 3, 4], side="left", visibility="visible",
                    confidence="high", importance=4, kind="identity", adaptation="oversized fold")
        brief = self.call("brief", dict(revision="initial", intent=dict(asset=name, target_use="card", operation="create"),
            direction=dict(subject=name, scene="At the counter", camera="front",
                           composition="center", size=[8, 6], priorities=["readability"]),
            scope=dict(criterion="Readable at card size", allowed=["costume", "pose"]),
            references=[dict(role="subject", path=pin["path"])],
            likeness=dict(views=[dict(view="front", image_sha256=pin["sha256"], orientation="normal",
                                      observations=[desc, dict(desc, trait="fang" if name == "cat" else "seal",
                                                               side="none", value="small")])])))
        self.origin = self.write("origin.json", brief)
        self.trait = trait
        self.extra = "fang" if name == "cat" else "seal"

    def panel(self, n, pose="neutral", **changes):
        pin = self.write(f"{n}.png", helpers["PNG"](8, 6, [([2, 1, 4, 5], [n, 51, 100, 255])]))
        observe = dict(action="observe", candidate=pin, visibility="left edge clear", description="curled edge",
                       camera="front", light="soft", scale=1, pose=pose)
        blind = self.call("series", observe)
        self.assertNotIn("questions", blind)
        reveal = dict(action="reveal", blind=self.write(f"blind{n}", blind), origin=self.origin)
        questions = self.call("series", reveal)
        row = dict(status="preserved", side="left", value="folded", observation="curved edge", region=[1, 1, 2, 2])
        return dict(questions=self.write(f"ask{n}", questions), scores=dict(brief=4, scene=5, quality=5, style=4),
                    traits={self.trait: dict(row, **changes), self.extra: dict(row, side="none", value="small")})

    def test_blind_rank_and_approval(self):
        self.setup_subject()
        self.call("series", dict(action="reveal", origin=self.origin), 2)
        a = self.panel(10, side="right")
        a["metric"] = 1.0
        b = self.panel(22, pose="jump", status="adapted", value="oversized fold")
        b["scores"]["quality"] = 2
        a["traits"]["fang"]["status"] = "missing"
        request = dict(action="compare", panels=[a, b])
        report = self.call("series", request)
        bad, good = report["panels"]
        self.assertEqual(bad["blocked"], ["ear", "fang"])
        self.assertEqual(bad["traits"]["ear"]["status"], "conflicting")
        self.assertEqual(len(bad["findings"]), 2)
        self.assertEqual(report["rankings"]["quality"], [0, 1])
        self.assertEqual(report["rankings"]["identity"], [1, 0])
        self.assertFalse(good["measurable"])
        self.assertTrue(good["eligible"])
        gate = dict(mode="broad", asset="cat", view="front", target_use="card", brief="initial", revision="v2",
                    change=dict(previous_brief="b0", properties=["costume"], reason="new look"), base=self.base,
                    subject_review=self.write("report", report), candidate=bad["candidate"])
        self.assertIn("subject-likeness", self.call("review-art", gate)["blockers"])
        gate["candidate"] = good["candidate"]
        self.assertEqual(self.call("review-art", gate)["blockers"], ["visual-review", "owner-whole-image-approval"])
        self.write("blind10", {})
        self.call("review-art", gate, 2)

    def test_derived_and_retained_subject(self):
        self.setup_subject()
        import json
        brief = json.loads((self.root / self.origin["path"]).read_text())
        spec = dict(brief=self.origin, prompt=brief["draft_prompt"], images=[dict(role="subject", file=self.base)])
        base = self.generate("draft", spec, [12])[0]["image"]
        panel = self.panel(31)
        candidate = self.call("series", dict(action="compare", panels=[panel]))["panels"][0]["candidate"]
        change = dict(previous_brief="b0", properties=["costume"], reason="new look")
        gate = dict(mode="broad", asset="cat", view="front", target_use="card", brief="initial", revision="v2",
                    change=change, base=base, candidate=candidate)
        self.assertIn("subject-likeness", self.call("review-art", gate)["blockers"])
        origin = self.origin
        request = brief["request"]
        request["likeness"]["views"][0]["observations"][0]["importance"] = 3
        self.origin = self.write("alternate", self.call("brief", request))
        other = self.call("series", dict(action="compare", panels=[self.panel(31)]))
        self.call("review-art", dict(gate, subject_review=self.write("swapped", other)), 2)
        self.origin = origin
        report = self.call("series", dict(action="compare", panels=[self.panel(31)]))
        self.assertNotIn("subject-likeness", self.call("review-art", dict(gate,
                         subject_review=self.write("correct", report)))["blockers"])
        ref = dict(asset="cat", revision="v1")
        self.call("sources", dict(ref, status="working", image=base["path"], target_use="card"), 0, "register")
        spec = dict(mode="broad", base=ref, view="front", revision="v2", brief="initial",
                    change_request="change costume", change=change)
        def edit(action, **data):
            return self.call("edit-candidate", dict(action=action, edit="change", **data))
        plan = edit("plan", spec=spec)["file"]
        retained = edit("compose", plan=plan, candidate=candidate)["candidate"]
        self.assertIn("subject-likeness", edit("review", plan=plan)["blockers"])
        observe = dict(action="observe", candidate=retained, visibility="clear", description="folded edge",
                       camera="front", light="soft", scale=1, pose="neutral")
        blind = self.write("retained-blind", self.call("series", observe))
        reveal = self.call("series", dict(action="reveal", blind=blind, origin=self.origin))
        panel["questions"] = self.write("retained-questions", reveal)
        report = self.call("series", dict(action="compare", panels=[panel]))
        decision = edit("review", plan=plan, subject_review=self.write("retained", report))
        self.assertEqual(decision["blockers"], ["visual-review", "owner-whole-image-approval"])

    def test_promoted_repair_keeps_subject_without_optional_revision(self):
        self.setup_subject()
        repaired = self.write("repair.png", helpers["PNG"](8, 6, [([2, 1, 4, 5], [4, 51, 100, 255])]))
        ref = dict(asset="cat", revision="fixed")
        self.call("sources", dict(ref, status="accepted", target_use="card", image=repaired["path"],
                  inputs=[dict(role="subject-origin", path=self.origin["path"])]), 0, "register")
        gate = dict(mode="broad", asset="cat", view="front", target_use="card", brief="initial",
                    revision="v3", base=repaired, candidate=self.base,
                    change=dict(previous_brief="b0", properties=["costume"], reason="new look"))
        self.assertIn("subject-likeness", self.call("review-art", gate)["blockers"])
        style = dict(mode="trial", base=repaired, subject="cat", camera="front",
                     scope=dict(apply=dict(color=dict(region="coat", treatment="pale")), exclude=["pose"]))
        alias = dict(repaired, path="REPAIR.png")
        if not (self.root/alias["path"]).exists():
            (self.root/alias["path"]).hardlink_to(self.root/repaired["path"])
        self.assertIn("subject-likeness", self.call("review-art", dict(gate, base=alias))["blockers"])
        self.call("style", dict(style, base=alias, camera="back"), 2)
        self.call("style", style, 2)
        bound = dict(style, subject_base=ref, subject_origin=self.origin)
        self.call("style", dict(bound, camera="back"), 2)
        self.call("style", dict(bound, scope=dict(apply=dict(fang=dict(region="teeth", treatment="remove")),
                                                  exclude=["pose"])), 2)
        self.call("style", dict(bound, subject_base=dict(ref, revision="unrelated")), 2)
        spec = self.call("style", bound)["spec"]
        self.assertEqual(self.call("style", dict(bound, base=alias))["spec"]["subject_origin"], self.origin)
        self.assertEqual(spec["subject_origin"], self.origin)
        self.assertEqual([x["role"] for x in spec["images"]], ["base", "subject"])
        self.write("origin.json", {})
        self.call("style", bound, 2)

    def test_object_regression(self):
        self.setup_subject("bottle", "label")
        previous = None
        for n, state in enumerate(("occluded", "preserved", "uncertain"), 1):
            panel = self.panel(n, status=state)
            if previous:
                panel["previous"] = previous
            result = self.call("series", dict(action="compare", panels=[panel]))
            self.assertEqual(result["panels"][0]["eligible"], n == 2)
            previous = self.write(f"prior{n}", result)
        self.assertTrue(result["panels"][0]["traits"]["label"]["regression"])


if __name__ == "__main__":
    unittest.main()
