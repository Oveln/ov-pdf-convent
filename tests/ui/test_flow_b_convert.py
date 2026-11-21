# -*- coding: utf-8 -*-
"""B 转换页：选目录扫描 → 清单/合计 → 方向 → 开始 → 状态流转 → 结果页预览 → 返回。"""
from __future__ import annotations

import re
import time

import pwlib as L

#: 源目录：两个单页 PNG + 一个多页 TIFF（多页 TIFF 用来验证结果页翻页控件）
B_SRC = L.sample_dir('b-convert', ['sample1.png', 'sample2.png', 'sample_multi.tiff'])

_STATUS_SET = {'排队中', '进行中', '已完成', '失败', '已取消', '等待'}
STATE: dict[str, str] = {}


def _open_convert(app: L.App):
    app.nav('convert')
    app.assert_header('convert')
    return app.page


def _direction_trigger(page):
    return page.get_by_role('main').get_by_role('combobox', name='转换方向', exact=True)


def _ensure_image2pdf(page) -> None:
    trig = _direction_trigger(page)
    if trig.inner_text().strip() != '图像 → PDF':
        L.pick_select(page, trig, '图像 → PDF')
        page.wait_for_timeout(250)


def _watch_status(page, tid: str, timeout: int = 90_000) -> list[str]:
    """轮询任务页状态徽标，返回状态序列（去重相邻重复）。"""
    seq: list[str] = []
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        st = L.task_status(page, tid)
        if st and (not seq or seq[-1] != st):
            seq.append(st)
        if st == '已完成':
            return seq
        page.wait_for_timeout(150)
    L.check(False, f'任务 {tid} 90s 内未到「已完成」，观察到 {seq}')


@L.case('B1', '选样张目录并核对待转换清单 / 合计',
       steps='转换页 → 「选择」样张目录（Electron 桥）→ 等扫描完成 → 读清单表格与底部合计',
       expect='清单 3 行且文件名、类型、大小齐全；页数由后端解析（多页 TIFF=3）；'
              '路径行统计「3 个文件 · 5 页」；底部「共 3 个文件 / 5 页」；开始转换按钮可用')
def test_b1(app: L.App) -> None:
    page = _open_convert(app)
    L.pick_src(app, B_SRC, wait='扫描完成：3 个文件 / 5 页')
    rows = L.section_rows(page, '待转换清单')
    L.wait_count(rows, 3, '待转换清单行数')

    table = L.section(page, '待转换清单').inner_text()
    for name in ('sample1.png', 'sample2.png', 'sample_multi.tiff'):
        L.has_text(table, name, '清单文件名')
    L.has_text(table, 'PNG', '类型列')
    L.has_text(table, 'TIFF', '类型列（多页）')
    L.has_text(table, '待处理', '状态列')
    L.has_text(table, '→ sample1.pdf', '预测输出列')

    summary = L.section(page, '待转换清单').locator('div').first.inner_text()
    L.has_text(summary, '3 个', '清单汇总')
    L.has_text(page.inner_text('main'), '3 个文件 · 5 页', '路径行统计（文件/页数）')

    footer = page.inner_text('main > div:last-child')
    L.has_text(footer, '共 3 个文件', '底部合计（文件数）')
    L.has_text(footer, '5 页', '底部合计（页数）')
    L.has_text(footer, '方向 图像 → PDF', '底部方向（自动推荐）')

    start = page.locator('main button').filter(has_text=re.compile('^开始转换$')).first
    L.check(start.is_enabled(), '「开始转换」在有源文件时应可用')
    app.shot('b1-upload-list')
    line = next((x for x in footer.splitlines() if '共 3 个文件' in x), footer.splitlines()[0])
    L.note(f'底部合计行：{line}')


@L.case('B2', '切换转换方向并核对选项行联动',
       steps='点方向下拉 → 选「PDF → PNG」→ 再选回「图像 → PDF」',
       expect='切到 PDF→PNG 后「输出格式」行消失、底部方向变「PDF → PNG（手动）」；'
              '选回后「输出格式」行重新出现、底部变「图像 → PDF · 双层PDF（可搜索）（手动）」')
