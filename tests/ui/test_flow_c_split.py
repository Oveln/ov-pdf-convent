# -*- coding: utf-8 -*-
"""C 分件页：模式切换 → 目录上传 → 分件表模板 → 导入 → 行内编辑 → 空洞/重叠 → 预览 → 执行 → 导出。"""
from __future__ import annotations

import re
import time

import pwlib as L

STATE: dict[str, str] = {}


def _sheet(app: L.App):
    page = app.page
    L.eq(L.section(page, '分件表').count(), 1, '分件表分区数量')
    return L.section(page, '分件表')


def _cell(page, r: int, c: int):
    return page.locator(f'input[data-r="{r}"][data-c="{c}"]').first


def _fill_cell(page, r: int, c: int, value: str) -> None:
    cell = _cell(page, r, c)
    cell.click()
    cell.fill(value)
    page.keyboard.press('Tab')
    page.wait_for_timeout(900)   # 250ms 防抖 + 服务端校验往返


def _sheet_summary(page) -> str:
    return L.section(page, '分件表').inner_text()


@L.case('C1', '三个子模式入口与空态切换（直接合并 / 分件合并）',
       steps='分件页默认「直接合并」→ 点「分件合并」→ 点回「直接合并」，每次读合并清单空态与分件表分区；'
             '分件合并时读 5 个列号输入框的默认值',
       expect='直接合并：合并清单空态「选择原图像存储文件夹后自动扫描…」且无分件表分区；'
              '分件合并：出现分件表分区与「导入分件表/按页流自动分件/新增行」等按钮，空态变「导入分件表或点…」；'
              '列号默认按模板：案卷级档号=1、文件级档号=2、页号=3、题名=4、自定义=5')
def test_c1(app: L.App) -> None:
    page = app.page
    app.nav('split')
    L.has_text(page.inner_text('main'), '批量合并', '分件页标题')
    L.has_text(L.section_text(page, '合并清单'), '选择原图像存储文件夹后自动扫描', '直接合并空态')
    L.eq(L.section(page, '分件表').count(), 0, '直接合并模式下不应出现分件表分区')

    L.button(page, '分件合并').click()
    page.wait_for_timeout(250)
    sheet = _sheet(app)
    for needle in ('导入分件表', '导出分件表', '下载模板', '按页流自动分件', '新增行', '删除选中'):
        L.has_text(sheet.inner_text(), needle, '分件合并模式按钮')
    # 列号等设置收在可折叠的「合并选项」里（默认收起），读值前先展开
    L.open_section(page, '合并选项')
    L.has_text(L.section_text(page, '合并清单'), '导入分件表或点「按页流自动分件」', '分件合并空态')
    # 缺省命名模板 = 件号：输入框与收起摘要都显示 {file_no}
    name_box = page.locator('main input[title^="支持占位"]').first
    L.eq(name_box.input_value(), '{file_no}', '命名模板默认值')
    L.has_text(L.section_text(page, '合并选项'), '命名 {file_no}', '合并选项摘要里的默认命名')
    # 输入留空 / 只有空白：摘要仍显示默认命名（提交与预览共用同一兜底）
    for blank in ('', '   '):
        name_box.fill(blank)
        page.wait_for_timeout(250)
        L.has_text(L.section_text(page, '合并选项'), '命名 {file_no}', f'输入 {blank!r} 时摘要的默认命名')
    name_box.fill('{file_no}')
    page.wait_for_timeout(250)
    # 任务书里写的是「三子模式」，实现只有两个模式按钮；「批量合并」是页面标题而不是模式
    L.eq(page.get_by_role('main').get_by_role('group', name='合并模式', exact=True).get_by_role('button').count(), 2,
         '模式按钮数量（实现只有 直接合并 / 分件合并 两个）')
    L.note('任务书说「三子模式」，实际只有 直接合并 / 分件合并 两个；「批量合并」是页面标题')
    # 列号默认值 = 客户既有模板的固定列位（TEMPLATE_COLUMNS）；用锚定正则避免「页号」命中「终止页号分隔符」
    for label, want in (('案卷级档号', '1'), ('文件级档号', '2'), ('页号', '3'), ('题名', '4'), ('自定义', '5')):
        box = page.locator('main label').filter(has_text=re.compile(rf'^{label}$')).locator('input').first
        L.eq(box.input_value(), want, f'列号默认值：{label}')
    app.shot('c1-split-mode')

    L.button(page, '直接合并').click()
    page.wait_for_timeout(250)
    L.has_text(L.section_text(page, '合并清单'), '选择原图像存储文件夹后自动扫描', '切回直接合并空态')
    L.eq(L.section(page, '分件表').count(), 0, '切回直接合并后分件表分区消失')
    app.shot('c1-direct-mode')


