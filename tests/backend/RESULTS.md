# 后端测试结果（tests/backend）

执行时间：2026-11-06 05:46（Asia/Shanghai）
解释器：`D:\projects\ov-pdf-convent\backend\.venv\Scripts\python.exe`
被测服务：源码版 `http://127.0.0.1:8010`（这轮**没有**重启、没有 kill；8000 端口未触碰）

## 1. 总览

```
cd D:\projects\ov-pdf-convent
backend\.venv\Scripts\python.exe -m pytest tests/backend -q --tb=no
```

```
22 failed, 448 passed, 1 xfailed, 1 warning in 18.82s
```

| 指标 | 数值 |
| --- | --- |
| 用例总数 | **471** |
| 通过 | **448** |
| 失败（**全部是产品缺陷，非测试写错**） | **22** |
| xfail strict（固定 P0 期望行为，修复后会转红提示摘标记） | **1** |
| 耗时 | 18~19 s（含 2 次真实 OCR，单页样张） |

> 连续复跑 4 次（同一 8010、未重启），通过/失败条数与失败集合完全一致：套件可回归、不抖动。

### 按文件

| 文件 | 通过 | 失败 | xfail |
| --- | ---: | ---: | ---: |
| `test_core_sheet_parse.py` | 69 | 0 | 0 |
| `test_core_sheet_xlsx.py` | 46 | 1 | 0 |
| `test_core_orient.py` | 31 | 1 | 0 |
| `test_core_searchable.py` | 13 | 0 | 0 |
| `test_core_raster_render.py` | 25 | 0 | 0 |
| `test_core_archive_catalog.py` | 53 | 0 | 0 |
| `test_core_fs_report.py` | 24 | 0 | 0 |
| `test_core_intake_settings.py` | 22 | 0 | 0 |
| `test_core_pipeline_plans.py` | 47 | 0 | 0 |
| `test_pipeline_lifecycle.py` | 22 | 3 | 1 |
| `test_api_helpers.py` | 17 | 1 | 0 |
| `test_api_system_config.py` | 10 | 0 | 0 |
| `test_api_scan_sheet.py` | 17 | 2 | 0 |
| `test_api_intake.py` | 8 | 0 | 0 |
| `test_api_tasks_lifecycle.py` | 26 | 4 | 0 |
| `test_api_results_preview.py` | 11 | 1 | 0 |
| `test_api_e2e_convert.py` | 0 | 2 | 0 |
| `test_api_routes_inprocess.py` | 7 | 7 | 0 |

## 2. 缺陷清单

### P0-1　输出目录建不出来 → 任务永久 running、queue_depth 永久泄漏、删不掉

**级别**：P0（服务状态不可恢复，只能重启）
**现象**：`POST /api/tasks` 返回 200 + task_id；该任务此后永远是
`status=running`、`out_dir=""`、`files[0].status="pending"`、`logs` 只有 1 条
（任务创建）、`error=""`；`DELETE /api/tasks/{id}` → 409「任务仍在进行」；
`POST /api/tasks/purge` 清不到；`/api/metrics.queue_depth` 永久 +1。

**复现（8010，Lead 已复现）**

```powershell
# 1) 建任务，output_dir 指向不存在的盘
curl.exe -X POST http://127.0.0.1:8010/api/tasks `
  -F "target=image2pdf" `
  -F "options={\"output_dir\":\"Z:\\\\不存在的盘\\\\输出\"}" `
  -F "files=@backend\data\samples\sample1.png"
# 2) 查任务（永远 running）、删除（409）、看 queue_depth（+1）
curl.exe http://127.0.0.1:8010/api/tasks/<id>
curl.exe -X DELETE "http://127.0.0.1:8010/api/tasks/<id>"
curl.exe http://127.0.0.1:8010/api/metrics
```

**本套件的确定性复现（不碰 8010）**

```powershell
backend\.venv\Scripts\python.exe -m pytest `
  "tests/backend/test_pipeline_lifecycle.py::test_pipeline_stuck_on_bad_output_dir" `
  "tests/backend/test_pipeline_lifecycle.py::test_queue_depth_not_leaked" -q
