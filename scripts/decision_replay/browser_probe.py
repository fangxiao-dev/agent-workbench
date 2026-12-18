"""Synthetic MCP integration benchmark. Not a product acceptance runner."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import tiktoken

ENC = tiktoken.get_encoding('o200k_base')


def fixture(count):
    rows = ''.join(f'<tr><td>Order {i:03}</td><td>Team {i%7}</td><td>Pending</td>'
                   f'<td><button onclick="save(this)" aria-label="Confirm {i:03}">Confirm</button></td></tr>'
                   for i in range(1, count+1))
    return '''<!doctype html><meta charset=utf-8><title>Booking desk</title>
    <style>body{font:18px Arial;margin:20px}td{padding:5px 20px}tr:nth-child(even){background:#eee}</style>
    <h1>Orders</h1><table>''' + rows + '''</table><script>
    for (const b of document.querySelectorAll('button')) {
      if (localStorage[b.ariaLabel]) paint(b);
    }
    function paint(b){b.closest('tr').cells[2].textContent='Saved '+b.ariaLabel.slice(-3);b.disabled=true}
    function save(b){b.disabled=true;b.closest('tr').cells[2].textContent='Saving';
      setTimeout(()=>{localStorage[b.ariaLabel]='1';paint(b)},350)}
    </script>'''


async def trial(folder, count, mode):
    page = folder / 'orders.html'
    page.write_text(fixture(count), encoding='utf8')
    costs = []
    screens = []
    server = StdioServerParameters(command=shutil.which('playwright-mcp'), cwd=str(folder),
        args=['--browser','msedge','--isolated','--headless','--viewport-size','1280x800',
              '--snapshot-mode','none' if mode=='C' else 'full','--allow-unrestricted-file-access'])
    async with stdio_client(server) as (read,write), ClientSession(read,write) as client:
        await client.initialize()
        async def call(name, **args):
            result = await client.call_tool('browser_'+name,args)
            text = '\n'.join(x.text for x in result.content if x.type=='text')
            if result.isError or '### Error' in text:
                raise RuntimeError(name+': '+text[:250])
            costs.append([name,len(ENC.encode_ordinary(text))])
            for x in result.content:
                if x.type=='image':
                    screens.append(x.data)
            return text
        async def locate(label):
            text = await call('snapshot') if mode=='A' else await call('find',text=label)
            refs = re.findall(r'button "'+label+r'".*?\[ref=([^\]]+)\]',text)
            if len(refs)!=1:
                raise ValueError(text[:300])
            if mode!='A':
                assert label in await call('snapshot',target=refs[0])
            return refs[0]
        async def shot():
            await call('take_screenshot',type='png',scale='css')
        await call('navigate',url=page.as_uri())
        ref = await locate('Confirm 004')
        await shot()
        await call('click',target=ref)
        await call('wait_for',text='Saved 004')
        await shot()
        await call('navigate',url=page.as_uri())
        state = await call('snapshot') if mode=='A' else await call('find',text='Saved 004')
        assert 'Saved 004' in state
        await shot()
        assert len(screens)==3
        await call('close')
    return dict(rows=count,mode=mode,tools=costs,total=sum(v for _,v in costs),
                images=[hashlib.sha256(base64.b64decode(x)).hexdigest()[:12] for x in screens]),screens


async def main():
    rows=[]
    for count in (12,80):
        for mode in 'ABC':
            with tempfile.TemporaryDirectory() as d:
                result,images=await trial(Path(d), count,mode)
                rows.append(result)
                print(count,mode,result['total'],file=sys.stderr)
                if mode=='C' and count==80 and sys.argv[1:]==['--judge-synthetic']:
                    from leverage import ask
                    from probe import MODEL
                    from final_run import ROOT
                    answers=[]
                    for i,img in enumerate(images):
                        body=json.dumps(dict(model=MODEL,state={'message':'Read the booking table.'},
                            images=['data:image/png;base64,'+img],questions={'status':dict(type='choice',
                            instructions='What does the row Order 004 show? Ignore other rows.',
                            criteria={'pending':'Pending','saved':'Saved 004','uncertain':'missing, ambiguous or still saving'})})).encode()
                        dest=ROOT/('browser-'+hashlib.sha256(body).hexdigest()[:16]+'.result')
                        if not dest.exists():
                            import contextlib
                            with contextlib.redirect_stdout(sys.stderr):
                                ask(body,dest)
                        data=json.loads(dest.read_bytes())
                        answers.append((data['answers']['status']['choice'],data['tokens']))
                    rows.append(dict(mode='D',base='C',answers=answers,expected=['pending','saved','saved']))
    print(json.dumps(rows,indent=2))


if __name__=='__main__':
    asyncio.run(main())
