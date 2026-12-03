# -*- coding: utf-8 -*-
"""J 合并与转换工作面（task #8 重设计后结构）：更多菜单、路径栏和模式联动。

断言按新信息架构更新（设计 docs/设计/子界面重设计.md §2.2/§3.6/§4）：
- 「文件操作」details 和工具条上的「预览」「停止」按钮已删除：导出全部收进行内
  「更多」菜单（MoreMenu，details/summary 原生实现），预览并入「核对输出」对话框，
  停止改为主操作区按钮 + 确认对话框。
- 转换页方向从下拉改为固定六方向单选组（radiogroup）；输出格式 / 压缩 ZIP 等
  参数收进「转换参数」对话框（通过 更多 → 转换参数… 打开）。
- 分件页默认就是分件合并模式（不再默认直接合并）。
"""
from __future__ import annotations

import re

from playwright.sync_api import Page, expect

import pwlib as L


def _open(app: L.App, key: str) -> Page:
    assert app.page is not None
    app.page.goto(f'{L.BASE_URL}/?nav={key}', wait_until='networkidle')
    return app.page


def _main(page: Page):
    return page.get_by_role('main')


def _more(page: Page):
    """「更多」菜单（details/summary）。"""
    return _main(page).locator('details > summary').filter(has_text=re.compile(r'^更多$'))


def _menu_item(page: Page, label: str):
    return _main(page).locator('details[open] button', has_text=label).first


@L.case('J1', '用键盘打开「更多」菜单并导出清单',
        steps='核对旧「文件操作/预览/停止」结构已删除；在合并和转换页用键盘展开「更多」，'
              '扫描样张后核对导出项的禁用态并用键盘下载清单',
        expect='预览/停止不再是工具条按钮，导出默认收在「更多」里；扫描前清单导出禁用、'
               '任务类导出（本批日志/任务清单）在无任务时禁用；扫描后可用键盘下载有效 XLSX')
def test_j1(app: L.App) -> None:
    for key, export_label, task_only in (
        ('split', '导出扫描清单', ('导出本批任务清单', '导出本批日志')),
        ('convert', '导出文件清单…', ('导出本批日志…',)),
    ):
        page = _open(app, key)
        main = _main(page)
        # 旧结构已删除：不再有「文件操作」details 与「预览」「停止」工具条按钮
        L.eq(main.locator('details > summary').filter(has_text='文件操作').count(), 0,
             f'{key} 不应再有「文件操作」折叠入口')
        for gone in ('预览', '停止'):
            L.eq(main.get_by_role('button', name=gone, exact=True).count(), 0,
                 f'{key} 工具条不应再有「{gone}」按钮')
        # 更多菜单存在且默认收起（导出不可见）
        L.eq(_more(page).count(), 1, f'{key} 应有唯一的「更多」菜单入口')
        L.eq(_menu_item(page, export_label).count(), 0, f'{key} 导出项默认应收在「更多」里')

        source = main.get_by_role('textbox', name='来源目录', exact=True)
        source.fill(str(L.SAMPLES))
        source.press('Enter')
        # 分件页挂载时会自动扫描缓存目录（此时可能已吞掉 toast），先等扫描落定
        expect(main.locator('[data-slot="page-footer"]')).to_contain_text(
            re.compile(r'\d+ 个文件'), timeout=15000)
        if key == 'split':
            # 分件页「更多 → 重新扫描来源」强制重扫，拿一次可见的「扫描完成」toast；
            # 转换页重扫是静默成功（只刷新清单，不发 toast），直接等落定即可
            _more(page).focus()
            page.keyboard.press('Enter')
            rescan = _menu_item(page, '重新扫描来源')
            expect(rescan).to_be_visible()
            rescan.focus()
            page.keyboard.press('Enter')
            L.toast(page, '扫描完成', kind='success')

        # 键盘展开菜单
        _more(page).focus()
        page.keyboard.press('Enter')
        expect(_menu_item(page, export_label)).to_be_visible()
        for label in task_only:
            if key == 'convert':
                # 转换页无任务时日志项整体不出现（不是禁用）
                L.eq(_menu_item(page, label).count(), 0, f'{key} 无任务时「{label}」不出现')
            else:
                expect(_menu_item(page, label)).to_be_disabled()
        action = _menu_item(page, export_label)
        expect(action).to_be_enabled()
        app.shot(f'j1-{key}-more-menu')

        action.focus()
        with page.expect_download() as download:
            page.keyboard.press('Enter')
        dest = L.ART / app.scene / f'j1-{key}-scan.xlsx'
        download.value.save_as(str(dest))
        L.check(L.xlsx_ok(dest), f'{key} 应真正下载有效的 XLSX 清单')
        # 菜单已收起
        page.keyboard.press('Escape')
        expect(_menu_item(page, export_label)).to_have_count(0)


