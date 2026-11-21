"""Validate device selection against a pack before saving or loading it."""
from dataclasses import replace


class DeviceUnavailable(RuntimeError):
    pass


def compatible_devices(pack, facts):
    # DXGI numbering is defined for DirectML only. Other providers must implement
    # their own mapping before exposing hardware as selectable.
    if pack.provider not in ('dml', 'dml_gpu'):
        return []
    return [gpu for gpu in facts.gpus if gpu.id and gpu.index is not None
            and not pack.reject_reason(replace(facts, gpus=[gpu]))]


def select_device(pack, facts, wanted='auto'):
    if pack.provider == 'cpu':
        return None
    if wanted != 'auto':
        gpu = next((g for g in facts.gpus if g.id == wanted and g.index is not None), None)
        if gpu is None:
            raise DeviceUnavailable('所选 GPU 设备已不可用，请重新选择')
        if pack.provider not in ('dml', 'dml_gpu'):
            raise DeviceUnavailable('此引擎尚不支持指定 GPU 设备')
        reason = pack.reject_reason(replace(facts, gpus=[gpu]))
        if reason:
            raise DeviceUnavailable(f'所选 GPU 设备不兼容：{reason}')
        return gpu
    return max(compatible_devices(pack, facts), key=lambda g: g.mem_mb, default=None)
