# backend/scripts 脚本索引

本目录是**开发/验收用的一次性脚本**，不是运行期依赖（后端服务代码在 `backend/app/`）。
共 **25 个 `.py`**，按用途分 5 组；`__pycache__/` 是解释器缓存，可随时删。

> **不要搬动这些文件**：脚本普遍用 `Path(__file__).resolve().parent.parent` 反推
> `backend/data/samples`、`backend/data/exam120` 等路径，换目录会直接跑不起来。
> 想分类请看本索引，不要建子目录。

## 通用约定

- **工作目录**：先 `cd backend`，命令里的相对路径都以 `backend/` 为基准。
- **解释器**：`uv run python scripts\xxx.py`；或已验证环境 `backend\.venv\Scripts\python.exe scripts\xxx.py`（Windows）。macOS/Linux 用 `.venv/bin/python`。
- **需要先起服务的脚本**：`e2e*`、`rot_probe*`、`exam120_ocr_bulk.py`、`ui_probe.py`。服务地址默认 `http://127.0.0.1:8000`，可用环境变量 `OV_BASE` 覆盖（历史验收多用 8010/8015/8016）。起服务：
  `.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8016`
- **产物**：全部写 `backend/data/`（已 gitignore、可再生）。样张在 `backend/data/samples/`，考卷舞台在 `backend/data/exam120/`，基准 JSON 在 `backend/data/` 下。
- **后端单测 / UI 点击测试**不在本目录：`tests/backend`（pytest）与 `tests/ui`（Playwright），见根 README「测试」。
- 一次性核查组里带「2026-xx」数据的脚本依赖历史测试数据（考卷 120 需 `D:\projects\ov-archive\...` 或 `exam120_stage.py` 搭好的舞台），换机器需先准备数据。

## 1. e2e 端到端（7 个）

对**真实运行中的服务**做黑盒验收：建任务、轮询、读产物、断言文本层/命名/性能。**全部需要服务在线**。

| 脚本 | 用途 | 典型命令 |
|---|---|---|
| `e2e.py` | 端到端 9 用例：样张 → 建任务 → 轮询 → 验证双层 PDF 文本层 → 打印指标 | `uv run python scripts\e2e.py` |
| `e2e_convert.py` | 通用转换页预览/落盘一致性（9 用例）：保持源目录结构 + 原名、只换扩展名；预览 `out_path` == 真跑 | `set OV_BASE=http://127.0.0.1:8016` 后 `uv run python scripts\e2e_convert.py` |
| `e2e_split.py` | 分件合并端到端：40 页页流 + 客户分件表 → 12 件 / 3 卷 / 卷内目录 xlsx | `uv run python scripts\e2e_split.py` |
| `e2e_align.py` | 路径式批量合并操作流验收（87 项断言）：扫描 / 直接合并 / 列号 / 预览 == 真跑 / 日志 / 重跑跳过 | `uv run python scripts\e2e_align.py` |
| `e2e_naming.py` | 命名与落盘规则 7 用例：keep_structure / 前缀+连接符 / 落输出根 / 预览一致 | `uv run python scripts\e2e_naming.py` |
| `e2e_rotate.py` | 旋转/判向矩阵 12 用例：EXIF/TIFF Orientation、像素旋转自动判向、`/Rotate` 快路径、关闭自动转正 | `uv run python scripts\e2e_rotate.py` |
| `e2e_exam120.py` | 集成考卷 120 全量验收（A 基线 / B 直接合并 / C 分件合并 / D 转换矩阵 / E 压力异常 / F 双层 OCR），支持 `--only`、`--skip` | `uv run python scripts\exam120_stage.py`（先搭舞台）→ `uv run python scripts\e2e_exam120.py --only B,C` |

## 2. 引擎包（4 个）

可插拔 OCR 引擎（`backend/runtimes/<id>/manifest.json`）的安装、构建与同题基准。设计见 `docs/设计/可插拔引擎-设计.md`。

