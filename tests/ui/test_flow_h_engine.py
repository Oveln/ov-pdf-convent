# -*- coding: utf-8 -*-
"""设置页：OCR 状态与按需展开的运行库管理。"""
from __future__ import annotations

from playwright.sync_api import expect

import pwlib as L


def _manager(page):
    return page.get_by_test_id('engine-manager')


def _open_manager(page):
    manager = _manager(page)
    if not manager.evaluate('(el) => el.open'):
        manager.locator('summary').click()
    return manager


@L.case('H1', '模型引擎默认只显示识别状态',
       steps='进设置页，查看状态，再用键盘展开管理区',
       expect='默认看不到运行库列表和镜像诊断，展开后可访问')
def test_h1(app: L.App) -> None:
    page = app.page
    app.nav('settings')
    expect(page.get_by_text('模型引擎', exact=True)).to_be_visible()
    L.check(not page.get_by_role('button', name='镜像探活').is_visible(),
            '默认视图不应显示镜像诊断')
    manager = _manager(page)
    summary = manager.locator('summary')
    expect(summary).to_contain_text('管理运行库')
    pack_count = len(L.api_json('/api/engines')['packs'])
    expect(summary).to_contain_text(str(pack_count) + ' 个包')
    expect(summary.locator('[data-testid=disclosure-chevron]')).to_be_visible()
    summary.press('Enter')
    expect(manager.get_by_text('builtin-cpu', exact=True)).to_be_visible()
    expect(manager.get_by_role('button', name='镜像探活')).to_be_visible()
    app.shot('h1-engine-manager')


@L.case('H2', '预选引擎与实际加载状态分开',
       steps='从设置页比对配置、选中运行库和实际加载信息',
       expect='后端没有加载时显示未加载；无可用运行库时显示后端原因')
def test_h2(app: L.App) -> None:
    page = app.page
    data = L.api_json('/api/engines')
    selection = page.get_by_test_id('engine-selection')
    setting = '自动选择' if data['setting'] in ('auto', 'gpu') else '手动指定'
    expect(selection).to_contain_text(setting)
    chosen_id = data['chosen']['id']
    if chosen_id:
        chosen = next(p for p in data['packs'] if p['id'] == chosen_id)
        expect(selection).to_contain_text(chosen['name'])
    else:
        expect(selection).to_contain_text('无可用引擎')
        expect(selection).to_contain_text(data['chosen']['reason'])
    engaged = data['engaged']
    text = engaged['name'] if engaged['name'] not in ('', '-') else '未加载'
    expect(page.get_by_test_id('engine-loaded')).to_contain_text(text)
    app.shot('h2-engine-status')


@L.case('H3', '将自动选择改为固定 CPU 并恢复原设置',
       steps='记录原引擎设置 → 如有需要先切回自动 → 固定 builtin-cpu → 恢复原设置',
       expect='界面能固定 CPU；无论测试前是哪种引擎设置，结束时都恢复原值')
def test_h3(app: L.App) -> None:
    page = app.page
    original = L.api_json('/api/engines')['setting']
    manager = _open_manager(page)
    row = manager.locator('[data-engine-id="builtin-cpu"]')
    use = row.get_by_role('button', name='使用', exact=True)
    restore = page.get_by_role('button', name='恢复自动选择')

    try:
        if original not in ('auto', 'gpu'):
            with page.expect_response(lambda r: r.url.endswith('/api/engines/active')
                                      and r.request.method == 'POST') as to_auto:
                restore.click()
            L.check(to_auto.value.ok, '准备自动选择失败')
            expect(page.get_by_test_id('engine-selection')).to_contain_text('自动选择')

        with page.expect_response(lambda r: r.url.endswith('/api/engines/active')
                                  and r.request.method == 'POST') as changed:
            use.click()
        L.check(changed.value.ok, '固定 CPU 请求未成功')
        L.eq(L.api_json('/api/engines')['setting'], 'builtin-cpu', '配置值')
        expect(page.get_by_test_id('engine-selection')).to_contain_text('手动指定')
        app.shot('h3-switched')

        with page.expect_response(lambda r: r.url.endswith('/api/engines/active')
                                  and r.request.method == 'POST') as reset_auto:
            restore.click()
        L.check(reset_auto.value.ok, '恢复自动选择请求未成功')
        L.eq(L.api_json('/api/engines')['setting'], 'auto', '恢复自动后的配置')
        expect(page.get_by_test_id('engine-selection')).to_contain_text('自动选择')
    finally:
        current = L.api_json('/api/engines')['setting']
        if current != original:
            restored = L.api_json('/api/engines/active', method='POST', body={'engine': original})
            L.eq(restored['setting'], original, '恢复测试前的配置')
            page.reload(wait_until='networkidle')
            app.nav('settings')
    L.eq(L.api_json('/api/engines')['setting'], original, '恢复后的配置')


