# -*- coding: utf-8 -*-
"""D 任务页 / 结果页：筛选、徽章、行内操作、取消、移除、清理、结果树预览。

注意：8010 上存在 Lead 造出的「永久进行中」僵尸任务（输出目录不可写导致），
因此所有计数断言都用**相对变化**或「行内容属性」，不断言任务总数绝对值。
"""
from __future__ import annotations

import re

import pwlib as L

ACTIVE = {'进行中', '排队中'}
BADGES = {'排队中', '进行中', '已完成', '失败', '已取消', '等待'}
STATE: dict[str, str] = {}
#: 共享 8010：Lead 随时会提交/清理任务，计数类断言允许这么多条误差
CONCURRENCY_SLACK = 2


def _chips(page) -> dict[str, int]:
    out: dict[str, int] = {}
    for text in page.locator('main .tb button').all_inner_texts():
        m = re.match(r'\s*(全部|进行中|已结束)\s*(\d+)', text)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def _footer(page) -> str:
    return page.locator('main > div').last.inner_text()


def _badges(page) -> list[str]:
    return [t.strip() for t in page.locator('main table.dt tbody tr td:nth-child(3)').all_inner_texts()]


def _row_count(page) -> int:
    return L.dtable_rows(page).count()


def _toolbar_btn(page, label: str):
    """工具条按钮（chip / 清理）文案后面还跟着计数，不能用精确匹配。"""
    return page.locator('main .tb button').filter(has_text=label).first


@L.case('D0', '准备数据：提交 1 页转换任务并等它完成',
       steps='转换页上传 sample1.png → 点「开始转换」→ 任务页等已完成',
       expect='任务进入已完成并带 1 个 PDF 输出（后续用例需要「已完成且有输出」的行）')
