"""Read only the indexed sessions. Never export raw messages, paths or tool arguments."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import tiktoken

ENC = tiktoken.get_encoding('o200k_base')


def tokens(text):
    return len(ENC.encode_ordinary(text))


def digest(text):
    return hashlib.sha256(text.encode()).digest()


def category(name, args):
    if name.startswith('mcp__playwright__browser_'):
        return 'pw_' + name.split('browser_', 1)[1]
    if name == 'Bash':
        cmd = args.get('command', '')
        if re.search(r'(dev_loop|kickoff)\.py[\x22\x27]?\s+status\b', cmd):
            return 'status'
        if re.search(r'\b(pytest|vitest|pnpm (?:run )?(?:test|lint|typecheck))\b', cmd):
            return 'test'
        return 'shell'
    return name if name in {'Read','Grep','Glob','Skill','Agent','Edit','Write'} else 'other'


def distinct_lines(text, seen):
    # Compare only within this source, never imply that deleting lines is safe.
    lines = {line for line in text.splitlines() if len(line.strip()) >= 24}
    common = lines & seen
    seen.update(lines)
    return sum(map(tokens, common))


def scan(path, metrics, sizes, repeats):
    pending, prior, last_status = {}, {}, {}
    notified, msg_ids, calls, briefs = set(), set(), set(), set()
    lines_seen = set()
    epoch = 0
    snapshot = None
    wait = False
    last_notice = False
    metrics['files'] += 1
    with path.open('rb') as stream:
        for raw in stream:
            if b'"message"' not in raw and b'compact_boundary' not in raw:
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                metrics['malformed'] += 1
                continue
            if event.get('subtype') == 'compact_boundary':
                epoch += 1
                metrics['boundaries'] += 1
            role = event.get('type')
            if role not in ('assistant','user'):
                continue
            msg = event.get('message') or {}
            parts = msg.get('content', [])
            if isinstance(parts, str):
                parts = [{'type':'text','text':parts}]
            if not isinstance(parts, list):
                continue
            mid = msg.get('id')
            if role=='assistant' and mid and mid not in msg_ids:
                msg_ids.add(mid)
                usage = msg.get('usage') or {}
                metrics['responses'] += 1
                metrics['usage_records'] += bool(usage)
                metrics['cache_read_records'] += bool(usage.get('cache_read_input_tokens'))
                last_notice = False
            for block in parts:
                if not isinstance(block, dict):
                    continue
                if block.get('type') == 'text' and role=='user':
                    text = block.get('text','')
                    for key,body in re.findall(r'<task-notification>.*?<task-id>(.*?)</task-id>.*?<result>(.*?)</result>.*?</task-notification>',text,re.S):
                        if key in notified:
                            continue
                        notified.add(key)
                        metrics['notices'] += 1
                        metrics['adjacent_notices'] += last_notice
                        last_notice = True
                        sizes['notice'] += tokens(body)
                    continue
                if block.get('type')=='tool_use':
                    key = block['id']
                    if key in calls:
                        continue
                    calls.add(key)
                    args = block.get('input') or {}
                    kind = category(block['name'],args)
                    pending[key] = (kind,args,block['name'])
                    if kind=='Agent':
                        prompt = args.get('prompt','')
                        metrics['briefs'] += 1
                        metrics['brief_tokens'] += tokens(prompt)
                        metrics['brief_reused_lines'] += distinct_lines(prompt,briefs)
                    if kind.startswith('pw_'):
                        metrics['consecutive_waits'] += wait and kind=='pw_wait_for'
                        wait = kind=='pw_wait_for'
                        if snapshot:
                            ref=args.get('ref') or args.get('target')
                            if isinstance(ref,str) and re.fullmatch(r'e[0-9]+',ref):
                                hits=[i for i,line in enumerate(snapshot) if f'[ref={ref}]' in line]
                                if len(hits)==1:
                                    mid=hits[0]
                                    metrics['next_ref_n']+=1
                                    metrics['next_ref_full']+=tokens('\n'.join(snapshot))
                                    metrics['next_ref_excerpt']+=tokens('\n'.join(snapshot[max(0,mid-3):mid+4]))+32
                            snapshot=None
                    continue
                if block.get('type')!='tool_result':
                    continue
                pair = pending.pop(block.get('tool_use_id'),None)
                if not pair:
                    continue
                kind,args,name = pair
                data = block.get('content') or []
                text = data if isinstance(data,str) else '\n'.join(x.get('text','') for x in data if isinstance(x,dict))
                if not text:
                    continue
                size = tokens(text)
                metrics['n_'+kind] += 1
                sizes[kind] += size
                addr = (kind,digest(text))
                if addr in prior:
                    repeats[kind] += size
                    if epoch > prior[addr] and kind=='Read':
                        metrics['reread_across_boundary'] += size
                prior[addr] = epoch
                if kind=='Read' or (kind=='shell' and re.search(r'\b(rg|grep|cat|sed|head|tail|Get-Content|Select-String)\b',args.get('command',''))):
                    # Proxy for repetition, not a removable token estimate.
                    lines=text.splitlines()
                    long_lines=[line for line in lines if len(line.strip())>=32]
                    common=[line for line in long_lines if digest(line) in lines_seen]
                    lines_seen.update(map(digest,long_lines))
                    if common:
                        metrics['repeat_lines_tokens']+=tokens('\n'.join(common))
                        metrics['repeat_lines_calls']+=1
                if kind=='pw_snapshot' and size>500:
                    lines=text.splitlines()
                    snapshot=lines
                    refs=[i for i,l in enumerate(lines) if 'ref=' in l and re.search('button|textbox|combobox',l)]
                    if refs:
                        mid=refs[len(refs)//2]
                        metrics['snapshot_n']+=1
                        metrics['snapshot_full']+=size
                        metrics['snapshot_local']+=tokens('\n'.join(lines[max(0,mid-3):mid+4]))+32
                if kind=='other':
                    label = name if name in ('SendMessage','TaskOutput','ToolSearch','TaskList','TaskUpdate','TaskCreate','AskUserQuestion') else 'misc'
                    metrics['other_'+label] += size
                if kind=='shell':
                    cmd=args.get('command','')
                    tags={'review':r'review_rounds|review_ledger|codex_round','inspect':r'\b(rg|grep|cat|sed|head|tail|Get-Content|Select-String)\b','git':r'\bgit\s','state':r'impl_package_state|dev_loop|kickoff','provider':r'\b(claude|codex)\s+-','script':r'\b(python|node|pwsh|powershell)\b'}
                    tag=next((k for k,rx in tags.items() if re.search(rx,cmd)), 'rest')
                    metrics['shell_'+tag]+=size
                    if size>2000:
                        metrics['shell_big_n']+=1
                        metrics['shell_big_tokens']+=size
                        metrics['shell_big_'+tag]+=size
                if kind=='Read' and size>2000:
                    metrics['read_big_n']+=1
                    metrics['read_big_tokens']+=size
                if kind=='test' and not block.get('is_error') and size>500:
                    if re.search(r'(?im)^\s*(?:Tests|Test Files|Test Suites|[= ]+\d+ passed)\b', text) and not re.search(r'(?i)\b(?:failed|error|warn|warning|skipped|incomplete)\b',text):
                        metrics['success_candidate_n']+=1
                        metrics['success_candidate_body']+=size
                        metrics['success_candidate_short']+=tokens('\n'.join(l for l in text.splitlines() if re.search(r'(?i)\b(passed|tests|duration|suites)\b',l)))+24
                if kind=='Read' and (args.get('file_path') or '').lower().endswith(('skill.md','agents.md','claude.md','memory.md')):
                    metrics['explicit_instructions'] += size
                if kind=='status':
                    cmd = args['command'].strip()
                    if cmd in last_status:
                        old = last_status[cmd]
                        metrics['status_pairs'] += 1
                        metrics['status_pair_tokens'] += size
                        metrics['status_delta'] += tokens('\n'.join(line for line in text.splitlines() if line not in old))
                    last_status[cmd] = set(text.splitlines())
                if kind=='test':
                    if block.get('is_error'):
                        metrics['failed_test_calls'] += 1
                        metrics['failed_test_tokens'] += size
                    if size>500:
                        metrics['large_tests'] += 1
                        metrics['large_test_tokens'] += size
                if kind in ('pw_snapshot','pw_wait_for','pw_click','pw_navigate'):
                    if size>500:
                        metrics['large_pw'] += 1
                        metrics['large_pw_tokens'] += size


def run(root, paths):
    result = {}
    for scope in ('parent','child'):
        m,s,r = Counter(),Counter(),Counter()
        for rel in sorted(set(paths)):
            path=(root/rel).resolve()
            if not path.is_relative_to(root.resolve()) or path.suffix!='.jsonl':
                raise ValueError('Invalid source')
            if ('subagents' in Path(rel).parts)==(scope=='child'):
                scan(path,m,s,r)
        result[scope] = dict(metrics=m,text_tokens=s,exact_repeats=r)
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('notices',type=Path)
    ap.add_argument('blind',type=Path)
    ap.add_argument('--root',type=Path,default=Path.home()/'.claude/projects')
    args=ap.parse_args()
    rows=json.loads(args.notices.read_text())+[json.loads(line) for line in args.blind.read_text().splitlines()]
    print(json.dumps(run(args.root,[r['source'] for r in rows]),indent=2))
