import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

CORE=Path(__file__).resolve().parents[1]
def load(name):
    spec=importlib.util.spec_from_file_location(name.replace('-','_'),CORE/'common/scripts'/f'{name}.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
wf=load('workflow-state');validator=load('validate-repository-documentation')

class ManifestValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.store=wf.Store(self.root)
        docs=self.store.base/'documents';docs.mkdir(parents=True)
        for name in validator.REQUIRED:(docs/name).write_text('# Project Contract\n\nThe project has explicit behavior.\n')
        (self.root/'README.md').write_text('Project entrypoint.\n');(self.root/'AGENTS.md').write_text('Agent entrypoint.\n')
        self.store.future.write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n')
        self.refresh()
        admission=patch.object(wf,'admit_profile',return_value={'identity':'synthetic-manifest-fixture'});admission.start();self.addCleanup(admission.stop)
    def refresh(self):
        with self.store.lock():self.store.save(self.store.text(),self.store.load())
    def mutate_manifest(self,change):
        path=self.store.base/'skill-tree.json';data=json.loads(path.read_text());change(data);path.write_text(wf.dump(data))
    def assert_error(self,message):
        result=validator.validate(self.root);self.assertFalse(result['ok']);self.assertTrue(any(message in error for error in result['errors']),result)
    def test_valid_metadata_and_read_only_validation_preserve_every_file(self):
        before={p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertTrue(validator.validate(self.root,True)['ok']);self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
    def test_corrupt_manifest_and_checkpoint_are_reported_without_reset(self):
        manifest=self.store.base/'skill-tree.json';manifest.write_text('{broken')
        self.assert_error('Invalid manifest JSON');self.assertEqual(manifest.read_text(),'{broken')
        manifest.unlink();self.refresh();self.store.state.write_text('{broken');self.assert_error('Invalid queue/checkpoint');self.assertEqual(self.store.state.read_text(),'{broken')
    def test_source_hash_and_index_mismatches_are_detected(self):
        state=json.loads(self.store.state.read_text());state['source_hash']='old';state['tasks']=[{'id':'fake'}];self.store.state.write_text(wf.dump(state))
        self.assert_error('source hash is stale');self.assert_error('index differs')
    def test_malformed_registry_yields_diagnostic_without_writes(self):
        state = json.loads(self.store.state.read_bytes())
        state.update(schema=3, run_registry=['damaged'])
        draft = wf.dump(state)
        self.store.state.write_text(draft)
        self.assert_error('Unsupported run registry')
        with self.assertRaisesRegex(wf.WorkflowError, 'Invalid run registry in .skill-tree/documents/future.json'):
            self.store.verify_future_integrity()
        self.assertEqual(self.store.state.read_text(), draft)
    def test_changed_canonical_source_requires_explicit_manifest_refresh(self):
        path=self.store.base/'documents/technical.md';path.write_text('Changed architecture.\n');self.assert_error('Stale manifest source digest');self.refresh();self.assertTrue(validator.validate(self.root)['ok'])

    def test_missing_references_distinguish_restore_regenerate_and_optional(self):
        authored = self.store.base/'documents/technical.md'
        original = authored.read_bytes()
        authored.unlink()
        result = validator.validate(self.root)
        errors = [error for error in result['errors'] if '/technical.md' in error]
        self.assertEqual(len(errors), 1, result)
        self.assertIn('Missing manifest file: .skill-tree/documents/technical.md. Restore', errors[0])
        self.assertFalse(authored.exists())
        authored.write_bytes(original)

        navigation = self.store.base/'skill-tree.json'
        original = navigation.read_bytes()
        navigation.unlink()
        self.assert_error('Regenerate the navigation manifest')
        self.assertFalse(navigation.exists())
        navigation.write_bytes(original)

        audit_path = '.skill-tree/history/audits/a-fixture.json'
        self.mutate_manifest(lambda data: data['audit_scopes'].append({'path':audit_path}))
        self.assert_error('Missing manifest file: '+audit_path+'. Restore the recorded audit')
        self.assertFalse((self.root/audit_path).exists())
        navigation.write_bytes(original)
        self.assertFalse((self.store.base/'history/task-outcomes.jsonl').exists())
        self.assertTrue(validator.validate(self.root)['ok'])

        for path in [self.store.future, self.store.state]:
            with self.subTest(future_file=path.name):
                saved = path.read_bytes()
                path.unlink()
                try:
                    result = validator.validate(self.root)
                finally:
                    path.write_bytes(saved)
                self.assertEqual(len(result['errors']), 1, result)
                self.assertIn(path.relative_to(self.store.root).as_posix(), result['errors'][0])
                self.assertIn('Restore the matching Future', result['errors'][0])

        package = self.root/'.agents/skills/skill-tree-fixture'
        package.mkdir(parents=True)
        entry = package/'SKILL.md'
        entry.write_text('Fixture skill.\n')
        self.refresh()
        entry.unlink()
        result = validator.validate(self.root)
        self.assertTrue(any('Restore the matching owned package' in error for error in result['errors']))
        self.assertFalse(any('refresh the manifest' in error.lower() for error in result['errors']))
        self.assertFalse(entry.exists())
        (self.store.base/'documents/unindexed.md').write_text('Unindexed document.\n')
        mixed = validator.validate(self.root)
        self.assertTrue(any('Restore missing declared files before refreshing' in error for error in mixed['errors']))
        self.assertFalse(any('Refresh the manifest after' in error for error in mixed['errors']))
    def test_invalid_manifest_schema_paths_and_digest_coverage_are_detected(self):
        self.mutate_manifest(lambda data:data.update({'role':'unsupported','files':None}));self.assert_error('Unsupported manifest role')
        (self.store.base/'skill-tree.json').unlink();self.refresh()
        self.mutate_manifest(lambda data:data['policy_references'].append('../outside.md'));self.assert_error('Invalid repository-relative path')
        (self.store.base/'skill-tree.json').unlink();self.refresh()
        self.mutate_manifest(lambda data:data.update({'source_digests':{}}));self.assert_error('do not cover canonical')
    def test_installed_catalog_discovers_local_packages_and_detects_missing_resources(self):
        package=self.root/'.agents/skills/skill-tree-fixture';package.mkdir(parents=True);entrypoint=package/'SKILL.md';entrypoint.write_text('Fixture skill.\n');script=package/'scripts/check.py';script.parent.mkdir();script.write_text('pass\n')
        self.assert_error('skill catalog is stale');self.refresh();self.assertTrue(validator.validate(self.root)['ok'])
        catalog=wf.manifest(self.store)['catalog'];self.assertEqual(catalog[0]['entrypoint'],entrypoint.relative_to(self.root).as_posix());self.assertIn(script.relative_to(self.root).as_posix(),catalog[0]['resources'])
        script.unlink();self.assert_error('Missing manifest file')
    def test_catalog_rejects_resource_outside_installed_package(self):
        package=self.root/'.claude/skills/skill-tree-fixture';package.mkdir(parents=True);(package/'SKILL.md').write_text('Fixture skill.\n');self.refresh()
        self.mutate_manifest(lambda data:data['catalog'][0]['resources'].append('README.md'));self.assert_error('escapes package')
    def test_missing_dependency_and_cycle_are_detected_without_starting_run(self):
        p=wf.intake(self.store,{'title':'Main','description':'Implement scoped behavior.','expected_behavior':'The project preserves state.'})
        check={'id':'behavior','recipe_id':'static-inspection','criteria':['Scoped repository requirement.'],'sources':['README.md'],'parameters':{},'assertion':'Scoped repository requirement.','timing':'immediate'}
        body='Goal:\n- Scoped repository requirement.\n\nTouch:\n- README.md\n\nValidation:\n```json\n'+json.dumps({'checks':[check]})+'\n```\n\nAcceptance:\n- Scoped repository requirement.\n'
        receipt=wf.process(self.store,{'selectors':[p['id']],'dispositions':{p['id']:{'status':'promoted','reason':'Bounded task.'}},'tasks':[{'key':'a','title':'Unit A','body':body,'parent_pending_ids':[p['id']]},{'key':'b','title':'Unit B','body':body,'parent_pending_ids':[p['id']]}]})
        ids=receipt['task_keys'];text=wf.rewrite_meta(self.store.text(),ids['a'],{'depends_on':[wf.identity('T')]});self.store.future.write_text(text);self.refresh();self.assert_error('Missing required dependency')
        text=wf.rewrite_meta(self.store.text(),ids['a'],{'depends_on':[ids['b']]});text=wf.rewrite_meta(text,ids['b'],{'depends_on':[ids['a']]});self.store.future.write_text(text);self.refresh();self.assert_error('Dependency cycle')
        self.assertIsNone(json.loads(self.store.state.read_text())['active_run'])
    def test_active_checkpoint_schema_and_missing_root_are_detected_without_reset(self):
        state=json.loads(self.store.state.read_text());state['active_run']={'id':'invalid'};self.store.state.write_text(wf.dump(state));self.assert_error('Corrupt active checkpoint');self.assertEqual(json.loads(self.store.state.read_text())['active_run'],{'id':'invalid'})
    def test_nested_document_is_indexed_and_changed_bytes_are_detected(self):
        nested=self.store.base/'documents/automation/runtime.md';nested.parent.mkdir();nested.write_text('# Runtime Contract\n\nThe fixture preserves source.\n')
        self.refresh();manifest=json.loads((self.store.base/'skill-tree.json').read_text());rel=nested.relative_to(self.store.root).as_posix()
        self.assertIn(rel,{f['path'] for f in manifest['files']});self.assertEqual(manifest['source_digests'][rel],wf.file_hash(nested))
        nested.write_text('# Runtime Contract\n\nThe fixture preserves resources.\n');self.assert_error('Stale manifest source digest')
    def test_nested_prose_defect_fails_strict_validation(self):
        nested=self.store.base/'documents/automation/runtime.md';nested.parent.mkdir();nested.write_text('# Runtime Contract\n\nWe preserve state.\n');self.refresh()
        result=validator.validate(self.root,True);self.assertFalse(result['ok']);self.assertTrue(any('runtime.md' in str(error) for error in result['errors']),result)
    def test_missing_nested_navigation_and_digest_are_detected_together(self):
        nested=self.store.base/'documents/automation/runtime.md';nested.parent.mkdir();nested.write_text('# Runtime Contract\n\nThe fixture preserves source.\n');self.refresh();rel=nested.relative_to(self.store.root).as_posix()
        def omit(data):
            data['files']=[f for f in data['files'] if f['path']!=rel];data['source_digests'].pop(rel,None)
        self.mutate_manifest(omit);self.assert_error('Owned documentation coverage is stale')
    def test_source_catalog_checks_resources_for_each_package(self):
        (self.store.base / 'config').mkdir(exist_ok=True)
        (self.store.base / 'config/repository.json').write_text('{"role":"source","schema":1}')
        for name in ('skill-tree-first', 'skill-tree-second'):
            package = self.store.base / 'skills/general' / name
            (package / 'scripts').mkdir(parents=True)
            (package / 'SKILL.md').write_text('Fixture skill.\n')
            (package / 'scripts/check.py').write_text('pass\n')
            cache = package / 'scripts/__pycache__'
            cache.mkdir()
            (cache / 'ignored.pyc').write_bytes(b'ignored')
        self.refresh()
        manifest = self.store.base / 'skill-tree.json'
        good = json.loads(manifest.read_text())
        self.assertTrue(validator.validate_manifest(self.root)['ok'])
        first, second = good['catalog']
        self.assertEqual(len(first['resources']), 2)
        self.assertEqual(good['catalog'], wf.manifest(self.store)['catalog'])
        self.mutate_manifest(lambda data: data['catalog'][0]['resources'].pop())
        errors = validator.validate_manifest(self.root)['errors']
        self.assertIn('Source skill resources are stale: ' + first['entrypoint'], errors)
        self.mutate_manifest(lambda data: data['catalog'][1]['resources'].append(first['resources'][-1]))
        errors = validator.validate_manifest(self.root)['errors']
        for item in (first, second):
            self.assertIn('Source skill resources are stale: ' + item['entrypoint'], errors)
        self.assertEqual(good['source_digests'], json.loads(manifest.read_text())['source_digests'])
        self.refresh()
        self.assertEqual(good, json.loads(manifest.read_text()))
        self.assertTrue(validator.validate_manifest(self.root)['ok'])

    def test_source_manifest_has_no_target_queue_requirement(self):
        (self.store.base/'skills').mkdir();self.store.state.unlink();self.store.future.unlink()
        (self.store.base/'config').mkdir(exist_ok=True);(self.store.base/'config/repository.json').write_text('{"role":"source","schema":1}')
        (self.store.base/'skill-tree.json').write_text(wf.dump(wf.manifest(self.store)));self.assertTrue(validator.validate_manifest(self.root)['ok'])

    def test_generic_root_destination_is_in_the_target_catalog(self):
        package=self.root/'skill-tree-fixture';package.mkdir();(package/'SKILL.md').write_text('Fixture skill.\n');self.refresh()
        entries=wf.manifest(self.store)['catalog'];self.assertTrue(any(item['entrypoint']=='skill-tree-fixture/SKILL.md' for item in entries));self.assertTrue(validator.validate_manifest(self.root)['ok'])

if __name__=='__main__':unittest.main()
