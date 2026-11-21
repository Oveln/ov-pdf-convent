"""主机事实采集：OS / 架构 / GPU 厂商与显存 / 当前 onnxruntime 可用 EP。

为什么要自己枚举 GPU：Windows + AMD 上没有轻量通用的显存/利用率 API
（见 docs/测试报告/测试报告.md §3），DirectX 的诊断接口要么重（DXGI COM）要么需要
额外依赖。注册表里的显示适配器类键足够做「厂商 + 显存」判定，且零依赖。
"""
from __future__ import annotations

import platform
import sys
from dataclasses import dataclass, field
from functools import lru_cache

# {4d36e968-e325-11ce-bfc1-08002be10318} = Display adapters
_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"

_VENDOR_RULES = (
    ("amd", ("amd", "radeon", "advanced micro devices", "ati ", "gfx")),
    ("nvidia", ("nvidia", "geforce", "quadro", "rtx")),
    ("intel", ("intel", "arc ", "iris", "uhd graphics")),
    ("apple", ("apple",)),
)


@dataclass(frozen=True)
class Gpu:
    vendor: str
    name: str
    mem_mb: int = 0
    id: str = ""
    index: int | None = None

    def as_dict(self) -> dict:
        return {"vendor": self.vendor, "name": self.name, "mem_mb": self.mem_mb,
                "id": self.id, "index": self.index}


@dataclass
class Facts:
    os_name: str
    arch: str
    python: str
    gpus: list[Gpu] = field(default_factory=list)
    ort_providers: list[str] = field(default_factory=list)

    @property
    def gpu_vendors(self) -> set[str]:
        return {g.vendor for g in self.gpus}

    def best_gpu_for(self, vendors: set[str]) -> Gpu | None:
        hits = [g for g in self.gpus if g.vendor in vendors]
        return max(hits, key=lambda g: g.mem_mb, default=None)

    def as_dict(self) -> dict:
        return {
            "os": self.os_name,
            "arch": self.arch,
            "python": self.python,
            "gpus": [g.as_dict() for g in self.gpus],
            "ort_providers": list(self.ort_providers),
        }


def os_name() -> str:
    s = platform.system().lower()
    return "windows" if s == "windows" else "darwin" if s == "darwin" else "linux"


def arch() -> str:
    m = platform.machine().lower()
    if m in ("amd64", "x86_64"):
        return "x64"
    if m in ("arm64", "aarch64"):
        return "arm64"
    return m or "x64"


def _vendor_of(text: str) -> str:
    low = text.lower()
    for vendor, keys in _VENDOR_RULES:
        if any(k in low for k in keys):
            return vendor
    return "unknown"


def _detect_gpus_windows() -> list[Gpu]:
    out: list[Gpu] = []
    try:
        import winreg
    except Exception:  # noqa: BLE001 - 非 Windows
        return out
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS) as cls:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(cls, idx)
                except OSError:
                    break
                idx += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(cls, sub) as k:
                        def val(name: str) -> str:
                            try:
                                v, _ = winreg.QueryValueEx(k, name)
                                return str(v or "")
                            except OSError:
                                return ""

                        name = val("DriverDesc") or val("Device Description")
                        if not name:
                            continue
                        mem = 0
                        try:
                            raw, _ = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")
                            mem = int(int(raw) // (1024 * 1024))
                        except Exception:  # noqa: BLE001
                            mem = 0
                        if mem <= 0:
                            try:
                                raw, _ = winreg.QueryValueEx(k, "HardwareInformation.MemorySize")
                                mem = int(int(raw) // (1024 * 1024))
                            except Exception:  # noqa: BLE001
                                mem = 0
                except OSError:
                    continue
                out.append(Gpu(vendor=_vendor_of(name), name=name, mem_mb=max(mem, 0)))
    except OSError:
        pass
    # Basic Render Driver 之类的虚拟适配器不算
    return [g for g in out if g.vendor != "unknown" or "basic" not in g.name.lower()]


@lru_cache(maxsize=1)
def host_facts() -> Facts:
    gpus: list[Gpu] = []
    if os_name() == "windows":
        try:
            from .dxgi import adapters

            gpus = [Gpu(**row) for row in adapters()]
        except (OSError, AttributeError):
            # Registry facts remain useful, but have no reliable execution index.
            gpus = _detect_gpus_windows()
    providers: list[str] = []
    try:
        import onnxruntime as ort  # 已在依赖里

        providers = list(ort.get_available_providers())
    except Exception:  # noqa: BLE001
        pass
    return Facts(
        os_name=os_name(),
        arch=arch(),
        python=f"{sys.version_info.major}.{sys.version_info.minor}",
        gpus=gpus,
        ort_providers=providers,
    )
