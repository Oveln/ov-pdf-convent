# -*- coding: utf-8 -*-
"""G 异常与边界：空提交、坏路径、非图像、重复提交、切页签、F5、小窗布局、僵尸任务 P0。

本场景会真实点击「清理」以外的破坏性按钮，并在结束时把输出目录恢复成夹具目录。
"""
from __future__ import annotations

import re
import shutil
import time

import pwlib as L

STATE: dict[str, str] = {}
ACTIVE = {'进行中', '排队中'}


def _src_input(page):
    return page.locator('input[placeholder*="扫描件"]').first


def _queue_num(page) -> int:
    m = re.search(r'队列\s*(\d+)', page.inner_text('header'))
    L.check(m is not None, '顶栏读不到队列数字')
    return int(m.group(1))


def _scan_archive(page) -> None:
    src = _src_input(page)
    src.fill(str(L.ARCHIVE))
    src.press('Enter')
    L.toast(page, '扫描完成：40 个文件 / 40 页', timeout=25_000)


@L.case('G1', '空提交：无源文件时主按钮禁用',
       steps='转换页不选文件直接看「开始转换」「预览」；分件页不选目录看「开始」与其 title',
       expect='转换页两个按钮都禁用且点击不发请求；分件页「开始」禁用，外层 title 提示「先选择原图像存储文件夹」')
