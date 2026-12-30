"""Reopen the same retained study through either art entry point."""
import json
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Replay(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def test_move(self):
        folder = self.root/'first'
        folder.mkdir()
        record = dict(schema=1, study='ridge')
        for field in ('samples', 'native', 'results'):
            row = self.pin('first/'+field, field.encode())
            record[field] = [dict(row, path=field)]
        req = dict(step='replay', folder='first', study='ridge',
                   manifest=self.pin('record.json', json.dumps(record).encode()))
        first = self.call(req)
        self.assertEqual(first['verified'], 3)
        dest = self.root/'second'
        folder.rename(dest)
        self.call(req, problem='root')
        req['folder'] = 'second'
        self.assertEqual(first, self.call(req, True))
        self.call(dict(req, folder=['first', 'second']), problem='root')
        self.call(dict(req, folder='../second'), problem='root')
        self.call(dict(req, study='other'), problem='identity')
        (dest/'native').unlink()
        self.call(req, problem='native')
        (dest/'native').symlink_to(self.root/'original')
        self.call(req, problem='native')
        (dest/'native').unlink()
        (dest/'native').write_bytes(b'different')
        self.call(req, problem='native')
        self.assertEqual((dest/'results').read_bytes(), b'results')


if __name__ == '__main__':
    unittest.main()
