from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def png(self, name, samples, width, gray=False):
        import struct
        import zlib

        def chunk(tag, data):
            return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag+data))

        stride = width * (1 if gray else 4)
        raw = bytes(samples)
        head = struct.pack('>IIBBBBB', width, len(raw)//stride, 8, 0 if gray else 6, 0, 0, 0)
        data = b''.join(b'\0'+raw[i:i+stride] for i in range(0, len(raw), stride))
        return self.pin(name, b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR', head)+chunk(b'IDAT', zlib.compress(data))+chunk(b'IEND', b''))

    def draft(self, action):
        self.palette = {'r': [255, 0, 0, 255], 'b': [0, 0, 255, 255], '-': [255]*4, 'x': [254, 0, 0, 255]}
        self.picture = lambda name, s: self.png(name, sum([self.palette[x] for x in s], []), len(s))
        expected = dict(move='--rb-', copy='r-rb-', delete='---b-', replace='b--b-', rearrange='b--r-')[action]
        edit = dict(action=action, select={'id': 'r'})
        if action in ('move', 'copy'):
            edit['offset'] = [2, 0]
        if action in ('replace', 'rearrange'):
            edit['with'] = 'b'
        edits = [edit]
        if action == 'rearrange':
            edits.append({'action': action, 'select': {'id': 'b'}, 'with': 'r'})
        items = [dict(id=k, anchor=[x, 0], size=[1, 1]) for x, k in [(0, 'r'), (3, 'b')]]
        intent = dict(source=self.picture('base', 'r--b-'), objects=items, edits=edits, revision='v', frame='pixels')
        return dict(step='verify', intent=intent, output=self.picture('output', expected),
                    expected=self.picture('reference', expected), order=['r', 'b'], actual_order=['r', 'b'],
                    allow=self.png('union', [255, 0, 255, 255, 0], 5, True),
                    donors={k: dict(image=self.picture(k, k), anchor=[0, 0]) for k in ('r', 'b')})

    def test_exact(self):
        for action in ('move', 'copy', 'delete', 'replace', 'rearrange'):
            req = self.draft(action)
            result = self.call(req)
            self.assertTrue(result['exact'], result)
            self.assertFalse(result['accepted'])

    def test_controls(self):
        req = self.draft('move')
        for samples, issue in [('--rbr', 'protected'), ('--xb-', 'identity'), ('---b-', 'missing'),
                               ('r-rb-', 'duplicate'), ('--rb', 'dimensions')]:
            report = self.call(dict(req, output=self.picture('bad', samples)))
            self.assertFalse(report['exact'])
            self.assertIn(issue, report['issues'])
            self.assertIn('r', report['objects'])
        self.assertIn('order', self.call(dict(req, actual_order=['b', 'r']))['issues'])
        req['intent']['edits'][0]['offset'] = [5, 0]
        self.assertIn('clipping', self.call(req)['issues'])

    def test_edges(self):
        req = self.draft('move')
        req['donors']['r']['image'] = self.png('edge', [255, 0, 0, 128], 1)
        self.assertFalse(self.call(req)['exact'])
        req['donors']['r']['reference_alpha'] = self.png('alpha', [128], 1, True)
        req['output'] = self.png('output', [255]*8+[255, 127, 127, 255]+self.palette['b']+[255]*4, 5)
        req['expected'] = self.png('reference', [255]*8+[255, 127, 127, 255]+self.palette['b']+[255]*4, 5)
        result = self.call(req)
        self.assertEqual(result['objects']['r']['mixed'], 1)
        self.assertTrue(result['exact'])
        req['donors']['r']['reference_alpha'] = self.png('alpha', [127], 1, True)
        self.assertIn('alpha', self.call(req)['issues'])

    def test_approval(self):
        import json
        req = self.draft('move')
        digest = req['output']['sha256']
        visual = dict.fromkeys(('seams', 'contacts', 'neighbors', 'prior_fixes', 'full_frame', 'display_size'), 'pass')
        visual['image_sha256'] = digest
        req['visual'] = self.pin('review', json.dumps(visual).encode())
        for scope, accepted in [({'region': 'lock'}, False), ('whole-image', True)]:
            decision = dict(kind='owner-approval', image_sha256=digest, revision='v', scope=scope)
            req['approval'] = self.pin('decision', json.dumps(decision).encode())
            self.assertEqual(self.call(req)['accepted'], accepted)


if __name__ == '__main__':
    unittest.main()
