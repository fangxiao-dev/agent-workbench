import json
from workflow_scan import run, tokens


def test_scope_duplicate_and_privacy(tmp_path):
    p = tmp_path / 'subagents' / 'a.jsonl'
    p.parent.mkdir()
    rows = []
    text = 'private text ' * 600 + '\nbutton [ref=e5]'
    for number, (kind, args) in enumerate([('snapshot', {}), ('click', {'target':'e5'})]):
        call = dict(type='tool_use', name='mcp__playwright__browser_'+kind, input=args, id=str(number))
        res = dict(type='tool_result', tool_use_id=str(number), content=text)
        for role, item in [('assistant',call), ('user',res), ('user',res)]:
            rows.append(json.dumps(dict(type=role, message=dict(content=[item]))))
    p.write_text('\n'.join(rows))
    data = run(tmp_path,['subagents/a.jsonl']*2)
    assert 'private text' not in json.dumps(data)
    assert not data['parent']['metrics']
    assert data['child']['metrics']['next_ref_n']==1
    assert data['child']['text_tokens']['pw_snapshot']==tokens(text)
