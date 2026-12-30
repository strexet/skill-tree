"""Complete saved world inventory across arbitrary hierarchy and shared meshes."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

checks = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'common/scripts/3d-stage-checks.py'))


def instance(key, role, x):
    return dict(id=key, role=role, mesh=role, bounds=[x, 0, 0, x+1, 2, 1])


class Inventory(unittest.TestCase):
    def test_inventory(self):
        check = checks.get("location_issue")
        self.assertTrue(callable(check))
        plan = [instance("main", "rock", 1), instance("trail", "rock", 2),
                instance("light", "lamp", 4), instance("tree", "trunk", 6),
                dict(instance("leaves", "canopy", 6), tiers=2, perTier=21, vertices=42, trunks=["tree"])]
        saved = deepcopy(plan[::-1])
        saved[-2]["parent"] = "moved"
        probes = {"light": {"main": True, "trail": True}}
        self.assertIsNone(check(plan, saved, probes))
        self.assertIn("duplicate", check(plan+[plan[0]]))
        self.assertIn("missing", check(plan, saved[:-1], probes))
        self.assertIn("lamp", check(plan, saved, {"light": {"main": True}}))
        self.assertIn("lamp", check(plan, saved, {"light": {"main": True, "trail": False}}))
        saved[-2]["bounds"][0] += .2
        self.assertIn("bounds", check(plan, saved, probes))
        for change in (dict(vertices=41), dict(tiers=3), dict(trunks=["main"]),
                       dict(trunks=["tree", "tree"], vertices=84)):
            self.assertIn("tree", check(plan[:-1]+[plan[-1] | change]))
        self.assertIsNone(check(plan[:-1]+[plan[-1] | dict(tiers=3, perTier=12, vertices=36)]))


if __name__ == "__main__":
    unittest.main()
