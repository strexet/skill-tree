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

CORE = Path(__file__).resolve().parents[1]
SCRIPT = CORE/'common/scripts/director-release-package.py'
spec = importlib.util.spec_from_file_location('release_package', SCRIPT)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def run(argv, cwd, **options):
    p = subprocess.run(argv,cwd=cwd,capture_output=True,timeout=60,**options)
    if p.returncode:
        raise AssertionError((p.stdout+p.stderr).decode(errors='replace')[-1600:])
    return p.stdout


def git(cwd,*args):
    return run(['git',*args],cwd).decode().strip()


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

        def exchange(args,cwd):
            self.assertEqual(args.count(release.REPOSITORY),1)
            self.assertEqual(args[-1],release.REF)
            self.requests.append(args[0])
            return run(['git',*[self.remote.as_uri() if arg==release.REPOSITORY else arg for arg in args]],cwd)

        self.exchange = exchange
        patcher = patch.object(release,'_transport',side_effect=exchange)
        self.transport = patcher.start()
        self.addCleanup(patcher.stop)

    def build(self):
        return release.build_package(self.revision,self.output)

    def test_reproducible_complete_source_and_real_offline_installers(self):
        self.assertEqual(release.discover_main(),self.revision)
        first = self.build()
        other = self.root/'again.tar.gz'
        captured=io.StringIO()
        with patch.object(sys,'argv',[str(SCRIPT),'build','--revision',self.revision,'--output',str(other)]), redirect_stdout(captured):
            self.assertEqual(release.main(),0)
        self.assertEqual(first,json.loads(captured.getvalue()))
        self.assertEqual(self.output.read_bytes(),other.read_bytes())
        self.assertEqual(self.requests,['ls-remote','ls-remote','fetch','ls-remote','ls-remote','fetch','ls-remote'])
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
        env={**os.environ,'GIT_ALLOW_PROTOCOL':'file','HTTP_PROXY':'http://127.0.0.1:1','HTTPS_PROXY':'http://127.0.0.1:1'}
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
                def changing(args,cwd):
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
        config=self.root/'untrusted-config'
        config.write_text('[url "file:///unrelated/"]\n insteadOf = https://github.com/\n'
            '[credential "https://github.com/strexet/skill-tree.git"]\n'
            ' helper = "!f() { echo username=fixture; echo password=fixture; }; f"\n'
            '[http "https://github.com/"]\n extraHeader = Authorization: Basic fixture\n'
            '[http "https://unrelated.invalid/"]\n extraHeader = Authorization: Basic unrelated\n')
        isolated = {key:os.environ[key] for key in ('PATH','SystemRoot','COMSPEC') if key in os.environ}
        isolated.update(GIT_CONFIG_GLOBAL=str(config),GIT_CONFIG_NOSYSTEM='1',GIT_SSL_NO_VERIFY='1',
                        HOME=str(self.root),XDG_CONFIG_HOME=str(self.root),GIT_TERMINAL_PROMPT='0')
        with patch.dict(os.environ,isolated,clear=True):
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

    def test_valueless_credential_keys_reach_transport_as_git_reads_them(self):
        """With an isolated Git configuration, a valueless boolean credential key reaches the release
        transport as true, a valueless string key is skipped, an explicit empty helper value stays empty,
        and no real credential helper or user configuration is read."""
        config=self.root/'isolated-config'
        config.write_text('[credential]\n useHttpPath\n helper\n'
            '[credential "https://github.com/"]\n helper =\n sanitizePrompt\n username\n')
        isolated = {key:os.environ[key] for key in ('PATH','SystemRoot','COMSPEC') if key in os.environ}
        isolated.update(GIT_CONFIG_GLOBAL=str(config),GIT_CONFIG_NOSYSTEM='1',HOME=str(self.root),
                        XDG_CONFIG_HOME=str(self.root),GIT_TERMINAL_PROMPT='0')
        with patch.dict(os.environ,isolated,clear=True):
            picked=release._authentication(self.remote)
            seen=[]
            real=subprocess.run
            def capture(cmd,**options):
                if cmd[:3]==['git','-c','http.followRedirects=false']:
                    seen.append(options['env'])
                return real(cmd,**options)
            with patch.object(release.subprocess,'run',side_effect=capture):
                read=release._git(['config','--type=bool','--get','credential.usehttppath'],self.remote,network=True)
        self.assertEqual(picked,[('credential.usehttppath','true'),('credential.https://github.com/.helper',''),
                                 ('credential.https://github.com/.sanitizeprompt','true')])
        env=seen[0]
        passed=[(env['GIT_CONFIG_KEY_'+str(i)],env['GIT_CONFIG_VALUE_'+str(i)]) for i in range(int(env['GIT_CONFIG_COUNT']))]
        self.assertEqual(passed,picked)
        self.assertEqual(read,b'true\n')
        self.assertEqual((env['GIT_CONFIG_GLOBAL'],env['GIT_CONFIG_NOSYSTEM'],env['HOME']),(os.devnull,'1',str(self.root)))


if __name__ == '__main__':
    unittest.main()
