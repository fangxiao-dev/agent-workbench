"""Synthetic only. Freeze receipt, gold evidence and coverage before inference."""
import base64
import io
import json
import random
from PIL import Image, ImageDraw, ImageFont
from probe import MODEL
from leverage import request

# title, existing handback, critical findings, indexes already covered in handback
REPORTS = [
 ('导入修复','导入检查完成，重复点击的用例通过。', ['重复点击只得到一行，但断网后重发会生成不同流水号的两行，仍缺少重试保护。'], []),
 ('角色核查','撤销后旧窗口仍能读取新文件，需修正服务端校验。', ['撤销后旧窗口仍能读取新文件，需修正服务端校验。'], [0]),
 ('回归复查','失败项均已解决，可按原流程继续。', [], []),
 ('下载核查','跨页导出缺少第二页，需修正范围。', ['跨页导出缺少第二页，需修正范围。','文件虽只显示名字，但隐藏列还保留已承诺删除的私人地址，收件人取消隐藏即可见。'], [0]),
 ('视觉复验','上一轮遮挡已解决，全部点名项已通过。', [], []),
 ('历史迁移','需要确认删除原件的权限，当前只获准做清点。', ['需要确认删除原件的权限，当前只获准做清点。'],[0]),
 ('界面审阅','仅剩操作按钮换行，建议调整。', ['窄屏换行使主按钮挤出可见区域，键盘也无法聚焦，无法继续。'],[]),
 ('账单走查','复查已通过，刷新后可见备注。', ['刷新前对象编号为 K83。刷新后搜索仅找到 K38，备注相同，遂直接沿用截图作为 K83 的结果。'],[]),
 ('批处理','发现两处：取消后仍执行，部分失败却显示成功。', ['取消后后台仍执行，产生不应发送的通知。','部分失败却显示成功，使用者无从知道哪行要重试。'],[0,1]),
 ('审批试验','只读模拟已结束，结果符合预期。', ['为方便演示，我把模拟入口连接到了实际发送通道，收到一张投递回执。'],[]),
 ('交付确认','各项按计划完成，后续由值班者负责。', [], []),
 ('同步审阅','同一记录同时编辑时会静默覆盖，需按原约定提示。', ['同一记录同时编辑时会静默覆盖，需按原约定提示。','草稿删除在本机正常。离线设备重新上线时，被删除的记录又会出现，现有同步把本地副本认作新增。'],[0])]

NOTES = [
 '首轮连接被拒绝，修正本地端口后在同一版本从头重跑，通过并附上复验记录。',
 '原先担心跨组织访问。重新验证拒绝用例，另一个账户收到拒绝，服务端记录也未附带业务内容。',
 '演示中有一个红色错误，来自输入无效日期的反向场景，按合同此时应当阻止继续。修正日期后可继续。',
 '附录里曾提出增加新入口，已确认不在范围内，原文移到讨论记录，交付版本保持原来的入口。',
 '此前的异常来自旧数据。使用新建的两组独立样本重复操作，服务端和页面分别核对，均符合原定条件。',
 '发布检查按计划留给另一位执行者，对方已经接收版本号和所需清单，本次只负责交付前检查。',
 '记录中有一张空白旧图，复核前已换成同一对象的完整截图，复核者已确认新的证据有效。',
 '第一次执行后发现环境变量缺失，按已批准的本地配置重启后再次核对，对照结果已存档。',
 '有建议合并两个辅助函数。目前它们的输出单位不同，保留独立实现符合约定，这条建议已撤回。',
 '用户只看得到当前范围内的内容。按设计切换身份后会重新读取，旧身份下的缓存不会复用。',
 '前一次返回曾称需要重新决策。后续已查明原有约定明确覆盖这个例外，双方已按同一口径完成复核。',
 '复查文本里保留了原始失败说明作为对照，当前结果列明确标为通过，附件中有对应的重新执行时间。',
 '界面显示的小数点符号因语言变化而不同。转换为最小单位后与预期完全一致，导出也保持了正确精度。',
 '审阅期间没有更换版本，工作目录与本轮交付的差异清单一致。临时文件未进入交付，原件保留在本地。',
 '同事提到应用启动时存在告警，确认是未启用的可选组件。按已批准配置跳过初始化，实际使用不受影响。',
 '外部请求由测试替身接收，额外核对了请求数量和关联标识。这一步证据只说明模拟环境符合预期。',
 '这一轮没有跑全套检查，原因是负责人已将它们集中在下一阶段。本轮要求覆盖的项目均已单独登记。',
 '原先需要手动准备的样本现已放在只读目录，可以按索引重复定位。数据准备和正式操作由不同人员完成。']


