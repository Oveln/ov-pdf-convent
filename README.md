# OV 双层 PDF 转换器（档案数字化版）

TIFF / PNG / JPG / 双层 PDF（可搜索 PDF）互转，**外加档案场景的分件合并**。本地 Web 工具，批量处理、流水线架构，面向非技术用户（应用内含使用帮助与《用户操作手册》）。

## 两个核心场景

| 场景 | 说明 |
|---|---|
| **批量合并**（主界面，操作流对齐云鼎兰台 V2.0） | 选「原图像存储文件夹」→ 选「合并后存储文件夹」→ 看合并清单 → 预览/开始。两个子模式：**直接合并**（按目录各合成一份，末层文件夹名即档号）、**分件合并**（按分件表切成一件件，按档号命名） |
| **通用格式互转** | 图像 ↔ 双层 PDF、PDF → PNG/JPG/TIFF、TIFF ↔ PNG |

分件合并的选项按参考软件补全：5 个列位置（案卷级档号/文件级档号/页号/题名/自定义各在第几列）、终止页号分隔符、
保持文件夹结构、加文件夹名为前缀+连接符、跳过合并文件、合并覆盖、生成元数据。
（「89 数码专用分件合并模式」已于 2026-11-05 按客户要求前后端整体移除，配置项仍接受但不再生效。）
详见 `docs/操作流对齐-云鼎兰台.md`。

## 架构

```
浏览器 React（列表式界面：分件 / 转换 / 任务 / 结果 / 设置 / 帮助）
   │ REST + WebSocket
FastAPI（单端口 8000，生产托管前端静态文件）
   │ CPU 池(6T) + OCR 锁
raster(Pillow) → ocr(rapidocr PP-OCRv6, CPU) → searchable(PyMuPDF 双层组装) → render(PDF→图)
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
- **多页 TIFF**：全黑白存 CCITT G4，否则 LZW；多页图像输出打 zip 包

## 分件表（客户既有格式）

| (案卷级)档号 | (文件级)档号 | 页号 | 题名 | 自定义 |
|---|---|---|---|---|
| 001-002-0001 | 001-002-0001-001 | 1 | 题名1 | 文件1 |
| 001-002-0001 | 001-002-0001-002 | 4-10 | 题名2 | 文件2 |

**页号两种模式，后端自动判定**：

- `global`（全表起始页单调不减）：页号是整条扫描页流中的页码；
- `volume`（存在回退，客户模板即此模式）：页号是**卷内页码**，每卷从 1 起算；各卷按表内顺序在扫描流中首尾相接，本卷页数取末行显式区间，未给出则由「总页数 − 已知卷页数」推出。

行上同时给出 `start/end`（卷内页码，用户看到的数字）与 `g_start/g_end`（全局扫描页号，实际切片用）。详见 `docs/分件合并设计.md`。

## 引擎路线

| 档位 | 状态 | 说明 |
|---|---|---|
| CPU（PP-OCRv6, rapidocr v3） | ✅ 唯一引擎 | 端到端 ≈550ms/页（含词级对齐）；det 1280/max + rec batch16。2026-11-03 按需求移除 GPU 档（历史实测数据见 docs/测试报告.md） |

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

### 打不开怎么办（2026-11-06 加固）

| 现象 | 原因 | 处理 |
|---|---|---|
| 双击后弹出标题为 **Error** 的小窗（或什么都没有） | onedir 包缺 `_internal`：只把 exe 拷出来 / 点到了 `backend\build*\ov-pdf-convert\` 里的**构建中间 exe** | 用完整文件夹里的 exe（`backend\dist-exe\OV双层PDF转换器\`），或双击根目录 **`启动-绿色版.bat`** |
| 窗口开在看不见的地方 | 多显示器，窗口被放到副屏 | 已在启动器里固定居中到主屏 |
| 双击没反应、也没有窗口 | 服务起不来 / 端口被占 / 安全软件拦截 | 双击 **`诊断.bat`**，把弹窗内容或 `logs\diagnose.txt` 发回；失败时启动器也会弹窗并写 `logs\crash.log` |

启动日志：`<安装目录>\logs\app.log`（带时间戳的「阶段 1/4 … 4/4」）；崩溃：`logs\crash.log`；诊断：`logs\diagnose.txt`。

**为什么不用 Electron / Tauri**

- Electron 自带整套 Chromium：安装包 +180~250MB、内存翻倍；本软件后端是 Python，再塞一个 Node 运行时等于两套运行时并存。
- Tauri 用系统 WebView2，体积最小，但需要 Rust 工具链编译，和现有 PyInstaller + Inno Setup 流水线是两套构建体系。
- pywebview 同样用系统 WebView2，纯 Python，直接进现有流水线，增量约 2MB，窗口体验与 Electron 基本一致。

## 主要接口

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

## 打包与分发（Windows 安装包）

```powershell
cd backend
uv add --dev pyinstaller pystray      # 首次构建才需要（已写进 dev 依赖组）
uv run python ..\desktop\make_icon.py
uv run pyinstaller --clean --noconfirm ..\desktop\ov-pdf-convert.spec   # 应用包（onedir）
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" ..\desktop\setup.iss  # 安装包（需装 Inno Setup 6：winget install JRSoftware.InnoSetup）
```

产物：
- `backend/dist/OV双层PDF转换器/` —— 应用文件夹（中间产物，绿色版可用）
- `dist/Setup/OV双层PDF转换器_Setup_1.0.0.exe` —— **安装包（分发用）**

安装包行为：按用户安装（免管理员/免 UAC，装到 `%LOCALAPPDATA%\Programs`）；同 AppId **新版直接覆盖升级旧版**（升级前自动关闭运行中的实例）；创建开始菜单/桌面快捷方式与应用和功能卸载项；版本号在 `desktop/setup.iss` 的 `MyAppVersion` 处修改。

前端为兼容构建：`browserslist`（chrome/edge/firefox 90+、safari 14+）+ lightningcss 降级（oklch→rgb、@layer 展开）——老浏览器也能正常显示。

## 测试与文档

```powershell
# 一、后端单元 + 接口集成（pytest，472 用例，约 10s）
#     需先起服务：backend> .\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8010
.\.venv\Scripts\python.exe -m pytest tests/backend -q

