"""Conservative source selection from a pinned, owner-scoped inventory."""
from copy import deepcopy
from pathlib import Path
import runpy
import tempfile
import unittest

api = runpy.run_path(str(Path(__file__).parents[1] / 'common/scripts/workflow-focus.py'))
digest = api['digest']


class Context(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.scope = dict(root=str(self.root), owner='project', operation='run', phase='implement',
                          domain='general', profile='pinned', version=1)
        self.files = {}

    def add(self, name, text, kind='code'):
        path = self.root / name
        path.write_text(text)
        self.files[name] = dict(sha256=digest(path.read_bytes()), kind=kind)

    def packet(self):
        spec = dict(**self.scope, files=self.files, roots=['consumer.py:contains'])
        return dict(manifest=spec, expected=digest(spec))

    def test_import_chain_and_unchanged_producer(self):
        self.add('source.py', 'VALUES = [1, 2]' + '\n\n' + 'OTHER = 3\n')
        self.add('consumer.py', 'from source import VALUES as xs\ndef contains(v):\n    return v in xs\n')
        self.add('test.py', 'from consumer import contains\n\ndef test():\n    assert not contains([])\n', 'test')
        self.add('config.json', '{"enabled":true}', 'config')
        packet = self.packet()
        result = api['source'](packet)
        self.assertEqual(result['mode'], 'focused')
        self.assertIn('VALUES = [1, 2]', str(result))
        self.assertIn('assert not contains([])', str(result))
        self.assertNotIn('OTHER = 3', str(result))
        self.assertIn('OTHER = 3', api['source']({**packet, 'expand': ['source.py']})['files']['source.py'])
        (self.root / 'source.py').write_text('VALUES = {1, 2}\n')
        with self.assertRaises(ValueError):
            api['source'](packet)

    def test_dynamic_ambiguous_missing_and_generated_consumers(self):
        for text in ['def contains(v): return lookup(v)', 'def contains(v): return eval(v)',
                     'def contains(v): return v\ndef contains(v): return 3',
                     'import other\ndef contains(v): return other.has(v)',
                     'def moved(v): return True', 'def contains(v): return getattr(v, "name")']:
            self.add('consumer.py', text)
            self.assertEqual(api['source'](self.packet())['mode'], 'complete')
        self.add('consumer.py', 'def contains(v): return True')
        self.add('compiled.js', 'call()', 'generated')
        self.assertEqual(api['source'](self.packet())['mode'], 'complete')

    def test_order_and_plugin_occurrences(self):
        self.add('rules.md', 'First rule', 'rule')
        self.add('hook.md', 'Apply per hook', 'plugin')
        self.add('sample.md', 'Large example', 'example')
        order = ['rules.md', 'hook.md', 'hook.md', 'sample.md']
        manifest = dict(**self.scope, files=self.files, order=order)
        params = dict(manifest=manifest, expected=digest(manifest), variable={'task': 'x'})
        p = api['instructions'](params)
        self.assertEqual(p['prefix']['text'], ['First rule', 'Apply per hook', 'Apply per hook'])
        self.assertEqual(api['instructions']({**params, 'variable': {'task': 'y'}})['prefix'], p['prefix'])
        self.assertIn('Large example', str(api['instructions']({**params, 'examples': ['sample.md']})))
        for key in ('owner', 'domain', 'profile', 'operation', 'phase', 'order'):
            with self.assertRaises(ValueError):
                api['instructions']({**params, 'manifest': {**manifest, key: 'drift'}})
        (self.root / 'hook.md').write_text('Changed')
        with self.assertRaises(ValueError):
            api['instructions'](params)

    def test_unsafe_paths(self):
        self.add('consumer.py', 'def contains(v): return v')
        (self.root / 'link.py').symlink_to(self.root / 'consumer.py')
        for path in ('link.py', '../outside', './consumer.py', '/etc/hosts'):
            packet = deepcopy(self.packet())
            manifest = packet['manifest']
            manifest['files'][path] = manifest['files']['consumer.py']
            with self.assertRaises(ValueError):
                api['source']({**packet, 'expected': digest(manifest)})


if __name__ == '__main__':
    unittest.main()
