# -*- coding: utf-8 -*-
"""B 转换页（task #8 重设计后结构）：选目录自动扫描 → 批次摘要 → 方向 → 核对输出 → 开始 → 状态流转 → 结果页预览 → 返回。

断言按新信息架构更新（设计 docs/设计/子界面重设计.md §4）：
- 按钮 ≤ 4：选择目录 / 更改输出 / 更多 / 开始转换；DPI 等参数收进「转换参数」对话框。
- 六方向是固定单选组（2 行 × 3 列），不再是下拉；改方向不重扫磁盘。
- 主区默认给批次摘要（文件数 / 页数 / 类型分布 / 异常数），不逐行渲染文件（r2 审核 F3）；
  完整明细（含计划输出）在「更多 → 查看文件」对话框。
- 「核对输出」收进「更多」菜单（r2 审核 F2），在宽对话框里看计划，不再用 toast 断言。
- 逐页出图默认 <名>\p001.png（与后端 pipeline.py:543 一致）；勾「压缩成 ZIP」才出 <名>.png.zip。
"""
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


def _dir_label(page, text: str):
    """六方向固定单选组里的某个方向标签（label 内含 sr-only radio）。"""
    return (
        page.get_by_role('main')
        .get_by_role('radiogroup', name='转换方向')
        .locator('label')
        .filter(has_text=text)
        .first
    )


def _pick_target(page, text: str) -> None:
    lbl = _dir_label(page, text)
    lbl.click()
    page.wait_for_timeout(300)
    L.check(lbl.locator('input[type=radio]').is_checked(), f'方向「{text}」应选中')


def _open_more(page):
    page.locator('main details > summary').filter(has_text='更多').first.click()
    page.wait_for_timeout(150)


def _menu_item(page, text: str):
    return page.locator('main details[open] button').filter(has_text=text).first


def _dialog(page):
    return page.locator('[role="dialog"]')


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


@L.case('B1', '选样张目录自动扫描，核对批次摘要',
       steps='转换页 → 「选择」样张目录（Electron 桥）→ 等扫描完成 → 读批次摘要卡片 / 底部执行区',
       expect='批次摘要卡片「文件 3 · 页 5 · 类型分布 png×2 / tiff×1」（转换页扫描静默完成，无 toast）；'
              '主区默认不再逐行渲染文件（r2 审核 F3：完整明细收进「更多 → 查看文件」）；'
              '底部执行区含同一摘要与输出目录；「开始转换」可用')
def test_b1(app: L.App) -> None:
    page = _open_convert(app)
    L.pick_src(app, B_SRC, wait=None)
    page.wait_for_timeout(400)

    # 默认批次摘要（设计 §4 + r2 审核 F3：只给计数，不逐行渲染）
    L.has_text(page.inner_text('main'), '3 个文件 · 5 页', '批次摘要（文件数/页数）')
    L.has_text(page.inner_text('main'), 'png×2', '批次摘要（类型分布）')
    main_txt = page.inner_text('main')
    for name in ('sample1.png', 'sample2.png', 'sample_multi.tiff'):
        L.not_has_text(main_txt, name,
                       f'主区不应逐行显示 {name}（明细已收进「查看文件」对话框）')

    footer = page.locator('main [data-slot="page-footer"]')
    L.has_text(footer.inner_text(), '3 个文件 · 5 页', '底部执行区摘要')
    L.has_text(footer.inner_text(), '输出：', '底部执行区输出目录')
    start = page.locator('main button').filter(has_text=re.compile('^开始转换$')).first
    L.check(start.is_enabled(), '「开始转换」在有源文件时应可用')
    app.shot('b1-batch-summary')
    L.note(f'底部执行区：{footer.inner_text().strip().splitlines()[0]}')


@L.case('B2', '六方向固定单选：切换不重扫，参数项随方向联动',
       steps='确认默认「图像 → PDF」→ 打开「转换参数」读默认项 → 切「PDF → PNG」→ '
             '再看参数对话框与计划输出 → 选回「图像 → PDF」',
       expect='默认图像→PDF（自动推荐）：参数对话框有 输出格式/质量/合并为一个 PDF，无「压缩成 ZIP」，'
              '页面方向五选一默认「不转」（设计 §12 拍板；r2 审核 F4 删除自动转正+手动旋转并存的双控件）；'
              '切 PDF→PNG 后计划输出变 <名>\\p001.png、参数对话框出现「压缩成 ZIP」且无「输出格式」；'
              '扫描请求不重发（改方向不重扫磁盘）；选回图像→PDF 恢复')
