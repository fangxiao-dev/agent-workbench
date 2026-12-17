"""Local-only transcript replay. Emits counters, never transcript fragments."""
import collections as co
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys
import tiktoken

enc = tiktoken.get_encoding('o200k_base')
T = lambda s: len(enc.encode_ordinary(s))
H = lambda s: hashlib.sha256(s.encode()).hexdigest()
C = co.Counter
ROOT = (Path.home()/'.claude/projects').resolve()


def text(blocks):
    if isinstance(blocks, str):
        return blocks
    return '\n'.join(x.get('text','') for x in blocks or [] if isinstance(x,dict))


def startup(file):
    sizes, hashes = C(), {}
    for raw in file.open('rb'):
        event=json.loads(raw)
        a=event.get('attachment',{})
        k=a.get('type')
        parts={}
        if k=='instructions':
            for f in a['files']:
                name=f['type']
                if name in ('AutoMem','User','Project'):
                    sizes[name]+=T(f['content'])
                    hashes[name]=H(hashes.get(name,'')+H(f['content']))
        if k=='skill_listing':
            parts['skills']=a['content']
            sizes['short_skills']=T('\n'.join(line[:100] for line in a['content'].splitlines()))
        if k in ['agent_listing_delta','deferred_tools_delta']: parts[k]='\n'.join(a['addedLines'])
        if k=='mcp_instructions_delta': parts['mcp']=str(a['addedBlocks'])
        for name,value in parts.items():
            sizes[name]+=T(value)
            hashes[name]=H(hashes.get(name,'')+H(value))
        u=event.get('message',{}).get('usage',{})
        if event['type']=='assistant' and u.get('input_tokens'):
            sizes['visible_parts']=sum(sizes.values())-sizes['short_skills']
            sizes['shadow_saved']=sizes['skills']-sizes['short_skills']
            for i in ['input_tokens','cache_creation_input_tokens','cache_read_input_tokens']:
                sizes[i]=u.get(i,0) or 0
            sizes['reported_total']=sum(sizes[i] for i in ['input_tokens','cache_creation_input_tokens','cache_read_input_tokens'])
            return sizes, hashes
    return C(),{}


def med(rows):
    return {k:statistics.median(r[k] for r in rows) for k in sorted(set().union(*rows))}


# Reversible within one output: only consecutive completely identical lines.
def pack(s):
    import itertools
    if '[repeat:' in s: return s
    out=[]
    for line,group in itertools.groupby(s.splitlines(True)):
        n=sum(1 for _ in group)
        if n>1 and len(line)*n>64 and line.endswith('\n'):
            out.extend([line,f'[repeat:{n-1}]\n'])
        else: out.append(line*n)
    return ''.join(out)


def unpack(s):
    out=[]
    for line in s.splitlines(True):
        m=re.fullmatch(r'\[repeat:(\d+)\]\n',line)
        out.append(out[-1]*int(m[1]) if m else line)
    return ''.join(out)


risk=re.compile(r'(?i)\b(error|fail(?:ed|ure)?|denied|blocked|forbidden|exception|fatal|warning|unless|except|never|not)\b|错误|失败|禁止|不得|反例|除非|但是|阻塞|不可')
identifier=re.compile(r'[A-Za-z_][\w.-]{7,}|[一-鿿]{5,}')


def preview(s):
    lines=s.splitlines()
    keep=set(range(6))|set(range(len(lines)-5,len(lines)))
    for i,line in enumerate(lines):
        if risk.search(line): keep.update([i-1,i,i+1])
    return 'partial; expand by id + line range: 0123456789abcdef\n'+'\n'.join(f'{i+1}: {l}' for i,l in enumerate(lines) if i in keep)