def test_b2(app: L.App) -> None:
    page = app.page
    L.open_section(page, '转换选项')
    trig = _direction_trigger(page)
    L.eq(trig.inner_text().strip(), '图像 → PDF', '当前方向')
    L.has_text(page.inner_text('main'), '输出格式', '图像→PDF 时应显示「输出格式」选项')

    L.pick_select(page, trig, 'PDF → PNG')
    page.wait_for_timeout(300)
    main = page.inner_text('main')
    L.has_text(main, '方向 PDF → PNG（手动）', '底部方向（手动）')
    L.not_has_text(main, '输出格式', 'PDF→PNG 时不应显示「输出格式」')
    L.has_text(main, 'PDF → PNG · 产物 .png', '产物提示')
    L.has_text(main, '→ sample1\\p001.png', '清单预测输出（每份源文件一个文件夹）')
    app.shot('b2-direction-pdf2png')

    L.pick_select(page, trig, '图像 → PDF')
    page.wait_for_timeout(300)
    main = page.inner_text('main')
    L.has_text(main, '方向 图像 → PDF · 双层PDF（可搜索）（手动）', '底部方向（手动·带格式）')
    L.has_text(main, '输出格式', '图像→PDF 时应重新显示「输出格式」')
    app.shot('b2-direction-back')


@L.case('B3', '预览干跑：算出产物、不建任务',
       steps='点工具条「预览」→ 读 toast 与清单段头',
       expect='toast「预览：3 份产物 / 5 页」（success）；清单段头出现「已预览」；'
              '不发出 POST /api/tasks 任务提交（只有 /api/tasks/preview）')
def test_b3(app: L.App) -> None:
    page = app.page
    before = len([r for r in app.collector.requests if r.text.endswith('/api/tasks')])
    L.button(page, '预览').click()
    text = L.toast(page, '预览：3 份产物 / 5 页', kind='success')
    L.has_text(L.section_text(page, '待转换清单'), '已预览', '清单段头「已预览」')
    L.eq(len([r for r in app.collector.requests if r.text.endswith('/api/tasks')]),
         before, '预览不应提交任务')
    L.note(f'toast 原文：{text}')
    app.shot('b3-preview-dryrun')


@L.case('B4', '开始转换 → 待转换清单逐行状态 → 任务状态流转 → 产出落盘',
       steps='点「开始转换」→ 读 toast → 底部状态栏取任务 id 并等终态 → 任务页连续采样状态徽标 → 核对磁盘产物',
       expect='toast「已开始转换」；底部状态栏出现 12 位任务 id；清单逐行回填状态；任务终态已完成、进度 5/5 页；'
              '输出目录出现 sample1.pdf / sample2.pdf / sample_multi.pdf')
def test_b4(app: L.App) -> None:
    page = app.page
    _ensure_image2pdf(page)
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success')

    # 「本次结果」面板已移除（与清单状态重复）：任务 id 与任务级状态都在底部状态栏
    footer = page.locator('main [data-slot="page-footer"]')
    tid = L.footer_task_id(page)
    STATE['tid'] = tid
    L.note(f'任务 {tid}；底部状态栏「{footer.inner_text().strip().splitlines()[-1]}」')
    L.wait_text(footer, '已完成', '底部状态栏任务终态', timeout=90_000)

    app.nav('tasks')
    seq = _watch_status(page, tid)
    for st in seq:
        L.check(st in _STATUS_SET, f'出现未知状态文案 {st!r}（序列 {seq}）')
    L.check(seq[-1] == '已完成', f'终态应为已完成，实际序列 {seq}')
    # 此处在等待终态后才切入队列，快速任务只采到已完成是合法结果。
    # 运行中进度与跨页同步由 G4/G5 的长任务验证。
    L.check(bool(seq), '任务队列应显示有效状态')
    L.note('状态序列 ' + '→'.join(seq))
    row = L.task_row(page, tid)
    L.has_text(row.inner_text(), '5/5 页', '进度列')
    app.shot('b4-task-done')

    # 磁盘产物（任务输出在 <输出根>/<时间戳>_<id6>/）
    deadline = time.time() + 30
    found: list[str] = []
    while time.time() < deadline:
        dirs = [d for d in L.OUT_ROOT.glob(f'*_{tid[:6]}') if d.is_dir()]
        if dirs:
            found = sorted(p.name for p in dirs[0].glob('*'))
            if len(found) >= 3:
                break
        time.sleep(0.3)
    for name in ('sample1.pdf', 'sample2.pdf', 'sample_multi.pdf'):
        L.check(name in found, f'输出目录缺少 {name}，实际 {found}')
    L.note(f'产物 {found}')


