"""Hermetic Git environment, fixture credential configuration and diagnostic redaction for tests.

Load with importlib like the other *-fixture.py helpers. Every test Git process runs with
an environment built here: the host environment is cleared except PATH (and SystemRoot on
Windows); HOME and XDG_CONFIG_HOME are temporary directories whose Git configuration names
a decoy credential helper that only records a sentinel file when invoked;
GIT_CONFIG_NOSYSTEM hides system configuration (including the built-in Apple Git file);
GIT_CONFIG_GLOBAL names the fixture configuration, which starts by resetting
credential.helper, or the null device when a fixture needs no configuration.

Diagnostics never carry credentials: output of credential-bearing Git commands is withheld,
and any other output is structurally redacted and bounded to a tail.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile

CREDENTIAL_RESET = '[credential]\n\thelper =\n'
TAIL = 1600
DECOYS = ('home', 'xdg')
# Git commands that read, transfer or print credentials.
CREDENTIAL_COMMANDS = frozenset({'ls-remote', 'fetch', 'clone', 'pull', 'push', 'credential',
                                 'credential-store', 'credential-cache', 'remote', 'submodule',
                                 'archive', 'send-pack', 'fetch-pack'})
_SECRET_LINE = re.compile(r'(?i)(password\s*[=:]|authorization\s*:|\btoken\s*[=:]|\bsecret\s*[=:])')
_USERINFO = re.compile(r'([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@]+@')
_SCHEME = re.compile(r'(?i)\b(bearer|basic)\s+\S+')
_TOKEN = re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}'
                    r'|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}'
                    r'|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})')
_OPAQUE = re.compile(r'(?<![A-Za-z0-9_])[A-Za-z0-9_+/]{32,}={0,2}(?![A-Za-z0-9_])')


def _opaque(match):
    """Redact long mixed-case alphanumeric strings; keep lowercase hex digests and paths."""
    word = match.group(0)
    if '/' in word or not (re.search(r'[a-z]', word) and re.search(r'[A-Z]', word) and re.search(r'[0-9]', word)):
        return word
    return '[redacted]'


def redact(value, limit=TAIL):
    """Drop password and Authorization lines, strip URL userinfo and token-shaped strings, keep a tail."""
    if value is None:
        return ''
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode('utf-8', 'replace')
    lines = []
    for line in str(value).splitlines():
        if _SECRET_LINE.search(line):
            lines.append('[redacted line]')
            continue
        line = _USERINFO.sub(r'\1[redacted]@', line)
        line = _SCHEME.sub(r'\1 [redacted]', line)
        line = _TOKEN.sub('[redacted]', line)
        lines.append(_OPAQUE.sub(_opaque, line))
    text = '\n'.join(lines)
    return text if len(text) <= limit else '...' + text[-limit:]


def _is_git(argv):
    return bool(argv) and Path(str(argv[0])).name.lower() in ('git', 'git.exe')


def git_subcommand(argv):
    """The Git subcommand after global options, or None for a non-Git command."""
    if not _is_git(argv):
        return None
    args = [str(a) for a in argv[1:]]
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--config-env'):
            i += 2
            continue
        if arg.startswith('-'):
            i += 1
            continue
        return arg
    return None


def credential_bearing(argv):
    """True when a Git command can read, transfer or print a credential."""
    if not _is_git(argv):
        return False
    args = [str(a) for a in argv[1:]]
    for i, arg in enumerate(args[:-1]):
        if arg == '-c' and re.match(r'(?i)(credential\.|http\..*extraheader|url\.)', args[i + 1]):
            return True
    return git_subcommand(argv) in CREDENTIAL_COMMANDS


def label(argv):
    """A command label without URLs, paths beyond the program name, or secret-shaped arguments."""
    if _is_git(argv):
        return 'git ' + (git_subcommand(argv) or '')
    shown = [redact(str(a), 200) for a in list(argv)[1:3]]
    return ' '.join([Path(str(argv[0])).name, *shown])


def _combined(result):
    out, err = result.stdout or '', result.stderr or ''
    if isinstance(out, bytes) or isinstance(err, bytes):
        out = out if isinstance(out, bytes) else out.encode()
        err = err if isinstance(err, bytes) else err.encode()
    return out + err


def output(result):
    """Redacted combined output of a completed process, for assertion messages."""
    return redact(_combined(result))


def diagnostic(argv, result):
    """A failure message: credential-bearing Git output is never formatted, other output is redacted."""
    head = f'{label(argv)} exited {result.returncode}'
    if credential_bearing(argv):
        return head + ' (output withheld from a credential-bearing Git command)'
    return head + '\n' + output(result)


def run(argv, *, env, cwd=None, input=None, text=False, timeout=180, check=True):
    """Spawn a process with an explicit environment; failures raise a redacted AssertionError."""
    argv = [os.fspath(a) for a in argv]
    result = subprocess.run(argv, cwd=cwd, env=env, input=input, capture_output=True,
                            text=text, timeout=timeout)
    if check and result.returncode:
        raise AssertionError(diagnostic(argv, result))
    return result


def _decoy_helper(directory, name, sentinels):
    script = directory / ('decoy-credential-' + name)
    sentinel = sentinels / ('decoy-' + name)
    script.write_text('#!/bin/sh\n: > "' + str(sentinel) + '"\n')
    script.chmod(0o755)
    return script


class Hermetic:
    """A temporary Git identity: fixture global configuration, decoy HOME and XDG helpers, cleared env."""

    def __init__(self, base, config=None):
        self.root = Path(base).resolve() / 'hermetic-git'
        self.home = self.root / 'home'
        self.xdg = self.root / 'xdg'
        self.sentinels = self.root / 'sentinels'
        for path in (self.home, self.xdg / 'git', self.sentinels):
            path.mkdir(parents=True)
        self.decoys = {}
        for name, path in (('home', self.home / '.gitconfig'), ('xdg', self.xdg / 'git/config')):
            helper = _decoy_helper(self.root, name, self.sentinels)
            self.decoys[name] = str(helper)
            path.write_text('[credential]\n\thelper = ' + str(helper) + '\n')
        self.global_config = None
        self.configure(config)

    @classmethod
    def temporary(cls, config=None, prefix='hermetic-git-'):
        """An instance in its own temporary directory, removed at interpreter exit or by cleanup()."""
        temp = tempfile.TemporaryDirectory(prefix=prefix)
        value = cls(temp.name, config)
        value._temp = temp
        return value

    def cleanup(self):
        temp = getattr(self, '_temp', None)
        if temp is not None:
            temp.cleanup()

    def configure(self, config):
        """Select the fixture global configuration: None is the null device, text gets the reset first."""
        if config is None:
            self.global_config = os.devnull
        else:
            path = self.root / 'fixture.gitconfig'
            path.write_text(CREDENTIAL_RESET + config)
            self.global_config = str(path)
        return self.env

    @property
    def env(self):
        env = {'PATH': os.environ.get('PATH', os.defpath)}
        if os.name == 'nt' and 'SystemRoot' in os.environ:
            env['SystemRoot'] = os.environ['SystemRoot']
            env['USERPROFILE'] = str(self.home)
        env.update(HOME=str(self.home), XDG_CONFIG_HOME=str(self.xdg), GIT_CONFIG_NOSYSTEM='1',
                   GIT_CONFIG_GLOBAL=self.global_config, GIT_TERMINAL_PROMPT='0')
        return env

    def bypassed(self):
        """A control environment that skips the global override, so the decoy HOME and XDG configs apply.
        System configuration stays hidden so only synthetic helpers are ever visible or invoked."""
        env = self.env
        del env['GIT_CONFIG_GLOBAL']
        return env

    def sentinel_hits(self):
        return sorted(p.name for p in self.sentinels.iterdir())

    def run(self, argv, *, env=None, **options):
        return run(argv, env=self.env if env is None else env, **options)

    def git(self, *args, env=None, **options):
        return self.run(['git', *args], env=env, **options)

    def helpers(self, cwd, env=None):
        """(scope, value) rows of credential.helper exactly as Git reads them."""
        result = self.git('config', '--show-scope', '--get-all', 'credential.helper', cwd=cwd,
                          env=env, text=True, check=False)
        if result.returncode not in (0, 1):
            raise AssertionError(f'git config exited {result.returncode}')
        return [tuple(row.split('\t', 1)) for row in result.stdout.splitlines()]
