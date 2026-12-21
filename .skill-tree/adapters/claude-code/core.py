"""Verify one private index, runs or history receipt. This is a read path.

Supply the Core row, absolute private directory, captured <= now < expires,
view=compact or full, and identical authenticated scope and freshly observed
live objects containing project, queue, source, request, role, operation,
sha256, exit and stage S1 (control), S4 (evidence) or S5 (handoff).
Delete private objects when no retained consumer needs them. Never trust an
old summary or infer freshness from the digest. The host owns retention,
clock and scope. For any omitted content expand before deciding. Full text
round-trips byte for byte as UTF-8. Size estimates use bytes, never prices.
"""
from pathlib import Path
import runpy
import time

from cost import ROOT, encode, parse, require

api = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-state.py'))
FIELDS = ('project','queue','source','request','role','operation','sha256','stage')
LONG = {'body','description','details','stdout','stderr','message','prompt'}


def compact(value, omitted, path=()):
    if path in (('run_registry','applied_events'), ('applied_events',)) and isinstance(value, list):
        omitted.append(path)
        return dict(event_count=len(value))
    if (path[:-1] in (('run_registry','runs'), ('runs',)) and isinstance(value, dict)
            and value.get('phase') == 'completed' and value.get('finished_at')):
        omitted.append(path)
        return dict(phase='completed', expand=True)
    if isinstance(value, dict):
        return {k: compact(v, omitted, path+(k,)) for k,v in value.items()}
    if isinstance(value, list):
        return [compact(v, omitted, path+(i,)) for i,v in enumerate(value)]
    if isinstance(value, str) and path and path[-1] in LONG and len(value) > 400:
        omitted.append(path)
        return None
    return value


def run(data):
    started = time.monotonic_ns()
    s, row = data['scope'], data['row']
    require(s == data['live'] and all(s[k] for k in FIELDS) and type(s['exit']) is int)
    require(all(type(data[k]) is int for k in ('captured','now','expires'))
            and 0 <= data['captured'] <= data['now'] < data['expires'])
    require(data['view'] in ('compact','full') and s['stage'] in ('S1','S4','S5'))
    require(s['operation'] == row['operation'] and s['operation'] in ('index','runs','history')
            and row['authorizes_action'] is False and row['receipt']['sha256'] == s['sha256'])
    location = api['private_receipt_path'](Path(data['directory']))
    require(location.is_dir() and location.is_absolute() and row['bytes'] <= 64 * 1024 * 1024)
    text = api['expand_observation'](row, location)
    raw = parse(text)
    if s['operation'] == 'index':
        require(raw['run_registry']['queue_id'] == s['queue'] and raw['source_hash'] == s['source'])
    elif s['operation'] == 'runs':
        require(raw['queue_id'] == s['queue'])
    else:
        require(isinstance(raw, list))
    omitted = []
    projection = compact(raw, omitted)
    summary = dict(scope=s, projection=projection, omitted=omitted,
                   expand=bool(omitted), authorizes_action=False)
    size = len(encode(summary).encode())
    if data['view'] == 'full':
        summary = dict(scope=s, text=text, expand=False, authorizes_action=False)
    return dict(summary, metrics=dict(stored=row['bytes'], compact=size, target_tokens=2000,
                reads=1, retrieval_ns=time.monotonic_ns()-started, input_tokens=None,
                cache_change=None, net_usd_per_accepted=None))
