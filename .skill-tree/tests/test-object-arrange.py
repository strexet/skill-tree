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

    def draft(self, cycle='abc'):
        colors = {'a': [255, 0, 0, 255], 'b': [0, 255, 0, 255], 'c': [0, 0, 255, 255]}
        self.colors = colors
        layers, items = [], []
        for i, (name, c) in enumerate(colors.items()):
            layers.append(dict(id=name, at=[2*i, 0], anchor=[0, 0], image=self.png(name, c*2, 2)))
            items.append(dict(id=name, anchor=[2*i, 0], size=[2, 1]))
        frame = self.png('frame', sum([v*2 for v in colors.values()], []), 6)
        edits = [{'select': {'id': k}, 'action': 'rearrange', 'with': v} for k, v in zip(cycle, cycle[1:]+cycle[0])]
        return dict(step='edit', intent=dict(source=frame, revision='scene', objects=items, edits=edits, frame='pixels'),
                    order=list(colors), donors=layers, plate=self.png('plate', [255]*24, 6),
                    allow=self.png('allow', [255]*6, 6, True))

    def test_batch(self):
        for cycle, expected in [('ab', 'bac'), ('abc', 'cab')]:
            req = self.draft(cycle)
            result = self.call(req)
            frame = self.png('expected', sum([self.colors[k]*2 for k in expected], []), 6)
            self.assertEqual(result['output']['sha256'], frame['sha256'])
            req['intent']['edits'].reverse()
            self.assertEqual(self.call(req)['output'], result['output'])
            apply = dict(result['preview'], step='apply', reviewed=result['digest'])
            folder = self.root/self.call(apply)['candidate']
            self.assertTrue(folder.exists())
            self.call(dict(apply, step='rollback'))
            self.assertFalse(folder.exists())
            self.assertEqual(self.call(req)['output'], result['output'])

    def test_controls(self):
        req = self.draft()
        self.call(dict(req, order=[]), problem='order')
        self.call(dict(req, shared=['shadow']), problem='shared')
        self.call(dict(req, lock=req['allow']), problem='scope')
        req['foreground'] = self.png('front', [255]+[0]*5, 6, True)
        result = self.call(req)
        pixels = sum([self.colors[k] for k in 'acaabb'], [])
        self.assertEqual(result['output']['sha256'], self.png('expected', pixels, 6)['sha256'])
        req['foreground'] = self.png('front', [255, 255]+[0]*4, 6, True)
        self.call(req, problem='occluded')
        self.assertFalse(any(p.name.startswith('revision-') for p in self.root.iterdir()))


if __name__ == '__main__':
    unittest.main()
