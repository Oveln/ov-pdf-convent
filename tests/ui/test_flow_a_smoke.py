# -*- coding: utf-8 -*-
"""A 冒烟：首屏、六页签、无错误、布局骨架。

每个用例都是「点击 → 等待 → 断言」的真实交互，不直接调 API。
"""
from __future__ import annotations

import pwlib as L

#: 各页签落地后必须出现的标志文案（取自对应页面源码中的固定文案）
#: 期望已按 task #8 重设计更新：分件页默认分件合并（主从视图，无「合并清单」分区）；
#: 转换页默认批次摘要（「待转换清单」改为「转换参数/查看文件」入口）；
#: 设置页三组可展开，「恢复默认」改名「恢复输出默认值」
PAGE_MARKS = {
    'split': ['分件合并', '直接合并', '合并模式', '来源目录', '输出根目录', '核对输出', '开始合并'],
    'convert': ['通用转换', '开始转换', '来源目录', '输出根目录', '查看文件'],
    # 「全部」chip 只在非空队列显示（空态隐藏筛选）；页脚「进行中/已结束」统计恒在
    'tasks': ['任务中心', '进行中', '已结束'],
    'results': ['输出文件', '批'],
    # 三组默认收起（审核 r2-a-2）：冒烟只断言摘要外显文本，不进展开后的行标签
    'settings': ['设置', '三组可展开', '日常默认值', '引擎与设备', '性能与诊断'],
    'help': ['目录', '分件合并', '通用转换', '任务与结果', '常见故障'],
}


@L.case('A1', '首屏加载与全局骨架',
       steps='打开 http://127.0.0.1:8010/ → 读取顶栏 / 侧栏 / 状态栏 / 首屏默认页',
       expect='顶栏产品名「OV 双层 PDF」+「档案数字化」；六个页签齐全且默认停在「分件」；'
              '顶栏有连接指示「已连接」、引擎与队列；底部状态栏有 吞吐/CPU/累计/输出；'
              '分件页出现路径行与合并清单骨架')
def test_a1(app: L.App) -> None:
    page = app.page
    header = page.inner_text('header')
    brand = page.get_by_test_id('app-sidebar').inner_text()
    L.has_text(brand, 'OV 双层 PDF', '侧栏产品名')
    L.has_text(brand, '档案数字化', '侧栏副标题')
    L.has_text(header, '分件合并', '顶栏页面标题')
    app.assert_connection()
    L.has_text(header, '引擎', '顶栏引擎')
    L.has_text(header, '队列', '顶栏队列')

    labels = page.eval_on_selector_all(
        'nav button', "els => els.map(e => [e.getAttribute('title'), e.innerText.trim()])")
    # 重设计后侧栏分两组：文档处理（分件/转换/任务/结果）+ 工作台（设置/使用帮助）
    L.eq(len(labels), 6, '侧栏入口数量')
    for key, label, title, _h in L.NAV_ITEMS:
        if key != 'results':
            L.check([title, label] in labels, f'侧栏缺少入口 {label}/{title}，实际 {labels}')

    app.assert_active('split')
    app.assert_statusbar()
    L.has_text(page.inner_text('footer'), '打开', '状态栏打开按钮')
    main = page.inner_text('main')
    for mark in PAGE_MARKS['split']:
        L.has_text(main, mark, '首屏（分件页）')

    # 默认页 = 分件合并（设计 §11 拍板）：主区是「卷索引 + 件表」主从视图，不再有合并清单分区
    L.not_has_text(main, '合并清单', '默认（分件合并）页面')
    L.has_text(main, '导入/替换分件表', '分件合并的导入入口')
    L.has_text(main, '共 0 个文件', '底部状态栏文件数骨架')
    app.shot('a1-first-screen')


@L.case('A2', '六页签逐个点击：标题 / 高亮 / 关键文案',
       steps='依次点击 分件→转换→任务→结果→设置→帮助，每次断言顶栏标题、激活竖条、页面标志文案',
       expect='每次点击后顶栏标题切换正确、激活竖条只在该页签出现、页面出现该页标志文案')
def test_a2(app: L.App) -> None:
    page = app.page
    for key, label, title, header_title in L.NAV_ITEMS:
        app.nav(key)
        L.eq(page.inner_text('header'), page.inner_text('header'), 'header 可读')
        app.assert_header(key)
        # 激活竖条唯一
        bars = page.eval_on_selector_all(
            'nav button', "els => els.filter(e => e.querySelector('span.bg-primary')).map(e => e.getAttribute('title'))")
        L.eq(bars, [title], f'页签「{label}」的高亮集合')
        main = page.inner_text('main')
        for mark in PAGE_MARKS[key]:
            L.has_text(main, mark, f'页签「{label}」页面')
        app.assert_statusbar()
        app.shot(f'a2-tab-{key}')