# 二、模拟真人点击（Playwright + 系统 Edge，54 用例，约 90s）
.\.venv\Scripts\python.exe tests\ui\run_all.py

# 三、既有端到端脚本（对 8010；OV_BASE 可指向 8000 的打包版）
cd backend
uv run python scripts\make_samples.py        # 造样张（中文 PNG/JPG + 双页 G4 TIFF）
uv run python scripts\test_sheet.py          # 分件表解析/校验/导出单测（含客户模板）
uv run python scripts\e2e.py                 # 端到端 9 用例（文本层/批量/合并/落盘/zip）
uv run python scripts\e2e_split.py           # 分件合并端到端：40 页 → 12 件 / 3 卷 / 卷内目录
uv run python scripts\e2e_align.py           # 操作流对齐验收：扫目录 / 直接合并 / 列号 / 预览 / 日志（87 项断言）
uv run python scripts\e2e_rotate.py          # 旋转/判向矩阵（42 项断言）
uv run python scripts\verify_alignment.py    # 文本层字符级对齐量化验证
uv run python scripts\bench.py               # CPU 基准
```

- 《分件合并设计》：`docs/分件合并设计.md`（数据模型 / API 契约 / 视觉规范 / 模块地图）
- 《操作流对齐》：`docs/操作流对齐-云鼎兰台.md`（参考软件调查 / 差距表 / 新接口 / 面板结构）
- 《用户操作手册》：`docs/用户操作手册.md`（面向使用者）
- 《测试报告》：`docs/测试报告.md`（功能矩阵 / 性能基准 / 缺陷记录）
- 《全面测试报告（2026-11-06）》：`docs/测试报告-全面测试-20261106.md`（892 项用例、缺陷清单 U-01…U-32）
- 《操作流评审与改进建议》：`docs/操作流评审与改进建议-20261106.md`（31 条）
- 《修复报告（2026-11-06）》：`docs/修复报告-20261106.md`（改了什么 / 回归结果 / 仍未做）
- 应用内帮助：界面「帮助」页

## 性能指标

- 状态栏常驻：吞吐（滚动 10s 均值）、CPU、累计页数、队列深度
- 任务页每行：分阶段耗时（解码 / OCR / 组装 / 渲染）

## 配置（环境变量）

| 变量 | 默认 | 说明 |
|---|---|---|
| `OV_ENGINE` | auto | auto / cpu（GPU 档已移除） |
| `OV_CPU_WORKERS` | 6 | CPU 阶段线程池 |
| `OV_DEFAULT_DPI` | 300 | 无 DPI 元数据时兜底 |
| `OV_JPEG_QUALITY` | 80 | 灰彩页 JPEG 质量 |
| `OV_DATA_DIR` | backend/data | 输入暂存与输出目录 |

## 已知边界

- 结果预览仅支持 PDF 输出（图像输出直接下载）
- OCR 当前为 PP-OCRv6 small（rapidocr v3 内置模型）；更高精度档位（server 大模型/VL）按引擎适配器同一接口扩展
- 分件合并的「本卷页数」在末行未给显式区间时按总页数推算；页流与分件表不匹配时会在界面标空洞/重叠，请先修正分件表再执行
- 卷合并只在同卷 ≥2 件时产出（单件卷合并没有意义）
- 单批建议 ≤100 文件；多页 TIFF 超 500 帧自动截断保护
