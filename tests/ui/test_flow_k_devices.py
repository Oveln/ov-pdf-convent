"""Engine/device draft selection and error recovery at the renderer boundary."""
from copy import deepcopy
from playwright.sync_api import expect
import pwlib as L


@L.case('K1', '引擎与设备一起应用，轮询不覆盖草稿',
        steps='选择 GPU 引擎与第二张同名卡，触发刷新，再应用；刷新页面后保持配置',
        expect='提交真实设备标识，选择 CPU 时设备禁用')
def test_k1(app):
    page = app.page
    data = deepcopy(L.api_json('/api/engines'))
    data['setting'] = 'auto'
    data['gpu_device'] = 'auto'
    data['facts']['gpus'] = [
        {'id': 'dxgi:one', 'index': 0, 'name': 'Same GPU', 'vendor': 'amd', 'mem_mb': 4096},
        {'id': 'dxgi:two', 'index': 2, 'name': 'Same GPU', 'vendor': 'amd', 'mem_mb': 16384},
    ]
    gpu = next(p for p in data['packs'] if p['provider'] == 'dml')
    gpu.update(usable=True, reason='', compatible_devices=['dxgi:one', 'dxgi:two'])
    saved = []
    def get_engines(route):
        route.fulfill(json=data)
    def save(route):
        body = route.request.post_data_json
        saved.append(body)
        data.update(setting=body['engine'], gpu_device=body['gpu_device'])
        route.fulfill(json={**data, 'note': 'saved'})
    page.route('**/api/engines', get_engines)
    page.route('**/api/engines/active', save)
    try:
        page.goto(L.BASE_URL + '/?nav=settings', wait_until='networkidle')
        engine = page.get_by_role('combobox', name='引擎', exact=True)
        device = page.get_by_role('combobox', name='GPU 设备', exact=True)
        engine.select_option(gpu['id'])
        device.select_option('dxgi:two')
        manager = page.get_by_test_id('engine-manager')
        manager.locator('summary').click()
        manager.get_by_role('button', name='刷新', exact=True).click()
        expect(device).to_have_value('dxgi:two')
        page.get_by_role('button', name='应用配置', exact=True).click()
        expect(page.get_by_role('button', name='应用配置', exact=True)).to_be_disabled()
        L.eq(saved, [{'engine': gpu['id'], 'gpu_device': 'dxgi:two'}], '原子保存选择')
        page.reload(wait_until='networkidle')
        expect(device).to_have_value('dxgi:two')
        engine.select_option('builtin-cpu')
        expect(device).to_be_disabled()
        page.get_by_role('button', name='应用配置', exact=True).click()
        L.eq(saved[-1], {'engine': 'builtin-cpu', 'gpu_device': 'auto'}, 'CPU 清除 GPU 设备')
        app.shot('k1-engine-device')
    finally:
        page.unroute('**/api/engines')
        page.unroute('**/api/engines/active')


@L.case('K2', '保存失败保留草稿且可以重试', steps='CPU 草稿保存遇到 400 后重试',
        expect='显示失败，后台刷新不将草稿改回已保存值')
def test_k2(app):
    page = app.page
    data = deepcopy(L.api_json('/api/engines'))
    data.update(setting='auto', gpu_device='auto')
    page.route('**/api/engines', lambda r: r.fulfill(json=data))
    failed = [True]
    def save(route):
        if failed[0]:
            route.fulfill(status=400, json={'detail': '设备暂不可用'})
        else:
            data.update(setting='builtin-cpu', gpu_device='auto')
            route.fulfill(json={**data, 'note': 'saved'})
    page.route('**/api/engines/active', save)
    try:
        page.goto(L.BASE_URL + '/?nav=settings', wait_until='networkidle')
        engine = page.get_by_role('combobox', name='引擎', exact=True)
        engine.select_option('builtin-cpu')
        apply = page.get_by_role('button', name='应用配置', exact=True)
        apply.click()
        L.toast(page, '保存失败', kind='error')
        expect(engine).to_have_value('builtin-cpu')
        expect(apply).to_be_enabled()
        failed[0] = False
        apply.click()
        expect(apply).to_be_disabled()
    finally:
        page.unroute('**/api/engines')
        page.unroute('**/api/engines/active')