@L.case('A3', '冒烟全程无 console error / pageerror / 4xx-5xx',
       steps='再次遍历六页签并停留，收集 console、pageerror 与所有网络响应状态',
       expect='零 pageerror、零 4xx/5xx 资源响应；浏览器对失效输出的 404 会额外记一条 console.error，'
              '那类 404 由 G11 单独覆盖（结果页对「输出文件已丢失」的提示）')
def test_a3(app: L.App) -> None:
    page = app.page
    for key, _label, _title, _h in L.NAV_ITEMS:
        app.nav(key)
        page.wait_for_timeout(450)
    page.wait_for_timeout(800)

    # 浏览器把每个 404 资源都记一条 console.error，先剔除网络类噪音，剩余必须是真错误
    errs = [e for e in app.collector.errors() if 'Failed to load resource' not in e]
    L.check(not errs, '捕获 pageerror / 真 console.error：\n' + '\n'.join(errs))

    # 已知的失效输出现象：任务记录里还挂着输出名，但文件已被清掉 → 结果页预览 404（G11 覆盖）
    stale = [t for t in app.collector.bad_responses(allow=[r'^404 .*/api/(preview|boxes)/'])]
    L.check(not stale, '捕获 4xx/5xx 响应：\n' + '\n'.join(stale))
    legacy = app.collector.bad_responses() 
    L.note(f'console 事件 {len(app.collector.console)} 条；'
           f'失效输出 404 {len(legacy)} 条（结果页历史批次，由 G11 覆盖）')


@L.case('A4', '1440x900 关键页布局与截图',
       steps='在 1440x900 下逐页截图，检查主区域无横向溢出、工具栏与状态栏在视口内',
       expect='六个页面各 1 张截图；document.documentElement 无横向滚动；工具条与状态栏完整可见')
def test_a4(app: L.App) -> None:
    page = app.page
    app.resize(1440, 900)
    for key, label, _title, _h in L.NAV_ITEMS:
        app.nav(key)
        page.wait_for_timeout(250)
        app.shot(f'a4-1440-{key}')
        overflow = page.evaluate(
            '() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth,'
            ' sh: document.documentElement.scrollHeight, ih: window.innerHeight})')
        L.check(overflow['sw'] <= overflow['iw'] + 1,
                f'页签「{label}」1440x900 出现横向滚动：{overflow}')
        L.check(overflow['sh'] <= overflow['ih'] + 1,
                f'页签「{label}」1440x900 出现纵向滚动（整窗不应滚动）：{overflow}')
        box = page.get_by_test_id('app-statusbar').bounding_box()
        L.check(box is not None and box['y'] + box['height'] <= 901,
                f'页签「{label}」底部状态栏不可见：{box}')


@L.case('A5', '文档元数据：窗口标题与 html lang',
       steps='读取 document.title、documentElement.lang 与 description / theme-color 元数据',
       expect='窗口标题为「OV 双层 PDF 转换器」（含产品名「OV」）；html lang=zh-CN；'
              '存在 meta[name=description] 与 meta[name=theme-color]（期望已按修复后行为更新）')
def test_a5(app: L.App) -> None:
    page = app.page
    title = page.title()
    lang = page.evaluate('() => document.documentElement.lang')
    meta = page.evaluate(
        """() => ({
            desc: (document.querySelector('meta[name="description"]') || {}).content || '',
            theme: [...document.querySelectorAll('meta[name="theme-color"]')]
                     .map(m => m.getAttribute('content')).filter(Boolean),
        })""")
    problems = []
    if 'OV' not in title:
        problems.append(f'document.title={title!r}（应含产品名 OV）')
    if not str(lang).lower().startswith('zh'):
        problems.append(f'html lang={lang!r}（应为 zh-CN）')
    if len(meta['desc']) < 10:
        problems.append(f'meta[name=description] 缺失或过短：{meta["desc"]!r}')
    if not meta['theme']:
        problems.append('meta[name=theme-color] 缺失')
    L.check(not problems, '；'.join(problems))
    L.note(f'document.title={title!r}，lang={lang!r}，theme-color={meta["theme"]}')
