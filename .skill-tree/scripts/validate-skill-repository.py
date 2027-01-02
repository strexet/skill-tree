#!/usr/bin/env python3
"""Validate portable source structure, generated resources and document rules."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

# Preserve exact decision inputs after contextual review of demonstrative references.
REVIEWED_ARCHIVES={
    'history/research/processing115-plan-v1.md':'96744edb2814d4ac201ddd943237b55d2432869b103c2cf4bbf7d3e1d4cec982',
    'history/research/processing115-plan.md':'7c0c502bfa81a0613989dbe34f8cfd9ff83f967d8da5a45b2cf5c851acb5cb40',
}

GDD_REPORT = 'tests/fixtures/director/gdd-evidence/report.json'
GDD_SOURCES = (
    'common/scripts/director-plan-adapters.py',
    'common/scripts/director-evidence.py',
    'domains/director/capabilities.json',
    'tests/test-director-gdd-evidence-fixture.py',
    'tests/fixtures/director/gdd-evidence/accepted-rule.json',
)


def gdd_source_digests(core):
    return {path: hashlib.sha256((core / path).read_bytes()).hexdigest() for path in GDD_SOURCES}


def gdd_source_errors(core):
    try:
        report = json.loads((core / GDD_REPORT).read_bytes())
        expected = gdd_source_digests(core)
    except (OSError, ValueError) as error:
        return [f'Cannot verify Director GDD fixture source evidence: {error}']
    recorded = report.get('source_digests') if isinstance(report, dict) else None
    if not isinstance(recorded, dict):
        return ['Director GDD fixture report has no source digests']
    mismatched = sorted(path for path in expected.keys() | recorded.keys()
                        if expected.get(path) != recorded.get(path) or path not in expected)
    if mismatched:
        return ['Refresh Director GDD evidence through the fixture for ' + ', '.join(mismatched)]
    return []


# Raising the supported upgrade floor is an explicit validator change.
MIGRATION_FLOOR = '0.13.0'


def release_route_errors(changelog, migrations, version, floor=MIGRATION_FLOOR):
    """Require a release migration route for every changelog version from the floor below the current version."""
    key = lambda value: tuple(int(part) for part in value.split('.'))
    headings = re.findall(r'(?m)^## (\d+\.\d+\.\d+) \(\d{4}-\d{2}-\d{2}\)$', changelog)
    routes = migrations.get('routes') if isinstance(migrations, dict) else None
    if not isinstance(version, str) or not re.fullmatch(r'\d+\.\d+\.\d+', version):
        return ['Package version must be a release version']
    if not isinstance(routes, dict):
        return ['Release migrations require a routes object']
    errors = [] if headings[:1] == [version] else [f'Current version {version} must be the top changelog heading']
    required = {value for value in headings if key(floor) <= key(value) < key(version)}
    if key(floor) < key(version):
        required.add(floor)
    errors.extend(f'Release migration route missing for {value}' for value in sorted(required - routes.keys(), key=key))
    errors.extend(f'Release migration route {value} must be a changelog version below {version}'
                  for value in sorted(routes) if value not in headings or key(value) >= key(version))
    return errors


def art_report_errors(core, script=None):
    reports = sorted((core/'history/validation').glob('[23]d-*/report.json'))
    if not reports:
        return []
    script = script or core/'common/scripts/3d-workshop.py'
    if not script.is_file():
        return ['Art reports require common/scripts/3d-workshop.py']
    spec = importlib.util.spec_from_file_location('art_workshop', script)
    workshop = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(workshop)
    errors = []
    for path in reports:
        try:
            _, issues = workshop.portable_report(workshop.read_art_report(path))
        except (ValueError, OSError, RecursionError) as error:
            issues = [str(error)]
        errors.extend(f'{path.relative_to(core)} {message}' for message in issues)
    return errors


def validate(strict=False):
    core=Path(__file__).resolve().parents[1];repo=core.parent;errors=[]
    rulepath=core/'common/scripts/validate-document-rules.py';spec=importlib.util.spec_from_file_location('document_rules',rulepath);rules=importlib.util.module_from_spec(spec);spec.loader.exec_module(rules)
    errors.extend(art_report_errors(core))
    local_roots=(core/'installation',core/'local/run-stories')
    mapping=json.loads((core/'config/resource-map.json').read_text())
    for rel in ['AGENTS.md','README.md','LICENSE','package.json','install.sh','install.ps1']:
        if not (repo/rel).is_file():errors.append('Missing root entrypoint: '+rel)
    if json.loads((repo/'package.json').read_text()).get('license')!='MIT':errors.append('Package license must remain MIT')
    registry=json.loads((core/'config/flavors.json').read_text())
    if json.loads((repo/'package.json').read_text()).get('version')!=registry.get('release_version'):errors.append('Package version and flavor registry release_version disagree')
    for path in core.rglob('*'):
        # Installed snapshots have separate receipt verification. Run stories are machine-local.
        if any(path.is_relative_to(root) for root in local_roots):continue
        if any(part in {'__pycache__','artifacts','.git'} for part in path.parts):continue
        if path.name in {'.writer-lock','.transaction.json'}:continue
        relative=path.relative_to(core).as_posix()
        if rules.local_evidence(relative):continue
        if rules.invalid_owned_name(relative):errors.append('Invalid owned name: '+relative)
        if path.suffix=='.py':
            try:ast.parse(path.read_text())
            except SyntaxError as exc:errors.append(str(exc))
    operations=json.loads((core/'templates/operations.json').read_text())
    core_names=registry.get('core_operations',[])
    expected={}
    for flavor,recipe in registry['flavors'].items():
        names=[*core_names,*recipe.get('operations',[])]
        if not names or len(names)!=len(set(names)) or set(names)-set(mapping):
            errors.append('Invalid flavor operation membership: '+flavor)
        expected[flavor]=set(names)
    actual={(p.parent.parent.name,p.parent.name) for p in (core/'skills').glob('*/*/SKILL.md')}
    if actual!={(flavor,name) for flavor,names in expected.items() for name in names}:
        errors.append('Generated skill catalog and flavor operation membership disagree')
    declared=set().union(*expected.values())
    if declared!=set(mapping) or declared!=set(operations):errors.append('Flavor membership, operation templates and resource map disagree')
    for flavor,names in expected.items():
      for name in sorted(names & set(mapping)):
        resources=mapping[name];package=core/'skills'/flavor/name
        if not (package/'SKILL.md').is_file():continue
        text=(package/'SKILL.md').read_text()
        if not re.fullmatch(r'skill-tree-[a-z0-9]+(?:-[a-z0-9]+)*',name) or len(name)>64:errors.append('Invalid skill name: '+name)
        match=re.match(r'---\n(.*?)\n---\n',text,re.S)
        if not match or 'name: '+name+'\n' not in match[1]+'\n':errors.append('Invalid frontmatter: '+name)
        if match:
            desc=re.search(r'(?m)^description: (.+)$',match[1])
            if not desc or len(desc[1])>1024:errors.append('Invalid description: '+name)
        for rel in re.findall(r'(?:references|scripts)/[a-z0-9-]+\.[a-z]+',text):
            if not (package/rel).is_file():errors.append('Missing local resource: '+name+'/'+rel)
        if '../' in text or '/Users/' in text:errors.append('Nonportable skill entrypoint: '+name)
        for group,files in resources.items():
            for dest,source in files.items():
                if not (package/group/dest).is_file() or not (core/source).is_file():errors.append('Missing mapped resource: '+name+'/'+dest)
        metadata=package/'agents/openai.yaml'
        if not metadata.is_file():errors.append('Missing UI metadata: '+name)
    result=subprocess.run([sys.executable,str(core/'scripts/sync-skill-references.py'),'--check'],capture_output=True,text=True)
    if result.returncode:errors.append(result.stderr.strip())
    matrix=json.loads((core/'config/providers.json').read_text());ids=[p['id'] for p in matrix['providers']]
    if len(ids)!=len(set(ids)):errors.append('Duplicate provider ID')
    for p in matrix['providers']:
        probes=p.get('detect',[])
        if probes and all(d.get('kind')=='directory' for d in probes) and not p.get('soft'):errors.append('Directory-only provider must be soft: '+p['id'])
    if strict:
        if 'director' in registry['flavors']:
            errors.extend(gdd_source_errors(core))
        try:errors.extend(release_route_errors((repo/'changelog.md').read_text(),json.loads((core/'config/release-migrations.json').read_text()),json.loads((repo/'package.json').read_text()).get('version')))
        except (OSError,ValueError) as error:errors.append(f'Cannot verify release migration routes: {error}')
        for path in [*core.rglob('*.md'),repo/'README.md',repo/'AGENTS.md',repo/'CLAUDE.md',repo/'GEMINI.md']:
            if any(path.is_relative_to(root) for root in local_roots):continue
            if path.is_relative_to(core) and rules.local_evidence(path.relative_to(core).as_posix()):continue
            if 'fixtures' not in path.parts and 'artifacts' not in path.parts:
                archived=REVIEWED_ARCHIVES.get(path.relative_to(core).as_posix()) if path.is_relative_to(core) else None
                reviewed=archived is not None and hashlib.sha256(path.read_bytes()).hexdigest()==archived
                errors.extend(rules.check(path,warnings_as_errors=not reviewed))
    manifest=core/'skill-tree.json'
    if manifest.exists():
        validator=core/'common/scripts/validate-repository-documentation.py'
        spec=importlib.util.spec_from_file_location('repository_documentation',validator);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        errors.extend(module.validate_manifest(repo)['errors'])
    return {'ok':not errors,'errors':errors}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--strict',action='store_true');parser.add_argument('--format',choices=['text','json'],default='text');args=parser.parse_args(argv);result=validate(args.strict)
    print(json.dumps(result,indent=2) if args.format=='json' else ('skill repository valid' if result['ok'] else '\n'.join(result['errors'])));return int(not result['ok'])
if __name__ == '__main__':
    sys.dont_write_bytecode = True
    raise SystemExit(main())