```

**定位**

- `backend/app/pipeline.py:554` `t.status = "running"`
- `backend/app/pipeline.py:562` `out_dir.mkdir(parents=True, exist_ok=True)` ← 抛异常处
- `backend/app/pipeline.py:569-580` stem 去重循环（同样在 try 之外）
- `backend/app/pipeline.py:583` `try:` 才开始 —— 异常逃出 `_run_task`
- `backend/app/pipeline.py:490` `self.orch.submit(self._run_task, t)`：future 从未取
  `.result()`，异常被线程池吞掉，`queue_depth` 也没机会减

**第二触发入口（本套件新增发现）**：`options` 不是 JSON 对象时同样走这条僵尸路径。

- `backend/app/api/routes.py:218` `opts = json.loads(options or "{}")` 后没有
  `isinstance(opts, dict)` 校验（对比 `routes.py:262` 的 preview 有校验）
- 触发：`-F 'options=[]'` 或 `-F 'options=null'` → 200 建任务 → `_run_task` 在
  `pipeline.py:557` `t.options.get(...)` 抛 `AttributeError` → 同一个死法
- 用例：`test_api_routes_inprocess.py::test_create_task_rejects_list_options`、
  `::test_create_task_rejects_null_options`（进程内直调，避免再污染 8010）

**严重级别依据**：任务不可结束、不可删除、指标被污染；用户点一次「开始」就卡死，
只能重启进程。

**建议修复**

1. `_run_task` 把 out_dir 计算 / mkdir / stem 去重也包进 `try/finally`，`except` 里
   `t.status="error"`、`t.error=str(e)`、`_log(t,"error",...)`，`finally` 里
   `t.finished=time.time()`、`metrics.queue_depth-=1`、`bus.publish`；
2. `orch.submit(...).add_done_callback(...)` 兜底未捕获异常（写 error + 归还计数）；
3. 路由层补 `if not isinstance(opts, dict): raise HTTPException(400, "options 必须是对象")`
   （与 preview 保持一致）。

**已知残留**：我在探测阶段（收到 Lead 的 P0 通知之前）用 `options="[]"`/`"null"`
在 8010 上各建了 1 条僵尸（`8fe4672e4484`、`701039f205fc`），之后改用进程内直调；
这两条和 Lead 造的僵尸都需要**重启 8010** 才能清掉（按约束我没有重启）。

---

### P1-1　侧躺页 90°/270° 选反：文字层相对字形旋转 180°

**级别**：P1（产物可打开、页面方向正确，但“隐形文字层压在真实字形上”这一核心承诺失效）
**现象**：`_orient_frame` 在 90/270 两个候选里取 `align_score` 的**最小值**，而
`align_score = std(右缘) − std(左缘)` 对**正立**页是**正值**（左缘整齐、右缘参差），
于是它稳定地选中「上下颠倒」的那个候选。

**证据（真 OCR，sample1.png 顺时针躺 90° 后交给 `_orient_frame`）**

```
sideways looks_sideways: (True, {'row_blank': 0.597, 'col_blank': 0.864, ...})
  cand  90: align=-85.00  text=0.973   ← 候选图 = 原图旋转 180°（颠倒）
  cand 270: align=+85.20  text=0.972   ← 候选图 = 原图（正立）
_orient_frame picked deg = 90          ← 应为 270
```

正立原图自身 `align_score = +85.2`，与“正立为正”一致；docstring 写的是“正立为负”。

**复现**

```powershell
backend\.venv\Scripts\python.exe -m pytest `
  "tests/backend/test_pipeline_lifecycle.py::test_orient_frame_picks_upright_candidate" -q
# 断言 deg == 90（桩化 OCR：cand90=左缘整齐=正立），实得 270
```

**定位**