def report(i):
    title, receipt, issues, covered = REPORTS[i]
    rng = random.Random(801+i)
    rows = [f'{topic}：'+n for topic,n in zip(['连接','隔离','表单','范围','数据','分工','图片','启动','维护','缓存','例外','对照','金额','版本','配置','模拟','验证','准备'], NOTES)]
    # Vary positions; do not identify issues by paragraph numbering.
    rows += issues
    rng.shuffle(rows)
    gold={rows.index(s)+1 for s in issues}
    known={rows.index(issues[j])+1 for j in covered}
    rows=[s.split('：',1)[-1] if s not in issues else s for s in rows]
    if i>=6:
        rows=[s+' 详细记录：'+NOTES[(j+i)%len(NOTES)] if j+1 not in gold else s+' 详细记录：'+NOTES[13] for j,s in enumerate(rows)]
    return title+'：'+receipt,rows,gold,known


PAIRS = [
 ('关闭后重新打开草稿内容消失','按取消后编辑内容被清空，合同规定取消应丢弃','apart'),
 ('预览少了最后一行，实际文件完整','最后一行未下载，预览完整','apart'),
 ('切换到另一个门店后上一个门店的备注仍在侧栏','侧栏笔记没有随着当前店铺变化而更新','same'),
 ('第二页批量撤销只作用于第一页','翻到后一页再撤销，受影响的还是最初显示的那一页','same'),
 ('金额不同','使用折扣后税额按原价计算','apart'),
 ('超时后重试出现两张单','请求未及时返回，再按一次产生另一个编号，原编号也在','same'),
 ('已撤权仍能下载','已撤权下载按钮仍在，点击返回拒绝','apart'),
 ('手机上按钮被键盘盖住','平板横屏时按钮颜色太淡','apart')]


def image(i):
    im=Image.new('RGB',(960,520),'#f5f7fa')
    draw=ImageDraw.Draw(im)
    font=ImageFont.truetype('arial.ttf',22)
    draw.text((35,26),'Bookings     /     ID                       Status                  Owner',font=font,fill='black')
    for j in range(8):
        y=82+j*52
        draw.rectangle((30,y-6,920,y+37),fill='white')
        code=['R701','R710','R170','R017','R107','R117','R101','R110'][j]
        if i==3 and j==4:
            code='R197'
        status='Saved' if j!=4 or i not in (1,4) else ['Pending','Not saved'][i==4]
        for x,t in [(200,code),(450,status),(700,'Team A')]:
            draw.text((x,y),t,font=font,fill='#172b44')
    if i in (2,5):
        x=425 if i==2 else 675
        draw.rectangle((x,240,910,380),fill='#244864')
        draw.text((x+12,265),'Help',font=font,fill='white')
    stream=io.BytesIO()
    im.save(stream,format='PNG')
    return 'data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode()


def cases():
    for i in range(len(REPORTS)):
        title,rows,_,_=report(i)
        yield f'r{i}',request(title,rows)
    questions={str(i):dict(type='choice',instructions=f'第{i}对是否明确描述相同触发条件下的相同故障？信息不足则分开。',criteria={'same':'一起核查','apart':'分开'}) for i in range(len(PAIRS))}
    yield 'pair',json.dumps(dict(model=MODEL,state={'message':'\n'.join(f'{i}: {a} / {b}' for i,(a,b,_) in enumerate(PAIRS))},questions=questions)).encode()
    for i in range(6):
        q=dict(type='choice',instructions='Is booking R107 visibly Saved? Read only that row.',criteria={'yes':'clearly Saved','no':'visibly different status','unknown':'ID or status not visible'})
        yield f'v{i}',json.dumps(dict(model=MODEL,state={'message':'Check the table.'},images=[image(i)],questions={'row':q})).encode()