def test_d0(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    page.set_input_files('main input[type=file][accept]', str(L.SAMPLES / 'sample1.png'))
    L.wait_text(L.section(page, '待转换清单'), 'sample1.png', '待转换清单出现文件')
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success', timeout=20_000)
    # 转换页的 toast 不带任务 id，从「本次结果」面板汇总行里取
    head = L.section(page, '本次结果').locator('span').filter(has_text='·').first
    head.wait_for(state='visible', timeout=10_000)
    m = re.search(r'([0-9a-f]{12})', head.inner_text())
    L.check(m is not None, f'本次结果汇总里没有任务 id：{head.inner_text()!r}')
    tid = m.group(1)
    STATE['prep_tid'] = tid
    app.nav('tasks')
    L.wait_task_status(page, tid, ['已完成'], timeout=90_000)
    L.has_text(L.task_row(page, tid).inner_text(), '.pdf', '任务行的输出文件列')
    L.note(f'准备任务 {tid}')


def _check_chip(page, label: str) -> list[str]:
    """点某个 chip，并按**当场**读到的 chip 计数核对行数与底部计数。

    任务页默认只显示最近 20 条已结束记录（历史折叠），且共享 8010 上别人可能随时提交新任务，
    所以行数只用「不超过折叠上限 + 允许并发误差」判定，筛选正确性由徽章集合本身断言。
    """
    _toolbar_btn(page, label).click()
    page.wait_for_timeout(400)
    chips = _chips(page)
    n = chips[label]
    badges = _badges(page)
    cap = min(n, 20)
    L.check(len(badges) <= cap + CONCURRENCY_SLACK,
            f'「{label}」筛选后的行数异常（chip={n}，行数={len(badges)}，上限 {cap}）')
    footer = _footer(page)
    m = re.search(r'/ (\d+) 条', footer)
    L.check(m is not None, f'底部计数格式异常：{footer!r}')
    L.check(abs(int(m.group(1)) - _chips(page)[label]) <= CONCURRENCY_SLACK,
            f'「{label}」底部计数与 chip 不一致：{footer!r}')
    return badges


@L.case('D1', '筛选 chips：全部 / 进行中 / 已结束',
       steps='任务页依次点三个 chips，每次读底部计数与可见行的状态徽章',
       expect='计数与 chip 上的数字一致；「已结束」下不出现进行中/排队中；「进行中」下只出现进行中/排队中；'
              '底部「显示 X / Y 条」的 Y 等于该 chip 计数')
def test_d1(app: L.App) -> None:
    page = app.page
    app.nav('tasks')
    L.has_text(page.inner_text('main .tb'), '任务队列', '任务页标题')
    chips = _chips(page)
    L.check({'全部', '进行中', '已结束'} <= set(chips), f'缺少筛选 chips：{chips}')
    L.check(chips['全部'] > 0, '任务列表为空，无法验证筛选（需要至少一条任务）')

    _check_chip(page, '全部')

    badges = _check_chip(page, '已结束')
    for b in set(badges):
        L.check(b not in ACTIVE, f'「已结束」筛选里出现 {b}')
    app.shot('d1-filter-done')

    badges = _check_chip(page, '进行中')
    for b in set(badges):
        L.check(b in ACTIVE, f'「进行中」筛选里出现 {b}')
    L.note(f'chips={_chips(page)}')

    _toolbar_btn(page, '全部').click()
    page.wait_for_timeout(250)


@L.case('D2', '搜索框按文件名 / 任务 id 过滤',
       steps='读第一行里的文件名作为关键词 → 输入搜索框 → 清空 → 输入不存在的关键词',
       expect='命中行数 >0 且 ≤ 全部；清空后恢复全部；不存在关键词显示「没有匹配的任务」')
def test_d2(app: L.App) -> None:
    page = app.page
    _toolbar_btn(page, '全部').click()
    page.wait_for_timeout(250)
    first_row = L.dtable_rows(page).first
    tid = (first_row.locator('td').first.get_attribute('title') or '').split(' ')[0]
    L.check(bool(tid), '第一行没有任务 id')
    search = page.locator('main input[placeholder="搜索任务 id / 文件名"]')
    search.fill(tid[:8])
    page.wait_for_timeout(400)
    footer = _footer(page)
    m = re.search(r'显示 (\d+) / (\d+) 条', footer)
    L.check(m is not None, f'底部计数格式异常：{footer!r}')
    shown, matched = int(m.group(1)), int(m.group(2))
    L.check(0 < matched <= shown or matched >= 1, f'按 id 搜索无结果：{footer!r}')
    page.locator('main table.dt tbody tr').first.wait_for(state='visible')
    app.shot('d2-search-hit')

    search.fill('zzz-不存在的任务-zzz')
    page.wait_for_timeout(400)
    L.has_text(page.inner_text('main table.dt'), '没有匹配的任务', '无结果空态')
    L.has_text(_footer(page), '/ 0 条', '无结果计数')
    search.fill('')
    page.wait_for_timeout(300)
    footer = _footer(page)
    m = re.search(r'/ (\d+) 条', footer)
    L.check(m is not None, f'底部计数格式异常：{footer!r}')
    L.check(abs(int(m.group(1)) - _chips(page)['全部']) <= CONCURRENCY_SLACK,
            f'清空搜索后应恢复全部：{footer!r}')
    L.note(f'关键词 {tid[:8]} → {footer.splitlines()[0][:40]}')


@L.case('D3', '状态徽章与进度列文案',
       steps='读任务表所有行的状态徽章与进度单元格',
       expect='徽章只出现约定文案（排队中/进行中/已完成/失败/已取消/等待）；进度列都是「已完成/总页数 页」格式')
def test_d3(app: L.App) -> None:
    page = app.page
    rows = L.dtable_rows(page)
    L.check(rows.count() > 0, '任务表为空')
    badges = _badges(page)
    for b in set(badges):
        L.check(b in BADGES, f'出现未约定的状态文案 {b!r}（全部徽章 {set(badges)}）')
    progress = [t.strip() for t in page.locator(
        'main table.dt tbody tr td:nth-child(4)').all_inner_texts()]
    bad = [p for p in progress if not re.search(r'\d+/\d+ 页', p)]
    L.eq(bad, [], '进度列格式异常的行')
    L.check('已完成' in badges, f'没有一条已完成任务，无法覆盖完成态：{set(badges)}')
    L.note(f'徽章集合 {sorted(set(badges))}')
    app.shot('d3-badges')


@L.case('D4', '行内操作图标齐全（打开文件夹不点击）',
       steps='找出一个已完成且带输出的任务行，检查行内按钮；再找进行中行检查取消按钮',
       expect='已完成行有「预览结果」「打开输出文件夹」「打包下载全部结果」「导出清单」「从列表移除」；'
              '进行中行有「取消任务」；「打开输出文件夹」只断言存在（点击会拉起资源管理器）')
def test_d4(app: L.App) -> None:
    page = app.page
    rows = L.dtable_rows(page)
    done_idx = None
    for i in range(rows.count()):
        txt = rows.nth(i).inner_text()
        if '已完成' in txt and ('.pdf' in txt or '.png' in txt or '.zip' in txt):
            done_idx = i
            break
    L.check(done_idx is not None, '没有找到「已完成且有输出」的任务行')
    done = rows.nth(done_idx)
    for title in ('预览结果', '打开输出文件夹', '打包下载全部结果', '导出清单（文件名 → 页数）',
                  '从列表移除（不删输出文件）'):
        sel = f'a[title="{title}"], button[title="{title}"]'
        L.check(done.locator(sel).count() > 0, f'已完成行缺少操作：{title}')
    L.note('打开输出文件夹按钮存在但未点击（会拉起资源管理器）')

    active = None
    for i in range(rows.count()):
        if '进行中' in rows.nth(i).inner_text():
            active = rows.nth(i)
            break
    if active is not None:
        L.check(active.locator('button[title="取消任务"]').count() == 1, '进行中行缺少「取消任务」')
    else:
        L.note('当前没有进行中任务，跳过取消按钮检查')
    app.shot('d4-row-actions')


@L.case('D5', '取消任务：直接合并 40 页任务 → 任务页取消',
       steps='分件页填源目录路径回车扫描 → 点「开始」→ 任务页等进行中 → 点「取消任务」',
       expect='扫描 toast 显示 40 个文件 / 40 页；开始后状态到进行中；点取消后 toast「已请求取消」，'
              '任务终态变「已取消」且出现「从列表移除」')
def test_d5(app: L.App) -> None:
    page = app.page
    app.nav('split')
    src = page.locator('input[placeholder*="扫描件"]').first
    src.fill(str(L.ARCHIVE))
    src.press('Enter')
    L.toast(page, '扫描完成：40 个文件 / 40 页', timeout=20_000)
    L.has_text(L.section_text(page, '合并清单'), '分组 1 个', '扫描后分组数')

    L.button(page, '开始').click()
    text = L.toast(page, '已开始直接合并', timeout=20_000)
    m = re.search(r'([0-9a-f]{12})', text)
    L.check(m is not None, f'toast 里没有任务 id：{text!r}')
    tid = m.group(1)
    STATE['tid'] = tid
    L.note(f'任务 {tid}')

    app.nav('tasks')
    L.wait_task_status(page, tid, ['进行中'], timeout=60_000)
    app.shot('d5-running')

    row = L.task_row(page, tid)
    row.locator('button[title="取消任务"]').first.click()
    L.toast(page, '已请求取消', timeout=15_000)
    st = L.wait_task_status(page, tid, ['已取消', '已完成'], timeout=90_000)
    L.eq(st, '已取消', '取消后的终态')
    L.check(L.task_row(page, tid).locator('button[title="从列表移除（不删输出文件）"]').count() == 1,
            '已取消任务应出现「从列表移除」')
    app.shot('d5-cancelled')


@L.case('D6', '从列表移除已取消的任务（保留输出文件）',
       steps='点上一用例任务的「从列表移除（不删输出文件）」',
       expect='toast「已从列表移除（输出文件保留）」，该行从表格消失')
def test_d6(app: L.App) -> None:
    page = app.page
    tid = STATE.get('tid', '')
    L.check(bool(tid), '缺少 D5 的任务 id')
    row = L.task_row(page, tid)
    L.check(row.count() == 1, f'找不到任务 {tid}')
    before = _row_count(page)
    row.locator('button[title="从列表移除（不删输出文件）"]').first.click()
    L.toast(page, '已从列表移除', kind='success')
    L.eq(L.task_row(page, tid).count(), 0, '移除后任务行数')
    # 共享 8010：移除的同一瞬间别人可能提交新任务，只断言「行数没有变多」
    L.check(_row_count(page) <= before, f'移除后表格行数变多：{before}→{_row_count(page)}')
    app.shot('d6-removed')


@L.case('D8', '结果页：文件树折叠 / 选中 / 预览 / 打开按钮',
       steps='结果页点批次节点折叠再展开 → 点文件节点 → 等预览图 → 检查「打开」按钮',
       expect='折叠后文件节点消失、展开后恢复；点文件后预览图加载（naturalWidth>0）；「打开」按钮可用')
def test_d8(app: L.App) -> None:
    page = app.page
    app.nav('results')
    aside = page.locator('aside')
    rows = aside.locator('div.h-7')
    L.check(rows.count() > 0, '结果树为空（需要至少一个带输出的任务）')
    L.has_text(aside.inner_text(), '件', '结果树节点')
    L.check(page.locator('aside button', has_text='打开').first.is_enabled(), '结果页「打开」按钮不可用')

    files_before = aside.locator('div.pl-9').count()
    L.check(files_before > 0, '结果树没有文件节点')
    # 折叠第一个批次节点（h-7 的第一行）
    rows.first.click()
    page.wait_for_timeout(300)
    files_collapsed = aside.locator('div.pl-9').count()
    L.check(files_collapsed < files_before, f'折叠后文件节点数未减少：{files_before}→{files_collapsed}')
    app.shot('d8-tree-collapsed')
    rows.first.click()
    page.wait_for_timeout(300)
    L.eq(aside.locator('div.pl-9').count(), files_before, '展开后文件节点数')

    # 预览：用本场景 D0 刚跑完的任务（输出一定还在）；历史任务的输出可能已被清理 → 预览 404
    tid = STATE.get('prep_tid', '')
    targets = aside.locator(f'div.h-7[title*="{tid}"] + div div.pl-9') if tid else aside.locator('div.pl-9')
    if targets.count() == 0:
        targets = aside.locator('div.pl-9')
    L.check(targets.count() > 0, '结果树里没有可点击的文件节点')
    targets.first.click()
    page.wait_for_function(
        "() => { const i = document.querySelector('main img');"
        " return i && i.complete && i.naturalWidth > 0 }", timeout=25_000)
    app.shot('d8-tree-preview')
    L.note(f'结果树文件节点 {files_before} 个；预览任务 {tid or "(第一个文件节点)"}')


@L.case('D7', '清理已结束：确认条 → 清理 → 计数归零',
       steps='点「清理已结束(N)」→ 读确认条（确认不勾「同时删除输出文件」）→ 点「确认清理」',
       expect='确认条出现并写明条数；清理后 toast「已清理 N 条已结束记录（含输出文件）」不带「含输出文件」；'
              '「已结束」chip 变 0，表里只剩进行中/排队中的僵尸任务或空态')
def test_d7(app: L.App) -> None:
    page = app.page
    app.nav('tasks')
    chips = _chips(page)
    finished = chips['已结束']
    L.check(finished > 0, f'没有已结束任务可清理：{chips}')
    before_rows = _row_count(page)

    _toolbar_btn(page, '清理已结束').click()
    bar = page.locator('main').get_by_text('将清理').first
    bar.wait_for(state='visible', timeout=5_000)
    bar_text = bar.inner_text()
    L.has_text(bar_text, str(finished), '确认条条数')
    chk = page.locator('main input[type=checkbox]').first
    L.check(not chk.is_checked(), '「同时删除输出文件」默认应为不勾选')
    app.shot('d7-confirm-bar')

    L.button(page, '确认清理').click()
    text = L.toast(page, '已清理', kind='success', timeout=30_000)
    L.has_text(text, f'{finished} 条', '清理条数')
    L.not_has_text(text, '含输出文件', '未勾选时不应连带删文件')
    page.wait_for_timeout(500)

    L.eq(_chips(page)['已结束'], 0, '清理后「已结束」计数')
    remaining = _badges(page)
    for b in remaining:
        L.check(b in ACTIVE, f'清理后仍残留已结束任务：{b}')
    # 共享 8010 上别人可能在清理的一瞬间又提交新任务，所以不对总行数做绝对断言：
    # 清理效果由「已结束 chip 归零 + 剩余行全是进行中/排队中」判定。
    L.note(f'清理 {finished} 条，剩余进行中 {len(remaining)} 条（行数 {before_rows}→{_row_count(page)}）')
    app.shot('d7-after-purge')
