"""``app.pipeline`` 纯函数：输出格式、落盘路径、分件/直接合并/通用转换分组、预览。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from _helpers import sheet_row
from app import settings
from app.pipeline import (
    Pipeline,
    _convert_out_dir,
    _convert_out_path,
    _natural_key,
    _out_status,
    _output_format,
    _rel_dir,
    load_sheet_rows,
    plan_convert_groups,
    plan_direct_groups,
    plan_split_groups,
)


@pytest.fixture
def tree(tmp_path, sample_png):
    """扫描件目录：项目01/{001-002-0001,001-002-0002} + 散图 + 根目录散文件。"""
    root = tmp_path / "扫描A"
    for vol in ("001-002-0001", "001-002-0002"):
        d = root / "项目01" / vol
        d.mkdir(parents=True)
        for i in (1, 2):
            shutil.copy(sample_png, d / f"p{i:02d}.png")
    loose = root / "散图"
    loose.mkdir()
    for i in (1, 2):
        shutil.copy(sample_png, loose / f"s{i:02d}.png")
    shutil.copy(sample_png, root / "封面.png")
    return root


def entries_of(root: Path) -> list[tuple[str, Path]]:
    return [(p.name, p) for p in sorted(root.rglob("*.png"))]


# ---------------------------------------------------------------- 小工具


@pytest.mark.parametrize("options,expected", [
    ({}, ("searchable", True, ".pdf")),
    ({"output_format": "pdf"}, ("pdf", False, ".pdf")),
    ({"output_format": "tif"}, ("tif", False, ".tif")),
    ({"output_format": "PDF"}, ("pdf", False, ".pdf")),
    ({"output_format": "bogus"}, ("searchable", True, ".pdf")),
    ({"output_format": None}, ("searchable", True, ".pdf")),
])
def test_output_format(options, expected):
    assert _output_format(options) == expected


def test_out_status_new_skip_overwrite(tmp_path):
    p = tmp_path / "x.pdf"
    assert _out_status(p, {}) == "new"
    p.write_bytes(b"1")
    assert _out_status(p, {}) == "skip"
    assert _out_status(p, {"skip_existing": False}) == "new"
    assert _out_status(p, {"overwrite": True}) == "overwrite"


def test_rel_dir(tmp_path):
    root = tmp_path / "root"
    assert _rel_dir(root / "a" / "b", root) == str(Path("a") / "b")
    assert _rel_dir(root, root) == ""
    assert _rel_dir(tmp_path / "other", root) == ""
    assert _rel_dir(root / "a", None) == ""


def test_natural_key_sorts_numbers_by_value():
    assert sorted(["p10", "p2", "p1"], key=_natural_key) == ["p1", "p2", "p10"]


def test_convert_out_dir_keep_structure(tmp_path):
    assert _convert_out_dir(tmp_path, str(Path("a") / "b"), {}) == tmp_path / "a" / "b"
    assert _convert_out_dir(tmp_path, "", {}) == tmp_path
    assert _convert_out_dir(tmp_path, str(Path("a") / "b"), {"keep_structure": False}) == tmp_path


def test_convert_out_path_zip_for_multipage(tmp_path):
    # 默认（zip_output 缺省 False）= 一个源文件一个同名文件夹，产物路径取第一页
    assert _convert_out_path("pdf2png", tmp_path, "", "doc", 3, {}) == tmp_path / "doc" / "p001.png"
    assert _convert_out_path("pdf2png", tmp_path, "", "doc", 1, {}) == tmp_path / "doc" / "p001.png"
    assert _convert_out_path("png2tiff", tmp_path, "", "doc", 3, {}).name == "doc.tiff"
    # 勾「压缩成 ZIP」→ 多页源出 zip；单页源仍是一张单页图
    assert _convert_out_path("pdf2png", tmp_path, "", "doc", 3,
                             {"zip_output": True}).name == "doc.png.zip"
    assert _convert_out_path("pdf2png", tmp_path, "", "doc", 1,
                             {"zip_output": True}).name == "doc.png"
    # 目录随 rel 变化（逐页出图的页文件夹再往下一层）
    assert _convert_out_path("image2pdf", tmp_path, "sub", "doc", 1, {}).parent.name == "sub"
    assert _convert_out_path("pdf2png", tmp_path, "sub", "doc", 3, {}).parent.name == "doc"


# ---------------------------------------------------------------- 直接合并分组


def test_plan_direct_groups_last_folder_becomes_filename(tree, tmp_path):
    out = tmp_path / "out"
    groups = {g["name"]: g for g in plan_direct_groups(entries_of(tree), tree, {}, out)}
    assert set(groups) == {"001-002-0001", "001-002-0002", "散图", "扫描A"}
    assert groups["001-002-0001"]["out_path"] == out / "项目01" / "001-002-0001.pdf"
    assert groups["001-002-0001"]["pages"] == 2
    assert groups["散图"]["out_path"] == out / "散图.pdf"
    # 直接放在源根下的文件：名字取源目录名，落输出根
    assert groups["扫描A"]["out_path"] == out / "扫描A.pdf"
    assert groups["扫描A"]["rel"] == ""


def test_plan_direct_groups_prefix_folders(tree, tmp_path):
    out = tmp_path / "out"
    groups = {g["name"]: g for g in plan_direct_groups(
        entries_of(tree), tree, {"prefix_folders": True}, out)}
    assert "项目01_001-002-0001" in groups
    # 位置不变（仍按父级结构落盘）
    assert groups["项目01_001-002-0001"]["out_path"] == out / "项目01" / "项目01_001-002-0001.pdf"


def test_plan_direct_groups_connect_char(tree, tmp_path):
    groups = {g["name"] for g in plan_direct_groups(
        entries_of(tree), tree, {"prefix_folders": True, "connect_char": "-"}, tmp_path)}
    assert "项目01-001-002-0001" in groups


def test_plan_direct_groups_flat(tree, tmp_path):
    out = tmp_path / "out"
    groups = plan_direct_groups(entries_of(tree), tree, {"keep_structure": False}, out)
    assert all(g["out_path"].parent == out for g in groups)
    assert all(g["parent"] == "" for g in groups)


def test_plan_direct_groups_output_format_extension(tree, tmp_path):
    groups = plan_direct_groups(entries_of(tree), tree, {"output_format": "tif"}, tmp_path)
    assert all(g["out_path"].suffix == ".tif" for g in groups)


def test_plan_direct_groups_pages_match_file_counts(tree, tmp_path):
    groups = plan_direct_groups(entries_of(tree), tree, {}, tmp_path)
    assert sum(g["pages"] for g in groups) == len(entries_of(tree))


# ---------------------------------------------------------------- 分件表读取


def test_load_sheet_rows_prefers_inline_rows(tmp_path, sheet_file):
    xlsx = sheet_file([["V1", "F1", "1", "题", "", 1]])
    rows = load_sheet_rows({"rows": [sheet_row(file_no="X")], "excel": str(xlsx)})
    assert [r["file_no"] for r in rows] == ["X"]


def test_load_sheet_rows_from_excel(tmp_path, sheet_file):
    xlsx = sheet_file([["案卷级档号", "文件级档号", "页号", "题名", "自定义"],
                       ["V1", "F1", 1, "题一", ""]])
    rows = load_sheet_rows({"excel": str(xlsx)})
    assert rows[0]["file_no"] == "F1" and rows[0]["page_spec"] == "1"


def test_load_sheet_rows_missing_excel_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_sheet_rows({"excel": str(tmp_path / "nope.xlsx")})


def test_load_sheet_rows_filters_non_dict(tmp_path):
    rows = load_sheet_rows({"rows": [sheet_row(file_no="A"), "字符串", 3]})
    assert [r["file_no"] for r in rows] == ["A"]


def test_load_sheet_rows_page_sep_normalization():
    rows = load_sheet_rows({"rows": [sheet_row(file_no="F", page_spec="4*10")], "page_sep": "*"})
    assert rows[0]["page_spec"] == "4-10"


def test_load_sheet_rows_page_sep_default_not_applied():
    rows = load_sheet_rows({"rows": [sheet_row(file_no="F", page_spec="4-10")]})
    assert rows[0]["page_spec"] == "4-10"


def test_load_sheet_rows_sheet_path_alias(tmp_path, sheet_file):
    xlsx = sheet_file([["V1", "F1", "1", "题", "", 1]])
    rows = load_sheet_rows({"sheet_path": str(xlsx)})
    assert rows[0]["volume_no"] == "V1"


# ---------------------------------------------------------------- 分件合并分组


def test_plan_split_groups_by_volume(tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一"),
            sheet_row(volume_no="V1", file_no="F2", page_spec="2", title="题二"),
            sheet_row(volume_no="V2", file_no="F3", page_spec="3", title="题三")]
    groups = plan_split_groups([], {"rows": rows}, tmp_path, 3)
    # 缺省命名模板是 {file_no}（catalog.DEFAULT_NAME_PATTERN）；件号与题名刻意不同名
    assert [g["name"] for g in groups] == ["F1", "F2", "F3"]
    assert groups[0]["out_path"] == tmp_path / "V1" / "F1.pdf"
    assert groups[2]["out_path"] == tmp_path / "V2" / "F3.pdf"
    assert [g["pages"] for g in groups] == [1, 1, 1]


def test_plan_split_groups_default_equals_empty_and_null_pattern(tmp_path):
    """未传 / 空串 / null 的 name_pattern 都走同一个后端默认（沿用原有 or 语义）。"""
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一")]
    variants = [
        {"rows": rows},
        {"rows": rows, "name_pattern": ""},
        {"rows": rows, "name_pattern": None},
    ]
    outs = [plan_split_groups([], opts, tmp_path, 1)[0]["out_path"] for opts in variants]
    assert outs == [tmp_path / "V1" / "F1.pdf"] * 3


def test_plan_split_groups_explicit_patterns_stay_explicit(tmp_path):
    """显式模板（含历史默认）不随缺省值迁移：按模板原样渲染。"""
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一")]
    cases = {
        "{title}": "题一.pdf",
        "{file_no}_{title}": "F1_题一.pdf",
        "{volume_no}-{file_no}": "V1-F1.pdf",
    }
    for pattern, expected in cases.items():
        groups = plan_split_groups([], {"rows": rows, "name_pattern": pattern}, tmp_path, 1)
        assert groups[0]["out_path"].name == expected, pattern


def test_plan_split_groups_whitespace_pattern_keeps_existing_semantics(tmp_path):
    """空白串不是空串：沿用原有 `or` 语义，仍按显式模板渲染为「未命名」。"""
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一")]
    groups = plan_split_groups([], {"rows": rows, "name_pattern": " "}, tmp_path, 1)
    assert groups[0]["out_path"].name == "未命名.pdf"


def test_plan_split_groups_empty_file_no_falls_back_to_unnamed(tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="", page_spec="1", title="题一"),
            sheet_row(volume_no="V1", file_no="  ", page_spec="2", title="题二")]
    groups = plan_split_groups([], {"rows": rows}, tmp_path, 2)
    assert [g["name"] for g in groups] == ["未命名", "未命名"]
    # 基准路径相同（预览协议不预分配后缀）；真跑去重由 _dedup_target 负责
    assert groups[0]["out_path"] == groups[1]["out_path"] == tmp_path / "V1" / "未命名.pdf"


def test_plan_split_groups_flat_layout(tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一")]
    groups = plan_split_groups([], {"rows": rows, "keep_structure": False}, tmp_path, 1)
    assert groups[0]["out_path"] == tmp_path / "F1.pdf"


def test_plan_split_groups_prefix_folders(tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一")]
    groups = plan_split_groups([], {"rows": rows, "prefix_folders": True,
                                   "connect_char": "-"}, tmp_path, 1)
    assert groups[0]["name"] == "V1-F1"


def test_plan_split_groups_name_pattern_and_format(tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1-2", title="题一")]
    groups = plan_split_groups([], {"rows": rows, "name_pattern": "{start}-{end}",
                                   "output_format": "tif"}, tmp_path, 2)
    assert groups[0]["out_path"].name == "1-2.tif"


def test_plan_split_groups_empty_sheet_raises(tmp_path):
    with pytest.raises(ValueError):
        plan_split_groups([], {}, tmp_path, 10)


def test_plan_split_groups_carries_issues(tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="9", title="题一")]
    groups = plan_split_groups([], {"rows": rows}, tmp_path, 3)
    # 页号 9 超出 3 页页流：起点超界 + 终止页被 total 压到起点之前
    assert "start_gt_total" in groups[0]["issues"]


def test_smart89_options_are_ignored(tmp_path):
    """89 数码模式已按客户要求整体移除（docs/测试报告/测试报告.md §9）：

    仍传 ``smart89`` / ``same_count`` 不应改变分件合并的行为（纯 no-op），
    避免半移除留下的隐藏分支。
    """
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一"),
            sheet_row(volume_no="V1", file_no="F2", page_spec="2", title="题二")]
    plain = plan_split_groups([], {"rows": rows}, tmp_path, 2)
    legacy = plan_split_groups([], {"rows": rows, "smart89": True, "same_count": 3}, tmp_path, 2)
    assert [g["out_path"] for g in legacy] == [g["out_path"] for g in plain]


# ---------------------------------------------------------------- 通用转换分组


def test_plan_convert_groups_merge_names_from_source_root(tree, tmp_path):
    groups = plan_convert_groups("image2pdf", entries_of(tree), {"merge": True}, tmp_path, tree)
    assert len(groups) == 1
    assert groups[0]["name"] == "扫描A"
    assert groups[0]["out_path"] == tmp_path / "扫描A.pdf"
    assert groups[0]["files"] == len(entries_of(tree))


def test_plan_convert_groups_merge_without_root_uses_default(tmp_path, sample_png):
    entries = [("a.png", sample_png)]
    groups = plan_convert_groups("image2pdf", entries, {"merge": True}, tmp_path, None)
    assert groups[0]["name"] == "合并文档"


def test_plan_convert_groups_keeps_structure(tree, tmp_path):
    groups = plan_convert_groups("image2pdf", entries_of(tree), {}, tmp_path, tree)
    by_key = {(g["rel"], g["name"]): g for g in groups}
    rel = str(Path("项目01") / "001-002-0001")
    # 输出名取**磁盘文件名**（p.stem），目录保持源相对结构
    assert by_key[(rel, "p01.png")]["out_path"] == tmp_path / "项目01" / "001-002-0001" / "p01.pdf"
    assert by_key[("", "封面.png")]["out_path"] == tmp_path / "封面.pdf"


def test_plan_convert_groups_multipage_folder_default_and_zip(tmp_path, sample_tiff):
    """默认一个源文件一个同名文件夹（路径取第一页代表）；zip_output=True 才打 zip。"""
    entries = [("multi.tiff", sample_tiff)]
    groups = plan_convert_groups("tiff2png", entries, {}, tmp_path, None)
    assert groups[0]["pages"] >= 2
    assert groups[0]["out_path"].name == "p001.png"
    assert groups[0]["out_path"].parent.name == "sample_multi"

    groups_zip = plan_convert_groups("tiff2png", entries, {"zip_output": True}, tmp_path, None)
    assert groups_zip[0]["out_path"].name == "sample_multi.png.zip"


def test_plan_convert_groups_dedupes_stems_when_flat(tmp_path, sample_png):
    d1 = tmp_path / "a"
    d2 = tmp_path / "b"
    d1.mkdir()
    d2.mkdir()
    shutil.copy(sample_png, d1 / "same.png")
    shutil.copy(sample_png, d2 / "same.png")
    entries = [("same.png", d1 / "same.png"), ("same.png", d2 / "same.png")]
    groups = plan_convert_groups("image2pdf", entries, {"keep_structure": False},
                                 tmp_path / "out", tmp_path)
    assert [g["out_path"].name for g in groups] == ["same.pdf", "same_2.pdf"]


def test_plan_convert_groups_pdf2tiff_single_file(tmp_path, sample_tiff):
    groups = plan_convert_groups("png2tiff", [("x.png", sample_tiff)], {}, tmp_path, None)
    assert groups[0]["out_path"].suffix == ".tiff"
    assert groups[0]["out_path"].stem == "sample_multi"


# ---------------------------------------------------------------- 预览（dry-run）


def test_preview_direct_merge_does_not_write(tree, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    before = list(out.iterdir())
    res = Pipeline().preview("direct_merge", {"output_dir": str(out)},
                             entries_of(tree), source_folder=str(tree))
    assert res["total_groups"] == 4
    assert res["total_pages"] == len(entries_of(tree))
    assert res["out_root"] == str(out)
    assert res["output_dir_explicit"] is True
    assert res["skipped"] == 0
    assert list(out.iterdir()) == before          # 预览不落盘


def test_preview_direct_merge_marks_existing_output_as_skip(tree, tmp_path):
    out = tmp_path / "out"
    (out / "项目01").mkdir(parents=True)
    (out / "项目01" / "001-002-0001.pdf").write_bytes(b"x")
    res = Pipeline().preview("direct_merge", {"output_dir": str(out)},
                             entries_of(tree), source_folder=str(tree))
    assert res["skipped"] == 1
    status = {g["name"]: g["status"] for g in res["groups"]}
    assert status["001-002-0001"] == "skip"


def test_preview_direct_merge_warns_about_duplicate_paths(tmp_path, sample_png):
    root = tmp_path / "src"
    for sub in ("a", "b"):
        (root / sub / "同名").mkdir(parents=True)
        shutil.copy(sample_png, root / sub / "同名" / f"{sub}.png")
    out = tmp_path / "out"
    res = Pipeline().preview("direct_merge",
                             {"output_dir": str(out), "keep_structure": False},
                             entries_of(root), source_folder=str(root))
    assert res["total_groups"] == 2
    assert any("输出重名" in w for w in res["warnings"])


def test_preview_split_merge_groups(tree, tmp_path):
    out = tmp_path / "out"
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一"),
            sheet_row(volume_no="V1", file_no="F2", page_spec="2-3", title="题二")]
    res = Pipeline().preview("split_merge", {"output_dir": str(out), "rows": rows},
                             entries_of(tree), source_folder=str(tree))
    assert res["total_groups"] == 2
    assert res["groups"][0]["name"] == "F1"
    assert res["groups"][1]["pages"] == 2
    assert res["groups"][0]["out_path"].endswith(str(Path("V1") / "F1.pdf"))


def test_preview_split_merge_explicit_title_pattern(tmp_path, sample_png):
    """显式 {title} 仍按题名预览：缺省值变化不迁移显式模板。"""
    out = tmp_path / "out"
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一")]
    res = Pipeline().preview(
        "split_merge",
        {"output_dir": str(out), "rows": rows, "name_pattern": "{title}"},
        [("a.png", sample_png)], source_folder=str(sample_png.parent),
    )
    assert res["groups"][0]["name"] == "题一"
    assert res["groups"][0]["out_path"].endswith(str(Path("V1") / "题一.pdf"))


def test_preview_split_merge_warns_on_duplicate_unnamed(tmp_path, sample_png, sample_png2):
    """缺省模板下两件件号为空 → 基准名都是「未命名」，预览只告警、不预分配后缀也不写盘。"""
    out = tmp_path / "out"
    out.mkdir()
    rows = [sheet_row(volume_no="V1", file_no="", page_spec="1", title="题一"),
            sheet_row(volume_no="V1", file_no="", page_spec="2", title="题二")]
    res = Pipeline().preview(
        "split_merge", {"output_dir": str(out), "rows": rows},
        [("a.png", sample_png), ("b.png", sample_png2)], source_folder=str(tmp_path),
    )
    names = [g["name"] for g in res["groups"]]
    assert names == ["未命名", "未命名"]
    assert len({g["out_path"] for g in res["groups"]}) == 1
    assert any("输出重名" in w for w in res["warnings"]), res["warnings"]
    assert list(out.iterdir()) == []          # dry-run 不写盘


def test_preview_split_merge_empty_rows_raises(tree, tmp_path):
    with pytest.raises(ValueError):
        Pipeline().preview("split_merge", {"output_dir": str(tmp_path / "out")},
                           entries_of(tree))


def test_preview_convert_groups(tmp_path, sample_png, sample_tiff):
    entries = [("a.png", sample_png), ("m.tiff", sample_tiff)]
    res = Pipeline().preview("tiff2png", {"output_dir": str(tmp_path / "out")}, entries)
    assert res["total_groups"] == 2
    assert {g["file_no"] for g in res["groups"]} == {"sample1", "sample_multi"}
    assert res["groups"][0]["status"] == "new"


def test_preview_empty_entries_warns(tmp_path):
    res = Pipeline().preview("image2pdf", {"output_dir": str(tmp_path / "out")}, [])
    assert res["total_groups"] == 0
    assert "没有可处理的图像/PDF" in res["warnings"]


def test_preview_defaults_to_configured_output_dir(tmp_path, monkeypatch, sample_png):
    monkeypatch.setattr(settings, "CONFIG_FILE", tmp_path / "cfg.json")
    monkeypatch.setenv("OV_OUTPUT_DIR", str(tmp_path / "configured"))
    res = Pipeline().preview("image2pdf", {}, [("a.png", sample_png)])
    assert res["out_root"] == str(tmp_path / "configured")
    assert res["output_dir_explicit"] is False
    assert res["groups"][0]["out_path"].startswith(str(tmp_path / "configured"))


def test_preview_split_merge_uses_resolved_global_pages(tmp_path, sample_png):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一"),
            sheet_row(volume_no="V1", file_no="F2", page_spec="2", title="题二")]
    res = Pipeline().preview("split_merge", {"output_dir": str(tmp_path / "o"), "rows": rows},
                             [("a.png", sample_png), ("b.png", sample_png)])
    assert [g["pages"] for g in res["groups"]] == [1, 1]
    assert res["total_pages"] == 2


def test_preview_json_serialisable(tree, tmp_path):
    res = Pipeline().preview("direct_merge", {"output_dir": str(tmp_path / "o")},
                             entries_of(tree), source_folder=str(tree))
    json.dumps(res)          # API 直接返回，必须可序列化
