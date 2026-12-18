"""Bounded retrieval and diagnostic-preservation checks on local fixtures."""
import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tiktoken

ROOT=Path(__file__).resolve().parents[2]
ENC=tiktoken.get_encoding('o200k_base')


def size(s):
    return len(ENC.encode_ordinary(s))


def locate(path, name):
    text=(ROOT/path).read_text(encoding='utf8')
    nodes=[n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name==name]
    if len(nodes)!=1:
        return {'fallback':True,'full':size(text),'local':size(text)}
    node=nodes[0]
    lines=text.splitlines()
    snippet='\n'.join(lines[node.lineno-1:node.end_lineno])
    assert ast.dump(ast.parse(snippet).body[0])==ast.dump(node)
    tree=ast.parse(text)
    def calls(parent, target):
        return any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id==target
                   for n in ast.walk(parent))
    # Detect only direct same-module name calls. Other lookups still need a reference search.
    related=[n for n in tree.body if n is not node and (calls(n,name) or
             (isinstance(n,ast.FunctionDef) and calls(node,n.name)))]
    context='\n'.join('\n'.join(lines[n.lineno-1:n.end_lineno]) for n in [node,*related])
    assert all(ast.dump(a)==ast.dump(b) for a,b in zip([node,*related],ast.parse(context).body,strict=True))
    prefix=f'{path}:{node.lineno} {lines[node.lineno-1]}\n'
    return dict(name=name,full=size(text),local=size(prefix+snippet),
                related=len(related),with_context=size(prefix+context))


def diagnostics():
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/'test_batch.py'
        path.write_text('import pytest\n@pytest.mark.parametrize("item",range(100))\ndef test_import(item):\n    if item in (12,23):\n        assert item == 0\n    if item == 91:\n        assert item == 1\n')
        p=subprocess.run([sys.executable,'-m','pytest','-vv','--color=no','--tb=short','test_batch.py'],
                         cwd=d,capture_output=True,text=True,timeout=30)
        assert p.returncode==1 and '3 failed, 97 passed' in p.stdout
        short='\n'.join(l for l in p.stdout.splitlines() if not (l.startswith('test_batch.py::test_import[') and ' PASSED ' in l))
        assert all(f'test_import[{n}]' in short and f'assert {n} ==' in short for n in (12,23,91))
        assert 'test_batch.py:5:' in short and 'test_batch.py:7:' in short
        return dict(full=size(p.stdout),short=size(short),failed=3,locations=2)


if __name__=='__main__':
    tasks=[('scripts/decision_replay/local.py','replay'),('scripts/decision_replay/probe.py','reserve'),
           ('skills/kickoff/scripts/engine.py','advance'),('skills/kickoff/scripts/render.py','status_text'),
           ('skills/dev-loop/scripts/engine.py','status_view'),('skills/dev-loop/scripts/render.py','status_text')]
    assert locate(tasks[0][0],'not_a_real_method')['fallback']
    print(json.dumps(dict(lookups=[locate(*a) for a in tasks],diagnostics=diagnostics()),indent=2))
