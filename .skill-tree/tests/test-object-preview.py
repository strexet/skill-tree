from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def draft(self, scene=False):
        items = self.spec['objects']
        if scene:
            items = [dict(o, anchor=o['anchor']+[0], size=o['size']+[2]) for o in items]
        intent = dict(self.spec, objects=items, edits=[dict(action='move', select={'id': 'a'},
                                                          offset=[4, 0, 0] if scene else [4, 0])],
                      frame='world' if scene else 'pixels')
        return dict(step='preview', intent=intent, order=['a', 'b'], uncertain=['behind a'],
                    links=[self.pin('mask', b'alpha')], outputs=[self.pin('new', b'candidate'),
                                                               self.pin('meta', b'data')])

    def test_roundtrip(self):
        for scene in (False, True):
            req = self.draft(scene)
            preview = self.call(req, scene)
            self.assertEqual(preview, self.call(req, scene))
            self.assertFalse(preview['promoted'])
            self.assertEqual(preview['bounds'][0]['target'][0], 14)
            apply = dict(req, step='apply', reviewed=preview['digest'])
            self.call(dict(apply, reviewed='region'), scene, 'review')
            self.call(dict(apply, step='cancel'), scene)
            folder = self.root / self.call(apply, scene)['candidate']
            self.assertEqual((folder/'new').read_bytes(), b'candidate')
            self.assertTrue((folder/'meta').is_file())
            self.call(apply, scene, 'exists')
            (folder/'new').write_bytes(b'other')
            undo = dict(apply, step='rollback')
            self.call(undo, scene, 'changed')
            (folder/'new').write_bytes(b'candidate')
            self.call(undo, scene)
            self.call(undo, scene)
            self.assertFalse(folder.exists())
            self.assertEqual((self.root/'original').read_bytes(), b'scene')

    def test_stale(self):
        req = self.draft()
        apply = dict(req, step='apply', reviewed=self.call(req)['digest'])
        edit = req['intent']['edits'][0]
        for k, v in [('offset', [5, 0]), ('effects', ['contact'])]:
            self.call(dict(apply, intent=dict(req['intent'], edits=[dict(edit, **{k: v})])), problem='review')
        self.pin('mask', b'edited')
        self.call(apply, problem='changed')

    def test_interrupt(self):
        from unittest.mock import patch
        op = runpy.run_path(str(Path(__file__).parents[1]/'common/scripts/object-editing.py'))['operate']
        req = self.draft()
        apply = dict(req, step='apply', reviewed=self.call(req)['digest'])
        original = Path.write_bytes

        def fail(path, data):
            if path.name == 'meta':
                raise OSError('interrupt')
            return original(path, data)

        with patch.object(Path, 'write_bytes', fail), self.assertRaisesRegex(OSError, 'interrupt'):
            op(self.root.resolve(), apply)
        self.assertFalse(any(p.name.startswith('revision-') for p in self.root.iterdir()))
        self.assertEqual((self.root/'original').read_bytes(), b'scene')


if __name__ == '__main__':
    unittest.main()
