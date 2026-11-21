# -*- coding: utf-8 -*-
"""OV 双层 PDF 转换器 · 工作台 UI 验收公共库（Playwright 1.64 + 系统 Edge + ovDesktop 桥 mock）。

设计要点
--------
* 所有断言基于 **文案 / DOM 状态**，不做像素比对（密集表格布局会随字体略有浮动）。
* 每次点击都配「等待 + 断言」，失败自动截图并保存 console / network 证据。
* 单用例硬超时 120s：超时由看门狗关掉当前页面，随后重建页面继续后面的用例。
* 截图统一落在 ``tests/.artifacts/ui/<场景>/NN-*.png``。

本文件不修改 frontend / backend 源码，只做黑盒驱动。
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Download,
    Locator,
    Page,
    TimeoutError as PWTimeoutError,
    sync_playwright,
)

# ---------------------------------------------------------------- 路径与环境

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / 'tests' / '.artifacts' / 'ui'
OUT_ROOT = ROOT / 'tests' / '.artifacts' / 'out'
SAMPLES = ROOT / 'backend' / 'data' / 'samples'
ARCHIVE = SAMPLES / 'archive'
BASE_URL = 'http://127.0.0.1:8010'

VIEWPORT = {'width': 1440, 'height': 900}
VIEWPORT_SMALL = {'width': 1024, 'height': 768}

STEP_TIMEOUT = 12_000
CASE_TIMEOUT = 120

#: 页签定义：key, 侧栏文字, 侧栏 title, 顶栏标题
NAV_ITEMS = [
    ('split', '分件合并', '分件合并（档案）', '分件合并'),
    ('convert', '通用转换', '通用格式互转', '通用转换'),
    ('tasks', '任务中心', '队列与历史', '任务中心'),
    ('results', '输出文件', '队列与历史', '任务中心'),
    ('settings', '设置', '输出与默认参数', '设置'),
    ('help', '使用帮助', '使用说明', '使用帮助'),
]
NAV_TITLE = {k: t for k, _l, _ti, t in NAV_ITEMS}
NAV_LABEL = {k: l for k, l, _ti, _t in NAV_ITEMS}
NAV_RAIL_TITLE = {k: ti for k, _l, ti, _t in NAV_ITEMS}

SAMPLE_PNG = [SAMPLES / 'sample1.png', SAMPLES / 'sample2.png']
SAMPLE_MULTI = SAMPLES / 'sample_multi.tiff'

#: Electron 桥 mock：产品只跑在 Electron 工作台里（preload 注入 window.ovDesktop），
#: UI 验收在纯浏览器里驱动同一前端，因此注入等价桥面。pickFolder 的返回值由用例经
#: ``window.__ovPickFolder`` 设定（见 pick_src），默认 '' = 用户取消对话框。
_BRIDGE_JS = """
window.__ovPickFolder = '';
Object.defineProperty(window, 'ovDesktop', { configurable: true, value: Object.freeze({
  pickFolder: (initial) => Promise.resolve(window.__ovPickFolder || ''),
  getInfo: () => Promise.resolve(
    { mode: 'electron', version: 'ui-验收', platform: 'win32', packaged: false,
      dataDir: '', logDir: '', mainLogDir: '' }),
  loadPreferences: () => ({ local: {}, session: {} }),
  savePreferences: () => true,
}) });
"""


# ---------------------------------------------------------------- 用例登记

@dataclass
class Case:
    id: str
    title: str
    steps: str
    expect: str
    fn: Callable[['App'], None]


CASES: list[Case] = []


def reset_cases() -> None:
    CASES.clear()


def case(cid: str, title: str, steps: str, expect: str):
    """把一个用例函数登记进当前模块。"""

    def deco(fn):
        CASES.append(Case(cid, title, steps, expect, fn))
        return fn

    return deco


@dataclass
class CaseRec:
    id: str
    title: str
    steps: str
    expect: str
    status: str = 'pass'          # pass | fail | timeout | skip
    actual: str = ''
    error: str = ''
    shots: list[str] = field(default_factory=list)
    console: list[str] = field(default_factory=list)
    net: list[str] = field(default_factory=list)
    duration: float = 0.0


CURRENT: CaseRec | None = None


def note(text: str) -> None:
    """给当前用例追加一条「实际」说明。"""
    if CURRENT is None:
        return
    CURRENT.actual = f'{CURRENT.actual}；{text}' if CURRENT.actual else text


class CheckFail(AssertionError):
    pass


def check(cond: object, msg: str) -> None:
    if not cond:
        raise CheckFail(msg)


def eq(actual: object, expected: object, label: str) -> None:
    if actual != expected:
        raise CheckFail(f'{label}：期望 {expected!r}，实际 {actual!r}')


def has_text(haystack: str, needle: str, label: str) -> None:
    if needle not in haystack:
        raise CheckFail(f'{label}：期望包含 {needle!r}，实际 {haystack!r}')


def not_has_text(haystack: str, needle: str, label: str) -> None:
    if needle in haystack:
        raise CheckFail(f'{label}：不应包含 {needle!r}，实际 {haystack!r}')


# ---------------------------------------------------------------- 采集器

@dataclass
class Event:
    kind: str
    text: str


class Collector:
    """console / pageerror / 网络响应采集器（跨页面重建保留）。"""

    def __init__(self) -> None:
        self.console: list[Event] = []
        self.pageerrors: list[Event] = []
        self.bad: list[Event] = []          # 4xx / 5xx
        self.requests: list[Event] = []     # 关键请求（任务提交等）

    def reset(self) -> None:
        self.console.clear()
        self.pageerrors.clear()
        self.bad.clear()
        self.requests.clear()

    def attach(self, page: Page) -> None:
        page.on('console', self._on_console)
        page.on('pageerror', self._on_pageerror)
        page.on('response', self._on_response)
        page.on('request', self._on_request)

    def _on_console(self, msg) -> None:  # noqa: ANN001 - playwright 类型
        if msg.type in ('error', 'warning'):
            self.console.append(Event(msg.type, msg.text))

    def _on_pageerror(self, err) -> None:  # noqa: ANN001
        self.pageerrors.append(Event('pageerror', str(err)))

    def _on_response(self, resp) -> None:  # noqa: ANN001
        try:
            status = resp.status
        except Exception:  # pragma: no cover - 关闭瞬间
            return
        if status >= 400:
            self.bad.append(Event(str(status), f'{status} {resp.request.method} {resp.url}'))

    def _on_request(self, req) -> None:  # noqa: ANN001
        if req.method in ('POST', 'DELETE') and '/api/' in req.url:
            self.requests.append(Event(req.method, f'{req.method} {req.url}'))

    # -- 断言辅助 --
    def errors(self) -> list[str]:
        out = [f'console.{e.kind}: {e.text}' for e in self.console if e.kind == 'error']
        out += [e.text for e in self.pageerrors]
        return out

    def bad_responses(self, allow: Iterable[str] = ()) -> list[str]:
        allow_pat = [re.compile(a) for a in allow]
        out = []
        for e in self.bad:
            if any(p.search(e.text) for p in allow_pat):
                continue
            out.append(e.text)
        return out


# ---------------------------------------------------------------- 应用驱动

class App:
    """一个场景一个浏览器上下文；用例之间共享页面状态。"""

    def __init__(self, scene: str, viewport: dict | None = None, headed: bool = False) -> None:
        self.scene = scene
        self.viewport = dict(viewport or VIEWPORT)
        self.headed = headed
        self.collector = Collector()
        self.results: list[CaseRec] = []
        self._n = 0
        self._pw = None
        self.browser: Browser | None = None
        self.ctx: BrowserContext | None = None
        self.page: Page | None = None
        self._crashed = False
        (ART / scene).mkdir(parents=True, exist_ok=True)

    # -- 生命周期 --
    def __enter__(self) -> 'App':
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(channel='msedge', headless=not self.headed)
        self._new_context()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        try:
            if self.ctx is not None:
                self.ctx.close()
        finally:
            if self.browser is not None:
                self.browser.close()
            if self._pw is not None:
                self._pw.stop()

    def _new_context(self) -> None:
        assert self.browser is not None
        self.ctx = self.browser.new_context(
            viewport=self.viewport,
            locale='zh-CN',
            accept_downloads=True,
            device_scale_factor=1,
        )
        self.ctx.set_default_timeout(STEP_TIMEOUT)
        self.ctx.set_default_navigation_timeout(25_000)
        self.ctx.add_init_script(_BRIDGE_JS)
        self.page = self.ctx.new_page()
        self.collector.attach(self.page)
        self.open()

    def open(self) -> None:
        assert self.page is not None
        self.page.goto(f'{BASE_URL}/', wait_until='networkidle')
        self.page.wait_for_selector('nav button', timeout=STEP_TIMEOUT)
        self.page.wait_for_timeout(300)

    def reopen_after_crash(self) -> None:
        """看门狗关页面后重建：换新页面（同上下文，保留 localStorage）。"""
        if self.ctx is None:
            return
        self.ctx.set_default_timeout(STEP_TIMEOUT)
        self.ctx.set_default_navigation_timeout(25_000)
        self.page = self.ctx.new_page()
        self.collector.attach(self.page)
        self.open()
        self._crashed = False

    def resize(self, width: int, height: int) -> None:
        assert self.page is not None
        self.viewport = {'width': width, 'height': height}
        self.page.set_viewport_size(self.viewport)
        self.page.wait_for_timeout(300)

    # -- 证据 --
    def shot(self, slug: str, full: bool = False) -> str:
        assert self.page is not None
        self._n += 1
        safe = re.sub(r'[^\w\u4e00-\u9fff.-]+', '-', slug).strip('-')
        rel = f'{self.scene}/{self._n:02d}-{safe}.png'
        path = ART / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=full)
        if CURRENT is not None:
            CURRENT.shots.append(rel)
        return rel

    # -- 导航 --
    def nav(self, key: str) -> None:
        assert self.page is not None
        assert key in NAV_RAIL_TITLE, f'未知页签 {key}'
        self.page.click(f'nav[aria-label="功能导航"] button[title="{NAV_RAIL_TITLE[key]}"]')
        if key in ('tasks', 'results'):
            self.page.get_by_role('tab', name='任务队列' if key == 'tasks' else '输出文件', exact=True).click()
        self.page.wait_for_timeout(200)
        self.assert_active(key)

    def assert_active(self, key: str) -> None:
        """高亮判定：激活按钮内部有 2px 主色竖条 ``span.bg-primary``。"""
        assert self.page is not None
        active = self.page.evaluate(
            """(t) => {
                const b = [...document.querySelectorAll('nav button')]
                  .find(e => e.getAttribute('title') === t);
                if (!b) return null;
                return {bar: !!b.querySelector('span.bg-primary'),
                        current: b.getAttribute('aria-current')};
            }""",
            NAV_RAIL_TITLE[key],
        )
        check(active is not None, f'找不到页签按钮 {NAV_RAIL_TITLE[key]}')
        check(active['bar'] and active['current'] == 'page', f'页签「{NAV_LABEL[key]}」未显示当前页面（{active}）')

    def header_text(self) -> str:
        assert self.page is not None
        return self.page.inner_text('header')

    def assert_header(self, key: str) -> None:
        txt = self.header_text()
        has_text(txt, NAV_TITLE[key], '顶栏标题')

    def assert_connection(self) -> None:
        assert self.page is not None
        ok = self.page.locator('header span[title="实时连接正常"]')
        check(ok.count() == 1, '顶栏没有「实时连接正常」指示')
        has_text(ok.first.inner_text(), '已连接', '连接指示文案')

    def assert_statusbar(self) -> None:
        assert self.page is not None
        txt = self.page.get_by_test_id('app-statusbar').inner_text()
        for needle in ('吞吐', 'CPU', '累计', '输出：'):
            has_text(txt, needle, '状态栏')

    # -- 证据断言 --
    def assert_clean(self, label: str, allow_net: Iterable[str] = ()) -> None:
        errs = self.collector.errors()
        if errs:
            raise CheckFail(f'{label}：捕获 console/pageerror：\n' + '\n'.join(errs))
        bads = self.collector.bad_responses(allow_net)
        if bads:
            raise CheckFail(f'{label}：捕获 4xx/5xx 响应：\n' + '\n'.join(bads))

    # -- 看门狗 --
    def guard(self, seconds: int = CASE_TIMEOUT):
        return _Guard(self, seconds)


class _Guard:
    def __init__(self, app: App, seconds: int) -> None:
        self.app = app
        self.seconds = seconds
        self.fired = False
        self._timer: threading.Timer | None = None

    def _fire(self) -> None:
        self.fired = True
        app = self.app
        app._crashed = True
        try:
            if app.page is not None:
                app.page.close()
        except Exception:  # pragma: no cover
            pass

    def __enter__(self) -> '_Guard':
        self._timer = threading.Timer(self.seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        if self._timer is not None:
            self._timer.cancel()


# ---------------------------------------------------------------- 页面通用助手

def toast(page: Page, contains: str, kind: str | None = None, timeout: int = 8_000) -> str:
    """等待 toast 出现并返回其文本；kind 校验 data-type。"""
    loc = page.locator('[data-sonner-toast]').filter(has_text=contains).first
    try:
        loc.wait_for(state='visible', timeout=timeout)
    except PWTimeoutError:
        seen = page.eval_on_selector_all(
            '[data-sonner-toast]',
            "els => els.map(e => (e.getAttribute('data-type') || '?') + ':' + e.innerText.trim())",
        )
        raise CheckFail(f'未出现包含「{contains}」的 toast；当前 toast={seen}')
    text = loc.inner_text()
    if kind is not None:
        got = loc.get_attribute('data-type')
        eq(got, kind, f'toast「{contains}」类型')
    return text


def wait_toast_gone(page: Page, contains: str, timeout: int = 12_000) -> None:
    page.locator('[data-sonner-toast]').filter(has_text=contains).first.wait_for(
        state='hidden', timeout=timeout)


def section(page: Page, title: str) -> Locator:
    return page.locator(f'section:has(.sec-title:text-is("{title}"))')


def section_rows(page: Page, title: str) -> Locator:
    return section(page, title).locator('table.dt tbody tr')


def section_text(page: Page, title: str) -> str:
    return section(page, title).inner_text()


def open_section(page: Page, title: str, want: bool = True) -> None:
    """展开（默认）或收起可折叠分区：点段头切换；非折叠分区直接返回。"""
    sec = section(page, title).first
    if sec.count() == 0:
        return
    state = sec.get_attribute('data-state')
    if state is None or (state == 'open') == want:
        return
    sec.get_by_role('button', name=re.compile('^' + re.escape(title))).click()
    page.wait_for_timeout(250)
    after = sec.get_attribute('data-state')
    eq(after, 'open' if want else 'closed', f'分区「{title}」切换后状态')


def footer_task_id(page: Page, timeout: int = 15_000) -> str:
    """从分件/转换页底部状态栏的「任务 <id> · <状态>」行取当前任务 id。"""
    bar = page.locator('main [data-slot="page-footer"]')
    deadline = time.time() + timeout / 1000
    last = ''
    while time.time() < deadline:
        last = bar.inner_text()
        m = re.search(r'([0-9a-f]{12}) ·', last)
        if m:
            return m.group(1)
        time.sleep(0.15)
    raise CheckFail(f'底部状态栏没有「任务 id · 状态」行，最后文本 {last!r}')


def row_action(row: Locator, kind: str) -> Locator:
    """任务行内危险操作（取消/移除）的按钮定位：同时匹配确认前与确认态两种 title。"""
    titles = {
        'cancel': ('取消任务', '再点一次确认取消'),
        'remove': ('从列表移除', '再点一次确认移除'),
    }[kind]
    return row.locator(f'button[title^="{titles[0]}"], button[title^="{titles[1]}"]').first


def confirm_click(btn: Locator) -> None:
    """行内二次确认操作：4 秒窗口内连点两次才真正执行（与「停止」同款交互）。"""
    btn.click()
    btn.click(timeout=4_000)


def dtable_rows(page: Page) -> Locator:
    """当前页第一个密集表格的数据行（任务页 / 结果页用）。"""
    return page.locator('main table.dt tbody tr')


def click_text(page: Page, text: str, root: Locator | None = None) -> None:
    """点击可见的 button / a / div（按字面文案）。"""
    scope = root if root is not None else page.locator('main')
    loc = scope.get_by_text(text, exact=True).first
    loc.wait_for(state='visible')
    loc.click()


def button(root: Locator | Page, text: str, exact: bool = True) -> Locator:
    scope = root.locator('main') if isinstance(root, Page) else root
    loc = scope.locator('button').filter(has_text=re.compile(f'^{re.escape(text)}$' if exact else re.escape(text)))
    return loc.first


def sample_dir(scene: str, names: list) -> Path:
    """在证据目录里拼一个只含指定样张的源目录，返回绝对路径（给桥 mock 选用）。"""
    d = ART / scene / 'src'
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        shutil.copyfile(SAMPLES / n, d / n)
    return d


def pick_src(app, folder, wait: str | None = '扫描完成') -> None:
    """Electron 桥路径选源目录：设定 mock 返回值 → 点「选择原图像存储文件夹」。

    wait 给定时等待扫描成功 toast；预期扫描失败 / 目录为空时传 None，由调用方自行断言。
    """
    page = app.page
    assert page is not None
    page.evaluate('p => { window.__ovPickFolder = p }', str(folder))
    page.get_by_role('button', name='选择原图像存储文件夹').click()
    if wait:
        toast(page, wait, kind='success', timeout=20_000)


def pick_select(page: Page, trigger: Locator, option_text: str) -> None:
    """base-ui Select：点触发器 → 点 option → 断言触发器显示新标签。"""
    before = trigger.inner_text().strip()
    trigger.click()
    popup = page.locator('[data-slot="select-content"]:visible')
    popup.first.wait_for(state='visible')
    opt = page.locator('[data-slot="select-item"]:visible').filter(
        has_text=re.compile(f'^{re.escape(option_text)}$'))
    opt.first.wait_for(state='visible')
    opt.first.click()
    # 退出动画期间弹层可能仍在 DOM，只等它不可见即可（不必等 detached）
    try:
        popup.first.wait_for(state='hidden', timeout=3_000)
    except PWTimeoutError:  # pragma: no cover - 个别浏览器版本保留节点
        pass
    after = trigger.inner_text().strip()
    eq(after, option_text, f'下拉框「{before}」选择后显示值')


def download(page: Page, trigger: Locator, dest: Path, timeout: int = 30_000) -> Path:
    trigger.wait_for(state='visible')
    with page.expect_download(timeout=timeout) as info:
        trigger.click()
    dl: Download = info.value
    dest.parent.mkdir(parents=True, exist_ok=True)
    dl.save_as(str(dest))
    return dest


def xlsx_ok(path: Path) -> bool:
    """xlsx 是 zip：前两字节 PK。"""
    if not path.exists() or path.stat().st_size < 1024:
        return False
    return path.read_bytes()[:2] == b'PK'


def wait_text(loc: Locator, needle: str, label: str, timeout: int = 12_000) -> None:
    """轮询元素文本直到包含 needle（用于异步回填）。"""
    deadline = time.time() + timeout / 1000
    last = ''
    while time.time() < deadline:
        try:
            last = loc.inner_text()
        except Exception:  # pragma: no cover - 元素瞬间不在
            last = ''
        if needle in last:
            return
        time.sleep(0.2)
    raise CheckFail(f'{label}：等待文本 {needle!r} 超时，最后文本 {last!r}')


def wait_gone(loc: Locator, label: str, timeout: int = 15_000) -> None:
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        if loc.count() == 0:
            return
        time.sleep(0.2)
    raise CheckFail(f'{label}：等待元素消失超时')


def wait_count(loc: Locator, expected: int, label: str, timeout: int = 12_000) -> None:
    deadline = time.time() + timeout / 1000
    got = -1
    while time.time() < deadline:
        got = loc.count()
        if got == expected:
            return
        time.sleep(0.2)
    raise CheckFail(f'{label}：期望 {expected} 个，实际 {got} 个')


# ---------------------------------------------------------------- 业务助手

def goto_tab(page: Page, key: str) -> None:
    page.click(f'nav button[title="{NAV_RAIL_TITLE[key]}"]')
    page.wait_for_timeout(200)


def task_row(page: Page, tid: str) -> Locator:
    """任务页里定位某任务行：# 单元格 title 以 ``<tid> ·`` 开头。"""
    return page.locator(f'main table.dt tbody tr:has(td[title^="{tid} "])')