@L.case('H4', '在管理区查看镜像诊断结果',
       steps='展开管理区，点「镜像探活」',
       expect='显示可达/不可达镜像；用静态响应隔离外部网络')
def test_h4(app: L.App) -> None:
    page = app.page
    pattern = '**/api/engines/mirrors'
    page.route(pattern, lambda route: route.fulfill(json={
        'package': 'onnxruntime-directml',
        'mirrors': [
            {'mirror': 'tuna', 'ok': True, 'version': '1.24.4'},
            {'mirror': 'ustc', 'ok': False, 'error': 'timeout'},
        ],
    }))
    try:
        manager = _open_manager(page)
        manager.get_by_role('button', name='镜像探活').click()
        expect(manager.get_by_text('tuna · 1.24.4', exact=True)).to_be_visible()
        expect(manager.get_by_text('ustc · 不可用', exact=True)).to_be_visible()
    finally:
        page.unroute(pattern)


@L.case('H5', '不可用包可查看原因并完成受控安装流程',
       steps='让一个运行时包显示为不可用 → 展开管理区 → 点击安装运行库',
       expect='显示不可用原因；按钮可用并提交安装请求；收到完成状态后显示可用，不触发真实下载')
def test_h5(app: L.App) -> None:
    page = app.page
    engine_data = L.api_json('/api/engines')
    pack = next((p for p in engine_data['packs'] if p['id'] != 'builtin-cpu'), None)
    L.check(pack is not None, '引擎目录缺少可用于安装流程测试的非 CPU 运行库')
    pack['usable'] = False
    pack['reason'] = '测试夹具：运行时未安装'
    install_completed = [False]

    app.nav('convert')
    engines_pattern = '**/api/engines'
    install_pattern = '**/api/engines/install'
    status_pattern = '**/api/engines/install/ui-test-job'

    def reply_engines(route):
        data = {
            **engine_data,
            'packs': [
                {**candidate, 'usable': True, 'reason': ''}
                if install_completed[0] and candidate['id'] == pack['id'] else candidate
                for candidate in engine_data['packs']
            ],
        }
        route.fulfill(json=data)

    def reply_install(route):
        L.eq(route.request.post_data_json, {'pack_id': pack['id']}, '安装请求体')
        route.fulfill(json={'job_id': 'ui-test-job', 'pack_id': pack['id']})

    def reply_install_status(route):
        install_completed[0] = True
        route.fulfill(json={
            'id': 'ui-test-job',
            'pack_id': pack['id'],
            'state': 'done',
            'pct': 100,
            'msg': '安装完成',
            'result': {
                'package': 'onnxruntime-directml', 'version': '1.24.4',
                'mirror': 'test', 'files': 1, 'bytes': 1024, 'whl': 'fixture.whl',
            },
            'error': None,
            'log': [],
        })

    page.route(engines_pattern, reply_engines)
    page.route(install_pattern, reply_install)
    page.route(status_pattern, reply_install_status)
    try:
        app.nav('settings')
        manager = _open_manager(page)
        row = manager.locator(f'[data-engine-id="{pack["id"]}"]')
        expect(row).to_contain_text(pack['reason'])
        install = row.get_by_role('button', name='安装运行库', exact=True)
        expect(install).to_be_visible()
        expect(install).to_be_enabled()
        with page.expect_response(lambda response: response.url.endswith('/api/engines/install')
                                  and response.request.method == 'POST') as started:
            install.click()
        L.eq(started.value.status, 200, '安装请求状态')
        L.toast(page, pack['id'] + ' 安装完成', kind='success')
        expect(row.get_by_text('可用', exact=True)).to_be_visible()
        expect(row.get_by_text('不可用', exact=True)).to_have_count(0)
        L.note('安装按钮已向受控接口提交请求并读取完成状态；未执行真实下载')
        app.shot('h5-unusable')
    finally:
        page.unroute(engines_pattern, reply_engines)
        page.unroute(install_pattern, reply_install)
        page.unroute(status_pattern, reply_install_status)


