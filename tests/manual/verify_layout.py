"""Lead 复核（布局/文案类）：用点击 + DOM 度量验证表格列对齐、下拉中文化、批次命名可读性。

    python tests/manual/verify_layout.py        # 默认 8010
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8010"
ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "tests" / ".artifacts" / "manual"
results: list[dict] = []


def record(pid, title, expect, actual, ok, ev=""):
    results.append({"id": pid, "title": title, "expect": expect, "actual": actual,
                    "verdict": "PASS" if ok else "FAIL", "evidence": ev})
    print(f"[{'PASS' if ok else 'FAIL'}] {pid} {title}\n      期望: {expect}\n      实际: {actual}")


def main() -> int:
    ART.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        pg = b.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True).new_page()
        pg.goto(BASE + "/", wait_until="networkidle")
        pg.locator("nav button").filter(has_text="分件").first.click()
        pg.wait_for_timeout(300)
        pg.get_by_role("button", name="分件合并", exact=True).click()
        pg.wait_for_timeout(300)
        with pg.expect_download() as dl:
            pg.click('a[href="/api/sheet/template"]')
        tpl = ART / "_tpl.xlsx"
        dl.value.save_as(str(tpl))
        pg.set_input_files('input[accept=".xlsx,.xls"]', str(tpl))
        pg.wait_for_timeout(1600)
        pg.screenshot(path=str(ART / "20-sheet-after-import.png"))

        # L1 表头与单元格顺序一致
        info = pg.evaluate("""() => {
          const t = [...document.querySelectorAll('table')].find(x => x.querySelector('input[data-r]'));
          if (!t) return null;
          return {
            head: [...t.querySelectorAll('thead th')].map(th => th.innerText.trim()),
            row: [...t.querySelectorAll('tbody tr')[0].children].map(td => {
              const i = td.querySelector('input'); return i ? i.value : td.innerText.trim();
            }),
            widths: [...t.querySelectorAll('thead th')].map(th => Math.round(th.getBoundingClientRect().width)),
          };
        }""")
        head, row = info["head"], info["row"]
        # 期望：第 k 列表头文案与第 k 列内容语义匹配（用「页数」列应全是数字）
        pages_idx = head.index("页数")
        pages_cell = row[pages_idx]
        numeric = bool(re.fullmatch(r"\d*", pages_cell.strip() or "0"))
        record("L1", "分件表：表头顺序与行内单元格顺序一致", "「页数」列下应是数字",
               f"表头={head}；首行={row}", numeric,
               "tests/.artifacts/manual/20-sheet-after-import.png")
        # 列宽合理性
        title_idx = head.index("题名")
        record("L2", "分件表：题名列宽度足够显示题名", "题名列 >= 200px",
               f"题名列宽={info['widths'][title_idx]}px；页数列宽={info['widths'][pages_idx]}px",
               info["widths"][title_idx] >= 200, "")

        # L3 布局下拉中文化
        layout_text = pg.evaluate("""() => {
          const el = [...document.querySelectorAll('[role=combobox],button')]
            .find(e => /by_volume|flat|按案卷/.test(e.innerText || ''));
          return el ? el.innerText.trim() : 'not-found';
        }""")
        record("L3", "分件页「布局」下拉显示中文", "显示「按案卷分目录」",
               f"实际显示 {layout_text!r}", "案卷" in layout_text, "")

        # L4 任务页类型列中文化
        pg.locator("nav button").filter(has_text="任务").first.click()
        pg.wait_for_timeout(900)
        tbody = pg.inner_text("table")
        raw_enums = sorted(set(re.findall(r"direct_merge|split_merge|image2pdf|pdf2png|pdf2jpg|pdf2tiff|tiff2png|png2tiff", tbody)))
        pg.screenshot(path=str(ART / "21-tasks-types.png"))
        record("L4", "任务页「类型」列用中文", "全部中文（图像→PDF / 分件合并 / 直接合并…）",
               f"出现内部枚举 {raw_enums}", not raw_enums, "tests/.artifacts/manual/21-tasks-types.png")

        # L5 结果页批次名可读性
        pg.locator("nav button").filter(has_text="结果").first.click()
        pg.wait_for_timeout(1000)
        tree = pg.inner_text("aside")
        ids = re.findall(r"\b[0-9a-f]{12}\b", tree)
        pg.screenshot(path=str(ART / "22-results-tree.png"))
        record("L5", "结果页左树批次名可读", "显示时间/类型/件数，而不是 12 位任务 id",
               f"检测到 {len(ids)} 个纯 hex 批次名，例如 {ids[:3]}", not ids,
               "tests/.artifacts/manual/22-results-tree.png")
        b.close()

    print("\n" + json.dumps(results, ensure_ascii=False, indent=1)[:400])
    bad = [r for r in results if r["verdict"] == "FAIL"]
    print(f"\n== 布局探针：{len(results) - len(bad)} 通过 / {len(bad)} 失败 ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