@L.case('C2', '点「选择」挑样张目录（Electron 原生对话框路径）',
       steps='点「原图像存储文件夹」右侧的「选择」→ 桥 mock 返回 backend/data/samples/archive → 自动扫描',
       expect='toast「扫描完成：40 个文件 / 40 页 / …」；路径框显示所选绝对路径且可改；'
              '合并清单 1 组（组名=源文件夹名 archive、页号 1-40、状态待处理、archive.pdf）；「扫描」按钮可用（可强制重扫）')
def test_c2(app: L.App) -> None:
    page = app.page
    choose = page.locator('input[placeholder*="扫描件"] ~ button').nth(0)
    L.has_text(choose.inner_text(), '选择', '源目录选择按钮')
    L.pick_src(app, L.ARCHIVE, wait='扫描完成：40 个文件 / 40 页')
    page.wait_for_timeout(400)

    L.has_text(L.section(page, '合并清单').inner_text(), '分组 1 个', '合并清单分组数')
    rows = L.section_rows(page, '合并清单')
    L.wait_count(rows, 1, '合并清单行数')
    row = rows.first.inner_text()
    for needle in (L.ARCHIVE.name, '1-40', '待处理', L.ARCHIVE.name + '.pdf'):
        L.has_text(row, needle, '直接合并清单行')

    src = page.locator('input[placeholder*="扫描件"]').first
    L.eq(src.input_value(), str(L.ARCHIVE), '选择后的源路径框（绝对路径）')
    L.check(src.get_attribute('readonly') is None, '路径模式下源路径框应可编辑')
    scan_btn = page.locator('input[placeholder*="扫描件"] ~ button').nth(1)
    L.check(scan_btn.is_enabled(), '「扫描」应可点（可强制重扫刷新统计）')
    L.has_text(page.inner_text('main'), '40 个文件 · 40 页', '路径行统计')
    L.has_text(page.inner_text('main > div:last-child'), '共 40 个文件', '底部文件数')
    app.shot('c2-dir-pick')


@L.case('C3', '下载分件表模板（空白 xlsx）',
       steps='切到分件合并 → 点「下载模板」链接',
       expect='触发下载「分件表模板.xlsx」，文件是合法 xlsx（PK 头、>1KB）')
def test_c3(app: L.App) -> None:
    page = app.page
    L.button(page, '分件合并').click()
    page.wait_for_timeout(250)
    dest = L.ART / 'c-split' / '分件表模板.xlsx'
    L.download(page, page.locator('a[href="/api/sheet/template"]').first, dest)
    L.check(dest.exists() and dest.stat().st_size > 1024, f'模板文件异常：{dest}')
    L.check(L.xlsx_ok(dest), '模板不是合法 xlsx（缺少 PK 头）')
    L.note(f'模板 {dest.name} {dest.stat().st_size} 字节')
    app.shot('c3-template-downloaded')


@L.case('C4', '导入分件表并核对行数 / 汇总 / 校验 / 表头对齐',
       steps='用「导入分件表」上传刚下载的模板 → 读分件表行数、汇总条、合并清单、表头与「页数」列',
       expect='toast「已导入 3 行分件表」；表格 3 行；汇总「共 40 页 · 已覆盖 40 页 · 3 件 · 2 卷 … 校验通过 · 服务端校验」；'
              '合并清单变 3 组，档号取文件级档号；表头与单元格按 tbody 顺序对齐（题名 / 自定义 / 页数 / 状态），'
              '「页数」列单元格是数字而不是被挤成 48px 的「示例：」')
