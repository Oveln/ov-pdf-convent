"""守门：用户可见报错文案的静态检查（规范见 docs/审计/报错文案规范.md）。

两层断言：
1. 对**当前仓库**跑 ``extract_errors.py --check`` 必须零命中（新增/回归的坏文案会把它打红）；
2. 对 3 个已知坏例子断言扫描器确实抓得到，避免「规则失效 + 全绿」的假通过。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "docs" / "审计" / "tools" / "extract_errors.py"


def _tool() -> ModuleType:
    """把审计脚本当模块加载：它只做 AST / 正则静态扫描，不执行被检代码。"""
    spec = importlib.util.spec_from_file_location("extract_errors_audit", TOOL)
    assert spec and spec.loader, f"加载失败：{TOOL}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_current_copy_has_no_static_hits():
    tool = _tool()
    tool.items.clear()
    items = [it for it in tool.extract() if not it["kind"].startswith("Task.logs:")]
    assert len(items) > 150, f"只抽到 {len(items)} 条，提取器可能失效"
    problems = [
        f'{it["file"]}:{it["line"]}: {reason}｜{it["visible"][:60]}'
        for it in items
        for reason in tool.scan_text(it["visible"])
    ]
    assert problems == [], "用户可见文案有反面模式：\n" + "\n".join(problems)


def test_check_cli_exits_zero_and_reports_hits():
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, output
    assert "HITS 0" in output, output


def test_scanner_catches_english_exception_class():
    reasons = _tool().scan_text("任务失败：FileNotFoundError；本次没有生成任何文件。")
    assert "出现英文异常类名" in reasons, reasons


def test_scanner_catches_errno_and_bare_none():
    tool = _tool()
    assert "出现 Errno" in tool.scan_text("保存失败：[Errno 28] No space left on device")
    assert "出现代码空值/NaN 字面" in tool.scan_text("卷 03：页数为 None，本次没有合并。")


def test_scanner_catches_missing_sentence_stop():
    reasons = _tool().scan_text("扫描没有完成，请确认目录可读后重新扫描")
    assert "长句末尾缺中文句号" in reasons, reasons


def test_good_copy_passes():
    text = "目录 D:\\输出：没有生成任何文件；本次没有写入。请确认磁盘空间后重试。"
    assert _tool().scan_text(text) == []
