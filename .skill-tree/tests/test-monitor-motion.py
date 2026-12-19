"""Link visibility contract. Exercise browser clipping in check-motion.cjs."""
from pathlib import Path
import subprocess
import unittest

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'


class MotionTests(unittest.TestCase):
    def test_link_bounds(self):
        result = subprocess.run(['node', 'check-motion.cjs', '--unit'], cwd=MONITOR,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