def test_b2(app: L.App) -> None:
    page = _open_convert(app)
    L.check(_dir_label(page, '图像 → PDF').locator('input[type=radio]').is_checked(),
            '默认方向应是图像 → PDF（自动推荐）')
    # 默认参数（设计 §12 拍板：页面方向五选一默认「不转」）
    _open_more(page)
    _menu_item(page, '转换参数…').click()
    dlg = _dialog(page)
    dlg.wait_for(state='visible')
    L.has_text(dlg.inner_text(), '输出格式', '图像→PDF 参数：输出格式')
    L.has_text(dlg.inner_text(), '合并为一个 PDF', '图像→PDF 参数：合并为一个 PDF')
    L.not_has_text(dlg.inner_text(), '压缩成 ZIP', '图像→PDF 参数：不应有压缩成 ZIP')
    # 「自动转正」只作为五选一的一个选项出现，不再是独立开关（r2 审核 F4）
    L.not_has_text(dlg.inner_text(), '手动旋转', '参数对话框不应再有「手动旋转」下拉（并入五选一）')
    orient = dlg.get_by_role('radiogroup', name='页面方向')
    L.eq(orient.count(), 1, '参数对话框内应有页面方向单选组')
    L.eq(orient.get_by_role('radio').count(), 5, '页面方向应有五个选项')
    L.check(orient.locator('label').filter(has_text='不转').locator('input').is_checked(),
            '页面方向默认「不转」')
    dpi = dlg.locator('input[type=number]').first
    L.eq(dpi.input_value(), '300', 'DPI 默认 300')
    dpi.fill('150')
    dlg.get_by_role('button', name='应用').click()
    page.wait_for_timeout(300)
    L.has_text(page.inner_text('main'), 'DPI 150', '参数摘要跟随 DPI')

    # 切方向：不改磁盘扫描，只改 target 与计划输出
    scans_before = len([r for r in app.collector.requests if '/api/scan' in r.text])
    _pick_target(page, 'PDF → PNG')
    scans_after = len([r for r in app.collector.requests if '/api/scan' in r.text])
    L.eq(scans_after, scans_before, '切方向不应重发扫描请求')
    # 计划输出在「查看文件」对话框里核对（r2 审核 F3：主区不再逐行渲染）
    _open_more(page)
    _menu_item(page, '查看文件').click()
    files_dlg = _dialog(page)
    L.has_text(files_dlg.inner_text(), 'sample_multi\\p001.png',
               '逐页出图默认计划输出 <名>\\p001.png（与后端一致）')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    _open_more(page)
    _menu_item(page, '转换参数…').click()
    dlg = _dialog(page)
    L.not_has_text(dlg.inner_text(), '输出格式', 'PDF→PNG 参数：不应有输出格式')
    L.has_text(dlg.inner_text(), '压缩成 ZIP', 'PDF→PNG 参数：出现压缩成 ZIP')
    L.check(not dlg.locator('label').filter(has_text='压缩成 ZIP').locator('input').is_checked(),
            '压缩成 ZIP 默认不勾选')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    app.shot('b2-direction-pdf2png')

    _pick_target(page, '图像 → PDF')
    _open_more(page)
    _menu_item(page, '查看文件').click()
    L.has_text(_dialog(page).inner_text(), 'sample1.pdf', '选回图像→PDF 计划输出恢复')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    app.shot('b2-direction-back')


@L.case('B3', '核对输出干跑：算出产物、不建任务',
       steps='点「核对输出」→ 读对话框统计 → 确认没有发出任务提交',
       expect='对话框「预计 3 件 / 5 页」且标「试算通过」，计划输出带「（试算，未写入）」；'
              '不发出 POST /api/tasks（只有 /api/tasks/preview）')
def test_b3(app: L.App) -> None:
    page = _open_convert(app)
    before = len([r for r in app.collector.requests if r.text.endswith('/api/tasks')])
    # r2 审核 F2：核对输出收进「更多」菜单（工具条不再放核对按钮）
    _open_more(page)
    _menu_item(page, '核对输出').click()
    head = page.locator('[data-testid="review-head"]')
    head.wait_for(state='visible')
    L.has_text(head.inner_text(), '预计 3 件 / 5 页', '核对统计')
    L.has_text(head.inner_text(), '试算通过', '试算通过标记')
    paths = _dialog(page).locator('table.dt tbody tr td:nth-child(5) span').evaluate_all(
        'els => els.map(e => e.getAttribute("title"))')
    L.check(all(p and '（试算，未写入）' in p for p in paths), f'计划输出应为试算路径：{paths}')
    L.eq(len([r for r in app.collector.requests if r.text.endswith('/api/tasks')]),
         before, '核对输出不应提交任务')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    L.note(f'试算路径示例：{paths[0] if paths else "无"}')
    app.shot('b3-review-dryrun')


