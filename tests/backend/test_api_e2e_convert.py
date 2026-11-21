"""真任务端到端：image2pdf（searchable）走完整 OCR，验证双层 PDF 与高亮框。

这是唯一接受 OCR 耗时的用例（单页样张，实测 1~5s）。
"""
from __future__ import annotations

import fitz
import pytest

pytestmark = pytest.mark.usefixtures("live")


def test_image2pdf_searchable_end_to_end(api, live, run_task, make_src, tmp_path, sample_png):
    out = tmp_path / "OCR输出"
    detail = run_task("image2pdf", make_src(("sample1.png", sample_png)),
                      {"output_dir": str(out), "dpi": 200}, timeout=300)

    assert detail["status"] == "done", detail
    assert detail["pages_total"] == 1 and detail["pages_done"] == 1
    name = detail["files"][0]["outputs"][0]
    assert name == "sample1.pdf"
    assert detail["engine"].startswith("rapidocr")
    stages = detail["files"][0]["stage_ms"]
    assert stages.get("ocr", 0) > 0 and stages.get("decode", 0) > 0

    # 产物必须是「图像层 + 不可见文本层」的双层 PDF
    pdf = out / name
    assert pdf.is_file()
    doc = fitz.open(str(pdf))
    try:
        assert doc.page_count == 1
        text = doc[0].get_text()
        assert len(text.strip()) >= 20, f"文本层几乎为空：{text!r}"
        assert doc[0].get_image_info() or doc[0].get_images(), "缺少图像层"
        trace = doc[0].get_texttrace()
        assert trace and {t["type"] for t in trace} == {3}, "文本层可见（render_mode 不是 3）"
        assert doc.metadata["producer"] == "ov-pdf-convert"
    finally:
        doc.close()

    # 高亮框：同一份 OCR 结果经 /api/boxes 提供，坐标已归一化
    # 契约：file 是**输出文件名**（与 /api/preview、/api/boxes 的 page_count 反查一致）
    boxes = api.get(f"{live}/api/boxes/{detail['id']}", params={"file": name, "page": 0},
                    timeout=30).json()
    assert boxes["page_count"] == 1
    assert len(boxes["lines"]) >= 5, f"高亮框太少：{len(boxes['lines'])}"
    for line in boxes["lines"]:
        assert 0 <= line["x0"] <= line["x1"] <= 1
        assert 0 <= line["y0"] <= line["y1"] <= 1
        assert isinstance(line["text"], str) and line["text"].strip()
        assert 0 <= line["score"] <= 1

    # 预览图能出（PDF 分支）
    img = api.get(f"{live}/api/preview/{detail['id']}", params={"file": name}, timeout=60)
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"

    # 清单里是中文状态 + 输出名
    exp = api.post(f"{live}/api/tasks/{detail['id']}/export", timeout=30)
    assert exp.status_code == 200 and "spreadsheetml" in exp.headers["content-type"]

    # 一键打包
    z = api.get(f"{live}/api/results/{detail['id']}/all/all.zip", timeout=30)
    assert z.status_code == 200


def test_boxes_key_consistency_for_image2pdf(api, live, run_task, make_src, tmp_path,
                                             sample_png):
    """P2（已修）：``_image2pdf`` 的 ``t.boxes`` 键统一为**产物文件名**。

    修复前用源文件名当键，而 ``/api/boxes`` 的 ``page_count`` 按产物名反查，
    「框」和「页数」永远有一个是空的；前端结果页因此看不到文本层叠框。
    """
    out = tmp_path / "out"
    detail = run_task("image2pdf", make_src(("sample1.png", sample_png)),
                      {"output_dir": str(out), "dpi": 200}, timeout=300)
    assert detail["status"] == "done"
    output_name = detail["files"][0]["outputs"][0]
    assert output_name == "sample1.pdf"

    by_output = api.get(f"{live}/api/boxes/{detail['id']}",
                        params={"file": output_name, "page": 0}, timeout=30).json()
    assert len(by_output["lines"]) >= 5, "产物名必须能查到高亮框"
    assert by_output["page_count"] == 1

    # 契约统一后，源文件名不再登记（既没有框也没有页数）
    by_input = api.get(f"{live}/api/boxes/{detail['id']}",
                       params={"file": "sample1.png", "page": 0}, timeout=30).json()
    assert by_input["lines"] == []
