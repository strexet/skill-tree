import json
import runpy
import tempfile
from pathlib import Path
import unittest
ROOT = Path(__file__).resolve().parents[1]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']


class ImportTests(Case):
    command = 'ingest'

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name).resolve()
        self.path = self.home / 'secret.jsonl'
        self.config = dict(directory=str(self.home), files=[self.path.name], study_key='ab' * 32)
        self.usage = dict(input_tokens=2, cache_creation_input_tokens=2000, output_tokens=20,
                          cache_read_input_tokens=1000, cache_creation=dict(
                              ephemeral_5m_input_tokens=123, ephemeral_1h_input_tokens=1877))
        self.raw = dict(type='assistant', sessionId='secret-session', requestId='secret-request',
                        message=dict(id='secret-response', usage=self.usage, content='secret source code',
                                     model='claude-opus-5-5'), prompt='secret', client='secret')

    def test_roundtrip(self):
        self.path.write_text(json.dumps(self.raw) + '\n' + json.dumps(self.raw))
        out = self.call(self.config)
        self.assertNotIn('secret', json.dumps(out))
        self.assertNotIn(str(self.home), json.dumps(out))
        row, copy = out['records']
        self.assertEqual(row['counters'], [2, 123, 1877, 1000, 20])
        self.assertTrue(row['priceable'])
        usage = runpy.run_path(str(ROOT / 'common/scripts/workflow-usage.py'))['usage']
        self.assertEqual(row['common'], usage('claude', self.usage))
        self.assertEqual(copy['response'], row['response'])
        self.assertEqual(self.call(self.config), out)
        other = self.call(dict(self.config, study_key='bc' * 32))
        self.assertNotEqual(row['session'], other['records'][0]['session'])

    def test_bad_or_missing(self):
        for split in (None, {}, dict(ephemeral_5m_input_tokens=1, ephemeral_1h_input_tokens=4)):
            self.usage['cache_creation'] = split
            self.path.write_text(json.dumps(self.raw))
            self.assertFalse(self.call(self.config)['records'][0]['priceable'])
        for bad in (-1, 1.5, 'secret', True):
            self.usage['input_tokens'] = bad
            self.path.write_text(json.dumps(self.raw))
            self.call(self.config, error=True)

    def test_files(self):
        self.path.write_text(json.dumps(self.raw))
        (self.home / 'alias').symlink_to(self.path)
        for file in ('alias', '../secret.jsonl', str(self.path), 'a/b'):
            self.call(dict(self.config, files=[file]), error=True)
        self.call(self.config, version=True, error=True)
        self.call(self.config, command='../ingest', error=True)


if __name__ == '__main__':
    unittest.main()
