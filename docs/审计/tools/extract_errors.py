"""静态提取源表达式，不执行用户代码；输出 JSON 和逐项评级 Markdown。

``--check`` 模式不写任何文件：只把抽出的**用户可见文案**喂给反面模式扫描
（英文异常类名 / Errno / None / nan / Traceback / 裸 HTTP 状态码 / 长句缺句号 /
单行超长），命中即打印 ``文件:行: 命中原因`` 并以 1 退出。CI 用这个模式守门。
"""
import argparse
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parents[1]

#: 动态部分（humanize(e)/errText(e)/路径变量）的占位符：静态审查看不到运行时文本
DYN = "…"

#: 这些结束符算“说完了一句”；缺省时只有长句/多分句才判不合格（短名词短语不强制句号）
SENTENCE_END = ("。", "！", "？")

#: 直接 ``raise`` 且消息会原样进用户可见 detail 的异常类型（扫描/目录读取入口）。
#: 只抽这几种；内部校验、日志用的技术异常不当作界面文案。
USER_FACING_RAISES = {"FileNotFoundError", "NotADirectoryError", "PermissionError", "OSError"}

#: 用户可见文案忌讳的写法：内部实现细节泄漏到界面上
BAD_PATTERNS = [
    (re.compile(r"\b[A-Z][A-Za-z]*(?:Error|Exception)\b"), "出现英文异常类名"),
    (re.compile(r"\bErrno\b"), "出现 Errno"),
    (re.compile(r"\bNone\b|\bnull\b|\bnan\b"), "出现代码空值/NaN 字面"),
    (re.compile(r"Traceback"), "出现堆栈字样"),
    (re.compile(r"HTTP\s*\d{3}"), "裸露 HTTP 状态码"),
]


def visible_of(node):
    """AST 节点 → 用户大致能看到的文本；动态值用 DYN 占位。"""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else DYN
    if isinstance(node, ast.FormattedValue):
        return visible_of(node.value)
    if isinstance(node, ast.JoinedStr):
        return "".join(visible_of(v) for v in node.values)
    if isinstance(node, ast.BinOp):
        return visible_of(node.left) + visible_of(node.right)
    if isinstance(node, ast.BoolOp):
        return "".join(visible_of(v) for v in node.values)
    if isinstance(node, ast.IfExp):
        return visible_of(node.body) or visible_of(node.orelse)
    return DYN


