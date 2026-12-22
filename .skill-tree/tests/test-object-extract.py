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

    def test_isolate(self):
        image = self.png('render', [130, 56, 240, 255]*5, 5)
        truth = self.png('truth', [255, 0, 255, 0, 0], 5, True)
        draft = dict(step='extract', source=image, reference=truth, shapes=[dict(rectangle=[0, 0, 2, 1])])
        loose = self.call(draft)
        self.assertEqual((loose['missed'], loose['excess']), (1, 1))
        corrected = dict(draft, add=[dict(rectangle=[2, 0, 1, 1])], erase=[dict(rectangle=[1, 0, 1, 1])])
        result = self.call(dict(corrected, exact=True))
        self.assertTrue(result['exact'])
        self.assertEqual(result['core'], 2)
        self.assertNotEqual(result['dark'], result['light'])
        self.assertEqual(result['mask']['sha256'], truth['sha256'])
        blocked = dict(corrected, foreground=truth)
        self.call(dict(blocked, exact=True), problem='another view')
        self.assertEqual(self.call(blocked)['hidden'], 2)

    def test_mixed(self):
        image = self.png('flat', [99, 31, 18, 255]*3, 3)
        mask = self.png('alpha', [255, 128, 0], 3, True)
        req = dict(step='extract', source=image, mask=mask)
        self.assertEqual(self.call(req)['inferred'], 1)
        scope = self.png('scope', [0, 255, 0], 3, True)
        refined = dict(req, scope=scope, refinement=self.png('proposal', [0, 255, 255], 3, True))
        self.assertEqual(self.call(refined)['core'], 2)
        self.call(dict(refined, erase=[dict(rectangle=[0, 0, 1, 1])]), problem='unauthorized')
        self.call(dict(req, reference=mask, exact=True), problem='another view')
        self.call(dict(req, exact=True), problem='correction')
        self.pin('alpha', b'other')
        self.call(req, problem='changed')


if __name__ == '__main__':
    unittest.main()
