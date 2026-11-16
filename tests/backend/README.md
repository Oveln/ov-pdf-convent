# 后端单元测试 + API 集成测试（tests/backend）

覆盖 `backend/app` 的全部后端模块：`core/`（9 个模块，前端不覆盖的部分）、`pipeline.py`
的规划/预览/生命周期、`intake.py`、`settings.py`、`metrics`/`bus` 的读写面，以及
`api/routes.py` 全部 29 个操作（真发 HTTP 到已在运行的 8010 服务）。

> 设计文档与既有脚本（`backend/scripts/test_sheet.py`、`e2e*.py`）只作为**契约参考**；
> 本套件是新写的 pytest 工程，断言全部来自源码行为与文档契约，不用脚本的结论代替校验。

---

## 1. 怎么跑

```powershell
# 中文输出（PowerShell 建议先设一次）
[Console]::OutputEncoding=[Text.Encoding]::UTF8; $env:PYTHONIOENCODING='utf-8'
Set-Location D:\projects\ov-pdf-convent

# 全量（单元 + 集成），约 18~20s（含 2 次真 OCR）
backend\.venv\Scripts\python.exe -m pytest tests/backend -q

# 只看失败摘要
backend\.venv\Scripts\python.exe -m pytest tests/backend -q --tb=short

# 只跑单元测试（不依赖 8010）
backend\.venv\Scripts\python.exe -m pytest tests/backend -q -k "core or pipeline or helpers or inprocess"

# 只跑某个模块 / 某条用例
backend\.venv\Scripts\python.exe -m pytest tests/backend/test_core_sheet_parse.py -q
backend\.venv\Scripts\python.exe -m pytest "tests/backend/test_pipeline_lifecycle.py::test_queue_depth_not_leaked" -q

# 换一个后端端口（例如自测用 8011）
$env:OV_QA_BASE_URL="http://127.0.0.1:8011"
backend\.venv\Scripts\python.exe -m pytest tests/backend -q
```

**不要**用 `uv sync`：`.venv` 里依赖已齐（pytest 9.2.0 / fastapi / pymupdf 2.0 / rapidocr /
openpyxl / pillow 13 / numpy / requests）。套件用 `requests`，不是 httpx（venv 里没有 httpx）。

服务不在线时，API 用例会整体 `skip`（带原因），单元用例照常跑：

```
1 skipped, 4xx passed ...   # 例：8010 未启动
```

---

## 2. 隔离与清理策略（为什么可以放心重复跑）

| 手段 | 说明 |
| --- | --- |
| `OV_DATA_DIR` 指到会话级临时目录 | `conftest.py` 在 **import app 之前** 设环境变量（`settings` 是导入期快照），单元测试不会碰 `backend/data` 里的真实配置/历史产物 |
| 临时输出目录 | 所有任务都通过 `options.output_dir=<tmp_path>` 落盘，绝不写「文档\OV-PDF输出」 |
| `options.auto_rotate=False` + `output_format=pdf/tif` | 生命周期/下载/预览类用例完全不进 OCR，只有 `test_api_e2e_convert.py` 故意走 1~2 次真 OCR |
| `Tracker` 回收 | 每个用例结束 `DELETE /api/tasks/{id}?delete_files=true` / `DELETE /api/intake/{id}?remove_files=true` |
| 进程内直调 | 会**制造僵尸任务**的坏入参（如 `options="[]"`）改成 `asyncio.run(routes.create_task(...))` 直调，隔离在 pytest 进程里，不影响 8010 |
| 相对断言 | 8010 上可能有别的用例/僵尸任务，`/api/tasks` 条数、`metrics.queue_depth`、`purge` 结果一律按「相对变化」断言，不断言绝对值 |

**不在测试里调用的端点**：`POST /api/open_output`、`POST /api/tasks/{tid}/open_folder` 的成功分支
会调用 `os.startfile` 弹出资源管理器，只覆盖 404 分支；`GET /api/tasks/{tid}` 的「真取消」需要
长任务配合（易抖），取消语义在进程内用 `Pipeline.cancel` + 幂等 HTTP 调用覆盖。WebSocket
`/ws` 不在本次范围。

