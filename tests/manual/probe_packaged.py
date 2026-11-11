r"""对「打包版 exe（默认 8000 端口）」做只读探针：不建任务、不写盘、不打开资源管理器。

目的：确认源码版发现的问题在**实际分发的安装包里同样存在**。
前置：先启动打包版（约 `release\green\OV双层PDF转换器\OV双层PDF转换器.exe`），再运行本脚本。
    python tests/manual/probe_packaged.py [BASE]
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "tests" / ".artifacts" / "manual"


def main() -> int:
    ART.mkdir(parents=True, exist_ok=True)
    out: list[str] = []
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        pg = b.new_context(viewport={"width": 1440, "height": 900}).new_page()
        errs: list[str] = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
        pg.goto(BASE + "/", wait_until="networkidle", timeout=30000)

        out.append(f"title = {pg.title()!r}")
        out.append(f"html lang = {pg.get_attribute('html', 'lang')!r}")
        out.append(f"asset bundle = {pg.evaluate('() => [...document.scripts].map(s=>s.src).join(\",\")')}")

        # 设置页写默认命名模板
        pg.locator("nav button").filter(has_text="设置").first.click()
        pg.wait_for_timeout(400)
        pat = pg.locator('input[placeholder="{file_no}_{title}"]').first
        pat.fill("PKG_{file_no}")
        pat.blur()
        # 分件合并页读
        pg.locator("nav button").filter(has_text="分件").first.click()
        pg.wait_for_timeout(400)
        pg.get_by_role("button", name="分件合并", exact=True).click()
        pg.wait_for_timeout(500)
        out.append(f"分件页命名框（设置页设为 PKG_{{file_no}}）= {pg.locator('input.cell-input.w-44').first.input_value()!r}")

        # 坏路径扫描
        pg.get_by_role("button", name="直接合并", exact=True).click()
        src = pg.locator("input.cell-input.w-96").first
        src.fill("D:\\__pkg_probe_missing__")
        src.press("Enter")
        pg.wait_for_timeout(2500)
        fake = pg.get_by_text("演示数据", exact=True).count() > 0
        out.append(f"坏路径后出现「演示数据」徽标 = {fake}")
        pg.screenshot(path=str(ART / "pkg-01-fake-scan.png"))

        # 预览按钮（不建任务）
        pre = pg.get_by_role("button", name="预览", exact=True)
        if pre.is_enabled():
            before = {t.inner_text().strip() for t in pg.locator("[data-sonner-toast]").all()}
            pre.click()
            pg.wait_for_timeout(3000)
            new = {t.inner_text().strip() for t in pg.locator("[data-sonner-toast]").all()} - before
            out.append(f"预览 toast = {list(new)[:2]}")
        out.append(f"pageerror = {errs[:3]}")
        b.close()

    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
