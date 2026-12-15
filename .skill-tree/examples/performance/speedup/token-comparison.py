#!/usr/bin/env python3
"""Offline replay of fixed historical changes. No provider, dispatch or publication."""
import argparse
import importlib.util
import json
from pathlib import Path
import random
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = ROOT / '.skill-tree/common/scripts'
BASE = 'cf3284b28ef655a634c7aeeafda6425a7eebadfd'
CASES = (
    '98a9d4279d06b6f0e4dd875a1d5ca2081a3674bb',
    'b4feb2e0045697e05ae3262df1fac7fc2c3f2ab1',
    'b27553661fa9d024e3fee7516717514e8b5062eb',
    'cadaaf0d79677b83c72794d36e579eef5528d0d9',
    '93e7d34ff764a39f7a0465e737d057ec0e5eb7f7',
    '7f0921b835cc5586f748ae451b8f593df7bda9c9',
)
ARMS = {'filtered':(False,False), 'status':(True,False), 'roles':(False,True), 'joint':(True,True)}
DEFAULTS = dict(compact_by_default=False, model_switch=False, skip_checks=False, auto_publish=False)


def module(path):
    spec = importlib.util.spec_from_file_location(path.stem,path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


review = module(SCRIPTS/'workflow-review.py')
focus = module(SCRIPTS/'workflow-focus.py')
blob_id = review.blob_id


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def baseline(root):
    # The only historical Python implementation executed is the audited launch commit.
    table = review.tree(ROOT, BASE)
    chosen = {p:v for p,v in table.items() if p.startswith(('.skill-tree/common/scripts/',
              '.skill-tree/lib/', '.skill-tree/config/')) and p.endswith(('.py','.json','.js'))}
    data = review.blobs(ROOT, chosen)
    for name,(mode,kind,key) in chosen.items():
        check(kind=='blob' and mode in ('100644','100755'), 'unexpected historical source')
        dest = root/name
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data[key])
    return module(root/'.skill-tree/common/scripts/workflow-state.py')


def fixture(folder, w, title, source, check_paths):
    folder.mkdir()
    s = w.Store(folder)
    s.future.parent.mkdir(parents=True)
    s.future.write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n\n')
    config = s.base/'config'
    config.mkdir(exist_ok=True)
    (config/'repository.json').write_text('{"schema":1,"role":"source"}')
    request = title + '. Restore all reviewed changes in the pinned historical fixture.'
    pending = w.intake(s,dict(title=title, description='Local archival exercise.',expected_behavior=request))
    criterion = 'Match the independent Git tree inventory including file modes and detect the omitted implementation.'
    control = dict(id='tree',recipe_id='static-inspection',criteria=[criterion],sources=check_paths,
                   parameters={},assertion=criterion,timing='immediate')
    marker = chr(96)*3
    body = ('Goal:\n- '+request+'\n\nTouch:\n- '+source+'\n\nValidation:\n'+marker+'json\n'
            +json.dumps({'checks':[control]})+'\n'+marker+'\n\nAcceptance:\n- '+criterion+'\n')
    proposal = dict(selectors=[pending['id']],expected_source_hash=w.file_hash(s.future),
                    dispositions={pending['id']:dict(status='promoted',reason='Historical replay.')},
                    tasks=[dict(title=title,body=body,parent_pending_ids=[pending['id']])])
    pre = w.processing_preflight(s,proposal)
    check(not pre['diagnostics'],str(pre['diagnostics'])[:350])
    tid, = w.process(s,proposal,reviewed_proposal=pre['proposal_sha256'])['created_ids']
    task, = w.resolve(w.parse(s.text()),[tid])
    return s,tid,task,request,criterion


def verify(root, expected):
    paths = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() or p.is_symlink()}
    failures = paths ^ set(expected)
    for name in paths & set(expected):
        p = root/name
        mode,kind,key = expected[name]
        if (p.is_symlink() or kind!='blob' or mode!=('100755' if p.stat().st_mode & 0o100 else '100644')
                or blob_id(p.read_bytes(),len(key)) != key):
            failures.add(name)
    return sorted(failures)