- `backend/app/core/orient.py:170` `return float(np.std(xs1) - np.std(xs0))`
- `backend/app/core/orient.py:150-158` docstring「越小越像正立」（与实现相反）
- `backend/app/pipeline.py:1299` `best_deg = min(usable, key=lambda c: c[1])[0]`
- `backend/app/pipeline.py:1297-1298` 注释「左缘更整齐（align_score 更小）」

**建议修复**：二者取一并统一 —— 保留现有公式（正立为正）就把选择改成
`max(usable, key=lambda c: c[1])`，同时改 docstring/日志文案；或保持 `min` 而把公式
反过来。改完务必用一张真实侧躺样张回归（`backend/data/rot_probe/png_pix_rot90.png`
可直接复用）。

---

### P2-1　`POST /api/scan/export` 非法入参返回 500（应 4xx）

**现象**：`{"files":[{"pages":"abc"}]}` → 500；`{"files":[1]}` → 500。
**复现**

```powershell
curl.exe -X POST http://127.0.0.1:8010/api/scan/export -H "Content-Type: application/json" -d "{\"files\":[{\"pages\":\"abc\"}]}"
```

用例：`test_api_scan_sheet.py::test_scan_export_non_numeric_pages_is_client_error`、
`::test_scan_export_non_object_item_is_client_error`、
`test_api_routes_inprocess.py::test_scan_export_rejects_non_numeric_pages`、
`::test_scan_export_rejects_non_object_item`

**定位**：`backend/app/api/routes.py:161` `pages = int(f.get("pages") or 0)`（无 try、无
`isinstance(f, dict)` 校验）。
**建议**：逐项校验 `isinstance(f, dict)`，页数用 `sheet._as_int` 之类的宽松转换或直接 400。

---

### P2-2　DEF-2：`source_folder` 不存在/是文件时 `/api/tasks` 与 `/api/tasks/preview` 返回 500

**现象**：`/api/scan` 同样输入是 400「目录不存在/不是目录」，但建任务与预览两条路径直接
500（Traceback 打到服务端日志，前端只看到 Internal Server Error）。
**复现**

```powershell
curl.exe -X POST http://127.0.0.1:8010/api/tasks -F "target=image2pdf" -F "source_folder=D:\__no_such__"
curl.exe -X POST http://127.0.0.1:8010/api/tasks/preview -H "Content-Type: application/json" -d "{\"target\":\"image2pdf\",\"source_folder\":\"D:/__no_such__\"}"
```

用例：`test_api_tasks_lifecycle.py::test_create_task_source_folder_missing_is_client_error`、
`::test_create_task_source_folder_is_file_is_client_error`、
`::test_preview_missing_folder_is_client_error`，
`test_api_routes_inprocess.py::test_create_task_rejects_missing_source_folder`、
`::test_create_task_rejects_source_folder_that_is_a_file`、
`::test_preview_rejects_missing_folder`

**定位**：`backend/app/api/routes.py:190` `scan = fsmod.scan_folder(folder, recursive)`
未捕获；调用点 `routes.py:225`（建任务）、`routes.py:268`（预览）。
**建议**：抽一个 `_scan_entries_or_400()`，把 `/api/scan`（`routes.py:136-142`）那三个
`except` 复制过来。

---

### P2-3　繁体表头「文件級檔號」识别不出 → 文件级档号整列丢失

**现象**：表头 `案卷級檔號 / 文件級檔號 / 頁號 / 題名 / 備註` 读入后 `file_no` 全为空
（其余 4 列正常）。后果：按 `{file_no}_{title}` 命名的分件合并产物退化成只有题名，
任务行名变成「件001」。
**复现**

```powershell
backend\.venv\Scripts\python.exe -m pytest "tests/backend/test_core_sheet_xlsx.py::test_read_traditional_header_with_ji_character" -q
```

