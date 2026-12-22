"""Offline qualification of the released Director, new package and registered Core.

The old installer is an unmodified export of the published 0.15.0 Git commit.
The candidate comes from a temporary main made from this checkout. Only the two
official HTTPS Git transport calls are routed to file://. GitHub publication
and any external actor invocation are separate release qualifications.
"""
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
import uuid
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
PUBLISHED = '05a11c609bf9ba0b94d5368dbc065d3f1cf7d650'
OLD_ARCHIVE = CORE / 'tests/fixtures/director-upgrade-0.15.0.tar.gz'
OLD_SHA256 = '1c14adc4e6199b7668ddbb123e4824b96cd2af724c9f89f0b1d0e83db53ffdfe'
UPSTREAM = 'https://github.com/strexet/skill-tree.git'
SOURCE_DIRS = ('common', 'config', 'domains', 'lib', 'src', 'templates')
CORE_ENTRY = '.agents/skills/skill-tree-add-pending-task/scripts/workflow-state.py'
DIRECTOR_ENTRY = '.agents/skills/skill-tree-director-setup/scripts/director-entry.py'
PROFILE = '.skill-tree/installation/profile.json'
MANAGER = '.skill-tree/installation/manager.js'
QUEUE = '.skill-tree/documents/future.md'
STATE = '.skill-tree/documents/future.json'
_spec = importlib.util.spec_from_file_location('git_hermetic_fixture', CORE/'tests/git-hermetic-fixture.py')
hermetic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hermetic)
# Every Git process, spawned or in-process, sees only this temporary identity and the null global config.
HOST = hermetic.Hermetic.temporary(prefix='director-upgrade-git-')
ENV = {**HOST.env, 'GIT_ALLOW_PROTOCOL':'file', 'PYTHONDONTWRITEBYTECODE':'1',
       'GIT_AUTHOR_NAME':'Qualification', 'GIT_AUTHOR_EMAIL':'qualification@example.invalid',
       'GIT_COMMITTER_NAME':'Qualification', 'GIT_COMMITTER_EMAIL':'qualification@example.invalid'}
NODE = shutil.which('node')


GIT_TRANSPORT = """import json, os, re, sys
args = sys.argv[1:]
url = 'https://github.com/strexet/skill-tree.git'
network = next((name for name in ('ls-remote','fetch','clone','pull','push') if name in args), None)
if network:
    with open(os.environ['UPGRADE_TRANSPORT_LOG'],'a') as log:
        print(json.dumps([network, 'offline' if os.environ.get('UPGRADE_NETWORK_DISABLED') else 'online']),file=log)
    tail = args[args.index(network):]
    allowed = (['ls-remote','--refs','--exit-code',url,'refs/heads/main'],
               ['fetch','--no-tags','--no-recurse-submodules','--depth=1','--filter=blob:none',url,'refs/heads/main'])
    blobs = (tail[:5]==['fetch','--no-tags','--no-recurse-submodules','--no-write-fetch-head',url]
             and len(tail)>5 and all(re.fullmatch('[a-f0-9]{40}',arg) for arg in tail[5:]))
    if os.environ.get('UPGRADE_NETWORK_DISABLED') or (tail not in allowed and not blobs):
        sys.exit('Unapproved Git network operation in offline qualification')
    args[args.index(url)] = os.environ['UPGRADE_TEST_REMOTE']
    os.environ['GIT_ALLOW_PROTOCOL'] = 'file'
os.execv(os.environ['UPGRADE_REAL_GIT'],['git',*args])
"""


NODE_INTERRUPTION = """import json, os, subprocess, sys
args = sys.argv[1:]
node = os.environ['UPGRADE_REAL_NODE']
if len(args) != 2 or args[0] != '-e' or 'nativeId' not in args[1]:
    os.execv(node,[node,*args])
payload = sys.stdin.buffer.read()
request = json.loads(payload)
if request.get('mode') == 'apply' and request.get('root') == os.environ['UPGRADE_CHILD']:
    with open(os.environ['UPGRADE_JOURNAL']) as journal:
        result = {key:step['status'] for key,step in json.load(journal)['steps'].items()}
    with open(os.environ['UPGRADE_MARKER'],'x') as marker:
        json.dump(result,marker)
    sys.exit('interrupted child boundary in the qualification fixture')
sys.exit(subprocess.run([node,*args],input=payload).returncode)
"""


def sha(value):
    return hashlib.sha256(value).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


def run(args, *, cwd=None, env=ENV, check=True, text=True):
    return hermetic.run(args, cwd=cwd, env=env, text=text, timeout=180, check=check)


def git(root, *args):
    return run(['git','-C',root,'-c','commit.gpgsign=false','-c',f'core.hooksPath={os.devnull}',*args]).stdout.strip()


