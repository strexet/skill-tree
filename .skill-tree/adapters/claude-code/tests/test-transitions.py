import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Replay(Case):
    command = 'transitions'

    def sample(self):
        scope = dict(project='game',queue='q',run='r',task='one',source='s',revision=2,frame='hash',
                     attempt='first', orchestration='o')
        frontier = dict(action='accept-decision', orchestration_id='o',
                        expected_orchestration_revision=2,expected_orchestration_hash='hash',
                        phase='plan-review',attempt_id='first')
        return dict(scope=scope,live=scope,frontier=frontier,admitted=True,approved=True,
                    locked=False,verified=True,settled=True,owner_stop=False,claims=['one'],
                    events=[],fault='none')

    def test_delivery(self):
        for fault in ('none','before','after-write','after-ack'):
            a = self.call(dict(self.sample(),fault=fault))
            self.assertEqual(a.get('action'),'drive')
            self.assertTrue(a['equal'])
            self.assertEqual(len(a['events']),1)
            self.assertEqual(a['dispatches'],0)
            b = self.call(dict(self.sample(),events=a['events']))
            self.assertEqual(b['action'],'read')
            self.assertEqual(b['events'],a['events'])

    def test_stop(self):
        d = self.sample()
        for change in (dict(approved=False),dict(verified=False),dict(locked=True),
                       dict(settled=False),dict(owner_stop=True),dict(admitted=False),
                       dict(live=dict(d['live'],queue='other')),dict(fault='competing-writer'),
                       dict(fault='revision-change')):
            self.assertEqual(self.call(dict(d,**change))['action'],'stop')
        for action in ('owner-question','delegate','wait-actor','phase','publication'):
            out = self.call(dict(d, frontier=dict(d['frontier'],action=action)))
            self.assertNotEqual(out['action'],'drive')
            self.assertEqual(out['events'],[])

if __name__ == '__main__':
    unittest.main()
