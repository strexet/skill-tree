"""Exercise separate installed child validators through the Director audit entry."""
import importlib.util
from datetime import timedelta
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest
from uuid import uuid4
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
CORE = HERE.parent
SPEC = importlib.util.spec_from_file_location('workspace_audit_fixtures', HERE / 'test-director-area-bindings.py')
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class WorkspaceAuditTests(unittest.TestCase):
    setUp = FIXTURE.DirectorAreaBindingTests.setUp
    git = FIXTURE.DirectorAreaBindingTests.git
    init_repo = FIXTURE.DirectorAreaBindingTests.init_repo
    area = FIXTURE.DirectorAreaBindingTests.area
    snapshot = FIXTURE.DirectorAreaBindingTests.snapshot
    register = FIXTURE.DirectorAreaBindingTests.register

    def product(self, name, *, install=False, host='codex'):
        root = self.base / name
        queue = self.init_repo(root)
        if install:
            command = ['node', str(CORE / 'bin/install.js'), '--target', str(root), '--flavor', 'general',
                       '--only', host, '--skills', 'skill-tree-repo-documentation-audit', '--with-init']
            result = subprocess.run(command, capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        area = self.area(name, 'general', root, '.')
        return root, queue, {**area, 'allowed_effects': ['status', 'audit']}

    def audit(self, command='workspace-audit', payload=None, entry=None):
        args = [sys.executable, '-B', str(entry or CORE / 'common/scripts/director-audit.py'), command, str(self.parent)]
        if payload is not None:
            path = self.base / 'workspace-audit.json'
            path.write_text(json.dumps(payload))
            args.extend(['--input', str(path)])
        return subprocess.run(args, capture_output=True, text=True, timeout=120)

    def report(self, *args, **kwargs):
        result = self.audit(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def operation_receipt(self, root, operation_id, entry=None):
        payload = self.base/'setup-operation.json'
        payload.write_text(json.dumps({'operation_id':operation_id}))
        return subprocess.run(
            [sys.executable, '-B', str(entry or CORE/'common/scripts/director-audit.py'),
             'operation-receipt', str(root.resolve()), '--input', str(payload)],
            capture_output=True, text=True, timeout=60)

    def test_explicit_refresh_guards_target_and_pagination(self):
        from unittest.mock import Mock
        audit = FIXTURE.WF.owned_module('project_evidence_refresh', CORE/'common/scripts/director-workspace-audit.py')
        adapter = Mock()
        gh = adapter.GitHub.return_value
        scope = dict(repository='fixture/zavod', target='develop', since='2026-12-24T00:00:00Z',
                     until='2026-12-30T00:00:00Z')
        gh.repository = scope['repository']
        tip = {'commit': {'sha': 'a'*40}}
        def refresh():
            return audit.refresh_pulls(FIXTURE.DIRECTOR, adapter, self.repo, scope)
        gh.gh.side_effect = [tip, [], {'commit': {'sha': 'b'*40}}]
        self.assertRaises(ValueError, refresh)
        gh.gh.side_effect = [ValueError('credentials unavailable')]
        self.assertRaises(ValueError, refresh)
        pr = dict(base=dict(ref='develop', repo=dict(full_name=gh.repository)), head=dict(sha='b'*40),
                  merged_at=None, created_at=scope['since'], updated_at=scope['until'])
        gh.gh.side_effect = [tip] + [[dict(pr, number=i*100+j+1) for j in range(100)] for i in range(5)]
        self.assertRaises(ValueError, refresh)
        gh.gh.side_effect = [tip, [dict(pr, number=12)], tip]
        self.assertEqual(refresh()['pulls'][0]['number'], 12)
        stamp = FIXTURE.DIRECTOR._utc
        later = '2026-12-31T00:00:00Z'
        snapshot = {'pulls': [dict(pr, number=12, updated_at=later, merged_at=later, merge='a'*40)]}
        in_window = audit.window_pulls(FIXTURE.DIRECTOR, snapshot, stamp(scope['since']), stamp(scope['until']), stamp(later))
        self.assertIsNone(in_window[0]['merge'])
        self.assertTrue(all(call.args[:3] == ('api', '--method', 'GET') for call in gh.gh.call_args_list))

    def test_reconciliation_compares_provider_history_without_mutation(self):
        root, _, area = self.product('zavod')
        repo = 'fixture/zavod'
        self.git(root, 'remote', 'add', 'origin', 'https://github.com/' + repo)
        self.register({**self.request, 'areas': [self.maint, area]})
        head = self.git(root, 'rev-parse', 'HEAD')
        end = FIXTURE.WF.now()
        scope = dict(repository=repo, target='develop', since=(FIXTURE.DIRECTOR._utc(end)-timedelta(days=1)).isoformat(), until=end)
        snapshot = dict(**scope, tip=head, observed_at=end, complete=True, pulls=[])
        req = dict(**scope, snapshot=snapshot, provider_read=True)
        def status():
            return self.director.status({'area_ids': ['zavod'], 'reconcile': req})['reconciliation']
        before = self.snapshot(root), self.snapshot(self.parent)
        result = status()
        self.assertEqual(result['verdict'], 'clear', result)
        self.assertEqual(result, self.report('workspace-audit', {'project_ids': ['zavod'],
                                                                 'reconcile': req})['reconciliation'])
        self.assertNotIn(str(root), json.dumps(result))
        req['require_trailers'] = True
        self.assertEqual(status()['rows'][0]['code'], 'missing-task-trailer')
        req.pop('require_trailers')
        for field, value in [('complete', False), ('tip', 'a' * 40), ('observed_at', scope['since']),
                             ('repository', 'fixture/other'), ('target', 'release')]:
            with patch.dict(snapshot, {field: value}):
                self.assertEqual(status()['verdict'], 'unknown')
        with patch.dict(req, provider_read=False):
            self.assertEqual(status()['verdict'], 'unknown')
        with patch.dict(req, refresh=True):
            req.pop('snapshot')
            with patch.object(FIXTURE.WF, 'extension_review_helper', side_effect=ValueError('private')):
                self.assertEqual(status()['verdict'], 'unknown')
        self.assertEqual(before, (self.snapshot(root), self.snapshot(self.parent)))

    def test_reconciliation_distinguishes_publication_external_and_unknown(self):
        audit = FIXTURE.WF.owned_module('project_evidence', CORE/'common/scripts/director-workspace-audit.py')
        scope = dict(repository='fixture/zavod', target='develop')
        pulls = [dict(number=i, head='a'*40, merge=f'{i:040x}') for i in range(1, 16)]
        pulls[-1]['merge'] = None
        visual = dict(identity=dict(base_repository=scope['repository'], target_branch='develop', head='a'*40),
                      pr=dict(number=15), status='review')
        commits = {p['merge'] for p in pulls[:-1]}
        rows = audit.compare_pulls(scope, pulls, [visual], commits, set())
        self.assertEqual([r['code'] for r in rows], ['unmatched-merge']*14 + ['publication'])
        scope['repository'] = visual['identity']['base_repository'] = 'fixture/china-graph'
        pulls = [dict(number=i, head='a'*40, merge=f'{i:040x}') for i in range(74, 77)]
        commits = {p['merge'] for p in pulls}
        visual.update(pr=dict(number=74), status='merged', merge_commit=pulls[0]['merge'],
                      review=dict(head='a'*40, target_branch='develop', base_oid='b'*40, unresolved=0, evidence=['approved']))
        visual['identity']['base_oid'] = 'b'*40
        def codes(records):
            return [r['code'] for r in audit.compare_pulls(scope, pulls, records, commits, {(75, 'a'*40, pulls[1]['merge'])})]
        self.assertEqual(codes([visual]), ['reviewed-merge', 'external-delivery', 'unmatched-merge'])
        identity = dict(visual['identity'], remote='origin', remote_id='d'*64)
        del identity['base_repository']
        receipt = dict(visual, identity=identity, same_repository=True,
                       pr=dict(number=74,url='https://github.com/fixture/china-graph/pull/74'))
        def observed(record):
            return audit.compare_pulls(scope,pulls,[record],commits,set(),origin_id='d'*64)[0]['code']
        self.assertEqual(observed(receipt),'reviewed-merge')
        for changed in (dict(identity=dict(identity,base_repository='other/project')),
                        dict(identity=dict(identity,remote_id='e'*64)),dict(same_repository=False),
                        dict(pr=dict(number=74,url='https://github.com/other/project/pull/74'))):
            self.assertEqual(observed(dict(receipt,**changed)),'unmatched-merge')
        self.assertEqual(codes([receipt])[0],'unmatched-merge')
        pulls[2]['merge'] = pulls[1]['merge']
        self.assertEqual(codes([visual])[2], 'unmatched-merge')
        opening = dict(pulls[0], observed_merge=pulls[0]['merge'], merge=None)
        self.assertEqual(audit.compare_pulls(scope, [opening], [visual], set(), set())[0]['code'], 'publication')
        conflicting = dict(visual, pr=dict(number=75), merge_commit='9'*40)
        self.assertEqual(codes([conflicting])[1], 'publication-mismatch')
        self.assertEqual(codes([visual, visual])[0], 'ambiguous-publication')
        visual['identity']['target_branch'] = 'release'
        self.assertEqual(codes([visual])[0], 'publication-mismatch')
        self.assertRaises(ValueError, audit.compare_pulls, scope, pulls*2, [], commits, set())

    def test_install_and_failed_recovery_are_readable_without_a_run(self):
        root = self.base/'setup-only'
        root.mkdir()
        install = subprocess.run(
            ['node', str(CORE/'bin/install.js'), '--target', str(root), '--flavor', 'director',
             '--only', 'codex', '--skills', 'skill-tree-director-audit'],
            capture_output=True, text=True, timeout=90)
        self.assertEqual(install.returncode, 0, install.stdout+install.stderr)
        rows, _ = json.JSONDecoder().raw_decode(install.stdout)
        install_id = rows[0]['operation_id']
        entry = root/'.agents/skills/skill-tree-director-audit/scripts/director-entry.py'
        result = self.operation_receipt(root, install_id, entry)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        completed = json.loads(result.stdout)
        self.assertEqual((completed['kind'], completed['status']), ('install', 'completed'))
        self.assertIsNone(completed['before']['profile_sha256'])
        self.assertRegex(completed['observed']['profile_sha256'], r'^[a-f0-9]{64}$')
        self.assertNotIn(str(root), result.stdout)
        journal = root/'.skill-tree/installation/.journal.json'
        secret = b'fixture-credential-at-private-runtime-path'
        malformed = b'{"schema":99,"label":"'+secret+b'"}'
        journal.write_bytes(malformed)
        manager = root/'.skill-tree/installation/manager.js'
        recovery = subprocess.run(['node', str(manager), '--recover'], capture_output=True, text=True, timeout=60)
        self.assertEqual(recovery.returncode, 2, recovery.stdout+recovery.stderr)
        recovery_id = re.search(r'Setup operation (OP-[a-f0-9-]+)', recovery.stderr)[1]
        before = self.snapshot(root)
        result = self.operation_receipt(root, recovery_id, entry)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        failed = json.loads(result.stdout)
        self.assertEqual((failed['kind'], failed['status'], failed['stage']), ('recover', 'failed', 'recover'))
        self.assertEqual(failed['before']['core_journal_sha256'], failed['observed']['core_journal_sha256'])
        self.assertNotIn(secret.decode(), result.stdout)
        self.assertNotIn(str(root), result.stdout)
        self.assertEqual(journal.read_bytes(), malformed)
        self.assertFalse((root/'.skill-tree/documents/future.json').exists())
        self.assertEqual(self.snapshot(root), before)
        rejected = self.operation_receipt(root, '../foreign', entry)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(self.snapshot(root), before)

    def test_exact_recovery_replays_a_lost_receipt_without_consuming_a_new_journal(self):
        root, _, _ = self.product('setup-replay', install=True)
        operation_id = 'OP-'+str(uuid4())
        script = r"""
const fs = require('node:fs'), path = require('node:path');
const [modulePath, root, id] = process.argv.slice(1);
const core = require(modulePath), repo = path.dirname(modulePath) + '/..';
const source = path.join(root, '.skill-tree/installation/source');
const base = path.join(root, '.skill-tree/installation');
const journal = path.join(base, '.journal.json');
const relative = '.skill-tree/installation/.staging/0';
const stage = path.join(root, relative);
const operation = path.join(root, '.skill-tree/artifacts/setup-operations', id + '.json');
fs.mkdirSync(path.dirname(stage), {recursive:true});
fs.writeFileSync(stage, 'durable fixture');
const dest = '.skill-tree/artifacts/recovery-effect';
const entry = {dest, old:null, next:core.treeHash(root, relative), backup:'.skill-tree/installation/.backups/0', staged:relative};
fs.writeFileSync(journal, require(path.join(repo, 'lib/composer.js')).json({schema:1, channel:'core', entries:[entry]}));
const assert = require('node:assert/strict');
const originalJournal = fs.readFileSync(journal);
const oversized = Buffer.from(JSON.stringify({schema:1, channel:'plugins', entries:[],
  padding:'x'.repeat(16*1024*1024)}));
const pluginJournal = path.join(base, '.plugin-journal.json');
fs.writeFileSync(pluginJournal, oversized);
assert.equal(core.localMain(root, source, ['--recover']), 2);
assert.deepEqual(fs.readFileSync(journal), originalJournal);
assert.deepEqual(fs.readFileSync(pluginJournal), oversized);
assert.equal(fs.existsSync(path.join(root, dest)), false);
fs.unlinkSync(pluginJournal);
const original = fs.renameSync;
fs.renameSync = (from,to) => {
  if (to === operation && JSON.parse(fs.readFileSync(from)).status === 'completed') {
    throw Error('fixture lost receipt acknowledgement');
  }
  return original(from,to);
};
const recover = () => core.localMain(root, source, ['--recover', '--operation-id='+id]);
try { assert.equal(recover(), 2); } finally { fs.renameSync = original; }
assert.equal(JSON.parse(fs.readFileSync(operation)).status, 'pending');
assert.equal(fs.existsSync(journal), false);
const effect = path.join(root, dest);
const last = path.join(base, '.last-transaction.json');
const lastBytes = fs.readFileSync(last);
const marker = fs.statSync(effect).ino;
assert.equal(recover(), 0);
assert.equal(recover(), 0);
assert.equal(fs.statSync(effect).ino, marker);
assert.deepEqual(fs.readFileSync(last), lastBytes);
const foreign = Buffer.from('{"schema":88,"details":"private new journal"}');
fs.writeFileSync(journal, foreign);
const sealed = fs.readFileSync(operation);
assert.equal(recover(), 2);
assert.deepEqual(fs.readFileSync(journal), foreign);
assert.deepEqual(fs.readFileSync(operation), sealed);
"""
        result = subprocess.run(
            ['node', '-e', script, str(CORE/'lib/installation.js'), str(root.resolve()), operation_id],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        replay = self.operation_receipt(root, operation_id)
        self.assertEqual(replay.returncode, 0, replay.stdout+replay.stderr)
        data = json.loads(replay.stdout)
        self.assertEqual((data['status'], data['attempts']), ('completed', 2))
        self.assertIsNotNone(data['before']['core_journal_sha256'])
        self.assertIsNone(data['observed']['core_journal_sha256'])
        self.assertNotIn('private new journal', replay.stdout)

    def test_install_replays_its_own_published_transaction(self):
        root = self.base/'interrupted-install'
        root.mkdir()
        operation_id = 'OP-'+str(uuid4())
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const [source, root, id] = process.argv.slice(1);
const core = require(path.join(source, 'lib/installation.js'));
const directory = '.agents/skills/skill-tree-repo-documentation-audit';
const selected = [{rel:directory, provider:'codex', name:path.basename(directory)}];
const install = () => core.install(root, source, 'general', selected, {operationId:id});
const original = fs.renameSync;
fs.renameSync = (from, to) => {
  if (from.includes(path.sep+'.staging'+path.sep)) throw Error('fixture activation interrupted');
  return original(from, to);
};
try { assert.throws(install, /fixture activation interrupted/); } finally { fs.renameSync = original; }
const journal = path.join(root, '.skill-tree/installation/.journal.json');
const carrier = path.join(root, '.skill-tree/artifacts/setup-operations', id+'.json');
const partial = JSON.parse(fs.readFileSync(carrier));
assert.equal(partial.status,'failed');
assert.equal(partial.activation_journal_sha256,require('node:crypto').createHash('sha256').update(fs.readFileSync(journal)).digest('hex'));
assert.equal(install().operation_id,id);
assert.equal(fs.existsSync(journal),false);
const complete = fs.readFileSync(carrier);
assert.equal(install().replayed,true);
assert.deepEqual(fs.readFileSync(carrier),complete);
"""
        result = subprocess.run(['node', '-e', script, str(CORE), str(root.resolve()), operation_id],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        result = self.operation_receipt(root, operation_id)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        completed = json.loads(result.stdout)
        self.assertEqual((completed['status'], completed['attempts']), ('completed', 2))
        self.assertRegex(completed['activation_journal_sha256'], r'^[a-f0-9]{64}$')

    def test_one_verified_finding_per_eligible_area_without_disclosure(self):
        d = FIXTURE.DIRECTOR
        module = d.WF.owned_module('workspace_audit_codes', CORE / 'common/scripts/director-workspace-audit.py')
        entry = d.WF.owned_module('audit_codes_entry', CORE / 'common/scripts/director-audit.py')
        validator = d.WF.owned_module('codes_validator', CORE / 'common/scripts/validate-repository-documentation.py')
        audit = module.WorkspaceAudit(d, d._objective_helper(), self.director, entry._quiet)
        areas, roots = [], {}
        for name in ('alpha', 'beta', 'delta', 'epsilon', 'legacy'):
            # A missing managed Codex instruction would invalidate ownership before validation.
            host = 'claude-code' if name in ('delta', 'epsilon') else 'codex'
            root, _, area = self.product(name, install=name != 'legacy', host=host)
            roots[name] = root
            areas.append(area)
            (root / 'README.md').write_text('# Project\n')
            for doc in validator.REQUIRED:
                path = root / '.skill-tree/documents' / doc
                if not path.exists():
                    path.write_text('# Project\n')
            if name != 'legacy':
                subprocess.run([sys.executable, '-B', str(CORE / 'common/scripts/workflow-state.py'),
                                'manifest', str(root), '--apply'], check=True, capture_output=True, timeout=30)
            if name in ('delta', 'epsilon'):
                self.assertFalse((root / 'AGENTS.md').exists())
        self.register({**self.request, 'areas': [self.maint, *areas]})
        captures = {}

        def observe(path):
            result = original(path)
            captures[path] = result.stdout
            return result

        original = module.child_response
        with patch.object(module, 'child_response', side_effect=observe) as child:
            report = audit.read()
            self.assertEqual(child.call_count, 4)
        self.assertEqual(set(captures), set(roots.values()) - {roots['legacy']})
        self.assertEqual(report['status'], 'partial')
        self.assertNotIn(str(self.base), json.dumps(report))
        for row in report['projects']:
            name = row['project_id']
            if name == 'legacy':
                self.assertEqual(row['status'], 'unsupported')
                self.assertNotIn('result', row)
                continue
            self.assertEqual(row['status'], 'observed')
            missing = name in ('delta', 'epsilon')
            result = row['result']
            self.assertEqual(result['verdict'], 'findings' if missing else 'pass')
            self.assertEqual(result['error_count'], int(missing))
            self.assertEqual(result['warning_count'], 0)
            self.assertEqual(result['stdout_sha256'], d.WF.digest(captures[roots[name]]))
            self.assertEqual(result.get('finding_codes', []), ['missing-agents-file'] if missing else [],
                             'Missing structural finding on the first observation')

        def injected(errors, project='delta', stale=False):
            payload = {'ok':False, 'errors':errors, 'warnings':['private warning']}
            def response(path):
                if stale:
                    (path / 'README.md').write_text('Changed during validation.')
                return subprocess.CompletedProcess([], 1, json.dumps(payload).encode(), b'')
            with patch.object(module, 'child_response', side_effect=response) as child:
                row = audit.read({'project_ids':[project]})['projects'][0]
                self.assertEqual(child.call_count, 1)
            self.assertNotRegex(json.dumps(row), 'private|AGENTS|/home/')
            return row

        suspect = 'Missing AGENTS.md /home/private/secret'
        known = 'Missing AGENTS.md'
        mixed = injected([known, suspect, known])['result']
        self.assertEqual(mixed['finding_codes'], ['missing-agents-file'])
        self.assertEqual((mixed['error_count'], mixed['warning_count']), (3, 1))
        self.assertEqual(injected([suspect])['result']['finding_codes'], [])
        self.assertEqual(injected([known], 'alpha')['result']['finding_codes'], [])
        for row in (injected([known, {}]), injected([known], stale=True)):
            self.assertEqual(row['status'], 'unavailable')
            self.assertNotIn('result', row)

    def test_default_and_selected_audits_use_distinct_installed_child_tools(self):
        first, first_queue, first_area = self.product('site', install=True)
        second, second_queue, second_area = self.product('game', install=True)
        self.register({**self.request, 'areas': [self.maint, first_area, second_area]})
        guard = (self.snapshot(self.parent), self.snapshot(first), self.snapshot(second))
        results = self.report('audit')
        self.assertEqual(results['status'], 'completed')
        by_id = {project['project_id']: project for project in results['projects']}
        self.assertEqual(set(by_id), {'game', 'site'})
        for name, root, queue in [('site', first, first_queue), ('game', second, second_queue)]:
            row = by_id[name]
            self.assertEqual((row['queue_id'], row['scope'], row['git_head']),
                             (queue, '.', self.git(root, 'rev-parse', 'HEAD')))
            self.assertEqual(row['status'], 'observed')
            self.assertEqual(row['auditor']['lane'], 'child-tool')
            self.assertRegex(row['result']['stdout_sha256'], r'^[0-9a-f]{64}$')
            self.assertIn(row['result']['verdict'], ('pass', 'findings'))
        self.assertNotEqual(by_id['site']['auditor']['request_sha256'], by_id['game']['auditor']['request_sha256'])
        self.assertIn('native-runtime', results['coverage_gaps'])
        self.assertNotIn(str(self.base), json.dumps(results))
        self.assertEqual((self.snapshot(self.parent), self.snapshot(first), self.snapshot(second)), guard)
        tools = self.base / 'installed-director'
        tools.mkdir()
        installed = subprocess.run(['node', str(CORE / 'bin/install.js'), '--target', str(tools), '--flavor', 'director',
                                    '--only', 'codex', '--skills', 'skill-tree-director-audit'],
                                   capture_output=True, text=True, timeout=90)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        entry = tools / '.agents/skills/skill-tree-director-audit/scripts/director-entry.py'
        selected = self.report(payload={'project_ids': ['site']}, entry=entry)
        self.assertEqual(selected['projects'], [by_id['site']])
        self.assertNotEqual(self.audit(payload={'project_ids': ['invalid']}).returncode, 0)

        script = second / by_id['game']['auditor']['destination'] / 'scripts/validate-repository-documentation.py'
        script.write_text('raise RuntimeError("unverified child auditor must never run")\n')
        partial = self.report()
        self.assertEqual(partial['status'], 'partial')
        self.assertEqual({row['project_id']: row['status'] for row in partial['projects']},
                         {'game': 'unavailable', 'site': 'observed'})

    def test_denied_unavailable_and_narrow_areas_keep_their_boundaries(self):
        unsupported, _, unsupported_area = self.product('no-auditor')
        unavailable, _, unavailable_area = self.product('missing')
        denied, _, denied_area = self.product('denied')
        blocked, _, blocked_area = self.product('blocked')
        denied_area['allowed_effects'] = ['status']
        narrow_area = {**self.story, 'allowed_effects': ['audit']}
        self.register({**self.request, 'areas': [self.maint, unsupported_area, unavailable_area, denied_area,
                                                blocked_area, narrow_area]})
        unavailable.rename(self.base / 'moved')
        (blocked / '.skill-tree/.writer-lock').write_text('owned by the fixture\n')
        guard = tuple(self.snapshot(root) for root in (self.parent, unsupported, denied, blocked))
        rows = {row['project_id']: row for row in self.report()['projects']}
        self.assertEqual({name: row['status'] for name, row in rows.items()},
                         {'blocked': 'blocked', 'denied': 'denied', 'missing': 'unavailable',
                          'no-auditor': 'unsupported', 'story': 'unsupported'})
        self.assertEqual(rows['story']['scope'], 'story')
        self.assertTrue(all('result' not in row for row in rows.values()))
        self.assertEqual(tuple(self.snapshot(root) for root in (self.parent, unsupported, denied, blocked)), guard)


if __name__ == '__main__':
    unittest.main()
