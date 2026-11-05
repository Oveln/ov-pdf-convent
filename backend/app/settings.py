"""全局配置：环境变量可覆盖，默认值面向 12400F + 7800XT 本机。"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # backend/

# 引擎: auto | cpu（2026-11-03 按需求移除 GPU 档）
ENGINE = os.environ.get("OV_ENGINE", "auto")

DATA_DIR = Path(os.environ.get("OV_DATA_DIR", ROOT / "data"))
FRONTEND_DIST = Path(os.environ.get("OV_FRONTEND_DIST", ROOT.parent / "frontend" / "dist"))
CONFIG_FILE = DATA_DIR / "config.json"

CPU_WORKERS = int(os.environ.get("OV_CPU_WORKERS", "6"))   # 12400F 6P/12T
DEFAULT_DPI = int(os.environ.get("OV_DEFAULT_DPI", "300"))
JPEG_QUALITY = int(os.environ.get("OV_JPEG_QUALITY", "80"))

# OCR 检测/识别参数（v3 实测：1280/max + batch16 比默认 736/min 快约 1.6 倍且分辨率更高）
OCR_DET_SIDE = int(os.environ.get("OV_OCR_DET_SIDE", "1280"))
OCR_DET_TYPE = os.environ.get("OV_OCR_DET_TYPE", "max")
OCR_REC_BATCH = int(os.environ.get("OV_OCR_REC_BATCH", "16"))

HOST = os.environ.get("OV_HOST", "127.0.0.1")
PORT = int(os.environ.get("OV_PORT", "8000"))


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


# ---------- 用户可持久化配置（本地单用户，直接写 json） ----------

def _load_user_config() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get_output_dir() -> Path:
    """结果输出目录：用户配置 > 环境变量 > 默认（文档\OV-PDF输出）。"""
    cfg = _load_user_config()
    raw = cfg.get("output_dir") or os.environ.get("OV_OUTPUT_DIR") or str(
        Path.home() / "Documents" / "OV-PDF输出"
    )
    return Path(raw)


def set_output_dir(path: str) -> Path:
    d = Path(path)
    d.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(
        json.dumps({"output_dir": str(d)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return d
