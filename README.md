# OV 双层 PDF 转换器（档案数字化版）

TIFF / PNG / JPG / 双层 PDF（可搜索 PDF）互转，**外加档案场景的分件合并**。本地 Electron 桌面工具，批量处理、流水线架构，面向非技术用户（应用内含使用帮助与《[用户操作手册](docs/手册/用户操作手册.md)》）。

**当前版本：1.3.1（Windows 10/11 64 位）**。桌面交付物为 Electron 安装程序与便携版（`pnpm electron:dist` 产出，见
[构建交付包](#构建交付包electron-便携版)）。旧 pywebview 安装包/绿色包为 1.2.3 及以前的历史交付，
相应构建管线已于 2026-11-21 移除；交付状态与验收证据见 [`docs/交付/`](docs/交付/README.md)。

## Electron 工作台重写（源码版本）

当前源码已改为 Electron 桌面外壳，参考「沃闻档案工作台」重写文字导航、两行路径表单与分块设置；任务与结果统一到「任务中心」。Python 后端继续负责 PDF/OCR，Electron 管理后端启停、原生选择器及桌面会话。

- 源码启动：安装 Node.js、pnpm 和后端虚拟环境后，运行 `pnpm install`、`pnpm --dir frontend install`，再运行 `pnpm electron:dev`，或双击 `启动.bat`。
- 界面**只跑 Electron 工作台**：浏览器版入口（`启动-浏览器版.bat` / `start-browser.sh`）与配套上传流已于 2026-11-21 移除；旧正式安装包仍为已有交付版本，源码修改不会自动替换它们。
- 设置页以“引擎 + GPU 设备”选择 OCR 算力，点击“应用配置”一起保存；同名显卡按适配器编号区分。CPU 下无需选择 GPU。运行库安装与诊断默认折叠。
- 常用设置只保留 DPI、压缩质量与主题；命名、目录布局、每卷合并在合并页调整，并行线程数放在高级设置。
- 桌面运行、隔离验证和打包步骤见 [Electron 工作台说明](docs/手册/Electron工作台.md)。

## 1.3.1 更新（2026-11）

- **安装程序**：新增 NSIS 安装包 `OV-Workbench-Setup-<版本>-x64.exe`，免管理员权限、可选安装目录，自动建桌面与开始菜单快捷方式；卸载保留用户数据。便携版继续提供。
- **代码清理**：删除一批零引用常量、函数、未使用导入与无用资源（`icons.svg`、孤儿截图），修正 `test_sheet.py` 自测漏跑页号解析、`portable-smoke` 陈旧产物名等问题，行为不变。

## 1.3.0 更新（2026-11）

- **设置页精简为「引擎 + GPU 设备」**：算力选择改成两个下拉框，一次「应用配置」一起保存；DirectML 只列出兼容设备，同名显卡按适配器编号区分。运行状态只占一行，运行库安装与诊断默认折叠。
- **常用设置只留 DPI、压缩质量与主题**：命名模板、目录布局、每卷合并回到合并页的「合并选项」，不再有重复的全局默认值；并行线程数收进高级设置。
- **应用图标**：主程序、侧车与窗口统一使用 `desktop/icon.ico`，不再显示 Electron 默认图标。

## 1.2.3 更新（2026-11）

- **分件合并 / 直接合并并行化提速（本次重点）**：原来是「一页做完取帧 → 判向 → OCR → 编码 → 写页，才开始下一页」的单线程串行，CPU 与 GPU 都吃不满；现在按「件」「组」分派到 worker 池并行，多件同时推进。
- **新增设置项「并行线程数」**：设置页可调，默认 4、范围 1–16，存 `data\config.json`（也可用环境变量 `OV_WORKERS`），任务空闲时生效。
- **一线程一 OCR 引擎**：DirectML / ONNX 会话被多线程并发喂输入时结果会串（识别参数也是引擎实例级状态），因此每个 worker 线程各持一个引擎实例、绝不共享；原来的全局 OCR 锁与单例引擎随之删除。代价是线程越多，内存 / 显存占用越高。
- **通用转换也走同一个 worker 池**：原来的固定 6 线程 CPU 池（`OV_CPU_WORKERS`）已删除；`/api/system` 与 `/api/config` 的 `cpu_workers` 字段相应改为 `workers`。
- **产物语义不变**：跳过已存在、同名自动加 `_2`、案卷合并的件级书签顺序、取消时不留半截文件，都与串行版本一致。
- **稳定性**：任务进行中禁止切换引擎（提示等任务结束，避免销毁正在用的引擎实例）；重复提交同一批任务会被幂等去重；清理任务不再误删仍被其它任务使用的上传目录。
- **界面**：「合并选项 / 转换选项」可折叠、默认收起（段头显示当前参数）；移除「本次结果」面板，进度直接回填到清单每行；任务运行中不能「开始」、不能「清空」（避免重复提交或失去停止入口）；路径框改了但没重新扫描时先重扫。

1.2.2：分件合并改为流式组装（边取页边写 PDF / TIF），万页级批量不再整批驻留内存；识别高亮框改为落盘、任务事件改为增量推送。

1.2.1：分件合并按案卷目录分卷（卷边界以目录实际页数为准，对不上直接失败不产出）；跨卷同名图片不再互相覆盖；扫描提速约 5.9 倍；扫描完成即可导出元数据。

### 1.2.0 起沿用至今的行为

- **PDF → PNG/JPG（以及 TIFF → PNG）默认改为「一个源文件一个同名文件夹」**：页文件统一命名为 `p001.png`、`p002.png`…，例如 `扫描A\项目01\001.pdf` → `输出\项目01\001\p001.png`…；单页源同样建同名文件夹。**不再**使用 `<原文件名>_p001.png` 这种「把文件名当页名前缀」的命名。
- **勾「压缩成 ZIP」**：多页源打成一个 `<原文件名>.png.zip`（JPG 为 `.jpg.zip`），压缩包里同样是 `<原文件名>/p001.png`…；解压后与不压缩时的目录结构一致，多份 zip 解到同一处不会撞名。单页源仍是一张 `<原文件名>.png`。
- **预览、跳过已存在、打包下载**都按新结构工作：预览的「输出文件」列显示每份源文件的同名文件夹（代表文件 `p001`），「跳过已存在」按同一规则判定，打包下载保留 `<原文件名>/p001.png` 这样的相对路径。
- **其余方向不变**：图像 → PDF、PDF → TIFF、PNG → TIFF、直接合并、分件合并的落盘规则都保持原样；1.1.0 及更早任务的旧产物仍可正常预览/下载。
- 这样改是为了与分件合并「一件一个名字、按件/按卷分目录」的组织方式对称，不再给每页套一层文件名前缀。

## 入口（Electron 单一入口）

| 入口 | 适合谁 | 怎么用 |
|---|---|---|
| **Electron 工作台**（源码方式） | 开发 / 维护 / 日常使用 | 双击根目录 **`启动.bat`**（= `pnpm electron:dev`：构建前端 → 启动 Electron 桌面窗口，自动拉起 Python 后端）。前置：Node.js + pnpm + 后端虚拟环境（见[快速开始](#快速开始)） |

macOS / Linux 用根目录的 `start.sh`（见[快速开始](#快速开始)）。
浏览器版入口已移除：界面依赖 Electron 桥（原生选目录/桌面偏好），不再提供网页退化路径；
后端仍可手动 `uvicorn` 起服务，仅供开发与测试（见[运行](#运行)）。

> 旧 pywebview 绿色版 / Inno 安装包（1.2.3 及以前）已停止构建：`desktop/launcher.py`、
> `build_release.py`、`setup.iss`、`启动-绿色版.bat`、`诊断.bat` 等已删除，
> 历史版本可从 git 历史恢复（移除前最后一个提交：`1c529d7`）。

## 目录地图

| 目录 / 文件 | 放什么 | 入库 / 可再生 |
|---|---|---|
| `backend/app/` | FastAPI 后端源码：流水线、OCR（可插拔引擎）、双层 PDF 组装、分件合并、REST + WebSocket | ✅ 入库 |
| `backend/runtimes/` | 引擎包：`<id>/manifest.json` + 运行库（`builtin-cpu` 内置，GPU 包按需安装） | ✅ 入库 / 可用脚本重建 |
| `backend/scripts/` | 开发与验收脚本（分类索引见 [`backend/scripts/README.md`](backend/scripts/README.md)，**不要搬动**） | ✅ 入库 |
| `backend/data/` | **运行时数据**：`config.json`（用户设置）、已装引擎包、输入暂存与输出、样张、测试产物 | ❌ 不入库（gitignore），可再生 |
| `frontend/` | React + Vite 前端源码 | ✅ 入库 |
| `frontend/dist/` | 前端构建产物（由后端单端口托管） | ❌ 可再生（`pnpm build` / 受限环境 `pnpm run build:native`） |
| `electron/` | Electron 主进程源码：窗口/安全策略/后端侧车托管/偏好持久化 + `preload` 窄桥 | ✅ 入库 |
| `scripts/` | Electron 开发 / 冒烟 / 构建编排脚本（`electron-*.mjs`） | ✅ 入库 |
| `desktop/` | Electron 后端侧车：`backend_server.py`（托管/就绪握手/退出协议）、`backend-server.spec`（PyInstaller 冻结）、图标 | ✅ 入库 |
| `tests/backend/` `tests/ui/` `tests/electron/` | pytest 后端测试、Playwright 模拟点击测试、Electron 桌面测试（Node + 安全 pytest） | ✅ 入库（`tests/.artifacts/` 除外） |
| `docs/` | 全部文档，索引见 [`docs/README.md`](docs/README.md)；截图在 `docs/img/` | ✅ 入库 |
| `docs/交付/` | **交付文档**：项目现状与架构（图+表）、交付验收报告 | ✅ 入库 |

| `build/` | **构建产物**（electron-builder 输出 `build/electron-dist/` 等） | ❌ 不入库，`pnpm electron:build` 可再生 |
| `logs/` | 源码模式运行日志（首次排障时生成） | ❌ 不入库 |
| 根 `启动*.bat`、`*.sh` | 双平台启动入口（Windows 双击即用；POSIX 用 `bash`） | ✅ 入库 |
| 根 `README.md` | 本文件：唯一的项目总览与导航 | ✅ 入库 |

> `.venv/`、`node_modules/`、`__pycache__/`、`.pytest_cache/` 等均为本机缓存，不入库。

## 快速开始

### Windows

1. 装 [uv](https://docs.astral.sh/uv/)（后端依赖）、[Node.js](https://nodejs.org/) 与 [pnpm](https://pnpm.io/)（Electron 外壳与前端构建）。
2. 双击 **`启动.bat`**：Electron 桌面窗口，自动构建前端并拉起 Python 后端（首次 `uv sync` + `pnpm install`，稍慢）。
3. 打不开时看 `logs\app.log` / `crash.log`，排障步骤见
   [Electron 工作台说明](docs/手册/Electron工作台.md)。

### macOS / Linux

```bash
bash start.sh          # Electron 工作台（需 Node.js + pnpm；首次自动装依赖）
```

- 前置：安装 [uv](https://docs.astral.sh/uv/)；首次运行会 `uv sync` 拉取 CPython 3.12 与依赖（需联网）。
- **平台说明（重要）**：POSIX 入口**未在 macOS/Linux 实机验证**；Electron 理论上跨平台，
  原生窗口行为以 Windows 为准，交付目前只有 Windows 构建。

## 两个核心场景

| 场景 | 说明 |
|---|---|
| **批量合并**（主界面，操作流对齐云鼎兰台 V2.0） | 选「原图像存储文件夹」→ 选「合并后存储文件夹」→ 看合并清单 → 预览/开始。两个子模式：**直接合并**（按目录各合成一份，末层文件夹名即档号）、**分件合并**（按分件表切成一件件，按档号命名） |
| **通用格式互转** | 图像 ↔ 双层 PDF、PDF → PNG/JPG/TIFF、TIFF ↔ PNG |

分件合并的选项按参考软件补全：5 个列位置（案卷级档号/文件级档号/页号/题名/自定义各在第几列）、终止页号分隔符、
保持文件夹结构、加文件夹名为前缀+连接符、跳过合并文件、合并覆盖、生成元数据。
（「89 数码专用分件合并模式」已于 2026-11-05 按客户要求前后端整体移除，代码中已无相关实现。）
详见 [`docs/对标与对齐/操作流对齐-云鼎兰台.md`](docs/对标与对齐/操作流对齐-云鼎兰台.md)。

### 分件表（客户既有格式）

| (案卷级)档号 | (文件级)档号 | 页号 | 题名 | 自定义 |
|---|---|---|---|---|
| 001-002-0001 | 001-002-0001-001 | 1 | 题名1 | 文件1 |
| 001-002-0001 | 001-002-0001-002 | 4-10 | 题名2 | 文件2 |

**字段语义（2026-11-13 与客户确认）**：源目录是「根 / 案卷目录 / 若干图片」时——

- **案卷级档号 = 根目录下的一级子目录名**，用来定位该案卷的图片目录；
- **页号 = 该案卷目录内第几张图片到第几张图片**（卷内页码，每卷从 1 起算）；
- **文件级档号不参与切片**，只在生成产物文件名时用到（命名模板 `{file_no}`）。

**按案卷目录分卷（默认路径）**：后端把每个一级子目录当作独立案卷，逐卷对账
「目录实际页数 vs 表引用最大页」——目录缺页/找不到目录时任务直接失败（不产出错误
PDF，fail-closed），卷尾多出的页只提示不阻塞；全局页号 `g_start/g_end` 按目录实际
页数累加（`backend/app/core/volumes.py`）。校验接口 `POST /api/sheet/validate` 接受
可选 `volumes: [{name, pages}]` 返回逐卷对账明细；新问题码 `volume_page_out` =
「页号超出本卷目录页数」。

**页号两种模式，后端自动判定**（源不是上述目录树时的兼容路径）：

- `global`（全表起始页单调不减）：页号是整条扫描页流中的页码；
- `volume`（存在回退）：页号是卷内页码，每卷从 1 起算；各卷按表内顺序在扫描流中首尾相接，本卷页数取末行显式区间，未给出则由「总页数 − 已知卷页数」推出。**注意：此兼容路径的卷边界由表推导，任何一卷实际页数偏差都会让后续卷静默错位——真实档案请始终使用「根/案卷目录/图片」结构让后端按目录分卷。**

行上同时给出 `start/end`（卷内页码，用户看到的数字）与 `g_start/g_end`（全局扫描页号，实际切片用）。详见 [`docs/设计/分件合并设计.md`](docs/设计/分件合并设计.md)。

## 架构

```
浏览器 React（列表式界面：分件 / 转换 / 任务 / 结果 / 设置 / 帮助）
   │ REST + WebSocket
FastAPI（单端口 8000，生产托管前端静态文件）
   │ worker 池(默认 4，可调) + 编排池(3) + 一线程一引擎（无 OCR 单锁）
raster(Pillow) → ocr(rapidocr PP-OCRv6 · 可插拔引擎包，默认 CPU) → searchable(PyMuPDF 双层组装) → render(PDF→图)
```

- **转换方向**：`split_merge`（分件合并）、`direct_merge`（直接合并）、`image2pdf`、`pdf2png`、`pdf2jpg`、`pdf2tiff`、`tiff2png`、`png2tiff`
- **方向处理**：`EXIF/TIFF Orientation` 标签转正；整页侧躺 90/270 时**产物页面方向不变**，只把图转正去 OCR，再用 `unrotate_point` 把文字锚点映射回原图、以 `insert_text(rotate=deg)` 写成旋转文本（文字认对、位置对准真实字形，见 `core/orient.py` + `core/searchable.py`）；`pdf2png/pdf2jpg/pdf2tiff` 快路径按页面 `/Rotate` 转回显示方向。开关：`auto_rotate`（默认开）、`rotate_deg`（人工改产物方向 0/90/180/270）
- **双层 PDF**：图像层（黑白→PNG/Flate，灰彩→JPEG）+ 不可见 OCR 文本层（词级定位写入，选中/复制区域与可见文字对齐）
- **路径式输入**：`POST /api/scan` 直接扫本机目录（不复制、不上传），`source_folder` 提交任务；桌面窗口用 Electron 原生对话框选路径，浏览器模式退化为上传
- **分件合并**：`PageStream` 按全局页号随机取页（一次只驻留一件的像素，200 页批量不爆内存）→ 逐件 OCR + 组装 → 案卷目录归档 → 卷合并（带件级书签）→ 卷内目录 xlsx
- **直接合并**：按目录分组，末层文件夹名 = 完全档号；支持保持结构 / 前缀+连接符 / 跳过 / 覆盖 / 生成元数据
- **预览（dry-run）**：`POST /api/tasks/preview` 只算分组与页数、不写盘不 OCR，与真跑共用同一套规划函数
- **跳过已合并**：`skip_existing` 命中直接标 `skipped`，二次跑近乎 0 耗时（不重复 OCR）
- **批量**：多文件 / 整个文件夹（webkitdirectory）/ 一键打包 zip 下载
- **本地免下载**：结果直接写入用户输出文件夹（默认 `文档\OV-PDF输出\`，可在界面修改，持久化于 `data/config.json`）
- **PDF→图像**：优先直抽内嵌原图（零重采样快路径），否则按 DPI 渲染
- **多页 TIFF**：全黑白存 CCITT G4，否则 LZW；逐页出图（PDF→PNG/JPG、TIFF→PNG）默认一个源文件一个同名文件夹（`<原文件名>/p001.png`…），勾「压缩成 ZIP」才打 zip 包（`zip_output`，包内同样是 `<原文件名>/p001.png`…）

## 构建交付包（Electron 安装版 / 便携版）

一条命令出 Windows 安装包与便携版（前端构建 → PyInstaller 冻结后端 → electron-builder 打包）：

```powershell
pnpm install && pnpm --dir frontend install   # 首次
pnpm electron:dist                            # 产物在 build/electron-dist/
```

产物（不入库）：

- `build\electron-dist\OV-Workbench-Setup-<版本>-x64.exe` —— **安装程序（推荐交付形态）**：双击安装，可选安装目录，免管理员权限，自动建桌面与开始菜单快捷方式；卸载保留用户数据；
- `build\electron-dist\OV-Workbench-<版本>-portable-x64.exe` —— 单文件便携版（自解压后运行，首次启动稍慢，适合免安装场景）；
- `build\electron-dist\win-unpacked\` —— 目录版（调试用）：整个目录一起拷贝，双击 `OV 文档工作台.exe`。

> 安装版把用户数据放在 `%APPDATA%\OV 文档工作台\backend-data`，卸载不会删除；便携版优先复用 exe 旁的 `data\` 目录。

依赖与约定：

- 构建需 Node + pnpm、后端虚拟环境（`uv sync`，含 pyinstaller dev 组）；Electron 运行时由 pnpm 拉取。**只在 Windows 构建与运行。**
- 版本号唯一来源：`backend/app/version.py` 的 `APP_VERSION`（界面 / `/api/system` / 产物文件名）。
- 打包步骤、冒烟验证与本机已知限制见 [`docs/手册/Electron工作台.md`](docs/手册/Electron工作台.md)。

> 旧 pywebview 绿色版 / Inno 安装包管线（`desktop/build_release.py`）已于 2026-11-21 移除；
> 1.2.3 历史交付的构建方式见 git 历史（`1c529d7` 及之前）。

## 更新机制（交付后如何发新版）

本软件**离线运行，不做联网自动更新**；更新 = 换新版便携目录。用户数据与程序分离：
界面偏好存 Electron 用户数据目录，输出目录等存 `data\config.json`，替换程序不动用户数据。

发版流程（维护者）：

1. 改 `backend/app/version.py` 的 `APP_VERSION`；
2. `pnpm electron:build` 全量构建；
3. 把 `build\electron-dist\win-unpacked\` 整目录（或单文件 exe）交付给用户，替换旧版即可；旧版保留一份用于回滚；
4. 历史交付验收证据见 [`docs/交付/交付验收报告.md`](docs/交付/交付验收报告.md)。

## 运行

```powershell
# 日常使用：双击根目录 启动.bat（独立窗口，自动起服务，无浏览器地址栏）
# 开发/测试需要单独起后端时手动：
cd backend
uv sync                 # 首次：自动装 CPython 3.12 + 全部依赖
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# 前端开发模式（可选；生产直接用已构建的 dist 由后端托管）
cd frontend
pnpm install
pnpm dev        # http://localhost:5173，/api 与 /ws 自动代理到 8000
```

浏览器打开 **http://127.0.0.1:8000**（dist 已构建，单端口即用）。

### 性能指标

- 状态栏常驻：吞吐（滚动 10s 均值）、CPU、累计页数、队列深度
- 任务页每行：分阶段耗时（解码 / OCR / 组装 / 渲染）

## 桌面形态：Electron

默认源码入口 `启动.bat` / `start.sh` 现在启动 Electron。主进程托管独立 Python 后端，等待就绪后加载同源工作台；支持原生目录选择、文件导出、单实例及任务运行中的退出确认。完整命令、数据位置和本机验证限制见 [Electron 工作台说明](docs/手册/Electron工作台.md)。

旧 pywebview 启动器与绿色包/安装包管线已于 2026-11-21 移除（历史交付见 git 记录）。产物位于 `build/electron-dist/`：目录版（`win-unpacked`）必须整目录分发，不能只复制一个 exe；单文件 exe 为自解压便携版。

Electron 数据目录优先复用已有配置，界面偏好由桌面专用文件持久化。帮助页显示实际数据和日志位置；每用户单实例，重复启动聚焦已有窗口。

## 主要接口

> 下表是日常集成/排障最常用的接口；完整 REST + WebSocket 契约见
> [`docs/交付/项目现状与架构.md`](docs/交付/项目现状与架构.md#7-rest-与-websocket-接口)。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/scan` | 扫本机目录成页流（`files[]` 带 `path/rel/pages/size/kind`，`folders[]` 按目录聚合），不上传 |
| POST | `/api/tasks/preview` | dry-run：返回分组/页数/输出路径/`new|skip|overwrite`，不写盘不 OCR |
| GET | `/api/tasks/{id}/log` | 任务运行日志（纯文本，`HH:MM:SS 级别 消息`） |
| POST | `/api/sheet/validate` | 回填起止页、页数、问题码，给出空洞与重叠区间（含 `mode`） |
| POST | `/api/sheet/parse` | 导入分件表 xlsx |
| POST | `/api/sheet/export` | 导出分件表 / 卷内目录 xlsx |
| GET | `/api/sheet/template` | 下载空白分件表模板 |
| POST | `/api/tasks/{id}/export` | 导出**任务清单** xlsx（文件名 / 页数 / 状态 / 输出文件 / 合计） |
| POST | `/api/tasks` | 建任务（路径式 `source_folder`，服务端直接读盘不复制），`target=split_merge` 时 options 带 `rows` |
| GET | `/api/tasks/{id}` `/api/tasks` | 任务详情 / 列表（分件任务额外带 `archive: {volumes, items, pages}`） |
| GET | `/api/boxes/{id}` | 文本层框（预览页叠加，返回 `page_count`） |
| GET | `/api/preview/{id}` | 输出页预览图 |
| GET | `/api/engines` | 引擎包清单：可用性、不可用原因、`auto` 会选谁、主机 GPU 事实 |
| POST | `/api/engines/active` | 保存 `engine` 与可选 `gpu_device`（`auto` 或 DXGI LUID），校验后一起写入配置，下一个任务生效 |
| POST | `/api/engines/install` | 后台安装引擎包运行库（国内镜像自动选源），返回 `job_id` |
| GET | `/api/engines/install/{job_id}` | 安装进度（stage/pct/日志/结果/错误） |
| GET | `/api/engines/mirrors` | 逐个 PyPI 镜像探活（排障：哪个源通、最新版本） |

## 测试

```powershell
cd backend
# 一、后端单元 + 接口集成（pytest：1.2.3 交付基线 573 passed，需 8010 服务在线）
#     81 条接口用例需要在线服务（默认 8010）；未起服务时这部分跳过。
#     先另开窗口起服务：backend> .\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8010
.\.venv\Scripts\python.exe -m pytest tests/backend -q
#     受限环境（沙箱/安全软件禁止命名管道、0700 临时目录不可写）用启动器：
$env:OV_QA_TMPDIR="D:\projects\ov-pdf-convent\.tmp\qa"
.\.venv\Scripts\python.exe tests\run_backend_pytest.py -q
#     2 条 engine_pack Pipe 用例在受限环境会失败（WinError 5）——环境限制，正常桌面机应全过。

# 二、模拟真人点击（Playwright + 系统 Edge，59 用例设计规模，约 120s；--only h 只跑引擎管理）
.\.venv\Scripts\python.exe tests\ui\run_all.py

# 三、端到端脚本（对 8010；OV_BASE 可覆盖服务地址）
.\.venv\Scripts\python.exe scripts\make_samples.py   # 造样张（中文 PNG/JPG + 双页 G4 TIFF）
.\.venv\Scripts\python.exe scripts\test_sheet.py     # 分件表解析/校验/导出单测（含客户模板）
.\.venv\Scripts\python.exe scripts\e2e.py            # 端到端（文本层/批量/合并/落盘/zip）
.\.venv\Scripts\python.exe scripts\e2e_convert.py    # 转换矩阵（1.2.0 基线 40/40）
.\.venv\Scripts\python.exe scripts\e2e_split.py      # 分件合并：40 页 → 12 件 / 3 卷 / 卷内目录
.\.venv\Scripts\python.exe scripts\e2e_naming.py     # 命名契约（1.2.0 基线 38/38）
.\.venv\Scripts\python.exe scripts\e2e_align.py      # 操作流对齐（87 项断言）
.\.venv\Scripts\python.exe scripts\e2e_rotate.py     # 旋转/判向矩阵（42 项断言）
.\.venv\Scripts\python.exe scripts\verify_alignment.py  # 文本层字符级对齐量化验证
.\.venv\Scripts\python.exe scripts\bench.py          # CPU 基准

```

- 全部脚本（19 个）的用途与命令按分组整理在 [`backend/scripts/README.md`](backend/scripts/README.md)。
- 测试报告与证据见 [`docs/README.md`](docs/README.md) 的「测试报告」分组；1.1.0 交付验收见
  [`docs/交付/交付验收报告.md`](docs/交付/交付验收报告.md)。


## 引擎路线

引擎是**可插拔**的：宿主只认 `runtimes/<id>/manifest.json`，「换 GPU 就换一个引擎包目录」，
不需要重装主程序（设计见 [`docs/设计/可插拔引擎-设计.md`](docs/设计/可插拔引擎-设计.md)）。

| 档位 | 状态 | 说明 |
|---|---|---|
| CPU（PP-OCRv6, rapidocr v3） | ✅ 默认 + 兜底 | 端到端 ≈650ms/页（含解码/组装）；det 1280/max + rec batch16。`runtimes/builtin-cpu` |
| **DirectML**（`runtimes/win-x64-amd-dml`） | 🧩 适配器已实装，运行库需另装 | 走 DX12，AMD/Intel/NVIDIA 通吃；实测 OCR 88ms/页 vs CPU 233ms/页，端到端 586 vs 652ms/页（7900XTX）。交付包只带 manifest+adapter，在「设置 → 引擎」或 `POST /api/engines/install` 装 onnxruntime-directml 后可用；换 GPU 只换这个目录 |
| WebGPU / ROCm / Vulkan / CUDA | 🧩 同一契约待接入 | 新增后端=加目录+写 `adapter.py`，宿主零改动 |

```powershell
cd backend
# ① 一条命令装 DirectML 运行时（国内镜像自动选源 + 断点续传 + sha256 校验 + 失败回滚）
.\.venv\Scripts\python.exe scripts\install_engine_pack.py --id win-x64-amd-dml
#    探源/离线安装：
#    --list-mirrors        # 清华/中科大/阿里云/腾讯云/华为云/PyPI 谁通
#    --whl D:\tmp\onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl
# ② 同题基准：决定这个包该不该排在 CPU 前面
.\.venv\Scripts\python.exe scripts\bench_engine_pack.py --engines builtin-cpu,win-x64-amd-dml
# ③ 批处理要不要开（默认关）：先量化精度与耗时，再改 batch_pages
.\.venv\Scripts\python.exe scripts\check_ocr_batch.py --engine win-x64-amd-dml --batch-pages 8
```

`GET /api/engines` 列出每个包是否可用、不可用原因、`auto` 会选谁；
`POST /api/engines/install {"pack_id":"win-x64-amd-dml"}` 后台安装 + `GET /api/engines/install/{job_id}` 查进度。
**界面**：设置页顶部「算力引擎」选择引擎与 GPU 设备，点击「应用配置」保存。状态行显示最近加载信息；「管理运行库」折叠区提供安装进度、兼容性与镜像诊断。

设备标识保存在 `config.json:gpu_device`，默认 `auto`；DirectML 自动模式选择显存最大的兼容设备。Windows 使用 DXGI 真实适配器编号传给 ONNX Runtime，不能用显卡名称去重。设备已失效时需重新选择；切回 CPU 会清除设备选择。
（`frontend/src/components/engine/EnginePanel.tsx`）。
**批处理实测结论**：本机 DML 上为负收益（DML 按算子派发，批不减少节点数），默认 `batch_pages: 1`；
顺带会让个别行多出空格 + 置信度漂移，详见 [`docs/设计/可插拔引擎-设计.md`](docs/设计/可插拔引擎-设计.md) §8。

## 配置（环境变量）

| 变量 | 默认 | 说明 |
|---|---|---|
| `OV_ENGINE` | auto | auto（探测后选包，失败回退 CPU）/ 引擎包 id / 别名 cpu、dml |
| `OV_RUNTIME_DIR` | — | 额外引擎包目录（用户下载的包默认放 `data/runtimes`） |
| `OV_ENGINE_ISOLATION` | process | 设 `inline` 可强制同进程装配引擎包（调试用） |
| `OV_OCR_BATCH_PAGES` | 0 | 跨页批处理页数；0=按引擎包声明，1=逐页（默认，旧行为） |
| `OV_PACK_MIRROR` | — | 指定引擎包下载镜像（tuna/ustc/aliyun/tencent/huawei/pypi） |
| `OV_WORKERS` | 4 | 并行 worker 数（分件合并按件 / 直接合并按组 / 转换按文件并行；每线程一个引擎实例） |
| `OV_DEFAULT_DPI` | 300 | 无 DPI 元数据时兜底 |
| `OV_JPEG_QUALITY` | 80 | 灰彩页 JPEG 质量 |
| `OV_DATA_DIR` | backend/data | 输入暂存与输出目录 |

服务端口：Electron 每次启动随机选回环端口；手动起服务时用 uvicorn 的 `--port` 参数（如 `--port 8016`），没有 `OV_PORT` 环境变量。
旧 `--server-only` / `--diagnose` / `OV_WINDOW_MODE` 属已移除的 pywebview 启动器，不再可用。

## 已知边界

- 结果预览支持 PDF 与常见图像（PNG/JPG/TIFF/BMP/WebP）缩略图；不支持的格式可下载后查看
- OCR 当前为 PP-OCRv6 small（rapidocr v3 内置模型）；更高精度档位（server 大模型/VL）按引擎适配器同一接口扩展
- 分件合并的「本卷页数」在末行未给显式区间时按总页数推算；页流与分件表不匹配时会在界面标空洞/重叠，请先修正分件表再执行
- 卷合并只在同卷 ≥2 件时产出（单件卷合并没有意义）
- 单批建议 ≤100 文件；多页 TIFF 超 500 帧自动截断保护
- macOS/Linux 入口尚未实机验证；Electron 理论上跨平台，原生窗口行为以 Windows 为准；交付目前只有 Windows 构建
- Electron 便携版按当前用户运行；删除程序目录不影响 Electron 用户数据目录里的偏好与 `data\` 输出数据（有意保留）

## 文档

| 文档 | 内容 |
|---|---|
| [`docs/交付/README.md`](docs/交付/README.md) | **交付文档索引**：项目现状/架构、交付验收报告（历史 1.2.3 快照） |
| [`docs/交付/项目现状与架构.md`](docs/交付/项目现状与架构.md) | 项目现状、架构图、模块地图、核心流程、接口、**外部依赖图与依赖清单** |
| [`docs/交付/交付验收报告.md`](docs/交付/交付验收报告.md) | 1.1.0 交付验收：安装/升级/卸载、绿色版、功能、错误路径、SHA256 与证据（历史） |
| [`docs/手册/Electron工作台.md`](docs/手册/Electron工作台.md) | **Electron 桌面交付**：启动/构建/冒烟、数据与日志位置、安全边界、排障 |
| [`docs/README.md`](docs/README.md) | **文档总索引**（按角色 / 按主题） |
| [`docs/手册/用户操作手册.md`](docs/手册/用户操作手册.md) | 面向使用者：第一次使用三步 / 批量合并 / 通用转换 / 任务结果 / 版本更新 / 常见问题 |
| [`docs/设计/分件合并设计.md`](docs/设计/分件合并设计.md) | 分件合并设计契约：数据模型 / API 契约 / 视觉规范 / 模块地图 |
| [`docs/设计/可插拔引擎-设计.md`](docs/设计/可插拔引擎-设计.md) | 引擎包机制、DirectML/CPU 实测、批处理结论、路线图 |
| [`docs/设计/转换输出选项设计-20261110.md`](docs/设计/转换输出选项设计-20261110.md) | PDF→图片输出方式「同名文件夹 vs 压缩成 ZIP」的决策与实施结果，含 1.2.0 命名调整 |
| [`docs/对标与对齐/操作流对齐-云鼎兰台.md`](docs/对标与对齐/操作流对齐-云鼎兰台.md) | 参考软件调查 / 差距表 / 新接口 / 面板结构 |
| [`docs/对标与对齐/对标分析-云鼎兰台V2.0.md`](docs/对标与对齐/对标分析-云鼎兰台V2.0.md) | 云鼎兰台 V2.0 全貌与逐项对比、证据索引 |
| [`docs/对标与对齐/操作流评审与改进建议-20261106.md`](docs/对标与对齐/操作流评审与改进建议-20261106.md) | 31 条操作流改进建议 |
| [`docs/测试报告/测试报告.md`](docs/测试报告/测试报告.md) | 功能矩阵 / 性能基准 / 缺陷记录 |
| [`docs/测试报告/测试报告-全面测试-20261106.md`](docs/测试报告/测试报告-全面测试-20261106.md) | 892 项用例、缺陷清单 U-01…U-32 |
| [`docs/测试报告/测试报告-集成考卷120.md`](docs/测试报告/测试报告-集成考卷120.md) | 客户真实考卷 120 全量测试 |
| [`docs/测试报告/测试报告-全量回归.md`](docs/测试报告/测试报告-全量回归.md) | 全量回归（五层） |
| [`docs/测试报告/修复报告-20261106.md`](docs/测试报告/修复报告-20261106.md) | 改了什么 / 回归结果 / 仍未做 |
| [`backend/scripts/README.md`](backend/scripts/README.md) | 19 个开发/验收脚本的分组索引 |
| 应用内帮助 | 界面「帮助」页 |
