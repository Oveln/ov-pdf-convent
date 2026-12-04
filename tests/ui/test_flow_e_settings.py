# -*- coding: utf-8 -*-
"""E 设置页：默认参数持久化、非法值、恢复默认；输出目录（实际入口在转换页路径行）。

输出目录仍在合并 / 转换页的路径行里选择并即时保存；设置页只留一条简短提示。
"""
from __future__ import annotations

import re

from playwright.sync_api import expect

import pwlib as L

E2E_OUT = L.OUT_ROOT / 'e2e-out'


def _row(page, label: str):
    return page.locator(f'main [data-setting-label="{label}"]')


def _input(page, label: str):
    return _row(page, label).locator('input').first


def _checker(page, label: str):
    return _row(page, label).locator('input[type=checkbox]').first


def _out_input(page):
    return page.locator('main input[placeholder*="输出"]').first


def _open_daily(page):
    """三组默认收起：展开「日常默认值」组后再读写里面的输入框。"""
    daily = page.locator('details[data-testid=daily-defaults]')
    if not daily.evaluate('(el) => el.open'):
        daily.locator('summary').click()
    return daily


def _statusbar_path(page) -> str:
    txt = page.get_by_test_id('app-statusbar').inner_text()
    m = re.search(r'输出：(.*)', txt)
    return (m.group(1) if m else '').strip()


@L.case('E1', '设置页内容与「输出目录」的落点说明',
       steps='进设置页，核对三组（日常默认值 / 引擎与设备 / 性能与诊断）的展开状态与摘要',
       expect='三组默认收起（审核 r2-a-2）；展开日常默认值可见 DPI / JPEG 质量 / 暗色主题；'
              '引擎与设备、性能与诊断摘要外显'
              '（引擎名、并行线程数「读取中…」→数值）；设置页无输出目录输入框、无命名模板项')
def test_e1(app: L.App) -> None:
    page = app.page
    app.nav('settings')
    daily = page.locator('details[data-testid=daily-defaults]')
    L.eq(daily.count(), 1, '日常默认值区数量')
    L.check(not daily.evaluate('(el) => el.open'), '日常默认值应默认收起（三组一致）')
    daily.locator('summary').click()
    main = page.inner_text('main')
    for label in ('默认 DPI', '默认 JPEG 质量', '暗色主题'):
        L.has_text(main, label, '设置行')
    L.has_text(main, '三组可展开', '工具条摘要说明三组结构')
    L.eq(page.locator('main input[placeholder*="输出"]').count(), 0, '设置页的输出目录输入框数量')
    L.eq(page.locator('main input[type=checkbox]').count(), 1, '仅保留主题复选框')
    L.eq(page.get_by_role('textbox', name='默认命名模板').count(), 0, '命名只在作业页设置')
    advanced = page.locator('details[data-testid=advanced-settings]')
    L.eq(advanced.count(), 1, '性能与诊断区数量')
    L.check(not advanced.evaluate('(el) => el.open'), '性能与诊断应默认收起')
    L.check(advanced.locator('summary svg').first.is_visible(), '性能与诊断摘要应有展开指示')
    manager = page.locator('details[data-testid=engine-settings]')
    L.eq(manager.count(), 1, '引擎与设备区数量')
    L.check(not manager.evaluate('(el) => el.open'), '引擎与设备应默认收起')
    L.check(manager.locator('summary svg').first.is_visible(), '引擎与设备摘要应有展开指示')
    workers = advanced.locator('input[type=number]')
    L.check(not workers.is_visible(), '并行线程数应默认隐藏在性能与诊断组中')
    expect(workers).to_be_enabled()
    # 摘要外显线程数：先「读取中…」，读库成功后是数字
    expect(advanced.locator('summary')).not_to_contain_text('读取中', timeout=10_000)
    saved_workers = workers.input_value()
    expect(advanced.locator('summary')).to_contain_text('并行线程数 ' + saved_workers)
    advanced.locator('summary').click()
    L.eq(workers.input_value(), str(L.api_json('/api/config')['workers']), '展开后显示已保存的线程数')
    L.has_text(page.inner_text('main'), '输出目录在合并 / 转换页的路径行中设置', '输出目录简短提示')
    app.shot('e1-settings')


