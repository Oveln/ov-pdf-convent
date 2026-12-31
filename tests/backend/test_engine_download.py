"""引擎包下载/安装（国内镜像）的单元测试：不联网，全部走本地 fixture。

覆盖：simple 索引解析（含未转义 ``>=3.11`` 的镜像页）、wheel 选择、断点续传、
sha256 校验、原子换装与回滚、manifest 重算、骨架同步。
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from app.core.ocr.engine_pack import download, packbuild
from app.core.ocr.engine_pack.manifest import load_manifest

INDEX_HTML = """
<!DOCTYPE html><html><body>
<a href="../../packages/aa/bb/onnxruntime_directml-1.17.3-cp312-cp312-win_amd64.whl#sha256=aa">onnxruntime_directml-1.17.3-cp312-cp312-win_amd64.whl</a><br/>
<a href="../../packages/cc/dd/onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl#sha256=bb">onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl</a><br/>
<a href="../../packages/ee/ff/onnxruntime_directml-1.24.4-cp311-cp311-win_amd64.whl#sha256=cc">onnxruntime_directml-1.24.4-cp311-cp311-win_amd64.whl</a><br/>
<a href="../../packages/gg/hh/onnxruntime_directml-1.24.4-cp312-cp312-macosx_11_0_arm64.whl#sha256=dd">onnxruntime_directml-1.24.4-cp312-cp312-macosx_11_0_arm64.whl</a><br/>
<a href="../../packages/ii/jj/readme.txt">readme.txt</a>
</body></html>
"""

INDEX_HTML_HUAWEI = (
    '<a href="../../packages/x/y/onnxruntime_directml-1.22.0-cp312-cp312-win_amd64.whl"'
    ' data-requires-python="&gt;=3.11">onnxruntime_directml-1.22.0-cp312-cp312-win_amd64.whl</a>'
)


def test_parse_index_and_pick():
    base = "https://pypi.tuna.tsinghua.edu.cn/simple/onnxruntime-directml/"
    cands = download.parse_index(INDEX_HTML, base)
    names = [c.filename for c in cands]
    assert len(cands) == 4 and all(n.endswith(".whl") for n in names)
    assert cands[1].sha256 == "bb"
    assert cands[1].url.endswith("onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl")

    best = download.pick_wheel(cands, py_tag="cp312", platform_tag="win_amd64")
    assert best.version == "1.24.4" and "cp312" in best.filename and "win_amd64" in best.filename
    assert download.pick_wheel(cands, version="1.17.3").version == "1.17.3"


def test_parse_index_tolerates_unescaped_python_requires():
    cands = download.parse_index(INDEX_HTML_HUAWEI, "https://repo.huaweicloud.com/pypi/simple/x/")
    assert [c.filename for c in cands] == ["onnxruntime_directml-1.22.0-cp312-cp312-win_amd64.whl"]


def test_download_resume_and_hash(tmp_path, monkeypatch):
    payload = b"0123456789" * 1000
    src = tmp_path / "src.whl"
    src.write_bytes(payload)

    class FakeResp:
        def __init__(self, body: bytes, status: int = 200):
            self.body, self.status_code = body, status
            self.headers = {"Content-Length": str(len(body))}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

        def iter_content(self, n):
            for i in range(0, len(self.body), n):
                yield self.body[i:i + n]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeSession:
        def __init__(self):
            self.headers = {}

        def get(self, url, stream=False, timeout=None, headers=None):
            hdrs = headers or {}
            start = 0
            if hdrs.get("Range", "").startswith("bytes="):
                start = int(hdrs["Range"].split("=")[1].split("-")[0])
            body = payload[start:]
            return FakeResp(body, 206 if start else 200)

    monkeypatch.setattr(download, "_session", lambda: FakeSession())
    dest = tmp_path / "onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl"

    # 先造一个半包，验证续传
    part = dest.with_suffix(dest.suffix + ".part")
    part.write_bytes(payload[: 2000])
    download.download_file("https://mirror/x.whl", dest, sha256="")
    assert dest.read_bytes() == payload

    # 哈希不符 → 抛错并删除半包
    bad = tmp_path / "bad.whl"
    with pytest.raises(download.DownloadError):
        download.download_file("https://mirror/x.whl", bad, sha256="00" * 32)
    assert not bad.exists() and not bad.with_suffix(bad.suffix + ".part").exists()


def _fake_wheel(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("onnxruntime/__init__.py", "Provider = 'fake'\n")
        zf.writestr("onnxruntime/capi/onnxruntime.dll", b"MZ fake")
        zf.writestr("onnxruntime/capi/DirectML.dll", b"DM fake")
        zf.writestr("onnxruntime/capi/onnxruntime_pybind11_state.pyd", b"pyd")
        zf.writestr("onnxruntime-1.24.4.dist-info/METADATA", "Name: onnxruntime-directml\n")
        zf.writestr("onnxruntime_directml-1.24.4.data/scripts/x.py", "print(1)\n")
    return path


def _make_pack(root: Path) -> Path:
    d = root / "win-x64-amd-dml"
    d.mkdir(parents=True)
    (d / "adapter.py").write_text("def create(ctx):\n    return None\n", encoding="utf-8")
    (d / "manifest.json").write_text(json.dumps({
        "schema": 1, "host_api": 1, "id": "win-x64-amd-dml", "entry": "adapter.py:create",
        "targets": {"os": ["windows"], "arch": ["x64"], "vendor": ["amd"]},
        "runtime": {"python_path": ["runtime"], "dll_dirs": ["runtime"]},
        "download": {"package": "onnxruntime-directml"},
    }), encoding="utf-8")
    return d


@pytest.mark.parametrize("invalid", ["..", ".", "bad:", "bad."])
def test_wheel_validates_all_components_before_writing(tmp_path, invalid):
    wheel = tmp_path / "invalid.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("onnxruntime/ok.py", "")
        zf.writestr(f"onnxruntime/{invalid}/invalid.py", "")
    dest = tmp_path / "runtime"
    with pytest.raises(ValueError, match="路径"):
        packbuild.extract_from_wheel(wheel, dest)
    assert not list(dest.iterdir())


def test_install_from_local_wheel(tmp_path):
    pack = _make_pack(tmp_path)
    whl = _fake_wheel(tmp_path / "onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl")

    info = download.install(pack, whl=whl)

    rt = pack / "runtime"
    assert (rt / "onnxruntime" / "capi" / "onnxruntime.dll").is_file()
    assert (rt / "DirectML.dll").is_file(), "DirectML.dll 应被提到 runtime 顶层"
    assert not (rt / "onnxruntime-1.24.4.dist-info").exists(), "dist-info 不该进包"
    assert not any((rt).rglob("*.data*")), "wheel 的 .data 脚本不该进包"

    m = load_manifest(pack)
    assert m.files and all((pack / f.path).is_file() for f in m.files)
    assert m.reject_reason.__self__ is m  # 只是确认对象完好
    assert info["package"] == "onnxruntime-directml"
    assert (pack / ".installed.json").is_file()


def test_install_failure_rolls_back(tmp_path, monkeypatch):
    pack = _make_pack(tmp_path)
    whl = _fake_wheel(tmp_path / "onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl")
    download.install(pack, whl=whl)
    before = (pack / "runtime" / "onnxruntime" / "__init__.py").read_text(encoding="utf-8")

    def boom(*a, **k):
        raise RuntimeError("装坏了")

    monkeypatch.setattr(packbuild, "rewrite_manifest", boom)
    with pytest.raises(RuntimeError):
        download.install(pack, whl=whl)
    # 回滚：旧 runtime 还在
    assert (pack / "runtime" / "onnxruntime" / "__init__.py").read_text(encoding="utf-8") == before


def test_target_dir_syncs_skeleton(tmp_path, monkeypatch):
    from app.core.ocr.engine_pack import installer

    import app.settings as st

    # 内置骨架位置 = ROOT/runtimes/<id>
    skeleton_root = tmp_path / "install_root"
    (skeleton_root / "runtimes").mkdir(parents=True)
    _make_pack(skeleton_root / "runtimes")

    user = tmp_path / "user"
    (user / "win-x64-amd-dml").mkdir(parents=True)
    (user / "win-x64-amd-dml" / "adapter.py").write_text("# 旧版\n", encoding="utf-8")
    (user / "win-x64-amd-dml" / "manifest.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(st, "ROOT", skeleton_root)
    monkeypatch.setattr(st, "RUNTIME_DIR", user)

    got = installer.target_dir("win-x64-amd-dml")
    assert got == user / "win-x64-amd-dml"
    assert "create" in (got / "adapter.py").read_text(encoding="utf-8"), "骨架应被刷新"
    assert json.loads((got / "manifest.json").read_text(encoding="utf-8"))["id"] == "win-x64-amd-dml"
