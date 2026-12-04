"""存储介质探测：机械盘/固态盘/未知。

设计见 ``docs/设计/按卷惰性数页与机械盘优化.md`` §2.5。只使用标准库 +
ctypes，不引入第三方依赖；非 Windows、UNC 网络路径、无权限或驱动不支持时
一律返回 ``unknown``，由调用方按机械盘保守策略处理。

探测结果按盘符在进程内缓存；测试可通过模块级 ``_detect_override`` 或
``OV_STORAGE_POLICY=hdd|ssd`` 强制覆盖，不触碰真实设备。
"""
from __future__ import annotations

import ctypes
import os
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

#: IOCTL_STORAGE_QUERY_PROPERTY
_IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
#: StorageDeviceSeekPenaltyProperty
_STORAGE_DEVICE_SEEK_PENALTY_PROPERTY = 7
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x80
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


@dataclass(frozen=True)
class StorageProfile:
    """一个源/目标目录所在卷的介质画像。"""

    kind: str  # hdd | ssd | unknown
    seek_penalty: bool
    source: str  # device | override | fallback

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "seek_penalty": self.seek_penalty,
            "source": self.source,
        }


#: 测试注入点：``(path) -> StorageProfile | None``。返回 None 表示继续真实探测。
_detect_override = None


def reset_storage_cache() -> None:
    """清空按盘符缓存（测试或设备热插拔后调用）。"""
    _detect_drive.cache_clear()


def _override_profile(raw: str | None) -> StorageProfile | None:
    policy = str(raw or "").strip().lower()
    if policy == "hdd":
        return StorageProfile(kind="hdd", seek_penalty=True, source="override")
    if policy == "ssd":
        return StorageProfile(kind="ssd", seek_penalty=False, source="override")
    return None


def _drive_of(path: Path) -> str:
    """取本地盘符；UNC、相对路径、非盘符挂载点一律返回空串。"""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return ""
    drive = str(resolved.drive or "")
    if re.fullmatch(r"[A-Za-z]:", drive):
        return drive.upper()
    return ""


def _unknown(source: str = "fallback") -> StorageProfile:
    # 未知按机械盘保守处理：seek_penalty=True，调用方走单读者。
    return StorageProfile(kind="unknown", seek_penalty=True, source=source)


def detect_storage(path: Path) -> StorageProfile:
    """探测 ``path`` 所在卷是机械盘还是固态盘。

    优先级：测试注入 > ``OV_STORAGE_POLICY`` 强制 > Windows 设备查询 > 回退 unknown。
    结果按盘符缓存；``OV_STORAGE_POLICY`` 是显式覆盖，不写入设备缓存。
    """
    if _detect_override is not None:
        profile = _detect_override(Path(path))
        if profile is not None:
            return profile
    forced = _override_profile(os.environ.get("OV_STORAGE_POLICY"))
    if forced is not None:
        return forced
    drive = _drive_of(Path(path))
    if not drive:
        return _unknown()
    return _detect_drive(drive)


@lru_cache(maxsize=32)
def _detect_drive(drive: str) -> StorageProfile:
    """按盘符探测一次；失败回退 unknown（保守=机械盘）。"""
    if sys.platform != "win32":
        return _unknown()
    try:
        penalty = _query_seek_penalty(drive)
    except Exception:  # noqa: BLE001 - 设备查询失败不得影响任务
        penalty = None
    if penalty is None:
        return _unknown()
    return StorageProfile(
        kind="hdd" if penalty else "ssd",
        seek_penalty=bool(penalty),
        source="device",
    )


def _query_seek_penalty(drive: str) -> bool | None:
    """查询卷的 ``IncursSeekPenalty``；失败/短结构返回 None。"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _StoragePropertyQuery(ctypes.Structure):
        _fields_ = [
            ("PropertyId", ctypes.c_uint32),
            ("QueryType", ctypes.c_uint32),
            ("AdditionalParameters", ctypes.c_ubyte * 1),
        ]

    class _SeekPenaltyDescriptor(ctypes.Structure):
        _fields_ = [
            ("Version", ctypes.c_uint32),
            ("Size", ctypes.c_uint32),
            ("IncursSeekPenalty", ctypes.c_ubyte),
        ]

    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.DeviceIoControl.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    kernel32.DeviceIoControl.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    volume = "\\\\.\\" + drive.rstrip("\\")
    handle = kernel32.CreateFileW(
        volume, 0, 0x1 | 0x2, None, _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None,
    )
    if handle in (None, _INVALID_HANDLE_VALUE):
        return None
    try:
        query = _StoragePropertyQuery()
        query.PropertyId = _STORAGE_DEVICE_SEEK_PENALTY_PROPERTY
        query.QueryType = 0  # PropertyStandardQuery
        desc = _SeekPenaltyDescriptor()
        returned = ctypes.c_uint32(0)
        ok = kernel32.DeviceIoControl(
            handle, _IOCTL_STORAGE_QUERY_PROPERTY,
            ctypes.byref(query), ctypes.sizeof(query),
            ctypes.byref(desc), ctypes.sizeof(desc),
            ctypes.byref(returned), None,
        )
        if not ok or returned.value < ctypes.sizeof(_SeekPenaltyDescriptor):
            return None
        if int(desc.Size or 0) < ctypes.sizeof(_SeekPenaltyDescriptor):
            return None
        return bool(desc.IncursSeekPenalty)
    finally:
        kernel32.CloseHandle(handle)
