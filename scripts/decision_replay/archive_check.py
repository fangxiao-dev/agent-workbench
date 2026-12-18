"""Local-only parent handback sample. Output aggregates, never transcripts."""
import json
from pathlib import Path
import re
import sys
import tempfile
from collections import Counter
import tiktoken
from local import replay

ROOT=Path.home()/'.claude/projects'
ENC=tiktoken.get_encoding('o200k_base')
SIGNAL=re.compile(r'(?im)^\s*(?:[-*#>\d.、)（` ]*)\s*(P[01]\b|FAIL\b|BLOCKED\b|revise\b|阻塞[：:]|需(?:要)? Owner (?:确认|决策)|实质问题|material findings|findings\b)')


def notices(path):
    with path.open('rb') as stream:
        for number,line in enumerate(stream,1):
            if b'<task-notification>' not in line or b'<result>' not in line:
                continue
            msg=json.loads(line)
            if msg.get('type')!='user':
                continue
            parts=msg.get('message',{}).get('content',[])
            s=parts if isinstance(parts,str) else ''.join(x.get('text','') for x in parts)
            matches=re.findall(r'<task-notification>.*?<task-id>(.*?)</task-id>.*?<result>(.*?)</result>.*?</task-notification>',s,re.S)
            for key,body in matches:
                yield number,key,body.strip()


def content(row):
    return next(t for n,k,t in notices(ROOT/row['source']) if n==row['line'] and k==row['key'])


def select(index):
    seen=set()
    for line in index.read_text().splitlines():
        replay(ROOT,json.loads(line))
    files=sorted(ROOT.glob('D--CodeSpace-kaispan-dev*/*.jsonl'),key=lambda f:-f.stat().st_mtime)
    for path in files[:80]:
        count=0
        for n,k,text in notices(path):
            if len(text)<500 or k in seen or text in seen or re.search('truncated|<persisted-output>|running in the background',text,re.I):
                continue
            seen.update([k,text])
            yield dict(source=str(path.relative_to(ROOT)),line=n,key=k)
            count+=1
            if count==5:
                break
        if len(seen)>=200:
            break


if __name__=='__main__':
    f=Path(sys.argv[1])
    if f.name=='blind.jsonl':
        rows=list(select(f))
        f=Path(tempfile.mkdtemp(prefix='handbacks-'))/'index.json'
        f.write_text(json.dumps(rows))
        print(f)
    counts=Counter()
    for r in json.loads(f.read_text()):
        text=content(r)
        tok=ENC.encode_ordinary(text)
        counts['reports']+=1
        counts['tokens']+=len(tok)
        counts['first200']+=min(200,len(tok))
        if SIGNAL.search(text):
            counts['signals']+=1
            if not SIGNAL.search(ENC.decode(tok[:200])):
                counts['late_only']+=1
        for key,pattern in [('review','审阅|finding'),('implementation','提交|实现'),('research','调研|调查'),('journey','走查|截图|journey')]:
            counts[key]+=bool(re.search(pattern,text,re.I))
    print(counts, len({r['source'] for r in json.loads(f.read_text())}))
