#!/usr/bin/env python3
"""Build a Skill Tree release from canonical main, or verify and unpack it offline."""
import argparse
import ctypes
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
import zlib
from urllib.parse import urlsplit

REPOSITORY = 'https://github.com/strexet/skill-tree.git'
REF = 'refs/heads/main'
FORMAT = 'skill-tree-director-release'
MANIFEST = 'release-manifest.json'
CORE = '.skill-tree/'
SOURCE_ROOTS = tuple(CORE + s + '/' for s in ('common', 'domains', 'templates', 'config', 'lib', 'src'))
FIXTURES = CORE + 'tests/fixtures/director/'
MIGRATIONS = CORE + 'config/release-migrations.json'
RESOURCE_MAP = CORE + 'config/resource-map.json'
FLAVORS = CORE + 'config/flavors.json'
ROOT_FILES = {'package.json', 'LICENSE', CORE + 'bin/install.js'}
REQUIRED = ROOT_FILES | {MIGRATIONS, RESOURCE_MAP, FLAVORS, CORE + 'config/repository.json',
                         CORE + 'config/providers.json', CORE + 'lib/installation.js', CORE + 'lib/composer.js',
                         CORE + 'templates/operations.json', CORE + 'templates/invariants.json'}
MAX_FILE = 16 * 1024 * 1024
MAX_ARCHIVE = 128 * 1024 * 1024
MAX_MEMBERS = 4096
VERSION = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
DIGEST = r'[0-9a-f]{64}'
OID = r'[0-9a-f]{40}'
# Boolean credential options (Git lowercases option names); other valueless keys carry no value.
VALUELESS_TRUE = frozenset({'usehttppath','interactive','sanitizeprompt','protectprotocol'})


class PackageError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PackageError(message)


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode()


def read_json(data):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), 'Duplicate JSON keys in release metadata')
        return result

    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=pairs)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise PackageError('Invalid release JSON') from error


def valid_path(name):
    if not isinstance(name,str) or not name or len(name.encode('utf-8',errors='surrogatepass')) > 250:
        return False
    if any(ord(c) < 32 or ord(c) == 127 or 0xd800 <= ord(c) <= 0xdfff or c in '\\:<>"|?*' for c in name):
        return False
    for part in name.split('/'):
        if (not part or part in {'.', '..'} or part.endswith(('.', ' ')) or part.casefold() in {'.git', '__pycache__'}
                or re.fullmatch(r'(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', part, re.I)):
            return False
    return True


def _authentication(cwd):
    # Read only authentication settings. The command runs in the new bare repository,
    # never in a receiving checkout; the transfer itself cannot see any URL rewrite.
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_') or k.startswith('GIT_CONFIG_')}
    query = _run_git(['git','config','--null','--includes','--get-regexp',r'^(credential\.|http\..*extraheader$)'],
                     cwd,env,None,10,'config',allowed=(0,1))
    settings = []
    for row in query.stdout.split(b'\0'):
        if not row:
            continue
        key,valued,value = os.fsdecode(row).partition('\n')
        section,_,field = key.partition('.')
        scope,_,option = field.rpartition('.')
        # A valueless key (no separator) is an implicit boolean true; an explicit `helper =` keeps ''.
        if not valued:
            if section != 'credential' or option not in VALUELESS_TRUE:
                continue
            value = 'true'
        if scope:
            url = urlsplit(scope)
            if (url.scheme != 'https' or url.hostname != 'github.com' or url.port not in (443,None)
                    or not (url.path in ('','/') or '/strexet/skill-tree.git'.startswith(url.path.rstrip('/')+'/')
                            or url.path == '/strexet/skill-tree.git')):
                continue
        if section == 'credential' or (option == 'extraheader' and value.lower().startswith('authorization:')):
            settings.append((key,value))
    return settings


DEFAULT_FETCH_TIMEOUT = 120
MAX_FETCH_TIMEOUT = 900


def fetch_timeout(value):
    require(type(value) is int and 1 <= value <= MAX_FETCH_TIMEOUT,
            'fetch_timeout_seconds must be an integer from 1 through 900')
    return value


