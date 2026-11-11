"""Lead 独立复核（v2）：真实鼠标点击复现可疑缺陷，留截图作证据。

跑法：
    python tests/manual/verify_defects.py                 # 源码版 8010
    $env:OV_BASE="http://127.0.0.1:8000"; python tests/manual/verify_defects.py   # 打包版

原则：每条探针只用 UI 交互（点击 / 键入 / 上传 / 刷新），不直接调接口；
toast 只统计「本次操作之后新出现的」文案，避免读到上一步的残留。
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8010").rstrip("/")
ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "tests" / ".artifacts" / "manual"
SAMPLES = ROOT / "backend" / "data" / "samples"

results: list[dict] = []


def shot(page, name: str) -> str:
    ART.mkdir(parents=True, exist_ok=True)
    p = ART / f"{name}.png"
    page.screenshot(path=str(p), full_page=False)
    return "tests/.artifacts/manual/" + p.name


def record(pid, title, expect, actual, ok, evidence=None, note=""):
    results.append({"id": pid, "title": title, "expect": expect, "actual": actual,
                    "verdict": "PASS" if ok else "FAIL", "evidence": evidence or [], "note": note})
    print(f"[{'PASS' if ok else 'FAIL'}] {pid} {title}\n      期望: {expect}\n      实际: {actual}")


def nav(page, label: str):
    page.locator("nav button").filter(has_text=label).first.click()
    page.wait_for_timeout(320)


def toasts(page) -> set[str]:
    return {t.inner_text().strip() for t in page.locator("[data-sonner-toast]").all()}


def act_and_collect_toast(page, action, timeout=10.0) -> str:
    """执行操作，返回操作之后新出现的全部 toast 文案（用 ' || ' 连接）。"""
    before = toasts(page)
    action()
    end = time.time() + timeout
    while time.time() < end:
        new = toasts(page) - before
        if new:
            # 等 200ms 收集可能连续弹出的多条
            page.wait_for_timeout(300)
            return " || ".join(sorted(toasts(page) - before))
        page.wait_for_timeout(120)
    return ""


def main() -> int:
    page_errors: list[str] = []
    console_errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        page.on("pageerror", lambda e: page_errors.append(str(e)[:300]))
        page.on("console", lambda m: console_errors.append(m.text[:200])
                if m.type == "error" and "Failed to load resource" not in m.text else None)
        page.goto(BASE + "/", wait_until="networkidle", timeout=30000)

        # ---------- T-01 文档标题 ----------
        title = page.title()
        ev = shot(page, "01-title")
        record("T-01", "浏览器标签/任务栏标题", "应为产品名（含 OV 双层 PDF）",
               f"title={title!r}", "OV" in title or "PDF" in title, [ev],
               "frontend/index.html 仍是 Vite 模板默认 <title>frontend</title>，lang=en")

        # ---------- T-02 六页签点击 ----------
        heads = {}
        for label in ["分件", "转换", "任务", "结果", "设置", "帮助"]:
            nav(page, label)
            heads[label] = page.locator("header").first.inner_text().replace("\n", " ")[:60]
            shot(page, f"02-nav-{label}")
        record("T-02", "六页签逐个点击均能切换且标题正确", "每页有内容、标题在 header 里",
               json.dumps(heads, ensure_ascii=False)[:300], all(v.strip() for v in heads.values()),
               [f"tests/.artifacts/manual/02-nav-{k}.png" for k in heads])

        # ---------- T-03 设置页默认值是否真的传给分件页 ----------
        nav(page, "设置")
        pat = page.locator('input[placeholder="{file_no}_{title}"]').first
        pat.fill("TEST_{file_no}")
        pat.blur()
        page.wait_for_timeout(250)
        nav(page, "分件")
        page.get_by_role("button", name="分件合并", exact=True).click()
        page.wait_for_timeout(400)
        split_pat = page.locator("input.cell-input.w-44").first.input_value()
        ev = shot(page, "03-pref-not-applied")
        record("T-03", "设置页「默认命名模板」应被分件合并页读取", "分件页命名框 = TEST_{file_no}",
               f"分件页命名框 = {split_pat!r}", split_pat == "TEST_{file_no}", [ev],
               "SplitPage.DEFAULT_EXTRA 硬编码；全仓 grep 显示 PREF.namePattern/layout/mergeVolume 只写不读")

        # ---------- T-04 扫描不存在目录 → 伪造演示数据 ----------
        nav(page, "分件")
        page.get_by_role("button", name="直接合并", exact=True).click()
        src = page.locator("input.cell-input.w-96").first
        src.fill("D:\\__不存在的测试目录_xyz__")
        src.press("Enter")
        page.wait_for_timeout(2500)
        fake = page.get_by_text("演示数据", exact=True).count() > 0
        hint = page.locator("span.text-muted-foreground.num").first.inner_text() if page.locator(
            "span.text-muted-foreground.num").count() else ""
        start = page.get_by_role("button", name="开始", exact=True)
        ev = shot(page, "04-fake-scan")
        record("T-04", "扫描不存在的目录：应报错且清单保持为空", "错误提示 + 0 页",
               f"演示数据徽标={fake}，摘要={hint!r}，开始可点={start.is_enabled()}",
               (not fake) and ("0 页" in hint), [ev],
               "SplitPage.scanFolder 的 catch 调 mockScan() 造 3 卷/12 文件/36 页假数据")

        # ---------- T-04b 假数据下点「开始」 ----------
        if start.is_enabled():
            t = act_and_collect_toast(page, lambda: start.click(), 12)
            ev = shot(page, "05-fake-submit")
            record("T-04b", "假数据清单点「开始」", "前端应拦住 / 后端应回 400 可读错误",
                   f"toast={t[:160]!r}", "400" in t and "500" not in t, [ev],
                   "POST /api/tasks 的 _scan_entries 没有包 try，FileNotFoundError 直接 500")

        # ---------- T-05 预览（真·坏路径） ----------
        pre = page.get_by_role("button", name="预览", exact=True)
        if pre.is_enabled():
            t = act_and_collect_toast(page, lambda: pre.click(), 10)
            ev = shot(page, "06-preview-mislead")
            record("T-05", "坏路径点「预览」", "提示「目录不存在」类可读错误",
                   f"toast={t[:200]!r}",
                   ("不存在" in t or "目录" in t) and "接口未就绪" not in t, [ev],
                   "runPreview 把任何失败都说成「预览接口未就绪…表格显示本地推导结果」；"
                   "POST /api/tasks/preview 也在 _scan_entries 上抛 500")

        # ---------- T-10 「暂停」的语义 ----------
        nav(page, "转换")
        page.locator("input[type=file][accept]").first.set_input_files(
            [str(SAMPLES / "sample_multi.tiff"), str(SAMPLES / "sample1.png")]
        )
        page.wait_for_timeout(1800)
        begin = page.get_by_role("button", name="开始转换", exact=True)
        begin.click()
        page.wait_for_timeout(400)
        pause = page.get_by_role("button", name="暂停", exact=True)
        if pause.count() and pause.first.is_enabled():
            t = act_and_collect_toast(page, lambda: pause.first.click(), 10)
            page.wait_for_timeout(2500)
            body_txt = page.inner_text("body")
            cancelled = "已取消" in body_txt
            ev = shot(page, "07-pause-semantics")
            resume = page.get_by_role("button", name="继续", exact=True).count()
            record("T-10", "点「暂停」的语义", "可恢复（有「继续」）或按钮直接叫「取消」并二次确认",
                   f"toast={t[:120]!r}，任务状态出现「已取消」={cancelled}，页面上「继续」按钮数={resume}",
                   resume > 0, [ev],
                   "暂停= pipeline.cancelled 不可恢复，且无二次确认；批量跑 200 页时误点即整批作废")
        else:
            record("T-10", "点「暂停」的语义", "可以点到暂停按钮", "暂停按钮不可用（任务已结束）", False, [])

        # ---------- T-11 小窗口布局 ----------
        page.set_viewport_size({"width": 1024, "height": 768})
        page.wait_for_timeout(500)
        ev = shot(page, "08-1024x768-split")
        nav(page, "分件")
        page.wait_for_timeout(400)
        shot(page, "08b-1024x768-split")
        overflow = page.evaluate(
            "() => { const b = document.body; return {sw: b.scrollWidth, cw: b.clientWidth}; }"
        )
        record("T-11", "1024×768 下不出横向滚动条", "scrollWidth <= clientWidth",
               str(overflow), overflow["sw"] <= overflow["cw"] + 1, [ev])

        # ---------- T-12 刷新后状态是否还在 ----------
        page.set_viewport_size({"width": 1440, "height": 900})
        nav(page, "任务")
        page.wait_for_timeout(600)
        before_rows = page.locator("table tbody tr").count()
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(1200)
        nav(page, "任务")
        page.wait_for_timeout(800)
        after_rows = page.locator("table tbody tr").count()
        ev = shot(page, "09-reload-tasks")
        record("T-12", "F5 刷新后任务记录仍在", "刷新前后行数一致",
               f"刷新前 {before_rows} 行 / 刷新后 {after_rows} 行", after_rows == before_rows, [ev])

        # ---------- T-13 非法类型上传 ----------
        nav(page, "转换")
        bad = ART / "_tmp.txt"
        ART.mkdir(parents=True, exist_ok=True)
        bad.write_text("hello", encoding="utf-8")
        t = act_and_collect_toast(
            page, lambda: page.locator("input[type=file][accept]").first.set_input_files(str(bad)), 8
        )
        ev = shot(page, "10-badfile")
        record("T-13", "上传 .txt 非法类型", "提示仅支持图像/PDF",
               f"toast={t[:120]!r}", "不支持" in t, [ev])

        # ---------- T-14 结果页预览 ----------
        nav(page, "结果")
        page.wait_for_timeout(900)
        body = page.inner_text("body")
        imgs = page.locator("img").count()
        ev = shot(page, "11-results")
        record("T-14", "结果页能预览已完成的输出", "左树有批次 + 右侧有预览图",
               f"'输出文件'出现={'输出文件' in body}，img 数={imgs}", "输出文件" in body and imgs > 0, [ev])

        browser.close()

    record("T-15", "全程无 JS 运行时异常", "pageerror=0 且非网络类 console.error=0",
           f"pageerror={page_errors[:2]}；console.error={console_errors[:3]}",
           not page_errors and not console_errors, [])

    ART.mkdir(parents=True, exist_ok=True)
    out = ART / "probes.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    bad = [r for r in results if r["verdict"] == "FAIL"]
    print(f"\n== 探针汇总：{len(results) - len(bad)} 通过 / {len(bad)} 失败 ==")
    for r in bad:
        print(f"  FAIL {r['id']} {r['title']} → {r['actual'][:140]}")
    print(f"明细: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