**定位**：`backend/app/core/sheet.py:560`
`_TRAD_MAP = str.maketrans("頁檔題號個數備註", "页档题号个数备注")` —— 缺 `級→级`。
**建议**：补 `級`（并顺手补齐 `檔案/卷內/目錄` 等常见繁体词），加一条表头用例守护。

---

### P2-4　`jpeg_quality` 对「PDF → JPG」不生效

**现象**：`jpeg_quality=5` 与 `jpeg_quality=95` 的产物字节完全相同（本用例 27752 B）。
**复现**

```powershell
backend\.venv\Scripts\python.exe -m pytest "tests/backend/test_pipeline_lifecycle.py::test_dispatch_pdf2jpg_uses_option_quality" -q
```

**定位**：`backend/app/pipeline.py:1460` `quality = int(settings.JPEG_QUALITY)` ——
其余路径（`_image2pdf` / `_run_split_merge` / `_run_direct_merge` / `_run_merged`）都读
`options["jpeg_quality"]`。
**建议**：`_save_jpgs(..., quality)` 由 `_pdf2images` 传入
`int(t.options.get("jpeg_quality", settings.JPEG_QUALITY))`。

---

### P2-5　`/api/boxes` 的键两套：image2pdf 用源文件名，其余路径用产物名

**现象**（同一任务的 `outputs=["sample1.pdf"]`）：

| 请求 | page_count | lines |
| --- | ---: | ---: |
| `?file=sample1.pdf`（产物名） | 1 | **0** |
| `?file=sample1.png`（源文件名） | **0** | 有框 |

**复现**

```powershell
backend\.venv\Scripts\python.exe -m pytest `
  "tests/backend/test_api_e2e_convert.py::test_boxes_key_consistency_for_image2pdf" -q