@L.case('B5', '结果页：树选中 → 预览图加载 → 翻页',
       steps='点侧栏「结果」→ 确认结果树含本次任务 → 点该批次下的 sample_multi.tiff → 等预览图 → 点「下一页」',
       expect='结果树里出现本次任务对应的批次节点（批次名是「时间 · 目标 · N 件」，任务 id 在节点 title 里）；'
              '预览工具条显示输出名 sample_multi.pdf 与「/ 3」；页面图 naturalWidth>0 且 alt=第 1 页；'
              '翻页后页码=2、图换为第 2 页（期望已按修复后行为更新：批次名不再显示 12 位任务 id）')
def test_b5(app: L.App) -> None:
    page = app.page
    tid = STATE.get('tid', '')
    app.nav('results')
    aside = page.locator('main aside')
    L.wait_text(aside, '件', '结果树')
    if tid:
        # 批次名改成人能读的「11-06 06:31 · 分件合并 · 2 件」，任务 id 落到节点 title
        node = aside.locator(f'div.h-7[title*="{tid}"]')
        L.check(node.count() >= 1, f'结果树里找不到任务 {tid}（批次节点 title 应含任务 id）')
        L.has_text(node.first.inner_text(), '件', '批次节点文案（时间 · 目标 · N 件）')
        L.not_has_text(node.first.inner_text(), tid, '批次节点正文不应直接显示 12 位任务 id')
    # 结果树里文件行显示的是「件名」（上传时的源文件名），title 里是输出文件名
    item = aside.locator('div.pl-9[title="sample_multi.pdf"]').first
    item.wait_for(state='visible', timeout=15_000)
    item.click(timeout=10_000)
    page.wait_for_timeout(400)

    img = page.locator('main img').first
    img.wait_for(state='visible', timeout=15_000)
    page.wait_for_function(
        "() => { const i = document.querySelector('main img');"
        " return i && i.complete && i.naturalWidth > 0 }", timeout=15_000)
    L.has_text(img.get_attribute('alt') or '', '第 1 页', '预览图 alt')
    tb = page.locator('div.tb').filter(has=page.locator('input[type=checkbox]')).first
    toolbar = tb.inner_text()
    L.has_text(toolbar, 'sample_multi.pdf', '预览工具条（输出文件名）')
    L.has_text(toolbar, '/ 3', '预览总页数')
    L.check(tb.locator('input[type=checkbox]').first.is_checked(), '「文本层」默认应勾选')
    app.shot('b5-preview-page1')

    next_btn = page.locator('main button[title="下一页"]').first
    L.check(next_btn.is_enabled(), '「下一页」在多页 PDF 上应可用')
    # 多人共用 8010 时会有 WS 刷新导致重绘，点击可能多次重试；状态断言仍然严格
    clicked = False
    for _ in range(4):
        try:
            next_btn.click(timeout=4_000)
            clicked = True
            break
        except L.PWTimeoutError:
            page.wait_for_timeout(300)
    L.check(clicked, '「下一页」点击 4 次仍未成功（按钮被遮挡或界面持续重绘）')
    page.wait_for_function(
        "() => { const i = document.querySelector('main img');"
        " return i && i.complete && i.naturalWidth > 0 && (i.alt || '').includes('第 2 页') }", timeout=20_000)
    L.eq(tb.locator('input.cell-input').first.input_value(), '2', '页码输入框')
    L.has_text(tb.inner_text(), '/ 3', '翻页后总页数')
    app.shot('b5-preview-page2')


@L.case('B6', '从结果页返回转换页：已选文件仍在（切页签不丢清单）',
       steps='点侧栏「转换」回转换页，读清单与底部状态栏',
       expect='返回后转换页可用，并且**已选的 3 个文件仍在清单里**（切页签不再清空）；'
              '「本次结果」面板已按产品调整移除（清单即状态视图，任务 id 在底部状态栏）'
              '——期望已按修复后行为更新（原断言是「清单清空」）')
