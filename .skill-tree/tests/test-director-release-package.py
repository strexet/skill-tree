"""Verify release source selection, reproducibility and standalone offline installation."""
from contextlib import redirect_stdout
import gzip
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import uuid

CORE = Path(__file__).resolve().parents[1]
SCRIPT = CORE/'common/scripts/director-release-package.py'
spec = importlib.util.spec_from_file_location('release_package', SCRIPT)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
spec = importlib.util.spec_from_file_location('git_hermetic_fixture', CORE/'tests/git-hermetic-fixture.py')
hermetic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hermetic)
# Every Git process of these tests, in-process or spawned, sees only this temporary identity.
HOST = hermetic.Hermetic.temporary(prefix='release-package-git-')


def run(argv, cwd, env=None, **options):
    # A fixture commit or fetch must finish before the next clone or cleanup.
    # A background repack can move loose objects during these operations.
    if argv[:1] == ['git'] and hermetic.git_subcommand(argv) in ('commit', 'fetch', 'push'):
        argv = ['git', '-c', 'maintenance.auto=false', *argv[1:]]
    return hermetic.run(argv,cwd=cwd,env=HOST.env if env is None else env,timeout=60,**options).stdout


def git(cwd,*args):
    return run(['git',*args],cwd).decode().strip()


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        isolated = patch.dict(os.environ,HOST.env,clear=True)
        isolated.start()
        cls.addClassCleanup(isolated.stop)
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        home = Path(cls.temp.name).resolve()
        source = home/'original-checkout'
        source.mkdir()
        # The production composer defines the maintenance inputs (including only
        # the named Director fixtures). Compare that independent inventory to the archive.
        script = "process.stdout.write(JSON.stringify(require(process.argv[1]).sourceInputs(process.argv[2])))"
        cls.inputs = json.loads(run(['node','-e',script,str(CORE/'lib/composer.js'),str(CORE)],home))
        for name in set(release.ROOT_FILES) | {'.skill-tree/'+p for p in cls.inputs}:
            target = source/name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(CORE.parent/name,target)
        cls.version = json.loads((source/'package.json').read_bytes())['version']
        for name in ('.env','.skill-tree/history/operator.json','.skill-tree/installation/profile.json',
                     '.skill-tree/tests/fixtures/director/unreferenced.json','.skill-tree/tests/fixtures/director-upgrade-0.15.0.tar.gz'):
            target = source/name
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(b'private fixture bytes')
        git(source,'init','-b','main')
        git(source,'config','user.email','fixture@example.invalid')
        git(source,'config','user.name','Release fixture')
        git(source,'add','-f','.')
        git(source,'-c','commit.gpgSign=false','commit','-m','Publish the original fixture release')
        cls.revision = git(source,'rev-parse','HEAD')
        git(source,'checkout','-b','changed')
        (source/'.skill-tree/src/init-rules/skill-tree-skills.md').write_text('Changed source generation.\n')
        git(source,'add','-u')
        git(source,'-c','commit.gpgSign=false','commit','-m','Move the official fixture main')
        cls.changed = git(source,'rev-parse','HEAD')
        git(source,'checkout','main')
        cls.upstream = home/'upstream.git'
        git(home,'clone','--bare',str(source),str(cls.upstream))
        shutil.rmtree(source)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.remote = self.root/'official.git'
        git(self.root,'clone','--bare','--no-hardlinks',str(self.upstream),str(self.remote))
        self.output = self.root/'skill-tree.tar.gz'
        self.requests = []

        git(self.remote,'config','uploadpack.allowFilter','true')
        git(self.remote,'config','uploadpack.allowAnySHA1InWant','true')
        def exchange(args,cwd,*,timeout=120):
            self.assertEqual(args.count(release.REPOSITORY),1)
            if '--no-write-fetch-head' in args:
                objects=args[args.index(release.REPOSITORY)+1:]
                self.assertTrue(objects)
                for oid in objects:
                    self.assertRegex(oid,'^[0-9a-f]{40}$')
                self.requests.append('blobs')
            else:
                self.assertEqual(args[-1],release.REF)
                if args[0]=='fetch':
                    self.assertIn('--filter=blob:none',args)
                self.requests.append(args[0])
            return run(['git',*[self.remote.as_uri() if arg==release.REPOSITORY else arg for arg in args]],cwd)

        self.exchange = exchange
        patcher = patch.object(release,'_transport',side_effect=exchange)
        self.transport = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.assertEqual(HOST.sentinel_hits(),[],'A decoy credential helper was invoked'))

    def build(self):
        return release.build_package(self.revision,self.output)

    def test_network_budget_and_offline_object_reads(self):
        for limit in (False,0,901,1.5,'100'):
            with self.assertRaises(release.PackageError):
                release.discover_main(fetch_timeout_seconds=limit)
        self.assertEqual(release.fetch_timeout(900),900)
        with patch.object(release,'_authentication',return_value=[]), patch.object(
                release.subprocess,'run',side_effect=release.subprocess.TimeoutExpired('fixture',37)) as invoke:
            with self.assertRaisesRegex(release.PackageError,'fetch timed out after .*limit 37s.*fetch_timeout_seconds'):
                release._git(['fetch'],self.root,network=True,timeout=37)
            self.assertEqual(invoke.call_args.kwargs['timeout'],37)
            with self.assertRaises(release.PackageError):
                release._git(['cat-file'],self.root)
            env=invoke.call_args.kwargs['env']
            self.assertEqual(env['GIT_NO_LAZY_FETCH'],'1')
            self.assertEqual(env['GIT_ALLOW_PROTOCOL'],'')
            self.assertEqual(invoke.call_args.kwargs['timeout'],120)

    def test_failures_identify_the_step_without_forwarding_credentials(self):
        process = release.subprocess
        for error in (process.TimeoutExpired('secret',10,output=b'secret'),OSError('secret')):
            with patch.object(process,'run',side_effect=error):
                with self.assertRaisesRegex(release.PackageError,'Git config .* after .*limit 10s.*Retry') as raised:
                    release._git(['fetch'],self.root,network=True)
                self.assertNotIn('secret',str(raised.exception))
        for code,stderr,reason in [(128,b'secret','failed'),(0,b'filtering not recognized secret','refused')]:
            response = process.CompletedProcess(['secret'],code,b'secret',stderr)
            with patch.object(release,'_authentication',return_value=[]), patch.object(process,'run',return_value=response):
                with self.assertRaisesRegex(release.PackageError,f'fetch {reason}.* after .*limit 37s.*Retry') as raised:
                    release._git(['fetch','--filter=blob:none'],self.root,network=True,timeout=37)
                self.assertNotIn('secret',str(raised.exception))

    def test_unselected_blob_stays_absent_and_corruption_blocks_publication(self):
        real=release._git
        def tamper(args,cwd,*rest,**kwargs):
            if args[:2]==['cat-file','--batch']:
                excluded=real(['rev-parse',self.revision+':.env'],cwd).decode().strip()
                with self.assertRaises(release.PackageError):
                    real(['cat-file','-e',excluded],cwd)
                raw=real(args,cwd,*rest,**kwargs)
                return raw[:-2]+bytes([raw[-2]^1])+raw[-1:]
            return real(args,cwd,*rest,**kwargs)
        with patch.object(release,'_git',side_effect=tamper), self.assertRaisesRegex(release.PackageError,'blob verification failed'):
            self.build()
        self.assertFalse(self.output.exists())

    def test_reproducible_complete_source_and_real_offline_installers(self):
        self.assertEqual(release.discover_main(),self.revision)
        first = self.build()
        other = self.root/'again.tar.gz'
        captured=io.StringIO()
        with patch.object(sys,'argv',[str(SCRIPT),'build','--revision',self.revision,'--output',str(other)]), redirect_stdout(captured):
            self.assertEqual(release.main(),0)
        self.assertEqual(first,json.loads(captured.getvalue()))
        self.assertEqual(self.output.read_bytes(),other.read_bytes())
        self.assertGreaterEqual(self.requests.count('blobs'),4)
        self.assertEqual([x for x in self.requests if x!='blobs'],['ls-remote','ls-remote','fetch','ls-remote','ls-remote','fetch','ls-remote'])
        with tarfile.open(self.output) as tar:
            manifest = json.load(tar.extractfile(release.MANIFEST))
            expected = release.ROOT_FILES | {'.skill-tree/'+p for p in self.inputs}
            self.assertEqual(set(manifest['files']),expected)
            self.assertEqual(set(tar.getnames()),expected|{release.MANIFEST})
            for name,digest in self.inputs.items():
                self.assertEqual(manifest['files']['.skill-tree/'+name]['sha256'],digest)
        self.assertEqual(first['version'],self.version)
        shutil.rmtree(self.remote)
        bootstrap = self.root/'standalone.py'
        shutil.copyfile(SCRIPT,bootstrap)
        dest = self.root/'unpacked'
        result = json.loads(run([sys.executable,'-I','-B',bootstrap,'unpack','--archive',self.output,
                                 '--sha256',first['sha256'],'--revision',self.revision,'--destination',dest],
                                self.root,env={'PATH':'','PYTHONDONTWRITEBYTECODE':'1'}))
        self.assertEqual(result['migrations']['routes'][self.version],['owned-installer-refresh'])
        self.assertEqual(result['manifest_sha256'],first['manifest_sha256'])
        env={**HOST.env,'GIT_ALLOW_PROTOCOL':'file','HTTP_PROXY':'http://127.0.0.1:1','HTTPS_PROXY':'http://127.0.0.1:1'}
        for flavor,skill in [('general','skill-tree-add-pending-task'),('director','skill-tree-director-install')]:
            target=self.root/flavor
            target.mkdir()
            run(['node',dest/'.skill-tree/bin/install.js','--project','--only','codex','--flavor',flavor,
                 '--skills',skill,'--target',target],self.root,env=env)
            profile=json.loads((target/'.skill-tree/installation/profile.json').read_bytes())
            self.assertEqual(profile['source_version'],self.version)
            self.assertEqual(profile['flavor'],flavor)
            self.assertTrue((target/'.agents/skills'/skill/'SKILL.md').is_file())
        shutil.rmtree(dest)
        for target in [self.root/'general',self.root/'director']:
            run(['node',target/'.skill-tree/installation/manager.js','--verify'],self.root,env=env)

    def test_changed_main_is_rejected_before_publication(self):
        with self.assertRaisesRegex(release.PackageError,'changed before'):
            release.build_package(self.changed,self.output)
        self.assertFalse(self.output.exists())
        for at in ('fetch','after-fetch'):
            with self.subTest(at=at):
                git(self.remote,'update-ref',release.REF,self.revision)
                def changing(args,cwd,*,timeout=120):
                    if at=='fetch' and args[0]=='fetch':
                        git(self.remote,'update-ref',release.REF,self.changed)
                    value=self.exchange(args,cwd)
                    if at=='after-fetch' and args[0]=='fetch':
                        git(self.remote,'update-ref',release.REF,self.changed)
                    return value
                self.transport.side_effect=changing
                with self.assertRaisesRegex(release.PackageError,'main changed'):
                    self.build()
                self.assertFalse(self.output.exists())

    def test_invalid_committed_source_is_rejected_before_publication(self):
        work=self.root/'publish'
        git(self.root,'clone',str(self.remote),str(work))
        git(work,'config','user.email','fixture@example.invalid')
        git(work,'config','user.name','Release fixture')
        for case in ('missing-migrations','mismatched-version','unmapped-resource','symlink'):
            with self.subTest(case=case):
                git(work,'reset','--hard',self.revision)
                if case=='missing-migrations':
                    (work/release.MIGRATIONS).unlink()
                elif case=='mismatched-version':
                    path=work/'package.json'
                    pkg=json.loads(path.read_bytes());pkg['version']='9.8.7'
                    path.write_bytes(release.json_bytes(pkg))
                elif case=='unmapped-resource':
                    (work/next(p for p in ('.skill-tree/'+s for s in self.inputs) if p.startswith(release.FIXTURES))).unlink()
                else:
                    path=work/'.skill-tree/lib/unsafe-link'
                    path.symlink_to(work/'.env')
                git(work,'add','-A')
                git(work,'-c','commit.gpgSign=false','commit','-m',case)
                revision=git(work,'rev-parse','HEAD')
                git(work,'push','--force','origin','HEAD:main')
                with self.assertRaises(release.PackageError):
                    release.build_package(revision,self.output)
                self.assertFalse(self.output.exists())

    def test_absent_approval_foreign_revision_and_changed_output_have_no_effect(self):
        built=self.build()
        dest=self.root/'target'
        for digest,revision in [(None,self.revision),(built['sha256'],None),('0'*64,self.revision),(built['sha256'],self.changed)]:
            with self.subTest(digest=digest,revision=revision):
                with self.assertRaises(release.PackageError):
                    release.unpack_package(self.output,digest,revision,dest)
                self.assertFalse(dest.exists())
        altered=self.output.read_bytes()+b'changed'
        self.output.write_bytes(altered)
        with self.assertRaisesRegex(release.PackageError,'SHA-256'):
            release.unpack_package(self.output,built['sha256'],self.revision,dest)
        with self.assertRaisesRegex(release.PackageError,'already exists'):
            self.build()
        self.assertEqual(self.output.read_bytes(),altered)
        self.assertFalse(dest.exists())

    def test_resealed_broken_inventory_paths_migrations_and_members_fail_closed(self):
        self.build()
        with tarfile.open(self.output) as tar:
            entries={e.name:(e.mode,tar.extractfile(e).read()) for e in tar}
        _,raw=entries.pop(release.MANIFEST)
        original=json.loads(raw)
        def extra(tar, name, kind, value=b'bad'):
            info=tarfile.TarInfo(name)
            info.type,info.size=kind,len(value)
            tar.addfile(info,io.BytesIO(value))
        for case in ('omitted','changed','migration','missing-migration','foreign-file','duplicate','traversal','link','trailing'):
            with self.subTest(case=case):
                files=dict(entries)
                if case=='omitted':del files['LICENSE']
                if case=='changed':files[release.CORE+'bin/install.js']=(0o755,b'changed bytes')
                if case=='migration':
                    bad={'schema':1,'same_version':['external-command'],'routes':{}}
                    files[release.MIGRATIONS]=(0o644,release.json_bytes(bad))
                if case=='missing-migration':del files[release.MIGRATIONS]
                if case=='foreign-file':files['.skill-tree/history/operator.json']=(0o644,b'private')
                if case in ('duplicate','traversal','link'):
                    plain=io.BytesIO(release._tar(original,files))
                    with tarfile.open(fileobj=plain,mode='a:') as tar:
                        name={'duplicate':'LICENSE','traversal':'../outside','link':'.skill-tree/lib/unsafe'}[case]
                        extra(tar,name,tarfile.SYMTYPE if case=='link' else tarfile.REGTYPE)
                    data=gzip.compress(plain.getvalue())
                else:
                    plain=release._tar(original,files)+(b'undeclared' if case=='trailing' else b'')
                    data=gzip.compress(plain)
                self.output.write_bytes(data)
                with self.assertRaises(release.PackageError):
                    release.unpack_package(self.output,release.checksum(data),self.revision,self.root/'target')
                self.assertFalse((self.root/'target').exists())
                self.assertFalse((self.root/'outside').exists())

    def test_concurrent_destination_is_preserved(self):
        built=self.build()
        target=self.root/'target'
        publish=release._publish_directory
        def intervening(stage,dest):
            dest.mkdir()
            publish(stage,dest)
        with patch.object(release,'_publish_directory',side_effect=intervening):
            with self.assertRaises(FileExistsError):
                release.unpack_package(self.output,built['sha256'],self.revision,target)
        self.assertEqual(list(target.iterdir()),[])
        self.assertFalse(list(self.root.glob('.skill-tree-unpack-*')))

    def test_ambient_rewrites_do_not_redirect_canonical_https(self):
        host=hermetic.Hermetic(self.root,'[url "file:///unrelated/"]\n insteadOf = https://github.com/\n'
            '[credential "https://github.com/strexet/skill-tree.git"]\n'
            ' helper = "!f() { echo username=fixture; echo password=fixture; }; f"\n'
            '[http "https://github.com/"]\n extraHeader = Authorization: Basic fixture\n'
            '[http "https://unrelated.invalid/"]\n extraHeader = Authorization: Basic unrelated\n')
        with patch.dict(os.environ,{**host.env,'GIT_SSL_NO_VERIFY':'1'},clear=True):
            observed=release._git(['ls-remote','--get-url',release.REPOSITORY],self.remote,network=True)
            picked=release._authentication(self.remote)
            credential=release._git(['credential','fill'],self.remote,
                b'protocol=https\nhost=github.com\npath=strexet/skill-tree.git\n\n',network=True)
        self.assertEqual(observed.decode().strip(),release.REPOSITORY)
        self.assertTrue(b'username=fixture' in credential, 'The fixture credential helper was not selected')
        self.assertTrue(('http.https://github.com/.extraheader','Authorization: Basic fixture') in picked,
                        'The canonical fixture authorization setting was not selected')
        self.assertFalse(any('unrelated' in value for _,value in picked),
                         'An unrelated fixture authorization setting was selected')
        self.assertEqual(host.sentinel_hits(),[],'A decoy credential helper was invoked')

    def test_valueless_credential_keys_reach_transport_as_git_reads_them(self):
        """With an isolated Git configuration, a valueless boolean credential key reaches the release
        transport as true, a valueless string key is skipped, an explicit empty helper value stays empty,
        and no real credential helper or user configuration is read."""
        host=hermetic.Hermetic(self.root,'[credential]\n useHttpPath\n helper\n'
            '[credential "https://github.com/"]\n helper =\n sanitizePrompt\n username\n')
        with patch.dict(os.environ,host.env,clear=True):
            picked=release._authentication(self.remote)
            seen=[]
            real=subprocess.run
            def capture(cmd,**options):
                if cmd[:3]==['git','-c','http.followRedirects=false']:
                    seen.append(options['env'])
                return real(cmd,**options)
            with patch.object(release.subprocess,'run',side_effect=capture):
                read=release._git(['config','--type=bool','--get','credential.usehttppath'],self.remote,network=True)
        self.assertEqual(picked,[('credential.helper',''),('credential.usehttppath','true'),('credential.https://github.com/.helper',''),
                                 ('credential.https://github.com/.sanitizeprompt','true')])
        env=seen[0]
        passed=[(env['GIT_CONFIG_KEY_'+str(i)],env['GIT_CONFIG_VALUE_'+str(i)]) for i in range(int(env['GIT_CONFIG_COUNT']))]
        self.assertEqual(passed,picked)
        self.assertEqual(read,b'true\n')
        self.assertEqual((env['GIT_CONFIG_GLOBAL'],env['GIT_CONFIG_NOSYSTEM'],env['HOME']),(os.devnull,'1',host.env['HOME']))
        self.assertEqual(host.sentinel_hits(),[])


    def test_hermetic_git_reads_only_the_fixture_credential_configuration(self):
        """Under the builder Git reports exactly the fixture helper list and the release reader takes only
        fixture keys; the same controls fail when the builder is bypassed, still with synthetic helpers only."""
        helper='!f() { echo username=fixture; echo password=fixture; }; f'
        host=hermetic.Hermetic(self.root,'[credential]\n\thelper = "'+helper+'"\n'
                               '[http "https://github.com/"]\n\textraHeader = Authorization: Basic fixture\n')
        fixture_helpers=[('global',''),('global',helper)]
        fixture_keys=[('credential.helper',''),('credential.helper',helper),
                      ('http.https://github.com/.extraheader','Authorization: Basic fixture')]
        def controls(env):
            with patch.dict(os.environ,env,clear=True):
                picked=release._authentication(self.remote)
            return host.helpers(self.remote,env)==fixture_helpers, picked==fixture_keys
        self.assertEqual(controls(host.env),(True,True))
        self.assertEqual(host.sentinel_hits(),[])
        bypassed=host.bypassed()
        observed=host.helpers(self.remote,bypassed)
        self.assertTrue(observed and {value for _,value in observed}<=set(host.decoys.values())|{''},
                        'The bypass control must see only the synthetic decoy helpers')
        self.assertEqual(controls(bypassed),(False,False))
        failed=host.git('credential','fill',cwd=self.remote,env=bypassed,input=b'protocol=https\nhost=fixture.invalid\n\n',check=False)
        self.assertNotEqual(failed.returncode,0)
        self.assertEqual(host.sentinel_hits(),['decoy-home','decoy-xdg'])

    def test_redaction_removes_credentials_and_bounds_diagnostics(self):
        token='ghp_'+'A1b2C3d4'*4
        text=('kept line\npassword=hunter2\nAuthorization: Basic Zml4dHVyZQ==\n'
              'remote https://fixture:secret@example.invalid/repo.git\nusing '+token+'\n'
              'opaque Zm9vYmFyQmF6UXV4MTIzNDU2Nzg5MDEyMzQ1Njc4OTA\ncommit '+'0123456789abcdef'*2+'01234567\n')
        cleaned=hermetic.redact(text)
        for secret in ('hunter2','Zml4dHVyZQ','fixture:secret',token,'Zm9vYmFyQmF6UXV4'):
            self.assertNotIn(secret,cleaned)
        self.assertIn('kept line',cleaned)
        self.assertIn('https://[redacted]@example.invalid/repo.git',cleaned)
        self.assertIn('0123456789abcdef'*2+'01234567',cleaned)
        self.assertLessEqual(len(hermetic.redact('x'*10000)),hermetic.TAIL+3)

    def test_synthetic_password_never_reaches_assertions_or_git_diagnostics(self):
        marker='ST-SYNTHETIC-'+uuid.uuid4().hex
        host=hermetic.Hermetic(self.root,'[credential]\n\thelper = "!f() { echo password='+marker+' >&2; '
                               'echo leaked '+marker+' >&2; exit 1; }; f"\n')
        repo=self.root/'diagnostics'
        host.git('init','-q',str(repo))
        messages=[]
        def failing(argv,**options):
            try:
                host.run(argv,cwd=repo,**options)
            except AssertionError as error:
                messages.append(str(error))
                raise
        class Nested(unittest.TestCase):
            def test_credential_bearing_git(self):
                failing(['git','credential','fill'],input=b'protocol=https\nhost=fixture.invalid\n\n')
            def test_ordinary_git(self):
                failing(['git','checkout','password='+marker,'https://fixture:'+marker+'@fixture.invalid/x'])
            def test_assertion_message(self):
                result=host.git('checkout','https://fixture:'+marker+'@fixture.invalid/x',cwd=repo,check=False)
                self.assertEqual(result.returncode,0,hermetic.output(result))
        stream=io.StringIO()
        outcome=unittest.TextTestRunner(stream=stream,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Nested))
        self.assertEqual((outcome.testsRun,len(outcome.failures),len(outcome.errors)),(3,3,0))
        self.assertEqual(len(messages),2)
        self.assertIn('output withheld',messages[0]+messages[1])
        report=stream.getvalue()
        self.assertIn('[redacted]@fixture.invalid',report)
        for text in (report,*messages):
            self.assertNotIn(marker,text)
        self.assertEqual(host.sentinel_hits(),[])


if __name__ == '__main__':
    unittest.main()