def task_status(page: Page, tid: str) -> str:
    row = task_row(page, tid)
    if row.count() == 0:
        return ''
    return row.locator('td').nth(2).inner_text().strip()


def wait_task_status(page: Page, tid: str, wanted: Iterable[str], timeout: int = 90_000) -> str:
    """轮询任务页状态徽标，返回命中值；同时记录观察到的状态序列。"""
    wanted_set = set(wanted)
    seen: list[str] = []
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        st = task_status(page, tid)
        if st and (not seen or seen[-1] != st):
            seen.append(st)
        if st in wanted_set:
            note(f'状态序列 {">".join(seen)}')
            return st
        time.sleep(0.25)
    raise CheckFail(f'任务 {tid} 等待状态 {sorted(wanted_set)} 超时，观察到 {seen}')


def wait_for_files(paths: Iterable[Path], timeout: int = 30_000) -> list[Path]:
    paths = list(paths)
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        if all(p.exists() and p.stat().st_size > 0 for p in paths):
            return paths
        time.sleep(0.2)
    raise CheckFail('等待输出文件落盘超时：' + ', '.join(f'{p.name} exists={p.exists()}' for p in paths))


def wait_new_task_id(page: Page, timeout: int = 20_000) -> str:
    """从任务页第一行的 # 单元格 title 取最新任务 id。"""
    row = page.locator('main table.dt tbody tr').first
    row.wait_for(state='visible', timeout=timeout)
    title = row.locator('td').first.get_attribute('title') or ''
    tid = title.split(' ')[0].strip()
    check(bool(tid), f'无法从行 title 解析任务 id：{title!r}')
    return tid