def _run_git(cmd,cwd,env,payload,timeout,step,*,network=False,allowed=(0,)):
    started = time.monotonic()

    def failure(reason):
        retry = ('Retry update-preview with fetch_timeout_seconds up to 900.' if network and reason == 'timed out'
                 else 'Retry update-preview after verifying the Git environment and transport.')
        return PackageError(f'Release Git {step} {reason} after {time.monotonic()-started:.1f}s '
                            f'(limit {timeout}s). '+retry)

    try:
        result = subprocess.run(cmd,cwd=cwd,env=env,input=payload,capture_output=True,timeout=timeout)
    except subprocess.TimeoutExpired:
        raise failure('timed out') from None
    except OSError:
        raise failure('failed to start') from None
    if '--filter=blob:none' in cmd and b'filtering not recognized' in result.stderr:
        raise failure('refused the required blob filter')
    if result.returncode not in allowed:
        raise failure('failed')
    return result


def _git(args, cwd, payload=None, *, network=False, timeout=DEFAULT_FETCH_TIMEOUT):
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='https' if network else '',
               GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1', LC_ALL='C')
    if network:
        settings = _authentication(cwd)
        env['GIT_CONFIG_COUNT'] = str(len(settings))
        for i,(key,value) in enumerate(settings):
            env['GIT_CONFIG_KEY_'+str(i)] = key
            env['GIT_CONFIG_VALUE_'+str(i)] = value
    cmd = ['git','-c','http.followRedirects=false','-c','http.sslVerify=true',
           '-c','core.hooksPath='+os.devnull,'-c','gc.auto=0',*args]
    return _run_git(cmd,cwd,env,payload,fetch_timeout(timeout),args[0],network=network).stdout


def _transport(args, cwd, *, timeout=DEFAULT_FETCH_TIMEOUT):
    """The network seam accepts only commands constructed by the pinned-ref reader."""
    return _git(args, cwd, network=True, timeout=timeout)


def _main(cwd,timeout):
    output = _transport(['ls-remote','--refs','--exit-code',REPOSITORY,REF], cwd, timeout=timeout)
    match = re.fullmatch(rb'([0-9a-f]{40})\trefs/heads/main\n', output)
    require(match, 'Canonical main did not resolve to exactly one commit')
    return match[1].decode()


def discover_main(*,fetch_timeout_seconds=DEFAULT_FETCH_TIMEOUT):
    with tempfile.TemporaryDirectory() as repo:
        _git(['init','--bare','--template=','.'], repo)
        return _main(repo,fetch_timeout(fetch_timeout_seconds))


def _resource_paths(data):
    mapping = read_json(data)
    require(isinstance(mapping, dict) and mapping, 'Missing release resource map')
    paths = set()
    for groups in mapping.values():
        require(isinstance(groups, dict), 'Invalid release resource map')
        for group in groups.values():
            require(isinstance(group, dict), 'Invalid release resource collection')
            for name in group.values():
                require(valid_path(name), 'Invalid mapped release resource')
                full = CORE + name
                require(full.startswith(SOURCE_ROOTS + (FIXTURES,)), 'Resource outside the installer source inventory')
                paths.add(full)
    return paths


def _inventory(files, resources):
    names = set(files)
    require(REQUIRED | resources <= names, 'Missing required installer source, migrations or mapped resource')
    require(all(any(name.startswith(root) for name in names) for root in SOURCE_ROOTS), 'Incomplete installer source roots')
    prefixes = {}
    def portable(name):
        return unicodedata.normalize('NFC',name).casefold()
    folded_files = {portable(name) for name in names}
    for name in names:
        require(valid_path(name) and (name in ROOT_FILES or name.startswith(SOURCE_ROOTS) or name in resources),
                'Unexpected installer source path')
        parts = name.split('/')
        for i in range(1,len(parts)+1):
            prefix = '/'.join(parts[:i])
            folded = portable(prefix)
            require(prefixes.setdefault(folded,prefix) == prefix and (i == len(parts) or folded not in folded_files),
                    'Ambiguous installer file or directory path')


