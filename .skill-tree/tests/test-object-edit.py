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
        white, red, blue = [255]*4, [255, 0, 0, 255], [0, 0, 255, 255]
        base = self.png('frame', red*2+white*402+blue, 405)
        rows = [dict(id='a', size=[2, 1], anchor=[0, 0]), dict(id='b', size=[1, 1], anchor=[404, 0])]
        edit = dict(action=action, select={'id': 'a'})
        if action in ('move', 'copy'):
            edit['relative'] = [0.5, 0] if action == 'move' else [200, 0]
        if action == 'replace':
            edit['with'] = 'b'
        intent = dict(source=base, revision='v1', frame='pixels', objects=rows, edits=[edit])
        donors = [dict(id=o['id'], at=o['anchor'], anchor=[0, 0], kind='object', provenance='original',
                       image=self.png(o['id'], data, o['size'][0])) for o, data in zip(rows, [red*2, blue])]
        return dict(step='edit', intent=intent, donors=donors, plate=self.png('plate', white*405, 405),
                    order=['a', 'b'], approved=[donors[1]['image']['sha256']],
                    allow=self.png('allow', [255]*405, 405, True))

    def test_numeric_coordinates(self):
        for action in ('move', 'replace'):
            req = self.draft(action)
            req['intent']['objects'][0]['anchor'] = [0.0, 0.0]
            req['intent']['objects'][0]['size'] = [2.0, 1.0]
            preview = self.call(req)['preview']
            bounds = self.call(preview)['bounds'][0]
            self.assertTrue(all(type(v) is int for v in bounds['origin'] + bounds['target']))
            req['intent']['objects'][0]['anchor'] = [0.25, 0]
            self.call(req, problem='integer pixel')

    def test_actions(self):
        for action in ('move', 'copy', 'delete', 'replace'):
            req = self.draft(action)
            result = self.call(req)
            self.assertFalse(result['promoted'])
            apply = dict(result['preview'], step='apply', reviewed=result['digest'])
            folder = self.root / self.call(apply)['candidate']
            self.assertTrue((folder/Path(result['output']['path']).name).is_file())
            channels = runpy.run_path(str(Path(__file__).parents[1]/'common/scripts/2d-images.py'))
            data = channels['decode']((self.root/result['output']['path']).read_bytes(), 'result')['pixels']
            self.assertEqual(list(data[1::4]).count(0), dict(move=3, copy=5, delete=1, replace=2)[action])
            self.assertEqual(data[4:12] if action == 'move' else data[0:4],
                             bytes.fromhex(dict(move='ff0000ffff0000ff', copy='ff0000ff',
                                                delete='ffffffff', replace='0000ffff')[action]))
            if action == 'copy':
                self.assertEqual(data[1600:1604], bytes.fromhex('ff0000ff'))
            self.call(dict(apply, step='rollback'))
            self.assertFalse(folder.exists())
            manifest = self.call(dict(step='layers', layers=req.pop('donors'), source=req['intent']['source'],
                                      revision='v1', order=req['order'], alpha='straight', plate=req.pop('plate')))
            req['manifest'] = manifest['manifest']
            self.assertEqual(self.call(req)['output'], result['output'])

    def test_long_move(self):
        req = self.draft('move')
        req['intent']['edits'] = [dict(action='move', select={'id': 'a'}, offset=[400, 0])]
        result = self.call(req)
        self.assertEqual(result['bounds'][0]['target'], [400, 0])
        white, red, blue = [255]*4, [255, 0, 0, 255], [0, 0, 255, 255]
        expected = self.png('expected', white*400+red*2+white*2+blue, 405)
        self.assertEqual(result['output']['sha256'], expected['sha256'])
        self.call(dict(req, lock=req['allow']), problem='scope')
        self.call(dict(req, rotation=90), problem='transform')

    def test_limits(self):
        for action in ('move', 'copy', 'delete', 'replace'):
            req = self.draft(action)
            self.call(dict(req, allow=self.png('deny', [0]*405, 405, True)), problem='scope')
            self.pin('frame', b'changed')
            self.call(req, problem='source')
        req = self.draft('move')
        req['intent']['edits'][0]['relative'] = [202, 0]
        self.call(req, problem='clip')
        self.call(dict(self.draft('replace'), approved=[]), problem='approval')


if __name__ == '__main__':
    unittest.main()