| 脚本 | 用途 | 典型命令 |
|---|---|---|
| `install_engine_pack.py` | 一条命令装引擎包运行库：国内镜像自动选源、断点续传、sha256 校验、失败回滚；`--list-mirrors` 只探镜像，`--whl` 离线安装 | `uv run python scripts\install_engine_pack.py --id win-x64-amd-dml` |
| `build_runtime_pack.py` | 把一份 onnxruntime 构建（已装环境或 wheel）搬成引擎包，自动写 `files[].sha256/size` 并刷新 version | `uv run python scripts\build_runtime_pack.py --id win-x64-amd-dml --wheel D:\tmp\ort.whl` |
| `bench_engine_pack.py` | 同一套代码在不同引擎后端上跑同一样张：每页耗时 + 文本一致率（相对第一个成功引擎）。结果 `backend/data/bench_engine_pack.json` | `uv run python scripts\bench_engine_pack.py --engines builtin-cpu,win-x64-amd-dml` |
| `check_ocr_batch.py` | 量化「跨页批处理 vs 逐页」的耗时/文本/框偏差，决定 `batch_pages` 值不值得开（默认关） | `uv run python scripts\check_ocr_batch.py --engine win-x64-amd-dml --batch-pages 8` |

## 3. 基准与批处理（3 个）

| 脚本 | 用途 | 典型命令 |
|---|---|---|
| `bench.py` | CPU 引擎基准：同一样张多轮，输出每页耗时（第 1 个参数 = 轮数，默认 3） | `uv run python scripts\bench.py` / `... scripts\bench.py 5` |
| `bench2.py` | 实验：300dpi 等效大图下 det 边长与 rec batch 对 CPU 吞吐的影响（rapidocr v3） | `uv run python scripts\bench2.py` |
| `exam120_ocr_bulk.py` | 考卷 120 的全量 OCR 吞吐实测（1015 页 / 120 件 / 102 卷），`split_merge + searchable` 整卷跑；需服务 8016 + `exam120_stage.py` 舞台 | `uv run python scripts\exam120_ocr_bulk.py` |

## 4. 判向与样张（5 个）

旋转 / 方向问题的实测与样张生成。`rot_probe*` 都需要服务在线（历史用 8016）。

| 脚本 | 用途 | 典型命令 |
|---|---|---|
| `make_samples.py` | 生成本地测试样张：中文 PNG ×2 + 双页 G4 TIFF，写入 `backend/data/samples/` | `uv run python scripts\make_samples.py` |
| `rot_probe.py` | 旋转 90/270 对双层 PDF 的影响实测：8 类输入走真实 API，量产物朝向/文本可读性/文本层落位 | `uv run python scripts\rot_probe.py` |
| `rot_probe2.py` | 第二轮：把产物渲成图和正立参考图做 4 向相关性比对客观判定朝向 + 文本层相似度 | `uv run python scripts\rot_probe2.py` |
| `rot_probe3.py` | 第三轮：真实形态的 `/Rotate` 页（直接改 xref，不碰 mediabox）+ 快路径 vs 渲染路径 | `uv run python scripts\rot_probe3.py` |
| `rot_probe4.py` | 第四轮收口：快路径是否忽略 `/Rotate`；栅格图像素旋转/EXIF 的字符袋与序列相似度 | `uv run python scripts\rot_probe4.py` |

## 5. 一次性核查（6 个）

不常跑，但复现历史结论 / 搭测试数据时要用。

| 脚本 | 用途 | 典型命令 |
|---|---|---|
| `test_sheet.py` | 分件表自测（**不需要起服务**）：页号解析、区间回填、全局覆盖统计、xlsx 往返；期望值来自客户模板（12 行 / 3 卷 / 40 页） | `uv run python scripts\test_sheet.py` |
| `smoke.py` | 依赖冒烟：PyMuPDF 关键 API（隐形文本 roundtrip）+ rapidocr v3 / onnxruntime providers | `uv run python scripts\smoke.py` |
| `verify_alignment.py` | 文本层字符级对齐量化：rawdict 抽每个字符 bbox，与 OCR 词框匹配统计 Δx0/Δy0 | `uv run python scripts\verify_alignment.py` |
| `ui_probe.py` | 用 Edge `--app` + CDP 驱动前端真实点一次「预览」并截图（参数：服务地址 / 文件夹 / 输出 png） | `uv run python scripts\ui_probe.py http://127.0.0.1:8016 "D:\扫描A" docs/img/10-convert-preview.png` |
| `exam120_stage.py` | 搭考卷 120 测试舞台：还原真实归档目录树（硬链接）、打基线、生成 global/volume 两份分件表与 `stage.json`（一次性，可重复） | `uv run python scripts\exam120_stage.py` |
| `exam120_oracle.py` | 独立对账口径（ORACLE）：不 `import app.*`、只读源文件，用 pymupdf + 标准库独立重算期望产物集合，产 `expected.json` | `uv run python scripts\exam120_oracle.py` |
