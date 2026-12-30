"""Conservative full-volume tests independent of navigation success."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-unity-location-inventory.py")))
checks, instance = base["checks"], base["instance"]


class Vegetation(unittest.TestCase):
    def test_overlap(self):
        overlap = checks.get("vegetation_overlap")
        self.assertTrue(callable(overlap))
        axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        for x, expected in ((.8, True), (1, True), (1.001, False)):
            self.assertEqual(overlap([x, 0, 0, 2, 1, 1], [0, 0, 0], axes), expected)
        self.assertFalse(overlap([1, 1, 0, 2, 2, 1], [0, 0, 0], [[1, -1, 0], [.2, .2, 0], [0, 0, 1]]))

    def test_layout(self):
        check = checks.get("vegetation_issue")
        self.assertTrue(callable(check))
        rock = instance("trail", "rock", 1)
        tree = instance("tree", "trunk", 3)
        crown = dict(instance("leaves", "canopy", 3), tiers=1, perTier=12, vertices=12,
                     trunks=["tree"], groups=[dict(bounds=[3, 0, 0, 4, 2, 1])])
        for row in (tree, crown):
            row.update(reason="Frame the approach", proxy=row["bounds"][:], support=True)
        plan = [tree, crown, rock, instance("terrain", "ground", 3)]
        self.assertIsNone(check(plan))
        for index in (0, 1):
            changed = deepcopy(plan)
            changed[index]["bounds"][0] = changed[index]["proxy"][0] = 1.99
            if index:
                changed[index]["groups"][0]["bounds"][0] = 1.99
            self.assertIn("trail", check(changed))
        self.assertIsNone(check(plan))
        tree["support"] = False
        self.assertIn("support", check(plan))


if __name__ == "__main__":
    unittest.main()