@L.case('H6', '引擎状态加载期间不误报无可用引擎或 GPU',
       steps='暂缓 /api/engines 响应并查看状态摘要',
       expect='加载中的选择、实际加载和设备状态均保持未知，不显示无可用引擎或未探测到 GPU')
def test_h6(app: L.App) -> None:
    page = app.page
    engine_data = L.api_json('/api/engines')
    app.nav('convert')
    pending = []
    fulfilled = [False]

    def hold_engines(route):
        pending.append(route)

    pattern = '**/api/engines'
    page.route(pattern, hold_engines)
    try:
        app.nav('settings')
        selection = page.get_by_test_id('engine-selection')
        loaded = page.get_by_test_id('engine-loaded')
        device = page.get_by_test_id('engine-device')
        expect(selection).to_contain_text('正在读取')
        expect(loaded).to_contain_text('正在读取')
        expect(device).to_contain_text('正在读取')
        L.check('无可用引擎' not in selection.inner_text(), '加载中不应断言无可用引擎')
        L.check('未探测到 GPU' not in device.inner_text(), '加载中不应断言未探测到 GPU')
        L.eq(len(pending), 1, '受控引擎请求数量')
        pending[0].fulfill(json=engine_data)
        fulfilled[0] = True
    finally:
        if pending and not fulfilled[0]:
            pending[0].fulfill(json=engine_data)
        page.unroute(pattern, hold_engines)


@L.case('H7', '引擎状态读取失败时显示未知而非无资源',
       steps='让 /api/engines 返回服务错误并查看状态摘要',
       expect='显示读取失败和具体错误；不把失败当作没有引擎或 GPU')
def test_h7(app: L.App) -> None:
    page = app.page
    app.nav('convert')
    pattern = '**/api/engines'

    def fail_engines(route):
        route.fulfill(status=503, json={'detail': '引擎目录暂不可用'})

    page.route(pattern, fail_engines)
    try:
        app.nav('settings')
        selection = page.get_by_test_id('engine-selection')
        loaded = page.get_by_test_id('engine-loaded')
        device = page.get_by_test_id('engine-device')
        expect(selection).to_contain_text('读取失败')
        expect(loaded).to_contain_text('读取失败')
        expect(device).to_contain_text('读取失败')
        expect(page.get_by_text('引擎目录暂不可用')).to_be_visible()
        retry = page.get_by_role('button', name='重试', exact=True)
        expect(retry).to_be_visible()
        L.check('无可用引擎' not in selection.inner_text(), '请求失败不应断言无可用引擎')
        L.check('未探测到 GPU' not in device.inner_text(), '请求失败不应断言未探测到 GPU')
        with page.expect_response(lambda response: response.url.endswith('/api/engines')
                                  and response.request.method == 'GET') as retried:
            retry.click()
        L.eq(retried.value.status, 503, '重试请求状态')
        app.shot('h7-engine-status-error')
    finally:
        page.unroute(pattern, fail_engines)

@L.case('H8', '任务进行中明确锁定引擎切换',
       steps='模拟运行中的任务并打开设置与运行库管理',
       expect='保留状态查询能力，切换和恢复自动均禁用，并说明原因')