@L.case('J2', '窄窗口内源路径和输出路径同行控件完整',
        steps='对比 1440 与 1024 宽度，检查两行路径框和操作按钮，再用键盘进入选源按钮',
        expect='两个路径框独立成行，各自随窗口缩小，标签可访问且两个选择按钮完整可用')
def test_j2(app: L.App) -> None:
    try:
        for key in ('split', 'convert'):
            app.resize(1440, 900)
            page = _open(app, key)
            main = _main(page)
            source = main.get_by_placeholder(re.compile('扫描件'))
            output = main.get_by_placeholder(re.compile('OV-PDF输出'))
            wide = [source.bounding_box(), output.bounding_box()]
            app.resize(1024, 768)
            narrow = [source.bounding_box(), output.bounding_box()]
            L.check(all(box is not None for box in wide + narrow), f'{key} 的路径框应完整可见')
            L.check(all(w['width'] - n['width'] > 100 for w, n in zip(wide, narrow)),
                    f'{key} 的路径框应随工作区缩小：宽窗 {wide}，窄窗 {narrow}')
            src_box, out_box = narrow
            L.check(src_box['y'] + src_box['height'] <= out_box['y'], f'{key} 的源与输出应各占一行：{narrow}')
            L.check(abs(src_box['x'] - out_box['x']) <= 1 and abs(src_box['width'] - out_box['width']) <= 1,
                    f'{key} 的两行路径输入框应对齐：{narrow}')
            # r2 审核 M1a：源按钮「选择目录」、输出按钮「更改输出」；键盘 Tab 从源输入进入源按钮
            btn_names = {'来源目录': '选择目录', '输出根目录': '更改输出'}
            for label in ('来源目录', '输出根目录'):
                field = main.get_by_role('textbox', name=label, exact=True)
                choose = main.get_by_role('button', name=btn_names[label], exact=True)
                expect(field).to_be_visible()
                expect(choose).to_be_enabled()
                field_box, choose_box = field.bounding_box(), choose.bounding_box()
                L.check(field_box is not None and field_box['width'] >= 260 and choose_box is not None,
                        f'{key} 的 {label} 有足够的编辑与选择空间')
                L.check(0 <= field_box['x'] < choose_box['x'] and choose_box['x'] + choose_box['width'] <= 1024
                        and abs(field_box['y'] - choose_box['y']) <= 2,
                        f'{key} 的 {label} 与选择按钮应在窗口内同一行：{field_box}，{choose_box}')
                field.focus()
                page.keyboard.press('Tab')
                expect(choose).to_be_focused()
            L.eq(page.evaluate('document.documentElement.scrollWidth'), 1024, f'{key} 整页宽度')
            app.shot(f'j2-{key}-1024-paths')
    finally:
        app.resize(1440, 900)


@L.case('J3', '合并模式可切换并记住选择（默认分件合并）',
        steps='读取默认模式 → 用键盘切到直接合并，刷新，再切回分件合并',
        expect='默认模式是分件合并（aria-pressed），分件表编辑入口随模式显示，刷新后保留选择')
