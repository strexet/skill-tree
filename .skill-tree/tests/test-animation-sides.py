"""Cross-phase controls through the ArtWorkshop stage entry point."""
from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name("test-3d-stages.py")))
checks = fixture["stages"].stage_checks


class PhaseChecks(unittest.TestCase):
    def setUp(self):
        self.art = fixture["ArtStages"]()
        self.art.setUp()
        self.addCleanup(self.art.doCleanups)
        self.states = {f"{phase}-{view}": phase for phase in ("step", "cross", "turn")
                       for view in ("front", "side")}
        self.limbs = {side: {"side": side, "chain": side + "-leg", "anchor": side + "-hip"}
                      for side in ("left", "right")}
        self.phases = [{"state": state, "contacts": {"left": left, "right": not left}}
                       for state, left in (("step", True), ("cross", False), ("turn", True))]
        self.plan = {"limbs": self.limbs, "phases": self.phases}
        self.art.plan = {stage: {"inputs": {}, "shots": list(self.states), "allowed": ["asset"], "protected": []}
                         for stage in ("references", "clay")}
        self.art.plan["references"]["requirements"] = {"shot-states": self.states, "motion-phases": self.plan}
        self.art.call("init", asset="fox", target="target", goal="clay", fixture=True, stages=self.art.plan)
        self.views = {}
        for phase in self.phases:
            for view in ("front", "side"):
                state = phase["state"]
                self.views[state + "-" + view] = {
                    "state": state, "expression": "calm",
                    "screen-order": ["right", "left"] if state != "step" else ["left", "right"],
                    "anchors": {limb: {**binding, "contact": phase["contacts"][limb],
                                       "visible": view == "side" or state != "cross"}
                                for limb, binding in self.limbs.items()}}

    def submit(self):
        return self.art.submit(self.art.begin("references"), {"views": self.views})

    def test_synchronized_swap_both_views(self):
        for view in ("front", "side"):
            for limb, opposite in (("left", "right"), ("right", "left")):
                self.views["cross-" + view]["anchors"][limb]["side"] = opposite
        attempt = self.submit()
        self.assertEqual(attempt["status"], "repair")
        self.assertEqual(attempt["rule-results"]["consistent-views"]["result"], "fail")
        for view in ("front", "side"):
            self.assertIn("technical-motion-identity/left/cross/cross-" + view, attempt["failures"])

    def test_persistent_swap_through_wrap(self):
        for row in self.views.values():
            if row["state"] != "cross":
                row["anchors"]["left"]["chain"] = "right-leg"
        self.assertEqual(self.submit()["status"], "repair")

    def test_missing_complement_and_wrong_contact(self):
        anchors = self.views["cross-side"]["anchors"]
        anchors["left"]["visible"] = False
        anchors["right"]["contact"] = False
        errors = self.submit()["failures"]
        self.assertTrue(any("missing-view/left/cross" in item for item in errors))
        self.assertIn("technical-motion-identity/right/cross/cross-side", errors)

    def test_cross_turn_and_clay_attachment(self):
        attempt = self.submit()
        self.assertEqual(attempt["status"], "review")
        self.art.review(attempt)
        self.art.approve(attempt)
        clay = self.art.begin("clay")
        self.views["turn-side"]["anchors"]["right"]["anchor"] = "left-hip"
        result = self.art.submit(clay, {**self.art.clay(clay), "views": self.views})
        self.assertIn("technical-motion-identity/right/turn/turn-side", result["failures"])

    def test_schedule_and_static(self):
        self.phases.pop()
        self.assertFalse(checks.phase_plan_valid(self.plan, self.states))
        views = self.art.references()
        states = dict.fromkeys(self.states, "neutral")
        self.assertTrue(checks.consistent_views(self.states, states, views))
        views["views"]["turn-side"]["anchors"]["paw"]["side"] = "right"
        self.assertFalse(checks.consistent_views(self.states, states, views))


if __name__ == "__main__":
    unittest.main()
