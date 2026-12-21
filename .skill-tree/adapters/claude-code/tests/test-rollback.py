import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import hashlib
import json


def pin(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def packet():
    original = dict(project='one', checkout='copy', queue='pending', owner='approved', worker='alpha',
                    grants=['read'], deadline=500, policy='ordinary', profile={'mode':'baseline'},
                    evidence='locked', routes=['shell','model'], obligations=['checks','review'],
                    effects=[dict(id='first', task='A', attempt='1', route='shell', proof='p1'),
                             dict(id='second', task='B', attempt='2', route='model', proof='p2')])
    return dict(original=original, pinned=pin(original), live=original, fault='opt-out', route='shell',
                receipts=[dict(id='first', attempt='1', proof='p1', settled=True)])


class Recovery(Case):
    command = 'rollback'

    def test_isolate(self):
        r = packet()
        out = self.call(r)
        self.assertEqual(out.get('action'), 'revalidate')
        self.assertEqual(out['profile'], r['original']['profile'])
        self.assertEqual(out['retained'], r['original'])
        self.assertEqual(out['revalidate'], ['first'])
        self.assertEqual(out['disabled'], ['shell'])
        self.assertFalse(out['dispatch'])

    def test_unsettled(self):
        for change in ([], [dict(packet()['receipts'][0], settled=False)],
                       [dict(packet()['receipts'][0], proof='bad')], packet()['receipts'] * 2):
            out = self.call(dict(packet(), receipts=change, fault='lost-ack'))
            self.assertEqual(out['action'], 'reconcile-original')
            self.assertIsNone(out['profile'])
            self.assertFalse(out['retry'])

    def test_binding(self):
        for key in packet()['original']:
            r = packet()
            r['live'] = dict(r['original'], **{key: 'changed'})
            self.assertEqual(self.call(r)['action'], 'isolate')
        r = packet()
        r['original']['worker'] = 'other'
        self.assertEqual(self.call(r)['action'], 'isolate')
        self.call(dict(packet(),route='unknown'), error=True)

    def test_faults(self):
        for fault in ('overspend','authority','critical','missing-test','wrong-project',
                      'stale-proof','lost-ack','restart'):
            out = self.call(dict(packet(), fault=fault))
            self.assertFalse(out['dispatch'] or out['retry'])
            self.assertEqual(out['disabled'], ['shell'])
            self.assertTrue(out['baseline_checks_required'])


if __name__ == '__main__':
    unittest.main()
