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

    def test_reopened_groups(self):
        a, b = instance("A", "trunk", 0), instance("B", "trunk", 10)
        group = dict(instance("trees", "canopy", 0), tiers=1, perTier=12, vertices=24, trunks=["B", "A"],
                     groups=[dict(bounds=a["bounds"], apexXZ=[.5, .5]),
                             dict(bounds=b["bounds"], apexXZ=[10.5, .5])])
        group["bounds"][3] = 11
        plan = [a, b, group]
        for item in plan:
            item.update(reason="Shelter", support=True, proxy=item["bounds"])
        self.assertIn("anchor", checks["vegetation_issue"](plan))
        group["trunks"].reverse()
        self.assertIsNone(checks["vegetation_issue"](plan))
        edited = deepcopy(plan)
        edited[-1]["groups"][0]["bounds"] = [0, 0, 0, 2, 2, 1]
        self.assertIn("bounds", checks["location_issue"](plan, edited))
        self.assertIn("role", checks["location_issue"](plan + [instance("rock", "Rock ", 0)]))

    def test_overlapping_crowns(self):
        a, b = instance("A", "trunk", 0), instance("B", "trunk", .6)
        canopy = dict(instance("stand", "canopy", 0), tiers=2, perTier=21, vertices=84,
                      trunks=["A", "B"], bounds=[-1, 1, -1, 3, 5, 2],
                      groups=[dict(bounds=[-1, 1, -1, 2, 4, 2], apexXZ=[.500002, .5]),
                              dict(bounds=[0, 1, -1, 3, 5, 2], apexXZ=[1.1, .5])])
        rows = [a, b, canopy]
        for item in rows:
            item.update(reason="Shelter", support=True, proxy=item["bounds"])
        self.assertIsNone(checks["vegetation_issue"](rows))
        swapped = deepcopy(rows)
        swapped[-1]["trunks"].reverse()
        self.assertEqual(checks["vegetation_issue"](swapped), "check canopy anchor B")
        ambiguous = deepcopy(rows)
        ambiguous[1]["bounds"] = ambiguous[1]["proxy"] = a["bounds"]
        ambiguous[-1]["groups"][1]["apexXZ"] = [.5, .5]
        self.assertIn("anchor", checks["vegetation_issue"](ambiguous))
        changed = deepcopy(rows)
        changed[-1]["groups"][0]["apexXZ"] = [.501, .5]
        self.assertIn("anchor", checks["location_issue"](rows, changed))
        for bad in (None, [.5], [True, .5], [.5, float("nan")]):
            canopy["groups"][0]["apexXZ"] = bad
            self.assertIn("anchor", checks["vegetation_issue"](rows))

    def test_layout(self):
        check = checks.get("vegetation_issue")
        self.assertTrue(callable(check))
        rock = instance("trail", "rock", 1)
        tree = instance("tree", "trunk", 3)
        crown = dict(instance("leaves", "canopy", 3), tiers=1, perTier=12, vertices=12,
                     trunks=["tree"], groups=[dict(bounds=[3, 0, 0, 4, 2, 1], apexXZ=[3.5, .5])])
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
