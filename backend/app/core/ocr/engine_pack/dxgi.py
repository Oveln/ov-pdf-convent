"""Enumerate DXGI adapters in DirectML device_id order, with stable LUIDs."""
from __future__ import annotations

import ctypes as C
from uuid import UUID


def adapters() -> list[dict]:
    # Loaded only on Windows; no new dependency and no subprocess encoding issues.
    class GUID(C.Structure):
        _fields_ = [('data', C.c_ubyte * 16)]

    class LUID(C.Structure):
        _fields_ = [('low', C.c_uint32), ('high', C.c_int32)]

    class Desc(C.Structure):
        _fields_ = [('name', C.c_wchar * 128), ('vendor', C.c_uint32),
                    ('device', C.c_uint32), ('subsys', C.c_uint32), ('revision', C.c_uint32),
                    ('video', C.c_size_t), ('system', C.c_size_t), ('shared', C.c_size_t),
                    ('luid', LUID), ('flags', C.c_uint32)]

    def method(ptr, slot, result, *args):
        table = C.cast(ptr, C.POINTER(C.POINTER(C.c_void_p))).contents
        return C.WINFUNCTYPE(result, C.c_void_p, *args)(table[slot])

    factory = C.c_void_p()
    iid = GUID((C.c_ubyte * 16).from_buffer_copy(UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le))
    create = C.WinDLL('dxgi').CreateDXGIFactory1
    create.argtypes = [C.POINTER(GUID), C.POINTER(C.c_void_p)]
    create.restype = C.c_int32
    hr = create(C.byref(iid), C.byref(factory))
    if hr < 0:
        raise OSError(f'CreateDXGIFactory1: {hr & 0xffffffff:08x}')
    rows = []
    vendors = {0x1002: 'amd', 0x10de: 'nvidia', 0x8086: 'intel'}
    try:
        enum = method(factory, 12, C.c_int32, C.c_uint32, C.POINTER(C.c_void_p))
        index = 0
        while True:
            adapter = C.c_void_p()
            hr = enum(factory, index, C.byref(adapter))
            if hr & 0xffffffff == 0x887a0002:  # DXGI_ERROR_NOT_FOUND
                break
            if hr < 0:
                raise OSError(f'EnumAdapters1: {hr & 0xffffffff:08x}')
            try:
                desc = Desc()
                hr = method(adapter, 10, C.c_int32, C.POINTER(Desc))(adapter, C.byref(desc))
                if hr < 0:
                    raise OSError(f'GetDesc1: {hr & 0xffffffff:08x}')
                if not desc.flags & 2:  # DXGI_ADAPTER_FLAG_SOFTWARE
                    luid = ((desc.luid.high & 0xffffffff) << 32) | desc.luid.low
                    rows.append({'id': f'dxgi:{luid:016x}', 'index': index,
                                 'vendor': vendors.get(desc.vendor, 'unknown'),
                                 'name': desc.name, 'mem_mb': desc.video // 1048576})
            finally:
                method(adapter, 2, C.c_uint32)(adapter)
            index += 1  # Never renumber after excluding a software adapter.
    finally:
        method(factory, 2, C.c_uint32)(factory)
    return rows
