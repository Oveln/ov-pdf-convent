# -*- coding: utf-8 -*-
"""H 引擎管理（设置页「模型引擎」区块）：列表 / 可用性 / 切换 / 镜像探活。

对应实现：``frontend/src/components/engine/EnginePanel.tsx``
接口：``GET /api/engines``、``POST /api/engines/active``、``GET /api/engines/mirrors``
"""
from __future__ import annotations

import pwlib as L


def _panel_text(page) -> str:
    return page.locator('main').inner_text()


@L.case('H1', '设置页出现「模型引擎」区块并列出引擎包',
       steps='进设置页 → 读「模型引擎」区块',
       expect='出现 模型引擎 / 当前设置 / 主机 GPU；至少列出 builtin-cpu；'
              'CUDA 之外的本机包（win-x64-amd-dml）在列表里且有「可用/不可用」徽标')
def test_h1(app: L.App) -> None:
    page = app.page
    app.nav('settings')
    page.wait_for_selector('text=模型引擎', timeout=15_000)
    page.wait_for_selector('text=builtin-cpu', timeout=15_000)
    text = _panel_text(page)
    for needle in ('模型引擎', '当前设置', '主机 GPU', 'builtin-cpu', '自动选择'):
        L.has_text(text, needle, '引擎区块')
    data = L.api_json('/api/engines')
    ids = [p['id'] for p in data['packs']]
    L.check('builtin-cpu' in ids, f'/api/engines 里没有 builtin-cpu：{ids}')
    for pid in ids:
        L.has_text(text, pid, '界面上的引擎包 id')
    app.shot('h1-engine-panel')


@L.case('H2', '当前设置 / 将使用 与后端 chosen 一致',
       steps='读界面「当前设置 → 将使用」两个徽标，再对照 /api/engines 的 setting / chosen.id',
       expect='界面展示的 engine 与后端一致（auto 时 chosen 为自动评分最高的可用包）')
def test_h2(app: L.App) -> None:
    page = app.page
    data = L.api_json('/api/engines')
    text = _panel_text(page)
    L.has_text(text, data['setting'], '当前设置徽标')
    chosen = (data.get('chosen') or {}).get('id')
    if chosen:
        L.has_text(text, chosen, '将使用徽标')
    app.shot('h2-setting-chosen')


@L.case('H3', '切换引擎 → 立即写 config.json → 恢复自动',
       steps='点 builtin-cpu 行的「使用」→ 读 /api/engines.setting → 点「自动选择」',
       expect='setting 变为 builtin-cpu（chosen 同步）；点「自动选择」后 setting 回到 auto，'
              'chosen 回到切换前的自动结果')
def test_h3(app: L.App) -> None:
    page = app.page
    before = L.api_json('/api/engines')
    orig = before['setting']

    row = page.locator('main div').filter(has_text='builtin-cpu').last
    use = page.locator('button:has-text("使用")')
    L.check(use.count() >= 2, f'「使用」按钮数量异常：{use.count()}')
    # builtin-cpu 是列表第二行，索引 1（第一行是被自动选中的包）
    use.nth(1).click()
    page.wait_for_timeout(900)
    after = L.api_json('/api/engines')
    L.eq(after['setting'], 'builtin-cpu', '切换后 /api/engines.setting')
    L.eq((after.get('chosen') or {}).get('id'), 'builtin-cpu', '切换后 chosen')
    L.has_text(_panel_text(page), 'builtin-cpu', '切换后的界面')
    app.shot('h3-switched')

    page.click('button:has-text("自动选择")')
    page.wait_for_timeout(900)
    back = L.api_json('/api/engines')
    L.eq(back['setting'], orig, '恢复后的 setting')
    L.note(f'切换前 setting={orig}，chosen={(before.get("chosen") or {}).get("id")}；'
           f'恢复后 chosen={(back.get("chosen") or {}).get("id")}')
    app.shot('h3-restored')


@L.case('H4', '镜像探活：显示国内 PyPI 源的可达版本',
       steps='点「镜像探活」→ 等结果条出现',
       expect='出现 tuna / ustc / aliyun 等镜像名；与 /api/engines/mirrors 返回的镜像集合一致')
def test_h4(app: L.App) -> None:
    page = app.page
    page.click('button:has-text("镜像探活")')
    page.wait_for_selector('text=tuna', timeout=40_000)
    text = _panel_text(page)
    mirrors = L.api_json('/api/engines/mirrors')['mirrors']
    names = [m['mirror'] for m in mirrors]
    L.check(len(names) >= 4, f'镜像数量异常：{names}')
    for name in names:
        L.has_text(text, name, '界面上的镜像名')
    ok = [m['mirror'] for m in mirrors if m.get('ok')]
    L.note(f'镜像可达：{ok or "无（离线环境）"}')
    app.shot('h4-mirrors')


@L.case('H5', '不可用包给出人话原因，且「安装运行库」可点',
       steps='读每个不可用包的说明行',
       expect='不可用包的原因非空（如「运行时未安装：runtime/ 缺失」），并且该行有「安装运行库」按钮')
def test_h5(app: L.App) -> None:
    page = app.page
    data = L.api_json('/api/engines')
    bad = [p for p in data['packs'] if not p['usable']]
    if not bad:
        L.note('本机没有不可用引擎包（都装好了），跳过原因检查')
        return
    text = _panel_text(page)
    for p in bad:
        L.check(bool(p['reason']), f'{p["id"]} 不可用但没有原因')
        L.has_text(text, p['reason'][:20], f'{p["id"]} 的原因')
    L.check(page.locator('button:has-text("安装运行库")').count() >= 1,
            '不可用包没有「安装运行库」按钮')
    app.shot('h5-unusable')
