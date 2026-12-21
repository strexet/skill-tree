"""Audit one step of orchestration-next and simulate lost acknowledgements.

Supply frontier (scoped Core fields), authenticated scope and live with
project, queue, run, task, source, revision, frame, attempt and orchestration.
Include admitted, approved, verified, settled, owner_stop, locked, claims,
prior events and fault. Only Core orchestration-drive may commit, after
rechecking authority and current state. The disposable SQLite journal is
a fault model, never a project checkpoint or evidence of live recovery.
"""
import json
from pathlib import Path
import sqlite3
import tempfile
import time

from cost import encode, fingerprint, require

GUARDS = ('project','queue','run','task','source','revision','frame','attempt','orchestration')


def simulate(event, fault):
    # A committed unique key survives reopen. An interrupted insert rolls
    # back. The next reader obtains the original event before any retry.
    with tempfile.TemporaryDirectory() as home:
        path = Path(home)/'journal'
        for step in (0,1):
            db = sqlite3.connect(path)
            try:
                db.execute('create table if not exists log (k text primary key, value text)')
                row = db.execute('select value from log where k=?',(event['key'],)).fetchone()
                if not row:
                    if step == 0 and fault == 'before':
                        continue
                    db.execute('insert into log values (?,?)',(event['key'],encode(event)))
                    db.commit()
                    if step == 0 and fault == 'after-write':
                        continue
                row = db.execute('select value from log where k=?',(event['key'],)).fetchone()
                if step == 0 and fault == 'after-ack':
                    continue
                require(db.execute('select count(*) from log').fetchone()[0] == 1)
                return json.loads(row[0])
            finally:
                db.close()


def run(data):
    start = time.monotonic_ns()
    scope, f, events = data['scope'], data['frontier'], data['events']
    fault = data['fault']
    require(fault in ('none','before','after-write','after-ack','revision-change','competing-writer'))
    out = dict(action='stop', events=events, dispatches=0, claims=data['claims'],
               obligation=f['action'], attempt=scope['attempt'], simulated=True,
               authorizes_action=False, actual_avoided=None, total_usd=None)
    if not (all(scope[k] for k in GUARDS) and scope == data['live']
            and scope['orchestration'] == f['orchestration_id']
            and scope['attempt'] == f['attempt_id']
            and scope['frame'] == f['expected_orchestration_hash']
            and scope['revision'] == f['expected_orchestration_revision']
            and scope['task'] in data['claims']
            and all(data.get(k) is True for k in ('admitted','approved','settled','verified'))
            and data.get('owner_stop') is False and data.get('locked') is False
            and fault not in ('revision-change','competing-writer')):
        return out
    if f['action'] == 'accept-decision':
        change = 'accept-decision'
    elif (f['action']=='accepted' and f['phase']=='plan-review' and f.get('accepted_answer')=='accept'
          and f.get('acceptance') and data.get('bound_acceptance')==f['acceptance']
          and data.get('purpose')=='plan'):
        change = 'accept-plan'
    else:
        return out
    ident = fingerprint([scope,change])
    expected = dict(key=ident, change=change, revision=scope['revision']+1,
                    observation=fingerprint([f,data['claims']]))
    previous = [e for e in events if e['key']==ident]
    if previous:
        return dict(out,action='read') if previous == [expected] else out
    if any(e['revision']>=expected['revision'] for e in events):
        return out
    observed = simulate(expected,fault)
    require(expected == observed)
    return dict(out, action='drive', equal=True, events=events+[observed],
                drive_input=dict(orchestration_id=scope['orchestration'],
                                 expected_source_hash=scope['source'],
                                 expected_orchestration_hash=scope['frame']),
                replay_ns=time.monotonic_ns()-start)
