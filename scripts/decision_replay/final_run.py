"""Frozen synthetic requests only; no local history imports as data."""
import hashlib
import json
from pathlib import Path
import sys
import tiktoken
from final_cases import cases, report, REPORTS, PAIRS
from leverage import ask

ROOT=Path.home()/'.decision-replay'/'final-01'
VISION=['yes','no','unknown','unknown','no','yes']


def load(name, body, online):
    path=ROOT/(name+'-'+hashlib.sha256(body).hexdigest()[:16]+'.result')
    if not path.exists() and online:
        ask(body,path)
    data=json.loads(path.read_text())
    if not 0<data['tokens']<=400000:
        raise ValueError('Check usage before continuing')
    return data


def score(i, answers, size):
    title,rows,gold,known=report(i)
    selected={j for j in range(1,len(rows)+1) if answers.get(str(j),{}).get('choice')!='skip'}
    def cost(ids):
        return size(title+''.join(f'\n{j}. {rows[j-1]}' for j in sorted(ids)))
    full=cost(range(1,len(rows)+1))
    short=size(title+f'\n原文：report-{i:02}')
    extra=cost(selected)-cost([])
    missing=gold-known
    return dict(full=full,short=short,receipt=short+full*bool(missing),
                filtered=short+extra+full*bool(missing-selected),
                precise=short+cost(missing)-cost([]),critical=len(gold),
                gaps=len(missing),miss=len(gold-selected),uncovered=len(missing-selected),
                noise=len(selected-gold),extra=extra)


if __name__=='__main__':
    enc=tiktoken.get_encoding('o200k_base')
    records={k:load(k,b,sys.argv[1:]==['--synthetic']) for k,b in cases()}
    for i in range(len(REPORTS)):
        r=score(i,records[f'r{i}']['answers'],lambda text:len(enc.encode_ordinary(text)))
        if i==0:
            print(*r)
        print(i,*r.values())
        if i in (0,6):
            total=dict.fromkeys(r,0)
        for k,v in r.items():
            total[k]+=v
        if i in (5,11):
            print('subtotal',*total.values())
    print('pairs',[(j,r.get('choice'),PAIRS[int(j)][2]) for j,r in records['pair']['answers'].items()])
    print('vision',[(records[f'v{i}']['answers']['row']['choice'],v) for i,v in enumerate(VISION)])
    for prefix in ('r','p','v'):
        print(prefix,sum(r['tokens'] for k,r in records.items() if k.startswith(prefix)))
