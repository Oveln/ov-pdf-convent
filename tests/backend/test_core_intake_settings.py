"""``app.intake``（页流登记）+ ``app.settings``（输出目录配置）。"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

import pytest

from app import intake as intake_mod
from app import settings
from app.intake import IntakeStore


def _png(dst: Path, src: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dst)
    return dst


# ---------------------------------------------------------------- intake


@pytest.fixture
def store():
    return IntakeStore()


def test_create_keeps_caller_order(store, tmp_path, sample_png):
    b = _png(tmp_path / "in" / "b.png", sample_png)
    a = _png(tmp_path / "in" / "a.png", sample_png)
    it = store.create([b, a])
    # 上传顺序即页码顺序：后端不能再按文件名重排
    assert [p.name for p in it.paths] == ["b.png", "a.png"]
    assert it.counts == [1, 1]
    assert it.total_pages == 2


def test_create_with_sort_flag(store, tmp_path, sample_png):
    b = _png(tmp_path / "in" / "b.png", sample_png)
    a = _png(tmp_path / "in" / "a.png", sample_png)
    it = store.create([b, a], sort=True)
    assert [p.name for p in it.paths] == ["a.png", "b.png"]


def test_files_and_summary(store, tmp_path, sample_png, sample_tiff):
    png = _png(tmp_path / "in" / "one.png", sample_png)
    tif = _png(tmp_path / "in" / "multi.tiff", sample_tiff)
    it = store.create([png, tif])
    files = it.files()
    assert [f["name"] for f in files] == ["one.png", "multi.tiff"]
    assert files[0]["pages"] == 1 and files[1]["pages"] >= 2
    assert files[0]["kind"] == "png" and files[1]["kind"] == "tiff"
    assert files[0]["size"] == png.stat().st_size
    summary = it.summary()
    assert set(summary) == {"intake_id", "total_pages", "files"}
    assert summary["total_pages"] == 1 + files[1]["pages"]
    assert store.get(it.id).id == it.id


def test_files_tolerates_deleted_source(store, tmp_path, sample_png):
    p = _png(tmp_path / "in" / "gone.png", sample_png)
    it = store.create([p])
    p.unlink()
    assert it.files()[0]["size"] == 0
    assert it.counts == [1]          # 页数在登记时就数好了


def test_saved_dedupes_same_names(store, tmp_path, sample_png):
    a = _png(tmp_path / "a" / "same.png", sample_png)
    b = _png(tmp_path / "b" / "same.png", sample_png)
    it = store.create([a, b])
    saved = it.saved()
    assert [n for n, _p in saved] == ["same.png", "same_2.png"]
    assert [p for _n, p in saved] == [a, b]


def test_get_unknown_returns_none(store):
    assert store.get("nope") is None


def test_drop_unknown_returns_false(store):
    assert store.drop("nope") is False


def test_drop_removes_registration(store, tmp_path, sample_png):
    it = store.create([_png(tmp_path / "in" / "a.png", sample_png)])
    assert store.drop(it.id) is True
    assert store.get(it.id) is None


def test_drop_with_files_removes_incoming_dir(store, tmp_path, sample_png):
    incoming = tmp_path / "data" / "incoming" / "1700000000000"
    it = store.create([_png(incoming / "a.png", sample_png)])
    assert incoming.is_dir()
    store.drop(it.id, remove_files=True)
    assert not incoming.exists()


def test_drop_with_files_never_touches_user_dir(store, tmp_path, sample_png):
    user_dir = tmp_path / "用户的扫描件"
    it = store.create([_png(user_dir / "a.png", sample_png)])
    store.drop(it.id, remove_files=True)
    assert (user_dir / "a.png").is_file()      # 只删 data/incoming/<ts>


def test_gc_drops_expired_entries(store, tmp_path, sample_png, monkeypatch):
    it = store.create([_png(tmp_path / "in" / "a.png", sample_png)])
    monkeypatch.setattr(intake_mod, "MAX_AGE", 0)
    it.created = time.time() - 10
    assert store.gc() == 1
    assert store.get(it.id) is None


def test_gc_keeps_fresh_entries(store, tmp_path, sample_png):
    it = store.create([_png(tmp_path / "in" / "a.png", sample_png)])
    assert store.gc() == 0
    assert store.get(it.id) is not None


# ---------------------------------------------------------------- settings


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """把 CONFIG_FILE 指到临时路径，避免碰真实的 data/config.json。"""
    path = tmp_path / "cfg" / "config.json"
    monkeypatch.setattr(settings, "CONFIG_FILE", path)
    return path


def test_output_dir_prefers_config_over_env(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OV_OUTPUT_DIR", str(tmp_path / "env_out"))
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"output_dir": str(tmp_path / "cfg_out")}), encoding="utf-8")
    assert settings.get_output_dir() == tmp_path / "cfg_out"


def test_output_dir_uses_env_when_no_config(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OV_OUTPUT_DIR", str(tmp_path / "env_out"))
    assert settings.get_output_dir() == tmp_path / "env_out"


def test_output_dir_empty_config_falls_back_to_env(cfg, tmp_path, monkeypatch):
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"output_dir": ""}), encoding="utf-8")
    monkeypatch.setenv("OV_OUTPUT_DIR", str(tmp_path / "env_out"))
    assert settings.get_output_dir() == tmp_path / "env_out"


def test_output_dir_corrupt_config_falls_back(cfg, tmp_path, monkeypatch):
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{ not json", encoding="utf-8")
    monkeypatch.setenv("OV_OUTPUT_DIR", str(tmp_path / "env_out"))
    assert settings.get_output_dir() == tmp_path / "env_out"


def test_output_dir_default_when_nothing_set(cfg, monkeypatch):
    monkeypatch.delenv("OV_OUTPUT_DIR", raising=False)
    assert settings.get_output_dir() == Path.home() / "Documents" / "OV-PDF输出"


def test_set_output_dir_creates_dir_and_persists(cfg, tmp_path, monkeypatch):
    target = tmp_path / "自定义输出"
    got = settings.set_output_dir(str(target))
    assert got == target and target.is_dir()
    assert json.loads(cfg.read_text(encoding="utf-8"))["output_dir"] == str(target)
    assert settings.get_output_dir() == target


def test_set_output_dir_rejects_unusable_path(cfg):
    with pytest.raises(Exception):
        settings.set_output_dir("bad\x00path")


def test_ensure_dirs_creates_data_dir(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(settings, "DATA_DIR", data)
    settings.ensure_dirs()
    assert data.is_dir()
    settings.ensure_dirs()          # 幂等


def test_env_constants_have_expected_defaults():
    assert settings.ENGINE in ("auto", "cpu")
    assert settings.DEFAULT_DPI >= 72
    assert settings.JPEG_QUALITY in range(1, 101)
    assert settings.FRONTEND_DIST.is_absolute()
    assert settings.CONFIG_FILE.name == "config.json"


def test_output_dir_env_is_isolated_from_real_docs_dir():
    # conftest 把 OV_DATA_DIR/OV_OUTPUT_DIR 指到临时目录：单元测试不应读到真实配置
    assert os.environ["OV_DATA_DIR"] != str(settings.ROOT / "data")