def test_b6(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    L.has_text(page.inner_text('main'), '待转换清单', '返回后的转换页')
    body = L.section_text(page, '待转换清单')
    for name in ('sample1.png', 'sample2.png', 'sample_multi.tiff'):
        L.has_text(body, name, '切页签后仍在的清单文件')
    L.eq(L.section_rows(page, '待转换清单').count(), 3, '切页签后清单行数')
    L.has_text(page.inner_text('main > div:last-child'), '共 3 个文件', '底部合计（文件数）')
    L.eq(L.section(page, '本次结果').count(), 0, '「本次结果」面板已移除（不再渲染）')
    L.note('期望已按修复后行为更新：切页签后转换页清单仍在（3 个文件）；结果面板已按产品调整移除')
    app.shot('b6-back-to-convert-kept')


@L.case('B7', '逐页出图方向：压缩成 ZIP 勾选框默认关，产物按源文件分文件夹落盘',
       steps='转换页选方向「TIFF → PNG」→ 读「压缩成 ZIP」勾选框 → 默认不勾直接跑 → 看磁盘；'
             '再勾上跑一次 → 看磁盘',
       expect='勾选框只在逐页方向（PDF→PNG/JPG、TIFF→PNG）出现、默认未勾选；'
              '不勾时每个源文件一个同名文件夹（<名>\\p001.png…）；勾上后出 <名>.png.zip')
def test_b7(app: L.App) -> None:
    page = _open_convert(app)
    L.open_section(page, '转换选项')
    trig = _direction_trigger(page)
    L.pick_select(page, trig, 'TIFF → PNG')
    page.wait_for_timeout(300)

    box = page.locator('main label').filter(has_text='压缩成 ZIP').locator('input[type=checkbox]').first
    L.eq(box.count(), 1, '「压缩成 ZIP」勾选框数量')
    L.check(not box.is_checked(), '「压缩成 ZIP」默认应未勾选')
    app.shot('b7-zip-unchecked')

    # ① 默认（不勾）：多页 TIFF 逐页散页
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success')
    tid1 = L.footer_task_id(page)
    app.nav('tasks')
    _watch_status(page, tid1)

    def _out_dir(tid: str, timeout: int = 30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            dirs = [d for d in L.OUT_ROOT.glob(f'*_{tid[:6]}') if d.is_dir()]
            if dirs:
                return dirs[0]
            time.sleep(0.3)
        return None

    d1 = _out_dir(tid1)
    L.check(d1 is not None, '找不到本任务的输出目录')
    loose = sorted(p.name for p in (d1 / 'sample_multi').glob('p*.png')) if d1 else []
    L.eq(loose, ['p001.png', 'p002.png', 'p003.png'],
         '默认模式下每个源文件一个同名文件夹、页名 p001…')
    L.check(d1 is not None and not (d1 / 'sample_multi.png.zip').exists(),
            '默认模式不应产出 zip')
    L.note(f'默认模式产物 sample_multi\\{loose}')
    app.shot('b7-loose-outputs')

    # ② 勾上：同一份多页 TIFF 打 zip
    app.nav('convert')
    box = page.locator('main label').filter(has_text='压缩成 ZIP').locator('input[type=checkbox]').first
    box.check()
    page.wait_for_timeout(200)
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success')
    tid2 = L.footer_task_id(page)
    app.nav('tasks')
    _watch_status(page, tid2)
    d2 = _out_dir(tid2)
    L.check(d2 is not None and (d2 / 'sample_multi.png.zip').is_file(),
            f'勾选后应产出 sample_multi.png.zip（实际 {sorted(p.name for p in d2.glob("*")) if d2 else "无目录"}）')
    app.shot('b7-zip-output')

    # 收尾：勾选框复位，避免影响后续用例
    app.nav('convert')
    box = page.locator('main label').filter(has_text='压缩成 ZIP').locator('input[type=checkbox]').first
    box.uncheck()
    page.wait_for_timeout(150)