def _release_info(files):
    data = lambda key: read_json(files[key][1])
    pkg, flavors, role, migration = (data(key) for key in ('package.json', FLAVORS, CORE+'config/repository.json', MIGRATIONS))
    require(all(isinstance(x,dict) for x in (pkg,flavors,role,migration)), 'Invalid installer metadata')
    version = pkg.get('version')
    require(pkg.get('name') == 'skill-tree-skills' and isinstance(version,str) and re.fullmatch(VERSION,version)
            and flavors.get('release_version') == version and role.get('role') == 'source',
            'Release version, package name or source role mismatch')
    routes = migration.get('routes')
    supported = ['owned-installer-refresh']
    require(set(migration) == {'schema','same_version','routes'} and type(migration['schema']) is int
            and migration['schema'] == 1 and isinstance(routes,dict) and migration['same_version'] == supported,
            'Invalid declared release migrations')
    require(all(re.fullmatch(VERSION,k) and steps == supported for k,steps in routes.items()),
            'Unsupported release migration route')
    return version, {'schema':1,'routes':{**routes,version:migration['same_version']}}


def _fetch_blobs(repo, oids, timeout):
    ordered=sorted(set(oids))
    require(all(re.fullmatch(rb'[0-9a-f]{40}',oid) for oid in ordered),'Unexpected release object identity')
    for start in range(0,len(ordered),256):
        group=ordered[start:start+256]
        _transport(['fetch','--no-tags','--no-recurse-submodules','--no-write-fetch-head',REPOSITORY,
                    *(oid.decode() for oid in group)],repo,timeout=timeout)
    if not ordered:
        return {}
    rows=_git(['cat-file','--batch-check'],repo,b''.join(oid+b'\n' for oid in ordered)).splitlines()
    require(len(rows)==len(ordered),'Incomplete release object inventory')
    sizes={}
    for oid,row in zip(ordered,rows):
        parts=row.split()
        require(len(parts)==3 and parts[:2]==[oid,b'blob'] and parts[2].isdigit()
                and int(parts[2])<=MAX_FILE,'Release source must use regular Git blobs within size limits')
        sizes[oid]=parts[2]
    return sizes


def _tracked_files(repo, revision, timeout):
    roots = [*sorted(ROOT_FILES), *(p.rstrip('/') for p in SOURCE_ROOTS), FIXTURES.rstrip('/')]
    # Asking ls-tree for sizes would read unselected blobs on a partial clone.
    listing = _git(['ls-tree','-rz','--full-tree',revision,'--',*roots],repo)
    entries = {}
    for row in listing.split(b'\0'):
        if not row:
            continue
        header, name = row.split(b'\t',1)
        mode,kind,oid = header.split()
        name = os.fsdecode(name)
        if '__pycache__' in name.split('/'):
            continue
        require(name not in entries, 'Duplicate Git release path')
        entries[name] = (mode,kind,oid)
    require(RESOURCE_MAP in entries and entries[RESOURCE_MAP][:2]==(b'100644',b'blob'),
            'Missing regular installer resource map')
    mapping=entries[RESOURCE_MAP][2]
    sizes=_fetch_blobs(repo,[mapping],timeout)
    data=_git(['cat-file','blob',mapping.decode()],repo)
    require(hashlib.sha1(b'blob '+sizes[mapping]+b'\0'+data).hexdigest().encode()==mapping,
            'Resource map blob verification failed')
    resources=_resource_paths(data)
    selected={name:e for name,e in entries.items() if not name.startswith(FIXTURES) or name in resources}
    _inventory(selected, resources)
    require(len(selected)<=MAX_MEMBERS,'Release source inventory is too large')
    require(all(kind==b'blob' and mode in (b'100644',b'100755') for mode,kind,_ in selected.values()),
            'Release source must use regular Git blobs within size limits')
    sizes.update(_fetch_blobs(repo,{e[2] for e in selected.values()}-{mapping},timeout))
    selected={name:(mode,kind,oid,sizes[oid]) for name,(mode,kind,oid) in selected.items()}
    require(sum(int(entry[3]) for entry in selected.values())<MAX_ARCHIVE,
            'Release source exceeds the package size limit')
    batch = io.BytesIO(_git(['cat-file','--batch'],repo,b''.join(e[2]+b'\n' for e in selected.values())))
    files = {}
    for name,(mode,_,oid,size) in selected.items():
        require(batch.readline() == oid+b' blob '+size+b'\n', 'Git returned an unexpected release blob')
        content = batch.read(int(size))
        require(len(content) == int(size) and batch.read(1) == b'\n' and
                hashlib.sha1(b'blob '+size+b'\0'+content).hexdigest().encode() == oid, 'Git release blob verification failed')
        files[name] = (int(mode[-3:],8),content)
    require(not batch.read(1), 'Unexpected bytes after the release Git inventory')
    return files