@L.case('B4', '开始转换 → 任务状态流转 → 产出落盘',
       steps='点「开始转换」→ 读 toast → 底部执行区取任务 id 并等终态 → 任务页连续采样状态徽标 → 核对磁盘产物',
       expect='toast「已开始转换：<id>」；底部执行区出现任务 id 并转「已完成」+「打开本批输出」；'
              '任务终态已完成、进度 5/5 页；'
              '输出目录出现 sample1.pdf / sample2.pdf / sample_multi.pdf')
def test_b4(app: L.App) -> None:
    page = _open_convert(app)
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success')

    footer = page.locator('main [data-slot="page-footer"]')
    tid = L.footer_task_id(page)
    STATE['tid'] = tid
    L.note(f'任务 {tid}')
    L.has_text(footer.inner_text(), '查看任务', '运行态出现「查看任务」')
    L.wait_text(footer, '已完成', '底部执行区任务终态', timeout=90_000)
    L.has_text(footer.inner_text(), '打开本批输出', '完成态主按钮变「打开本批输出」')
    app.shot('b4-footer-done')

    app.nav('tasks')
    seq = _watch_status(page, tid)
    for st in seq:
        L.check(st in _STATUS_SET, f'出现未知状态文案 {st!r}（序列 {seq}）')
    L.check(seq[-1] == '已完成', f'终态应为已完成，实际序列 {seq}')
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


@L.case('B6', '从结果页返回转换页：扫描结果与方向仍在（切页签不丢状态）',
       steps='点侧栏「转换」回转换页，读批次摘要、方向单选与底部执行区',
       expect='返回后转换页可用，批次摘要仍是 3 个文件 · 5 页（tabState 缓存 scan/target）；'
              '「本次结果」面板保持移除（清单即状态视图，任务 id 在底部执行区）')
def test_b6(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    L.has_text(page.inner_text('main'), '通用转换', '返回后的转换页')
    L.has_text(page.inner_text('main'), '3 个文件 · 5 页', '切页签后批次摘要仍在')
    L.has_text(page.locator('main [data-slot="page-footer"]').inner_text(),
               '已完成，输出在输出目录', '底部执行区保留任务终态')
    L.eq(page.locator('main').get_by_text('本次结果').count(), 0,
         '「本次结果」面板已移除（不再渲染）')
    L.note('期望已按新结构更新：切页签后转换页批次摘要仍在；任务状态在底部执行区')
    app.shot('b6-back-to-convert-kept')


@L.case('B7', '逐页出图方向：压缩成 ZIP（参数对话框内）默认关，产物按源文件分文件夹落盘',
       steps='转换页选方向「TIFF → PNG」→ 在「转换参数」里读「压缩成 ZIP」→ 默认不勾直接跑 → 看磁盘；'
             '再勾上跑一次 → 看磁盘',
       expect='勾选框只在逐页方向（PDF→PNG/JPG、TIFF→PNG）出现、默认未勾选；'
              '不勾时每个源文件一个同名文件夹（<名>\\p001.png…）；勾上后出 <名>.png.zip')
def test_b7(app: L.App) -> None:
    page = _open_convert(app)
    _pick_target(page, 'TIFF → PNG')

    def _zip_box():
        _open_more(page)
        _menu_item(page, '转换参数…').click()
        dlg = _dialog(page)
        dlg.wait_for(state='visible')
        return dlg, dlg.locator('label').filter(has_text='压缩成 ZIP').locator('input').first

    dlg, box = _zip_box()
    L.check(not box.is_checked(), '「压缩成 ZIP」默认应未勾选')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    app.shot('b7-zip-unchecked')

    # ① 默认（不勾）：多页 TIFF 逐页散页，每个源文件一个同名文件夹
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

    # ② 勾上（参数对话框内）：同一份多页 TIFF 打 zip
    app.nav('convert')
    dlg, box = _zip_box()
    box.check()
    dlg.get_by_role('button', name='应用').click()
    page.wait_for_timeout(300)
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success')
    tid2 = L.footer_task_id(page)
    app.nav('tasks')
    _watch_status(page, tid2)
    d2 = _out_dir(tid2)
    L.check(d2 is not None and (d2 / 'sample_multi.png.zip').is_file(),
            f'勾选后应产出 sample_multi.png.zip（实际 {sorted(p.name for p in d2.glob("*")) if d2 else "无目录"}）')
    app.shot('b7-zip-output')

    # 收尾：勾选框复位（参数对话框草稿制，「应用」才生效），避免影响后续用例
    app.nav('convert')
    dlg, box = _zip_box()
    box.uncheck()
    dlg.get_by_role('button', name='应用').click()
    page.wait_for_timeout(200)