def test_c4(app: L.App) -> None:
    page = app.page
    tpl = L.ART / 'c-split' / '分件表模板.xlsx'
    L.check(tpl.exists(), '模板文件缺失，C3 未成功')
    page.set_input_files('input[accept=".xlsx,.xls"]', str(tpl))
    L.toast(page, '已导入 3 行分件表', kind='success')
    page.wait_for_timeout(600)

    sheet = _sheet(app)
    L.wait_count(sheet.locator('table.dt tbody tr'), 3, '分件表行数')
    text = _sheet_summary(page)
    for needle in ('共 40 页', '已覆盖 40 页', '3 件', '2 卷', '校验通过', '服务端校验'):
        L.has_text(text, needle, '分件表汇总')

    L.has_text(L.section(page, '合并清单').inner_text(), '分组 3 个', '合并清单分组数')
    first = L.section_rows(page, '合并清单').first.inner_text()
    L.has_text(first, '001-002-0001-001', '合并清单档号')
    L.has_text(first, '→ 001-002-0001-001.pdf', '缺省模板按文件级档号生成输出名')
    L.has_text(first, '1-3', '合并清单页区间')

    # 表头与单元格必须按同一顺序（修复 P1 错位）：表头以 tbody 顺序为准
    heads = [t.strip() for t in sheet.locator('thead th').all_inner_texts()]
    L.eq(heads[2:], ['案卷级档号', '文件级档号', '页号', '题名', '自定义', '页数', '状态'],
         '分件表表头顺序（☑ / # 之后的 7 个数据列）')
    # 7 个数据列里第 6 个（下标 5）是「页数」；DOM 上因为前面还有 ☑ 与 #，落在 th[7]
    L.eq(heads[7], '页数', '数据列第 6 个（DOM th[7]）的表头')
    pages_cells = [t.strip() for t in sheet.locator('tbody tr td:nth-child(8)').all_inner_texts()]
    L.check(len(pages_cells) == 3, f'页数列单元格数：{len(pages_cells)}（应为 3 行）')
    L.check(all(re.fullmatch(r'\d+', c) for c in pages_cells), f'「页数」列应是数字，实际 {pages_cells}')
    # 题名列（数据列第 4 个，DOM th[5]）里应看到题名文本，而不是被挤成 48px 的「示例：」
    titles = [t.strip() for t in sheet.locator('tbody tr td:nth-child(6) input').evaluate_all(
        'els => els.map(e => e.value)')]
    L.check(all(len(t) > 3 for t in titles), f'题名列内容异常：{titles}')
    L.note(f'表头 {heads}；页数列 {pages_cells}；题名列 {titles}')
    app.shot('c4-sheet-imported')


@L.case('C5', '行内编辑页号与题名，合并清单即时重算',
       steps='第 2 行页号 4-10 → 4-6，题名 → 测试报告，Tab 提交；再把命名模板临时改成 {title} 观察差异后恢复默认',
       expect='第 2 行输入框值变 4-6 / 测试报告、页数列变 3；缺省模板下输出名仍是 001-002-0001-002.pdf'
              '（改题名不改变文件名）；显式 {title} 时才变 测试报告.pdf；末行自动吃满卷内余页（覆盖仍为 40 页）')
