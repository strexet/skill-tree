"""Read selected exports.

data = {"directory":"/absolute/private/dir", "files":["a.jsonl"],
        "study_key":"64 hex digits from a random secret"}
Accept JSON, arrays, JSONL and Claude assistant message envelopes. A result
record describes an entire CLI invocation and is never a single response.
Use start_ms and end_ms in UTC milliseconds, sequence and terminal for stream
boundaries. Missing clock or termination evidence cannot be inferred.
"""
import hmac
import os
from pathlib import Path
import stat

from cost import MAX_INPUT, encode, parse, require


def private_files(root, files):
    path = Path(root)
    require(path.is_absolute() and '..' not in path.parts and path.resolve(strict=True) == path)
    require(type(files) is list and 0 < len(files) <= 256 and len(set(files)) == len(files))
    remaining = MAX_INPUT
    directory = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # Walk the components by descriptor too, so no intermediate link is trusted.
        check = os.open(path.anchor, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in path.parts[1:]:
                following = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=check)
                os.close(check)
                check = following
            require(os.path.samestat(os.fstat(check), os.fstat(directory)))
        finally:
            os.close(check)
        for name in sorted(files):
            require(isinstance(name, str) and name not in ('', '.', '..') and Path(name).name == name)
            attr = os.stat(name, dir_fd=directory, follow_symlinks=False)
            require(stat.S_ISREG(attr.st_mode) and attr.st_size <= remaining)
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                require(os.path.samestat(attr, os.fstat(fd)))
                content = stream.read(remaining + 1)
                after = os.fstat(fd)
                require(len(content) == attr.st_size == after.st_size and
                        attr.st_mtime_ns == after.st_mtime_ns and attr.st_ctime_ns == after.st_ctime_ns)
            remaining -= len(content)
            text = content.decode('utf-8')
            try:
                rows = parse(text)
                rows = rows if isinstance(rows, list) else [rows]
            except ValueError:
                rows = [parse(line) for line in text.splitlines() if line.strip()]
            yield name, rows
    finally:
        os.close(directory)


def count(value):
    require(value is None or type(value) is int and value >= 0)
    return value


def counters(usage):
    split = usage.get('cache_creation')
    require(split is None or isinstance(split, dict))
    short, long = [count((split or {}).get(field)) for field in
                   ('ephemeral_5m_input_tokens', 'ephemeral_1h_input_tokens')]
    fresh, writes, reads, output = [count(usage.get(field)) for field in (
        'input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens')]
    common = dict(fresh_input=fresh, cache_write=writes, cache_read=reads, output=output)
    vector = [fresh, short, long, reads, output]
    valid = None not in vector and writes == short + long
    return dict(counters=vector, common=common, priceable=valid,
                provenance=['missing' if x is None else 'reported' for x in vector])


def run(data):
    key = bytes.fromhex(data['study_key'])
    require(len(key) == 32)
    aliases = {}

    def alias(field, value):
        if value is None:
            return None
        require(isinstance(value, str) and 0 < len(value) <= 1024)
        pair = field, value
        if pair not in aliases:
            aliases[pair] = hmac.new(key, encode(pair).encode(), 'sha256').hexdigest()
        return aliases[pair]

    records = []
    for name, rows in private_files(data['directory'], data['files']):
        for num, row in enumerate(rows):
            require(isinstance(row, dict) and len(records) < 50000)
            msg = row.get('message', row)
            if not isinstance(msg, dict):
                msg = {}
            kind = row.get('type', 'fragment')
            if kind not in ('assistant', 'start', 'fragment', 'response', 'result', 'resume', 'synthetic'):
                kind = 'other'
            usage = msg.get('usage', {})
            require(isinstance(usage, dict))
            fields = {k: row.get(k) for k in ('origin', 'endpoint', 'client', 'effort', 'effort_source',
                                               'parent', 'attempt', 'provider', 'clock', 'worker')}
            fields.update(session=row.get('sessionId', row.get('session_id')),
                          request=row.get('requestId', row.get('request')),
                          response=msg.get('id', row.get('response')), model=msg.get('model'))
            record = {k: alias(k, v) for k, v in fields.items()}
            for field in ('start_ms', 'end_ms', 'sequence', 'duration_ms', 'duration_api_ms'):
                record[field] = count(row.get(field))
            record.update(counters(usage), file=alias('file', name), line=num + 1, kind=kind,
                          terminal=row.get('terminal') is True or bool(msg.get('stop_reason')),
                          aggregate=kind == 'result')
            records.append(record)
    return dict(study=alias('study', 'version-1'), records=records, files=len(data['files']))
