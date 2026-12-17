"""Verify expansion through the public edit lifecycle."""

from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name("test-2d-edit-candidate.py")))
PNG = fixture["PNG"]


class OutpaintTests(unittest.TestCase):
    setUp = fixture["EditTests"].setUp
    write = fixture["EditTests"].write
    call = fixture["EditTests"].call
    edit = fixture["EditTests"].edit
    rgba = fixture["EditTests"].rgba
    approvals = fixture["EditTests"].approvals

    def plan(self, **sides):
        return self.edit("plan", spec=self.spec | {"mode": "outpaint", "sides": sides})

    def test_asymmetric_edges_preserve_native_rectangle_and_gate_seams(self):
        plan = self.plan(left=2, top=1, right=1)
        geometry = plan["plan"]["protection"]
        self.assertEqual(geometry["canvas"], [8, 5])
        self.assertEqual(geometry["base_offset"], [2, 1])
        fill = self.write("fill.png", PNG(8, 5, [([0, 0, 8, 5], [7, 42, 33, 99])]))
        result = self.edit("compose", plan=plan["file"], candidate=fill)
        base = self.rgba("base.png")
        pixels = self.rgba(result["candidate"]["path"])
        for y in range(5):
            for x in range(8):
                i = 4 * (8*y + x)
                j = 4 * (5*(y-1) + x-2)
                expected = base[j:j+4] if y and 2 <= x < 7 else bytes([7, 42, 33, 99])
                self.assertEqual(pixels[i:i+4], expected)
        preview = self.edit("review", plan=plan["file"])
        failed = self.edit("review", plan=plan["file"], **self.approvals(preview, seam="fail"))
        self.assertEqual(failed["next_base"], self.base)
        passed = self.edit("review", plan=plan["file"], **self.approvals(preview))
        self.assertTrue(passed["registered"]["reproducible"])

    def test_single_edge_and_invalid_geometry(self):
        for sides in ({}, {"top": 0}, {"left": -1}, {"top": True}, {"side": 3}, {"right": 1.5}):
            self.edit("plan", status=2, spec=self.spec | {"mode": "outpaint", "sides": sides})
        plan = self.plan(bottom=2)
        self.edit("compose", status=2, plan=plan["file"], candidate=self.base)
        fill = self.write("fill.png", PNG(5, 6))
        result = self.edit("compose", plan=plan["file"], candidate=fill)
        self.assertEqual(result["protection"]["protected_pixels"], 20)
        verify = plan["plan"]["protection"] | {"action": "verify", "base": self.base, "export": fill}
        self.call(("--pixels",), verify | {"base_offset": [0, 1]}, 2)
        changed = self.write("modified.png", PNG(5, 6, [([0, 0, 1, 1], [18, 51, 110, 254])]))
        self.assertEqual(self.call(("--pixels",), verify | {"export": changed}, 2)["mismatched_pixels"], 1)
        self.assertTrue(self.call(("--sources", "reopen"), self.base_revision)["reproducible"])


if __name__ == "__main__":
    unittest.main()
