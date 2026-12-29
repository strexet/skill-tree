"""Recover exposed gaps while preserving the original and occluders."""
import runpy
from pathlib import Path
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-edit.py')))['Check'].__dict__


class Hidden(unittest.TestCase):
    setUp, pin, call, png = (base[k] for k in ('setUp', 'pin', 'call', 'png'))

    def job(self):
        red, blue, white = [255, 0, 0, 255], [0, 0, 255, 255], [255]*4
        source = self.png('start', red+blue+red+blue+red+white*5, 10)
        self.donor = dict(id='item', revision='one', image=self.png('layer', red*5, 5))
        return dict(step='reveal', intent=dict(source=source, frame='pixels', revision='one',
                    objects=[dict(id='item', size=[5, 1], anchor=[0, 0])],
                    edits=[dict(action='move', select=dict(id='item'), offset=[5, 0])]),
                    plate=self.png('plate', white*10, 10), silhouette=self.png('mask', [255]*5, 5, True),
                    allow=self.png('allow', [255]*10, 10, True),
                    foreground=self.png('front', [0, 255, 0, 255, 0]+[0]*5, 10, True))

    def test_reference(self):
        job = self.job()
        blocked = self.call(job)
        self.assertEqual(blocked['counts']['unresolved'], 2)
        self.assertNotIn('preview', blocked)
        fixed = self.call(dict(job, layer=self.donor))
        self.assertEqual(fixed['counts']['recovered'], 2)
        self.assertEqual(fixed['counts']['observed'], 3)
        self.assertTrue(self.call(dict(fixed['preview'], step='cancel'))['cancelled'])
        apply = dict(fixed['preview'], step='apply', reviewed=fixed['digest'])
        folder = self.root/self.call(apply)['candidate']
        self.assertTrue((folder/Path(fixed['maps']['recovered']['path']).name).is_file())
        self.assertEqual(self.call(dict(apply, step='rollback'))['restored'], job['intent']['source'])
        self.call(dict(job, layer=dict(self.donor, id='other')), problem='identity')
        self.call(dict(job, reference=self.donor), problem='approval')
        import hashlib
        import json
        ref = dict(job, reference=self.donor)
        approval = hashlib.sha256(json.dumps(ref, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        self.assertEqual(self.call(dict(ref, approval=approval))['counts']['recovered'], 2)
        other = dict(self.donor, image=self.png('wrong', [255]*20, 5))
        self.call(dict(job, layer=other), problem='texture')
        front = self.png('front2', [0, 255, 0, 255, 0, 0, 255, 0, 0, 0], 10, True)
        partial = self.call(dict(job, layer=self.donor, foreground=front))
        self.assertEqual(partial['counts']['recovered'], 1)
        self.call(dict(job, layer=self.donor, lock=self.png('lock', [0]*6+[255]+[0]*3, 10, True)), problem='locked')

    def test_inference(self):
        job = self.job()
        proposal = dict(job, inference=self.donor)
        request = self.call(proposal)
        self.assertNotIn('preview', request)
        approved = dict(proposal, consent=request['permission'])
        inferred = self.call(approved)
        self.assertEqual(inferred['counts']['inferred'], 2)
        self.assertIn('inferred', inferred['preview']['uncertain'])
        self.call(dict(approved, consent='old'), problem='consent')
        self.call(dict(approved, allow=self.png('other', [255]*9+[0], 10, True)), problem='consent')


if __name__ == '__main__':
    unittest.main()