@L.case('E2', '默认参数写入 localStorage 并在刷新后保留',
       steps='改 DPI=200、质量=70 → F5 刷新 → 回设置页读值',
       expect='刷新后两项仍是新值；localStorage 里 ov.dpi=200 / ov.jpeg_quality=70；设置页仍无命名模板项')
def test_e2(app: L.App) -> None:
    page = app.page
    app.nav('settings')
    _open_daily(page)
    dpi = _input(page, '默认 DPI')
    dpi.fill('200')
    dpi.press('Tab')
    q = _input(page, '默认 JPEG 质量')
    q.fill('70')
    q.press('Tab')
    page.wait_for_timeout(200)

    page.reload(wait_until='networkidle')
    app.nav('settings')
    _open_daily(page)
    L.eq(_input(page, '默认 DPI').input_value(), '200', '刷新后 DPI')
    L.eq(_input(page, '默认 JPEG 质量').input_value(), '70', '刷新后质量')
    ls = page.evaluate('() => ({dpi: localStorage.getItem("ov.dpi"), q: localStorage.getItem("ov.jpeg_quality"),'
                       ' })')
    L.eq(ls, {'dpi': '200', 'q': '70'}, 'localStorage 键值')
    app.shot('e2-persisted')


@L.case('E3', '非法 DPI（-5）不落库',
       steps='DPI 输入 -5 → 失焦 → 刷新页面',
       expect='负数不写入；localStorage 仍是上一个合法值 200，刷新后输入框回到 200')
def test_e3(app: L.App) -> None:
    page = app.page
    app.nav('settings')
    _open_daily(page)
    dpi = _input(page, '默认 DPI')
    dpi.fill('-5')
    dpi.press('Tab')
    page.wait_for_timeout(300)
    L.eq(page.evaluate('() => localStorage.getItem("ov.dpi")'), '200', '输入 -5 后的 localStorage')
    page.reload(wait_until='networkidle')
    app.nav('settings')
    _open_daily(page)
    L.eq(_input(page, '默认 DPI').input_value(), '200', '刷新后的 DPI 值')
    L.note('负数被忽略且不写库（符合预期），但输入框失焦后仍显示 -5，直到刷新才纠正')
    app.shot('e3-invalid-dpi')


@L.case('E5', '作业组织选项只在合并页设置（旧全局模板只做一次性迁移）',
        steps='写入旧全局默认 {file_no}_{title} 与旧布局/每卷合并键 → 刷新 → 分件页读默认与 localStorage；'
              '再改成 {volume_no}-{file_no} 切页返回；最后写非默认全局值刷新',
        expect='新作业默认 {file_no}；ov.name_pattern 一次性升级为 {file_no} 且写入迁移版本；'
               '旧布局/每卷合并键原样保留且不影响作业；自定义值切页返回仍保留；其它全局值原样保留')
