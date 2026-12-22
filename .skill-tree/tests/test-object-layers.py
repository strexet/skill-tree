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

    def scene(self):
        white = [255]*4
        red = [255, 0, 0, 128]
        img = self.png('frame', [255, 127, 127, 255]*2+[127, 127, 127, 255], 3)
        layer = dict(id='a', kind='object', image=self.png('red', red, 1),
                     at=[0, 0], anchor=[0, 0], provenance='original')
        shadow = dict(layer, id='s', image=self.png('shadow', [0, 0, 0, 128], 1),
                      kind='shadow', owners=['a', 'b'], at=[2, 0])
        return dict(step='layers', source=img, revision='creation', alpha='straight',
                    plate=self.png('plate', white*3, 3), order=['s', 'a', 'b'],
                    layers=[shadow, layer, dict(layer, id='b', at=[1, 0])])

    def test_reopen(self):
        import shutil
        req = self.scene()
        saved = self.call(req)
        self.assertTrue(saved['exact'])
        self.assertEqual(saved['different'], 0)
        moved = self.root / 'moved'
        shutil.copytree(self.root/'.skill-tree', moved/'.skill-tree')
        self.root = moved
        opened = self.call(dict(step='layers', manifest=saved['manifest']))
        self.assertEqual(opened['order'], ['s', 'a', 'b'])
        self.assertEqual(opened['layers'][0]['owners'], ['a', 'b'])
        self.assertEqual(opened['layers'][1]['image'], opened['layers'][2]['image'])
        (self.root/opened['layers'][1]['image']['path']).unlink()
        self.call(dict(step='layers', manifest=saved['manifest']), problem='changed')

    def test_creation(self):
        import json
        import subprocess
        import sys
        req = self.scene()
        req['layers'][1]['mask'] = self.png('mask', [255], 1, True)
        body = dict(asset='chest', revision='creation', image='frame', target_use='study',
                    status='working', composition=req)
        data = self.root/'register.json'
        data.write_text(json.dumps(body))
        cmd = Path(__file__).parents[1]/'common/scripts/2d-workflow.py'
        result = subprocess.run([sys.executable, '-B', cmd, self.root, '--sources', 'register', '--input', data],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn('compositions/', result.stdout)

    def test_limits(self):
        req = self.scene()
        self.call(dict(req, alpha='premultiplied'), problem='straight')
        self.call(dict(req, order=['s', 'b', 'a']), problem='order')
        flat = self.call(dict(step='layers', source=req['source'], revision='flat'))
        self.assertFalse(flat['exact'])
        req['layers'][1].update(provenance='inferred', at=[1, 0])
        result = self.call(req)
        self.assertFalse(result['exact'])
        self.assertEqual(result['different'], 2)
        self.assertEqual(result['source']['sha256'], req['source']['sha256'])


if __name__ == '__main__':
    unittest.main()