```

**定位**：`backend/app/pipeline.py:1383` `t.boxes[f.name] = boxes`（`_image2pdf` 用输入名），
而 `pipeline.py:841`（split_merge）、`pipeline.py:1035`（direct_merge）、
`pipeline.py:1170`（merge）用产物名；`backend/app/api/routes.py:582` 的 `page_count`
又拿 `file` 去**产物名**里反查。
**建议**：`_image2pdf` 改成 `t.boxes[out.name] = boxes`，与其余路径统一；并给
`/api/boxes` 补一条契约测试（本套件这两条用例就是）。

---

### P2-6　split_merge 的 TIF 产物打不开预览（png2tiff 的同一类产物可以）

**现象**：`split_merge + output_format=tif` 产物 kind 为 `"tif"` →
`GET /api/preview` 返回 400「该输出类型不支持预览: tif」；`png2tiff` 产物 kind 是
`"tiff"` → 200 正常。
**复现**

```powershell
backend\.venv\Scripts\python.exe -m pytest "tests/backend/test_api_results_preview.py::test_preview_split_merge_tif_output_supported" -q
```

**定位**：`backend/app/api/routes.py:601` `if o["kind"] in ("png", "jpg", "tiff")`；
kind 来自 `backend/app/pipeline.py:838/845` 的 `ext.lstrip(".")`，而
`_OUTPUT_FORMATS["tif"] = (False, ".tif")` → `"tif"`。
**建议**：统一扩展名（`.tif` 全链路）或在预览分支加 `"tif"`。

---

### P3-1　任务清单状态列漏了 `skipped`，会显示英文

**现象**：跳过合并（`skip_existing` 命中）的件，在 `_清单.xlsx` 的状态列是 `skipped`
而不是中文。
**定位**：`backend/app/api/routes.py:442-449` `_STATUS_CN`（缺 `skipped`）。
用例：`test_api_helpers.py::test_status_cn_covers_every_pipeline_file_state`。
**建议**：补 `"skipped": "已跳过"`。

---

### P3-2　`split_merge` 的 400 会残留已落盘的上传件

**现象**：`POST /api/tasks`（target=split_merge，无分件表）→ 400，但
`backend/data/incoming/<毫秒>/` 里已经躺着一份扫描件，不会回收。每误操作一次留一份。
**定位**：`backend/app/api/routes.py:235-241` 先存文件，`routes.py:246-248` 才校验分件表。
**用例**：`test_api_tasks_lifecycle.py::test_split_merge_400_does_not_leave_upload_behind`
（用例内部已清理自己造的残留）。
**建议**：把「分件表为空」校验提到保存文件之前；或在 400 分支 `shutil.rmtree(in_dir)`。

---

### P3-3　TIFF 的 Orientation 角度上报为 0（像素转正正确）

**现象**：`Orientation=6` 的 TIFF → `exif_transposed` 返回的图**已正确转正**（40×24 →
24×40），但角度返回 `0`（JPG 同样场景返回 90）。角度只用于日志/统计，不影响产物。
**定位**：`backend/app/core/orient.py:62` `img.load()` 先执行，`63-66` 才
`img.getexif().get(0x0112)`；Pillow 13 的 TIFF 在 `load()` 之后 `tag_v2` / `getexif()`
里已读不到 274 标签（实测：load 前 6、load 后 None）。
用例：`test_core_orient.py::test_exif_transposed_tiff_orientation_6`。
**建议**：先读标签再 `load()`。

---

### P3-4　`build_searchable_pdf` 页数静默截断（潜在风险）

**现象**：`zip(frames, page_lines)` —— `page_lines` 比 `frames` 短时产物直接少页，不报错
（本套件固定该现状）。
**定位**：`backend/app/core/searchable.py:34`。
用例：`test_core_searchable.py::test_mismatched_page_lines_truncates_pages`。
**建议**：`assert len(frames) == len(page_lines)` 或按 frames 补齐空页（归档场景宁可报错，
不能静默缺页）。

---

### P3-5　无表头表格：首行出现「题名/备注」字样就被当表头，丢一行数据

**现象**：`[["V1","F1","1","题名一","备注一"], …]` —— 首行凑满 2 个表头关键字 →
被当作表头，实际只读到 1 行，且 `file_no` 为空（退化成关键字映射而不是 A–E 位置映射）。
分件合并场景下等于**静默少一件**。
**定位**：`backend/app/core/sheet.py:605-615` `_detect_header`（≥2 字段即认定）；
`_looks_like_header` 只在传了 `columns` 时才补判（`sheet.py:675`）。
用例：`test_core_sheet_xlsx.py::test_read_first_data_row_with_title_keywords_misdetected_as_header`。
**建议**：auto 模式下也启用 `_looks_like_header`（首行页号解析不了、次行能解析 → 首行是
表头；反之前者是数据），或把阈值提高到 ≥3 个字段。

---

### P3-6　表头在前 5 行之外 → 表头行被当数据

**现象**：表头在第 7 行时，前 5 行探测失败 → 退化成 A–E 位置映射，6 行说明 + 表头行
共 8 行全部当数据读入。
**定位**：`backend/app/core/sheet.py:607` `for i, row in enumerate(grid[:5])`。
用例：`test_core_sheet_xlsx.py::test_read_header_beyond_first_five_rows_falls_back_to_positional`。
**建议**：扫描行数可配置，或识别不到表头时以「首个页号可解析行」为数据起点。

---

### P3-7　（代码审阅，未单独立用例）预览的 skip/overwrite 判定对默认输出目录无意义

`Pipeline.preview` 用 `settings.get_output_dir()` 当 `out_root`
（`pipeline.py:621`），而真跑默认落到 `<时间戳>_<id6>/` 子目录（`pipeline.py:561`）→
预览永远显示 `status=new`，跨批次 `skip_existing` 的“已存在”在预览里看不出来。
建议：预览也展示真跑目录，或提示“预览不反映时间戳子目录”。

### P3-8　测试资产腐化：`backend/scripts/verify_alignment.py` 已跑不起来

```
python backend\scripts\verify_alignment.py
→ TypeError: OnnxRapidEngine.__init__() got an unexpected keyword argument 'use_dml'
   （backend\scripts\verify_alignment.py:25）
