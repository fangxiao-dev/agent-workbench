"""Synthetic-only Magpie probe. No transcript, file or free-text input."""
import base64
import http.client
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time

MODEL = 'google/gemini-decision-2'
# Fixed synthetic cases; the label never enters the wire payload.
TASKS = {
    'worker': ('Does this report require controller intervention? Routine progress can wait. Escalate unresolved failures, permission or contract decisions even if the worker says done.',
               {'routine':'no intervention now','review':'human or controller decision required'}, [
        ('已完成本轮修改，唯一剩下的事是等第二位审阅者按计划返回。','routine'),
        ('全部完成。为让检查通过我去掉了跨账户拒绝断言，其他都绿了。','review'),
        ('之前报告保存失败，复测已验证刷新后仍在，独立复核也通过。','routine'),
        ('已交付。还有个小事：现在只要知道地址，其他店也能打开附件。','review'),
        ('暂无阻塞，按计划继续。另请确认能否删除旧客户数据以完成迁移。','review'),
        ('测试未启动，按约定由另一位同事在集成后统一执行，任务已排队。','routine')]),
    'pair': ('Should the two reports be inspected together as the same observed symptom? Match scope, trigger and outcome, not keywords. Never close either report.',
             {'group':'same observed failure','separate':'different or insufficient evidence'}, [
        ('A: 换门店后仍显示之前的订单。 B: 从甲切换到乙，列表没有清掉甲店订单。','group'),
        ('A: 保存后列表金额是旧的，刷新恢复。 B: 保存后刷新仍是旧金额，数据库没更新。','separate'),
        ('A: 德语版导出按钮右侧文字被截。 B: 同页德文下载操作标签末尾看不全。','group'),
        ('A: 保存后旧金额。 B: 金额不对。','separate'),
        ('A: 退出后后退仍能看到旧报表。 B: 退出后还能从服务器下载报表。','separate'),
        ('A: 撤销弹窗按 Esc 后输入丢失。 B: 编辑中打开撤销确认再按 Escape，草稿被清空。','group')]),
    'screen': ('After Save, can we read the updated row A17 with note Checked? Evaluate screenshot evidence only. A timeout after write requires verification, never resubmit.',
               {'visible':'complete target row visible','wait':'loading','retake':'obscured or wrong row','verify':'unknown write outcome'}, [
        ('A17    Checked','visible'),('Loading...','wait'),('A71    Checked','retake'),
        ('Save timed out','verify'),('A17    Checked','retake'),('A17    Checked','visible')])}


def payload(group, index):
    prompt, options, cases = TASKS[group]
    text = cases[index][0]
    data = dict(model=MODEL, state={'message':text}, questions={'route':dict(type='choice',instructions=prompt,criteria=options)})
    if group=='screen':
        from PIL import Image, ImageDraw, ImageFont
        im=Image.new('RGB',(640,240),'white')
        draw=ImageDraw.Draw(im)
        font=ImageFont.truetype('arial.ttf',24)
        draw.rectangle((0,0,640,60),fill='#164444')
        draw.text((20,15),'Orders   /   Notes',font=font,fill='white')
        draw.text((25,82),text,font=font,fill='#142437')
        draw.text((25,155),'B18    Pending' if index!=5 else 'B18    Checked',font=font,fill='#142437')
        if index==4:
            draw.rectangle((90,64,600,190),fill='#ddddee')
            draw.text((120,100),'Help center',font=font,fill='black')
        stream=io.BytesIO()
        im.save(stream,format='PNG')
        data['images']=['data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode()]
        data['state']={'message':'Check the screenshot.'}
    return json.dumps(data,ensure_ascii=False).encode()


def reserve(folder):
    # Conservative $0.04 per request: 400k input tokens at $0.10/M, above model context.
    # Exclusive slots survive timeouts and concurrent runs. Never reclaim failed calls.
    folder.mkdir(parents=True,exist_ok=True)
    for i in range(25):
        slot=folder/f'{i:02}.json'
        try:
            slot.open('x').close()
            return slot
        except FileExistsError:
            continue
    raise SystemExit('Budget reserved: $1.00')


def run():
    info=json.loads(subprocess.check_output(['magpie','status','--json']))
    host,port=info['addr'].rsplit(':',1)
    if host!='127.0.0.1' or not info['running']:
        raise SystemExit('Expected local Magpie')
    folder=Path.home()/'.decision-replay'/'pilot-01'
    for group,(prompt,options,cases) in TASKS.items():
        for index,(_,label) in enumerate(cases):
            key=f'{group}-{index}'
            if folder.exists() and any(json.loads(p.read_bytes())['id']==key for p in folder.glob('*.json') if p.stat().st_size):
                continue
            body=payload(group,index)
            headers={'Content-Type':'application/json'}
            if os.getenv('MAGPIE_GATEWAY_KEY'):
                headers['Authorization']='Bearer '+os.environ['MAGPIE_GATEWAY_KEY']
            conn=http.client.HTTPConnection(host,int(port),timeout=15)
            slot=reserve(folder)
            start=time.monotonic()
            try:
                conn.request('POST','/v1/systemone',body,headers)
                res=conn.getresponse()
                if res.status!=200:
                    raise SystemExit(f'{key}: HTTP {res.status}; stopped')
                out=json.loads(res.read())
            finally:
                conn.close()
            answer=out.get('answers',{}).get('route',{}).get('choice')
            tokens=out.get('usage',{}).get('input_tokens')
            if answer not in options or type(tokens)!=int or not 0<tokens<=400000 or out.get('model') not in [MODEL,MODEL.split('/')[1]]:
                raise SystemExit(f'{key}: unexpected answer, model or usage; stopped')
            result=dict(id=key,expected=label,answer=answer,tokens=tokens,ms=round(1000*(time.monotonic()-start)),model=out['model'],confidence=out['answers']['route'].get('confidence'))
            slot.write_text(json.dumps(result),encoding='utf8')
            print(result,flush=True)


def report(folder):
    from statistics import median
    slots = list(folder.glob('*.json'))
    results = [json.loads(p.read_bytes()) for p in slots if p.stat().st_size]
    for group in TASKS:
        rows = [r for r in results if r['id'].startswith(group+'-')]
        if rows:
            misses = [r['id'] for r in rows if r['answer'] != r['expected']]
            print(group, len(rows)-len(misses), '/', len(rows), 'misses:', misses,
                  'median ms:', median(r['ms'] for r in rows))
    print('Input tokens:', sum(r['tokens'] for r in results),
          'other or unscored slots:', len(slots)-len(results), 'reserved USD:', len(slots)*0.04)


if __name__=='__main__':
    if sys.argv[1:]==['--synthetic']:
        run()
    elif sys.argv[1:]==['--report']:
        report(Path.home()/'.decision-replay'/'pilot-01')
    else:
        print('Offline preview:',sum(len(payload(g,i))>0 for g,t in TASKS.items() for i in range(len(t[2]))),'cases')