def test_e5(app: L.App) -> None:
    page = app.page
    page.evaluate("""() => {
        localStorage.setItem('ov.name_pattern', '{file_no}_{title}');
        localStorage.setItem('ov.layout', 'flat');
        localStorage.setItem('ov.merge_volume', '1');
        localStorage.removeItem('ov.name_pattern_migration_rev');
        sessionStorage.clear();
    }""")
    page.reload(wait_until='networkidle')

    def _params(page):
        L.button(page, '参数').click()
        dlg = page.locator('[role="dialog"]')
        dlg.wait_for(state='visible')
        return dlg

    app.nav('split')
    L.button(page, '分件合并').click()
    dlg = _params(page)
    name = dlg.locator('input[title^="支持占位"]').first
    expect(name).to_have_value('{file_no}')
    merged = dlg.locator('label', has_text='每卷合并').locator('input[type=checkbox]').first
    expect(merged).not_to_be_checked()
    page.keyboard.press('Escape')
    expect(dlg).to_have_count(0)
    page.wait_for_timeout(400)
    ls = page.evaluate("""() => ({
        pattern: localStorage.getItem('ov.name_pattern'),
        rev: localStorage.getItem('ov.name_pattern_migration_rev'),
        layout: localStorage.getItem('ov.layout'),
        merge: localStorage.getItem('ov.merge_volume'),
    })""")
    L.eq(ls['pattern'], '{file_no}', '旧全局默认一次性升级')
    L.eq(ls['rev'], '1', '全局迁移版本')
    L.eq(ls['layout'], 'flat', '已退役的旧布局键原样保留')
    L.eq(ls['merge'], '1', '已退役的旧每卷合并键原样保留')

    # 自定义模板（不同于新默认）仍可调整并保留（参数对话框草稿制：填后需「应用」才落状态）
    dlg = _params(page)
    dlg.locator('input[title^="支持占位"]').first.fill('{volume_no}-{file_no}')
    dlg.locator('label', has_text='每卷合并').locator('input[type=checkbox]').first.check()
    dlg.get_by_role('button', name='应用').click()
    expect(dlg).to_have_count(0)
    app.nav('settings')
    app.nav('split')
    dlg = _params(page)
    expect(dlg.locator('input[title^="支持占位"]').first).to_have_value('{volume_no}-{file_no}')
    expect(dlg.locator('label', has_text='每卷合并').locator('input[type=checkbox]').first).to_be_checked()
    page.keyboard.press('Escape')
    expect(dlg).to_have_count(0)

    # 迁移版本已存在：刷新后把全局值换成非历史默认的字符串应原样保留、不 trim、不改写
    page.evaluate("""() => {
        localStorage.setItem('ov.name_pattern', ' 前缀_{title} ');
        localStorage.removeItem('ov.name_pattern_migration_rev');
    }""")
    page.reload(wait_until='networkidle')
    page.wait_for_timeout(400)
    L.eq(page.evaluate("() => localStorage.getItem('ov.name_pattern')"),
         ' 前缀_{title} ', '其它全局值原样保留（不 trim）')
    L.eq(page.evaluate("() => localStorage.getItem('ov.name_pattern_migration_rev')"),
         '1', '迁移完成标记')
    app.shot('e5-job-options')


@L.case('E4', '恢复输出默认值（范围只 DPI / JPEG 质量，确认对话框）',
       steps='点「恢复输出默认值」→ 确认对话框写明范围 → 点「恢复」→ 读 toast 与各控件值',
       expect='toast「已恢复输出默认值：DPI 300 · JPEG 质量 80」；DPI=300、质量=80；'
              '引擎 / 线程 / 主题不受影响')
def test_e4(app: L.App) -> None:
    page = app.page
    app.nav('settings')
    _open_daily(page)  # 恢复输出默认值按钮在「日常默认值」组里，先展开
    L.button(page, '恢复输出默认值').click()
    dlg = page.locator('[role="dialog"]')
    dlg.wait_for(state='visible')
    L.has_text(dlg.inner_text(), '恢复输出默认值？', '确认对话框标题')
    L.has_text(dlg.inner_text(), '不受影响', '范围说明')
    dlg.get_by_role('button', name='恢复').click()
    L.toast(page, '已恢复输出默认值', kind='success')
    page.wait_for_timeout(300)
    L.eq(_input(page, '默认 DPI').input_value(), '300', 'DPI')
    L.eq(_input(page, '默认 JPEG 质量').input_value(), '80', '质量')
    app.shot('e4-defaults')


@L.case('E6', '输出目录：转换页路径行保存 → 落库 → 刷新后仍在',
       steps='转换页把「转换后存储文件夹」改为 tests/.artifacts/out/e2e-out → 失焦 → 回读 /api/config → F5 → 看状态栏',
       expect='toast「输出目录已保存」；状态栏与 /api/config 都是新路径；刷新后状态栏仍是新路径；再改回夹具目录')
