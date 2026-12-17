"""Index local decision points. No network, no transcript text in the index."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
import tempfile


def events(path):
    pending = {}
    with path.open('rb') as stream:
        for number, line in enumerate(stream, 1):
            if not any(t in line for t in (b'"tool_use"', b'"tool_result"')):
                continue
            try:
                parts = json.loads(line).get('message', {}).get('content')
            except ValueError:
                continue
            if not isinstance(parts, list):
                continue
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if part.get('type') == 'tool_use':
                    name = part.get('name', '')
                    cmd = part.get('input', {}).get('command', '')
                    if name.startswith('mcp__playwright__browser_'):
                        kind = name.split('browser_', 1)[1]
                    elif name == 'Agent':
                        kind = 'worker'
                    elif name == 'Bash' and re.search(r'(dev_loop|kickoff)\.py[\x22\x27]?\s+status\b', cmd):
                        kind = 'status'
                    else:
                        continue
                    pending[part['id']] = (kind, number)
                elif part.get('type') == 'tool_result':
                    item = pending.pop(part.get('tool_use_id'), None)
                    if not item or not part.get('content'):
                        continue
                    kind, start = item
                    data = part['content']
                    text = data if isinstance(data, str) else ''.join(x.get('text','') for x in data if isinstance(x,dict))
                    if kind == 'worker' and (len(text)<400 or 'launched' in text.lower()[:200]):
                        continue
                    yield dict(kind=kind, call=start, cutoff=number, chars=len(text),
                               error=bool(part.get('is_error')), identity=part['tool_use_id'])


def collect(root, dest):
    files = sorted(root.glob('D--CodeSpace-kaispan-dev*/**/*.jsonl'), key=lambda p:-p.stat().st_mtime)
    counts = collections.Counter()
    seen = set()
    with (dest/'blind.jsonl').open('x') as blind, (dest/'followup.jsonl').open('x') as later:
        for path in files:
            if not any(t in path.name for t in ['agent-', '-']):
                continue
            if 'subagents' in path.parts and b'mcp__playwright__browser_' not in path.read_bytes():
                continue
            rows = list(events(path))
            groups = set()
            for i, row in enumerate(rows):
                kind = row['kind']
                group = {'click':'click','take_screenshot':'evidence','worker':'worker','status':'status','wait_for':'wait'}.get(kind)
                if not group or group in groups or counts[group]>=10 or row['identity'] in seen:
                    continue
                if group == 'status' and not any(r['kind']=='status' for r in rows[:i]):
                    continue
                seen.add(row['identity'])
                groups.add(group)
                counts[group]+=1
                key = hashlib.sha256(row['identity'].encode()).hexdigest()[:16]
                print(json.dumps(dict(id=key, source=str(path.relative_to(root)), **row)), file=blind)
                print(json.dumps(dict(id=key, next_indexed=rows[i+1]['kind'] if i+1<len(rows) else None)), file=later)
            if sum(counts.values())==50:
                break
    return counts


def replay(root, row):
    path = (root / row['source']).resolve()
    if not path.is_relative_to(root.resolve()) or path.suffix != '.jsonl':
        raise ValueError('Unexpected transcript location')
    selected = []
    with path.open('rb') as stream:
        for number, line in enumerate(stream, 1):
            if number in (row['call'], row['cutoff']):
                field = 'id' if number == row['call'] else 'tool_use_id'
                part = next(x for x in json.loads(line)['message']['content']
                            if x.get(field) == row['identity'])
                selected.append(part)
            if number == row['cutoff']:
                break
    if len(selected) != 2:
        raise ValueError('Source no longer matches index')
    return selected


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=Path.home()/'.claude/projects')
    parser.add_argument('--index', type=Path, help='Validate a previously generated blind.jsonl')
    parser.add_argument('--show', help='Display one private event locally by id')
    args = parser.parse_args()
    if args.index:
        checked = 0
        for line in args.index.read_text(encoding='utf8').splitlines():
            row = json.loads(line)
            if not args.show or args.show == row['id']:
                pair = replay(args.root, row)
                if args.show:
                    print(json.dumps(pair, ensure_ascii=False))
                checked += 1
        print('Replayed:', checked)
        raise SystemExit(0 if checked else 1)
    dest = Path(tempfile.mkdtemp(prefix='decision-replay-'))
    print(dest, collect(args.root, dest))
