"""app.settings（输出目录配置）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app import settings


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
