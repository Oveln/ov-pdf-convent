"""``app.core.orient``：EXIF/TIFF 转正、90/270 往返、坐标映射、侧躺判定。"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from _helpers import make_image, text_page_image
from app.core import orient


def _with_black_pixel(size=(40, 24), xy=(3, 5)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    img.putpixel(xy, (0, 0, 0))
    return img


def _black_pixel(img: Image.Image) -> tuple[float, float]:
    """返回唯一黑像素的**像素中心**坐标。"""
    arr = np.asarray(img.convert("L"))
    ys, xs = np.where(arr < 128)
    assert len(xs) == 1, f"期望唯一黑像素，实际 {len(xs)} 个"
    return float(xs[0]) + 0.5, float(ys[0]) + 0.5


# ---------------------------------------------------------------- EXIF / TIFF 转正


def test_exif_transposed_jpeg_orientation_6(tmp_path):
    src = _with_black_pixel((40, 24))
    exif = Image.Exif()
    exif[orient.ORIENTATION_TAG] = 6            # 顺时针 90 才正
    path = tmp_path / "exif6.jpg"
    src.save(path, format="JPEG", exif=exif.tobytes(), quality=95)

    with Image.open(path) as img:
        assert img.getexif().get(orient.ORIENTATION_TAG) == 6
        out, deg = orient.exif_transposed(img)
    assert out.size == (24, 40)                  # 宽高互换
    assert deg == 90
    assert out is not img                        # 返回副本，不持有文件句柄


def test_exif_transposed_tiff_orientation_6(tmp_path):
    path = tmp_path / "orient6.tif"
    _with_black_pixel((40, 24)).save(path, format="TIFF", tiffinfo={orient.ORIENTATION_TAG: 6})
    with Image.open(path) as img:
        out, deg = orient.exif_transposed(img)
    assert out.size == (24, 40)
    assert deg == 90


@pytest.mark.parametrize("tag,deg", [(1, 0), (3, 180), (6, 90), (8, 270)])
def test_exif_transposed_reported_angle(tag, deg):
    img = make_image((80, 50))
    img.info["exif"] = None
    exif = Image.Exif()
    exif[orient.ORIENTATION_TAG] = tag
    buf = img.copy()
    out = orient.exif_transposed(_attach_exif(buf, exif))
    assert out[1] == deg


def _attach_exif(img: Image.Image, exif: Image.Exif) -> Image.Image:
    """把 Exif 挂到已打开图像上（避免走文件）：Pillow 只在 getexif() 时读 info["exif"]。"""
    img.info["exif"] = exif.tobytes()
    return img


def test_exif_transposed_normal_image_is_unchanged():
    img = _with_black_pixel((30, 20))
    out, deg = orient.exif_transposed(img)
    assert deg == 0
    assert out.size == (30, 20)
    assert _black_pixel(out) == (3.5, 5.5)


# ---------------------------------------------------------------- rotate_cw


def test_rotate_cw_expands_and_swaps_dimensions():
    img = make_image((40, 24))
    assert orient.rotate_cw(img, 90).size == (24, 40)
    assert orient.rotate_cw(img, 180).size == (40, 24)


@pytest.mark.parametrize("deg", [90, 180, 270])
def test_rotate_cw_roundtrip_is_pixel_identical(deg):
    img = text_page_image(lines=5, size=(120, 90))
    back = orient.rotate_cw(orient.rotate_cw(img, deg), (360 - deg) % 360)
    assert back.size == img.size
    assert np.array_equal(np.asarray(back.convert("L")), np.asarray(img.convert("L")))


def test_rotate_cw_zero_returns_same_object():
    img = make_image((10, 10))
    assert orient.rotate_cw(img, 0) is img


# ---------------------------------------------------------------- 坐标映射


def test_unrotate_point_identity_for_zero():
    assert orient.unrotate_point(3, 5, 0, (40, 24)) == (3, 5)
    assert orient.unrotate_point(3, 5, 360, (40, 24)) == (3, 5)


@pytest.mark.parametrize("deg", [90, 270])
def test_unrotate_point_inverts_real_pixel_rotation(deg):
    """构造已知点：把黑像素顺时针转 deg，再把转正后坐标映射回原图，必须命中原点。"""
    src = _with_black_pixel((40, 24), (3, 5))
    rotated = orient.rotate_cw(src, deg)
    rx, ry = _black_pixel(rotated)
    bx, by = orient.unrotate_point(rx, ry, deg, src.size)
    assert (round(bx, 6), round(by, 6)) == (3.5, 5.5)


def test_unrotate_point_180_maps_opposite_corner():
    assert orient.unrotate_point(1, 2, 180, (40, 24)) == (39, 22)


def test_unrotate_box_returns_bounding_rect():
    box = orient.unrotate_box((0.0, 0.0, 10.0, 4.0), 90, (40, 24))
    # 顺时针 90° 的逆映射：(x,y) → (y, h−x)，两角外接矩形 = (0, 14, 4, 24)
    assert box == (0.0, 14.0, 4.0, 24.0)


def test_unrotate_point_ignores_unknown_angle():
    assert orient.unrotate_point(7, 8, 45, (10, 10)) == (7, 8)


def test_unrotate_point_accepts_negative_angle():
    assert orient.unrotate_point(1, 2, -90, (40, 24)) == orient.unrotate_point(1, 2, 270, (40, 24))


# ---------------------------------------------------------------- 侧躺判定


def test_looks_sideways_false_for_horizontal_text():
    sideways, ev = orient.looks_sideways(text_page_image(lines=8, size=(600, 800)))
    assert sideways is False
    assert ev["row_blank"] > ev["col_blank"]      # 横排行空白多
    assert ev["aspect"] < orient.MAX_ASPECT


def test_looks_sideways_true_after_rotation():
    sideways, ev = orient.looks_sideways(orient.rotate_cw(text_page_image(lines=8, size=(600, 800)), 90))
    assert sideways is True
    assert ev["col_blank"] > ev["row_blank"]
    assert ev["sideways"] is True


def test_looks_sideways_skips_blank_page():
    sideways, ev = orient.looks_sideways(make_image((400, 500)))
    assert sideways is False and ev["skip"] == "blank-page"


def test_looks_sideways_skips_tiny_image():
    sideways, ev = orient.looks_sideways(make_image((20, 20)))
    assert sideways is False and ev["skip"] == "too-small"


def test_looks_sideways_skips_extreme_aspect():
    sideways, ev = orient.looks_sideways(make_image((1000, 100)))
    assert sideways is False and ev["skip"].startswith("aspect=")


def test_downscale_keeps_small_image_untouched():
    img = make_image((300, 200))
    assert orient.downscale(img, 1000) is img


def test_downscale_respects_long_side():
    out = orient.downscale(make_image((2000, 1000)), 500)
    assert max(out.size) == 500
    assert out.size == (500, 250)


# ---------------------------------------------------------------- 框 / 分数


def test_box_is_tall():
    tall = np.array([[0, 0], [10, 0], [10, 40], [0, 40]])
    wide = np.array([[0, 0], [40, 0], [40, 10], [0, 10]])
    assert orient.box_is_tall(tall) is True
    assert orient.box_is_tall(wide) is False


def test_vertical_ratio_counts_tall_boxes():
    tall = SimpleNamespace(box=np.array([[0, 0], [5, 0], [5, 30], [0, 30]]))
    wide = SimpleNamespace(box=np.array([[0, 0], [30, 0], [30, 5], [0, 5]]))
    assert orient.vertical_ratio([tall, tall, wide, wide]) == 0.5
    assert orient.vertical_ratio([]) == 0.0
    assert orient.vertical_ratio([SimpleNamespace(box=None)]) == 0.0


def test_text_score_weights_by_confidence_and_length():
    a = SimpleNamespace(text="ok", score=0.5)          # ascii：len//2 = 1
    b = SimpleNamespace(text="中文", score=1.0)         # 非 ascii：len = 2
    assert orient.text_score([]) == 0.0
    # total = 3 → min(3/20, 1) = 0.15；weighted = 1*0.5 + 2*1.0 = 2.5
    assert orient.text_score([a, b]) == pytest.approx(2.5 / 3 * 0.15)


def test_text_score_ignores_empty_text():
    assert orient.text_score([SimpleNamespace(text="  ", score=0.9)]) == 0.0


def test_align_score_left_aligned_boxes_score_positive():
    """实测极性：左缘整齐（std=0）、右缘参差 → ``std(右) − std(左) > 0``。

    注意：``orient.align_score`` 的 docstring 写的是「正立 → 该值为负」，与实现和
    实测相反；``pipeline._orient_frame`` 又按 docstring 取了 ``min`` —— 见
    ``test_core_pipeline_pure.py::test_orient_frame_picks_upright_candidate``（P1）。
    """
    left_aligned = [
        SimpleNamespace(box=np.array([[10, 0], [90, 0], [90, 10], [10, 10]])),
        SimpleNamespace(box=np.array([[10, 0], [70, 0], [70, 10], [10, 10]])),
        SimpleNamespace(box=np.array([[10, 0], [120, 0], [120, 10], [10, 10]])),
    ]
    right_aligned = [
        SimpleNamespace(box=np.array([[10, 0], [90, 0], [90, 10], [10, 10]])),
        SimpleNamespace(box=np.array([[30, 0], [90, 0], [90, 10], [30, 10]])),
        SimpleNamespace(box=np.array([[0, 0], [90, 0], [90, 10], [0, 10]])),
    ]
    assert orient.align_score(left_aligned) > 0
    assert orient.align_score(right_aligned) < 0
    assert orient.align_score(left_aligned) > orient.align_score(right_aligned)


def test_align_score_needs_three_boxes():
    lines = [SimpleNamespace(box=np.array([[0, 0], [10, 0], [10, 5], [0, 5]]))]
    assert orient.align_score(lines) == 0.0
