"""静态提取源表达式，不执行用户代码；输出 JSON 和逐项评级 Markdown。"""
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parents[1]
items = []


def add(path, line, kind, text):
    text = " ".join(text.split())
    items.append({"file": path.relative_to(ROOT).as_posix(), "line": line, "kind": kind, "text": text})


for rel in ["backend/app/api/routes.py", "backend/app/main.py", "backend/app/pipeline.py", "backend/app/core/volumes.py", "backend/app/core/report.py"]:
    path = ROOT / rel
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if name == "HTTPException":
                arg = next((k.value for k in node.keywords if k.arg == "detail"), node.args[1] if len(node.args) > 1 else None)
                if arg:
                    add(path, node.lineno, "HTTPException", ast.get_source_segment(source, arg))
            elif name == "_log" and len(node.args) >= 3:
                add(path, node.lineno, "Task.logs:" + ast.unparse(node.args[1]), ast.get_source_segment(source, node.args[2]))
            elif rel.endswith("volumes.py") and name in ("errors.append", "warnings.append"):
                add(path, node.lineno, name, ast.get_source_segment(source, node.args[0]))
        if isinstance(node, ast.Assign):
            targets = [ast.unparse(t) for t in node.targets]
            if "_VALIDATION_HINTS" in targets and isinstance(node.value, ast.Dict):
                for key, value in zip(node.value.keys, node.value.values):
                    add(path, value.lineno, "校验字段类型" + ast.literal_eval(key), ast.get_source_segment(source, value))
            elif any(t.endswith(".error") or t == "detail" for t in targets):
                add(path, node.lineno, ",".join(targets), ast.get_source_segment(source, node.value))
    if rel.endswith("main.py"):
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value == "detail":
                        add(path, v.lineno, "JSONResponse.detail", ast.get_source_segment(source, v))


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
        add(path, source.count("\n", 0, m.start()) + 1, "toast." + m.group(1), source[m.end():expression_end(source, m.end())])
    # 开始按钮禁用原因也是高频用户文案，补充静态文本定位。
    if path.name in ("SplitPage.tsx", "ConvertPage.tsx"):
        for i, line in enumerate(source.splitlines(), 1):
            if  "? '" in line and any(w in line for w in ["先", "校验", "扫描", "核对", "不能", "目录"]):
                add(path, i, "开始按钮/状态提示", line.strip())

# 导出清单没有 error 字段：用明确的缺失记录，避免把状态列当成错误列。
add(ROOT / "backend/app/api/routes.py", 986, "导出错误列缺失", "export_task rows 未传 fs.error；report.COLUMNS 无错误列")
items.sort(key=lambda x: (x["file"], x["line"], x["kind"]))
(OUT / "报错字符串清单.json").write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def rating(item):
    s = item["text"]
    obj = any(w in s for w in ["任务", "目录", "文件", "分件表", "案卷", "参数", "{vol", "{fs.name", "{f.name", "{target", "输出", "页号", "页数"])
    happened = any(w in s for w in ["失败", "错误", "异常", "不能为空", "必须", "不存在", "无效", "超出", "不正确", "为空", "不支持", "未通过", "没有", "缺少", "未", "已", "正在", "只能", "未知", "应为", "不能", "不符"])
    impact = any(w in s for w in ["已跳过", "不参与", "不能开始", "才能开始", "已忽略", "未生成", "没有生成", "无法定位", "不影响", "不能清理", "未创建", "保持禁用"])
    action = any(w in s for w in ["请", "重试", "重新", "修正", "详情见", "检查后", "等它", "等待", "再开始", "先选择", "先导入", "先扫描", "查看日志", "发给"])
    return [obj, happened, impact, action]


def esc(s):
    return s.replace("|", "\\|").replace("\n", " ")


rows = ["# 报错文案逐项评级（自动抽取附表）", "", "基线 706a1fa。保留源表达式及动态占位符；所有日志级别均提取，正常进度日志标为非错误，不要求四要素。对象也可由同一行文件名/卷号提供。动态 humanize/errText 不假定含影响与下一步。评级为保守静态审查，运行时原因可能补全‘发生了什么’，不能据此推定其余要素齐全。", "", "| 文件:行 / 来源 | 现文案（源表达式） | 对象 | 发生 | 影响 | 下一步 | 评级 |", "|---|---|---|---|---|---|---|"]
changes = ["# 需改清单（全量）", "", "每个不合格项均列出；具体高频修改优先看主报告。动态异常应使用结构化对象名和动作，避免直接把内部异常拼给用户。", "", "| 文件:行 | 现文案 | 建议文案 |", "|---|---|---|"]
bad = 0
for item in items:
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
print(f"EXTRACTED {len(items)}; NEED_CHANGE {bad}")