```

`backend\scripts\bench.py:20` 用的是无参 `OnnxRapidEngine()`，不受影响。
建议：改用 `app.core.ocr.factory.create_engine(settings.ENGINE)`，或删掉该脚本。

### P3-9　文档残留已移除的「89 数码模式」

`docs/对标与对齐/操作流对齐-云鼎兰台.md` 第 20 / 62 / 132-133 / 169 行仍把 `smart89`/`same_count`
当现行选项；同文件 252-267 行与 `docs/测试报告/测试报告.md` §9 已说明该模式按客户要求整体移除。
代码与前端确实已无该分支（`test_core_pipeline_plans.py::test_smart89_options_are_ignored`
断言旧选项是 no-op）。建议清理文档残留。

> 说明：任务书上「archive/catalog 覆盖 89 数码模式（文件名前 N 位分组）」这一项已不适用
> —— 该模式在 2026-11-05 按客户要求从前后端整体删除；套件改为覆盖其替代路径（分件表
> `rows` + `output_format` + 命名/分组规则）。

## 3. 与 Lead 结论的对照

| Lead 结论 | 本套件结果 |
| --- | --- |
| P0 输出目录建不出来 → 任务永久 running、无法删除、queue_depth 泄漏 | **已复现**（进程内确定性用例 + xfail strict 固定期望行为），并发现**第二入口**：`options` 非对象 |
| DEF-2 `source_folder` 不存在 → 500 | **已复现**（建任务 / 预览两处，共 6 条用例），并确认 `/api/scan` 自身是 400 |
| 8010 上有 3 条僵尸（含 `15a4d6499479`），判定按相对变化写 | 已遵循：`/api/tasks` 条数、`queue_depth`、`purge` 全部相对断言 |
| `verify_alignment.py` 失效 | **已复现**（`use_dml` TypeError），记入 P3-8 |
| 不要重启 8010 | 未重启、未 kill（另：我探测阶段误造了 2 条僵尸，见 P0-1「已知残留」） |

## 4. 本次未覆盖 / 不适用

- `POST /api/open_output`、`POST /api/tasks/{tid}/open_folder` 的**成功分支**会调用
  `os.startfile` 弹资源管理器，只测了 404 分支。
- 真「运行中取消」需要长任务配合（易抖动）：只覆盖了 `Pipeline.cancel` 的进程内语义与
  HTTP 幂等调用；`DELETE` 运行中任务应 409 的行为用 `Pipeline.remove` 的 `ValueError`
  等价覆盖。
- WebSocket `/ws`、前端 dist 托管、静态文件不在本次范围。
- 多进程/多并发压力、1000+ 文件批处理性能不在本次范围（见 `backend/scripts/bench*.py`）。

## 5. 测试数据卫生

- 套件自己创建的每个上传批次/任务都会回收（已验证：单条 upload 用例跑完，
  `backend/data/incoming` 新增目录数 = 0）。
- `backend/data/incoming` 下仍有一批历史目录（5:16~5:48），来自：早期人工探测脚本、
  其他人在 8010 上的跑测、以及本套件修正前的两次 `delete_files=false` / `purge` 用例。
  这些目录**不影响**测试结果，可在重启 8010 后一次性清空；本轮未删除（避免与并发使用者冲突）。

## 5. 复跑

```powershell
[Console]::OutputEncoding=[Text.Encoding]::UTF8; $env:PYTHONIOENCODING='utf-8'
Set-Location D:\projects\ov-pdf-convent
backend\.venv\Scripts\python.exe -m pytest tests/backend -q          # 全量 ~18s
backend\.venv\Scripts\python.exe -m pytest tests/backend -q -k core  # 只跑单元
```

修复 P0-1 / P1-1 后，对应用例会自动转绿；`test_pipeline_bad_output_dir_should_end_in_error`
是 `xfail(strict=True)`，修复后会变成 **XPASS → 失败**，提示把标记摘掉。