def _manifest(revision, files):
    version, migrations = _release_info(files)
    return {'format':FORMAT,'schema':1,'repository':REPOSITORY,'ref':REF,'revision':revision,'version':version,
            'migrations':migrations,'files':{name:{'mode':mode,'sha256':checksum(data)} for name,(mode,data) in files.items()}}


def _tar(manifest, files):
    out = io.BytesIO()
    records = {**files, MANIFEST:(0o644,json_bytes(manifest))}
    with tarfile.open(fileobj=out,mode='w:',format=tarfile.USTAR_FORMAT) as tar:
        for name,(mode,data) in sorted(records.items()):
            info = tarfile.TarInfo(name)
            info.mode,info.size,info.mtime = mode,len(data),0
            tar.addfile(info,io.BytesIO(data))
    return out.getvalue()


def _archive(manifest, files):
    tar = _tar(manifest,files)
    require(len(tar) <= MAX_ARCHIVE, 'Release tar exceeds the package size limit')
    output = io.BytesIO()
    with gzip.GzipFile(filename='',fileobj=output,mode='wb',mtime=0,compresslevel=9) as stream:
        stream.write(tar)
    return output.getvalue()


def _regular(path):
    fd = os.open(path, os.O_RDONLY | getattr(os,'O_NOFOLLOW',0) | getattr(os,'O_NONBLOCK',0))
    with os.fdopen(fd,'rb') as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and not Path(path).is_symlink() and info.st_size <= MAX_ARCHIVE,
                'A bounded regular release archive is required')
        data = stream.read(MAX_ARCHIVE+1)
        require(len(data) == info.st_size, 'Release archive changed while reading')
        return data


def build_package(revision, output_path, *, fetch_timeout_seconds=DEFAULT_FETCH_TIMEOUT):
    limit=fetch_timeout(fetch_timeout_seconds)
    require(isinstance(revision,str) and re.fullmatch(OID,revision), 'A pinned lowercase main commit is required')
    output = Path(output_path)
    with tempfile.TemporaryDirectory() as repo:
        _git(['init','--bare','--template=','.'], repo)
        require(_main(repo,limit) == revision, 'Canonical main changed before building this release')
        _transport(['fetch','--no-tags','--no-recurse-submodules','--depth=1','--filter=blob:none',REPOSITORY,REF],repo,timeout=limit)
        require(_git(['rev-parse','--verify','FETCH_HEAD^{commit}'],repo).strip() == revision.encode(), 'Fetched main changed')
        files = _tracked_files(repo,revision,limit)
        manifest = _manifest(revision,files)
        sealed = _archive(manifest,files)
        require(_main(repo,limit) == revision, 'Canonical main changed during package preparation')
    fd, temporary = tempfile.mkstemp(dir=output.parent,prefix='.skill-tree-release-')
    try:
        with os.fdopen(fd,'wb') as stage:
            stage.write(sealed)
            stage.flush()
            os.fsync(stage.fileno())
        try:
            os.link(temporary,output)
        except FileExistsError:
            require(_regular(output) == sealed, 'A different release archive already exists at the output path')
    finally:
        Path(temporary).unlink(missing_ok=True)
    return {'repository':REPOSITORY,'ref':REF,'revision':revision,'version':manifest['version'],
            'sha256':checksum(sealed),'manifest_sha256':checksum(json_bytes(manifest))}