def test_g1(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    before = len([r for r in app.collector.requests if r.text.endswith('/api/tasks')])
    start = page.locator('main button').filter(has_text=re.compile('^开始转换$')).first
    prev = L.button(page, '预览')
    L.check(start.is_disabled(), '无源文件时「开始转换」应禁用')
    L.check(prev.is_disabled(), '无源文件时「预览」应禁用')
    # 用真实鼠标点一下禁用按钮的坐标：不应产生任何提交
    box = start.bounding_box()
    L.check(box is not None, '「开始转换」不可见')
    page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.wait_for_timeout(400)
    after = len([r for r in app.collector.requests if r.text.endswith('/api/tasks')])
    L.eq(after, before, '禁用状态下点击不应提交任务')
    app.shot('g1-convert-disabled')

    app.nav('split')
    split_start = page.locator('span[title="先选择原图像存储文件夹"] button').first
    L.check(split_start.is_disabled(), '分件页无源时「开始」应禁用')
    L.eq(page.locator('span[title="先选择原图像存储文件夹"]').count(), 1, '「开始」外层提示数量')
    app.shot('g1-split-disabled')


@L.case('G2', '扫描不存在目录：只报错、不伪造数据',
       steps='分件页把源目录填成 Z:\\不存在的盘\\扫描件 并回车',
       expect='扫描失败并明确提示「扫描失败：目录不存在：<路径>」；合并清单保持空态；「开始」保持禁用；'
              '页面上不出现「演示数据」（期望已按修复后行为更新：原先塞 12 文件 / 36 页假数据且允许提交）')
def test_g2(app: L.App) -> None:
    page = app.page
    src = _src_input(page)
    try:
        src.fill('Z:\\不存在的盘\\扫描件')
        src.press('Enter')
        text = L.toast(page, '扫描失败', timeout=20_000)
        page.wait_for_timeout(600)
        main = page.inner_text('main')
        rows_text = L.section_text(page, '合并清单')
        start_enabled = page.locator('main button').filter(has_text=re.compile('^开始$')).first.is_enabled()
        app.shot('g2-scan-failed')
        problems = []
        if '演示数据' in main:
            problems.append('页面上仍出现「演示数据」字样（用户容易当成真数据）')
        if '不存在' not in text:
            problems.append(f'扫描失败提示没有说清原因：{text!r}')
        if '选择原图像存储文件夹后自动扫描' not in rows_text:
            problems.append(f'合并清单没有回到空态：{rows_text.splitlines()[:3]}')
        if start_enabled:
            problems.append('「开始」按钮仍可用（没有扫描结果却允许提交）')
        L.check(not problems, '坏路径扫描后行为不符合修复后预期：' + '；'.join(problems) + f'（toast 原文：{text}）')
        L.note(f'toast：{text}')
    finally:
        src.fill('')
        src.press('Enter')
        page.wait_for_timeout(300)


@L.case('G3', '上传非图像文件（txt）被拒绝',
       steps='转换页上传 notimage.txt；分件页上传同一 txt',
       expect='两处都弹出错误 toast 且清单不增加文件；分件页提示「仅支持 TIF / TIFF / PDF / PNG / JPG / BMP」')
def test_g3(app: L.App) -> None:
    page = app.page
    txt = L.ART / 'g-edge' / 'notimage.txt'
    txt.parent.mkdir(parents=True, exist_ok=True)
    txt.write_text('not an image', encoding='utf-8')

    app.nav('convert')
    page.set_input_files('main input[type=file][accept]', str(txt))
    text = L.toast(page, '不支持的文件类型', kind='error')
    L.has_text(text, '.pdf', '支持类型列表')
    L.eq(L.section_rows(page, '待转换清单').count(), 1, '转换页清单行数（应为空态占位行）')
    app.shot('g3-convert-txt-rejected')

    app.nav('split')
    # webkitdirectory 只接受目录：造一个只含 txt 的目录，验证文件类型过滤
    txtdir = L.ART / 'g-edge' / 'txtdir'
    txtdir.mkdir(parents=True, exist_ok=True)
    (txtdir / 'notimage.txt').write_text('not an image', encoding='utf-8')
    page.set_input_files('main input[webkitdirectory]', str(txtdir))
    text2 = L.toast(page, '仅支持 TIF', kind='error', timeout=10_000)
    L.has_text(text2, 'PNG', '分件页支持类型列表')
    L.has_text(L.section_text(page, '合并清单'), '分组 0 个', '分件页分组数')
    app.shot('g3-split-txt-rejected')


@L.case('G4', '防重复提交：双击「开始」只产生一个任务',
       steps='扫描样张目录 → 用真实鼠标双击「开始」→ 统计 POST /api/tasks 次数 → 任务页看状态',
       expect='双击只产生 1 个任务（POST 恰好 +1）；任务进入进行中')
def test_g4(app: L.App) -> None:
    page = app.page
    app.nav('split')
    _scan_archive(page)
    before = len([r for r in app.collector.requests if r.text.endswith('/api/tasks')])

    btn = page.locator('main button').filter(has_text=re.compile('^开始$')).first
    box = btn.bounding_box()
    L.check(box is not None, '「开始」按钮不可见')
    page.mouse.dblclick(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    text = L.toast(page, '已开始直接合并', timeout=20_000)
    m = re.search(r'([0-9a-f]{12})', text)
    L.check(m is not None, f'toast 里没有任务 id：{text!r}')
    tid = m.group(1)
    STATE['tid'] = tid
    page.wait_for_timeout(500)
    after = len([r for r in app.collector.requests if r.text.endswith('/api/tasks')])
    L.eq(after, before + 1, '双击后提交次数')
    L.note(f'任务 {tid}，POST /api/tasks {before}→{after}。注意：本用例只在**分件页**用真实鼠标双击，未复现重复提交；'
           'Lead 在**转换页**用同帧两次 click 复现出 2 个任务（Q-12）')

    # 任务运行中「开始」应禁用；切页签回来仍禁用（防重复整批提交，2026-11 交互调整）
    L.check(btn.is_disabled(), '任务运行中「开始」应禁用')
    app.nav('help')
    page.wait_for_timeout(800)
    app.nav('split')
    page.wait_for_timeout(400)
    btn2 = page.locator('main button').filter(has_text=re.compile('^开始$')).first
    footer = page.locator('main [data-slot="page-footer"]')
    L.eq(L.footer_task_id(page), tid, '切页签回来底部状态栏仍是本任务')
    L.check(btn2.is_disabled() or '已完成' in footer.inner_text(),
            '切页签回来「开始」仍禁用（任务未结束时）')

    app.nav('tasks')
    L.wait_task_status(page, tid, ['进行中'], timeout=60_000)
    app.shot('g4-running')


@L.case('G5', '任务进行中切页签再回来，进度仍在',
       steps='任务进行中时切到帮助页停留 → 切回任务页',
       expect='切回后同一任务行仍在，状态仍是进行中或已推进为已完成（不会被页签切换打断/丢失）')
def test_g5(app: L.App) -> None:
    page = app.page
    tid = STATE.get('tid', '')
    L.check(bool(tid), '缺少 G4 的任务 id')
    app.nav('help')
    page.wait_for_timeout(1200)
    app.nav('tasks')
    st = L.task_status(page, tid)
    L.check(st in ACTIVE | {'已完成'}, f'切回任务页后状态异常：{st!r}')
    L.note(f'切回后状态={st}')
    app.shot('g5-after-tab-switch')


@L.case('G6', 'F5 刷新后任务仍在（列表来自服务端）',
       steps='在任务页按 F5 刷新 → 回任务页找同一任务',
       expect='刷新后同一任务 id 仍在列表，状态与刷新前一致或已推进')
def test_g6(app: L.App) -> None:
    page = app.page
    tid = STATE.get('tid', '')
    L.check(bool(tid), '缺少 G4 的任务 id')
    before = L.task_status(page, tid)
    page.reload(wait_until='networkidle')
    app.nav('tasks')
    row = L.task_row(page, tid)
    L.check(row.count() == 1, f'刷新后任务 {tid} 丢失')
    after = L.task_status(page, tid)
    L.check(after in ACTIVE | {'已完成'}, f'刷新后状态异常：{after!r}')
    L.note(f'刷新前 {before} → 刷新后 {after}')
    app.shot('g6-after-reload')


@L.case('G7', '1024x768 小窗：六页签布局可用性',
       steps='把视口缩到 1024x768，逐页截图并检查横向溢出与控件被裁切',
       expect='无页面级横向滚动；顶栏/状态栏完整；主区域内可见按钮的左右边界都在视口内')
def test_g7(app: L.App) -> None:
    page = app.page
    app.resize(1024, 768)
    problems: list[str] = []
    for key, label, _t, _h in L.NAV_ITEMS:
        app.nav(key)
        page.wait_for_timeout(300)
        app.shot(f'g7-1024-{key}')
        ov = page.evaluate(
            '() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth,'
            ' sh: document.documentElement.scrollHeight, ih: window.innerHeight})')
        if ov['sw'] > ov['iw'] + 1:
            problems.append(f'{label}: 页面横向滚动 {ov["sw"]}>{ov["iw"]}')
        footer = page.get_by_test_id('app-statusbar').bounding_box()
        if footer is None or footer['y'] + footer['height'] > 769:
            problems.append(f'{label}: 底部状态栏被挤出视口 {footer}')
        clipped = page.evaluate(
            """() => {
                const bad = [];
                for (const el of document.querySelectorAll('main button, main a[download], header button')) {
                    const r = el.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) continue;
                    const tableScroll = el.closest(".dt-wrap");
                    if (tableScroll) {
                        const bounds = tableScroll.getBoundingClientRect();
                        if (bounds.left >= 0 && bounds.right <= innerWidth + 1 && getComputedStyle(tableScroll).overflowX === "auto") continue;
                    }
                    if (r.right > window.innerWidth + 1 || r.left < -1) {
                        bad.push(((el.innerText || el.title || '?').trim().slice(0, 10)) +
                                 '@' + Math.round(r.left) + '-' + Math.round(r.right));
                    }
                }
                return bad;
            }""")
        if clipped:
            problems.append(f'{label}: {len(clipped)} 个控件超出视口（{clipped[:4]}）')
    app.resize(1440, 900)
    L.check(not problems, '1024x768 布局问题：' + '；'.join(problems))
    L.note('1024x768 六页签均无横向滚动、控件未被裁切')
    app.shot('g7-back-to-1440')


@L.case('G12', '「停止」有二次确认（4 秒内再点才真的取消）',
       steps='任务进行中时点工具条「停止」→ 读按钮文案 → 等 4.5 秒看是否复原 → 再点两次（确认）→ 读 toast',
       expect='第一次点「停止」只把按钮变成红色的「确认停止」，4 秒内不点就自动复原；再点两次才真的取消，'
              'toast 说明「已停止：当前批次结束，已产出文件保留，不可续跑」（新行为）')
def test_g12(app: L.App) -> None:
    page = app.page
    tid = STATE.get('tid', '')
    L.check(bool(tid), '缺少 G4 的任务 id')
    app.nav('split')
    page.wait_for_timeout(300)
    stop = page.locator('main button').filter(has_text=re.compile('^停止$')).first
    if stop.count() == 0 or stop.is_disabled():
        L.note('当前任务已不在进行中，「停止」按钮禁用，跳过二次确认验证（G8 会照常收尾）')
        return
    stop.click()
    page.wait_for_timeout(300)
    confirm = page.locator('main button').filter(has_text=re.compile('^确认停止$')).first
    L.check(confirm.count() == 1, '第一次点「停止」后按钮没有变成「确认停止」')
    cls = confirm.get_attribute('class') or ''
    L.check('destructive' in cls or 'text-destructive' in cls, f'「确认停止」不是红色样式：{cls}')
    app.shot('g12-stop-confirm')
    page.wait_for_timeout(4500)
    L.check(page.locator('main button').filter(has_text=re.compile('^停止$')).count() == 1,
            '4 秒后按钮没有自动复原成「停止」')

    # 真的走完确认：第一次进入确认态，第二次才取消
    page.locator('main button').filter(has_text=re.compile('^停止$')).first.click()
    page.wait_for_timeout(250)
    page.locator('main button').filter(has_text=re.compile('^确认停止$')).first.click()
    text = L.toast(page, '已停止', timeout=15_000)
    L.has_text(text, '不可续跑', '停止 toast 文案')
    L.note(f'toast：{text}')
    app.shot('g12-stopped')


@L.case('G8', '收尾：取消并移除本场景的 40 页任务',
       steps='任务页对该任务连点两次「取消任务」（二次确认）→ 等已取消 → 连点两次「从列表移除」',
       expect='取消生效（终态已取消），随后可从列表移除')
def test_g8(app: L.App) -> None:
    page = app.page
    tid = STATE.get('tid', '')
    L.check(bool(tid), '缺少 G4 的任务 id')
    app.nav('tasks')
    row = L.task_row(page, tid)
    if row.count() == 0:
        L.note('任务已被外部清理（Lead 同时在用 8010），跳过')
        return
    if row.locator('button[title^="取消任务"]').count() == 1:
        L.confirm_click(L.row_action(row, 'cancel'))
        L.toast(page, '已请求停止', timeout=10_000)
        L.wait_task_status(page, tid, ['已取消', '已完成'], timeout=90_000)
    row = L.task_row(page, tid)
    if row.locator('button[title^="从列表移除"]').count() == 1:
        L.confirm_click(L.row_action(row, 'remove'))
        L.toast(page, '已从列表移除', timeout=10_000)
    L.eq(L.task_row(page, tid).count(), 0, '收尾后任务行数')
    app.shot('g8-cleanup')


@L.case('G10', '坏路径点「预览」：错误文案是否指向真实原因',
       steps='分件页把源目录填成 Z:\\不存在的盘\\扫描件（不回车）→ 直接点「预览」',
       expect='提示指向真实原因「预览失败：目录不存在：<路径>」，而不是「预览接口未就绪（服务没起）」'
              '（期望已按修复后行为更新）')
def test_g10(app: L.App) -> None:
    page = app.page
    app.nav('split')
    src = _src_input(page)
    src.fill('Z:\\不存在的盘\\扫描件')
    src.press('Tab')
    page.wait_for_timeout(300)
    L.button(page, '预览').click()
    text = L.toast(page, '预览', timeout=15_000)
    app.shot('g10-preview-error')
    problems = []
    if '接口未就绪' in text:
        problems.append(f'把参数错误说成服务未就绪：{text!r}')
    if '不存在' not in text and '路径' not in text:
        problems.append(f'提示里没有任何「路径/不存在」信息：{text!r}')
    L.check(not problems, '；'.join(problems))
    L.note(f'期望已按修复后行为更新；toast：{text}')


@L.case('G11', '输出文件被删后，结果页的提示是否说清原因',
       steps='跑一个 1 页任务 → 等已完成 → 删掉磁盘上的输出目录 → 结果页选中该文件 → 读提示与 console',
       expect='预览区提示「预览加载失败：文件可能已被清理」并给「打开输出文件夹」按钮，'
              '不再显示成「该文件不支持预览」这种能力问题（期望已按修复后行为更新）')
def test_g11(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    page.set_input_files('main input[type=file][accept]', str(L.SAMPLES / 'sample1.png'))
    L.wait_text(L.section(page, '待转换清单'), 'sample1.png', '待转换清单出现文件')
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success', timeout=20_000)
    tid = L.footer_task_id(page)
    app.nav('tasks')
    L.wait_task_status(page, tid, ['已完成'], timeout=90_000)

    dirs = [d for d in L.OUT_ROOT.glob(f'*_{tid[:6]}') if d.is_dir()]
    L.check(bool(dirs), f'找不到任务 {tid} 的输出目录')
    shutil.rmtree(dirs[0])

    app.nav('results')
    item = page.locator('aside div.pl-9[title="sample1.pdf"]').first
    item.wait_for(state='visible', timeout=15_000)
    item.click(timeout=10_000)
    page.wait_for_timeout(1800)
    # 只取预览区里那句提示，避免把页面别处的字（如 toast）当成提示
    pane = page.evaluate(
        """() => {
            const leaves = [...document.querySelectorAll('main div')]
                .filter(d => d.children.length === 0 && d.innerText.trim());
            const hit = leaves.find(d => /不支持预览|已被清理|不存在|丢失/.test(d.innerText));
            return hit ? hit.innerText.trim() : '';
        }""")
    app.shot('g11-missing-output')
    problems = []
    if '不支持预览' in pane:
        problems.append(f'预览区提示「{pane}」，但真实原因是输出文件已被删除（用户会以为 PDF 坏了）')
    if not any(k in pane for k in ('已被清理', '已丢失', '不存在')):
        problems.append(f'预览区没有说明「文件已丢失/已被清理」，实际提示：{pane!r}')
    if page.locator('main button', has_text='打开输出文件夹').count() == 0:
        problems.append('预览失败时没有「打开输出文件夹」按钮（用户只能自己去翻目录）')
    L.note(f'任务 {tid} 的输出目录已删除，预览区提示 {pane!r}，网络 404 见证据')
    L.check(not problems, '；'.join(problems))


@L.case('G9', '输出目录不可写 → 任务立刻「失败」并回收队列',
       steps='转换页上传 sample1.png → 输出目录设为可写的临时目录（保存成功）→ 在磁盘上把该目录换成同名文件 '
             '→ 点「开始转换」→ 从底部状态栏取本任务 id → 任务页观察 6 秒 → 读队列数字 → 再改回正常输出目录',
       expect='任务在几秒内落到终态「失败」（不再永久进行中）、队列数字回落到提交前，'
              '失败任务允许「从列表移除」——期望已按后端修复后行为更新（原先断言「永久进行中 + 不可移除 + 队列虚高」）')
def test_g9(app: L.App) -> None:
    page = app.page
    blocking = L.ART / 'g-edge' / 'blocked-out'
    if blocking.exists():
        if blocking.is_dir():
            shutil.rmtree(blocking)
        else:
            blocking.unlink()
    tid = ''
    observed: dict[str, object] = {}
    try:
        app.nav('convert')
        page.set_input_files('main input[type=file][accept]', str(L.SAMPLES / 'sample1.png'))
        L.wait_text(L.section(page, '待转换清单'), 'sample1.png', '待转换清单出现文件')
        out = page.locator('main input[placeholder*="输出"]').first
        out.fill(str(blocking))
        out.press('Tab')
        L.toast(page, '输出目录已保存', kind='success')
        # 让「建目录」必然失败：同路径放一个普通文件（等价于网络盘离线/权限被收回/路径被占用）
        shutil.rmtree(blocking)
        blocking.write_text('blocked', encoding='utf-8')

        queue_before = _queue_num(page)
        L.button(page, '开始转换').click()
        L.toast(page, '已开始转换', kind='success')
        app.shot('g9-started-toast')

        # 自己提交的任务 id 从底部状态栏里取（共享 8010 上任务表第一行不一定是本用例的）
        tid = L.footer_task_id(page)

        app.nav('tasks')
        page.wait_for_timeout(1200)
        # 先等它被 orch 线程领走（多人共用 8010 时可能先排队），再观察终态
        deadline = time.time() + 40
        while time.time() < deadline and L.task_status(page, tid) not in ('进行中', '失败'):
            page.wait_for_timeout(300)
        observed['status_1'] = L.task_status(page, tid)
        page.wait_for_timeout(6000)
        observed['status_2'] = L.task_status(page, tid)
        row = L.task_row(page, tid)
        observed['row'] = row.inner_text().replace('\n', ' ')[:120] if row.count() else '(行已消失)'
        observed['removable'] = row.locator('button[title^="从列表移除"]').count()
        observed['cancel_btn'] = row.locator('button[title^="取消任务"]').count()
        observed['queue_before'] = queue_before
        observed['queue_after'] = _queue_num(page)
        app.shot('g9-failed-fast')
    finally:
        if blocking.exists():
            (shutil.rmtree(blocking) if blocking.is_dir() else blocking.unlink())
        # 恢复输出目录，避免影响人工验收
        try:
            app.nav('convert')
            out = page.locator('main input[placeholder*="输出"]').first
            out.fill(str(L.OUT_ROOT))
            out.press('Tab')
            L.toast(page, '输出目录已保存', kind='success', timeout=15_000)
        except Exception as e:  # noqa: BLE001
            L.note(f'恢复输出目录失败：{e}')

    problems = []
    if observed.get('status_2') != '失败':
        problems.append(f'6 秒后状态是 {observed.get("status_2")!r}（应为「失败」）')
    if observed.get('queue_after', 0) > observed.get('queue_before', 0):
        problems.append(f'队列数字虚高：{observed.get("queue_before")} → {observed.get("queue_after")}（任务已结束但队列不回收）')
    L.note(f'任务 {tid}，观察 {observed}')
    L.check(not problems, '输出目录不可创建时任务没有按预期失败：' + '；'.join(problems))