def load(path):
    spec = importlib.util.spec_from_file_location('upgrade_qualification_source', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def declared_fixtures(resource_map):
    return {path for groups in resource_map.values() for files in groups.values()
            for path in files.values() if path.startswith('tests/fixtures/director/')}


def rebuild_released_fixture(output):
    """Run this test file with --rebuild-release-fixture in a clone containing PUBLISHED.

    Select the same source directories and declared Director fixtures that
    composer.sourceInputs takes, plus the old install CLI, license and version.
    Preserve regular-file executable bits. Sorted USTAR files, zero timestamps,
    numeric ownership and a filename-free gzip header make the digest reproducible.
    """
    repo = CORE.parent
    def original(*args):
        return run(['git','-C',repo,*args],text=False).stdout
    resource_map = json.loads(original('show', PUBLISHED + ':.skill-tree/config/resource-map.json'))
    sources = ['package.json','LICENSE','.skill-tree/bin/install.js',
               *('.skill-tree/'+name for name in SOURCE_DIRS),
               *('.skill-tree/'+name for name in sorted(declared_fixtures(resource_map)))]
    names = original('ls-tree','-r','--name-only',PUBLISHED,'--',*sources).decode().splitlines()
    with tarfile.open(fileobj=io.BytesIO(original('archive',PUBLISHED,'--',*sources))) as source:
        with output.open('wb') as stream, gzip.GzipFile(filename='',mode='wb',fileobj=stream,mtime=0,compresslevel=9) as encoded:
            with tarfile.open(mode='w',fileobj=encoded,format=tarfile.USTAR_FORMAT) as target:
                for name in sorted(names):
                    old = source.getmember(name)
                    if not old.isfile():
                        raise ValueError('The release fixture contains a non-file')
                    entry = tarfile.TarInfo(name)
                    entry.mode = 0o755 if old.mode & 0o111 else 0o644
                    entry.size = old.size
                    target.addfile(entry, source.extractfile(old))


def extract_released_fixture(destination):
    data = OLD_ARCHIVE.read_bytes()
    if sha(data) != OLD_SHA256:
        raise ValueError('The published 0.15.0 fixture digest differs from its independent pin')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        for member in archive:
            path = Path(member.name)
            if not member.isfile() or path.is_absolute() or '..' in path.parts:
                raise ValueError('The release fixture must contain only relative regular files')
            output = destination / path
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open('xb') as written:
                shutil.copyfileobj(archive.extractfile(member), written)
            output.chmod(member.mode)
    return destination / '.skill-tree'


def build_candidate(anchor, work, source, version, *, routes=None):
    """Stage an ordinary local Git main. Neither installed entry gets a patched helper."""
    tree = work / '.skill-tree'
    tree.mkdir(parents=True)
    for name in SOURCE_DIRS:
        shutil.copytree(source/name, tree/name, ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for relative in ['bin/install.js',*sorted(declared_fixtures(read(tree/'config/resource-map.json')))]:
        path = tree/relative
        path.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(source/relative,path)
    shutil.copyfile(CORE.parent/'LICENSE',work/'LICENSE')
    package = read(CORE.parent/'package.json')
    write_json(work/'package.json',{**package,'version':version})
    flavors = read(tree/'config/flavors.json')
    write_json(tree/'config/flavors.json',{**flavors,'release_version':version})
    if routes is not None:
        declared = read(tree/'config/release-migrations.json')
        write_json(tree/'config/release-migrations.json',{**declared,'routes':routes})
    git(work,'init','--quiet','-b','main')
    git(work,'add','.')
    git(work,'commit','--quiet','-m','Stage the complete local release source')
    revision = git(work,'rev-parse','HEAD')
    git(work,'config','uploadpack.allowFilter','true')
    git(work,'config','uploadpack.allowAnySHA1InWant','true')
    def file_transport(argv, cwd, *, timeout=120):
        allowed = (['ls-remote','--refs','--exit-code',UPSTREAM,'refs/heads/main'],
                   ['fetch','--no-tags','--no-recurse-submodules','--depth=1','--filter=blob:none',UPSTREAM,'refs/heads/main'])
        blobs = (argv[:5]==['fetch','--no-tags','--no-recurse-submodules','--no-write-fetch-head',UPSTREAM]
                 and len(argv)>5 and all(len(arg)==40 and all(c in '0123456789abcdef' for c in arg) for arg in argv[5:]))
        if argv not in allowed and not blobs:
            raise AssertionError(f'Unexpected official Git request {argv}')
        local = [work.as_uri() if arg == UPSTREAM else arg for arg in argv]
        return run(['git',*local],cwd=cwd).stdout.encode()
    independent = anchor / (work.name+'-approval.tar.gz')
    archive = anchor / (work.name+'.tar.gz')
    with patch.object(package_api := load(CORE/'common/scripts/director-release-package.py'),
                      '_transport',side_effect=file_transport), patch.dict(os.environ,ENV,clear=True):
        if package_api.discover_main() != revision:
            raise AssertionError('The official main transport returned a different revision')
        package_api.build_package(revision, independent)
        digest = sha(independent.read_bytes())
        package_api.build_package(revision, archive)
    if sha(archive.read_bytes()) != digest:
        raise AssertionError('The delivered release differs from the independently approved build')
    relative = '.skill-tree/common/scripts/director-release-package.py'
    pinned_script = run(['git','-C',work,'show',revision+':'+relative],text=False).stdout
    downloader = anchor/(work.name+'-bootstrap.py')
    shutil.copyfile(CORE/'common/scripts/director-release-package.py',downloader)
    if sha(downloader.read_bytes()) != sha(pinned_script):
        raise AssertionError('The standalone bootstrap differs from the pinned Git object')
    extracted = anchor / (work.name+'-extracted')
    run([sys.executable,'-I','-B',downloader,'unpack','--archive',archive,'--sha256',digest,
         '--revision',revision,'--destination',extracted])
    remote = anchor/(work.name+'-remote.git')
    run(['git','clone','--quiet','--bare','--no-local',work,remote])
    git(remote,'config','uploadpack.allowFilter','true')
    git(remote,'config','uploadpack.allowAnySHA1InWant','true')
    if (extracted/'.skill-tree/tests/fixtures/director-upgrade-0.15.0.tar.gz').exists():
        raise AssertionError('The historical qualification fixture entered the install payload')
    if not (extracted/'.skill-tree/bin/install.js').is_file():
        raise AssertionError('The extracted release lacks the owned installer')
    return {'package':str(archive),'revision':revision,'sha256':digest},extracted/'.skill-tree'


def snapshot_business(root):
    paths = [root/'.skill-tree/skill-tree.json',root/'.skill-tree/installation/plugins.json']
    for folder in ('documents','history','work-runs','artifacts','director','config','decisions',
                   'clarifications','run-evidence','invocations','installation/plugins'):
        directory = root/'.skill-tree'/folder
        if directory.is_dir():
            paths.extend(p for p in directory.rglob('*') if p.is_file() and not p.is_symlink())
    journals = (root/'.skill-tree/artifacts/director/package-updates',
                root/'.skill-tree/artifacts/director/package-update-reports')
    return {p.relative_to(root).as_posix():p.read_bytes() for p in paths
            if p.is_file() and not any(p.is_relative_to(j) for j in journals)}


def install_old(source, root, flavor=None):
    args = [NODE,source/'bin/install.js','--target',root,'--only','codex']
    if flavor:
        args += ['--project','--flavor',flavor,'--skills','skill-tree-add-pending-task']
    run(args)


class DirectorUpgradeQualification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = tempfile.TemporaryDirectory(prefix='director-upgrade-published-')
        cls.addClassCleanup(scratch.cleanup)
        cls.shared = Path(scratch.name).resolve()
        release = read(CORE.parent/'package.json')['version']
        cls.version = '0.15.1' if release == '0.15.0' else release
        cls.pin,cls.candidate = build_candidate(cls.shared,cls.shared/'new-main',CORE,cls.version)
        cls.remote = cls.shared/'new-main-remote.git'
        shutil.rmtree(cls.shared/'new-main')
        cls.bootstrap = cls.candidate/'common/scripts/director-package-update.py'

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix='director-upgrade-recipients-')
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.addCleanup(lambda: self.assertEqual(HOST.sentinel_hits(),[],'A decoy credential helper was invoked'))
        self.native_operations = {}
        tools = self.base/'commands'
        tools.mkdir()
        git_shim = tools/'git'
        transport = tools/'git-transport.py'
        transport.write_text(GIT_TRANSPORT)
        git_shim.write_text('#!/bin/sh\ncase " $* " in\n'
                            '*" ls-remote "*|*" fetch "*|*" push "*|*" pull "*|*" clone "*) '
                            'exec "$UPGRADE_PYTHON" "$UPGRADE_TRANSPORT" "$@" ;;\nesac\n'
                            'exec "$UPGRADE_REAL_GIT" "$@"\n')
        git_shim.chmod(0o755)
        self.env = {**ENV,'PATH':str(tools)+os.pathsep+ENV['PATH'],'UPGRADE_REAL_GIT':shutil.which('git'),
                    'UPGRADE_PYTHON':sys.executable,'UPGRADE_TRANSPORT':str(transport),
                    'UPGRADE_TEST_REMOTE':self.remote.as_uri(),'UPGRADE_TRANSPORT_LOG':str(self.base/'network.jsonl')}
        self.offline = {**self.env,'UPGRADE_NETWORK_DISABLED':'1'}

    def install_receivers(self, *, legacy=False):
        self.old = extract_released_fixture(self.base/'published')
        self.workspace = self.repository('workspace')
        self.child = self.repository('registered')
        self.origin = self.repository('upstream-owner')
        write_json(self.origin/'.skill-tree/config/repository.json',{'schema':1,'role':'source'})
        git(self.origin,'remote','set-url','origin',UPSTREAM)
        if legacy:
            self.director = self.workspace/'.skill-tree-director'
            self.director.mkdir()
            run([NODE,self.old/'bin/install.js','--project','--only','codex','--flavor','director','--target',self.director])
            write_json(self.director/'workspace.json',{'schema':1,'kind':'director-workspace',
                       'providers':['codex'],'setup_entry':DIRECTOR_ENTRY})
            launcher = self.workspace/'.agents/skills/skill-tree-director/SKILL.md'
            launcher.parent.mkdir(parents=True)
            shutil.copyfile(CORE/'tests/fixtures/director/legacy-workspace-launcher.md',launcher)
            self.invoke(self.director/DIRECTOR_ENTRY,'project-init',self.director)
        else:
            install_old(self.old,self.workspace)
            self.director = self.workspace/'.skill-tree/.director'
        self.setup = self.director/DIRECTOR_ENTRY
        self.assertTrue(self.setup.is_file())
        for project in (self.child,self.origin):
            install_old(self.old,project,'general')
        areas = []
        for record_id,role,project in [('child','product',self.child),('source','source-maintenance',self.origin)]:
            queue = self.core(project,'workspace-setup')['queue_id']
            areas.append({'id':record_id,'role':role,'checkout':str(project),'scope':'.',
                          'expected_queue_id':queue,'capabilities':['core-task'],
                          'interface':{'kind':'skill-tree','version':1},
                          'allowed_effects':['status','intake','install']})
        self.origin_queue = areas[1]['expected_queue_id']
        declaration = {'director_id':'qualification-director','areas':areas}
        preview = self.invoke(self.setup,'setup-preview',self.director,declaration)
        self.invoke(self.setup,'setup-apply',self.director,
                    {**declaration,'expected_preview_sha256':preview['preview_sha256']})
        self.pending = self.intake(self.child,'Preserve the historical task in the registered project')
        shutil.rmtree(self.old.parent)
        self.assertFalse(self.old.exists())

    def repository(self,name):
        root = self.base/name
        root.mkdir()
        git(root,'init','--quiet','-b','main')
        (root/'source.txt').write_text('Initial registered project source.\n')
        (root/QUEUE).parent.mkdir(parents=True)
        (root/QUEUE).write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n'
                               '## Prioritized Next Changes\n\n## Backlog\n')
        git(root,'add','source.txt',QUEUE)
        git(root,'commit','--quiet','-m','Establish the repository identity')
        git(root,'remote','add','origin',(self.base/(name+'-remote.git')).as_uri())
        return root

    def command(self,entry,operation,root,payload=None,*,env=None):
        command = [sys.executable,'-I','-B',entry,operation,root]
        if payload is not None:
            data = self.base/'request.json'
            write_json(data,payload)
            command += ['--input',data]
        return run(command,env=env or self.env,check=False)

    def invoke(self,entry,operation,root,payload=None,*,env=None):
        result = self.command(entry,operation,root,payload,env=env)
        self.assertEqual(result.returncode,0,hermetic.output(result))
        return json.loads(result.stdout)

    def core(self,root,operation,payload=None):
        return self.invoke(root/CORE_ENTRY,operation,root,payload)

    def intake(self,root,title):
        return self.core(root,'intake',{'title':title,'description':title+'.',
                                       'expected_behavior':title+'.'})['id']

    def promote(self,pending,*,dependent=False):
        label = 'Preserve the exclusive claim selected by the native controller.'
        check = {'id':'local-inspection','recipe_id':'static-inspection','criteria':[label],
                 'sources':['source.txt'],'parameters':{},'assertion':label,'timing':'immediate'}
        body = ('Goal:\n- '+label+'\n\nTouch:\n- source.txt\n\nValidation:\n```json\n'
                +json.dumps({'checks':[check]})+'\n```\n\nAcceptance:\n- '+label+'\n')
        base = {'key':'base','title':'Retain the native claim','priority':90,'body':body,'parent_pending_ids':[pending]}
        tasks = [base]
        if dependent:
            tasks.append({**base,'key':'later','title':'Check the retained result','priority':40,'depends_on':['@base']})
        return self.core(self.child,'process',{'selectors':[pending],
                    'dispositions':{pending:{'status':'promoted','reason':label}},'tasks':tasks})['created_ids']

    def preview(self,**changes):
        request = {**self.pin,'projects':['child'],**changes}
        response = self.invoke(self.bootstrap,'update-preview',self.director,request)
        self.assertEqual(response['status'],'prepared')
        self.assertEqual([r['id'] for r in response['recipients']],['director','child'])
        self.assertEqual(response['revision'],self.pin['revision'])
        for recipient in response['recipients']:
            uid = uuid.uuid5(uuid.NAMESPACE_URL,response['operation_id']+'/'+recipient['id'])
            self.native_operations[Path(recipient['root'])] = 'OP-'+str(uid)
        return {'operation_id':response['operation_id'],'seal':response['seal']}

    def update(self,operation,data,*,entry=None,env=None):
        return self.invoke(entry or self.bootstrap,'update-'+operation,self.director,data,env=env or self.offline)

    def business(self,root):
        files = snapshot_business(root)
        native = self.native_operations.get(root)
        if native:
            path = '.skill-tree/artifacts/setup-operations/'+native+'.json'
            if path in files:
                receipt = json.loads(files.pop(path))
                self.assertEqual(receipt['operation_id'],native)
                self.assertEqual(receipt['kind'],'install')
                self.assertRegex(receipt['request_sha256'],r'^[0-9a-f]{64}$')
        return files

    def verify_install(self, root, version):
        run([NODE,root/MANAGER,'--verify'])
        profile = read(root/PROFILE)
        self.assertEqual(profile['source_version'],version)
        self.assertEqual(profile['project_root'],str(root))
        return (root/PROFILE).read_bytes()

    def deny(self,operation,data,reason,*,entry=None,env=None):
        result = self.command(entry or self.bootstrap,'update-'+operation,self.director,data,env=env)
        self.assertEqual(result.returncode,2,hermetic.output(result))
        value = json.loads(result.stdout or result.stderr)
        self.assertFalse(value['ok'])
        self.assertRegex(value['error'],reason)
        return value

    def test_published_director_bootstraps_offline_then_preserves_late_work_on_rollback(self):
        self.install_receivers()
        origin = self.intake(self.child,'Keep the qualified dependency graph')
        first,second = self.promote(origin,dependent=True)
        defined = {task['id']:task for task in read(self.child/STATE)['tasks']}
        self.assertIn(first,defined[second]['depends_on'])
        evidence = self.child/'.skill-tree/history/previous-results/acceptance.json'
        write_json(evidence,{'task':first,'input_sha256':sha((self.child/'source.txt').read_bytes())})
        old = {}
        original = {}
        for root in (self.director,self.child,self.origin):
            old[root] = self.verify_install(root,'0.15.0')
            original[root] = self.business(root)
        unsupported = self.command(self.setup,'update-preview',self.director,{**self.pin,'projects':['child']})
        self.assertEqual(unsupported.returncode,2)
        self.assertIn('invalid choice',unsupported.stderr)
        self.assertFalse((self.director/'.skill-tree/installation/source/common/scripts/director-package-update.py').exists())
        local = run([NODE,self.director/MANAGER,'--refresh-profile','--dry-run'])
        self.assertEqual(json.loads(local.stdout)['changed'],[])
        order = self.preview()
        online = (self.base/'network.jsonl').read_bytes()
        self.assertIn(b'ls-remote',online)
        self.assertIn(b'fetch',online)
        for root in (self.director,self.child,self.origin):
            self.assertEqual((root/PROFILE).read_bytes(),old[root])
            self.assertEqual(self.business(root),original[root])
        rejected = self.deny('apply',{**order,'seal':'0'*64,'offline':True},'(?i)seal|preview|approved')
        self.assertFalse(rejected['ok'])
        applied = self.update('apply',{**order,'offline':True})
        self.assertEqual(applied['status'],'applied')
        self.assertTrue(applied['workspace']['verified'])
        self.assertEqual(set(read(self.director/PROFILE)['destinations']),
                         set(json.loads(old[self.director])['destinations']))
        for root in (self.director,self.child):
            self.verify_install(root,self.version)
            self.assertEqual(self.business(root),original[root])
        self.assertEqual((self.origin/PROFILE).read_bytes(),old[self.origin])
        installed = self.update('status',{'operation_id':order['operation_id']},entry=self.setup)
        self.assertEqual(installed['status'],'applied')
        self.assertEqual([x['status'] for x in installed['recipients']],['applied','applied'])
        unchanged = {root:(root/PROFILE).read_bytes() for root in (self.director,self.child)}
        self.assertEqual(self.update('apply',{**order,'offline':True},entry=self.setup)['status'],'applied')
        self.assertEqual(unchanged,{root:(root/PROFILE).read_bytes() for root in unchanged})
        late = self.intake(self.child,'Preserve an independently accepted later task')
        self.assertNotEqual(late,self.pending)
        before_rollback = self.business(self.child)
        restored = self.update('rollback',order,entry=self.setup)
        self.assertEqual(restored['status'],'rolled-back')
        self.assertEqual(self.update('rollback',order)['status'],'rolled-back')
        for root in (self.director,self.child):
            self.assertEqual(self.verify_install(root,'0.15.0'),old[root])
        self.assertEqual(self.business(self.child),before_rollback)
        self.assertEqual(self.business(self.origin),original[self.origin])
        self.assertEqual((self.base/'network.jsonl').read_bytes(),online)
        for task in (self.pending,late):
            self.assertIn(task,(self.child/QUEUE).read_text())

    def test_legacy_service_accepts_the_same_bootstrap(self):
        self.install_receivers(legacy=True)
        self.assertEqual(self.director,self.workspace/'.skill-tree-director')
        launcher = self.workspace/'.agents/skills/skill-tree-director/SKILL.md'
        before = (launcher.read_bytes(),(self.director/'workspace.json').read_bytes(),self.business(self.child))
        scripts = self.director/'.agents/skills/skill-tree-director-run/scripts'
        readers = [scripts/name for name in ('workflow-focus.py','workflow-review.py','workflow-usage.py')]
        self.assertEqual([path.name for path in readers if path.is_file()],['workflow-usage.py'])
        original = self.verify_install(self.director,'0.15.0')
        # A recognizable launcher with owner edits still fails the exact launcher check.
        edited = before[0]+b'\nLocal instructions.\n'
        launcher.write_bytes(edited)
        self.deny('preview',{**self.pin,'projects':['child']},'Director launcher conflicts')
        self.assertEqual(launcher.read_bytes(),edited)
        self.assertEqual((self.director/PROFILE).read_bytes(),original)
        self.assertEqual(self.business(self.child),before[2])
        launcher.write_bytes(before[0])
        order = self.preview()
        self.assertEqual(self.update('apply',{**order,'offline':True})['status'],'applied')
        self.verify_install(self.director,self.version)
        for reader in readers:
            self.assertEqual(reader.read_bytes(),(CORE/'common/scripts'/reader.name).read_bytes())
        self.assertEqual(self.update('status',{'operation_id':order['operation_id']},entry=self.setup)['status'],'applied')
        self.assertEqual(before,(launcher.read_bytes(),(self.director/'workspace.json').read_bytes(),self.business(self.child)))
        self.assertFalse((self.workspace/'.skill-tree/.director/workspace.json').exists())

    def test_owner_edits_wrong_project_and_native_worktree_hold_before_activation(self):
        self.install_receivers()
        wanted = {**self.pin,'projects':['child']}
        pinned = {r:(r/PROFILE).read_bytes() for r in (self.director,self.child)}
        initial = self.business(self.child)
        self.deny('preview',wanted,'(?i)release git|unavailable|canonical|remote',env=self.offline)
        self.deny('preview',{**wanted,'projects':['unregistered']},'(?i)registered|select|area')
        tampered = self.base/'changed.tar.gz'
        raw = Path(self.pin['package']).read_bytes()
        tampered.write_bytes(raw[:-1]+bytes([raw[-1] ^ 1]))
        self.deny('preview',{**wanted,'package':str(tampered)},'(?i)digest|sha-?256|integrity|archive|official')
        # A self-consistent alternate encoding carries the exact same public
        # files and manifest. Only the independently rebuilt official artifact
        # can distinguish both forms, including when the submitter knows the SHA.
        alternate = self.base/'alternate.tar.gz'
        body = gzip.decompress(raw)
        alternate.write_bytes(gzip.compress(body,compresslevel=1,mtime=1))
        submitted = sha(alternate.read_bytes())
        self.assertNotEqual(submitted,self.pin['sha256'])
        api = load(CORE/'common/scripts/director-release-package.py')
        receipt = api.unpack_package(alternate,submitted,self.pin['revision'],self.base/'alternate-source')
        self.assertEqual(receipt['revision'],self.pin['revision'])
        self.deny('preview',{**wanted,'package':str(alternate),'sha256':submitted},'(?i)official|canonical|reference')
        helper = self.child/CORE_ENTRY
        original = helper.read_bytes()
        helper.write_bytes(original+b'\n# locally maintained receiving text\n')
        owner_bytes = helper.read_bytes()
        self.deny('preview',wanted,'(?i)changed|modified|drift|owned|installation|conflict')
        self.assertEqual(helper.read_bytes(),owner_bytes)
        helper.write_bytes(original)
        nested = self.child/'overlapping-worktree'
        git(self.child,'worktree','add','--quiet','-b','owner/retained',nested,'HEAD')
        self.deny('preview',wanted,'(?i)worktree|overlap')
        self.assertEqual(git(nested,'rev-parse','--show-toplevel'),str(nested))
        git(self.child,'worktree','remove',str(nested))
        self.assertEqual(self.business(self.child),initial)
        self.assertEqual(pinned,{r:(r/PROFILE).read_bytes() for r in pinned})
        order = self.preview()
        queue = self.child/QUEUE
        historical = queue.read_bytes()
        rewritten = historical.replace(b'Preserve the historical task',b'Replace the historical task')
        self.assertNotEqual(rewritten,historical)
        queue.write_bytes(rewritten)
        self.deny('apply',{**order,'offline':True},'(?i)task|source|original|changed|queue|retain',env=self.offline)
        self.assertEqual(queue.read_bytes(),rewritten)
        queue.write_bytes(historical)
        incoming = self.repository('different-owner')
        parked = self.base/'original-child'
        self.child.rename(parked)
        incoming.rename(self.child)
        try:
            self.deny('apply',{**order,'offline':True},'(?i)owner|registr|queue|install|checkout|locator',env=self.offline)
            self.assertFalse((self.child/PROFILE).exists())
        finally:
            self.child.rename(incoming)
            parked.rename(self.child)
        self.assertEqual(pinned,{r:(r/PROFILE).read_bytes() for r in pinned})

    def test_mixed_already_current_core_keeps_its_generation_after_rollback(self):
        self.install_receivers()
        run([NODE,self.candidate/'bin/install.js','--project','--only','codex','--flavor','general',
             '--skills','skill-tree-add-pending-task','--target',self.child])
        current = self.verify_install(self.child,self.version)
        old = self.verify_install(self.director,'0.15.0')
        tasks = self.business(self.child)
        order = self.preview()
        self.assertEqual(self.update('apply',{**order,'offline':True})['status'],'applied')
        self.verify_install(self.director,self.version)
        self.assertEqual(self.update('rollback',order,entry=self.setup)['status'],'rolled-back')
        self.assertEqual(self.verify_install(self.director,'0.15.0'),old)
        self.assertEqual(self.verify_install(self.child,self.version),current)
        self.assertEqual(self.business(self.child),tasks)


    def interrupt_child(self, order):
        # The real coordinator has durably advanced Director before its native
        # operation reaches the second installer. Only that child process fails.
        shim = self.base/'commands/node'
        shim.write_text('#!'+sys.executable+'\n'+NODE_INTERRUPTION)
        shim.chmod(0o755)
        marker = self.base/'interruption.json'
        env = {**self.offline,'UPGRADE_REAL_NODE':NODE,'UPGRADE_CHILD':str(self.child),
               'UPGRADE_MARKER':str(marker),'UPGRADE_JOURNAL':str(
                   self.director/'.skill-tree/artifacts/director/package-updates'/order['operation_id']/'journal.json')}
        failed = self.deny('apply',{**order,'offline':True},'interrupted child boundary',env=env)
        shim.unlink()
        self.assertEqual(read(marker),{'director':'applied','child':'applying'})
        self.assertEqual(failed['recipient'],'child')
        self.assertEqual(failed['status'],'applying')
        self.assertEqual([x['status'] for x in failed['recipients']],['applied','applying'])
        self.verify_install(self.director,self.version)
        self.verify_install(self.child,'0.15.0')
        return failed['failures'][-1]['occurrence_id']

    def test_interrupted_child_resumes_and_preserves_a_report_for_the_original_queue(self):
        self.install_receivers()
        order = self.preview()
        goal = self.business(self.child)
        origin = self.business(self.origin)
        occurrence = self.interrupt_child(order)
        self.assertEqual(self.business(self.child),goal)
        query = {'operation_id':order['operation_id'],'occurrence_id':occurrence}
        queued = self.update('report',query,entry=self.setup)
        self.assertEqual(queued['status'],'queued')
        self.assertEqual(queued['occurrence_id'],occurrence)
        wrong_owner = self.update('report',{**query,'original':{'path':str(self.origin),'queue_id':self.origin_queue}})
        self.assertEqual(wrong_owner['status'],'queued')
        self.assertEqual(wrong_owner['occurrence_id'],occurrence)
        self.assertEqual(self.business(self.origin),origin)
        after = self.update('apply',{**order,'offline':True},entry=self.setup)
        self.assertEqual(after['status'],'applied')
        self.assertEqual([x['status'] for x in after['recipients']],['applied','applied'])
        self.verify_install(self.child,self.version)
        self.assertEqual(self.business(self.child),goal)

    def test_partial_rollback_keeps_new_native_intake_and_original_generations(self):
        self.install_receivers()
        before = {root:(root/PROFILE).read_bytes() for root in (self.director,self.child)}
        order = self.preview()
        self.interrupt_child(order)
        late = self.intake(self.child,'Retain the task created between component updates')
        wanted = self.business(self.child)
        self.assertIn(late,(self.child/QUEUE).read_text())
        result = self.update('rollback',order,entry=self.setup)
        self.assertEqual(result['status'],'rolled-back')
        self.assertEqual([x['status'] for x in result['recipients']],['rolled-back','rolled-back'])
        for root,previous in before.items():
            self.assertEqual(self.verify_install(root,'0.15.0'),previous)
        self.assertEqual(self.business(self.child),wanted)

    def test_active_controller_claim_and_receiving_worktree_are_preserved(self):
        self.install_receivers()
        selected = self.promote(self.pending)[0]
        worktree = self.base/'active-worktree'
        data = self.base/'controller.json'
        write_json(data,{'local_base':True,'local_base_authorization':'Isolated offline qualification',
                         'base_branch':'main','branch':'test/active-upgrade','worktree':str(worktree)})
        result = run([sys.executable,'-I','-B',self.child/CORE_ENTRY,'start',self.child,'--id',selected,'--input',data])
        controller = json.loads(result.stdout)
        self.assertEqual(controller['id'],read(self.child/STATE)['run_registry']['claims'][selected])
        before = self.business(self.child)
        locator = self.child/'.git/skill-tree-runtime.json'
        native = (locator.read_bytes(),git(worktree,'rev-parse','HEAD'),(self.director/PROFILE).read_bytes())
        self.deny('preview',{**self.pin,'projects':['child']},'(?i)worktree|claim|active')
        self.assertEqual(self.business(self.child),before)
        self.assertEqual(native,(locator.read_bytes(),git(worktree,'rev-parse','HEAD'),(self.director/PROFILE).read_bytes()))

    def test_missing_migration_downgrade_and_changed_main_keep_the_installed_generation(self):
        self.install_receivers()
        profiles = {r:(r/PROFILE).read_bytes() for r in (self.director,self.child)}
        business = self.business(self.child)
        order = self.preview()
        for name,version,routes,message in [('missing',self.version,{},'(?i)migration'),
                                             ('older','0.14.9',{'0.15.0':['owned-installer-refresh']},'(?i)downgrade')]:
            with self.subTest(candidate=name):
                seed = self.base/name
                pin,_ = build_candidate(self.base,seed,CORE,version,routes=routes)
                shutil.rmtree(seed)
                env = {**self.env,'UPGRADE_TEST_REMOTE':(self.base/(name+'-remote.git')).as_uri()}
                self.deny('preview',{**pin,'projects':['child']},message,env=env)
        self.deny('apply',order,'(?i)main.*changed',env=env)
        self.assertEqual(profiles,{r:(r/PROFILE).read_bytes() for r in profiles})
        self.assertEqual(self.business(self.child),business)


    def test_dedicated_layout_menu_recovers_a_killed_activation_from_the_missing_profile(self):
        self.install_receivers()
        self.assertEqual(self.director,self.workspace/'.skill-tree/.director')
        old = {root:(root/PROFILE).read_bytes() for root in (self.director,self.child)}
        order = self.preview()
        # The node shim kills the Director activation after the profile moves to its backup.
        seam = ("const rename=fs.renameSync;fs.renameSync=function(from,to){const result=rename.apply(this,arguments);"
                "if(mode==='apply'&&root===request.observation.coordinator&&from===profilePath)"
                "process.kill(process.pid,'SIGKILL');return result;};")
        shim = self.base/'commands/node'
        shim.write_text('#!'+sys.executable+'\n'+(
            'import json, os, sys\n'
            'args = sys.argv[1:]\n'
            "node = os.environ['UPGRADE_REAL_NODE']\n"
            "if len(args) == 2 and args[0] == '-e' and 'nativeId' in args[1]:\n"
            "    start = 'try {process.stdout.write(JSON.stringify(run()));}'\n"
            "    assert args[1].count(start) == 1\n"
            "    args[1] = args[1].replace(start, os.environ['UPGRADE_SEAM'] + start)\n"
            'os.execv(node, [node, *args])\n'))
        shim.chmod(0o755)
        killed = {**self.offline,'UPGRADE_REAL_NODE':NODE,'UPGRADE_SEAM':seam}
        self.deny('apply',{**order,'offline':True},'did not acknowledge',env=killed)
        shim.unlink()
        self.assertFalse((self.director/PROFILE).exists())
        before = snapshot_business(self.director)
        held = self.command(self.setup,'project-menu',self.director,env=self.offline)
        self.assertEqual(held.returncode,2,hermetic.output(held))
        prerequisite = json.loads(held.stdout)['prerequisite']
        self.assertEqual((prerequisite['kind'],prerequisite['operation_id'],prerequisite['status']),
                         ('director-package-update-recovery',order['operation_id'],'applying'))
        self.assertEqual(snapshot_business(self.director),before)
        def recover(name, extra=None):
            command = prerequisite['commands'][name]
            data = self.base/'recovery.json'
            write_json(data,{**command['input'],**(extra or {})})
            result = run([*command['argv'],'--input',data],env=self.offline,check=False)
            self.assertEqual(result.returncode,0,hermetic.output(result))
            return json.loads(result.stdout)
        status = recover('status')
        self.assertEqual((status['status'],status['seal']),('applying',order['seal']))
        self.assertEqual([x['status'] for x in status['recipients']],['applying','prepared'])
        resumed = recover('apply',{'offline':True})
        self.assertEqual(resumed['status'],'applied')
        self.verify_install(self.director,self.version)
        self.verify_install(self.child,self.version)
        late = self.intake(self.child,'Preserve the task captured after the recovered activation')
        business = self.business(self.child)
        restored = recover('rollback')
        self.assertEqual(restored['status'],'rolled-back')
        for root,previous in old.items():
            self.assertEqual(self.verify_install(root,'0.15.0'),previous)
        self.assertEqual(self.business(self.child),business)
        self.assertIn(late,(self.child/QUEUE).read_text())

if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--rebuild-release-fixture':
        rebuild_released_fixture(Path(sys.argv[2]))
    else:
        unittest.main()
