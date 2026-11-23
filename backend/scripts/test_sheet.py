"""分件表自测：页号解析 / 区间回填 / 全局覆盖统计 / xlsx 往返（不需要起服务）。

运行（在 backend 目录下）：
    .venv\\Scripts\\python.exe scripts\\test_sheet.py

期望数据来自客户模板（12 行 / 3 个案卷）与 ``total_pages=40``：
- 案卷1 页数 10（末行显式 4-10）→ 1-3 / 4-10，全局 1-3 / 4-10
- 案卷2 页数 15（=40−10−15 余量）→ 1-2 / 3-4 / 5-9 / 10-11 / 12-13 / 14-15，
  全局 11-12 / 13-14 / 15-19 / 20-21 / 22-23 / 24-25
- 案卷3 页数 15（末行显式 7-15）→ 1-3 / 4 / 5-6 / 7-15，全局 26-28 / 29 / 30-31 / 32-40
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from openpyxl import load_workbook  # noqa: E402

from app.core.catalog import (  # noqa: E402
    consecutive_volumes,
    render_name,
    safe_filename,
    split_by_volume,
)
from app.core.sheet import (  # noqa: E402
    ISSUE_CODES,
    SheetRow,
    parse_page_spec,
    read_sheet_xlsx,
    resolve_rows,
    write_sheet_xlsx,
)

TEMPLATE = Path(
    r"C:\Users\Oveln\Documents\xwechat_files\wxid_nymca64wp9pt22_f042"
    r"\msg\file\2026-11\模板.xlsx"
)
TOTAL = 40

#: (start, end, pages, g_start, g_end) —— 卷内页码 + 全局页号
EXPECTED = [
    (1, 3, 3, 1, 3),
    (4, 10, 7, 4, 10),
    (1, 2, 2, 11, 12),
    (3, 4, 2, 13, 14),
    (5, 9, 5, 15, 19),
    (10, 11, 2, 20, 21),
    (12, 13, 2, 22, 23),
    (14, 15, 2, 24, 25),
    (1, 3, 3, 26, 28),
    (4, 4, 1, 29, 29),
    (5, 6, 2, 30, 31),
    (7, 15, 9, 32, 40),
]

_checks = 0
_fails: list[str] = []


def check(cond: bool, label: str, detail: object = "") -> None:
    global _checks
    _checks += 1
    if cond:
        print(f"  ok   {label}")
        return
    _fails.append(label)
    print(f"  FAIL {label}" + (f"  →  {detail}" if detail != "" else ""))


def spans(rows: list[dict]) -> list[tuple[int, int, int, int, int]]:
    return [(r["start"], r["end"], r["pages"], r["g_start"], r["g_end"]) for r in rows]


def section(title: str) -> None:
    print(f"\n== {title} ==")


def test_parse_page_spec() -> None:
    section("页号解析 parse_page_spec")
    cases = [
        ("4", (4, None)),
        ("4-10", (4, 10)),
        ("4–10", (4, 10)),  # en dash
        ("4—10", (4, 10)),  # em dash
        ("4~10", (4, 10)),
        ("4至10", (4, 10)),
        ("４－１０", (4, 10)),  # 全角数字 + 全角连字符
        (" 4 - 10 ", (4, 10)),
        ("第4页至第10页", (4, 10)),
        ("P4-P10", (4, 10)),
        ("7-15页", (7, 15)),
        ("0", (0, None)),
        ("abc", (None, None)),
        ("", (None, None)),
        ("1,2,3", (None, None)),
        (None, (None, None)),
    ]
    for spec, expect in cases:
        got = parse_page_spec(spec)
        check(got == expect, f"parse_page_spec({spec!r}) == {expect}", got)


def test_template(template: Path) -> dict:
    section("读客户模板 read_sheet_xlsx")
    check(template.is_file(), f"模板存在：{template.name}", template)
    raw = read_sheet_xlsx(template)
    check(len(raw) == 12, "读到 12 行", len(raw))
    check(raw[0]["page_spec"] == "1", "数字单元格去 .0（1）", raw[0]["page_spec"])
    check(raw[1]["page_spec"] == "4-10", "区间文本原样保留 4-10", raw[1]["page_spec"])
    check(raw[0]["volume_no"] == "001-002-0001", "案卷级档号识别", raw[0]["volume_no"])
    check(raw[0]["file_no"] == "001-002-0001-001", "文件级档号识别", raw[0]["file_no"])
    check(raw[0]["title"] == "题名1" and raw[0]["extra"] == "文件1", "题名/自定义列识别")
    check(
        all(parse_page_spec(r["page_spec"])[0] is not None for r in raw),
        "12 行页号全部可解析（数字 1 与字符串 4-10 混排）",
        [r["page_spec"] for r in raw],
    )

    section("回填与校验 resolve_rows（mode=auto → volume）")
    res = resolve_rows(raw, TOTAL)
    rows = res["rows"]
    check(res["mode"] == "volume", "mode 判定为 volume", res["mode"])
    check(res["total_pages"] == TOTAL, "total_pages 回显 40", res["total_pages"])
    check(len(rows) == len(EXPECTED), "行数一致", len(rows))
    for i, (want, row) in enumerate(zip(EXPECTED, rows)):
        got = (row["start"], row["end"], row["pages"], row["g_start"], row["g_end"])
        check(got == want, f"行{i} (start,end,pages,g_start,g_end) == {want}", got)
    check(all(not r["issues"] for r in rows), "12 行均无 issue", [r["issues"] for r in rows])
    check(res["covered_pages"] == 40, "covered_pages == 40", res["covered_pages"])
    check(res["uncovered"] == [], "uncovered == []", res["uncovered"])
    check(res["overlaps"] == [], "overlaps == []", res["overlaps"])
    check(res["ok"] is True, "ok == True", res["ok"])

    section("按案卷校验")
    groups = consecutive_volumes(rows)
    check([len(g[1]) for g in groups] == [2, 6, 4], "三卷件数 = 2/6/4", [len(g[1]) for g in groups])
    check([g[0] for g in groups] == ["001-002-0001", "001-002-0002", "001-002-0003"], "卷序正确")
    check(rows[1]["end"] == 10 and rows[1]["start"] == 4, "卷1 第2件 = 4-10")
    check(rows[7]["end"] == 15, "卷2 末件 end = 本卷页数 15（不是 40）", rows[7]["end"])
    check((rows[11]["start"], rows[11]["end"]) == (7, 15), "卷3 末件 = 7-15")
    check(rows[11]["g_end"] == TOTAL, "卷3 末件 g_end = 40", rows[11]["g_end"])
    for gi, (_no, items) in enumerate(groups):
        g_lo, g_hi = items[0].g_start, items[-1].g_end
        check(
            all(items[k].g_end + 1 == items[k + 1].g_start for k in range(len(items) - 1)),
            f"卷{gi + 1} 全局页号首尾相接 {g_lo}-{g_hi}",
            [(x.g_start, x.g_end) for x in items],
        )
    return res


def test_global_mode() -> None:
    section("global 模式（全表连续页号）")
    raw = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "一", "extra": ""},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "4-6", "title": "二", "extra": ""},
        {"volume_no": "V1", "file_no": "F3", "page_spec": "8", "title": "三", "extra": ""},
    ]
    res = resolve_rows(raw, 10)
    rows = res["rows"]
    check(res["mode"] == "global", "连续递增 → mode=global", res["mode"])
    check((rows[0]["start"], rows[0]["end"]) == (1, 3), "单值 end = 下一条 start-1", spans(rows))
    check((rows[1]["start"], rows[1]["end"]) == (4, 6), "显式区间原样 4-6")
    check((rows[2]["start"], rows[2]["end"]) == (8, 10), "末条 end = total_pages 10", rows[2]["end"])
    check(
        [(r["g_start"], r["g_end"]) for r in rows] == [(1, 3), (4, 6), (8, 10)],
        "global 模式下 g_* == start/end",
        [(r["g_start"], r["g_end"]) for r in rows],
    )
    check(res["covered_pages"] == 9, "covered_pages == 9", res["covered_pages"])
    check(res["uncovered"] == [[7, 7]], "空洞 [[7,7]]", res["uncovered"])
    check(res["overlaps"] == [], "无重叠", res["overlaps"])
    check(res["ok"] is False, "有空洞 → ok=false", res["ok"])


def test_volume_allocation() -> None:
    section("volume 模式：多未知卷按最小需求比例分配")
    raw = [
        {"volume_no": "A", "file_no": "A1", "page_spec": "1", "title": "a1", "extra": ""},
        {"volume_no": "A", "file_no": "A2", "page_spec": "6", "title": "a2", "extra": ""},
        {"volume_no": "B", "file_no": "B1", "page_spec": "1", "title": "b1", "extra": ""},
        {"volume_no": "B", "file_no": "B2", "page_spec": "5", "title": "b2", "extra": ""},
    ]
    res = resolve_rows(raw, 20)
    rows = res["rows"]
    check(res["mode"] == "volume", "起始页回退 → mode=volume", res["mode"])
    check(
        spans(rows) == [(1, 5, 5, 1, 5), (6, 11, 6, 6, 11), (1, 4, 4, 12, 15), (5, 9, 5, 16, 20)],
        "余量 20 按需 6:5 分配 → 卷A 11 页 / 卷B 9 页",
        spans(rows),
    )
    check(res["covered_pages"] == 20, "两卷铺满 20 页", res["covered_pages"])
    check(res["uncovered"] == [] and res["overlaps"] == [], "无空洞无重叠")
    check(res["ok"] is True, "ok == True", res["ok"])

    section("volume 模式：单个未知卷余量不足 → 最小需求 + start_gt_total")
    raw2 = [
        {"volume_no": "A", "file_no": "A1", "page_spec": "1", "title": "a1", "extra": ""},
        {"volume_no": "A", "file_no": "A2", "page_spec": "4-10", "title": "a2", "extra": ""},
        {"volume_no": "B", "file_no": "B1", "page_spec": "1", "title": "b1", "extra": ""},
        {"volume_no": "B", "file_no": "B2", "page_spec": "20", "title": "b2", "extra": ""},
    ]
    res2 = resolve_rows(raw2, 20)
    rows2 = res2["rows"]
    check((rows2[3]["start"], rows2[3]["end"]) == (20, 20), "卷B 取最小需求 20 页", spans(rows2))
    check("start_gt_total" in rows2[3]["issues"], "卷B 末件标记 start_gt_total", rows2[3]["issues"])
    check((rows2[2]["start"], rows2[2]["end"]) == (1, 19), "卷B 首件单值铺到 1-19", spans(rows2))
    check(rows2[3]["g_start"] == 30, "卷B 末件 g_start = 30（超出页流）", rows2[3]["g_start"])
    check(rows2[3]["g_start"] > res2["total_pages"], "超出页流的行不计入覆盖统计")
    check(res2["uncovered"] == [], "卷B 首件已铺满 1-19 + 末件 20 → 无空洞", res2["uncovered"])
    check(res2["ok"] is False, "有 issue → ok=false", res2["ok"])


def test_issue_codes() -> None:
    section("问题码")
    raw = [
        {"volume_no": "V", "file_no": "A-1", "page_spec": "abc", "title": "题名", "extra": ""},
        {"volume_no": "V", "file_no": "A-1", "page_spec": "5-2", "title": "题名", "extra": ""},
        {"volume_no": "V", "file_no": "A-2", "page_spec": "0", "title": "题名", "extra": ""},
        {"volume_no": "V", "file_no": "A-3", "page_spec": "20", "title": "题名", "extra": ""},
        {"volume_no": "V", "file_no": "A-4", "page_spec": "3", "title": "  ", "extra": ""},
    ]
    res = resolve_rows(raw, 10, mode="global")
    rows = res["rows"]
    check("page_spec_unparsed" in rows[0]["issues"], "abc → page_spec_unparsed", rows[0]["issues"])
    check("dup_file_no" in rows[0]["issues"], "A-1 重复 → dup_file_no", rows[0]["issues"])
    check("end_lt_start" in rows[1]["issues"], "5-2 → end_lt_start", rows[1]["issues"])
    check("start_lt_1" in rows[2]["issues"], "0 → start_lt_1", rows[2]["issues"])
    check("start_gt_total" in rows[3]["issues"], "20>10 → start_gt_total", rows[3]["issues"])
    check("empty_title" in rows[4]["issues"], "空白题名 → empty_title", rows[4]["issues"])
    check(rows[0]["start"] == 0 and rows[0]["pages"] == 0, "无法解析 → 数字字段记 0")
    check(res["uncovered"] == [[1, 2]], "仅 3-10 有效 → 空洞 [[1,2]]", res["uncovered"])
    check(res["ok"] is False, "有 issue → ok=false", res["ok"])

    section("end_gt_total（终止页超出页流）")
    check("end_gt_total" in ISSUE_CODES, "ISSUE_CODES 含 end_gt_total", ISSUE_CODES)
    g = resolve_rows(
        [{"volume_no": "V", "file_no": "F1", "page_spec": "20-30", "title": "题名"}],
        20,
        mode="global",
    )
    g_row = g["rows"][0]
    check("end_gt_total" in g_row["issues"], "global：20-30 / total=20 → end_gt_total", g_row["issues"])
    check("start_gt_total" not in g_row["issues"], "起始页 20 合法，不报 start_gt_total", g_row["issues"])
    check((g_row["start"], g_row["end"]) == (20, 30), "end 保留写值 30（未被 total 截断）",
          (g_row["start"], g_row["end"]))
    v = resolve_rows(
        [
            {"volume_no": "V1", "file_no": "F1", "page_spec": "1-10", "title": "题名"},
            {"volume_no": "V2", "file_no": "F2", "page_spec": "1-30", "title": "题名"},
        ],
        20,
        mode="volume",
    )
    v_row = v["rows"][1]
    check(v["mode"] == "volume" and (v_row["g_start"], v_row["g_end"]) == (11, 40),
          "volume：卷2 全局 11-40", (v["mode"], v_row["g_start"], v_row["g_end"]))
    check("end_gt_total" in v_row["issues"], "volume：g_end 40 > 20 → end_gt_total", v_row["issues"])
    check("end_gt_total" not in v["rows"][0]["issues"], "卷1 g_end 10 合法", v["rows"][0]["issues"])


def test_roundtrip(res: dict, tmp: Path) -> None:
    section("xlsx 往返 write_sheet_xlsx → read_sheet_xlsx")
    rows = res["rows"]
    texts = [f"{r['start']}" if r["start"] == r["end"] else f"{r['start']}-{r['end']}" for r in rows]

    catalog = tmp / "分件 测试 目录" / "卷内 目录.xlsx"
    write_sheet_xlsx(rows, catalog, total_pages=TOTAL, columns="catalog", mode="volume")
    check(catalog.is_file(), "catalog 写出成功（中文 + 空格路径）", catalog)
    back = read_sheet_xlsx(catalog)
    check(len(back) == 12, "catalog 读回 12 行", len(back))
    check(
        [(b["volume_no"], b["file_no"], b["title"], b["extra"], b["page_spec"]) for b in back]
        == [(r["volume_no"], r["file_no"], r["title"], r["extra"], t) for r, t in zip(rows, texts)],
        "catalog 列内容一致（页号回写为卷内区间文本）",
    )
    again = resolve_rows(back, TOTAL, mode="volume")
    check(spans(again["rows"]) == spans(rows), "catalog 读回再回填结果一致", spans(again["rows"]))
    check(again["mode"] == "volume" and again["ok"] is True, "读回后 auto 仍判 volume 且 ok")

    wb = load_workbook(str(catalog))
    ws = wb.active
    check(ws.freeze_panes == "A2", "冻结首行", ws.freeze_panes)
    check(bool(ws["A1"].font.bold), "表头加粗", ws["A1"].font.bold)
    check(ws["A1"].value == "序号" and ws["G1"].value == "备注", "目录表头列顺序", [c.value for c in ws[1]])
    check(ws.cell(row=2, column=6).value == 3 and isinstance(ws.cell(row=2, column=6).value, int), "页数为整数 3")
    check(ws.cell(row=2, column=5).value == "1-3", "页号列写卷内区间 1-3", ws.cell(row=2, column=5).value)
    wb.close()

    sheet_path = tmp / "分件 表.xlsx"
    write_sheet_xlsx(rows, sheet_path, total_pages=TOTAL, columns="sheet", mode="volume")
    back2 = read_sheet_xlsx(sheet_path)
    check(len(back2) == 12, "sheet 模式读回 12 行", len(back2))
    check(
        [(b["volume_no"], b["file_no"], b["title"], b["extra"], b["page_spec"]) for b in back2]
        == [(r["volume_no"], r["file_no"], r["title"], r["extra"], t) for r, t in zip(rows, texts)],
        "sheet 模式列内容一致",
    )
    again2 = resolve_rows(back2, TOTAL, mode="volume")
    check(spans(again2["rows"]) == spans(rows), "sheet 读回再回填结果一致", spans(again2["rows"]))
    wb2 = load_workbook(str(sheet_path))
    check([c.value for c in wb2.active[1]] == ["案卷级档号", "文件级档号", "页号", "题名", "自定义", "页数"],
          "分件表表头列顺序", [c.value for c in wb2.active[1]])
    wb2.close()

    # 未回填的原始行也能直接导出（内部按 total_pages 回填）
    raw_again = read_sheet_xlsx(sheet_path)
    raw_path = tmp / "原始行.xlsx"
    write_sheet_xlsx(raw_again, raw_path, total_pages=TOTAL, columns="sheet", mode="volume")
    check(read_sheet_xlsx(raw_path)[7]["page_spec"] == "14-15", "原始行导出后末件页号 14-15",
          read_sheet_xlsx(raw_path)[7]["page_spec"])


def test_catalog_module(rows: list[dict]) -> None:
    section("catalog：命名渲染 / 安全化 / 分卷")
    first = rows[0]
    check(render_name("{file_no}_{title}", first) == "001-002-0001-001_题名1", "默认模板渲染",
          render_name("{file_no}_{title}", first))
    check(
        render_name("{volume_no}/{file_no}", first) == "001-002-0001_001-002-0001-001",
        "非法字符 / → _（不折叠成双下划线）",
        render_name("{volume_no}/{file_no}", first),
    )
    check(render_name("{bogus}", first) == "未命名", "未知占位符 → 空 → 兜底 未命名",
          render_name("{bogus}", first))
    check(render_name("{volume_no}_{title}", {"volume_no": "V 1", "title": ' t:"x" '}) == "V 1_t_x",
          "缺失字段渲染为空 + 引号/冒号安全化",
          render_name("{volume_no}_{title}", {"volume_no": "V 1", "title": ' t:"x" '}))
    check(render_name("{start}-{end}", rows[1]) == "4-10", "{start}/{end} 占位符",
          render_name("{start}-{end}", rows[1]))
    check(render_name("", first) == "未命名", "空模板 → 未命名")
    check(safe_filename("  a  b  ") == "a b", "折叠空白", safe_filename("  a  b  "))
    check(safe_filename("a//b") == "a_b", "折叠下划线", safe_filename("a//b"))
    check(safe_filename("") == "未命名" and safe_filename(None) == "未命名", "空值兜底")
    check(safe_filename("con") == "_con", "Windows 保留名加前缀", safe_filename("con"))
    check(safe_filename("植物.pdf") == "植物.pdf", "正常中文名不变", safe_filename("植物.pdf"))

    groups = split_by_volume(rows)
    check(list(groups) == ["001-002-0001", "001-002-0002", "001-002-0003"], "split_by_volume 卷序", list(groups))
    check([len(v) for v in groups.values()] == [2, 6, 4], "split_by_volume 件数", [len(v) for v in groups.values()])
    check(all(isinstance(v[0], SheetRow) for v in groups.values()), "split_by_volume 返回 SheetRow")
    check(split_by_volume([]) == {}, "空表 → 空 dict")

    section("默认命名模板产出（pipeline 落盘用）")
    names = [render_name("{file_no}_{title}", r) for r in rows]
    check(len(set(names)) == len(names) == 12, "12 个输出文件名互不重复", names)
    check(all(not re.search(r'[\\/:*?"<>|]', n) for n in names), "文件名不含非法字符", names)
    check(render_name("{file_no}_{title}", {"file_no": "F", "title": ""}) == "F",
          "空题名不残留尾部下划线", render_name("{file_no}_{title}", {"file_no": "F", "title": ""}))
    check(names[0] == "001-002-0001-001_题名1" and names[11] == "001-002-0003-004_题名12",
          "首尾件名正确", (names[0], names[11]))

    section("SheetRow 双向转换")
    d = first.copy()
    check(SheetRow.from_dict(d).to_dict() == d, "to_dict/from_dict 往返一致（含 g_start/g_end）")
    legacy = {"idx": 0, "volume_no": "V", "file_no": "F", "page_spec": "3-4",
              "title": "题", "extra": "", "start": 3, "end": 4, "pages": 2, "issues": []}
    legacy_row = SheetRow.from_dict(legacy)
    check((legacy_row.g_start, legacy_row.g_end) == (3, 4), "缺 g_* 时视为等于 start/end",
          (legacy_row.g_start, legacy_row.g_end))
    check("g_start" in legacy_row.to_dict() and "g_end" in legacy_row.to_dict(), "to_dict 必含 g_start/g_end")


def main() -> int:
    try:  # 控制台中文不乱码
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    print(f"python: {sys.version.split()[0]}  backend: {BACKEND}")
    test_parse_page_spec()
    res = test_template(TEMPLATE)
    test_global_mode()
    test_volume_allocation()
    test_issue_codes()

    tmp = Path(tempfile.mkdtemp(prefix="sheet-selftest-"))
    try:
        test_roundtrip(res, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    test_catalog_module(res["rows"])

    print("\n== 摘要 ==")
    rows = res["rows"]
    print(f"mode={res['mode']}  total_pages={res['total_pages']}  covered={res['covered_pages']}")
    print(f"uncovered={res['uncovered']}  overlaps={res['overlaps']}  ok={res['ok']}")
    for i, r in enumerate(rows):
        print(f"  {i:2d}  {r['volume_no']}  {r['file_no']}  卷内 {r['start']}-{r['end']}"
              f" ({r['pages']}p)  全局 {r['g_start']}-{r['g_end']}  issues={r['issues']}")

    print(f"\n断言 {_checks} 项，失败 {len(_fails)} 项")
    if _fails:
        for name in _fails:
            print(f"  ✗ {name}")
        return 1
    print("全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