---

## 3. 覆盖矩阵

### 3.1 单元测试（`app/core` + `pipeline` 纯函数 + `intake`/`settings`）

| 文件 | 用例 | 覆盖点 |
| --- | --- | --- |
| `test_core_sheet_parse.py` | 69 | 页号解析 18 种写法/全角/`P4`/`第4页`；`global`/`volume`/`auto` 三种模式；客户模板 12 行 3 卷 40 页的 `start/end/pages/g_*` 精确断言；多未知卷按最小需求分配（11/9）；8 个问题码；空洞/重叠/覆盖统计；`SheetRow` 往返与就地回填；`_sweep/_gaps/_allocate/_detect_mode` |
| `test_core_sheet_xlsx.py` | 47 | 表头关键字识别（简/繁/带括号噪声）、「页数」列必须忽略、位置映射回退、**5 个列位置参数（1 基，0=自动）**、表头补充判定、日期/数值单元格、空行跳过、缺失文件；`sheet`/`catalog` 两种列写出（表头/冻结/列宽/对齐/序号）、`total_pages` 先回填再写、不改调用方对象、两种列格式往返一致 |
| `test_core_orient.py` | 32 | EXIF/TIFF Orientation 转正（JPEG 6/3/8/1、TIFF 6）、`rotate_cw` 90/180/270 像素级往返、`unrotate_point` 用**真实黑像素旋转**反解验证（90/270 命中 3.5,5.5）、`unrotate_box` 外接矩形、`looks_sideways`（横排/侧躺/空白页/过小/超长宽比）、`downscale`、`box_is_tall`、`vertical_ratio`、`text_score`、`align_score` 极性 |
| `test_core_searchable.py` | 13 | 页面尺寸随 DPI、文本层可 `get_text`/`search_for`、`render_mode=3`（texttrace 全为 3 且页面墨迹 0）、词级框锚点、旋转文本 `dir=(0,-1)` 且页面不扩容、`rotations` 缺省回退、metadata、仅图像 PDF 无文本层、黑白图走 PNG/Flate、页数不匹配时的截断行为 |
| `test_core_raster_render.py` | 25 | 单帧/多页 TIFF/`max_frames`/`exif=False`/源文件删除后仍可用、`frame_dpi`（PNG 元数据、缺省、上下限、字符串 dpi）、`save_png/jpg/tiff`（G4 vs LZW）、`png_bytes/jpg_bytes`、`encode_for_pdf`、PDF→图**直抽原图** vs **整页渲染**、`/Rotate` 顺时针补偿、`prefer_extract=False` |
| `test_core_archive_catalog.py` | 53 | 自然排序、`kind_of`、`page_count`（PNG/TIFF/PDF/缺失兜底）、`PageStream` 总页数/`spans`/`file_of`/越界/跨图与 PDF 取帧/资源关闭、`build_item_pdf` 元数据+旋转文字、`merge_volume_pdfs` 页数+书签+空输入、`unique_path`；`safe_filename` 14 种、`render_name` 占位符/安全化/兜底、`split_by_volume` vs `consecutive_volumes` |
| `test_core_fs_report.py` | 24 | 递归/非递归扫描、自然排序、页数统计、按目录分组、隐藏/`~$`/非图像过滤、`FileNotFoundError`/`NotADirectoryError`、`relative_of`；清单 xlsx 结构（表头/合计行/`—` 占位/KB 换算/`、` 连接/工作表名清洗/31 字截断/空表） |
| `test_core_intake_settings.py` | 22 | 页流登记保序 vs `sort=True`、`files/summary/saved`（同名去重）、`drop`（只删 `data/incoming/<ts>`）、`gc`；`get_output_dir` 优先级（config > env > 默认）、`set_output_dir` 落盘、空值/损坏 JSON/非法路径、`ensure_dirs` |
| `test_core_pipeline_plans.py` | 47 | `_output_format`/`_out_status`/`_rel_dir`/`_convert_out_path`、`load_sheet_rows`（rows 优先/excel/columns/page_sep/缺文件）、`plan_direct_groups` 4 条落盘规则+前缀+连接符+平铺、`plan_split_groups`（命名/按卷/平铺/issue 透传/**89 数码选项已 no-op**）、`plan_convert_groups`（merge 命名/zip/同名去重）、`Pipeline.preview` 三类目标 + dry-run 不写盘 + 重名告警 + 默认输出根 + JSON 可序列化 |
| `test_pipeline_lifecycle.py` | 31 | `Task.summary` 字段、`_StageMs` 并发快照、`remove/purge/_delete_task_files`（只删自家目录、路径式输入不删原件）、`_orient_frame`（关闭自动/人工旋转）、`_boxes_from_lines`（0°/90° 反算）、`_assemble_output_stream`（仅图像 PDF / 多页 TIF）、`_dispatch`（image2pdf/png2tiff/pdf2png）、`skip_existing`、真跑 `image2pdf+merge` / `split_merge`（含 `_卷内目录.xlsx`）/ `direct_merge`、全跳过仍 done、**P0/P1 回归** |
| `test_pipeline_workers.py` | 16 | **1.2.3 并行 worker 池**：`workers` 默认 4 / `OV_WORKERS` / 用户配置优先 / 越界与小数拒绝、**一线程一引擎**（不同线程不同实例、`reset_engine` 关闭全部）、**改并行度后下一个任务真的换池**（走真实任务路径；历史缺陷的回归）、任务中不换池、**按件并行**（3 方 barrier 证明多线程同时推进）、同名产物 `_2` 去重（含 `overwrite` + 盘上已存在）、**中途取消**（件内第 2 页处取消 → 无产物、无 `.part`）、直接合并按组并行、引擎切换 409 |

### 3.2 API 集成测试（真发 HTTP 到 8010）

| 文件 | 用例 | 覆盖端点 / 场景 |
| --- | --- | --- |
| `test_api_system_config.py` | 11 | `GET /api/system`、`GET /api/metrics`、`GET/POST /api/config`（空值 400、非对象 422、写-读-还原、非法路径 400、**`workers` 往返与越界 400**）、`/openapi.json` 断言全部操作注册、`POST /api/tasks/{tid}/open_folder` 404 |
| `test_api_scan_sheet.py` | 19 | `POST /api/scan`（空/不存在/是文件 400、空目录、40 页归档目录、非递归）、`POST /api/scan/export`（累加起止页 + xlsx 内容、空 400、非法入参）、`POST /api/sheet/validate`（回填/空洞/重叠/缺 body 422）、`POST /api/sheet/parse`（往返、垃圾文件 400）、`POST /api/sheet/export`（catalog 列、非法 columns 回退）、`GET /api/sheet/template` |
| `test_api_intake.py` | 8 | `POST /api/intake`（页数汇总、无文件 400）、`GET /api/intake/{iid}`、`POST /api/intake/{iid}/export`（起止页）、复用 intake 建任务、`DELETE /api/intake/{iid}`（含 `remove_files`）、三个 404 |
| `test_api_tasks_lifecycle.py` | 30 | `POST /api/tasks`（未知 target/坏 JSON/无文件/分件表空 400、DTO 校验 422、`source_folder` 两条 DEF-2、400 残留上传）、`POST /api/tasks/preview`（未知 target/非对象 options/缺源 400、dry-run 不写盘、split_merge 分组、DEF-2）、`GET /api/tasks`、`GET /api/tasks/{tid}`、`GET .../log`、`POST .../export`、`POST .../cancel`、`DELETE /api/tasks/{tid}`（含 `delete_files` 安全护栏）、`POST /api/tasks/purge`（相对断言、保留运行中）、404 链路、`/api/boxes` 缺参 422 |
| `test_api_results_preview.py` | 12 | `GET /api/results/{tid}/{name}`（PDF/TIFF/404）、`GET /api/results/{tid}/all/all.zip`（成员名）、`GET /api/boxes/{tid}`（无 OCR 时空框 + page_count）、`GET /api/preview/{tid}`（PDF→PNG、默认取第一个输出、page/dpi clamp、TIFF、zip 400、**split_merge TIF 400**） |
| `test_api_routes_inprocess.py` | 14 | 路由函数直调：非对象 options / 非法 JSON / 未知 target / 分件表空、`source_folder` 是文件或不存在（DEF-2）、`scan/export` 非法入参、`preview`（非对象 options/缺源/不存在目录）、`set_config` 空值/非法路径 —— **这些入参在 8010 上会产生僵尸任务，故在进程内验证** |
| `test_api_helpers.py` | 18 | `_safe_name`、`_file_kind`（源扩展名 vs 产物 kind）、`_file_size`（源/产物/缺失）、`_find_output`（按名/缺省/两个 404）、`_STATUS_CN` 覆盖 |
| `test_api_e2e_convert.py` | 2 | **真 OCR 端到端**：1 页样张 → `image2pdf(searchable)` → 双层 PDF（文本层 ≥20 字、texttrace 全 type=3、图像层、metadata）、`/api/boxes` 坐标归一化、预览图、清单、`all.zip`；以及 boxes 键一致性问题 |
| `test_robustness_errors.py` | 49 | **鲁棒性矩阵**：不存在的源目录/空目录/中文·空格·超长路径、损坏·0 字节·伪装扩展名图片（任务落 error + 中文原因 + 任务级摘要 + **导出日志含文件名/原因** + 队列回落）、输出目录被同名文件占用/不存在盘符、非法 options（dpi/质量/旋转/输出格式/布局/rows/非对象/非 JSON）、分件表 rows 与 total_pages 非法（500→400 回归）、损坏 xlsx、页号空洞·重叠回显、分件非法页号任务收尾、取消/二次提交/删除进行中任务（409）/404、全局 4xx/422 中文 detail、`humanize()` 异常映射单测；含**全部失败 / 部分失败 / 合并模式失败**三条日志回归 |

合计：**573 条用例**（1.2.3 基线：573 passed / 0 failed，需服务在线）。

> 历史：1.1.0 时期为 548 条（546 passed / 2 failed，2 条为沙箱禁止 `multiprocessing.Pipe` 的 `test_engine_pack` 环境限制）；1.2.2 遗留的 4 条失败已在 1.2.3 修复（见 `docs/交付/项目现状与架构.md` §10.3 T-13）。

### 3.3 缺陷回归用例索引

| 缺陷 | 用例 |
| --- | --- |
| P0 僵尸任务 + queue_depth 泄漏 | `test_pipeline_lifecycle.py::test_pipeline_stuck_on_bad_output_dir`、`::test_pipeline_bad_output_dir_should_end_in_error`(xfail strict)、`::test_queue_depth_not_leaked` |
| P0 第二入口（非对象 options） | `test_api_routes_inprocess.py::test_create_task_rejects_list_options`、`::test_create_task_rejects_null_options` |
| P1 侧躺 90/270 选反 | `test_pipeline_lifecycle.py::test_orient_frame_picks_upright_candidate`、`test_core_orient.py::test_align_score_left_aligned_boxes_score_positive` |
| P2 / P3 明细见 `RESULTS.md` | 各文件同名用例 |

---

## 4. 写新用例时的约定

1. **先读代码再写断言**：`routes.py` 的路由顺序、`options` 缺省值、`kind` 命名都要按源码来（例：
   产物名取源文件 `stem`，不是上传时的表单文件名）。
2. 任务一律带 `output_dir`、`auto_rotate=False`；要 OCR 就集中到 `test_api_e2e_convert.py`。
3. 会留下僵尸任务或残留目录的入参，用 `test_api_routes_inprocess.py` 的直调方式测。
4. 断言失败时先分清「测试写错」与「产品缺陷」：本套件 22 条失败全部是产品缺陷（见 `RESULTS.md`），
   没有为了变绿而放宽的断言。
5. 新增文件后跑一次全量，把结果同步到 `RESULTS.md`（含耗时）。
