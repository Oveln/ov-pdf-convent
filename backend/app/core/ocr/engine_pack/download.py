"""引擎包下载器：国内镜像优先，失败自动换源，断点续传 + sha256 校验 + 原子换装。

设计目标
--------
1. **国内可用**：默认按清华 TUNA → 中科大 → 阿里云 → 腾讯云 → 华为云 → PyPI 官方
   的顺序尝试 ``/simple`` 索引；索引里给的包地址也走镜像站（不是 files.pythonhosted.org）。
2. **可中断**：先下到 ``.download/*.whl.part``，Range 续传；完事校验 sha256（索引里带
   ``#sha256=``）再解包，避免半包被当成好包。
3. **可回滚**：新运行库先解到 ``runtime.tmp``，成功后 ``runtime`` → ``runtime.bak``，
   失败自动把 ``runtime.bak`` 换回来（``packbuild.rollback``）。
4. **零外部依赖**：只用 ``requests``（已是本项目依赖）+ 标准库解析 simple 索引。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from . import packbuild
from .manifest import sha256_file

MIRRORS: dict[str, str] = {
    "tuna": "https://pypi.tuna.tsinghua.edu.cn/simple",
    "ustc": "https://mirrors.ustc.edu.cn/pypi/simple",
    "aliyun": "https://mirrors.aliyun.com/pypi/simple",
    "tencent": "https://mirrors.cloud.tencent.com/pypi/simple",
    "huawei": "https://repo.huaweicloud.com/repository/pypi/simple",
    "pypi": "https://pypi.org/simple",
}
DEFAULT_ORDER = ("tuna", "ustc", "aliyun", "tencent", "huawei", "pypi")

_UA = "ov-pdf-convert/engine-pack-installer"

Progress = Callable[[str, float, str], None]


class DownloadError(RuntimeError):
    pass


@dataclass
class Candidate:
    filename: str
    url: str
    version: str
    sha256: str = ""


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": _UA})
    return s


def _vkey(v: str) -> tuple:
    nums = re.findall(r"\d+", v)
    return tuple(int(x) for x in nums[:4]) or (0,)


def index_url(mirror: str, package: str) -> str:
    base = MIRRORS.get(mirror, mirror).rstrip("/")
    return f"{base}/{package.replace('-', '-')}/"


def fetch_index(mirror: str, package: str, timeout: float = 20.0) -> str:
    url = index_url(mirror, package)
    r = _session().get(url, timeout=timeout)
    r.raise_for_status()
    return r.text


def parse_index(html: str, base_url: str) -> list[Candidate]:
    """解析 simple 索引（用 HTMLParser：有的镜像在 ``<a>`` 上挂了未转义的 ``>=3.11``）。"""
    from html.parser import HTMLParser

    class _Links(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.href: str | None = None
            self.text: list[str] = []
            self.rows: list[tuple[str, str]] = []

        def handle_starttag(self, tag, attrs):  # noqa: ANN001
            if tag.lower() == "a":
                self.href = dict(attrs).get("href")
                self.text = []

        def handle_data(self, data):  # noqa: ANN001
            if self.href is not None:
                self.text.append(data)

        def handle_endtag(self, tag):  # noqa: ANN001
            if tag.lower() == "a" and self.href is not None:
                self.rows.append((self.href, "".join(self.text).strip()))
                self.href = None

    p = _Links()
    p.feed(html)
    out: list[Candidate] = []
    for href, name in p.rows:
        if not name.endswith(".whl"):
            continue
        url = requests.compat.urljoin(base_url, href)
        sha = ""
        if "#sha256=" in url:
            url, sha = url.split("#sha256=", 1)
        parts = name[:-4].split("-")
        version = parts[1] if len(parts) > 1 else "0"
        out.append(Candidate(filename=name, url=url, version=version, sha256=sha))
    return out


def pick_wheel(
    candidates: list[Candidate],
    py_tag: str = "cp312",
    platform_tag: str = "win_amd64",
    version: str | None = None,
) -> Candidate:
    """挑最新且与当前解释器/平台匹配的 wheel；没有匹配则按最新兜底。"""
    def matches(c: Candidate) -> bool:
        parts = c.filename[:-4].split("-")
        tags = parts[2:]
        return any(t.startswith(py_tag) or t.startswith("py3") for t in tags) and any(
            platform_tag in t or "any" in t for t in tags
        )

    pool = [c for c in candidates if matches(c)] or candidates
    if version:
        pool = [c for c in pool if c.version == version] or pool
    if not pool:
        raise DownloadError(
            "镜像索引里没有适配本机的安装包（wheel）：本次没有开始下载。"
            "请确认网络可用后重试，或在引擎页改用「从本地文件安装」。"
        )
    pool.sort(key=lambda c: _vkey(c.version), reverse=True)
    return pool[0]


def download_file(
    url: str,
    dest: Path,
    sha256: str = "",
    on_progress: Progress | None = None,
    timeout: float = 30.0,
    retries: int = 3,
) -> Path:
    """带续传的下载；``dest.part`` 存在时用 Range 接着下。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.is_file() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with _session().get(url, stream=True, timeout=timeout, headers=headers) as r:
                if r.status_code == 416:  # 已经下完
                    break
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0) + (have if have else 0)
                mode = "ab" if have and r.status_code == 206 else "wb"
                if mode == "wb":
                    have = 0
                with open(part, mode) as fh:
                    for chunk in r.iter_content(1 << 18):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        have += len(chunk)
                        if on_progress:
                            pct = (have / total * 100) if total else 0.0
                            on_progress("download", pct, f"{have / 1048576:.1f} MB")
            break
        except Exception as exc:  # noqa: BLE001
            if attempt >= retries:
                raise DownloadError(
                    f"安装包下载失败（已重试 {attempt} 次）：{url} → {exc}；本次没有装好。"
                    f"请检查网络或换用其它镜像后重试。"
                ) from exc
            time.sleep(1.2 * attempt)

    if sha256:
        got = sha256_file(part)
        if got.lower() != sha256.lower():
            part.unlink(missing_ok=True)
            raise DownloadError(
                f"安装包校验失败（文件指纹不一致：{got[:12]}… ≠ {sha256[:12]}…）："
                f"已删除下载到一半的文件，本次没有安装。请重试或换用其它镜像。"
            )
    shutil.move(str(part), dest)
    return dest


