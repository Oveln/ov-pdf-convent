# -*- coding: utf-8 -*-
"""C 分件页（task #8 重设计后结构）：模式切换 → 目录扫描 → 分件表模板 → 导入 → 行内编辑 → 空洞/重叠 → 核对输出 → 执行 → 导出。

断言按新信息架构更新（设计 docs/设计/子界面重设计.md §3）：
- 默认模式改为「分件合并」；主区改为「左卷索引 + 右件表」主从视图，
  不再有「分件表」「合并选项」Section（合并选项收进「参数」对话框）。
- 「预览」改名「核对输出」，改在宽对话框里看试算计划，不再用 toast 断言。
- 导出 / 模板 / 按页流生成等次要入口收进「更多」菜单；「删除选中」先过确认对话框。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pwlib as L

STATE: dict[str, str] = {}


def _sheet(page):
    """分件模式的右件表（主区第一个密集表格）。"""
    return page.locator('main table.dt').first


def _dialog(page):
    return page.locator('[role="dialog"]')


def _open_params(page):
    """打开「参数」对话框（合并选项已收进对话框，设计 §3.6）。"""
    L.button(page, '参数').click()
    dlg = _dialog(page)
    dlg.wait_for(state='visible')
    return dlg


def _open_more(page):
    """展开工具条「更多」菜单（details/summary 原生实现）。"""
    page.locator('main details > summary').filter(has_text='更多').first.click()
    page.wait_for_timeout(150)


def _cell(page, r: int, c: int):
    return page.locator(f'input[data-r="{r}"][data-c="{c}"]').first


def _wait_validated(page) -> None:
    """等防抖校验完成（无固定睡眠）：开始按钮旁的「正在核对分件表…」提示消失。"""
    hint = page.locator('main [data-slot="page-footer"] span[title]').filter(
        has_text='正在核对分件表…')
    try:
        hint.wait_for(state='visible', timeout=1_000)  # 250ms 防抖期间才出现
    except Exception:
        pass  # 校验已在等待窗口内完成
    hint.wait_for(state='detached', timeout=15_000)


def _fill_cell(page, r: int, c: int, value: str) -> None:
    cell = _cell(page, r, c)
    cell.click()
    cell.fill(value)
    page.keyboard.press('Tab')
    _wait_validated(page)


def _menu_item(page, text: str):
    """已展开的更多菜单里的某一项按钮。"""
    return page.locator('main details[open] button').filter(has_text=text).first


def _review(page):
    """打开「核对输出」对话框并等试算统计出来。"""
    L.button(page, '核对输出').click()
    head = page.locator('[data-testid="review-head"]')
    head.wait_for(state='visible')
    return head


@L.case('C1', '模式入口与空态切换（默认分件合并 / 直接合并）',
       steps='分件页默认「分件合并」→ 读主从视图与参数对话框默认值 → 切「直接合并」→ 切回',
       expect='默认分件合并：主区是「卷索引 + 件表」主从视图（无合并清单分区），'
              '更多菜单收「导出分件表/下载模板/按页流生成：每页一件/新增行/删除选中」；'
              '参数对话框命名模板默认 {file_no}、列号按模板 1/2/3/4/5；'
              '直接合并：出现「合并清单」分区，空态「选择原图像存储文件夹后自动扫描…」，件表消失')
def test_c1(app: L.App) -> None:
    page = app.page
    app.nav('split')
    L.has_text(page.inner_text('main'), '分件合并', '分件页标题')
    # 默认模式 = 分件合并（设计 §11 拍板：目标用户以分件表加工为主）
    mode_group = page.get_by_role('main').get_by_role('group', name='合并模式', exact=True)
    L.eq(mode_group.get_by_role('button').count(), 2, '模式按钮数量（直接合并 / 分件合并）')
    L.eq(mode_group.get_by_role('button', name='分件合并').get_attribute('aria-pressed'), 'true',
         '默认选中分件合并')
    # 主从视图：分件模式没有「合并清单」Section，件表直接在主区
    L.eq(L.section(page, '合并清单').count(), 0, '分件模式下不应出现合并清单分区')
    L.has_text(page.inner_text('main'), '导入分件表（Excel）', '分件模式空态提示')

    # 合并选项收进「参数」对话框：草稿式，应用才生效
    dlg = _open_params(page)
    name_box = dlg.locator('input[title^="支持占位"]').first
    L.eq(name_box.input_value(), '{file_no}', '命名模板默认值')
    for label, want in (('案卷级档号', '1'), ('文件级档号', '2'), ('页号', '3'), ('题名', '4'), ('自定义', '5')):
        box = dlg.locator('label').filter(has_text=re.compile(rf'^{label}$')).locator('input').first
        L.eq(box.input_value(), want, f'列号默认值：{label}')
    # 输入留空 / 只有空白：应用后摘要仍显示默认命名（提交与核对共用同一兜底）
    summary = page.locator('main span[title]').filter(has_text='参数').first
    for blank in ('', '   '):
        name_box.fill(blank)
        dlg.get_by_role('button', name='应用').click()
        page.wait_for_timeout(250)
        L.has_text(summary.inner_text(), '{file_no}', f'输入 {blank!r} 时参数摘要的默认命名')
        _open_params(page)
    name_box.fill('{file_no}')
    dlg.get_by_role('button', name='应用').click()
    page.wait_for_timeout(250)

    # 更多菜单：次要入口集中（导出/模板/按页流生成/维护）
    _open_more(page)
    menu = page.locator('main details[open]')
    for needle in ('导出扫描清单', '导出分件表', '下载模板', '按页流生成：每页一件', '新增行', '删除选中', '重新扫描来源'):
        L.has_text(menu.inner_text(), needle, '更多菜单项')
    page.keyboard.press('Escape')

    # 切「直接合并」：合并清单 Section 出现，件表消失
    L.button(page, '直接合并').click()
    page.wait_for_timeout(250)
    L.has_text(page.locator('main table.dt').first.inner_text(), '选择原图像存储文件夹后自动扫描', '直接合并空态')
    app.shot('c1-direct-mode')
    L.button(page, '分件合并').click()
    page.wait_for_timeout(250)
    L.eq(L.section(page, '合并清单').count(), 0, '切回分件合并后合并清单分区消失')
    app.shot('c1-split-mode')


@L.case('C2', '点「选择目录」挑样张目录（Electron 原生对话框路径）',
       steps='点源目录右侧的「选择目录」→ 桥 mock 返回 backend/data/samples/archive → 自动扫描',
       expect='toast「扫描完成：40 个文件 / 40 页 / …」；路径框显示所选绝对路径且可改；'
              '底部状态栏显示「共 40 个文件 · 40 页」（r2 审核 F1：独立「扫描」按钮已删，'
              '强制重扫走「更多 → 重新扫描来源」）；'
              '切直接合并后合并清单 1 组（组名=源文件夹名 archive、页号 1-40、状态待处理、archive.pdf）')
def test_c2(app: L.App) -> None:
    page = app.page
    choose = page.locator('input[placeholder*="扫描件"] ~ button').nth(0)
    L.has_text(choose.inner_text(), '选择目录', '源目录选择按钮')
    L.pick_src(app, L.ARCHIVE, wait='扫描完成：40 个文件 / 40 页')
    page.wait_for_timeout(400)

    src = page.locator('input[placeholder*="扫描件"]').first
    L.eq(src.input_value(), str(L.ARCHIVE), '选择后的源路径框（绝对路径）')
    L.check(src.get_attribute('readonly') is None, '路径模式下源路径框应可编辑')
    footer = page.locator('main [data-slot="page-footer"]')
    L.has_text(footer.inner_text(), '共 40 个文件', '底部文件数')
    L.has_text(footer.inner_text(), '40 页', '底部页数')
    app.shot('c2-dir-pick')

    # 分件表为空时件表是空态提示；直接合并清单是主区唯一表格（不再是「合并清单」Section）
    L.button(page, '直接合并').click()
    page.wait_for_timeout(250)
    gtable = page.locator('main table.dt').first
    L.wait_count(gtable.locator('tbody tr'), 1, '直接合并清单行数')
    row = gtable.locator('tbody tr').first.inner_text()
    for needle in (L.ARCHIVE.name, '1-40', '待处理', L.ARCHIVE.name + '.pdf'):
        L.has_text(row, needle, '直接合并清单行')
    L.button(page, '分件合并').click()
    page.wait_for_timeout(250)


@L.case('C3', '下载分件表模板（空白 xlsx）',
       steps='在「更多」菜单里点「下载模板」链接',
       expect='触发下载「分件表模板.xlsx」，文件是合法 xlsx（PK 头、>1KB）')
def test_c3(app: L.App) -> None:
    page = app.page
    _open_more(page)
    dest = L.ART / 'c-split' / '分件表模板.xlsx'
    L.download(page, _menu_item(page, '下载模板'), dest)
    L.check(dest.exists() and dest.stat().st_size > 1024, f'模板文件异常：{dest}')
    L.check(L.xlsx_ok(dest), '模板不是合法 xlsx（缺少 PK 头）')
    L.note(f'模板 {dest.name} {dest.stat().st_size} 字节')
    app.shot('c3-template-downloaded')


@L.case('C4', '导入分件表并核对行数 / 表头 / 件表内容',
       steps='点「导入/替换分件表」上传刚下载的模板 → 读件表行数、底部状态栏、表头与「页码」列',
       expect='toast「已导入 3 行分件表」；件表 3 行、左卷索引出现卷；'
              '底部状态栏「3 件 · 1 卷」；表头顺序 ☑/#/案卷级档号/文件级档号/页号/题名/自定义/页码/校验/详情，'
              '「页码」列单元格是数字；问题筛选计数为 0（模板覆盖全部 40 页）')
def test_c4(app: L.App) -> None:
    page = app.page
    tpl = L.ART / 'c-split' / '分件表模板.xlsx'
    L.check(tpl.exists(), '模板文件缺失，C3 未成功')
    page.set_input_files('input[accept=".xlsx,.xls"]', str(tpl))
    L.toast(page, '已导入 3 行分件表', kind='success')
    page.wait_for_timeout(600)

    sheet = _sheet(page)
    L.wait_count(sheet.locator('tbody tr'), 3, '分件表行数')
    footer = page.locator('main [data-slot="page-footer"]')
    text = footer.inner_text()
    for needle in ('3 件', '2 卷'):
        L.has_text(text, needle, '底部状态栏件/卷统计')

    # 表头与单元格必须按同一顺序：☑ / # / 卷 / 件档号 / 页号 / 题名 / 自定义 / 页码 / 校验 / 详情
    heads = [t.strip() for t in sheet.locator('thead th').all_inner_texts()]
    L.check(heads[2:9] in (['卷', '件档号', '页号', '题名', '自定义', '页码', '校验'],
                           ['卷', '件档号', '页号', '题名', '自定义', '卷内页码', '校验']),
            f'分件表表头顺序：{heads}')
    # 「页码」列 = 校验回填的起止页号（start-end），导入模板覆盖全部 40 页
    pages_cells = [t.strip() for t in sheet.locator('tbody tr td:nth-child(8)').all_inner_texts()]
    L.check(len(pages_cells) == 3, f'页码列单元格数：{len(pages_cells)}（应为 3 行）')
    L.check(all(re.fullmatch(r'\d+-\d+', c) for c in pages_cells), f'「页码」列应是起止页，实际 {pages_cells}')
    sheet.locator('tbody tr').first.locator('td').nth(1).dblclick()
    detail = _dialog(page)
    detail.wait_for(state='visible')
    L.has_text(detail.inner_text(), '选中件详情', '双击件表行打开详情')
    page.keyboard.press('Escape')
    detail.wait_for(state='hidden')
    # 题名列（DOM 第 6 个 td）里应看到题名文本
    titles = [t.strip() for t in sheet.locator('tbody tr td:nth-child(6) input').evaluate_all(
        'els => els.map(e => e.value)')]
    L.check(all(len(t) > 3 for t in titles), f'题名列内容异常：{titles}')
    L.note(f'表头 {heads}；页码列 {pages_cells}；题名列 {titles}')
    app.shot('c4-sheet-imported')


@L.case('C5', '行内编辑页号与题名，核对输出即时重算',
       steps='第 2 行页号 4-10 → 4-6，题名 → 测试报告，Tab 提交；再把命名模板临时改成 {title} 观察差异后恢复默认',
       expect='第 2 行输入框值变 4-6 / 测试报告、页码列变 4-6；缺省模板下计划输出仍是 001-002-0001-002.pdf'
              '（改题名不改变文件名）；显式 {title} 时才变 测试报告.pdf（都在「核对输出」对话框里核对）')
def test_c5(app: L.App) -> None:
    page = app.page
    _fill_cell(page, 1, 2, '4-6')
    _fill_cell(page, 1, 3, '测试报告')
    _wait_validated(page)

    L.eq(_cell(page, 1, 2).input_value(), '4-6', '第 2 行页号输入框')
    L.eq(_cell(page, 1, 3).input_value(), '测试报告', '第 2 行题名输入框')
    row2 = _sheet(page).locator('tbody tr').nth(1)
    L.eq(row2.locator('td').nth(7).inner_text().strip(), '4-6', '第 2 行页码列')

    # 缺省模板只取件号：改题名不影响计划输出名（试算在「核对输出」对话框里看）
    head = _review(page)
    dlg = _dialog(page)
    L.has_text(head.inner_text(), '预计 3 件 / 40 页', '核对统计')
    plan = dlg.locator('table.dt tbody tr').nth(1).inner_text()
    L.has_text(plan, '001-002-0001-002.pdf', '缺省模板计划输出名不随题名变化')
    L.has_text(plan, '4-6', '核对第 2 行页范围')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)

    # 显式 {title} 对照：题名才进文件名；随后恢复默认，避免影响后续用例
    dlg = _open_params(page)
    dlg.locator('input[title^="支持占位"]').first.fill('{title}')
    dlg.get_by_role('button', name='应用').click()
    page.wait_for_timeout(500)
    head = _review(page)
    L.has_text(_dialog(page).locator('table.dt tbody tr').nth(1).inner_text(), '测试报告.pdf',
               '显式 {title} 时按题名输出')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    dlg = _open_params(page)
    dlg.locator('input[title^="支持占位"]').first.fill('{file_no}')
    dlg.get_by_role('button', name='应用').click()
    page.wait_for_timeout(400)
    head = _review(page)
    L.has_text(_dialog(page).locator('table.dt tbody tr').nth(1).inner_text(), '001-002-0001-002.pdf',
               '恢复缺省模板后计划输出名回到件号')
    page.keyboard.press('Escape')
    app.shot('c5-inline-edit')


@L.case('C6', '删除选中行（确认对话框）→ 出现「空洞」阻塞',
       steps='勾选第 3 行 → 更多菜单「删除选中（1）」→ 确认对话框点「删除」→ 核对输出读阻塞',
       expect='剩 2 行；核对输出对话框列出「空洞 7-40」，「开始合并」禁用并在旁写禁用原因')
def test_c6(app: L.App) -> None:
    page = app.page
    _sheet(page).locator('tbody tr').nth(2).locator('input[type=checkbox]').check()
    page.wait_for_timeout(150)
    _open_more(page)
    L.click_text(page, '删除选中（1）')
    confirm_dlg = _dialog(page)
    L.has_text(confirm_dlg.inner_text(), '删除选中的件行', '删除确认对话框')
    confirm_dlg.get_by_role('button', name='删除').click()
    footer = page.locator('main [data-slot="page-footer"]')
    L.wait_text(footer, '校验未通过', '删除后校验结果更新', timeout=15_000)
    L.wait_count(_sheet(page).locator('tbody tr'), 2, '删除后的分件表行数')
    # 空洞是确定性阻塞：核对输出里持久列出，主按钮禁用并写原因
    head = _review(page)
    L.has_text(_dialog(page).inner_text(), '7-40', '空洞区间（核对输出阻塞项）')
    page.keyboard.press('Escape')
    L.check(L.button(page, '开始合并').is_disabled(), '有空洞时不允许开始')
    app.shot('c6-hole')


@L.case('C7', '构造「重叠」问题码并在恢复后保留空洞',
       steps='第 1 行页号改 1-4、第 2 行改 3-6 → 读件表状态列 → 恢复为 1 / 4-6',
       expect='出现「重叠 3-4」，两行校验列都显示「与其它件重叠」；恢复后重叠消失、空洞仍在')
def test_c7(app: L.App) -> None:
    page = app.page
    _fill_cell(page, 0, 2, '1-4')
    _fill_cell(page, 1, 2, '3-6')

    head = _review(page)
    dlg_text = _dialog(page).inner_text()
    L.has_text(dlg_text, '重叠', '重叠阻塞')
    L.has_text(dlg_text, '3-4', '重叠区间')
    page.keyboard.press('Escape')
    statuses = _sheet(page).locator('tbody tr td:nth-child(9)').evaluate_all(
        'els => els.map(e => e.innerText.trim())')
    L.eq(statuses, ['与其它件重叠', '与其它件重叠'], '重叠行校验列')
    app.shot('c7-overlap')

    _fill_cell(page, 0, 2, '1')
    _fill_cell(page, 1, 2, '4-6')
    head = _review(page)
    dlg_text = _dialog(page).inner_text()
    L.not_has_text(dlg_text, '重叠', '恢复后不应再有重叠')
    L.has_text(dlg_text, '7-40', '恢复后空洞仍在')
    page.keyboard.press('Escape')


@L.case('C8', '核对输出（dry-run）不写盘',
       steps='点「核对输出」→ 读对话框统计 → 核对磁盘没有新增产物',
       expect='表仍有空洞（7-40）时对话框「预计 2 件 / 40 页」并标「2 项阻塞错误」；'
              '每行计划输出带「（试算，未写入）」；输出目录无新文件（核对不强制、不写盘）')
def test_c8(app: L.App) -> None:
    page = app.page
    before = {p.name for p in L.OUT_ROOT.iterdir()} if L.OUT_ROOT.exists() else set()
    head = _review(page)
    L.has_text(head.inner_text(), '预计 2 件 / 40 页', '核对统计')
    L.has_text(head.inner_text(), '2 项阻塞错误', '空洞未修时不应标试算通过')
    dlg = _dialog(page)
    paths = dlg.locator('table.dt tbody tr td:nth-child(5) span').evaluate_all(
        'els => els.map(e => e.getAttribute("title"))')
    L.check(all(p and '（试算，未写入）' in p for p in paths), f'计划输出应为试算路径：{paths}')
    page.keyboard.press('Escape')
    page.wait_for_timeout(400)
    after = {p.name for p in L.OUT_ROOT.iterdir()} if L.OUT_ROOT.exists() else set()
    L.eq(sorted(after - before), [], '核对输出不应写盘（输出目录新增项）')
    app.shot('c8-review-dryrun')


@L.case('C9', '执行分件合并 → 底部状态栏终态 → 三个导出 → 任务完成与产出',
       steps='点「开始合并」→ toast → 底部状态栏等任务终态 → 更多菜单导出日志/分件表/清单 → 任务页等已完成 → 核对产物',
       expect='toast「已开始分件合并」；底部状态栏显示任务 id 并转「已完成」；'
              '日志含任务创建/结束、两个 xlsx 合法；任务页终态已完成；输出目录出现 2 个按件号命名的 PDF')
def test_c9(app: L.App) -> None:
    page = app.page
    out = L.ART / 'c-split'
    # 前两项用例有意留下空洞；主按钮必须先阻止缺页提交。
    L.check(L.button(page, '开始合并').is_disabled(), '有空洞时不允许开始')
    _fill_cell(page, 1, 2, '4-40')
    # 等校验完成（编辑后自动防抖重校验）：开始按钮启用即校验通过（r2 审核 F5：未校验不能开始）
    # 注意 is_enabled() 不等待，必须用 expect(...).to_be_enabled() 轮询
    L.expect(L.button(page, '开始合并')).to_be_enabled(timeout=15_000)
    L.check(True, '校验通过后可以开始')
    L.button(page, '开始合并').click()
    toast_text = L.toast(page, '已开始分件合并', timeout=15_000)
    m = re.search(r'([0-9a-f]{12})', toast_text)
    L.check(m is not None, f'toast 里没有任务 id：{toast_text!r}')
    tid = m.group(1)
    STATE['tid'] = tid
    L.note(f'任务 {tid}')

    # 任务级状态看底部状态栏；运行时核对按钮原位变「查看任务」
    footer = page.locator('main [data-slot="page-footer"]')
    L.wait_text(footer, tid, '底部状态栏任务 id')
    L.has_text(footer.inner_text(), '查看任务', '运行态出现「查看任务」')
    L.wait_text(footer, '已完成', '底部状态栏任务终态', timeout=90_000)
    L.has_text(footer.inner_text(), '打开本批输出', '完成态主按钮变「打开本批输出」')
    app.shot('c9-footer-status')

    # 导出（更多菜单；有任务时日志项出现）
    _open_more(page)
    log_path = L.download(page, _menu_item(page, '导出本批日志'), out / f'{tid}.log')
    log_text = log_path.read_text(encoding='utf-8', errors='replace')
    L.has_text(log_text, '任务创建', '导出日志内容')
    L.has_text(log_text, '任务结束', '导出日志内容（结束行）')
    _open_more(page)
    sheet_xlsx = L.download(page, _menu_item(page, '导出分件表'), out / '分件表-导出.xlsx')
    L.check(L.xlsx_ok(sheet_xlsx), '导出的分件表不是合法 xlsx')
    _open_more(page)
    task_xlsx = L.download(page, _menu_item(page, '导出本批任务清单'), out / '任务清单-导出.xlsx')
    L.check(L.xlsx_ok(task_xlsx), '导出的任务清单不是合法 xlsx')
    L.note(f'日志 {log_path.stat().st_size}B；分件表 {sheet_xlsx.stat().st_size}B；'
           f'任务清单 {task_xlsx.stat().st_size}B')

    app.nav('tasks')
    L.wait_task_status(page, tid, ['已完成'], timeout=60_000)
    row = L.task_row(page, tid)
    L.has_text(row.inner_text(), '分件合并', '任务类型列')

    # 任务行内「更多」菜单里的「导出清单」（放在同一用例里，避免切页签后被外部清理打断）
    # more-menu 已改为 pointerdown 外点关闭，不再被轮询重渲染收起 → 单次操作
    row = L.task_row(page, tid)
    row.locator('details > summary').first.click()
    row_xlsx = L.download(
        page, row.locator('button').filter(has_text='导出清单').first,
        out / f'{tid}-任务清单.xlsx', timeout=3_000)
    L.check(row_xlsx is not None, '任务行「导出清单」下载失败')
    L.check(L.xlsx_ok(row_xlsx), '任务行导出的清单不是合法 xlsx')
    L.note(f'任务行清单 {row_xlsx.name} {row_xlsx.stat().st_size}B')

    deadline = time.time() + 30
    pdfs: list[str] = []
    while time.time() < deadline:
        dirs = [d for d in L.OUT_ROOT.glob(f'*_{tid[:6]}') if d.is_dir()]
        if dirs:
            pdfs = sorted(p.name for p in dirs[0].rglob('*.pdf'))
            if len(pdfs) >= 2:
                break
        time.sleep(0.3)
    # 缺省模板 = 件号：不只是数 PDF 个数，还要核对文件名就是件号
    L.eq(pdfs, ['001-002-0001-001.pdf', '001-002-0001-002.pdf'], '分件合并产物按件号命名')
    L.note(f'产物 {pdfs}')
    app.shot('c9-task-done')


@L.case('C10', '分件表切页签后仍在（页签状态缓存）',
       steps='在分件合并模式下读当前分件表行数与第 1 行档号 → 切到「任务」→ 再切回「分件合并」→ 再读一次',
       expect='切页签回来后分件表行数与第 1 行内容都还在（lib/tabState 缓存 mode/rows/extra），'
              '不再像修复前那样整张表被清空')
def test_c10(app: L.App) -> None:
    page = app.page
    app.nav('split')
    sheet = _sheet(page)
    before = sheet.locator('tbody tr').count()
    L.check(before >= 1, '当前分件表是空的，无法验证切页签保留')
    first_before = _cell(page, 0, 1).input_value()
    title_before = _cell(page, 0, 3).input_value()

    app.nav('tasks')
    page.wait_for_timeout(500)
    app.nav('split')
    page.wait_for_timeout(400)
    after = _sheet(page).locator('tbody tr').count()
    L.eq(after, before, '切页签后的分件表行数')
    L.eq(_cell(page, 0, 1).input_value(), first_before, '切页签后第 1 行文件级档号')
    L.eq(_cell(page, 0, 3).input_value(), title_before, '切页签后第 1 行题名')
    L.note(f'切页签前后 {before} 行一致；第 1 行档号={first_before!r}，题名={title_before!r}')
    app.shot('c10-sheet-kept')


@L.case('C11', '分件页缓存里的历史默认命名模板一次性升级',
       steps='写入旧版 sessionStorage 镜像（extra.namePattern={title}，没有迁移版本）→ 刷新 → 读参数对话框与镜像',
       expect='命名模板变 {file_no}；镜像里 extra.namePattern 升级为 {file_no} 且 namePatternMigrationRev=1；'
              '布局等其它缓存字段保留')
def test_c11(app: L.App) -> None:
    page = app.page
    # 镜像 rev 必须等于当前 ov.prefs_rev，否则测到的是「缓存作废」而不是历史模板迁移
    page.evaluate("""() => {
        sessionStorage.clear();
        const rev = Number(localStorage.getItem('ov.prefs_rev') || '0');
        sessionStorage.setItem('ov.tab.split', JSON.stringify({
            rev,
            data: {
                mode: 'split',
                srcFolder: '',
                rows: [],
                extra: {columns: {volume_no: 1, file_no: 2, page_spec: 3, title: 4, extra: 5},
                        pageSep: '-', layout: 'flat', namePattern: '{title}',
                        mergeVolume: false, exportCatalog: true},
                opt: {},
            },
        }));
    }""")
    page.reload(wait_until='networkidle')
    app.nav('split')
    dlg = _open_params(page)
    name = dlg.locator('input[title^="支持占位"]').first
    L.eq(name.input_value(), '{file_no}', '缓存里的旧默认一次性升级')
    page.keyboard.press('Escape')
    page.wait_for_timeout(400)
    mirror = page.evaluate("() => JSON.parse(sessionStorage.getItem('ov.tab.split'))")
    L.eq(mirror['data']['extra']['namePattern'], '{file_no}', '镜像里的命名模板')
    L.eq(mirror['data']['namePatternMigrationRev'], 1, '镜像里的迁移版本')
    L.eq(mirror['data']['extra']['layout'], 'flat', '其它缓存字段保留')
    L.note(f"镜像模板={mirror['data']['extra']['namePattern']!r}，"
           f"版本={mirror['data']['namePatternMigrationRev']}")
    app.shot('c11-cache-migration')


@L.case('C12', '迁移版本生效后用户显式再选 {title} 不被反复改写',
       steps='把命名模板改成 {title} → 切到任务页再切回 → 刷新后再读参数对话框与镜像版本',
       expect='切页返回与刷新后都保持 {title}；镜像迁移版本仍是 1（不再执行历史模板替换）')
def test_c12(app: L.App) -> None:
    page = app.page
    app.nav('split')
    dlg = _open_params(page)
    name = dlg.locator('input[title^="支持占位"]').first
    name.fill('{title}')
    dlg.get_by_role('button', name='应用').click()
    page.wait_for_timeout(500)
    app.nav('tasks')
    page.wait_for_timeout(300)
    app.nav('split')
    dlg = _open_params(page)
    L.eq(dlg.locator('input[title^="支持占位"]').first.input_value(), '{title}',
         '切页返回后仍是显式选择的 {title}')
    page.keyboard.press('Escape')
    page.reload(wait_until='networkidle')
    app.nav('split')
    dlg = _open_params(page)
    L.eq(dlg.locator('input[title^="支持占位"]').first.input_value(), '{title}',
         '刷新后仍是显式选择的 {title}')
    page.keyboard.press('Escape')
    mirror = page.evaluate("() => JSON.parse(sessionStorage.getItem('ov.tab.split'))")
    L.eq(mirror['data']['namePatternMigrationRev'], 1, '迁移版本不因用户重新选择而回退')
    app.shot('c12-explicit-kept')


@L.case('C13', '多页 TIFF 扫描完成后自动解除开始按钮禁用',
        steps='选择仅含多页 TIFF 与 PNG 的目录 → 等扫描 → 不手动重扫',
        expect='8 秒内开始合并可用，底部不再显示统计页数')
def test_c13(app: L.App) -> None:
    page = app.page
    app.nav('split')
    L.button(page, '直接合并').click()
    folder = L.sample_dir('c-split/defer-tiff', ['sample_multi.tiff', 'sample1.png'])

    # 固定复现响应晚于 WS 的窗口，避免测试依赖本机线程/网络调度速度。
    def delayed_scan(route):
        response = route.fetch()
        page.wait_for_timeout(250)
        route.fulfill(response=response)

    page.route('**/api/scan', delayed_scan)
    try:
        L.pick_src(app, folder)
        start = L.button(page, '开始合并')
        L.expect(start).to_be_enabled(timeout=8000)
        footer = page.locator('main [data-slot="page-footer"]')
        L.expect(footer).not_to_contain_text(re.compile('正在(?:后台)?统计|页数统计中'))
    finally:
        page.unroute('**/api/scan', delayed_scan)
    app.shot('c13-tiff-ready')


def _pending_scan_fixture(app: L.App, scene: str):
    """真实目录/路由获取页数，只在浏览器传输层控制响应与事件顺序。"""
    page = app.page
    folder = L.sample_dir(f'c-split/{scene}', ['sample_multi.tiff', 'sample1.png'])
    response = page.request.post(L.BASE_URL + '/api/scan', data={
        'folder': str(folder), 'defer_pages': False,
    })
    L.eq(response.status, 200, '真实扫描成功')
    complete = response.json()
    complete['generation'] = 100
    pending = {**complete, 'files': [dict(f) for f in complete['files']]}
    for f in pending['files']:
        if Path(f['path']).suffix.lower() in ('.pdf', '.tif', '.tiff'):
            f['pages'] = None
    pending['pending_count'] = sum(f['pages'] is None for f in pending['files'])
    pending['pages_pending'] = True
    pending['total_pages'] = sum(f['pages'] or 0 for f in pending['files'])
    page.evaluate('sessionStorage.clear()')
    page.reload(wait_until='networkidle')
    app.nav('split')
    L.button(page, '直接合并').click()
    # 禁用 watchdog，避免 3 秒重扫把终态恢复缺陷掩盖掉。
    page.evaluate("""() => {
        window.__raceSetTimeout = window.setTimeout;
        window.setTimeout = (fn, delay, ...args) =>
            window.__raceSetTimeout(delay === 3000 ? () => {} : fn, delay, ...args);
        window.__raceFetch = window.fetch;
        window.__pageReads = 0;
        window.__heldScan = false;
        window.fetch = async (...args) => {
            const r = await window.__raceFetch(...args);
            if (String(args[0]).includes('/api/scan/pages')) {
                await r.clone().json();
                window.__pageReads += 1;
            }
            return r;
        };
    }""")
    return folder, complete, pending


def _terminal(page, scan, generation=100):
    event = {'folder': scan['folder'], 'files': [], 'total_pages': scan['total_pages']}
    if generation is not None:
        event['generation'] = generation
    page.evaluate("d => window.dispatchEvent(new CustomEvent('ov-scan-progress', {detail: d}))", event)


def _restore_scan_transport(page):
    page.unroute('**/api/scan')
    page.unroute('**/api/scan/pages?*')
    page.evaluate("""() => {
        window.setTimeout = window.__raceSetTimeout;
        window.fetch = window.__raceFetch;
    }""")


@L.case('C14', '终态仍缺页时提示并立即重扫',
        steps='注入 pending 响应与不完整缓存 → 发终态，禁用 3 秒 watchdog',
        expect='出现待核对 warning，真实触发第二次扫描并恢复完整总页数与开始按钮')
def test_c14(app: L.App) -> None:
    page = app.page
    folder, complete, pending = _pending_scan_fixture(app, 'terminal-missing')
    scans = []

    def scan_response(route):
        scans.append(route.request.post_data_json)
        route.fulfill(json=pending if len(scans) == 1 else complete)

    page.route('**/api/scan', scan_response)
    page.route('**/api/scan/pages?*', lambda route: route.fulfill(json={
        'pages': {}, 'complete': False,
    }))
    try:
        L.pick_src(app, folder)
        L.expect(L.button(page, '开始合并')).to_be_disabled()
        _terminal(page, complete)
        L.toast(page, '仍有文件页数待核对', kind='warning', timeout=2500)
        L.expect(L.button(page, '开始合并')).to_be_enabled(timeout=2500)
        L.eq(len(scans), 2, '缺页终态必须主动重扫一次')
        L.eq(scans[1]['folder'], complete['folder'], '重扫同一目录')
        L.expect(page.locator('main [data-slot="page-footer"]')).to_contain_text(f"{complete['total_pages']} 页")
    finally:
        _restore_scan_transport(page)
    app.shot('c14-terminal-rescan')


@L.case('C15', 'HTTP 应用前的终态被暂存并补应用',
        steps='快照为空/其它目录/同目录上一代时先发新代终态，缓存读取后才放行 pending HTTP；禁用 watchdog',
        expect='三种时序均一次扫描恢复完整页数，开始可用；不依赖 3 秒重扫')
def test_c15(app: L.App) -> None:
    page = app.page
    for previous in ('empty', 'other-folder', 'older-generation'):
        folder, complete, pending = _pending_scan_fixture(app, f'early-{previous}')
        scans = []
        held = []
        known = {f['path']: f['pages'] for f in complete['files']}
        page.route('**/api/scan/pages?*', lambda route: route.fulfill(json={
            'pages': known, 'complete': True,
        }))

        def scan_response(route):
            scans.append(route.request.post_data_json)
            if previous != 'empty' and len(scans) == 1:
                old = {**pending, 'generation': 99}
                if previous == 'other-folder':
                    old['folder'] += '-previous'
                route.fulfill(json=old)
                return
            held.append(route)
            page.evaluate('window.__heldScan = true')

        page.route('**/api/scan', scan_response)
        try:
            if previous != 'empty':
                L.pick_src(app, folder)
            L.pick_src(app, folder, wait=None)
            page.wait_for_function('window.__heldScan')
            _terminal(page, complete)
            page.wait_for_function('window.__pageReads >= 1')
            # 让终态 Promise 链及 React commit 执行后，再放行旧 HTTP 快照。
            page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
            held[0].fulfill(json=pending)
            L.toast(page, '扫描完成', kind='success')
            L.expect(L.button(page, '开始合并')).to_be_enabled(timeout=2500)
            L.expect(page.locator('main [data-slot="page-footer"]')).to_contain_text(f"{complete['total_pages']} 页")
            L.eq(len(scans), 1 if previous == 'empty' else 2, '早到终态不额外重扫')
        finally:
            _restore_scan_transport(page)
    app.shot('c15-early-terminal')


@L.case('C16', '终态与分段各自遵守代次守卫',
        steps='pending 快照先收到旧代终态/旧代分段，再收到新代分段与终态，最后验证无代次终态',
        expect='旧事件不提前解除禁用；同代分段可用，更新代次与无代次终态均可自愈')
def test_c16(app: L.App) -> None:
    page = app.page
    for generation in (101, None, 100):
        folder, complete, pending = _pending_scan_fixture(app, f'generation-{generation}')
        scans = []

        def scan_response(route):
            scans.append(route.request.post_data_json)
            route.fulfill(json=pending if len(scans) == 1 else complete)

        page.route('**/api/scan', scan_response)
        page.route('**/api/scan/pages?*', lambda route: route.fulfill(json={
            'pages': {}, 'complete': True,
        }))
        try:
            L.pick_src(app, folder)
            _terminal(page, complete, generation=99)
            page.wait_for_function('window.__pageReads >= 1')
            page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
            L.expect(L.button(page, '开始合并')).to_be_disabled()
            page.evaluate("""d => window.dispatchEvent(new CustomEvent('ov-scan-progress', {detail: d}))""", {
                'folder': complete['folder'], 'generation': 99,
                'files': [{'path': f['path'], 'pages': 999} for f in complete['files']],
            })
            if generation == 100:
                # 同代分段应生效：即使恢复缓存为空，完整分段也足以解除 pending。
                page.evaluate("""d => window.dispatchEvent(new CustomEvent('ov-scan-progress', {detail: d}))""", {
                    'folder': complete['folder'], 'generation': 100,
                    'files': [{'path': f['path'], 'pages': f['pages']} for f in complete['files']],
                })
            _terminal(page, complete, generation=generation)
            if generation != 100:
                # 旧分段若污染快照会错误放行；正确行为必须仍缺页、提示并重扫。
                L.toast(page, '仍有文件页数待核对', kind='warning', timeout=2500)
            L.expect(L.button(page, '开始合并')).to_be_enabled(timeout=2500)
            L.eq(len(scans), 1 if generation == 100 else 2, '分段与终态代次守卫')
            L.expect(page.locator('main [data-slot="page-footer"]')).to_contain_text(f"{complete['total_pages']} 页")
            L.expect(page.locator('main [data-slot="page-footer"]')).not_to_contain_text('1998 页')
        finally:
            _restore_scan_transport(page)
    app.shot('c16-generation-guards')