def test_c5(app: L.App) -> None:
    page = app.page
    _fill_cell(page, 1, 2, '4-6')
    _fill_cell(page, 1, 3, '测试报告')
    page.wait_for_timeout(600)

    L.eq(_cell(page, 1, 2).input_value(), '4-6', '第 2 行页号输入框')
    L.eq(_cell(page, 1, 3).input_value(), '测试报告', '第 2 行题名输入框')
    row2 = _sheet(app).locator('table.dt tbody tr').nth(1)
    L.eq(row2.locator('td').nth(7).inner_text().strip(), '3', '第 2 行页数列')

    # 缺省模板只取件号：改题名不影响文件名
    group2 = L.section_rows(page, '合并清单').nth(1).inner_text()
    L.has_text(group2, '→ 001-002-0001-002.pdf', '缺省模板输出名不随题名变化')
    L.has_text(group2, '4-6', '合并清单第 2 行页区间')
    L.has_text(_sheet_summary(page), '已覆盖 40 页', '编辑后覆盖页数')

    # 显式 {title} 对照：题名才进文件名；随后恢复默认，避免影响后续用例
    name_box = page.locator('main input[title^="支持占位"]').first
    name_box.fill('{title}')
    page.wait_for_timeout(500)
    L.has_text(L.section_rows(page, '合并清单').nth(1).inner_text(), '→ 测试报告.pdf',
               '显式 {title} 时按题名输出')
    name_box.fill('{file_no}')
    page.wait_for_timeout(400)
    L.has_text(L.section_rows(page, '合并清单').nth(1).inner_text(), '→ 001-002-0001-002.pdf',
               '恢复缺省模板后输出名回到件号')
    app.shot('c5-inline-edit')


@L.case('C6', '删除选中行 → 出现「空洞」问题码',
       steps='勾选第 3 行 → 点「删除选中（1）」→ 读汇总与行状态',
       expect='剩 2 行、1 卷；汇总提示「空洞 7-40」与「存在待处理问题」；覆盖页数 6 页')
def test_c6(app: L.App) -> None:
    page = app.page
    sheet = _sheet(app)
    sheet.locator('table.dt tbody tr').nth(2).locator('input[type=checkbox]').check()
    page.wait_for_timeout(150)
    L.button(page, '删除选中（1）').click()
    page.wait_for_timeout(1200)

    L.wait_count(_sheet(app).locator('table.dt tbody tr'), 2, '删除后的分件表行数')
    text = _sheet_summary(page)
    for needle in ('空洞', '7-40', '已覆盖 6 页', '2 件', '1 卷', '存在待处理问题'):
        L.has_text(text, needle, '空洞汇总')
    app.shot('c6-hole')


@L.case('C7', '构造「重叠」问题码并在恢复后保留空洞',
       steps='第 1 行页号改 1-4、第 2 行改 3-6 → 读汇总与行状态 → 恢复为 1 / 4-6',
       expect='出现「重叠 3-4」，两行状态列都显示「与其它件重叠」；恢复后重叠消失、空洞 7-40 仍在')
def test_c7(app: L.App) -> None:
    page = app.page
    _fill_cell(page, 0, 2, '1-4')
    _fill_cell(page, 1, 2, '3-6')
    page.wait_for_timeout(700)

    text = _sheet_summary(page)
    L.has_text(text, '重叠', '重叠汇总')
    L.has_text(text, '3-4', '重叠区间')
    statuses = _sheet(app).locator('table.dt tbody tr td:last-child').evaluate_all(
        'els => els.map(e => e.innerText.trim())')
    L.eq(statuses, ['与其它件重叠', '与其它件重叠'], '重叠行状态列')
    app.shot('c7-overlap')

    _fill_cell(page, 0, 2, '1')
    _fill_cell(page, 1, 2, '4-6')
    page.wait_for_timeout(700)
    text = _sheet_summary(page)
    L.not_has_text(text, '重叠', '恢复后不应再有重叠')
    L.has_text(text, '空洞', '恢复后空洞仍在')


@L.case('C8', '预览（dry-run）不写盘',
       steps='点工具条「预览」→ 读 toast 与合并清单标记 → 核对磁盘没有新增产物',
       expect='toast「预览：2 组 / 40 页」；合并清单合计带「已预览」；输出目录无新文件')