def compare(kind,s,err,following,stats):
    m=stats[kind]; n=T(s)
    if n<=2000:return
    m['n']+=1;m['base']+=n
    z=pack(s)
    if z!=s: assert unpack(z)==s
    m['rle']+=min(T(z),n)
    p=preview(s);cost=T(p)
    if err or cost>=n or '<persisted-output>' in s:
        m['bypass']+=1;m['paired']+=n;m['all_expand']+=n;m['preview_only']+=n
        return
    m['eligible']+=1
    assert all(line in p for line in s.splitlines() if risk.search(line))
    # Held-out following call, not used to select lines. Missing identifier => full reread.
    needles=set(identifier.findall(following))&set(identifier.findall(s))
    miss=not needles or any(x not in p for x in needles)
    m['unknown']+=not needles;m['miss_with_anchor']+=bool(needles) and miss
    m['paired']+=cost+(n+32 if miss else 0)
    m['all_expand']+=cost+n+32;m['preview_only']+=cost
    m['omitted_contrast']+=any(re.search(r'(?i)\b(false|null|without|skip|missing|invalid|reject|else)\b|未|拒绝|缺失',l) and l not in p for l in s.splitlines())


patterns={
 'decision_reason':r'因为|原因|所以|理由|决定|选择|建议', 'rejected':r'否决|不再|不要|放弃|不做',
 'authority':r'授权|允许|批准|禁止|同意|不得', 'blocker':r'阻塞|阻断|卡住|等待|blocked',
 'worker':r'\ba[0-9a-f]{12,20}\b|\bb[a-z0-9]{8}\b', 'revision':r'\b(?=[a-f0-9]*\d)[0-9a-f]{7,40}\b',
 'evidence':r'[\w./-]+\.(?:md|py|tsx?|json|png)(?::\d+)?', 'next':r'下一步|接下来|继续|随后|先做|接着'}


def labels(s):
    for line in s.splitlines():
        if len(line)>350 or len(line)<5 or '<system-' in line: continue
        for k,r in patterns.items():
            m=re.search(r,line,re.I)
            if m:
                anchor=m[0] if k in ['worker','revision','evidence'] else line.strip()
                if len(anchor)>4: yield k,anchor


def freeze(events,keep):
    # Select before consulting any summary. Last two per topic from visible pre-boundary text.
    gold={};notes={};writes=0;state='';tail=[];seen=set()
    for uid,role,s in events:
        if uid in keep:tail.append(s);continue
        if role=='state':state=s;continue
        for k,a in labels(s):
            if (k,a) not in seen:
                gold[k]=([a]+gold.get(k,[]))[:2];seen.add((k,a))
            # Simulated incremental notebook: only last changed value per field.
            if notes.get(k)!=a:
                notes[k]=a;writes+=T(k+': '+a)+8
    return gold,'\n'.join(k+': '+a for k,a in notes.items()),state,'\n'.join(tail),writes,seen


def heldout(frozen,summary,actions):
    # Post-boundary action arguments are used for scoring only, never for writing.
    gold,note,state,tail,_,seen=frozen
    wanted={a for k,a in seen if k in ['worker','revision','evidence'] and a in actions}
    row=C(action_targets=len(wanted), action_samples=bool(actions))
    for tag,body in [('default',summary+'\n'+tail),('plus',summary+'\n'+tail+'\n'+state+'\n'+note)]:
        row['action_'+tag]=sum(a in body for a in wanted)
    return row


def grade(frozen,summary,trigger):
    gold,note,state,tail,writes,_=frozen
    base=summary+'\n'+tail
    m=C(boundaries=1,summary=T(summary),note=T(note),status=T(state),updates=writes,retained_text=T(tail))
    for k,items in gold.items():
        for x in items:
            m[k+'_n']+=1
            for name,ctx in [('summary',summary),('default',base),('state',base+'\n'+state),('plus',base+'\n'+state+'\n'+note)]:
                m[k+'_'+name]+=x in ctx
            if x not in base:m['base_lookup_floor']+=T(x)+32
            if x not in base+'\n'+state+'\n'+note:m['plus_lookup_floor']+=T(x)+32
    m['state_available']=bool(state)
    return m