def material(case):
    check(case in CASES,'unknown historical input')
    git = lambda *args: review.git(ROOT,*args)
    parent = git('rev-parse',case+'^').decode().strip()
    old, new = (review.tree(ROOT,k) for k in (parent,case))
    paths = sorted(p for p in old.keys()|new.keys() if old.get(p)!=new.get(p))
    check(paths==sorted(git('diff','--no-renames','--name-only','-z',parent,case).decode().split('\0')[:-1]),
          'incomplete change inventory')
    main = [p for p in paths if not p.startswith(('.skill-tree/skills/', '.skill-tree/run-evidence/'))]
    implementation = next(p for p in main if p.startswith('.skill-tree/common/scripts/'))
    patch = git('diff','--no-ext-diff','--no-textconv','--no-renames','--full-index','--binary',parent,case,'--',*main)
    before, after = ({p:tree[p] for p in paths if p in tree} for tree in (old,new))
    for group in (before,after):
        check(all(m in ('100644','100755') and t=='blob' for m,t,_ in group.values()), 'unsupported file')
    objects = review.blobs(ROOT,dict(enumerate([*before.values(),*after.values()])))
    # Give both executors the same before-image context, and charge for the replayed edits.
    edit = git('diff','--no-ext-diff','--no-textconv','--no-renames',parent,case,'--',implementation).decode()
    context = '\n'.join(line for line in edit.splitlines() if not line.startswith('+'))
    first = git('diff','--no-ext-diff','--no-textconv','--no-renames','--full-index','--binary',
                parent,case,'--',*(p for p in main if p!=implementation)).decode()
    return dict(first=first,edit=edit,context=context,case=case,parent=parent,title=git('show','-s','--format=%s',case).decode().strip(),
                main=main,implementation=implementation,before=before,after=after,objects=objects,
                patch=patch.decode(),inventory=focus.digest([before,after]))


def write_file(root, name, files, data):
    dest = root/name
    if name not in files:
        dest.unlink(missing_ok=True)
        return
    mode,_,key = files[name]
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_bytes(data[key])
    dest.chmod(int(mode[-3:],8))


def trial(item, arm, regime, old, current, measure):
    """Fixed replay. All role responses and remote checks are simulated, file checks are real."""
    started = time.monotonic()
    status, roles = ARMS[arm]
    w = old if arm=='filtered' else current
    case, source = item['case'], item['implementation']
    before, after = item['before'],item['after']
    packets = {}
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        target = root/'candidate'
        for name in before:
            write_file(target,name,before,item['objects'])
        check(not verify(target,before),'different starting tree')
        store,tid,task,request,criterion = fixture(root/'queue',w,item['title'],source,item['main'])
        if status:
            obs = w.task_status(store,{'selectors':[tid]})
            row, = obs['items']
            check(row['id']==tid and not row['outside_dependencies'],'different task')
        else:
            obs = w.decision_trace(store,{'id':tid})
            row, = obs['items']
            check(row['task_id']==tid,'wrong task')
        check(row['next']=='select-ready','different decision')
        packets['discovery'] = obs
        w.start(store,'next')
        admission = w.begin_task(store,{'task_id':tid})
        check(admission['task_id']==tid and admission['checks'][0]['sources']==item['main'],'changed check')
        plan = 'Restore the exact scoped change, check all file identities, correct any difference and verify again.'
        facts = dict(request=request,code=source,criteria=[criterion],authority='fixture only',
                     constraints=['No provider writes. No change outside the pinned files.'],
                     evidence=[tid,item['parent'],case,item['inventory']],blockers=[],findings=[])

        def transfer(role, issues):
            options = {**facts,'findings':issues}
            if role!='planning':
                options['plan'] = plan
            if issues:
                options['prior'] = [dict(answer='revise',rationale='Restore the missing file')]
            if not roles:
                return dict(task=task,**{k:v for k,v in options.items() if k not in ('request','criteria')})
            state = dict(version=1,operation=tid,scope='one-task',generation=0,role=role,actor=role,
                         executor='execution',attempt=role+'-1',receipt=focus.digest(admission),
                         status='ready',sequence=0,facts=options,source=source,sealed=None)
            receipt = focus.handoff(dict(directory=str(root),state=state,expected=focus.digest(state),
                                         acknowledged=None))
            check(receipt['material']==options,'lost mandatory fact')
            return dict(material=receipt['material'],checks=admission['checks'])

        packets['plan'] = [transfer('planning',[]), plan]
        packets['execution'] = [transfer('execution',[]),item['context'],item['first']]
        # Reconstruct the incomplete change, withhold exactly one implementation in every arm.
        for name in before.keys() | after.keys():
            if name != source:
                write_file(target,name,after,item['objects'])
        failure = verify(target,after)
        check(failure==[source], 'missed mandatory negative control')
        packets['correction'] = [failure,transfer('correction',failure),item['edit']]
        write_file(target,source,after,item['objects'])
        check(not verify(target,after),'unresolved change')
        packets['checks'] = dict(files=len(after),inventory=item['inventory'],result='pass')
        # Separate verifier. Compare original Git bytes and modes, not the editor's record of writes.
        reviewed = all((target/p).read_bytes()==item['objects'][value[2]]
                       and bool((target/p).stat().st_mode & 0o100)==(value[0]=='100755') for p,value in after.items())
        check(reviewed and all(not (target/p).exists() for p in before.keys()-after.keys()),'final review failed')
        packets['final'] = dict(brief=transfer('review',failure),applied=item['patch'],
                                resolved=failure,verified=item['inventory'],primary=item['main'])
        ready = bool(reviewed and not verify(target,after) and failure==[source])
        packets['readiness'] = dict(endpoint='fixture PR and CI readiness',ready=ready,head=case,target=item['parent'])
    elapsed = time.monotonic()-started
    # Keep provider encoding cost out of controller wall time. One input copy per stage.
    # Only for counting, bind volatile fixture IDs to a common deterministic representation.
    # All actual observations, original digests, code and check results are verified above.
    import uuid
    substitutions = {val:str(uuid.uuid5(uuid.NAMESPACE_URL,case+kind))
                     for kind,val in (('task',tid.split('-',1)[1]),
                                      ('pending',task['parent_pending_ids'][0].split('-',1)[1]),
                                      ('receipt',task['processing_run_id'].split('-',1)[1]))}
    for key in ('snapshot','source_hash'):
        if obs.get(key):
            substitutions[obs[key]] = focus.digest([case,key])
    units = {}
    for name,data in packets.items():
        text = focus.encode(data).decode()
        for volatile,constant in substitutions.items():
            text = text.replace(volatile,constant)
        units[name] = measure(text)
    return dict(arm=arm,case=case,regime=regime,ready=ready,seconds=elapsed,units=units,
                identity=item['inventory'],negative=failure==[source],corrections=1)


