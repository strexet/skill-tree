"""Inspect an acknowledged workflow-focus handoff without producing one.

Use a private directory containing the original immutable checkpoint and a
Core content-addressed JSON packet {state,ack,context,next,extra?}. Supply
its authenticated expected SHA-256, independently observed live context
and view=compact or full. Context pins project, queue, source, worktree,
destination, policy, hooks, checks, artifacts, goal, selection, grants,
refusals, decisions, outstanding attempts and children. Missing or changed
material requires the authorized original and fresh verification.
"""
import os
from pathlib import Path
import runpy
import stat
import re

from core import api
from cost import ROOT, parse, require

focus = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-focus.py'))
digest = focus['digest']


def run(data):
    base = api['private_receipt_path'](Path(data['directory']))
    require(base.is_dir() and base.is_absolute() and data['view'] in ('compact','full'))
    key = data['expected']
    require(re.fullmatch('[a-f0-9]{64}', key))
    path = api['private_receipt_path'](base / (key+'.json'))
    require(path.parent == base and path.lstat().st_size <= 16*1024*1024)
    packet = parse(api['read_output_receipt'](dict(path=str(path),sha256=key)))
    s, ctx = packet['state'], packet['context']
    focus['validate_stage'](s)
    require(ctx == data['live'] and all(ctx[k] for k in ('project','queue','worktree','source',
            'destination','policy','checks','artifacts','goal','selection','grants')))
    require(all(type(ctx[k]) is list for k in ('hooks','refusals','decisions','outstanding','children')))
    require(s['actor']==ctx['destination'] and s['source']==ctx['source'])
    scope = digest([s[k] for k in ('operation','scope','generation','role','actor','executor')])
    ack = dict(scope=scope,sequence=s['sequence'],status=s['status'],
               content=digest({k:v for k,v in s.items() if k != 'sequence'}))
    require(packet['ack']==ack)
    token = digest([scope,s['sequence']])
    record = api['private_receipt_path'](base / (token+'.json'))
    info = record.lstat()
    require(stat.S_ISREG(info.st_mode))
    with os.fdopen(os.open(record, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as f:
        require(os.path.samestat(info,os.fstat(f.fileno())) and f.read(16384)==focus['encode'](ack))
    action = focus['NEXT'][s['status']]
    require(packet['next']==action)
    if ctx['outstanding'] and action not in ('ask-owner','stop','wait-event'):
        action = 'reconcile-original'
    if action=='inspect-material' and (ctx['decisions'] or s['facts']['blockers']):
        action = 'inspect-obligations'
    out = dict(action=action,context=ctx,receipt=s['receipt'],attempt=s['attempt'],
               blockers=s['facts']['blockers'],findings=s['facts']['findings'],dispatch=False)
    if data['view']=='full':
        out.update(packet=packet)
    return out