def evaluate(file,stats,results,seen):
    pending={};calls=set();window=[];history=[];status=set();frozen=None;trigger=None
    hold=None;actions=[]
    def finish():
        if hold:
            meta,prior,summary=hold
            results[meta].update(heldout(prior,summary,'\n'.join(actions)))
    for raw in file.open('rb'):
        e=json.loads(raw);uid=e.get('uuid');role=e['type'];msg=e.get('message',{});b=msg.get('content',[])
        if e.get('subtype')=='compact_boundary':
            finish();hold=None;actions=[]
            meta=e['compactMetadata'];trigger=meta.get('trigger')
            if trigger not in ('auto','manual'):trigger='other'
            keep=set(meta.get('preservedMessages',{}).get('uuids',[]))
            frozen=freeze(history,keep);history=[];continue
        if e.get('isCompactSummary'):
            if frozen and H(text(b)) not in seen:
                hold=(trigger,frozen,text(b))
                seen.add(H(text(b))); results[trigger].update(grade(frozen,text(b),trigger))
            frozen=None;continue
        if role not in ['user','assistant']:continue
        if role=='assistant' or (not e.get('isMeta') and not re.search(r'<(?:system-reminder|task-notification|local-command)',text(b))):
            history.append((uid,role,text(b)))
        for x in b if isinstance(b,list) else []:
            if x.get('type')=='tool_use' and x['id'] not in calls:
                if hold and len(actions)<3:actions.append(json.dumps(x.get('input',{}),ensure_ascii=False))
                calls.add(x['id']);name=x['name'];args=x.get('input',{});cmd=args.get('command','')
                for rec in window:compare(*rec,json.dumps(args,ensure_ascii=False),stats)
                window=[]
                if name=='Bash' and re.search(r'(dev_loop|kickoff)\.py[\x22\x27]?\s+status\b',cmd):status.add(x['id'])
                elif name in ['Read','Bash'] and not (name=='Bash' and re.search(r'\b(pytest|vitest|pnpm (?:run )?(?:test|lint|typecheck))\b',cmd)):pending[x['id']]=name
            if x.get('type')=='tool_result':
                key=x['tool_use_id'];s=text(x.get('content'))
                if key in status:history.append((uid,'state',s));status.remove(key)
                if key in pending:window.append((pending.pop(key),s,x.get('is_error',False)))
                if 'agentId:' in s:history.append((uid,'receipt','\n'.join(re.findall(patterns['worker'],s))))
    finish()
    for rec in window:compare(*rec,'',stats)


def main():
    paths=set()
    for arg in sys.argv[1:]:
        f=Path(arg);rows=json.loads(f.read_bytes()) if f.suffix=='.json' else map(json.loads,f.read_bytes().splitlines())
        for row in rows:
            p=(ROOT/row['source']).resolve()
            if not p.is_relative_to(ROOT) or p.suffix!='.jsonl':raise ValueError('bad source')
            paths.add(p)
    assert paths
    stats=co.defaultdict(C);results=co.defaultdict(C);seen=set();groups=co.defaultdict(list);pairs=C();parents={}
    for p in sorted(paths):
        sizes,h=startup(p);side='subagents' in p.parts
        groups['child' if side else 'parent'].append(sizes)
        if side:
            parent=p.parent.parent.with_suffix('.jsonl').resolve()
            if not parent.is_relative_to(ROOT) or parent.suffix!='.jsonl':raise ValueError('bad parent')
            if not parent.exists():continue
            if parent not in parents:parents[parent]=startup(parent)
            orig,ph=parents[parent];pairs['pairs']+=1
            for k,v in h.items():pairs[k+'_same']+=ph.get(k)==v
            pairs['short_skills_saved']+=sizes['shadow_saved']
            for field in ['skills','AutoMem','Project','User','deferred_tools_delta']:
                pairs[field+'_shadow_delta']+=sizes[field]
        else:evaluate(p,stats,results,seen)
    print(json.dumps(dict(tool=stats,compact=results,first={k:dict(n=len(v),median=med(v)) for k,v in groups.items()},paired=pairs),indent=2,sort_keys=True))


if __name__=='__main__':main()