def _py_tag() -> str:
    import sys

    return f"cp{sys.version_info.major}{sys.version_info.minor}"


def _platform_tag() -> str:
    import sys

    if sys.platform.startswith("win"):
        import platform

        return "win_amd64" if platform.machine().lower() in ("amd64", "x86_64") else "win_arm64"
    return "manylinux" if sys.platform.startswith("linux") else "macosx"


def install(
    pack_dir: Path,
    *,
    package: str = "onnxruntime-directml",
    version: str | None = None,
    mirrors: tuple[str, ...] | None = None,
    whl: Path | None = None,
    on_progress: Progress | None = None,
    keep_wheel: bool = False,
) -> dict:
    """下载（或使用本地 wheel）→ 解包 → 原子换装 → 刷新 manifest。返回安装摘要。"""
    pack_dir = Path(pack_dir)
    if not (pack_dir / "manifest.json").is_file():
        raise DownloadError(
            f"{pack_dir} 不是引擎包（缺 manifest.json）：本次没有安装。"
            f"请重新安装软件以恢复内置引擎包。"
        )

    order = mirrors or DEFAULT_ORDER
    env_mirror = os.environ.get("OV_PACK_MIRROR")
    if env_mirror and not whl:
        order = (env_mirror,) + tuple(m for m in order if m != env_mirror)

    dl_dir = pack_dir / ".download"
    dl_dir.mkdir(parents=True, exist_ok=True)

    used = {"mirror": "local", "url": "", "sha256": "", "package": package, "version": version}

    if whl is None:
        errors: list[str] = []
        chosen: Candidate | None = None
        for mirror in order:
            try:
                if on_progress:
                    on_progress("index", 0.0, f"查询镜像 {mirror}")
                html = fetch_index(mirror, package)
                cand = pick_wheel(
                    parse_index(html, index_url(mirror, package)),
                    py_tag=_py_tag(),
                    platform_tag=_platform_tag(),
                    version=version,
                )
                chosen = cand
                used.update(mirror=mirror, url=cand.url, sha256=cand.sha256, version=cand.version)
                if on_progress:
                    on_progress("index", 100.0, f"{mirror}: {cand.filename}")
                break
            except Exception as exc:  # noqa: BLE001 - 换源继续
                errors.append(f"{mirror}: {exc}")
                continue
        if chosen is None:
            raise DownloadError(
                f"所有镜像都拿不到索引（已试 {len(errors)} 个镜像，例如：{errors[0][:80]}）："
                f"本次没有下载安装包。请检查网络后重试，或换用其它镜像。"
            )

        dest = dl_dir / chosen.filename
        if dest.is_file() and chosen.sha256 and sha256_file(dest) == chosen.sha256.lower():
            if on_progress:
                on_progress("download", 100.0, "本地缓存命中")
        else:
            download_file(chosen.url, dest, sha256=chosen.sha256, on_progress=on_progress)
        whl = dest

    staged = pack_dir / "runtime.tmp"
    shutil.rmtree(staged, ignore_errors=True)
    if on_progress:
        on_progress("extract", 0.0, "解包 onnxruntime")
    packbuild.extract_from_wheel(Path(whl), staged)

    old = packbuild.swap_runtime(pack_dir, staged)
    try:
        raw = packbuild.rewrite_manifest(pack_dir, extra_note="runtime 由内置下载器安装")
        # 装完立刻按 manifest 自检一遍（缺文件/大小不符会抛 ManifestError）
        from .manifest import load_manifest

        load_manifest(pack_dir).verify(check_hash=False)
    except Exception:
        if old is not None:
            packbuild.rollback(pack_dir)
        raise

    info = {
        **used,
        "whl": Path(whl).name,
        "files": len(raw.get("files") or []),
        "bytes": sum(int(f.get("size") or 0) for f in raw.get("files") or []),
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (pack_dir / ".installed.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if not keep_wheel:
        shutil.rmtree(dl_dir, ignore_errors=True)
    if on_progress:
        on_progress("done", 100.0, f"已安装 {info['files']} 个文件")
    return info


def probe_mirrors(package: str = "onnxruntime-directml", timeout: float = 8.0) -> list[dict]:
    """给排障用：逐个镜像探活并报告最新可用版本。"""
    rows = []
    for name in DEFAULT_ORDER:
        row = {"mirror": name, "url": index_url(name, package)}
        try:
            html = fetch_index(name, package, timeout=timeout)
            cand = pick_wheel(parse_index(html, row["url"]), _py_tag(), _platform_tag())
            row.update(ok=True, version=cand.version, file=cand.filename)
        except Exception as exc:  # noqa: BLE001
            row.update(ok=False, error=str(exc)[:160])
        rows.append(row)
    return rows