def latest_task_id_from_dom(page: Page) -> str:
    return wait_new_task_id(page, timeout=3_000)


def run_case(app: App, c: Case) -> CaseRec:
    """执行一个用例：登记、超时看门狗、失败截图与证据收集。"""
    global CURRENT
    rec = CaseRec(id=c.id, title=c.title, steps=c.steps, expect=c.expect)
    CURRENT = rec
    app.collector.reset()
    t0 = time.time()
    try:
        with app.guard(CASE_TIMEOUT) as g:
            c.fn(app)
        if g.fired:
            rec.status = 'timeout'
            rec.error = f'用例超过 {CASE_TIMEOUT}s 被看门狗中断'
            app.shot(f'fail-{c.id}-timeout')
        else:
            rec.status = 'pass'
            if not rec.actual:
                rec.actual = '与期望一致'
    except (CheckFail, AssertionError) as e:
        rec.status = 'fail'
        rec.error = str(e)
        try:
            app.shot(f'fail-{c.id}')
        except Exception:  # pragma: no cover - 页面已关
            pass
    except PWTimeoutError as e:
        rec.status = 'fail'
        msg = getattr(e, 'message', str(e)) or str(e)
        rec.error = '等待超时：' + chr(10).join(msg.splitlines()[:8])
        try:
            app.shot(f'fail-{c.id}-timeout')
        except Exception:  # pragma: no cover
            pass
    except Exception as e:  # noqa: BLE001 - 记录意外异常
        rec.status = 'fail'
        rec.error = f'{type(e).__name__}: {e}'
        rec.console.append(traceback.format_exc(limit=3))
        try:
            app.shot(f'fail-{c.id}-error')
        except Exception:  # pragma: no cover
            pass
    finally:
        rec.duration = round(time.time() - t0, 2)
        rec.console.extend(app.collector.errors())
        rec.net.extend(app.collector.bad_responses())
        rec.console = list(dict.fromkeys(rec.console))
        rec.net = list(dict.fromkeys(rec.net))
        app.results.append(rec)
        CURRENT = None
        if app._crashed:
            try:
                app.reopen_after_crash()
            except Exception:  # pragma: no cover
                pass
    return rec


def dump_json(data: object, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def api_json(path: str, method: str = 'GET', body: dict | None = None):
    """只用于「回读校验」（例如确认输出目录真的落库），交互一律走真实点击。"""
    import urllib.request

    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        BASE_URL + path, data=data, method=method,
        headers={'Content-Type': 'application/json'} if data else {})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())