def test_e6(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    out = _out_input(page)
    out.fill(str(E2E_OUT))
    out.press('Tab')
    L.toast(page, '输出目录已保存', kind='success')
    page.wait_for_timeout(400)
    L.eq(_statusbar_path(page), str(E2E_OUT), '状态栏输出目录')
    cfg = L.api_json('/api/config')['output_dir']
    L.eq(cfg, str(E2E_OUT), '/api/config 落库值')
    app.shot('e6-outdir-saved')

    page.reload(wait_until='networkidle')
    app.nav('convert')
    L.eq(_statusbar_path(page), str(E2E_OUT), '刷新后状态栏输出目录')
    L.eq(_out_input(page).input_value(), str(E2E_OUT), '刷新后路径行输出框')

    # 改回夹具目录，避免影响后续场景
    out = _out_input(page)
    out.fill(str(L.OUT_ROOT))
    out.press('Tab')
    L.toast(page, '输出目录已保存', kind='success')
    page.wait_for_timeout(300)
    L.eq(L.api_json('/api/config')['output_dir'], str(L.OUT_ROOT), '恢复夹具输出目录')


@L.case('E7', '非法输出目录（Z:\\ 不存在的盘）被拒绝且不落库',
       steps='输出框填 Z:\\不存在的盘\\输出 → 失焦',
       expect='toast 报错「保存输出目录失败：400 …目录不可用」；/api/config 与状态栏仍是原路径')
def test_e7(app: L.App) -> None:
    page = app.page
    before = L.api_json('/api/config')['output_dir']
    out = _out_input(page)
    out.fill('Z:\\不存在的盘\\输出')
    out.press('Tab')
    text = L.toast(page, '保存输出目录失败', kind='error', timeout=15_000)
    L.has_text(text, '目录不可用', '错误文案')
    page.wait_for_timeout(300)
    L.eq(L.api_json('/api/config')['output_dir'], before, '非法路径后 /api/config')
    L.eq(_statusbar_path(page), before, '非法路径后状态栏')
    L.eq(out.input_value(), 'Z:\\不存在的盘\\输出', '非法路径仍留在输入框（提示不足）')
    L.note(f'toast：{text}')
    app.shot('e7-invalid-outdir')


@L.case('E8', '清空输出目录：无提示、输入框与状态栏不一致',
       steps='把输出框清空 → 失焦',
       expect='应给出「不能为空」之类提示；至少状态栏与输入框保持同一路径')
def test_e8(app: L.App) -> None:
    page = app.page
    before = L.api_json('/api/config')['output_dir']
    out = _out_input(page)
    out.fill('')
    out.press('Tab')
    page.wait_for_timeout(900)
    toasts = page.eval_on_selector_all(
        '[data-sonner-toast]', "els => els.map(e => (e.getAttribute('data-type')||'') + ':' + e.innerText.trim())")
    L.eq(L.api_json('/api/config')['output_dir'], before, '清空后 /api/config')
    L.eq(_statusbar_path(page), before, '清空后状态栏')
    empty_hint = [t for t in toasts if '不能为空' in t or '目录' in t]
    L.check(bool(empty_hint), f'清空输出目录后没有任何提示（当前 toast={toasts}）；'
                              '输入框已清空但状态栏仍显示旧路径')
    L.note(f'toast={toasts}')
    app.shot('e8-empty-outdir')

@L.case('E9', '并发设置读取失败后可以就地重试',
        steps='配置读取失败，点重试后返回成功数据',
        expect='失败时禁用未知值，重试成功恢复已保存值和可编辑状态')
def test_e9(app: L.App) -> None:
    page = app.page
    config = L.api_json('/api/config')
    recovered = [False]
    def get_config(route):
        if recovered[0]:
            route.fulfill(json=config)
        else:
            route.fulfill(status=503, json={'detail': '配置暂不可用'})
    page.route('**/api/config', get_config)
    try:
        page.goto(L.BASE_URL + '/?nav=settings', wait_until='networkidle')
        advanced = page.get_by_test_id('advanced-settings')
        advanced.locator('summary').click()
        workers = advanced.get_by_role('spinbutton', name='并行线程数')
        expect(workers).to_be_disabled()
        retry = page.get_by_role('button', name='重试读取并行线程数', exact=True)
        L.eq(retry.count(), 1, '读取失败后有就地重试入口')
        recovered[0] = True
        retry.click()
        expect(workers).to_be_enabled()
        expect(workers).to_have_value(str(config['workers']))
    finally:
        page.unroute('**/api/config')