def _verified_archive(data, expected_revision):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as zipped:
        plain = zipped.read(MAX_ARCHIVE+1)
    require(len(plain) <= MAX_ARCHIVE, 'Uncompressed release exceeds the package size limit')
    records = {}
    with tarfile.open(fileobj=io.BytesIO(plain),mode='r:') as tar:
        for entry in tar:
            require(entry.type == tarfile.REGTYPE and valid_path(entry.name) and entry.name not in records
                    and entry.mode in (0o644,0o755) and 0 <= entry.size <= MAX_FILE and len(records) <= MAX_MEMBERS,
                    'Unsafe, duplicate or unbounded release member')
            records[entry.name] = (entry.mode,tar.extractfile(entry).read())
    require(MANIFEST in records and RESOURCE_MAP in records, 'Missing release manifest or resource map')
    _,raw = records.pop(MANIFEST)
    _inventory(records,_resource_paths(records[RESOURCE_MAP][1]))
    manifest = _manifest(expected_revision,records)
    require(json_bytes(manifest) == raw, 'Release revision, migrations, paths, modes or file hashes disagree with the manifest')
    require(_tar(manifest,records) == plain, 'Noncanonical release headers, order or trailing payload')
    return manifest,records


def _publish_directory(stage, destination):
    # A simultaneous writer may create even an empty directory after preflight.
    if os.name == 'nt':
        os.rename(stage,destination)
        return
    libc = ctypes.CDLL(None,use_errno=True)
    src,dst = os.fsencode(stage),os.fsencode(destination)
    if sys.platform == 'darwin':
        rc = libc.renamex_np(src,dst,4)  # RENAME_EXCL
    elif hasattr(libc,'renameat2'):
        rc = libc.renameat2(-100,src,-100,dst,1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise PackageError('This platform lacks exclusive atomic directory publication')
    if rc:
        code = ctypes.get_errno()
        raise OSError(code,os.strerror(code),str(destination))


def unpack_package(archive, expected_sha256, expected_revision, destination):
    require(isinstance(expected_sha256,str) and re.fullmatch(DIGEST,expected_sha256)
            and isinstance(expected_revision,str) and re.fullmatch(OID,expected_revision),
            'Both the preapproved release SHA-256 and exact main commit are required')
    sealed = _regular(archive)
    require(checksum(sealed) == expected_sha256, 'Release archive differs from the preapproved SHA-256')
    try:
        manifest,records = _verified_archive(sealed,expected_revision)
    except (OSError, EOFError, tarfile.TarError, zlib.error) as error:
        raise PackageError('Invalid or truncated sealed release archive') from error
    target = Path(destination)
    require(target.name not in {'','.','..'} and not os.path.lexists(target), 'Choose a new release destination')
    with tempfile.TemporaryDirectory(dir=target.parent,prefix='.skill-tree-unpack-') as scratch:
        stage = Path(scratch)/'source'
        stage.mkdir()
        for name,(mode,data) in records.items():
            dest = stage/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open('xb') as sink:
                sink.write(data)
            dest.chmod(mode)
        _publish_directory(stage, target)
    return {'revision':expected_revision,'version':manifest['version'],'migrations':manifest['migrations'],
            'repository':REPOSITORY,'ref':REF,'sha256':expected_sha256,'manifest_sha256':checksum(json_bytes(manifest))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('discover')
    build = commands.add_parser('build')
    build.add_argument('--revision',required=True)
    build.add_argument('--output',required=True,type=Path)
    unpack = commands.add_parser('unpack')
    for name in ('archive','sha256','revision','destination'):
        unpack.add_argument('--'+name,required=True)
    args = parser.parse_args()
    try:
        if args.command == 'discover':
            result = {'repository':REPOSITORY,'ref':REF,'revision':discover_main()}
        elif args.command == 'build':
            result = build_package(args.revision,args.output)
        else:
            result = unpack_package(args.archive,args.sha256,args.revision,args.destination)
    except (OSError,ValueError,EOFError,tarfile.TarError,subprocess.TimeoutExpired) as error:
        print(json.dumps({'error':str(error)}),file=sys.stderr)
        return 2
    print(json.dumps(result,sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
