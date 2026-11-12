"""异常 → 面向档案用户的中文可操作提示（任务队列、API detail 共用）。

档案管理员看不懂 ``UnidentifiedImageError: cannot identify image file ...``。
这里把常见异常归纳成「发生了什么 + 建议怎么做」，并保留一行技术信息
（异常类型 / 原始消息）供技术支持定位；中文业务异常（如分件表为空）原样返回。
"""
from __future__ import annotations

import errno

#: 技术信息最大长度：任务队列一行放得下，也不至于把错误摘要挤出界面
MAX_TECH = 160


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


def _tech(exc: BaseException) -> str:
    msg = " ".join(str(exc).split())  # 单行化：多行异常消息会把表格撑高
    text = type(exc).__name__
    if msg:
        text += f": {msg}"
    return text[:MAX_TECH]


def humanize(exc: BaseException, *, subject: str = "") -> str:
    """返回中文提示（可选 ``subject`` 前缀，如文件名）。

    - 已知异常 → 「现象 + 下一步怎么做」
    - 已经是中文的 ``ValueError``（业务校验）→ 原样返回，不叠加技术信息
    - 其它 → 通用重试建议 + 技术信息
    """
    name = type(exc).__name__
    msg = str(exc or "")
    low = msg.lower()
    err = getattr(exc, "errno", None)
    hint: str

    if isinstance(exc, MemoryError):
        hint = "内存不足：请减少单批文件数、降低 DPI，或关闭其它占用内存的程序后重试"
    elif (
        isinstance(exc, PermissionError)
        or err in (errno.EACCES, errno.EPERM)
        or "winerror 5" in low
        or "permission denied" in low
    ):
        hint = (
            "没有访问权限：文件可能正被其它程序占用，或该目录不允许写入；"
            "请关闭占用程序、换一个输出目录，或右键以管理员身份运行"
        )
    elif (
        isinstance(exc, FileNotFoundError)
        or err == errno.ENOENT
        or "winerror 3" in low
        or "winerror 2" in low
    ):
        hint = (
            "找不到文件或目录：请确认路径拼写正确、对应磁盘可用"
            "（移动硬盘/U 盘是否已插好），路径中不要包含 \\ / : * ? \" < > |"
        )
    elif (
        isinstance(exc, (NotADirectoryError, IsADirectoryError, FileExistsError))
        or err in (errno.ENOTDIR, errno.EISDIR, errno.EEXIST)
        or "winerror 267" in low
        or "winerror 183" in low
    ):
        hint = "路径不可用：同名位置已被文件占用或不是文件夹；请换一个输出目录后重试"
    elif (
        err == errno.ENOSPC
        or "winerror 112" in low
        or "no space" in low
        or "disk full" in low
    ):
        hint = "磁盘空间不足：请清理磁盘，或换一个空间更大的输出目录后重试"
    elif isinstance(exc, TimeoutError) or "timeout" in low or "timed out" in low:
        hint = "处理超时：文件可能过大或程序正忙；请稍后重试，或分批处理"
    elif (
        "unidentifiedimage" in name.lower()
        or "cannot identify image" in low
        or "image file is truncated" in low
        or "broken data stream" in low
        or "truncated" in low
    ):
        hint = "图片文件损坏、为空或不是有效图像：请重新扫描/导出该页，或换一张图片再试"
    elif (
        "badzipfile" in name.lower()
        or "not a zip file" in low
        or "openpyxl" in low
        or "xlsx" in low
    ):
        hint = "Excel 分件表损坏或不是有效的 .xlsx 文件：请用软件里的「下载模板」重新导出后再导入"
    elif (
        "filedataerror" in name.lower()
        or "cannot open" in low
        or "failed to open" in low
        or "not a valid pdf" in low
    ):
        hint = "文件损坏或格式不正确：请先用看图/PDF 软件确认文件能正常打开，再重新导出后重试"
    elif isinstance(exc, ValueError) and _has_cjk(msg) and "invalid literal" not in low:
        # 业务校验（分件表为空 / 参数范围 / 选项非法）本身就是中文，直接透出
        hint = msg.strip()
    elif isinstance(exc, ValueError) and (
        "invalid literal for int" in low or "could not convert" in low or "invalid literal" in low
    ):
        hint = "参数格式不正确：DPI / JPEG 质量 / 旋转角度等必须是数字，请修改后重试"
    elif isinstance(exc, ValueError):
        hint = msg.strip() or "参数不正确：请检查输入后重试"
    elif isinstance(exc, OSError):
        hint = "读写文件失败：磁盘或文件可能被占用；请重试或换一个目录"
    else:
        hint = "处理失败：请重试；反复失败时请导出任务日志并联系技术支持"

    prefix = f"{subject}：" if subject else ""
    if isinstance(exc, ValueError) and _has_cjk(msg) and "invalid literal" not in low:
        return f"{prefix}{hint}"
    return f"{prefix}{hint}（技术信息：{_tech(exc)}）"
