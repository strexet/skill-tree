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


if __name__ == "__main__":
    unittest.main()
