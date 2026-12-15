"""No path can vanish through filtering, revision movement or missing proof."""
from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name('test-token-generated.py')))
api = fixture['api']
prefix = fixture['PREFIX']


class Coverage(unittest.TestCase):
    def setUp(self):
        c = self.c = fixture['Derivation']()
        c.setUp()
        c.git('branch','baseline',c.base)
        self.addCleanup(c.doCleanups)
        c.put('.skill-tree/common/data','new')
        c.put(prefix+'nested/name','new')
        c.put('notes', 'look here\n')
        c.put('settings.json', '{}')
        (c.root/'image.bin').write_bytes(b'\0\0image')
        c.commit()

    def payload(self):
        request = dict(revisions=self.c.request(), references={'head':'HEAD','target':'refs/heads/baseline'},
                       requirements=['keep tests'], stage='pr',
                       consumers=['.skill-tree/common/data','.skill-tree/config/resource-map.json'],
                       checks=[{'id':'test','evidence':'local log'}], findings=[{'id':'open','issue':'check producer'}])
        return dict(request=request, expected=api['digest'](request))

    def test_complete_primary_and_optional_exact_proof(self):
        payload = self.payload()
        full = api['packet'](payload)
        self.assertEqual(len(full['changes']),5)
        self.assertIn('GIT binary patch',full['patches']['image.bin'])
        self.assertIn('look here',full['patches']['notes'])
        self.assertIn(prefix+'nested/name',full['patches'])
        proof = api['inventory'](self.c.request())['pin']
        smaller = api['packet'](payload,proof)
        minimal = api['compact'](smaller)
        self.assertEqual(minimal['patches'], smaller['patches'])
        paths = {base + '/' + file if base else file for group in minimal['derived_path_products']
                 for base in group['packages'] for file in group['files']}
        self.assertEqual(paths, set(smaller['changes']) - set(minimal['changes']))
        self.assertEqual(len(smaller['patches']),4)
        self.assertEqual(smaller['changes'][prefix+'nested/name']['route'],'derived')
        self.assertEqual(smaller['findings'],payload['request']['findings'])
        self.assertIn('evidence',smaller['checks'][0])
        self.assertIn('.skill-tree/config/resource-map.json',smaller['consumers'])
        self.assertTrue(smaller['full_review_required'])
        expanded = api['packet']({**payload,'detail':[prefix+'nested/name']},proof)
        self.assertIn('new',expanded['detail'][prefix+'nested/name']['head']['text'])

    def test_heads_targets_and_findings(self):
        before = self.payload()
        old = api['inventory'](self.c.request())['pin']
        self.c.put(prefix+'nested/name','wrong')
        self.c.put('.skill-tree/config/resource-map.json','{"changed":true}')
        self.c.commit()
        with self.assertRaises(ValueError):
            api['packet'](before)
        current = self.payload()
        with self.assertRaises(ValueError):
            api['packet'](current,old)
        with self.assertRaises(ValueError):
            api['packet']({**current, 'expected':before['expected']})
        result = api['packet'](current,api['inventory'](self.c.request())['pin'])
        self.assertIn('wrong',result['patches'][prefix+'nested/name'])
        self.assertIn('changed',result['patches']['.skill-tree/config/resource-map.json'])
        current['request']['revisions']['target'] = before['request']['revisions']['head']
        with self.assertRaises(ValueError):
            api['packet'](current)
        current['expected'] = api['digest'](current['request'])
        with self.assertRaises(ValueError):
            api['packet'](current)
        self.c.git('branch', '-f', 'baseline', current['request']['revisions']['target'])
        self.assertTrue(api['packet'](current)['full_review_required'])
        current['request']['findings'] = []
        with self.assertRaises(ValueError):
            api['packet'](current)

    def test_rename_and_deletion(self):
        self.c.base = self.c.request()['head']
        self.c.git('branch', '-f', 'baseline', self.c.base)
        self.c.git('mv','notes','other name')
        (self.c.root/'settings.json').unlink()
        self.c.commit()
        result = api['packet'](self.payload())
        self.assertEqual(set(result['patches']),{'notes','other name','settings.json'})
        with self.assertRaises(ValueError):
            api['packet']({**self.payload(),'detail':['../other']})


if __name__ == '__main__':
    unittest.main()
