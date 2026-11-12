"""pytest 夹具：隔离 app 的数据目录，提供样张 / 临时输出 / HTTP 会话。

设计要点
--------
1. ``app.settings`` 在 **导入时** 读取 ``OV_DATA_DIR`` / ``OV_OUTPUT_DIR``，所以本
   文件在 import 任何 ``app.*`` 之前就把它们指到会话级临时目录 —— 单元测试因此不会
   碰到 ``backend/data``（那里有真实配置、历史产物和既有样张）。
2. 集成测试真发 HTTP 到**已在运行的源码版服务**（默认 ``http://127.0.0.1:8010``，
   可用环境变量 ``OV_QA_BASE_URL`` 覆盖）。服务不可达时整组 API 用例 skip，而不是
   让单元用例失败。
3. 集成测试创建的任务 / 上传批次由 :class:`_helpers.Tracker` 在用例结束时回收；
   输出目录一律用 ``tmp_path`` 下的临时目录（通过 ``options.output_dir`` 指定），
   绝不写用户的「文档\\OV-PDF输出」。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
TESTS_DIR = Path(__file__).resolve().parent

# ---- 必须在 import app 之前完成：settings 是导入期快照 ----
for _p in (str(BACKEND_ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

def _session_data_dir() -> Path:
    """会话临时数据目录。

    默认走系统临时目录（``tempfile.mkdtemp``）；受限环境（沙箱/安全软件）里
    ``mkdtemp`` 建出来的目录可能拒绝在其内部再建子目录，此时用 ``OV_QA_TMPDIR``
    指定一个可写的父目录，改用普通 ``mkdir`` 逐级创建（行为与 mkdtemp 等价：唯一、隔离）。
    """
    override = os.environ.get("OV_QA_TMPDIR", "").strip()
    if not override:
        return Path(tempfile.mkdtemp(prefix="ovqa_data_"))
    base = Path(override)
    base.mkdir(parents=True, exist_ok=True)
    unique = base / f"ovqa_data_{os.getpid()}_{int(time.time() * 1000)}"
    unique.mkdir(parents=True, exist_ok=False)
    return unique


_SESSION_DATA = _session_data_dir()
_SESSION_OUT = _SESSION_DATA / "outputs"
_SESSION_OUT.mkdir(parents=True, exist_ok=True)
os.environ["OV_DATA_DIR"] = str(_SESSION_DATA)
os.environ["OV_OUTPUT_DIR"] = str(_SESSION_OUT)
os.environ["OV_FRONTEND_DIST"] = str(_SESSION_DATA / "_no_frontend")
os.environ["OV_CPU_WORKERS"] = "2"

import pytest  # noqa: E402
import requests  # noqa: E402

from _helpers import Tracker, poll, write_grid_xlsx  # noqa: E402

DEFAULT_BASE_URL = "http://127.0.0.1:8010"


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    """会话结束清掉临时数据目录（Windows 上可能有句柄，失败也无所谓）。"""
    shutil.rmtree(_SESSION_DATA, ignore_errors=True)


# ---------------------------------------------------------------- 路径 / 样张


@pytest.fixture(scope="session")
def backend_root() -> Path:
    return BACKEND_ROOT


@pytest.fixture(scope="session")
def samples_dir(backend_root: Path) -> Path:
    d = backend_root / "data" / "samples"
    assert d.is_dir(), f"样张目录不存在：{d}"
    return d


@pytest.fixture(scope="session")
def sample_png(samples_dir: Path) -> Path:
    return samples_dir / "sample1.png"


@pytest.fixture(scope="session")
def sample_png2(samples_dir: Path) -> Path:
    return samples_dir / "sample2.png"


@pytest.fixture(scope="session")
def sample_jpg(samples_dir: Path) -> Path:
    return samples_dir / "sample1.jpg"


@pytest.fixture(scope="session")
def sample_tiff(samples_dir: Path) -> Path:
    return samples_dir / "sample_multi.tiff"


@pytest.fixture(scope="session")
def archive_dir(samples_dir: Path) -> Path:
    d = samples_dir / "archive"
    assert d.is_dir(), f"归档样张目录不存在：{d}"
    return d


@pytest.fixture
def out_root(tmp_path: Path) -> Path:
    """本次用例专用的输出根目录（传给 options.output_dir，服务端直接写这里）。"""
    d = tmp_path / "out"
    d.mkdir(parents=True, exist_ok=True)
    return d


@pytest.fixture
def src_dir(tmp_path: Path, sample_png: Path) -> Path:
    """只放一张样张的源目录：用 ``source_folder`` 建任务时不产生上传残留。"""
    d = tmp_path / "src"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(sample_png, d / "sample1.png")
    return d


# ---------------------------------------------------------------- 构造数据


@pytest.fixture
def sheet_file(tmp_path: Path):
    """``sheet_file(grid) -> Path``：把二维文本网格写成 xlsx。"""

    def make(grid, name: str = "分件表.xlsx") -> Path:
        return write_grid_xlsx(tmp_path / name, grid)

    return make


@pytest.fixture
def png_bytes(sample_png: Path) -> bytes:
    return sample_png.read_bytes()


# ---------------------------------------------------------------- HTTP


@pytest.fixture(scope="session")
def base_url() -> str:
    return os.environ.get("OV_QA_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


@pytest.fixture(scope="session")
def live(base_url: str) -> str:
    """确认 8010 服务在线；不在线就跳过整组 API 用例（单元用例不受影响）。"""
    try:
        r = requests.get(f"{base_url}/api/system", timeout=5)
        r.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"8010 服务不可达（{exc}），跳过 API 集成测试")
    return base_url


@pytest.fixture(scope="session")
def api(live: str):
    s = requests.Session()
    s.headers["Accept"] = "application/json"
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def track(api, live):
    """回收用例创建的任务 / 上传批次。"""
    t = Tracker(api, live)
    try:
        yield t
    finally:
        t.close()


@pytest.fixture
def run_task(api, live, track):
    """``run_task(target, files, options, source_folder=None) -> dict``。

    建任务并轮询到终态，返回任务详情；任务 id 自动登记的回收列表里。
    """
    import json as _json
    from pathlib import Path as _Path

    def create(target: str, files, options: dict | None = None,
               source_folder: str | None = None, timeout: float = 180.0) -> dict:
        data = {"target": target, "options": _json.dumps(options or {})}
        if source_folder is not None:
            data["source_folder"] = str(source_folder)
        handles = []
        try:
            multipart = []
            for name, content in files or []:
                if isinstance(content, (str, _Path)):
                    p = _Path(content)
                    handles.append(open(p, "rb"))
                    multipart.append(("files", (p.name, handles[-1], "application/octet-stream")))
                else:
                    multipart.append(("files", (name, content, "application/octet-stream")))
            r = api.post(f"{live}/api/tasks", data=data, files=multipart or None, timeout=60)
        finally:
            for fh in handles:
                fh.close()
        assert r.status_code == 200, f"建任务失败：{r.status_code} {r.text[:400]}"
        tid = r.json()["task_id"]
        track.task(tid)
        return poll(api, live, tid, timeout=timeout)

    return create
