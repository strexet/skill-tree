"""Control the thresholds and isolation without launching a long benchmark in CI."""
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0,str(MONITOR))
from impact import ARMS, aggregate, attempts, compare, difference, io, median, p95, summarize, window


def blocks(manual=100, batch=100, b=100):
    return [dict(off_a=[100]*5, manual=[manual]*5, batch=[batch]*5, off_b=[b]*5) for _ in range(8)]


class ImpactTests(unittest.TestCase):
    def test_motion_requires_visibility_or_loading_and_respects_accessibility(self):
        css = (MONITOR/'desktop.css').read_text()
        self.assertTrue(re.search(r'#refresh svg[^{}]*\{animation:spin [^}]*infinite',css))
        styles = re.findall(r'([^{}]*\.spin)\s*\{([^}]+)\}',css)
        motion = [selector.strip() for selector,body in styles if 'animation:' in body]
        self.assertEqual(motion, ['.spin.onScreen,.lane.onScreen .spin,.reading .spin'])
        self.assertIn('animation:turn 1.2s linear infinite',css)
        self.assertIn('new IntersectionObserver', (MONITOR/'desktop.js').read_text())
        self.assertIn('prefers-reduced-motion:reduce',css)
        self.assertIn('animation-play-state:paused',css)

    def test_block_controls_and_tails(self):
        data = blocks(101,108)
        self.assertEqual(compare(data,median,2)['manual'][-1],'pass')
        self.assertEqual(compare(data,p95,5)['batch'][-1],'fail')
        self.assertEqual(compare(blocks(b=103),median,2)['manual'][-1],'inconclusive')
        self.assertEqual(compare(data[:4],median,2)['manual'][-1],'inconclusive')
        for b in data[:2]:
            b['manual'][-1] = 135
        self.assertEqual(compare(data,median,2)['manual'][-1],'pass')
        self.assertEqual(compare(data,p95,5)['manual'][-1],'inconclusive')
        self.assertEqual(compare(blocks(batch=101),p95,.5,True)['batch'][-1],'fail')

    def test_reader_pairing_and_retry_controls(self):
        self.assertEqual(difference([(x,x+5) for x in range(8)]),[[5,5,5],[5,5,5]])
        self.assertIsNone(difference([(None,2)]))
        counts = dict(off_a=1,off_b=1,batch=1,manual=2)
        self.assertEqual(attempts(counts),dict(manual='fail',batch='pass'))
        self.assertEqual(attempts(dict(counts,off_b=2))['manual'],'inconclusive')

    def test_all_renderers_and_missing_processes(self):
        def sample(t,ids):
            reader = dict(time=t,cpu=.001*t,peak=25,io=None,index=1,payload=16)
            return dict(reader=reader,requests=1,processes=[
                dict(id=i,type='renderer',cpu=.002*t,io=None) for i in ids])
        span = dict(before=sample(1,[1,2]),after=sample(2,[1,2]))
        result = window(span)
        self.assertAlmostEqual(result['combined'],.5)
        self.assertIsNone(result['reader_io'])
        span['after'] = sample(2,[2,3])
        self.assertIsNone(window(span)['combined'])
        self.assertIsNone(io(dict(read=2,write=0),dict(read=1,write=0)))

    def test_no_partial_or_mismatched_results(self):
        with self.assertRaisesRegex(ValueError,'Missing workload'):
            aggregate([])
        data = {arm:dict(outcome=dict(profile=arm)) for arm in ARMS}
        with self.assertRaisesRegex(ValueError,'Outcome'):
            summarize([data],'outcome')
        data = {arm:dict(writers=[dict(read=1,write=2,samples=[dict(digest=arm)])]) for arm in ARMS}
        with self.assertRaisesRegex(ValueError,'payload'):
            summarize([data],'normal')

    def test_native_disabled_control(self):
        child = subprocess.run([sys.executable,'-B',str(MONITOR/'measure-impact.py'),'normal','1','off_a'],
                               input='write\ndrain\nclose\n',text=True,capture_output=True,timeout=60,check=True)
        setup, ready, result, closed = map(json.loads,child.stdout.splitlines())
        self.assertIsNone(setup['url'])
        self.assertTrue(ready)
        self.assertIsNone(closed)
        writer, = result['writers']
        self.assertEqual(result['last'],'000-004')
        self.assertEqual(len(writer['samples']),5)
        self.assertEqual(sum(s['retries'] for s in writer['samples']),0)
        self.assertGreater(writer['write'],0)


if __name__ == '__main__':
    unittest.main()