def test_c8(app: L.App) -> None:
    page = app.page
    before = {p.name for p in L.OUT_ROOT.iterdir()} if L.OUT_ROOT.exists() else set()
    L.button(page, '预览').click()
    text = L.toast(page, '预览：', timeout=15_000)
    L.has_text(text, '2 组', '预览 toast 分组数')
    L.has_text(text, '40 页', '预览 toast 页数')
    page.wait_for_timeout(400)
    L.has_text(L.section(page, '合并清单').inner_text(), '已预览', '合并清单已预览标记')
    after = {p.name for p in L.OUT_ROOT.iterdir()} if L.OUT_ROOT.exists() else set()
    L.eq(sorted(after - before), [], '预览不应写盘（输出目录新增项）')
    L.note(f'toast：{text}')
    app.shot('c8-preview-dryrun')


@L.case('C9', '执行分件合并 → 底部状态栏终态 → 三个导出 → 任务完成与产出',
       steps='点「开始」→ toast → 底部状态栏等任务终态 → 导出日志/分件表/清单 → 任务页等已完成 → 核对产物',
       expect='toast「已开始分件合并」；底部状态栏显示任务 id 并转「已完成」（合并清单逐行回填状态）；'
              '日志含任务创建/结束、两个 xlsx 合法；任务页终态已完成；输出目录出现 2 个按件号命名的 PDF')
def test_c9(app: L.App) -> None:
    page = app.page
    out = L.ART / 'c-split'
    # 前两项用例有意留下空洞；主按钮必须先阻止缺页提交。
    L.check(L.button(page, '开始').is_disabled(), '有空洞时不允许开始')
    _fill_cell(page, 1, 2, '4-40')
    L.wait_text(_sheet(app), '校验通过', '补齐页号后通过校验')
    L.check(L.button(page, '开始').is_enabled(), '校验通过后可以开始')
    L.button(page, '开始').click()
    toast_text = L.toast(page, '已开始分件合并', timeout=15_000)
    m = re.search(r'([0-9a-f]{12})', toast_text)
    L.check(m is not None, f'toast 里没有任务 id：{toast_text!r}')
    tid = m.group(1)
    STATE['tid'] = tid
    L.note(f'任务 {tid}')

    # 「本次结果」面板已移除：任务级状态看底部状态栏，不要被逐件清单里的「已完成」骗到
    footer = page.locator('main [data-slot="page-footer"]')
    L.wait_text(footer, tid, '底部状态栏任务 id')
    L.wait_text(footer, '已完成', '底部状态栏任务终态', timeout=90_000)
    app.shot('c9-footer-status')

    # 导出（留在本页，避免切页签把面板状态清掉）
    page.get_by_role('main').locator('details > summary').filter(has_text='文件操作').click()
    log_path = L.download(page, L.button(page, '导出日志'), out / f'{tid}.log')
    log_text = log_path.read_text(encoding='utf-8', errors='replace')
    L.has_text(log_text, '任务创建', '导出日志内容')
    L.has_text(log_text, '任务结束', '导出日志内容（结束行）')
    sheet_xlsx = L.download(page, L.button(page, '导出分件表'), out / '分件表-导出.xlsx')
    L.check(L.xlsx_ok(sheet_xlsx), '导出的分件表不是合法 xlsx')
    page.get_by_role('main').locator('details > summary').filter(has_text='文件操作').click()
    task_xlsx = L.download(page, L.button(page, '导出清单'), out / '任务清单-导出.xlsx')
    L.check(L.xlsx_ok(task_xlsx), '导出的任务清单不是合法 xlsx')
    L.note(f'日志 {log_path.stat().st_size}B；分件表 {sheet_xlsx.stat().st_size}B；'
           f'任务清单 {task_xlsx.stat().st_size}B')

    app.nav('tasks')
    L.wait_task_status(page, tid, ['已完成'], timeout=60_000)
    row = L.task_row(page, tid)
    L.has_text(row.inner_text(), '分件合并', '任务类型列')

    # 任务行内的「导出清单」图标（放在同一用例里，避免切页签后被外部清理打断）
    btn = row.locator('button[title="导出清单（文件名 → 页数）"]').first
    L.check(btn.is_enabled(), '任务行「导出清单」应可用')
    row_xlsx = L.download(page, btn, out / f'{tid}-任务清单.xlsx')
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
       expect='切页签回来后分件表行数与第 1 行内容都还在（新行为：lib/tabState 缓存 mode/rows/extra），'
              '不再像修复前那样整张表被清空')