def test_h8(app: L.App) -> None:
    page = app.page
    engines = L.api_json('/api/engines')
    engines['setting'] = 'builtin-cpu'
    task = {'id': 'workbench-busy', 'status': 'running', 'target': 'image2pdf',
            'engine': 'CPU', 'created': 1, 'finished': 0, 'files': [], 'pages_total': 1,
            'pages_done': 0, 'error': '', 'out_dir': '', 'archive': None}
    page.route('**/api/tasks', lambda route: route.fulfill(json=[task]))
    page.route('**/api/engines', lambda route: route.fulfill(json=engines))
    try:
        page.goto(L.BASE_URL + '/?nav=settings', wait_until='networkidle')
        L.eq(page.get_by_test_id('engine-busy-notice').count(), 1, '运行中解释为何不能切换')
        expect(page.get_by_role('button', name='恢复自动选择')).to_be_disabled()
        manager = _open_manager(page)
        buttons = manager.get_by_role('button', name='使用', exact=True)
        L.check(buttons.count() > 0, '至少有一个可用运行库')
        for button in buttons.all():
            expect(button).to_be_disabled()
        expect(manager.get_by_role('button', name='刷新', exact=True)).to_be_enabled()
    finally:
        page.unroute('**/api/tasks')
        page.unroute('**/api/engines')
        page.goto(L.BASE_URL + '/?nav=settings', wait_until='networkidle')

@L.case('H9', '识别状态定期刷新而非停留在初始快照',
       steps='后端首次未加载、随后上报新的实际引擎状态，不点击刷新',
       expect='设置页自动显示后端新状态并给出查询时间，显卡不是实时利用率')
def test_h9(app: L.App) -> None:
    page = app.page
    data = L.api_json('/api/engines')
    calls = [0]
    def engines(route):
        calls[0] += 1
        snap = dict(data)
        snap['engaged'] = {'name': '-', 'device': '-'} if calls[0] == 1 else {'name': 'OCR worker 新状态', 'device': 'CPU'}
        route.fulfill(json=snap)
    page.route('**/api/engines', engines)
    try:
        page.goto(L.BASE_URL + '/?nav=settings', wait_until='networkidle')
        expect(page.get_by_test_id('engine-loaded')).to_contain_text('未加载')
        expect(page.get_by_test_id('engine-loaded')).to_contain_text('OCR worker 新状态', timeout=8000)
        expect(page.get_by_test_id('engine-refreshed')).to_contain_text('查询于')
    finally:
        page.unroute('**/api/engines')

@L.case('H10', '瞬时查询失败保留最近成功状态并自动恢复',
        steps='依次返回成功、503、成功，观察已加载记录和运行库列表',
        expect='查询失败有提示，保留上次快照，后续成功更新记录')
def test_h10(app: L.App) -> None:
    page = app.page
    data = L.api_json('/api/engines')
    calls = [0]
    def engines(route):
        calls[0] += 1
        if calls[0] == 2:
            route.fulfill(status=503, json={'detail': '暂时无法查询运行库'})
            return
        snap = dict(data)
        snap['engaged'] = {'name': '此前 CPU 状态' if calls[0] == 1 else '恢复 CPU 状态', 'device': 'CPU'}
        route.fulfill(json=snap)
    page.route('**/api/engines', engines)
    try:
        page.goto(L.BASE_URL + '/?nav=settings', wait_until='networkidle')
        expect(page.get_by_test_id('engine-loaded')).to_contain_text('此前 CPU 状态')
        page.wait_for_event('response', predicate=lambda response: response.url.endswith('/api/engines') and response.status == 503, timeout=10000)
        expect(page.get_by_test_id('engine-loaded')).to_contain_text('此前 CPU 状态')
        expect(page.get_by_role('main')).to_contain_text('暂时无法查询运行库')
        expect(page.get_by_test_id('engine-loaded')).to_contain_text('恢复 CPU 状态', timeout=10000)
    finally:
        page.unroute('**/api/engines')