def test_j3(app: L.App) -> None:
    page = _open(app, 'split')
    main = _main(page)
    modes = main.get_by_role('group', name='合并模式', exact=True)
    L.eq(modes.count(), 1, '模式选择有可访问的分组标签')
    direct = modes.get_by_role('button', name='直接合并', exact=True)
    split = modes.get_by_role('button', name='分件合并', exact=True)
    import_sheet = main.get_by_role('button', name='导入/替换分件表', exact=True)
    # 设计 §12 拍板：默认分件模式
    expect(split).to_have_attribute('aria-pressed', 'true')
    expect(direct).to_have_attribute('aria-pressed', 'false')
    expect(import_sheet).to_be_visible()
    direct.press('Enter')
    expect(direct).to_have_attribute('aria-pressed', 'true')
    expect(split).to_have_attribute('aria-pressed', 'false')
    expect(import_sheet).to_be_hidden()
    page.reload(wait_until='networkidle')
    modes = _main(page).get_by_role('group', name='合并模式', exact=True)
    direct = modes.get_by_role('button', name='直接合并', exact=True)
    expect(direct).to_have_attribute('aria-pressed', 'true')
    split = modes.get_by_role('button', name='分件合并', exact=True)
    split.press('Space')
    expect(split).to_have_attribute('aria-pressed', 'true')
    expect(_main(page).get_by_role('button', name='导入/替换分件表', exact=True)).to_be_visible()


@L.case('J4', '转换方向（六方向单选组）与转换参数对话框联动',
        steps='核对转换方向是 radiogroup；从图像转 PDF 切到 PDF 转 PNG 后在参数对话框里核对选项，再切回并选择普通 PDF',
        expect='方向是固定六方向的单选组；切到逐页出图后参数对话框里没有「输出格式」而有「压缩成 ZIP」，'
               '切回图像转 PDF 恢复；选择普通 PDF 并应用后刷新仍保留')
def test_j4(app: L.App) -> None:
    page = _open(app, 'convert')
    main = _main(page)
    direction = main.get_by_role('radiogroup', name='转换方向', exact=True)
    L.eq(direction.count(), 1, '转换方向应是可访问的单选组（不再是下拉）')
    L.eq(direction.get_by_role('radio').count(), 6, '转换方向应有固定六个选项')
    image2pdf = direction.get_by_role('radio', name='图像 → PDF', exact=True)
    L.check(image2pdf.is_checked(), '默认方向应是图像 → PDF')

    # radio input 是 sr-only（视觉隐藏），点击它的 label 才能切换
    direction.locator('label').filter(has_text='PDF → PNG').click()
    _more(page).click()
    _menu_item(page, '转换参数…').click()
    dialog = page.locator('[role="dialog"]')
    expect(dialog).to_be_visible()
    L.eq(dialog.get_by_role('combobox', name='输出格式', exact=True).count(), 0,
         'PDF → PNG 不应显示「输出格式」')
    expect(dialog.get_by_role('checkbox', name='压缩成 ZIP', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)

    direction.locator('label').filter(has_text='图像 → PDF').click()
    _more(page).click()
    _menu_item(page, '转换参数…').click()
    expect(dialog).to_be_visible()
    fmt = dialog.get_by_role('combobox', name='输出格式', exact=True)
    expect(fmt).to_be_visible()
    expect(dialog.get_by_role('checkbox', name='压缩成 ZIP', exact=True)).to_have_count(0)
    L.pick_select(page, fmt, '普通PDF（仅图像）')
    dialog.get_by_role('button', name='应用').click()
    expect(dialog).to_have_count(0)

    page.reload(wait_until='networkidle')
    _more(page).click()
    _menu_item(page, '转换参数…').click()
    expect(page.locator('[role="dialog"]').get_by_role('combobox', name='输出格式', exact=True)).to_contain_text('普通PDF（仅图像）')
