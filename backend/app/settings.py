"""全局配置：环境变量可覆盖，默认值面向 12400F + 7800XT 本机。"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # backend/

# 引擎: auto | 引擎包 id（见 backend/runtimes/*/manifest.json）
#   auto  —— 探测 GPU → 按包 rank/厂商匹配 → 失败回退 builtin-cpu
#   cpu   —— 历史别名 = builtin-cpu
#   dml   —— 历史别名 = win-x64-amd-dml（需先用 scripts/build_runtime_pack.py 生成 runtime/）
ENGINE = os.environ.get("OV_ENGINE", "auto")

DATA_DIR = Path(os.environ.get("OV_DATA_DIR", ROOT / "data"))
FRONTEND_DIST = Path(os.environ.get("OV_FRONTEND_DIST", ROOT.parent / "frontend" / "dist"))
CONFIG_FILE = DATA_DIR / "config.json"

# 引擎包目录：用户下载的包放 DATA_DIR/runtimes（可增删、升级不覆盖），
# 随安装包分发的内置包放 ROOT/runtimes；OV_RUNTIME_DIR 可再挂一个外部目录。
RUNTIME_DIR = Path(os.environ.get("OV_RUNTIME_DIR", DATA_DIR / "runtimes"))

CPU_WORKERS = int(os.environ.get("OV_CPU_WORKERS", "6"))   # 12400F 6P/12T
DEFAULT_DPI = int(os.environ.get("OV_DEFAULT_DPI", "300"))
JPEG_QUALITY = int(os.environ.get("OV_JPEG_QUALITY", "80"))

# OCR 检测/识别参数（v3 实测：1280/max + batch16 比默认 736/min 快约 1.6 倍且分辨率更高）
OCR_DET_SIDE = int(os.environ.get("OV_OCR_DET_SIDE", "1280"))
OCR_DET_TYPE = os.environ.get("OV_OCR_DET_TYPE", "max")
OCR_REC_BATCH = int(os.environ.get("OV_OCR_REC_BATCH", "16"))

# 跨页批处理：一次送 N 页给引擎（det 逐页、cls/rec 合并成大批次）。
# 0 = 自动：取引擎包 manifest.params.batch_pages，没有就是 1（逐页 = 旧行为）。
# 注意：批量会改变 rec 的 padding 组成，个别行可能多出空格（见 docs/设计/可插拔引擎-设计.md §8）。
OCR_BATCH_PAGES = int(os.environ.get("OV_OCR_BATCH_PAGES", "0"))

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


def _save_user_config(patch: dict) -> dict:
    """合并写回（output_dir / engine 互不覆盖）。"""
    cfg = _load_user_config()
    cfg.update({k: v for k, v in patch.items() if v is not None})
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return cfg


def get_engine_setting() -> str:
    """引擎设置：用户配置（界面里切过）> 环境变量 > auto。"""
    return str(_load_user_config().get("engine") or ENGINE or "auto")


def set_engine_setting(name: str) -> str:
    cfg = _save_user_config({"engine": (name or "auto").strip() or "auto"})
    return str(cfg.get("engine") or "auto")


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
    _save_user_config({"output_dir": str(d)})
    return d