_JS_LITERAL = re.compile(r"`(?:[^`\\]|\\.)*`|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
_JS_INTERP = re.compile(r"\$\{[^}]*\}")


def visible_js(text):
    """前端源片段 → 用户可见文案片段：每个含中文的字符串字面量各算一条。

    三元/拼接里可能有多个字面量（``a ? '原因甲' : '原因乙'``），逐个检查才准；
    纯代码字面量（'by_volume'、'；'）不含中文，直接跳过。
    """
    out = []
    for m in _JS_LITERAL.finditer(text):
        inner = _JS_INTERP.sub(DYN, m.group(0)[1:-1]).replace("\\n", " ")
        if re.search(r"[\u4e00-\u9fff]", inner) and inner not in out:
            out.append(inner)
    return out


def scan_text(text):
    """用户可见文案的反面模式扫描；返回命中原因列表（空 = 合格）。"""
    hits = []
    seen = set()
    for pattern, reason in BAD_PATTERNS:
        if pattern.search(text) and reason not in seen:
            seen.add(reason)
            hits.append(reason)
    body = text.strip()
    # 只有含汉字的片段才算「句子」；纯分隔符（`…；…`）或占位符不判句号。
    # 结尾是动态值（`${friendlyError(e)}` / `{humanize(e)}`）时无法静态判断句号，
    # 中文原因本身已是完整句子，按「已收尾」处理。
    sentence = bool(re.search(r"[\u4e00-\u9fff]", body)) and (
        len(body) >= 16 or "，" in body or "；" in body
    )
    if sentence and not (body.endswith(SENTENCE_END) or body.endswith(DYN)):
        hits.append("长句末尾缺中文句号")
    if len(body) > 120:
        hits.append(f"单行超过 120 字（{len(body)} 字）")
    return hits


items = []


def add(path, line, kind, text, visible=None):
    text = " ".join(text.split())
    items.append({
        "file": path.relative_to(ROOT).as_posix(),
        "line": line,
        "kind": kind,
        "text": text,
        "visible": " ".join((visible if visible is not None else text).split()),
    })


def extract():
    for rel in ["backend/app/api/routes.py", "backend/app/main.py", "backend/app/pipeline.py", "backend/app/core/volumes.py", "backend/app/core/report.py", "backend/app/core/fs.py"]:
        path = ROOT / rel
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = ast.unparse(node.func)
                if name == "HTTPException":
                    arg = next((k.value for k in node.keywords if k.arg == "detail"), node.args[1] if len(node.args) > 1 else None)
                    if arg:
                        add(path, node.lineno, "HTTPException", ast.get_source_segment(source, arg), visible_of(arg))
                elif name == "_log" and len(node.args) >= 3:
                    add(path, node.lineno, "Task.logs:" + ast.unparse(node.args[1]), ast.get_source_segment(source, node.args[2]), visible_of(node.args[2]))
                elif rel.endswith("volumes.py") and name in ("errors.append", "warnings.append"):
                    add(path, node.lineno, name, ast.get_source_segment(source, node.args[0]), visible_of(node.args[0]))
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                # 扫描/目录入口直接抛出的中文异常消息原样进 400 detail
                name = ast.unparse(node.exc.func)
                if name.rsplit(".", 1)[-1] in USER_FACING_RAISES and node.exc.args:
                    arg = node.exc.args[0]
                    add(path, node.lineno, "raise " + name,
                        ast.get_source_segment(source, arg), visible_of(arg))
            if isinstance(node, ast.Assign):
                targets = [ast.unparse(t) for t in node.targets]
                if "_VALIDATION_HINTS" in targets and isinstance(node.value, ast.Dict):
                    for key, value in zip(node.value.keys, node.value.values):
                        add(path, value.lineno, "校验字段类型" + ast.literal_eval(key), ast.get_source_segment(source, value), visible_of(value))
                elif any(t.endswith(".error") or t == "detail" for t in targets):
                    add(path, node.lineno, ",".join(targets), ast.get_source_segment(source, node.value), visible_of(node.value))
        if rel.endswith("main.py"):
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    for k, v in zip(node.keys, node.values):
                        if isinstance(k, ast.Constant) and k.value == "detail":
                            add(path, v.lineno, "JSONResponse.detail", ast.get_source_segment(source, v), visible_of(v))

    def expression_end(source, start):
        # toast 的第一个参数：跳过引号/模板及嵌套括号中的逗号。
        stack, quote, escape = [], None, False
        for i in range(start, len(source)):
            c = source[i]
            if quote:
                if escape:
                    escape = False
                elif c == "\\":
                    escape = True
                elif c == quote:
                    quote = None
                continue
            if c in "'\"`":
                quote = c
            elif c in "([{":
                stack.append(c)
            elif c in ")]}":
                if not stack:
                    return i
                stack.pop()
            elif c == "," and not stack:
                return i
        return len(source)

    paths = list((ROOT / "frontend/src/pages").glob("*.tsx")) + list((ROOT / "frontend/src/lib").glob("*.ts")) + [ROOT / "frontend/src/App.tsx"]
    for path in paths:
        source = path.read_text(encoding="utf-8")
        for m in re.finditer(r"toast\.(error|warning)\s*\(", source):
            raw = source[m.end():expression_end(source, m.end())]
            line = source.count("\n", 0, m.start()) + 1
            for visible in visible_js(raw):
                add(path, line, "toast." + m.group(1), raw, visible)
        # 开始按钮禁用原因也是高频用户文案，补充静态文本定位。
        if path.name in ("SplitPage.tsx", "ConvertPage.tsx"):
            for i, line_text in enumerate(source.splitlines(), 1):
                if "? '" in line_text and any(w in line_text for w in ["先", "校验", "扫描", "核对", "不能", "目录"]):
                    for visible in visible_js(line_text) or [line_text.strip()]:
                        add(path, i, "开始按钮/状态提示", line_text.strip(), visible)
    items.sort(key=lambda x: (x["file"], x["line"], x["kind"]))
    return items


def rating(item):
    s = item["text"]
    obj = any(w in s for w in ["任务", "目录", "文件", "分件表", "案卷", "参数", "{vol", "{fs.name", "{f.name", "{target", "输出", "页号", "页数"])
    happened = any(w in s for w in ["失败", "错误", "异常", "不能为空", "必须", "不存在", "无效", "超出", "不正确", "为空", "不支持", "未通过", "没有", "缺少", "未", "已", "正在", "只能", "未知", "应为", "不能", "不符"])
    impact = any(w in s for w in ["已跳过", "不参与", "不能开始", "才能开始", "已忽略", "未生成", "没有生成", "无法定位", "不影响", "不能清理", "未创建", "保持禁用"])
    action = any(w in s for w in ["请", "重试", "重新", "修正", "详情见", "检查后", "等它", "等待", "再开始", "先选择", "先导入", "先扫描", "查看日志", "发给"])
    return [obj, happened, impact, action]


def esc(s):
    return s.replace("|", "\\|").replace("\n", " ")


def write_reports(all_items):
    (OUT / "报错字符串清单.json").write_text(
        json.dumps([{k: v for k, v in it.items() if k != "visible"} for it in all_items],
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    rows = ["# 报错文案逐项评级（自动抽取附表）", "", "基线 706a1fa。保留源表达式及动态占位符；所有日志级别均提取，正常进度日志标为非错误，不要求四要素。对象也可由同一行文件名/卷号提供。动态 humanize/errText 不假定含影响与下一步。评级为保守静态审查，运行时原因可能补全‘发生了什么’，不能据此推定其余要素齐全。", "", "| 文件:行 / 来源 | 现文案（源表达式） | 对象 | 发生 | 影响 | 下一步 | 评级 |", "|---|---|---|---|---|---|---|"]
    changes = ["# 需改清单（全量）", "", "每个不合格项均列出；具体高频修改优先看主报告。动态异常应使用结构化对象名和动作，避免直接把内部异常拼给用户。", "", "| 文件:行 | 现文案 | 建议文案 |", "|---|---|---|"]
    bad = 0
    for item in all_items:
        bits = rating(item)
        informational = item["kind"] == "Task.logs:'info'"
        grade = "非错误进度" if informational else "合格" if all(bits) else "不合格"
        location = f'{item["file"]}:{item["line"]}'
        rows.append(f'| {location} / {esc(item["kind"])} | {esc(item["text"])} | ' + " | ".join("有" if b else "缺" for b in bits) + f" | {grade} |")
        if grade == "不合格":
            bad += 1
            if "toast" in item["kind"]:
                suggestion = "{当前文件/目录/任务}：{操作}未完成，{中文原因}。本次操作未完成；请{对应的修正或重试动作}。"
            elif "HTTPException" in item["kind"]:
                suggestion = "{请求对象}：{中文原因}，本次请求未完成。请{界面上的具体修正动作}后重试。"
            elif "导出" in item["kind"]:
                suggestion = "增加‘失败原因’和‘处理建议’列：{文件名}：{原因}，该文件未完成；请{修正动作}后重试。"
            else:
                suggestion = "{卷号/文件名/任务号}：{原中文原因}；{该文件/卷/附加产物是否完成}。请{修正动作}，详情见运行日志。"
            changes.append(f'| {location} | {esc(item["text"])} | {suggestion} |')
    (OUT / "报错文案逐项评级.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (OUT / "报错文案需改清单.md").write_text("\n".join(changes) + "\n", encoding="utf-8")
    print(f"EXTRACTED {len(all_items)}; NEED_CHANGE {bad}")
    return bad


def main(argv=None):
    parser = argparse.ArgumentParser(description="提取用户可见报错文案并做静态检查")
    parser.add_argument("--check", action="store_true", help="只扫描反面模式，有命中则退出码 1")
    args = parser.parse_args(argv)
    all_items = extract()
    if args.check:
        # 任务日志是技术详情（允许异常类名/栈信息），只检查界面文案
        checked = [it for it in all_items if not it["kind"].startswith("Task.logs:")]
        bad = 0
        for item in checked:
            for reason in scan_text(item["visible"]):
                bad += 1
                print(f'{item["file"]}:{item["line"]}: {reason}｜{item["visible"][:60]}')
        print(f"CHECKED {len(checked)}; HITS {bad}; SKIPPED_LOGS {len(all_items) - len(checked)}")
        return 1 if bad else 0
    write_reports(all_items)
    return 0


if __name__ == "__main__":
    sys.exit(main())
