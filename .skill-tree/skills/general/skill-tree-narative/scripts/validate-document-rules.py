#!/usr/bin/env python3
"""Report located errors and review warnings in owned Markdown prose."""
import argparse
import json
from pathlib import Path
import re

EXCEPTIONS={'SKILL.md','README.md','AGENTS.md','CLAUDE.md','GEMINI.md','LICENSE','package.json','package-lock.json'}
PRONOUNS=re.compile(r"\b(?:i|me|my|mine|we|us|our|ours|you|your|yours|he|him|his|she|her|hers|they|them|their|theirs|it|its|itself)\b",re.I)
DEMONSTRATIVES=re.compile(r'\b(?:this|these|those|that)\b',re.I)
HISTORY=re.compile(r'\b(?:previous version|formerly|used to|last updated|last verified|added by owner|historical documents)\b',re.I)
NON_ENGLISH=re.compile(r'[\u0400-\u052f\u0590-\u08ff\u3040-\u30ff\u3400-\u9fff]+')

EXTERNAL_NAMES={'tests/fixtures/task-processing/skills/productivity/writing-for-agents/SKILL-MECHANICS.md'}
RETAINED=re.compile(r'run-evidence/wr-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/retained/[0-9a-f]{64}/\.skill-tree(?:/.*)?')


def local_evidence(relative):
    return relative == 'local/zavod-performance/.gitignore' or bool(RETAINED.fullmatch(relative))


