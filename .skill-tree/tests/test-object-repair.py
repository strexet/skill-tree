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

    def draft(self):
        def image(name, levels):
            return self.png(name, [v for level in levels for v in (level, level, level, 255)], 5)
        self.expected = image('expected', [100, 100, 50, 100, 100])
        return dict(step='repair', source=image('frame', [0, 25, 100, 100, 100]),
                    plate=image('plate', [100]*5), old=self.png('old', [255, 255, 0, 0, 0], 5, True),
                    effect=image('effect', [0]*5), new=self.png('new', [0, 0, 128, 0, 0], 5, True),
                    allow=self.png('allow', [255]*3+[0, 0], 5, True), reference=self.expected,
                    probes={'contact': [1], 'reflection': [2], 'seam': [0, 2]})

    def test_patch(self):
        req = self.draft()
        result = self.call(req)
        self.assertEqual(result['output']['sha256'], self.expected['sha256'])
        self.assertEqual(result['outside'], 0)
        self.assertFalse(result['promoted'])
        self.call(dict(req, shared=['lamp']), problem='shared')
        alternate = dict(req, shared=['lamp'], reviewed=['lamp'])
        alternate['reconstruction'] = alternate.pop('plate')
        self.assertEqual(self.call(alternate)['method'], 'reconstruction')
        for key in ('old', 'new'):
            self.call(dict(req, **{key: self.png('spill', [0]*4+[1], 5, True)}), problem='expand')
        for key in ('lock', 'foreground'):
            self.call(dict(req, **{key: req['old']}), problem='protected')

    def test_flags(self):
        req = self.draft()
        self.call(dict(req, conflicts=['perspective']), problem='perspective')
        self.call(dict(req, old=self.png('partial', [255, 0, 0, 0, 0], 5, True)), problem='contact')
        self.call(dict(req, new=self.png('black', [0, 0, 255, 0, 0], 5, True)), problem='reflection')
        self.call(dict(req, old=self.png('abrupt', [0, 255, 0, 0, 0], 5, True)), problem='seam')


if __name__ == '__main__':
    unittest.main()
