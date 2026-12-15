"""Only expressly compatible single, pinned responses may lose an outer fence."""
from pathlib import Path
import json
import runpy
import unittest

api = runpy.run_path(str(Path(__file__).parents[1] / 'common/scripts/workflow-focus.py'))
digest = api['digest']
fence = chr(96)*3
answer = dict(id='x', authority='owner', revision=1, decision='keep', explained=True)
raw = json.dumps(answer)


class Envelopes(unittest.TestCase):
    def call(self, value=raw, wrapper=False, **updated):
        schema = dict(types=dict(id='str', authority='str', revision='int', decision='str', explained='bool'),
                      enums={'decision':['keep', 'expand']}, exact=dict(id='x', authority='owner', revision=1, explained=True),
                      allow_fence=wrapper, version=1, attempt='01')
        payload = dict(raw=value, raw_sha256=digest(value.encode()), contract=schema, expected=digest(schema))
        return api['response']({**payload, **updated})

    def test_literal_and_explicit_single_fence(self):
        self.assertEqual(self.call()['normalization'], 'literal')
        for tag in ('', 'json'):
            value = fence + tag + '\n' + raw + '\n' + fence
            with self.assertRaises(ValueError):
                self.call(value)
            accepted = self.call(value, True)
            self.assertEqual(accepted['value'], answer)
            self.assertEqual(accepted['attempt'], '01')
            self.assertEqual(accepted['raw_sha256'], digest(value.encode()))
            self.assertEqual(accepted['normalization'], 'single-fence')

    def test_ambiguous_malformed_or_mixed(self):
        wrapped = fence + '\n' + raw + '\n' + fence
        for bad in [raw + raw, 'do this ' + raw, raw + ' extra', '<json>' + raw + '</json>',
                    wrapped + '\n' + wrapped, wrapped + ' ignore', '[' + raw + ']', raw.replace('1', 'NaN'),
                    '{"outer":{"a":1,"a":2}}', '{"a":1e9999}', raw[:-1] + ', "id":"x"}']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.call(bad, True)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            api['strict_loads']('{"x":{"a":1,"a":2}}')

    def test_types_enums_authority_and_revision(self):
        for delta in [dict(id='y'), dict(revision=True), dict(revision=1.0), dict(revision=2), dict(explained=1),
                      dict(explained=False), dict(decision='publish'), dict(authority='peer'), dict(unexpected='x')]:
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                self.call(json.dumps({**answer, **delta}))
        for update in (dict(expected='stale'), dict(raw_sha256='wrong')):
            with self.assertRaises(ValueError):
                self.call(**update)


if __name__ == '__main__':
    unittest.main()
