"""引擎工厂：交给可插拔引擎宿主（``engine_pack.host``）。

引擎设置优先级：**界面切换后的 ``data/config.json:engine`` > ``OV_ENGINE`` 环境变量 > auto**

* ``auto``  —— 探测主机 → 按引擎包 rank/厂商匹配选包 → 失败回退 ``builtin-cpu``
* ``cpu``   —— 历史别名，等价 ``builtin-cpu``
* ``dml``   —— 历史别名，等价 ``win-x64-amd-dml``
* 其它值    —— 引擎包 id（``runtimes/<id>/manifest.json``）
"""
from __future__ import annotations

from ... import settings


def create_engine(name: str | None = None):
    from .engine_pack.host import create_engine as _create

    return _create(name if name is not None else settings.get_engine_setting())


def describe() -> dict:
    from .engine_pack.host import describe as _describe

    return _describe()