def invalid_owned_name(relative):
    name=Path(relative).name
    return (name not in EXCEPTIONS and relative not in EXTERNAL_NAMES
            and not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*(?:\.[a-z0-9]+)*',name))


def changed_source_errors(root, paths):
    """Check selected source inputs without running code from the candidate."""
    import hashlib
    core=root/'.skill-tree'
    manifest=core/'skill-tree.json'
    digests=json.loads(manifest.read_text()).get('source_digests',{}) if manifest.is_file() else {}
    errors=[]
    for name in paths:
        path=Path(name)
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('Expected a repository-relative source path')
        target=root/path
        if not target.resolve().is_relative_to(root.resolve()):
            raise ValueError('Source path leaves the checkout')
        if not target.is_file():
            if name in digests:
                errors.append('Removed source remains in the manifest: '+name)
            continue
        if path.parts[0]=='.skill-tree':
            rel=path.relative_to('.skill-tree')
            if (rel.parts[:1]==('installation',) or rel.parts[:2]==('local','run-stories')
                    or 'artifacts' in rel.parts or local_evidence(rel.as_posix())):
                continue
            for part in [*reversed(rel.parents),rel]:
                if part.name and invalid_owned_name(part.as_posix()):
                    errors.append('Invalid owned name: '+part.as_posix())
            registered=rel.parts[0] in {'common','scripts','lib','templates','domains','config','bin','src','documents'}
            if (name in digests or (registered and manifest.exists() and name!='.skill-tree/documents/future.json')):
                if digests.get(name)!=hashlib.sha256(target.read_bytes()).hexdigest():
                    errors.append('Refresh the manifest source digest: '+name)
        elif name not in {'AGENTS.md','README.md','CLAUDE.md','GEMINI.md'}:
            continue
        if path.suffix=='.md' and 'fixtures' not in path.parts:
            errors.extend(check(target,warnings_as_errors=True))
    return list(dict.fromkeys(errors))


def prose(text):
    """Mask literal spans while preserving source offsets and line breaks."""
    patterns=[r'<!--.*?-->',r'(?m)^\s*```[^\n]*\n.*?^\s*```[^\n]*(?:\n|$)',r'(?m)^\s*~~~[^\n]*\n.*?^\s*~~~[^\n]*(?:\n|$)',r'`[^`\n]*`',r'(?<!\w)["\u201c][^"\u201d\n]*["\u201d]',r"(?<!\w)'[^'\n]+'(?!\w)",r'https?://\S+']
    clean=text
    def mask(match):return re.sub(r'[^\n]',' ',match[0])
    for pattern in patterns:clean=re.sub(pattern,mask,clean,flags=re.S)
    clean=re.sub(r'«[^«»\n]*»|\bI/O\b',mask,clean)
    # Link labels remain prose; only destinations are literal identifiers.
    clean=re.sub(r'(?<=\])\([^\n)]*\)',mask,clean)
    return clean

def explicit_context(clean,match):
    """Recognize local noun phrases without inferring subjects across sentences."""
    word=match[0].lower()
    if word=='this':
        # A demonstrative determiner can name an entity directly. Keep standalone
        # subjects and verb phrases visible to the reviewer.
        return bool(re.match(r'[ \t]+(?:command|task|run|file|branch|project|'
                             r'check|change|rule|case|request|path|step|document|repository|queue|'
                             r'operation|report|record|field|value|example|method|function|section|'
                             r'PR|commit|worktree|workflow|item|package|test)\b',clean[match.end():],re.I))
    if word not in {'it','them','their','itself'}:
        return False
    clause=re.split(r'[.!?;:\n]',clean[max(0,match.start()-200):match.start()])[-1].strip()
    if word=='itself':
        return bool(re.search(r'\b(?:the|a|an|no|each|this)\s+[\w-]+(?:\s+[\w-]+){0,2}$',clause,re.I))
    # Only the object before a short connector can supply a local antecedent.
    # Reject coordinated objects and retain a diagnostic for a missing object.
    linked=re.fullmatch(r'(.+?)(?:,?\s+(?:and|then|before|after|when|while)\s+[\w-]+'
                        r'|\s+(?:with|without|by|from|for|to|in|into|on))',clause,re.I)
    if not linked or re.search(r'\b(?:and|or)\b',linked[1],re.I):
        return False
    words=linked[1].lower().split()
    if len(words)<2 or (len(words)<4 and words[0] in {'the','a','an','this'}):
        return False
    noun=words[-1]
    if not re.fullmatch(r'[a-z][\w-]*',noun) or PRONOUNS.fullmatch(noun):
        return False
    plural=noun.endswith('s') and not noun.endswith(('ss','us','is'))
    return plural if word in {'them','their'} else not plural

def diagnostics(text,path=None):
    clean=prose(text);result=[]
    def add(rule,severity,message,start,end):
        line=text.count('\n',0,start)+1;column=start-(text.rfind('\n',0,start)+1)+1
        value={'rule':rule,'severity':severity,'message':message,'line':line,'column':column,'excerpt':text[start:end]}
        if path is not None:value['path']=str(path)
        result.append(value)
    for match in NON_ENGLISH.finditer(clean):add('english-prose','error','English prose required',match.start(),match.end())
    for match in PRONOUNS.finditer(clean):
        if explicit_context(clean,match):continue
        # Unquoted title-case labels require review rather than automatic rejection.
        label=match[0][0].isupper() and match[0].lower() in {'my','your','our'} and re.match(r' +[A-Z][a-z]+',clean[match.end():])
        add('explicit-entity','warning' if label else 'error','Explicit entity required: '+match[0],match.start(),match.end())
    for match in DEMONSTRATIVES.finditer(clean):
        if explicit_context(clean,match):continue
        # Relative clauses and complementizers are grammatical rather than ambiguous subjects.
        previous=clean[:match.start()].rstrip()
        if match[0].lower()=='that' and previous and previous[-1] not in '.!?:\n':continue
        add('entity-reference','warning','Review entity reference: '+match[0],match.start(),match.end())
    for match in HISTORY.finditer(clean):
        if match[0].lower()=='used to' and re.search(r'\b(?:be|is|are|was|were)\s*$',clean[:match.start()],re.I):continue
        add('current-prose','error','Current declarative prose required',match.start(),match.end())
    return sorted(result,key=lambda value:(value['line'],value['column'],value['rule']))

def check_text(text,warnings_as_errors=False):
    return [item['message'] for item in diagnostics(text) if item['severity']=='error' or warnings_as_errors]

def inspect(path):
    try:result=diagnostics(path.read_text(),path)
    except (OSError,UnicodeError) as exc:
        return [{'path':str(path),'line':1,'column':1,'rule':'document-read','severity':'error','message':'Cannot read document: '+str(exc),'excerpt':''}]
    if path.name not in EXCEPTIONS and not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*(?:\.[a-z0-9]+)*',path.name):
        result.insert(0,{'path':str(path),'line':1,'column':1,'rule':'owned-filename','severity':'error','message':'Owned filename requires lowercase kebab-case','excerpt':path.name})
    return result

def describe(item):
    return f"{item.get('path','<text>')}:{item['line']}:{item['column']}: {item['message']}"

def check(path,warnings_as_errors=False):
    return [describe(item) for item in inspect(path) if item['severity']=='error' or warnings_as_errors]

def report(items, strict):
    errors = [describe(item) for item in items if item['severity'] == 'error' or strict]
    warnings = [describe(item) for item in items if item['severity'] == 'warning']
    return {'ok': not errors, 'errors': errors, 'warnings': warnings, 'diagnostics': items}


def compact_report(files, strict):
    paths, rules, groups = {}, {}, []
    failed = False
    for path, items in files:
        rows = []
        for item in items:
            key = (item['rule'], item['severity'], item['message'])
            rows.append([rules.setdefault(key, len(rules)), item['line'], item['column'], item['excerpt']])
            failed |= strict or item['severity'] == 'error'
        groups.append([paths.setdefault(str(path), len(paths)), rows])
    return {'schema': 1, 'strict': strict, 'exit': int(failed), 'paths': list(paths),
            'rules': list(map(list, rules)), 'files': groups}


def decode_compact(data):
    """Expand a compact JSON report without a second filesystem read."""
    def entry(table, index):
        if type(index) is not int or not 0 <= index < len(table):
            raise ValueError('Invalid diagnostic index')
        return table[index]

    if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
            or type(data.get('strict')) is not bool or type(data.get('exit')) is not int
            or any(not isinstance(data.get(key), list) for key in ('paths', 'rules', 'files'))):
        raise ValueError('Invalid compact document report')
    items = []
    try:
        for index, rows in data['files']:
            path = entry(data['paths'], index)
            if not isinstance(path, str) or not isinstance(rows, list):
                raise ValueError('Invalid document group')
            for key, line, column, excerpt in rows:
                rule, severity, message = entry(data['rules'], key)
                if (severity not in ('error', 'warning') or not all(isinstance(s, str) for s in (rule, message, excerpt))
                        or any(type(n) is not int or n < 1 for n in (line, column))):
                    raise ValueError('Invalid document diagnostic')
                items.append(dict(rule=rule, severity=severity, message=message, line=line,
                                  column=column, excerpt=excerpt, path=path))
    except (TypeError, KeyError) as exc:
        raise ValueError('Invalid compact document rows') from exc
    result = report(items, data['strict'])
    if data['exit'] != int(not result['ok']):
        raise ValueError('Inconsistent document verdict')
    return result


def inspect_files(paths):
    for path in paths:
        candidates = sorted(path.rglob('*.md')) if path.is_dir() else [path]
        for candidate in candidates:
            if 'artifacts' not in candidate.parts and 'fixtures' not in candidate.parts:
                yield candidate, inspect(candidate)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', type=Path, nargs='+')
    parser.add_argument('--warnings-as-errors', action='store_true')
    parser.add_argument('--compact', action='store_true', help='Emit indexed per-file diagnostics')
    args = parser.parse_args(argv)
    files = inspect_files(args.paths)
    if args.compact:
        packed = compact_report(files, args.warnings_as_errors)
        print(json.dumps(packed, separators=(',', ':')))
        return packed['exit']
    result = report([item for _, group in files for item in group], args.warnings_as_errors)
    print(json.dumps(result, indent=2))
    return int(not result['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
