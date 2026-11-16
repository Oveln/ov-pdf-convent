# OV 双层 PDF 转换器（档案数字化版）

TIFF / PNG / JPG / 双层 PDF（可搜索 PDF）互转，**外加档案场景的分件合并**。本地 Web 工具，批量处理、流水线架构，面向非技术用户（应用内含使用帮助与《[用户操作手册](docs/手册/用户操作手册.md)》）。

**当前交付版本：1.2.3（Windows 10/11 64 位）**。交付物为安装包或绿色版压缩包，解压/安装即用、无需联网。
交付状态、产物校验与验收证据见 [`docs/交付/`](docs/交付/README.md)；更新/回滚与交付包逐文件说明见
[`docs/交付/交付包目录说明.md`](docs/交付/交付包目录说明.md)。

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

## 三个入口

| 入口 | 适合谁 | 怎么用 |
|---|---|---|
| **源码方式** | 开发 / 维护 / 排障 | 双击根目录 **`启动.bat`**（独立窗口）或 **`启动-浏览器版.bat`**（浏览器打开 `http://127.0.0.1:8000`）。首次运行自动装运行环境（需联网、需先装 [uv](https://docs.astral.sh/uv/)），之后离线可用 |
| **绿色版** | 客户现场、不想装 | 把 **`release\green\OV双层PDF转换器\` 整个目录**拷到目标机器（onedir 包，exe 不能单独拷），双击根目录 **`启动-绿色版.bat`** 或目录内 `OV双层PDF转换器.exe`；分发用 `release\green\OV双层PDF转换器_1.2.3.zip`，解压即用 |
| **安装包** | 正式分发 | 运行 `release\installer\OV双层PDF转换器_Setup_1.2.3.exe`，简体中文向导，按用户装到 `%LOCALAPPDATA%\Programs`，免管理员/UAC；同 AppId 新版覆盖升级 |


macOS / Linux 用根目录的 `start.sh` / `start-browser.sh` / `diagnose.sh`（见[快速开始](#快速开始)）。

## 目录地图

| 目录 / 文件 | 放什么 | 入库 / 可再生 |
|---|---|---|
| `backend/app/` | FastAPI 后端源码：流水线、OCR（可插拔引擎）、双层 PDF 组装、分件合并、REST + WebSocket | ✅ 入库 |
| `backend/runtimes/` | 引擎包：`<id>/manifest.json` + 运行库（`builtin-cpu` 内置，GPU 包按需安装） | ✅ 入库 / 可用脚本重建 |
| `backend/scripts/` | 开发与验收脚本（分类索引见 [`backend/scripts/README.md`](backend/scripts/README.md)，**不要搬动**） | ✅ 入库 |
| `backend/data/` | **运行时数据**：`config.json`（用户设置）、已装引擎包、输入暂存与输出、样张、测试产物 | ❌ 不入库（gitignore），可再生 |
| `frontend/` | React + Vite 前端源码 | ✅ 入库 |
| `frontend/dist/` | 前端构建产物（由后端单端口托管） | ❌ 可再生（`pnpm build` / 受限环境 `pnpm run build:native`） |
| `desktop/` | 桌面形态：`launcher.py`（平台感知启动器、`--version` / `--diagnose` / `--server-only`）、`ov-pdf-convert.spec`、`setup.iss`、`build_release.py`、图标、简体中文安装器语言文件 | ✅ 入库 |
| `desktop/languages/` | 安装器简体中文语言文件（随源码分发，避免依赖本机 Inno Setup 安装目录） | ✅ 入库 |
| `tests/backend/` `tests/ui/` `tests/delivery/` | pytest 后端测试、Playwright 模拟点击测试、交付包独立验收脚本 | ✅ 入库（`tests/.artifacts/` 除外） |
| `docs/` | 全部文档，索引见 [`docs/README.md`](docs/README.md)；截图在 `docs/img/` | ✅ 入库 |
| `docs/交付/` | **交付文档**：项目现状与架构（图+表）、交付包目录说明/更新机制、交付验收报告 | ✅ 入库 |

| `build/` | **构建中间产物**（PyInstaller work 目录等，`build_release.py` 自动生成） | ❌ 不入库，可再生 |
| `release/` | **交付包**：`installer/` 安装包、`green/` 绿色版目录与 zip | ❌ 不入库，由 `build_release.py` 生成 |
| `logs/` | 源码模式运行日志（`app.log` / `crash.log` / `diagnose.txt`，首次排障时生成） | ❌ 不入库 |
| 根 `启动*.bat`、`*.sh` | 双平台启动入口（Windows 双击即用；POSIX 用 `bash`） | ✅ 入库 |
| 根 `README.md` | 本文件：唯一的项目总览与导航 | ✅ 入库 |

> `.venv/`、`node_modules/`、`__pycache__/`、`.pytest_cache/` 等均为本机缓存，不入库。

## 快速开始

### Windows

1. 装 [uv](https://docs.astral.sh/uv/)（源码方式需要；绿色版/安装包不需要）。
2. 双击 **`启动.bat`**：独立窗口，自动起服务、无浏览器地址栏（首次会 `uv sync` 下载依赖，稍慢）。
3. 打不开时双击 **`诊断.bat`**，把弹窗内容或 `logs\diagnose.txt` 发回（探测顺序：绿色版 → 已安装版 → 源码方式）。

### macOS / Linux

```bash
bash start.sh          # 源码方式：起服务并尽量打开窗口（见下方平台说明）
bash start-browser.sh  # 浏览器版：http://127.0.0.1:8000（OV_PORT 可改端口）
bash diagnose.sh       # 诊断：环境/端口/依赖导入情况写入 logs/diagnose.txt
```

- 前置：安装 [uv](https://docs.astral.sh/uv/)；首次运行会 `uv sync` 拉取 CPython 3.12 与依赖（需联网）。
- **平台说明（重要）**：POSIX 入口**未在 macOS/Linux 实机验证**。桌面启动器 `desktop/launcher.py` 已经是平台感知的（注册表 / 托盘 / WebView 均为延迟导入，`sys.platform != "win32"` 有分支）；但**原生窗口目前只在 Windows 用 WebView2**，macOS/Linux 上会自动降级为默认浏览器打开，不会崩。绿色版与安装包目前**只在 Windows 构建**。
- Linux 若窗口方案要真原生窗口，需要 GTK/WebKitGTK 与 pywebview 的 Linux 后端；当前未接入，属于已知边界。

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
- **路径式输入**：`POST /api/scan` 直接扫本机目录（不复制、不上传），`source_folder` 提交任务；桌面窗口用 pywebview 原生对话框选路径，浏览器模式退化为上传
- **分件合并**：`PageStream` 按全局页号随机取页（一次只驻留一件的像素，200 页批量不爆内存）→ 逐件 OCR + 组装 → 案卷目录归档 → 卷合并（带件级书签）→ 卷内目录 xlsx
- **直接合并**：按目录分组，末层文件夹名 = 完全档号；支持保持结构 / 前缀+连接符 / 跳过 / 覆盖 / 生成元数据
- **预览（dry-run）**：`POST /api/tasks/preview` 只算分组与页数、不写盘不 OCR，与真跑共用同一套规划函数
- **跳过已合并**：`skip_existing` 命中直接标 `skipped`，二次跑近乎 0 耗时（不重复 OCR）
- **批量**：多文件 / 整个文件夹（webkitdirectory）/ 一键打包 zip 下载
- **本地免下载**：结果直接写入用户输出文件夹（默认 `文档\OV-PDF输出\`，可在界面修改，持久化于 `data/config.json`）
- **PDF→图像**：优先直抽内嵌原图（零重采样快路径），否则按 DPI 渲染
- **多页 TIFF**：全黑白存 CCITT G4，否则 LZW；逐页出图（PDF→PNG/JPG、TIFF→PNG）默认一个源文件一个同名文件夹（`<原文件名>/p001.png`…），勾「压缩成 ZIP」才打 zip 包（`zip_output`，包内同样是 `<原文件名>/p001.png`…）

## 构建交付包

一条命令出全套交付包（前端 → PyInstaller → 绿色版 zip → Inno 安装包）：

```powershell
cd backend
uv sync                                                   # 首次：Python 3.12 + 全部依赖（含 dev：pyinstaller / pystray）
.\.venv\Scripts\python.exe ..\desktop\build_release.py    # 一条命令，产物见 release/
```

分段开关（只重跑变化的一段，省时间）：

```powershell
.\.venv\Scripts\python.exe ..\desktop\build_release.py --skip-frontend    # 前端 dist 已最新：跳过 pnpm build
.\.venv\Scripts\python.exe ..\desktop\build_release.py --skip-app         # 应用包没变：跳过 PyInstaller
.\.venv\Scripts\python.exe ..\desktop\build_release.py --skip-installer   # 只出绿色版目录 + zip，不打安装包
```

产物（均在 `release/`，不入库）：

- `release\green\OV双层PDF转换器\` —— 绿色版 onedir 文件夹（**整个目录一起用**，含 `_internal`、`使用说明-先读我.txt`、`交付包目录说明.md`）
- `release\green\OV双层PDF转换器_1.2.3.zip` —— 绿色版压缩包（解压即用）
- `release\installer\OV双层PDF转换器_Setup_1.2.3.exe` —— **安装包（分发用，简体中文向导）**
- `release\README.md` —— 交付说明（由 `desktop/README-release.md` 模板 + 本次构建真实数据生成）

依赖与约定：

- 前端构建需 Node + pnpm（`frontend/`）；应用打包与安装包需 PyInstaller（dev 依赖组）与 **Inno Setup 6**（`winget install JRSoftware.InnoSetup`，或装到 `%LOCALAPPDATA%\Programs\Inno Setup 6\`，也认环境变量 `ISCC`）。
- **交付包必须在 Windows 上构建**（PyInstaller 产物与 Inno 安装包都面向 Windows；脚本在非 Windows 上会给出警告）。
- 构建中间产物写 `build/pyinstaller/`（可再生）。**版本号有两处且必须一致**：`desktop/setup.iss` 的 `MyAppVersion`（产物文件名/安装器版本）与 `backend/app/version.py` 的 `APP_VERSION`（界面/`--version`/`--diagnose`/`/api/system`）；构建开始时会交叉校验，不一致直接中文报错退出。
- 中文交付源文件（`setup.iss`、`安装前必读.txt`、`使用说明-先读我.txt`、`languages\ChineseSimplified.isl`）必须是 **UTF-8 with BOM**，否则 Inno Setup/记事本按 ANSI 解析会乱码；构建前会校验。
- 安装包行为：按用户安装（免管理员/免 UAC，装到 `%LOCALAPPDATA%\Programs`）；简体中文向导 + 安装前《安装前必读》；同 AppId **新版直接覆盖升级旧版**（升级前自动关闭运行中的实例，保留 `data/`）；创建开始菜单/桌面快捷方式（默认勾选）与应用和功能卸载项。
- 受限环境（沙箱/安全软件禁止 Node 管道子进程）下 Vite 会报 `spawn EPERM`，构建脚本自动回退 `pnpm run build:native`（Vite `--configLoader native`），无需手工处理。
- 前端为兼容构建：`browserslist`（chrome/edge/firefox 90+、safari 14+）+ lightningcss 降级（oklch→rgb、@layer 展开）——老浏览器也能正常显示。
- 详细构建/校验/回滚/逐文件说明见 [`docs/交付/交付包目录说明.md`](docs/交付/交付包目录说明.md)。


## 更新机制（交付后如何发新版）

本软件**离线运行，不做联网自动更新**；更新 = 换新版本的安装包/绿色包，程序目录与用户数据分离。

| 形态 | 更新方式 | 数据是否保留 |
|---|---|---|
| 安装版 | 关闭程序，直接运行新版 `OV双层PDF转换器_Setup_<新版本>.exe`；AppId 固定，原地覆盖安装（安装前自动结束旧实例） | ✅ `data/`（设置、输出目录、引擎配置）、`logs/` 保留 |
| 绿色版 | 关闭程序，把新 zip 解压到旧 `OV双层PDF转换器` 文件夹所在位置，覆盖/合并同名文件（zip 内不含 `data/`，天然保留设置） | ✅ 旧 `data/`、`logs/` 不动 |
| 回滚 | 重新安装上一版安装包，或换回上一版绿色目录；`data/config.json` 向后兼容 | ✅ 同一份 `data/` 继续用 |

发版流程（维护者）：

1. 改版本号两处并保持一致：`desktop/setup.iss` 的 `MyAppVersion`、`backend/app/version.py` 的 `APP_VERSION`；
2. 跑 `desktop/build_release.py` 全量构建（脚本自动校验版本、BOM、前端产物、zip 结构、运行残留）；
3. 按 [`docs/交付/交付包目录说明.md`](docs/交付/交付包目录说明.md) 做产物校验（SHA256、`--diagnose`、`--server-only` + `/api/system` 版本）；
4. 交付给用户：安装包（推荐）或绿色版 zip；旧版本安装包/绿色包保留至少一份用于回滚；
5. 升级/回滚/排障细节与逐文件说明见上述交付包目录说明，验收证据见 [`docs/交付/交付验收报告.md`](docs/交付/交付验收报告.md)。

## 运行

```powershell
# 日常使用：双击根目录 启动.bat（独立窗口，自动起服务，无浏览器地址栏）
# 排障/临时：双击 启动-浏览器版.bat（老方式，浏览器打开 http://127.0.0.1:8000）
# 或手动：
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

## 独立窗口（桌面形态）

`desktop/launcher.py` 是打包后的入口，也是 `启动.bat` 的入口：先起本地服务，再套一层**原生窗口**。

窗口优先级（逐级降级，任何一级失败都自动落到下一级）：

| 优先级 | 方式 | 说明 |
|---|---|---|
| 1 | `pywebview` + Edge **WebView2** | 真窗口：无地址栏、无标签页、有任务栏图标、可最小化/最大化；Win11 内置 Runtime，Win10 通常随 Edge 安装 |
| 2 | `msedge --app=` / `chrome --app=` | 用系统已装 Chromium 开应用窗口，独立 `user-data-dir`（不污染用户浏览器） |
| 3 | 默认浏览器 | 最保守兜底 |

- 强制指定：`set OV_WINDOW_MODE=webview|app|browser`，或 `launcher.py --browser`。
- 单实例：命名互斥体 + 端口探测，重复双击只会再开一个连到同一服务的窗口，不会起第二个服务。
- 窗口关闭即退出并停服务；运行期间托盘常驻（打开界面 / 退出）。
- 界面设置（默认 DPI、命名模板等）存在 WebView2 的 `storage_path`（`data/webview`），`private_mode=False` 才能持久化。
- **非 Windows**：窗口方案（WebView2 / `msedge --app`）是 Windows 专用，launcher 会直接降级到默认浏览器；注册表 / 托盘 / WebView 导入都在函数内延迟导入并有 `sys.platform != "win32"` 分支，不会硬崩。

### 打不开怎么办（2026-11-06 加固）

| 现象 | 原因 | 处理 |
|---|---|---|
| 双击后弹出标题为 **Error** 的小窗，正文 `Failed to load Python DLL ... python312.dll` | onedir 包缺 `_internal`：只把 exe 拷出来 / 点到了构建中间目录里的 exe（PyInstaller 启动器在 Python 启动前就找不到运行库，所以没有中文提示） | 用完整文件夹里的 exe（绿色版 `release\green\OV双层PDF转换器\`、或安装目录），或双击根目录 **`启动-绿色版.bat`** |
| 窗口开在看不见的地方 | 多显示器，窗口被放到副屏 | 已在启动器里固定居中到主屏 |
| 双击没反应、也没有窗口 | 服务起不来 / 端口被占 / 安全软件拦截 | 双击 **`诊断.bat`**（macOS/Linux 用 `bash diagnose.sh`），把弹窗内容或 `logs\diagnose.txt` 发回；失败时启动器也会弹窗并写 `logs\crash.log` |

启动日志：`<安装目录>\logs\app.log`（带时间戳的「阶段 1/4 … 4/4」）；崩溃：`logs\crash.log`；诊断：`logs\diagnose.txt`（源码方式对应仓库根目录 `logs\`）。

**为什么不用 Electron / Tauri**

- Electron 自带整套 Chromium：安装包 +180~250MB、内存翻倍；本软件后端是 Python，再塞一个 Node 运行时等于两套运行时并存。
- Tauri 用系统 WebView2，体积最小，但需要 Rust 工具链编译，和现有 PyInstaller + Inno Setup 流水线是两套构建体系。
- pywebview 同样用系统 WebView2，纯 Python，直接进现有流水线，增量约 2MB，窗口体验与 Electron 基本一致。

## 主要接口

> 下表是日常集成/排障最常用的接口；完整 **34 个 REST + 1 个 WebSocket** 契约见
> [`docs/交付/项目现状与架构.md`](docs/交付/项目现状与架构.md#7-rest-与-websocket-接口)。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/scan` | 扫本机目录成页流（`files[]` 带 `path/rel/pages/size/kind`，`folders[]` 按目录聚合），不上传 |
| POST | `/api/tasks/preview` | dry-run：返回分组/页数/输出路径/`new|skip|overwrite`，不写盘不 OCR |
| GET | `/api/tasks/{id}/log` | 任务运行日志（纯文本，`HH:MM:SS 级别 消息`） |
| POST | `/api/intake` | 上传扫描件得到页流（浏览器模式；桌面模式走 `/api/scan`） |
| GET/DELETE | `/api/intake/{id}` | 查询 / 释放页流 |
| POST | `/api/sheet/validate` | 回填起止页、页数、问题码，给出空洞与重叠区间（含 `mode`） |
| POST | `/api/sheet/parse` | 导入分件表 xlsx |
| POST | `/api/sheet/export` | 导出分件表 / 卷内目录 xlsx |
| GET | `/api/sheet/template` | 下载空白分件表模板 |
| POST | `/api/intake/{id}/export` | 导出**页流清单** xlsx（文件名 / 类型 / 页数 / 起止页 / 大小 / 合计） |
| POST | `/api/tasks/{id}/export` | 导出**任务清单** xlsx（文件名 / 页数 / 状态 / 输出文件 / 合计） |
| POST | `/api/tasks` | 建任务：`files`（通用）或 `intake_id`（分件合并），`target=split_merge` 时 options 带 `rows` |
| GET | `/api/tasks/{id}` `/api/tasks` | 任务详情 / 列表（分件任务额外带 `archive: {volumes, items, pages}`） |
| GET | `/api/boxes/{id}` | 文本层框（预览页叠加，返回 `page_count`） |
| GET | `/api/preview/{id}` | 输出页预览图 |
| GET | `/api/engines` | 引擎包清单：可用性、不可用原因、`auto` 会选谁、主机 GPU 事实 |
| POST | `/api/engines/active` | 切换引擎（写 `config.json:engine`，下一个任务生效） |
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

# 三、端到端脚本（对 8010；OV_BASE 可指向 8000 的打包版或绿色版 --server-only 实例）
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

# 四、交付包独立验收（安装/升级/卸载/绿色版/错误路径；详见 tests/delivery/）
.\.venv\Scripts\python.exe tests\delivery\run_acceptance.py --help
```

- 全部脚本（25 个）的用途与命令按分组整理在 [`backend/scripts/README.md`](backend/scripts/README.md)。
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
**界面**：设置页底部「模型引擎」区块 = 列表 / 可用性 / 安装进度 / 一键切换 / 镜像探活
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

窗口相关：`OV_WINDOW_MODE=auto|webview|app|browser`、`OV_PORT`（默认 8000）。
排障/自动化：`--server-only`（或 `OV_WINDOW_MODE=none`）只起本地服务、不开窗口/托盘，阻塞到进程结束；
`--version` 打印版本；`--diagnose` 生成 `logs\diagnose.txt`。打包版的实际窗口模式与降级结果写在 `logs\app.log`。

## 已知边界

- 结果预览支持 PDF 与常见图像（PNG/JPG/TIFF/BMP/WebP）缩略图；不支持的格式可下载后查看
- OCR 当前为 PP-OCRv6 small（rapidocr v3 内置模型）；更高精度档位（server 大模型/VL）按引擎适配器同一接口扩展
- 分件合并的「本卷页数」在末行未给显式区间时按总页数推算；页流与分件表不匹配时会在界面标空洞/重叠，请先修正分件表再执行
- 卷合并只在同卷 ≥2 件时产出（单件卷合并没有意义）
- 单批建议 ≤100 文件；多页 TIFF 超 500 帧自动截断保护
- macOS/Linux 入口尚未实机验证；原生窗口只在 Windows（WebView2）生效，POSIX 自动降级默认浏览器；绿色版/安装包目前只有 Windows 构建
- 安装版/绿色版均为**当前用户**安装/运行：多用户共用一台电脑时各自一份数据；卸载不删 `data/`、`logs/`（有意保留设置）
- 安装器的注册表/开始菜单/快捷方式行为需在普通桌面会话验收；受限容器（低完整性/禁止注册表写入）里安装会失败并回滚，属环境限制，见验收报告

## 文档

| 文档 | 内容 |
|---|---|
| [`docs/交付/README.md`](docs/交付/README.md) | **交付文档索引**：项目现状/架构、交付包目录与更新机制、交付验收报告 |
| [`docs/交付/项目现状与架构.md`](docs/交付/项目现状与架构.md) | 项目现状、架构图、模块地图、核心流程、接口、**外部依赖图与依赖清单** |
| [`docs/交付/交付包目录说明.md`](docs/交付/交付包目录说明.md) | **交付包逐文件说明**、数据/日志位置、安装/覆盖升级/卸载、绿色版更新、版本修改与构建、回滚、校验排障 |
| [`docs/交付/交付验收报告.md`](docs/交付/交付验收报告.md) | 1.1.0 交付验收：安装/升级/卸载、绿色版、功能、错误路径、SHA256 与证据 |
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
| [`backend/scripts/README.md`](backend/scripts/README.md) | 25 个开发/验收脚本的分组索引 |
| 应用内帮助 | 界面「帮助」页 |
