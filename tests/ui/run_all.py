# -*- coding: utf-8 -*-
"""一条命令跑完 OV 双层 PDF 转换器（Electron 工作台，ovDesktop 桥 mock）的全部 UI 验收场景。

用法::

    python tests/ui/run_all.py                # 全部场景
    python tests/ui/run_all.py --only a       # 只跑某个场景（a/b/c/d/e/f/g）
    python tests/ui/run_all.py --headed       # 有头模式（排障用）

产物：
    tests/.artifacts/ui/<场景>/NN-*.png      截图证据
    tests/.artifacts/ui/summary.json         机器可读结果
    tests/ui/RESULTS.md                      用例表 + 缺陷 + 体验问题（每次运行重写）
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pwlib as L  # noqa: E402

#: (模块, 场景目录, 视口, 场景标题)
PLAN = [
    ('test_flow_a_smoke', 'a-smoke', L.VIEWPORT, 'A 冒烟'),
    ('test_flow_b_convert', 'b-convert', L.VIEWPORT, 'B 转换页'),
    ('test_flow_c_split', 'c-split', L.VIEWPORT, 'C 分件页'),
    ('test_flow_d_tasks', 'd-tasks', L.VIEWPORT, 'D 任务页 / 结果页'),
    ('test_flow_e_settings', 'e-settings', L.VIEWPORT, 'E 设置页'),
    ('test_flow_f_help', 'f-help', L.VIEWPORT, 'F 帮助页'),
    ('test_flow_g_edge', 'g-edge', L.VIEWPORT, 'G 异常与边界'),
    ('test_flow_h_engine', 'h-engine', L.VIEWPORT, 'H 引擎管理'),
    ('test_flow_i_workbench', 'i-workbench', L.VIEWPORT, 'I 工作台'),
    ('test_flow_j_workspace', 'j-workspace', L.VIEWPORT, 'J 操作工作面'),
    ('test_flow_k_devices', 'k-devices', L.VIEWPORT, 'K 引擎与设备'),
]


# ---------------------------------------------------------------- 服务端夹具

def api_get(path: str):
    with urllib.request.urlopen(L.BASE_URL + path, timeout=15) as r:
        return json.loads(r.read())


def api_post(path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        L.BASE_URL + path, data=data, method='POST',
        headers={'Content-Type': 'application/json'} if data else {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def set_output_dir(path: Path) -> str:
    out = api_post('/api/config', {'output_dir': str(path)})
    return out['output_dir']


def wait_server(timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    last = ''
    while time.time() < deadline:
        try:
            api_get('/api/system')
            return
        except Exception as e:  # noqa: BLE001
            last = str(e)
            time.sleep(0.5)
    raise SystemExit(f'服务不可用（{L.BASE_URL}）：{last}')


# ---------------------------------------------------------------- 执行

def run_plan(only: set[str], headed: bool) -> list[dict]:
    runs: list[dict] = []
    for mod_name, scene, viewport, title in PLAN:
        key = mod_name.split('_')[2]
        if only and key not in only:
            continue
        t0 = time.time()
        L.reset_cases()
        # 清掉上一轮的截图，避免证据目录里混入旧图
        scene_dir = L.ART / scene
        if scene_dir.exists():
            import shutil
            shutil.rmtree(scene_dir, ignore_errors=True)
        scene_dir.mkdir(parents=True, exist_ok=True)
        try:
            mod = importlib.import_module(mod_name)
        except Exception:  # noqa: BLE001
            print(f'[加载失败] {mod_name}\n{traceback.format_exc()}')
            runs.append({'scene': scene, 'title': title, 'cases': [], 'error': traceback.format_exc(), 'duration': round(time.time() - t0, 1)})
            continue
        cases = list(L.CASES)
        print(f'\n=== {title}（{scene}）· {len(cases)} 个用例 ===')
        recs: list[L.CaseRec] = []
        try:
            with L.App(scene=scene, viewport=viewport, headed=headed) as app:
                for c in cases:
                    rec = L.run_case(app, c)
                    recs.append(rec)
                    flag = 'PASS' if rec.status == 'pass' else rec.status.upper()
                    print(f'  [{flag}] {rec.id} {rec.title}  ({rec.duration}s)')
                    if rec.status != 'pass':
                        print(f'         → {rec.error.splitlines()[0] if rec.error else ""}')
        except Exception:  # noqa: BLE001 - 浏览器起不来等
            print(f'[场景异常] {scene}\n{traceback.format_exc()}')
            recs.append(L.CaseRec(
                id=f'{scene}-SCENE', title='场景启动', steps='启动浏览器', expect='正常启动',
                status='fail', error=traceback.format_exc(limit=4)))
        runs.append({
            'scene': scene,
            'title': title,
            'cases': [r.__dict__ for r in recs],
            'duration': round(time.time() - t0, 1),
        })
    return runs


# ---------------------------------------------------------------- 报告

def rel_shot(shot: str) -> str:
    return f'../.artifacts/ui/{shot}'


def load_findings():
    try:
        import findings  # noqa: PLC0415
        return findings.FINDINGS, findings.UX_NOTES, getattr(findings, 'RUN_NOTES', [])
    except Exception:  # noqa: BLE001
        return [], [], []


def write_report(runs: list[dict], meta: dict) -> Path:
    findings, ux, run_notes = load_findings()
    all_cases = [c for r in runs for c in r['cases']]
    total = len(all_cases)
    passed = sum(1 for c in all_cases if c['status'] == 'pass')
    failed = [c for c in all_cases if c['status'] != 'pass']

    md: list[str] = []
    md.append('# OV 双层 PDF 转换器 · 工作台 UI 验收报告（Electron 桥 mock）\n')
    md.append(f'- 运行时间：{meta["started"]}（用时 {meta["elapsed"]}s）')
    md.append(f'- 目标：{L.BASE_URL}（源码版托管 frontend/dist）')
    md.append(f'- 浏览器：Playwright {meta["pw_version"]} + 系统 Edge（channel=msedge, headless）')
    md.append(f'- 视口：1440x900（主）/ 1024x768（G7 小窗）')
    md.append(f'- 输出目录夹具：`{meta["out_dir"]}`；运行结束后已恢复原输出目录 `{meta["restore_dir"]}`')
    md.append(f'- 复现命令：`python tests/ui/run_all.py`'
              f'（本报告由该命令自动重写；截图目录 `tests/.artifacts/ui/`）\n')

    md.append('## 结果总览\n')
    md.append(f'- 用例总数 **{total}**，通过 **{passed}**，失败 **{len(failed)}**，'
              f'通过率 **{(passed / total * 100) if total else 0:.1f}%**')
    for r in runs:
        rc = r['cases']
        p = sum(1 for c in rc if c['status'] == 'pass')
        md.append(f'- {r["title"]}（`{r["scene"]}`）：{p}/{len(rc)} 通过，用时 {r["duration"]}s')
    md.append('')

    md.append('## 用例判定与已知环境噪音\n')
    if run_notes:
        for i, n in enumerate(run_notes, 1):
            md.append(f'{i}. {n}')
        md.append('')

    md.append('## 用例表\n')
    md.append('| 编号 | 用例 | 步骤 | 期望 | 实际 | 结果 | 截图 |')
    md.append('| --- | --- | --- | --- | --- | --- | --- |')
    for r in runs:
        for c in r['cases']:
            shots = ' '.join(f'[图{i + 1}]({rel_shot(s)})' for i, s in enumerate(c['shots']))
            actual = (c['actual'] or '').replace('|', '\\|') or '—'
            if c['status'] != 'pass':
                first = (c['error'] or '').splitlines()[0]
                actual = f'❌ {first}'.replace('|', '\\|')
            mark = '✅' if c['status'] == 'pass' else ('⏱' if c['status'] == 'timeout' else '❌')
            md.append(f'| {c["id"]} | {c["title"]} | {c["steps"]} | {c["expect"]} | '
                      f'{actual} | {mark} | {shots or "—"} |')
    md.append('')

    if failed:
        md.append('## 失败证据\n')
        for c in failed:
            md.append(f'### {c["id"]} {c["title"]}\n')
            md.append('```text')
            md.append((c['error'] or '').strip())
            md.append('```')
            if c['console']:
                md.append('- console / pageerror：\n```text')
                md.extend(c['console'][:12])
                md.append('```')
            if c['net']:
                md.append('- 4xx/5xx 响应：\n```text')
                md.extend(c['net'][:12])
                md.append('```')
            for s in c['shots']:
                md.append(f'![{c["id"]}]({rel_shot(s)})')
            md.append('')

    md.append('## 缺陷清单\n')
    if findings:
        md.append('| 编号 | 级别 | 现象 | 复现 | console 原文 | 源码定位 | 关联用例 |')
        md.append('| --- | --- | --- | --- | --- | --- | --- |')
        for f in findings:
            md.append(f'| {f["id"]} | {f["severity"]} | {f["title"]} | {f["repro"]} | '
                      f'{f["console"] or "—"} | {f["source"]} | {f.get("cases", "—")} |')
        md.append('')
        for f in findings:
            md.append(f'**{f["id"]}（{f["severity"]}）{f["title"]}**\n')
            md.append(f'- 期望：{f["expect"]}')
            md.append(f'- 实际：{f["actual"]}')
            md.append(f'- 复现：{f["repro"]}')
            if f.get('console'):
                md.append(f'- console 原文：`{f["console"]}`')
            md.append(f'- 源码定位：{f["source"]}')
            md.append(f'- 建议：{f.get("fix", "—")}\n')
    else:
        md.append('（未登记）\n')

    md.append('## 人真的用这个软件时的别扭点\n')
    if ux:
        for i, u in enumerate(ux, 1):
            md.append(f'{i}. **{u["title"]}** — {u["detail"]}')
        md.append('')

    md.append('## 复现与证据说明\n')
    md.append('- 截图：`tests/.artifacts/ui/<场景>/NN-<描述>.png`，文件名前缀为场景内截图序号，'
              '失败用例额外有 `fail-<编号>` 截图。')
    md.append('- console / network：每个失败用例自动记录当次运行的 console.error、pageerror 与 ≥400 响应；'
              '`tests/.artifacts/ui/summary.json` 保存全部用例的原始记录。')
    md.append('- 清理行为：D7 会真实点击「清理已结束」，本次运行清掉了当时的全部已结束任务记录'
              '（未勾选「同时删除输出文件」，磁盘产物保留）；G8 取消并移除了本套件自己提交的任务。')
    md.append('- 未点击的按钮：`打开输出文件夹` / `打开`（会拉起 Windows 资源管理器窗口），'
              '只断言其存在、文案与可用状态（D4）。')
    md.append('- 未修改 frontend / backend 源码，也未建 git commit。\n')

    path = HERE / 'RESULTS.md'
    path.write_text('\n'.join(md), encoding='utf-8')
    return path


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='OV 双层 PDF 转换器 UI 验收')
    ap.add_argument('--only', default='', help='只跑指定场景，逗号分隔：a,b,c,d,e,f,g,h')
    ap.add_argument('--headed', action='store_true', help='有头模式')
    ap.add_argument('--report-only', action='store_true',
                    help='只按 tests/.artifacts/ui/summary.json 重写 RESULTS.md（不启动浏览器、不改配置）')
    args = ap.parse_args(argv)

    if args.report_only:
        data = json.loads((L.ART / 'summary.json').read_text(encoding='utf-8'))
        report = write_report(data['runs'], data['meta'])
        cases = [c for r in data['runs'] for c in r['cases']]
        passed = sum(1 for c in cases if c['status'] == 'pass')
        print(f'报告已按上次运行结果重写：{report}（{len(cases)} 用例 / {passed} 通过）')
        return 0

    only = {x.strip().lower() for x in args.only.split(',') if x.strip()}
    started = time.strftime('%Y-%m-%d %H:%M:%S')
    t0 = time.time()

    wait_server()
    L.ART.mkdir(parents=True, exist_ok=True)
    L.OUT_ROOT.mkdir(parents=True, exist_ok=True)
    original = api_get('/api/config')['output_dir']
    set_output_dir(L.OUT_ROOT)
    print(f'[夹具] 输出目录 → {L.OUT_ROOT}（原：{original}）')

    runs: list[dict] = []
    try:
        runs = run_plan(only, args.headed)
    finally:
        try:
            restored = set_output_dir(Path(original))
            print(f'[夹具] 输出目录已恢复 → {restored}')
        except Exception as e:  # noqa: BLE001
            restored = f'恢复失败: {e}'
            print(f'[夹具] {restored}')

    try:
        from importlib.metadata import version as _pkg_version
        pw_version = _pkg_version('playwright')
    except Exception:  # noqa: BLE001
        pw_version = 'unknown'

    meta = {
        'started': started,
        'elapsed': round(time.time() - t0, 1),
        'out_dir': str(L.OUT_ROOT),
        'restore_dir': original,
        'pw_version': pw_version,
    }
    L.dump_json({'meta': meta, 'runs': runs}, L.ART / 'summary.json')
    report = write_report(runs, meta)

    cases = [c for r in runs for c in r['cases']]
    passed = sum(1 for c in cases if c['status'] == 'pass')
    print('\n' + '=' * 62)
    print(f'用例 {len(cases)} · 通过 {passed} · 失败 {len(cases) - passed} · 用时 {meta["elapsed"]}s')
    for r in runs:
        rc = r['cases']
        bad = [c['id'] for c in rc if c['status'] != 'pass']
        print(f'  {r["scene"]:<11} {sum(1 for c in rc if c["status"] == "pass")}/{len(rc)} 通过'
              + (f'  失败: {", ".join(bad)}' if bad else ''))
    print(f'报告: {report}')
    print(f'截图: {L.ART}')
    print('=' * 62)
    return 0 if passed == len(cases) else 1


if __name__ == '__main__':
    raise SystemExit(main())
