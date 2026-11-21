# -*- coding: utf-8 -*-
"""J 合并与转换工作面：文件操作、路径栏和模式联动。"""
from __future__ import annotations

import re

from playwright.sync_api import Page, expect

import pwlib as L


def _open(app: L.App, key: str) -> Page:
    assert app.page is not None
    app.page.goto(f'{L.BASE_URL}/?nav={key}', wait_until='networkidle')
    return app.page


@L.case('J1', '用键盘打开文件操作并导出清单',
        steps='在合并和转换页展开文件操作，核对禁用态，扫描样张后用键盘下载清单',
        expect='主操作始终可见，导出默认隐藏，扫描后可从菜单下载 XLSX')
def test_j1(app: L.App) -> None:
    for key, start, labels in (
        ('split', '开始', ('导出清单', '导出元数据', '导出日志')),
        ('convert', '开始转换', ('导出清单', '导出日志')),
    ):
        page = _open(app, key)
        main = page.get_by_role('main')
        for action in ('预览', start, '停止'):
            expect(main.get_by_role('button', name=action, exact=True)).to_be_visible()
        export = main.get_by_role('button', name='导出清单', exact=True)
        L.check(not export.is_visible(), f'{key} 的导出清单默认应收在文件操作里')
        disclosure = main.locator('details > summary').filter(has_text=re.compile(r'^文件操作$'))
        disclosure.press('Enter')
        for label in labels:
            action = main.get_by_role('button', name=label, exact=True)
            expect(action).to_be_visible()
            expect(action).to_be_disabled()
        disclosure.press('Escape')
        expect(disclosure).to_be_focused()
        expect(export).to_be_hidden()

        source = main.get_by_role('textbox', name='原图像存储文件夹', exact=True)
        source.fill(str(L.SAMPLES))
        source.press('Enter')
        L.toast(page, '扫描完成', kind='success')
        disclosure.press('Space')
        expect(export).to_be_enabled()
        expect(main.get_by_role('button', name='导出日志', exact=True)).to_be_disabled()
        page.keyboard.press('Tab')
        expect(export).to_be_focused()
        app.shot(f'j1-{key}-file-actions')
        with page.expect_download() as download:
            page.keyboard.press('Enter')
        dest = L.ART / app.scene / f'j1-{key}-scan.xlsx'
        download.value.save_as(str(dest))
        L.check(L.xlsx_ok(dest), f'{key} 应真正下载有效的 XLSX 清单')
        expect(export).to_be_hidden()
        expect(disclosure).to_be_focused()


@L.case('J2', '窄窗口内源路径和输出路径同行控件完整',
        steps='对比 1440 与 1024 宽度，检查两行路径框和操作按钮，再用键盘进入选源按钮',
        expect='两个路径框独立成行，各自随窗口缩小，标签可访问且两个选择按钮完整可用')
def test_j2(app: L.App) -> None:
    try:
        for key in ('split', 'convert'):
            app.resize(1440, 900)
            page = _open(app, key)
            main = page.get_by_role('main')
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
            for label in ('原图像存储文件夹', '输出根目录'):
                field = main.get_by_role('textbox', name=label, exact=True)
                choose = main.get_by_role('button', name=f'选择{label}', exact=True)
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


@L.case('J3', '合并模式可切换并记住选择',
        steps='用键盘从直接合并切到分件合并，刷新，再切回直接合并',
        expect='当前模式可读取，分件表编辑入口随模式显示，刷新后保留选择')
def test_j3(app: L.App) -> None:
    page = _open(app, 'split')
    main = page.get_by_role('main')
    modes = main.get_by_role('group', name='合并模式', exact=True)
    L.eq(modes.count(), 1, '模式选择有可访问的分组标签')
    direct = modes.get_by_role('button', name='直接合并', exact=True)
    split = modes.get_by_role('button', name='分件合并', exact=True)
    import_sheet = main.get_by_role('button', name='导入分件表', exact=True)
    expect(direct).to_have_attribute('aria-pressed', 'true')
    expect(import_sheet).to_be_hidden()
    split.press('Space')
    expect(split).to_have_attribute('aria-pressed', 'true')
    expect(direct).to_have_attribute('aria-pressed', 'false')
    expect(import_sheet).to_be_visible()
    page.reload(wait_until='networkidle')
    expect(split).to_have_attribute('aria-pressed', 'true')
    expect(import_sheet).to_be_visible()
    direct.press('Enter')
    expect(direct).to_have_attribute('aria-pressed', 'true')
    expect(import_sheet).to_be_hidden()


@L.case('J4', '转换方向与输出格式联动',
        steps='展开转换选项，从图像转 PDF 切到 PDF 转 PNG 后切回，选择普通 PDF',
        expect='方向和格式可以按标签找到，选择逐页出图后只显示适用的选项')
def test_j4(app: L.App) -> None:
    page = _open(app, 'convert')
    main = page.get_by_role('main')
    direction = main.get_by_role('combobox', name='转换方向', exact=True)
    L.eq(direction.count(), 1, '转换方向有可访问标签')
    L.pick_select(page, direction, '图像 → PDF')
    L.open_section(page, '转换选项')
    fmt = main.get_by_role('combobox', name='输出格式', exact=True)
    zip_option = main.get_by_role('checkbox', name='压缩成 ZIP', exact=True)
    expect(fmt).to_be_visible()
    L.pick_select(page, direction, 'PDF → PNG')
    expect(fmt).to_be_hidden()
    expect(zip_option).to_be_visible()
    L.pick_select(page, direction, '图像 → PDF')
    expect(fmt).to_be_visible()
    expect(zip_option).to_be_hidden()
    L.pick_select(page, fmt, '普通PDF（仅图像）')
    page.reload(wait_until='networkidle')
    expect(fmt).to_contain_text('普通PDF（仅图像）')
