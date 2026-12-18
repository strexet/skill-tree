"""Production work map contract. Browser geometry is checked by check-graph.cjs."""
from hashlib import sha256
import re
import subprocess
from pathlib import Path
import unittest

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'


class WorkMapTests(unittest.TestCase):
    def test_map_control(self):
        self.assertTrue('Карта работы' in (MONITOR/'desktop.html').read_text())

    def test_reference_and_motion(self):
        spec = (MONITOR.parent / 'examples/monitor/index.html').read_bytes()
        self.assertEqual(sha256(spec).hexdigest(),
                         'ad6b03f56484096280ade3533188a8d766b0304ab52898979b3e0ca206c5bb8a')
        css = (MONITOR/'desktop.css').read_text()
        for key in ('travel', 'turn', 'work', 'rest'):
            animation = re.search(r'animation:' + key + r' [^;}]+', spec.decode()).group()
            self.assertIn(animation, css)
            pattern = r'@keyframes ' + key + r'\s*\{[^}]+\}\s*\}'
            self.assertEqual(re.sub(r'\s+', '', re.search(pattern, spec.decode()).group()),
                             re.sub(r'\s+', '', re.search(pattern, css).group()))

    def test_statuses_relationships_and_actions(self):
        subprocess.run(['node', 'check-graph.cjs', '--unit'], cwd=MONITOR, check=True, timeout=15)

    def test_geometry_runs_only_in_the_viewer(self):
        code = (MONITOR/'desktop.js').read_text()
        graph = code[code.index('function avatar('):code.index('function groups(')]
        self.assertIn('new ResizeObserver', graph)
        self.assertIn('new IntersectionObserver', graph)
        for command in ('setInterval(', 'setTimeout(', 'requestAnimationFrame(', 'fetch(', 'post('):
            self.assertNotIn(command, graph)


if __name__ == '__main__':
    unittest.main()
