#!/usr/bin/env python3
"""Run the same accepted operation through a local llama.cpp server with cache reads off and on."""
import argparse
import importlib.util
import json
from pathlib import Path
import urllib.request
import uuid


spec = importlib.util.spec_from_file_location('paired_measure', Path(__file__).with_name('measure.py'))
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)


class LocalHost:
    provider, start_tool, resume_tool = 'llama.cpp', 'chat/completions new context', 'chat/completions continued context'

    def __init__(self, url, model, root, cache):
        self.url, self.model, self.root, self.cache = url, model, root, cache
        self.turns, self.history = {}, {}

    def ask(self, step, prompt, context=None):
        context = context or str(uuid.uuid4())
        history = self.history.setdefault(context, [])
        history.append({'role': 'user', 'content': prompt})
        (self.root / (step + '.prompt')).write_text(prompt)
        data = {'model': self.model, 'messages': history, 'temperature': 0, 'max_tokens': 400,
                'cache_prompt': self.cache}
        string = {'type': 'string'}
        ids = {'type': 'array', 'items': string}
        schemas = {'coordinator-plan': {'research': string, 'retry': ids, 'hold': ids},
                   'resolver-answer': {'answer': {'type': 'string', 'enum': ['accept', 'revise']}, 'rationale': string},
                   'coordinator-review': {'accepted': {'type': 'boolean'}, 'rationale': string}}
        if step in schemas:
            properties = schemas[step]
            data['response_format'] = {'type': 'json_schema', 'json_schema': {'name': 'reply', 'schema': {
                'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}}}
        request = urllib.request.Request(self.url + '/v1/chat/completions',
                                         headers={'Content-Type': 'application/json'}, data=json.dumps(data).encode())
        with urllib.request.urlopen(request, timeout=120) as response:
            row = json.load(response)
        paired.save(self.root / (step + '.events'), row)
        message = row['choices'][0]['message']['content'].strip()
        history.append({'role': 'assistant', 'content': message})
        usage, timings = row['usage'], row['timings']
        read = usage['prompt_tokens_details']['cached_tokens']
        total = usage['total_tokens']
        if (total != usage['prompt_tokens'] + usage['completion_tokens'] or read != timings['cache_n']
                or total != timings['prompt_n'] + timings['cache_n'] + timings['predicted_n']
                or (not self.cache and read != 0)):
            raise ValueError('local inference timings disagree with counted request or cache policy')
        self.turns.setdefault(context, []).append({'id': row['id'], 'phase': step, 'model': Path(row['model']).name,
            'total': total, 'non_read_input': usage['prompt_tokens'] - read, 'cache_read': read,
            'output': usage['completion_tokens'], 'cache_write': None, 'receipt_sha256': paired.sha(self.root / (step + '.events'))})
        return context, message

    def traces(self):
        return [{'provider': self.provider, 'context_id': context, 'requests': rows}
                for context, rows in self.turns.items()]


def summarize(result):
    issues, ids, arms = [], set(), {}
    for pair in result['pairs']:
        samples = []
        for mode in ('baseline', 'candidate'):
            episode = pair[mode]
            if (not episode['outcome']['accepted'] or episode['outcome_sha256'] != paired.meter.checksum(episode['outcome'])
                    or {row['context_id'] for row in episode['scope']['actors']} != set(episode['host_contexts'])
                    or {row['context_id'] for row in episode['traces']} != set(episode['host_contexts'])):
                issues.append('incomplete operation or actor inventory')
            rows = [r for t in episode['traces'] for r in t['requests']]
            for row in rows:
                if (row['id'] in ids or row['total'] != row['non_read_input'] + row['cache_read'] + row['output']
                        or (pair['condition'] == 'cache-disabled' and row['cache_read'])):
                    issues.append('duplicate request or invalid cache counters')
                ids.add(row['id'])
            samples.append({'tokens': sum(r['total'] for r in rows), 'read': sum(r['cache_read'] for r in rows),
                            'requests': len(rows)})
        if (pair['baseline']['workload_sha256'] != pair['candidate']['workload_sha256']
                or pair['baseline']['outcome_sha256'] != pair['candidate']['outcome_sha256']):
            issues.append('accepted workload differs')
        arms[pair['condition']] = {'baseline': samples[0], 'candidate': samples[1],
                                   'ratio': samples[0]['tokens'] / samples[1]['tokens']}
    if issues:
        raise ValueError('; '.join(issues))
    return arms


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url')
    parser.add_argument('--model')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--replay', type=Path)
    args = parser.parse_args()
    if args.replay:
        report = json.loads(args.replay.read_bytes())
    else:
        if not (args.output and args.url and args.model):
            parser.error('specify --url, --model and a new --output directory')
        args.output.mkdir()
        report = {'schema': 1, 'provider': 'llama.cpp', 'pairs': []}
        for cache, order in [(False, ('baseline', 'candidate')), (True, ('candidate', 'baseline'))]:
            condition = 'cache-enabled' if cache else 'cache-disabled'
            pair = {'condition': condition}
            for arm in order:
                pair[arm] = paired.episode(args.output / (condition + '-' + arm), arm, args.url, args.model, cache,
                                           host_factory=LocalHost)
                paired.save(args.output / (condition + '-' + arm + '.json'), pair[arm])
            report['pairs'].append(pair)
        paired.save(args.output / 'experiment.json', report)
    print(json.dumps(summarize(report), indent=2))


if __name__ == '__main__':
    main()