def test_c10(app: L.App) -> None:
    page = app.page
    app.nav('split')
    if L.section(page, '分件表').count() == 0:
        L.button(page, '分件合并').click()
        page.wait_for_timeout(250)
    sheet = _sheet(app)
    before = sheet.locator('table.dt tbody tr').count()
    L.check(before >= 1, '当前分件表是空的，无法验证切页签保留')
    first_before = _cell(page, 0, 1).input_value()
    title_before = _cell(page, 0, 3).input_value()

    app.nav('tasks')
    page.wait_for_timeout(500)
    app.nav('split')
    page.wait_for_timeout(400)
    after = _sheet(app).locator('table.dt tbody tr').count()
    L.eq(after, before, '切页签后的分件表行数')
    L.eq(_cell(page, 0, 1).input_value(), first_before, '切页签后第 1 行文件级档号')
    L.eq(_cell(page, 0, 3).input_value(), title_before, '切页签后第 1 行题名')
    L.note(f'切页签前后 {before} 行一致；第 1 行档号={first_before!r}，题名={title_before!r}')
    app.shot('c10-sheet-kept')


@L.case('C11', '分件页缓存里的历史默认命名模板一次性升级',
       steps='写入旧版 sessionStorage 镜像（extra.namePattern={title}，没有迁移版本）→ 刷新 → 读命名输入框与镜像',
       expect='命名输入框变 {file_no}；镜像里 extra.namePattern 升级为 {file_no} 且 namePatternMigrationRev=1；'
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
                sheetOpen: false,
            },
        }));
    }""")
    page.reload(wait_until='networkidle')
    app.nav('split')
    L.open_section(page, '合并选项')
    name = page.locator('main input[title^="支持占位"]').first
    L.eq(name.input_value(), '{file_no}', '缓存里的旧默认一次性升级')
    page.wait_for_timeout(400)
    mirror = page.evaluate("() => JSON.parse(sessionStorage.getItem('ov.tab.split'))")
    L.eq(mirror['data']['extra']['namePattern'], '{file_no}', '镜像里的命名模板')
    L.eq(mirror['data']['namePatternMigrationRev'], 1, '镜像里的迁移版本')
    L.eq(mirror['data']['extra']['layout'], 'flat', '其它缓存字段保留')
    L.note(f"镜像模板={mirror['data']['extra']['namePattern']!r}，"
           f"版本={mirror['data']['namePatternMigrationRev']}")
    app.shot('c11-cache-migration')


@L.case('C12', '迁移版本生效后用户显式再选 {title} 不被反复改写',
       steps='把命名模板改成 {title} → 切到任务页再切回 → 刷新后再读输入框与镜像版本',
       expect='切页返回与刷新后都保持 {title}；镜像迁移版本仍是 1（不再执行历史模板替换）')
def test_c12(app: L.App) -> None:
    page = app.page
    app.nav('split')
    L.open_section(page, '合并选项')
    name = page.locator('main input[title^="支持占位"]').first
    name.fill('{title}')
    page.wait_for_timeout(500)
    app.nav('tasks')
    page.wait_for_timeout(300)
    app.nav('split')
    L.open_section(page, '合并选项')
    L.eq(name.input_value(), '{title}', '切页返回后仍是显式选择的 {title}')
    page.reload(wait_until='networkidle')
    app.nav('split')
    L.open_section(page, '合并选项')
    L.eq(page.locator('main input[title^="支持占位"]').first.input_value(), '{title}',
         '刷新后仍是显式选择的 {title}')
    mirror = page.evaluate("() => JSON.parse(sessionStorage.getItem('ov.tab.split'))")
    L.eq(mirror['data']['namePatternMigrationRev'], 1, '迁移版本不因用户重新选择而回退')
    app.shot('c12-explicit-kept')
