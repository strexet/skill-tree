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

    def test_measure(self):
        src = self.png('base', [80, 16, 0, 255]+[255]*8, 3)
        output = self.png('after', [80, 16, 0, 255]*2+[255]*4, 3)
        args = dict(step='benchmark', source=src, output=output, action='copy', attempts=1,
                    method='layers', allow=self.png('allow', [0, 255, 0], 3, True),
                    core=self.png('core', [255, 0, 0], 3, True), offset=[1, 0], restored=src)
        self.assertEqual(self.call(args)['issues'], [])
        for action in ['move', 'copy', 'delete', 'replace', 'rearrange']:
            bad = self.png('bad', [80, 16, 0, 255]*2+[254]*4, 3)
            report = self.call(dict(args, action=action, output=bad))
            self.assertIn('collateral', report['issues'])
        failure = self.call(dict(args, restored=output, offset=[3, 0], hidden=True, inferred=True))
        for issue in ['clipping', 'hidden', 'recovery', 'estimated']:
            self.assertIn(issue, failure['issues'])

    def test_resolution(self):
        src = self.png('base', [255]*8, 2)
        req = dict(step='benchmark', method='whole', action='move', source=src, attempts=1,
                   output=self.png('after', [255]*4, 1), allow=self.png('allow', [255]*2, 2, True))
        report = self.call(req)
        self.assertIn('dimensions', report['issues'])
        self.assertIsNone(report['outside'])


if __name__ == '__main__':
    unittest.main()
