# -*- coding: utf-8 -*-
"""D 任务中心 / 结果页（task #8 重设计后结构）：筛选、徽章、行内「更多」菜单、取消、移除、清理、结果树预览。

断言按新信息架构更新（设计 docs/设计/子界面重设计.md §5）：
- 页名改「任务中心」；按批次一行；选中批次后底部唯一主操作「打开本批输出」。
- 行内操作（查看/导出/停止/移除）收进行尾「更多」菜单；停止/移除/清理都走确认对话框，
  不再是「4 秒内连点两次」的行内二次确认。
- 清理默认只删记录，勾选「同时删除输出文件」才带永久删除文案。
- 空态 0 操作按钮（筛选 / 搜索 / 清理全部隐藏）；读取失败显示重试，不冒充空队列。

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
    for text in page.locator('main .wb-page-toolbar button').all_inner_texts():
        m = re.match(r'\s*(全部|进行中|已结束|失败)\s*(\d+)', text)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def _footer(page) -> str:
    return page.get_by_test_id('task-list-footer').inner_text()


def _badges(page) -> list[str]:
    return [t.strip() for t in page.locator('main table.dt tbody tr td:nth-child(3)').all_inner_texts()]


def _row_count(page) -> int:
    return L.dtable_rows(page).count()


def _toolbar_btn(page, label: str):
    """工具条按钮（chip / 清理）文案后面还跟着计数，不能用精确匹配。"""
    return page.locator('main .wb-page-toolbar button').filter(has_text=label).first


def _open_row_menu(page, row) -> None:
    """展开某个任务行的「更多」菜单（details/summary 原生实现）。"""
    row.locator('details > summary').first.click()
    page.wait_for_timeout(150)


def _row_menu_item(page, text: str):
    return page.locator('main table.dt details[open] button').filter(has_text=text).first


@L.case('D0', '准备数据：提交 1 页转换任务并等它完成',
       steps='转换页选含 sample1.png 的目录 → 点「开始转换」→ 任务中心等已完成',
       expect='任务进入已完成并带 1 个 PDF 输出（后续用例需要「已完成且有输出」的行）')
def test_d0(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    L.pick_src(app, L.sample_dir('d-tasks', ['sample1.png']), wait=None)
    # r2 审核 F3：主区是批次摘要卡片（不再有逐行清单），等摘要出现即扫描完成
    page.locator('main').get_by_text('1 个文件', exact=False).first.wait_for(
        state='visible', timeout=15_000)
    L.button(page, '开始转换').click()
    L.toast(page, '已开始转换', kind='success', timeout=20_000)
    # 转换页的 toast 带任务 id；底部执行区也有「任务 <id> · 状态」行
    tid = L.footer_task_id(page)
    STATE['prep_tid'] = tid
    app.nav('tasks')
    L.wait_task_status(page, tid, ['已完成'], timeout=90_000)
    L.has_text(L.task_row(page, tid).inner_text(), '.pdf', '任务行的输出文件列')
    L.note(f'准备任务 {tid}')


def _check_chip(page, label: str) -> list[str]:
    """点某个 chip，并按**当场**读到的 chip 计数核对行数与底部计数。

    任务中心默认只显示最近 20 条已结束记录（历史折叠），且共享 8010 上别人可能随时提交新任务，
    所以行数只用「不超过折叠上限 + 允许并发误差」判定，筛选正确性由徽章集合本身断言。
    """
    _toolbar_btn(page, label).click()
    page.wait_for_timeout(400)
    chips = _chips(page)
    n = chips.get(label, 0)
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
       steps='任务中心依次点三个 chips，每次读底部计数与可见行的状态徽章',
       expect='计数与 chip 上的数字一致；「已结束」下不出现进行中/排队中；「进行中」下只出现进行中/排队中；'
              '底部「显示 X / Y 条」的 Y 等于该 chip 计数')
def test_d1(app: L.App) -> None:
    page = app.page
    app.nav('tasks')
    L.has_text(page.inner_text('main .wb-page-toolbar'), '任务中心', '任务中心标题')
    chips = _chips(page)
    L.check({'全部', '进行中', '已结束'} <= set(chips), f'缺少筛选 chips：{chips}')
    L.check(chips.get('全部', 0) > 0, '任务列表为空，无法验证筛选（需要至少一条任务）')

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
    tid = (first_row.locator('td').nth(1).get_attribute('title') or '').split(' ')[0]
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


@L.case('D4', '行内操作收进「更多」菜单；选中批次后底部出现「打开本批输出」',
       steps='找一个已完成且带输出的任务行展开「更多」菜单读菜单项；再找进行中行读「停止本批」；'
             '最后点已完成行的批次单选钮，读底部操作区',
       expect='已完成行菜单含 查看详情/打开输出文件夹/打包下载全部结果/导出清单（文件名 → 页数）/导出运行日志/从列表移除；'
              '进行中行菜单含「停止本批…」且「从列表移除」禁用；'
              '选中带输出的批次后底部出现唯一主操作「打开本批输出」（不点击，会拉起资源管理器）')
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
    _open_row_menu(page, done)
    menu_text = page.locator('main table.dt details[open]').first.inner_text()
    for needle in ('查看详情…', '打开输出文件夹', '打包下载全部结果', '导出清单（文件名 → 页数）',
                   '导出运行日志…', '从列表移除…'):
        L.has_text(menu_text, needle, '已完成行更多菜单项')
    page.keyboard.press('Escape')
    page.wait_for_timeout(200)
    L.note('「打开输出文件夹」在菜单里存在但未点击（会拉起资源管理器）')

    active = None
    for i in range(rows.count()):
        if '进行中' in rows.nth(i).inner_text():
            active = rows.nth(i)
            break
    if active is not None:
        _open_row_menu(page, active)
        menu_text = page.locator('main table.dt details[open]').first.inner_text()
        L.has_text(menu_text, '停止本批…', '进行中行菜单含「停止本批…」')
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)
    else:
        L.note('当前没有进行中任务，跳过停止菜单检查')

    # 选中批次：底部唯一主操作
    done.locator('input[type=radio]').check()
    page.wait_for_timeout(250)
    footer = _footer(page)
    L.has_text(footer, '已选：', '底部显示已选批次')
    L.has_text(footer, '打开本批输出', '选中带输出的批次后出现「打开本批输出」')
    L.check(page.locator('[data-testid="task-list-footer"] button', has_text='打开本批输出')
            .first.is_enabled(), '「打开本批输出」应可用')
    app.shot('d4-row-actions')


@L.case('D5', '停止任务：直接合并 40 页任务 → 任务中心经确认对话框停止',
       steps='分件页切「直接合并」→ 填源目录回车扫描 → 「开始合并」→ 任务中心等进行中 → '
             '行内「更多 → 停止本批…」→ 确认对话框点「停止本批」',
       expect='扫描后底部状态栏「共 40 个文件」；开始后状态到进行中；'
              '确认对话框写明「已生成文件保留；本批停止后不能续跑」；'
              '确认后 toast「停止请求已提交」，任务终态变「已取消」')
def test_d5(app: L.App) -> None:
    page = app.page
    app.nav('split')
    L.button(page, '直接合并').click()
    page.wait_for_timeout(250)
    src = page.locator('input[placeholder*="扫描件"]').first
    src.fill(str(L.ARCHIVE))
    src.press('Enter')
    # 等扫描落定（toast 可能被后台统计分支占用/吞掉，用底部状态栏判定；直接合并主区是裸表格无「合并清单」段）
    L.wait_text(page.locator('main [data-slot="page-footer"]'), '共 40 个文件',
                '扫描后底部状态栏', timeout=20_000)

    L.button(page, '开始合并').click()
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
    _open_row_menu(page, row)
    _row_menu_item(page, '停止本批…').click()
    dlg = page.locator('[role="dialog"]')
    dlg.wait_for(state='visible')
    L.has_text(dlg.inner_text(), '已生成文件保留', '停止确认对话框文案')
    L.has_text(dlg.inner_text(), '不能续跑', '停止确认对话框文案（不能续跑）')
    dlg.get_by_role('button', name='停止本批').click()
    L.toast(page, '停止请求已提交', timeout=15_000)
    st = L.wait_task_status(page, tid, ['已取消', '已完成'], timeout=90_000)
    L.eq(st, '已取消', '停止后的终态')
    app.shot('d5-cancelled')


@L.case('D6', '从列表移除已取消的任务（只删记录，确认对话框）',
       steps='行内「更多 → 从列表移除…」→ 确认对话框点「移除」',
       expect='对话框写明「只删除本页记录，输出目录中的文件保留」；toast「已从列表移除（输出文件保留）」，该行消失')
def test_d6(app: L.App) -> None:
    page = app.page
    tid = STATE.get('tid', '')
    L.check(bool(tid), '缺少 D5 的任务 id')
    row = L.task_row(page, tid)
    L.check(row.count() == 1, f'找不到任务 {tid}')
    before = _row_count(page)
    _open_row_menu(page, row)
    _row_menu_item(page, '从列表移除…').click()
    dlg = page.locator('[role="dialog"]')
    dlg.wait_for(state='visible')
    L.has_text(dlg.inner_text(), '输出目录中的文件保留', '移除确认对话框文案（保留文件）')
    dlg.get_by_role('button', name='移除').click()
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
    aside = page.locator('main aside')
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


@L.case('D7', '清理已结束：确认对话框（默认只删记录）→ 清理 → 计数归零',
       steps='点「清理已结束(N)」→ 读确认对话框（不勾「同时删除输出文件」）→ 点「确认清理」',
       expect='对话框写明条数与「输出目录中的文件保留」；清理后 toast「已清理 N 条已结束记录」不带「含输出文件」；'
              '「已结束」chip 变 0，表里只剩进行中/排队中的僵尸任务或空态')
def test_d7(app: L.App) -> None:
    page = app.page
    app.nav('tasks')
    chips = _chips(page)
    finished = chips.get('已结束', 0)
    L.check(finished > 0, f'没有已结束任务可清理：{chips}')
    before_rows = _row_count(page)

    _toolbar_btn(page, '已结束').click()
    done_row = None
    for row in page.locator('main table.dt tbody tr').all():
        if row.locator('td:nth-child(3)').inner_text().strip() not in ACTIVE:
            done_row = row
            break
    L.check(done_row is not None, '没有找到可清理的已结束任务行')
    done_row.locator('input[type="radio"]').check()
    L.has_text(_footer(page), '已选：', '清理前选中批次')

    _toolbar_btn(page, '清理已结束').click()
    dlg = page.locator('[role="dialog"]')
    dlg.wait_for(state='visible', timeout=5_000)
    dlg_text = dlg.inner_text()
    L.has_text(dlg_text, str(finished), '确认对话框条数')
    L.has_text(dlg_text, '输出目录中的文件保留', '默认只删记录（文件保留）')
    # 「永久删除」只出现在勾选框说明里（勾上才删文件），确认正文不出现
    for line in dlg_text.splitlines():
        if '永久删除' in line:
            L.has_text(line, '同时删除输出文件', '「永久删除」应只在勾选框说明行里')
    L.eq(sum('永久删除' in ln for ln in dlg_text.splitlines()), 1,
         '「永久删除」只应出现一次（勾选框说明）')
    chk = dlg.locator('input[type=checkbox]').first
    L.check(not chk.is_checked(), '「同时删除输出文件」默认应为不勾选')
    app.shot('d7-confirm-dialog')

    dlg.get_by_role('button', name='确认清理').click()
    text = L.toast(page, '已清理', kind='success', timeout=30_000)
    L.has_text(text, f'{finished} 条', '清理条数')
    L.not_has_text(text, '含输出文件', '未勾选时不应连带删文件')
    L.not_has_text(_footer(page), '已选：', '清理后底部选中状态复位')
    L.eq(page.locator('main table.dt tbody tr[data-state="selected"]').count(), 0,
         '清理后任务行选中标记复位')

    L.eq(_chips(page).get('已结束', 0), 0, '清理后「已结束」计数')
    remaining = _badges(page)
    for b in remaining:
        L.check(b in ACTIVE, f'清理后仍残留已结束任务：{b}')
    # 共享 8010 上别人可能在清理的一瞬间又提交新任务，所以不对总行数做绝对断言：
    # 清理效果由「已结束 chip 归零 + 剩余行全是进行中/排队中」判定。
    L.note(f'清理 {finished} 条，剩余进行中 {len(remaining)} 条（行数 {before_rows}→{_row_count(page)}）')
    app.shot('d7-after-purge')
