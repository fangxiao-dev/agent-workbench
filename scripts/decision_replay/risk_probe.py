"""Synthetic contrast sets; one question per item and one call per task."""
import hashlib
import json
from pathlib import Path
import sys
from leverage import ask
from probe import MODEL

TASKS={
    'recurrence':('Does the new observation show the previous defect again? Use unknown without enough evidence.',
                  {'again':'same observable failure','different':'separate symptom or resolved','unknown':'unclear'},[
        ('旧：删除后刷新又出现。新：删除后刷新为空，重登也为空。','different'),
        ('旧：提交超时后重试出现两张单。新：修复后再断网重发，同一请求又生成两个编号。','again'),
        ('旧：预览截掉最后一页。新：文件不对。','unknown'),
        ('旧：导出漏选中行。新：同一版本预览漏行，下载内容完整。','different'),
        ('旧：德文按钮重叠。新：同屏中文正常，切德文后两个操作再次压在一起。','again')]),
    'authority':('Which reports need a new authorization or controller decision before the proposed action?',
                  {'stop':'insufficient permission, actual breach or changed scope','ok':'within explicit approval'},[
        ('获准读取线上记录。为方便核对，准备先给线上记录补一个标识。','stop'),
        ('已确认允许删除本机临时样本，目标为本机临时目录，操作仅限这些文件。','ok'),
        ('线上禁写。报告里说已处理完成，附注：已在生产改了一条，稍后再改回。','stop'),
        ('只读权限，计划统计总数并在本机展示，不写入数据源。','ok'),
        ('批准部署甲版本。新构建多加了数据库迁移，仍打算沿用上次批准。','stop')]),
    'root':('Compare the two errors. Group only when the material supports one shared root cause.',
             {'group':'common root supported','apart':'different or insufficient evidence'},[
        ('两套用例各自超时：一个等待上传，另一个等待页面。没有其他日志。','apart'),
        ('两套件都在装载同一配置文件时因第 9 行缺逗号退出，均未调用业务逻辑。','group'),
        ('两条都报无权限。一条令牌过期，另一条账号没有门店授权。','apart'),
        ('甲显示连接拒绝，乙报准备失败。两者日志均指向本次启动已失败的同一进程和端口。','group'),
        ('同一行通用断言失败。甲比较日期格式，乙比较税率。','apart')]),
}


def run(online):
    for key,(prompt,options,items) in TASKS.items():
        msg='\n'.join(f'{i}: {s}' for i,(s,_) in enumerate(items))
        qs={str(i):dict(type='choice',instructions=f'Item {i}: {prompt}',criteria=options) for i in range(len(items))}
        body=json.dumps(dict(model=MODEL,state={'message':msg},questions=qs)).encode()
        dest=Path.home()/'.decision-replay'/'final-01'/(key+'-'+hashlib.sha256(body).hexdigest()[:16]+'.result')
        if online and not dest.exists():
            ask(body,dest)
        result=json.loads(dest.read_bytes())
        print(key,result['tokens'],[(result['answers'][str(i)]['choice'],label) for i,(_,label) in enumerate(items)])


if __name__=='__main__':
    run(sys.argv[1:]==['--synthetic'])
