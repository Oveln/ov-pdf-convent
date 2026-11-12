#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""后端 pytest 启动器（受限环境兼容）。

为什么需要它
------------
Python 的 ``tempfile.mkdtemp`` 与 pytest 的 ``tmp_path`` 都会用 ``os.mkdir(..., 0o700)``
建目录。在部分受限环境（DSH 文件沙箱、个别企业安全软件）里，0o700 建出来的目录会被
拒绝后续访问（``PermissionError: [WinError 5]``），导致**测试还没跑就大量 error**——
这是环境限制，不是源码缺陷。

本启动器只做一件事：把 ``os.mkdir`` 的 mode 参数统一改成 0o777 后再调用 pytest，
目录隔离语义不变（唯一路径仍在临时目录下），从而让测试在受限环境也能正常运行。
普通机器上直接 ``python -m pytest tests/backend -q`` 即可，无需本脚本。

用法::

    backend\\.venv\\Scripts\\python.exe tests\\run_backend_pytest.py -q
    backend\\.venv\\Scripts\\python.exe tests\\run_backend_pytest.py tests/backend/test_core_sheet.py -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_REAL_MKDIR = os.mkdir


def _mkdir_no_private_mode(path, mode=0o777, *, dir_fd=None):  # noqa: ANN001
    return _REAL_MKDIR(path, 0o777, dir_fd=dir_fd)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not any(not a.startswith("-") for a in argv):
        argv.append(str(Path(__file__).resolve().parent / "backend"))
    if not any(a.startswith("--basetemp") for a in argv):
        base = Path(__file__).resolve().parent.parent / ".tmp" / f"pytest-{os.getpid()}"
        base.parent.mkdir(parents=True, exist_ok=True)
        argv += [f"--basetemp={base}"]
    if not any(a.startswith("-p") for a in argv):
        argv += ["-p", "no:cacheprovider"]

    os.mkdir = _mkdir_no_private_mode  # type: ignore[assignment]
    import pytest  # noqa: E402  （patch 之后再导入，确保 pytest 内部拿到的是补丁版）

    return int(pytest.main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
