# -*- coding: utf-8 -*-
"""F 帮助页：内容渲染、锚点、折叠/搜索的有无、两种视口截图。"""
from __future__ import annotations

import pwlib as L

SECTIONS = ['第一次使用', '分件合并', '通用转换', '任务与结果', '更新软件', '数据与日志', '常见故障']


@L.case('F1', '帮助页正文渲染',
       steps='进帮助页，读目录与四个章节标题、关键文案、代码块',
       expect='左侧目录 4 项；正文出现四个 section 标题与「页号规则 / 档号命名 / 常见问题」等关键内容；'
              'out/ 目录结构代码块可见')
def test_f1(app: L.App) -> None:
    page = app.page
    app.nav('help')
    main = page.inner_text('main')
    L.has_text(main, '目录', '帮助页目录')
    for s in SECTIONS:
        L.has_text(main, s, '帮助章节')
    for needle in ('页号规则', '档号命名与输出结构', '识别慢怎么办', '页数对不上', '双层PDF（可搜索）'):
        L.has_text(main, needle, '帮助正文要点')
    L.has_text(main, 'out/', '输出结构代码块')
    L.eq(page.locator('main section[id^="help-"]').count(), 7, '帮助页章节数')
    app.shot('f1-help')


@L.case('F2', '目录锚点：点击跳转、高亮与滚动',
       steps='点目录里的「常见问题」→ 读滚动位置与高亮 → 再点「分件合并」',
       expect='点击后目标 section 进入视口、滚动容器 scrollTop > 0、目录项高亮为此项；点回第一项后 scrollTop 回落')
def test_f2(app: L.App) -> None:
    page = app.page
    nav_btns = page.locator('main nav button')
    L.eq(nav_btns.count(), 7, '帮助页目录项数')

    L.button(page.locator('main nav'), '常见故障').click()
    page.wait_for_timeout(900)
    scroll = page.evaluate(
        '() => { const a = [...document.querySelectorAll("main div")].find(d => d.scrollHeight > d.clientHeight + 20);'
        ' return a ? a.scrollTop : -1 }')
    L.check(scroll > 0, f'点击「常见问题」后正文没有滚动（scrollTop={scroll}）')
    active = page.locator('main nav button').filter(has_text='常见故障').first
    L.check('font-medium' in (active.get_attribute('class') or ''), '目录项未高亮')
    box = page.locator('#help-faq').bounding_box()
    L.check(box is not None, '找不到 #help-faq')
    L.check(box['y'] < 900 and box['y'] + 60 > 0, f'#help-faq 不在视口内：{box}')
    app.shot('f2-help-faq')

    L.button(page.locator('main nav'), '分件合并').click()
    page.wait_for_timeout(900)
    top = page.evaluate(
        '() => { const a = [...document.querySelectorAll("main div")].find(d => d.scrollHeight > d.clientHeight + 20);'
        ' return a ? a.scrollTop : -1 }')
    L.check(top < scroll, f'点回首项后滚动位置未回落：{top} vs {scroll}')


@L.case('F3', '帮助页是否有折叠与搜索（事实核对）',
       steps='检查 details / 折叠按钮 / 搜索输入框',
       expect='按当前实现：无折叠组件、无搜索框（内容长、只能靠目录跳转）——记录为体验问题 F-02')
def test_f3(app: L.App) -> None:
    page = app.page
    details = page.locator('main details').count()
    search = page.locator('main input[type=search], main input[placeholder*="搜索"]').count()
    L.eq(details, 0, '帮助页折叠组件数量')
    L.eq(search, 0, '帮助页搜索框数量')
    L.note('帮助页无折叠、无搜索（F-02）')
    app.shot('f3-help-no-search')


@L.case('F4', '帮助页 1440x900 / 1024x768 布局',
       steps='两种视口下各截一张帮助页（含滚到底部）',
       expect='两种视口下目录与正文都完整可见、无横向滚动；长文可滚动到末尾')
def test_f4(app: L.App) -> None:
    page = app.page
    for w, h, tag in ((1440, 900, '1440'), (1024, 768, '1024')):
        app.resize(w, h)
        app.nav('help')
        page.wait_for_timeout(300)
        ov = page.evaluate('() => ({sw: document.documentElement.scrollWidth, iw: innerWidth})')
        L.check(ov['sw'] <= ov['iw'] + 1, f'{tag} 下帮助页横向溢出：{ov}')
        app.shot(f'f4-help-{tag}')
        page.evaluate(
            '() => { const a = [...document.querySelectorAll("main div")].find(d => d.scrollHeight > d.clientHeight + 20);'
            ' if (a) a.scrollTop = a.scrollHeight }')
        page.wait_for_timeout(250)
        app.shot(f'f4-help-{tag}-bottom')
    app.resize(1440, 900)

@L.case('F5', 'Electron 帮助显示实际数据和日志位置',
       steps='桌面桥返回当前安装的数据与日志目录，打开使用帮助',
       expect='显示Electron桌面版和真实路径，不用旧程序目录代替')
def test_f5(app: L.App) -> None:
    page = app.page
    # context 级桥 mock 是不可写属性；本用例用 defineProperty 重定义 getInfo 的返回值
    page.add_init_script("""Object.defineProperty(window, 'ovDesktop', { configurable: true, value: Object.freeze({
      pickFolder: () => Promise.resolve(window.__ovPickFolder || ''),
      getInfo: async () => ({mode:'electron',version:'1.2.3',platform:'win32',packaged:false,dataDir:'C:/DesktopFixture/data',logDir:'C:/DesktopFixture/logs',mainLogDir:'C:/DesktopFixture/mainlogs'})
    }) })""")
    page.goto(L.BASE_URL + '/?nav=help', wait_until='networkidle')
    runtime = page.get_by_test_id('desktop-runtime-info')
    L.eq(runtime.count(), 1, '显示桌面运行信息')
    for expected in ('Electron', 'C:/DesktopFixture/data', 'C:/DesktopFixture/logs', 'C:/DesktopFixture/mainlogs'):
        L.has_text(runtime.inner_text(), expected, '桌面实际路径')