def summarize(rows):
    expected = {(case,arm,r) for case in CASES for arm in ARMS for r in ('cold','repeat')}
    check(len(rows)==len(expected) and {(r['case'],r['arm'],r['regime']) for r in rows}==expected,'missing pair')
    for case in CASES:
        check(len({r['identity'] for r in rows if r['case']==case})==1,'different endpoint')
    check(all(r['negative'] is True and r['corrections']==1 for r in rows),'missing negative or repair')
    result = {}
    clusters = {}
    for arm in ARMS:
        sample = [r for r in rows if r['arm']==arm]
        n = sum(r['ready'] for r in sample)
        total = sum(sum(r['units'].values()) for r in sample)
        clusters[arm] = {case:sum(sum(r['units'].values()) for r in sample if r['case']==case) for case in CASES}
        times = sorted(r['seconds'] for r in sample)
        result[arm] = dict(total=total,accepted=n,per_accepted=total/n if n else None,
                           cold_median=statistics.median(r['seconds'] for r in sample if r['regime']=='cold'),
                           repeat_median=statistics.median(r['seconds'] for r in sample if r['regime']=='repeat'),
                           median=statistics.median(times),p95=times[(95*len(times)-1)//100],
                           provider_gross=None,blind=None,qualified=False)
        a,b = result['filtered']['per_accepted'], result[arm]['per_accepted']
        result[arm]['factor'] = a/b if a and b else None
        randomizer = random.Random(1729)
        ratios = []
        for _ in range(2000):
            keys = randomizer.choices(CASES,k=len(CASES))
            ratios.append(sum(clusters['filtered'][k] for k in keys)/sum(clusters[arm][k] for k in keys))
        ratios.sort()
        result[arm]['fixed_workload_interval'] = [ratios[49],ratios[1949]]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unit',choices=('bytes','o200k_base'),default='bytes')
    args = parser.parse_args()
    if args.unit=='bytes':
        measure = lambda s: len(s.encode())
    else:
        import tiktoken
        encoder = tiktoken.get_encoding('o200k_base')
        measure = lambda s: len(encoder.encode_ordinary(s))
    rows = []
    with tempfile.TemporaryDirectory() as td:
        old = baseline(Path(td).resolve())
        current = module(SCRIPTS/'workflow-state.py')
        for i,case in enumerate(CASES):
            item = material(case)
            order = list(ARMS)
            order = order[i%len(order):] + order[:i%len(order)]
            for regime in ('cold','repeat'):
                for arm in order:
                    rows.append(trial(item,arm,regime,old,current,measure))
                order.reverse()
    print(json.dumps(dict(version=1,baseline=BASE,unit=args.unit,rows=rows,summary=summarize(rows),
                          effects='offline',defaults=DEFAULTS),indent=2))


if __name__ == '__main__':
    main()
