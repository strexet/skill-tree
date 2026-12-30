"""Equipment acceptance on the same ticks as the rendered character."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

checks = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'common/scripts/3d-stage-checks.py'))


class Equipment(unittest.TestCase):
    def test_motion_layers(self):
        check = checks.get("attachment_failure")
        self.assertTrue(callable(check))
        roles = "left right front rear close oblique".split()
        parts = {kind: dict(kind=kind, mm=1, degrees=angle, slide=2, depth=1, pixels=2)
                 for kind, angle in zip(("rigid", "articulated", "deforming"), (1, 25, 45))}
        rows = [dict(tick=i, attachments={
            k: dict(mm=0, degrees=p["degrees"]/2, slide=0, depth=0, lod="A",
                    views={r: dict(projected=[i*4, 10], visible=[i*4, 10]) for r in roles})
            for k, p in parts.items()}) for i in range(3)]
        rows[1]["attachments"]["deforming"]["views"]["left"] = None
        self.assertIsNone(check(parts, rows))
        outside = deepcopy(rows)
        outside[1]["attachments"]["rigid"]["views"]["left"] = dict(projected=[-1, -1], visible=[-1, -1])
        self.assertIn("rigid/1/coverage/left", check(parts, outside))
        for field, value, reason in (("mm", 2, "rig"), ("degrees", 2, "rig"), ("slide", 4, "sliding"),
                                     ("depth", 3, "penetration"), ("lod", "B", "detail"),
                                     ("mm", float("nan"), "measurement")):
            sample = deepcopy(rows)
            sample[1]["attachments"]["rigid"][field] = value
            self.assertIn("rigid/1/"+reason, check(parts, sample))
        sample = deepcopy(rows)
        sample[1]["attachments"]["rigid"]["views"]["close"]["visible"][0] = 0
        self.assertIn("rigid/1/capture/close", check(parts, sample))
        for row in rows:
            row["attachments"]["rigid"]["views"]["front"] = None
        self.assertIn("coverage/front", check(parts, rows))


if __name__ == "__main__":
    unittest.main()
