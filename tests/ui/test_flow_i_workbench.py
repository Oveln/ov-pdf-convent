# -*- coding: utf-8 -*-
"""I 工作台：文字导航、任务中心与键盘操作。"""
from __future__ import annotations

import re
from playwright.sync_api import expect
import pwlib as L


@L.case("I1", "文字导航与任务中心单入口", steps="打开首页并读取功能导航", expect="有清晰完整标签，结果归入任务中心，当前页面可访问状态正确")
def test_i1(app: L.App) -> None:
    page = app.page
    page.goto(L.BASE_URL, wait_until="networkidle")
    nav = page.get_by_role("navigation", name="功能导航")
    L.eq(nav.count(), 1, "有命名的功能导航")
    labels = nav.locator("button").all_text_contents()
    L.eq([s.strip() for s in labels], ["分件合并", "通用转换", "任务中心", "设置", "使用帮助"], "清楚的五个入口")
    expect(nav.get_by_role("button", name="分件合并", exact=True)).to_have_attribute("aria-current", "page")
    nav.get_by_role("button", name="任务中心", exact=True).click()
    expect(page.get_by_role("tab", name="任务队列", exact=True)).to_have_attribute("aria-selected", "true")
    page.get_by_role("tab", name="输出文件", exact=True).click()
    expect(page.get_by_role("tab", name="输出文件", exact=True)).to_have_attribute("aria-selected", "true")
    expect(nav.get_by_role("button", name="任务中心", exact=True)).to_have_attribute("aria-current", "page")
    L.has_text(page.locator("main").inner_text(), "输出文件", "输出视图可达")


@L.case("I2", "结果深链保留任务中心上下文", steps="打开?nav=results再切换队列与结果", expect="结果页有任务中心标签页并保持正确导航高亮")
def test_i2(app: L.App) -> None:
    page = app.page
    page.goto(L.BASE_URL + "/?nav=results", wait_until="networkidle")
    tab = page.get_by_role("tab", name="输出文件", exact=True)
    L.eq(tab.count(), 1, "结果深链保留标签页")
    expect(tab).to_have_attribute("aria-selected", "true")
    page.get_by_role("tab", name="任务队列", exact=True).click()
    expect(page.get_by_role("tab", name="任务队列", exact=True)).to_have_attribute("aria-selected", "true")
    L.has_text(page.locator("main").inner_text(), "任务队列", "队列可达")


@L.case("I3", "合并选项可以键盘展开和收起", steps="聚焦合并选项，用Enter和Space切换", expect="具有语义的折叠按钮与准确aria-expanded，主体随状态显示")
def test_i3(app: L.App) -> None:
    page = app.page
    page.goto(L.BASE_URL + "/?nav=split", wait_until="networkidle")
    toggle = page.get_by_role("button", name=re.compile("^合并选项"))
    L.eq(toggle.count(), 1, "合并选项有键盘按钮")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.focus()
    page.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Space")
    expect(toggle).to_have_attribute("aria-expanded", "false")


@L.case("I4", "小窗文字导航与工作面保持可用", steps="1024×768遍历所有入口并检查窗口边界", expect="侧栏可读，主区和全局状态栏始终在窗口内")
def test_i4(app: L.App) -> None:
    page = app.page
    app.resize(1024, 768)
    for label in ["分件合并", "通用转换", "任务中心", "设置", "使用帮助"]:
        nav = page.get_by_role("navigation", name="功能导航")
        L.eq(nav.count(), 1, "功能导航可达")
        nav.get_by_role("button", name=label, exact=True).click()
        bounds = page.evaluate("""() => { const m=document.querySelector("main").getBoundingClientRect(); const s=document.querySelector("[data-testid=app-sidebar]").getBoundingClientRect(); const f=document.querySelector("[data-testid=app-statusbar]").getBoundingClientRect(); return {sw:document.documentElement.scrollWidth,iw:innerWidth,sh:document.documentElement.scrollHeight,ih:innerHeight,m:m.right,s:s.width,f:f.bottom}; }""")
        L.check(bounds["sw"] <= bounds["iw"] + 1 and bounds["sh"] <= bounds["ih"] + 1, f"{label}无整窗溢出：{bounds}")
        L.check(168 <= bounds["s"] <= 200, f"文字侧栏宽度足够：{bounds}")
        L.check(bounds["m"] <= 1025 and bounds["f"] <= 769, f"{label}内容边界：{bounds}")
    app.shot("i4-1024-workbench")
    app.resize(1440, 900)

@L.case('I5', '最小桌面窗口任务操作始终可见', steps='1024×720查看运行任务的操作按钮', expect='不用横向滚动即可看到取消操作，操作列随表格滚动固定')
def test_i5(app: L.App) -> None:
    page = app.page
    task = {'id': 'sticky-operations', 'target': 'image2pdf', 'status': 'running', 'engine': 'CPU',
            'files': [], 'pages_done': 0, 'pages_total': 1, 'created': 1, 'finished': 0, 'error': '', 'out_dir': ''}
    page.route('**/api/tasks', lambda route: route.fulfill(json=[task]))
    try:
        page.goto(L.BASE_URL + '/?nav=tasks', wait_until='networkidle')
        for height in (768, 720):
            app.resize(1024, height)
            page.locator('main .dt-wrap').evaluate('el => el.scrollLeft = 0')
            cancel = page.locator('main button[title^="取消任务"]')
            expect(cancel).to_be_visible()
            box = cancel.bounding_box()
            L.check(box is not None and 180 <= box['x'] and box['x'] + box['width'] <= 1024, f'取消任务在窗口内可见：{box}')
            table = page.locator('main .dt-wrap')
            table.evaluate('el => el.scrollLeft = el.scrollWidth')
            box = cancel.bounding_box()
            L.check(box is not None and 180 <= box['x'] and box['x'] + box['width'] <= 1024, f'横向滚动后操作仍可见：{box}')
            footer = page.get_by_test_id('app-statusbar').bounding_box()
            L.check(footer is not None and footer['y'] + footer['height'] <= height, '最小高度状态栏可见')
    finally:
        page.unroute('**/api/tasks')
        app.resize(1440, 900)
