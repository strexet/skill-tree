"""Read two private artifacts without executing their argv.

Directory contains <sha256>.bin for each stdout and stderr {size,sha256}.
Use authenticated before, after and live identity records (project, actor,
argv including all pipeline stages, cwd, paths, tool, mode, revision, branch,
inputs, environment and permissions digests, freshness). Include complete,
readonly, immutable, external, fresh_required and status {code,signal,timeout,
pipeline,reason,skips,ms}. Focus preserves process outcome, not semantic
correctness. Expand with view=full before diagnosing omitted material.
"""
import base64
import hashlib
import os
from pathlib import Path
import re
import stat
import time

from cost import require
from core import api

IDENTITY = ('project','actor','argv','cwd','paths','tool','mode','revision','branch',
            'inputs','environment','permissions','freshness')


def read(root, ref):
    sha = ref['sha256']
    require(re.fullmatch('[a-f0-9]{64}', sha) and 0 <= ref['size'] <= 16*1024*1024)
    path = api['private_receipt_path'](root / (sha + '.bin'))
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size == ref['size'])
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        require(os.path.samestat(info, os.fstat(f.fileno())))
        raw = f.read(info.st_size + 1)
    require(hashlib.sha256(raw).hexdigest() == sha and len(raw) == info.st_size)
    require(os.path.samestat(info, api['private_receipt_path'](path).lstat()))
    return raw


def extract(ref, raw, full):
    if full:
        return dict(ref, base64=base64.b64encode(raw).decode(), expand=False)
    try:
        text = raw.decode('utf-8')
    except UnicodeError:
        return dict(ref, expand=True)
    if '\0' in text or text.lstrip().startswith(('[','{')):
        return dict(ref, expand=True)
    lines = text.splitlines()
    markers = [i for i,line in enumerate(lines,1)
               if re.search(r'\b(error|fail(?:ed)?|traceback|exception)\b',line,re.I)]
    if len(text) > 1600:
        return dict(ref, text=text[:500]+'\n[expand]\n'+text[-1000:],
                    marker_lines=markers[:12], expand=True)
    return dict(ref, text=text, marker_lines=markers, expand=False)


def run(data):
    t = time.monotonic_ns()
    full = data['view']=='full'
    require(full or data['view']=='focus')
    root = api['private_receipt_path'](Path(data['directory']))
    require(root.is_dir() and root.is_absolute())
    out = {k:extract(data[k],read(root,data[k]),full) for k in ('stdout','stderr')}
    status = data['status']
    require(status['reason'] and type(status['timeout']) is bool
            and all(type(status[k]) is int and status[k]>=0 for k in ('ms','skips'))
            and status['pipeline'] and all(type(v) is int for v in status['pipeline'])
            and type(status['code']) is int)
    if status['timeout']:
        diagnosis = 'timeout'
    elif status['signal'] is not None:
        diagnosis = 'signal'
    elif data['complete'] is not True:
        diagnosis = 'incomplete'
    elif status['code'] or any(status['pipeline']):
        diagnosis = 'failure'
    else:
        diagnosis = 'success'
    before = data['before']
    reusable = (diagnosis=='success' and data.get('readonly') is True
                and data.get('immutable') is True and data.get('fresh_required') is False
                and data.get('external') is False and before.get('mode')=='read'
                and all(before.get(k) for k in IDENTITY)
                and before==data['after']==data['live'])
    return dict(out, reusable=reusable, diagnosis=diagnosis, status=status, identity=before,
                expand=any(x['expand'] for x in out.values()) or data['complete'] is not True,
                read_ns=time.monotonic_ns()-t, authorizes_action=False)
