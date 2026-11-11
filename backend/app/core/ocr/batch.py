"""跨页批处理：把 N 页攒成一批送进 GPU（det 也批、rec 也批）。

为什么这是 GPU 能不能赢的关键
------------------------------
PP-OCR 逐页跑时，每页都是「1 次 det + 1 次 cls + k 次 rec」，每次调用都有
提交/同步/显存分配的固定成本；小模型上这笔固定成本能占一半。
批处理把 N 页合并：det 一次跑 N 张（同尺寸才能堆），rec 一次跑 N 页所有框，
再按页切回结果 —— GPU 才有活干。

实现原则：**不重写 rapidocr 的后处理**，只用它自己的
``preprocess_img / DetPreProcess / DBPostProcess / crop_text_regions /
cls_and_rotate / recognize_txt / build_final_output``，只是把调用顺序从
「逐页」改成「逐页预处理 → 合并推理 → 逐页装配」。
这样文本、分数、框与逐页路径一致（差异只在 rec 的 padding 组成，
见 ``docs/设计/可插拔引擎-设计.md`` §8，有 ``scripts/check_ocr_batch.py`` 量化）。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
from PIL import Image

from .rapid_common import output_to_lines


def _prepare(ocr, frame: Image.Image):
    """一页的预处理：返回 ``(ori, op_record, padded_img)``。"""
    arr = np.ascontiguousarray(np.asarray(frame.convert("RGB"))[:, :, ::-1])  # RGB→BGR
    ori = ocr.load_img(arr)
    img, op_record = ocr.preprocess_img(ori)
    if getattr(ocr.cfg.Global, "use_vertical_padding", False):
        from rapidocr.utils.process_img import apply_vertical_padding

        img, op_record = apply_vertical_padding(
            img, op_record, ocr.width_height_ratio, ocr.min_height
        )
    else:
        op_record["padding_1"] = {"top": 0, "left": 0}
    return ori, op_record, img


def _detect_batch(ocr, prepared: list[tuple[Any, dict, np.ndarray]]):
    """按预处理后的尺寸分组，逐组做一次 det 推理。返回逐页 ``(crops, det_res)``。"""
    from rapidocr.ch_ppocr_det.utils import TextDetOutput

    det = ocr._load_det_model()  # noqa: SLF001 - 只用它的 pre/post 处理，不重写算法
    results: list[tuple[list, Any]] = [([], TextDetOutput()) for _ in prepared]
    if not prepared:
        return results

    buckets: dict[tuple[int, ...], list[tuple[int, np.ndarray]]] = defaultdict(list)
    for idx, (_ori, _op, img) in enumerate(prepared):
        tensor = det.get_preprocess()(img)
        if tensor is None:
            continue
        buckets[tuple(tensor.shape)].append((idx, tensor))

    for _shape, items in buckets.items():
        batch = np.concatenate([t for _i, t in items], axis=0)
        preds = det.session(batch)
        for offset, (idx, _tensor) in enumerate(items):
            padded = prepared[idx][2]
            try:
                boxes, scores = det.postprocess_op(
                    preds[offset:offset + 1], padded.shape[:2]
                )
            except Exception:  # noqa: BLE001 - 单页后处理失败当空页
                continue
            if len(boxes) < 1:
                continue
            boxes = det.sorted_boxes(boxes)
            crops = ocr.crop_text_regions(padded, boxes)
            results[idx] = (crops, TextDetOutput(padded, boxes, scores))
    return results


def run_many(ocr, frames: list[Image.Image], use_cls: bool = True) -> list[list]:
    """批量识别；返回与 ``frames`` 等长的 ``list[list[Line]]``。"""
    if not frames:
        return []
    if len(frames) == 1:
        from .rapid_common import run_rapid

        return [run_rapid(ocr, frames[0], use_cls=use_cls)]

    from rapidocr.ch_ppocr_cls.utils import TextClsOutput
    from rapidocr.ch_ppocr_rec.typings import TextRecOutput

    # 口径必须与单页路径一致（判向时会关 180° 分类器）
    ocr.update_params(use_cls=use_cls, return_word_box=True, return_single_char_box=True)

    prepared = [_prepare(ocr, fr) for fr in frames]
    detected = _detect_batch(ocr, prepared)

    crops_all: list[Any] = []
    bounds: list[tuple[int, int]] = []
    for crops, _det in detected:
        start = len(crops_all)
        crops_all.extend(crops)
        bounds.append((start, len(crops_all)))

    if not crops_all:  # 整批都没检测到文字
        return [[] for _ in frames]

    imgs = crops_all
    if use_cls:
        try:
            imgs, _ = ocr.cls_and_rotate(crops_all)
        except Exception:  # noqa: BLE001 - 分类器失败就按原图走，别炸整批
            imgs = crops_all

    # 按宽度排序再送 rec：同一 batch 内会 padding 到最大宽度，乱序等于把窄条撑宽白烧算力
    order = sorted(range(len(imgs)), key=lambda k: imgs[k].shape[1])
    pos = [0] * len(imgs)
    for rank, k in enumerate(order):
        pos[k] = rank
    imgs_sorted = [imgs[k] for k in order]

    try:
        rec_sorted = ocr.recognize_txt(imgs_sorted)
    except Exception:  # noqa: BLE001 - 识别为空时给每页空结果
        return [[] for _ in frames]

    def _restore(seq):
        return [seq[pos[i]] for i in range(len(imgs))]

    rec = TextRecOutput(
        imgs=_restore(rec_sorted.imgs) if rec_sorted.imgs is not None else None,
        txts=tuple(_restore(rec_sorted.txts)) if rec_sorted.txts is not None else None,
        scores=_restore(rec_sorted.scores) if rec_sorted.scores is not None else [],
        word_results=(
            tuple(_restore(rec_sorted.word_results)) if rec_sorted.word_results else ()
        ),
        elapse=rec_sorted.elapse,
    )

    out: list[list] = []
    for (ori, op_record, _padded), (crops, det_res), (start, end) in zip(
        prepared, detected, bounds
    ):
        if not crops or det_res.boxes is None:
            out.append([])
            continue
        try:
            res = ocr.build_final_output(
                ori, det_res, TextClsOutput(), _slice_rec(rec, start, end), crops, op_record
            )
        except Exception:  # noqa: BLE001 - 单页装配失败不影响其它页
            out.append([])
            continue
        out.append(output_to_lines(res) if res is not None else [])
    return out


def _slice_rec(rec, start: int, end: int):
    from rapidocr.ch_ppocr_rec.typings import TextRecOutput

    txts = tuple(rec.txts[start:end]) if rec.txts is not None else None
    scores = list(rec.scores[start:end]) if rec.scores is not None else []
    words = tuple(rec.word_results[start:end]) if rec.word_results else ()
    imgs = list(rec.imgs[start:end]) if rec.imgs is not None else None
    return TextRecOutput(imgs=imgs, txts=txts, scores=scores, word_results=words,
                         elapse=rec.elapse)


__all__ = ["run_many"]
