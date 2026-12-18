"""Offline upper bounds: no report text or identifiers are exported."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
from statistics import median
import sys


def main(root, index):
    sessions={row['source'] for row in json.loads(index.read_text())}
    result=Counter()
    initial=[]
    for name in sorted(sessions):
        path=(root/name).resolve()
        if not path.is_relative_to(root.resolve()) or path.suffix!='.jsonl':
            raise ValueError('Unexpected index')
        ids=set()
        last=None
        acted=False
        first=True
        with path.open('rb') as lines:
            for raw in lines:
                if b'"assistant"' not in raw and b'<task-notification>' not in raw:
                    continue
                e=json.loads(raw)
                msg=e.get('message') or {}
                body=msg.get('content',[])
                if e.get('type')=='assistant':
                    if first and msg.get('usage'):
                        u=msg['usage']
                        initial.append(sum(u.get(k,0) or 0 for k in ('input_tokens','cache_creation_input_tokens','cache_read_input_tokens')))
                        first=False
                    if isinstance(body,list) and any(x.get('type')=='tool_use' for x in body if isinstance(x,dict)):
                        acted=True
                    continue
                if e.get('type')!='user' or not e.get('timestamp'):
                    continue
                text=body if isinstance(body,str) else ''.join(x.get('text','') for x in body if isinstance(x,dict))
                for key in re.findall(r'<task-notification>.*?<task-id>(.*?)</task-id>.*?<result>.*?</result>.*?</task-notification>',text,re.S):
                    if key in ids:
                        continue
                    ids.add(key)
                    now=datetime.fromisoformat(e['timestamp'].replace('Z','+00:00'))
                    result['events']+=1
                    if last is not None and 0<=(now-last).total_seconds()<=3:
                        result['within_three_seconds']+=1
                        result['tool_call_between']+=int(acted)
                    last=now
                    acted=False
    print(dict(result),len(initial),median(initial))


if __name__=='__main__':
    main(Path.home()/'.claude/projects',Path(sys.argv[1]))
