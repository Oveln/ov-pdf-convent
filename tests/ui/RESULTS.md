# OV 双层 PDF 转换器 · 浏览器版 UI 验收报告

- 运行时间：2026-11-10 14:36:53（用时 14.1s）
- 目标：http://127.0.0.1:8010（源码版托管 frontend/dist）
- 浏览器：Playwright 1.64.1 + 系统 Edge（channel=msedge, headless）
- 视口：1440x900（主）/ 1024x768（G7 小窗）
- 输出目录夹具：`D:\projects\ov-pdf-convent\tests\.artifacts\out`；运行结束后已恢复原输出目录 `C:\Users\Oveln\Documents\OV-PDF输出`
- 复现命令：`python tests/ui/run_all.py`（本报告由该命令自动重写；截图目录 `tests/.artifacts/ui/`）

## 结果总览

- 用例总数 **7**，通过 **7**，失败 **0**，通过率 **100.0%**
- B 转换页（`b-convert`）：7/7 通过，用时 14.0s

## 用例判定与已知环境噪音

1. **本轮断言已按修复后的产品行为更新**（前端缺陷修复批次：表头错位、demo 假数据、设置默认值接线、切页签丢状态、停止二次确认、错误文案中文化、输出根目录标签、结果树批次名、文档元数据）。受影响并已改写的用例：A1/A2（标签改「输出根目录」）、A5（标题/lang/description/theme-color）、B5（批次名不再显示 12 位任务 id，改为断言节点 title）、B6（切页签后清单**仍在**，原断言是「清空」）、C4（新增表头与「页数」列对齐断言）、E5（设置默认值现在真的生效）、G2（扫描失败只报错、不伪造数据）、G10（预览失败提示指向真实原因）、G11（提示「文件可能已被清理」+ 打开输出文件夹按钮）；另新增 C10（分件表切页签后仍在）与 G12（「停止」二次确认）。G9 改按「本次结果」面板里的任务 id 定位（共享 8010 上任务表第一行可能是别人刚提交的任务），并按后端已修好的行为断言「几秒内落到失败 + 队列回落」；D7 的总行数绝对断言改成「已结束 chip 归零 + 剩余行全是进行中」，避免他人并发提交引起的误报。
2. D 场景的计数断言统一加了并发容差（`CONCURRENCY_SLACK = 2`）：本轮运行时 8010 上已累积 33 条历史任务（任务页默认只显示最近 20 条已结束记录），Lead 又在同时提交新任务，导致「行数 == chip 数」这种绝对相等随机失败（D1 20 vs 21、D2 34 vs 33、D6 20 vs 21）。现在只用「不超过折叠上限 + 允许 2 条误差 + 徽章集合正确」判定；D8 的预览改用本场景 D0 自己跑出的任务（历史任务的输出目录可能已被清理），不再点第一个文件节点。
3. **修复情况**：下面的「缺陷清单」保留的是**修复前的复现记录**（作为历史证据）。本轮前端修复已落地并被用例覆盖：Q-02（扫描失败伪造演示数据 → G2）、Q-03（预览错误文案 → G10）、Q-04（设置默认值不生效 → E5）、Q-05（布局下拉英文枚举 → E5）、Q-06（窗口标题/lang → A5）、Q-07（切页签丢状态 → B6/C10）、Q-08（统计显示两遍 → C4）、Q-10（输出目录清空无提示 → E8）、Q-11（输出被清理的提示 → G11）、Q-12（提交无互斥 → ConvertPage/SplitPage 的 useRef 锁）。Q-01（输出目录不可写卡死）由后端修复，G9 已按新行为断言；Q-09（多一层时间戳子目录）保留：产品行为不变，改由「输出根目录」标签 + FolderBar title 明示。
4. B5 最初一次超时是**测试脚本问题，不是产品缺陷**：失败截图里预览已经切到 sample_multi.pdf 且工具条显示「/ 3」，说明树节点点击成功，卡住的是随后点「下一页」——当时页面上还挂着 8 秒的完成 toast，同时 8010 上有其他人提交的任务在推 WS 帧导致预览工具条反复重绘（Playwright 的 stability/hit-test 重试到 12s）。已改为按输出文件名定位树节点（`div.pl-9[title="…"]`）+ 最多 4 次短超时重试，之后连续 5 次全量运行 B5 均通过，并验证翻页后页码=2、图片 alt 变「第 2 页」。补充一个踩坑点：单页文件的「下一页」是 disabled + pointer-events:none，自动化点击它必然超时——这是脚本陷阱，不是产品问题。
5. A3 里那几条 4xx 不是 A 场景制造的，而是**历史遗留任务记录**指向已被删除的输出文件（结果页自动选中它 → /api/preview 404、/api/boxes 404）。A3 现在只把这类「失效输出 404」排除在外（原样记进用例实际），其余 console.error / pageerror / 4xx-5xx 仍为硬断言；这类 404 的产品含义由 G11 单独断言（提示文案不合格）。G2 的 400 / G10 的 500 / G3 的 400 都是用例**刻意制造**的请求，不会影响 A 场景。
6. G4 的结论要按页签区分：**分件页**用真实鼠标 dblclick 未复现重复提交（两次 click 之间发生了重渲染、按钮已 disabled），**转换页**由 Lead 用同一帧内两次 click 复现出 2 个任务、各跑一遍 OCR（1944ms + 2487ms）。因此这是「转换页可复现 / 分件页未复现」的竞态（Q-12），不能记成已修复。
7. 测试环境是**共享的 8010**：Lead 同时在造任务、清理任务，本套件的计数断言一律用相对变化或行内容属性。G9 已按后端修复后的行为改写（任务会立刻落到「失败」并回收队列），不再制造僵尸任务；但 D7「清理已结束」仍会真实清空当时的已结束记录，人工验收前建议重启一次源码版服务让任务表归零。
8. 「打开输出文件夹 / 打开」两个按钮会拉起 Windows 资源管理器窗口，本套件只断言存在与可用状态，从未点击（D4）。
9. 「清理已结束」是本套件真实点击的功能，它会清空当时的全部已结束任务记录（不勾选「同时删除输出文件」，磁盘产物保留）。这是 D7 的被测行为，不是副作用。

## 用例表

| 编号 | 用例 | 步骤 | 期望 | 实际 | 结果 | 截图 |
| --- | --- | --- | --- | --- | --- | --- |
| B1 | 上传三份样张并核对待转换清单 / 合计 | 转换页 → 选择文件（sample1.png / sample2.png / sample_multi.tiff）→ 读清单表格与底部合计 | 清单 3 行且文件名、类型、大小齐全；单页图像页数=1、多页 TIFF 上传阶段显示「—」；汇总条「3 个 · 上传模式」；底部「共 3 个文件」；开始转换按钮可用 | 底部合计行：共 3 个文件 | ✅ | [图1](../.artifacts/ui/b-convert/01-b1-upload-list.png) |
| B2 | 切换转换方向并核对选项行联动 | 点方向下拉 → 选「PDF → PNG」→ 再选回「图像 → PDF」 | 切到 PDF→PNG 后「输出格式」行消失、底部方向变「PDF → PNG（手动）」；选回后「输出格式」行重新出现、底部变「图像 → PDF · 双层PDF（可搜索）（手动）」 | 与期望一致 | ✅ | [图1](../.artifacts/ui/b-convert/02-b2-direction-pdf2png.png) [图2](../.artifacts/ui/b-convert/03-b2-direction-back.png) |
| B3 | 上传模式下点「预览」的提示 | 点工具条「预览」 | 浏览器上传模式不能干跑预览，应给出 info 级提示「预览需要本机文件夹路径…」且不提交任务 | toast 原文：预览需要本机文件夹路径（浏览器上传模式在提交后由后端解析） | ✅ | [图1](../.artifacts/ui/b-convert/04-b3-preview-hint.png) |
| B4 | 开始转换 → 本次结果面板 → 任务状态流转 → 产出落盘 | 点「开始转换」→ 读 toast → 本次结果面板 → 任务页连续采样状态徽标 → 核对磁盘产物 | toast「已开始转换」；面板出现 12 位任务 id；状态序列含进行中且终态已完成、进度 5/5 页；输出目录出现 sample1.pdf / sample2.pdf / sample_multi.pdf | 任务 9e1ebce211cd；面板汇总「9e1ebce211cd · 进行中 · 3 件 / 0 页」；状态序列 进行中→已完成；产物 ['sample1.pdf', 'sample2.pdf', 'sample_multi.pdf'] | ✅ | [图1](../.artifacts/ui/b-convert/05-b4-task-done.png) |
| B5 | 结果页：树选中 → 预览图加载 → 翻页 | 点侧栏「结果」→ 确认结果树含本次任务 → 点该批次下的 sample_multi.tiff → 等预览图 → 点「下一页」 | 结果树里出现本次任务对应的批次节点（批次名是「时间 · 目标 · N 件」，任务 id 在节点 title 里）；预览工具条显示输出名 sample_multi.pdf 与「/ 3」；页面图 naturalWidth>0 且 alt=第 1 页；翻页后页码=2、图换为第 2 页（期望已按修复后行为更新：批次名不再显示 12 位任务 id） | 与期望一致 | ✅ | [图1](../.artifacts/ui/b-convert/06-b5-preview-page1.png) [图2](../.artifacts/ui/b-convert/07-b5-preview-page2.png) |
| B6 | 从结果页返回转换页：已选文件仍在（切页签不丢清单） | 点侧栏「转换」回转换页，读清单与本次结果面板 | 返回后转换页可用，并且**已选的 3 个文件仍在清单里**（切页签不再清空）；「本次结果」面板不恢复（taskId 不入缓存）——期望已按修复后行为更新（原断言是「清单清空」） | 期望已按修复后行为更新：切页签后转换页清单仍在（3 个文件）；本次结果面板不恢复 | ✅ | [图1](../.artifacts/ui/b-convert/08-b6-back-to-convert-kept.png) |
| B7 | 逐页出图方向：压缩成 ZIP 勾选框默认关，产物按文件夹散页落盘 | 转换页选方向「TIFF → PNG」→ 读「压缩成 ZIP」勾选框 → 默认不勾直接跑 → 看磁盘；再勾上跑一次 → 看磁盘 | 勾选框只在逐页方向（PDF→PNG/JPG、TIFF→PNG）出现、默认未勾选；不勾时多页源逐页散页 <名>_p001.png…；勾上后出 <名>.png.zip | 默认模式产物 ['sample_multi_p001.png', 'sample_multi_p002.png', 'sample_multi_p003.png'] | ✅ | [图1](../.artifacts/ui/b-convert/09-b7-zip-unchecked.png) [图2](../.artifacts/ui/b-convert/10-b7-loose-outputs.png) [图3](../.artifacts/ui/b-convert/11-b7-zip-output.png) |

## 缺陷清单

| 编号 | 级别 | 现象 | 复现 | console 原文 | 源码定位 | 关联用例 |
| --- | --- | --- | --- | --- | --- | --- |
| Q-01 | P0 | 输出目录不可创建时，任务永久停在「进行中 / 0 页」，删不掉，队列数字永不回落 | 1)「转换」页上传 1 张 PNG；2) 把「转换后存储文件夹」设成一个当前可写、随后变得不可创建的目录（本套件用「目录被同名文件占用」模拟；等价于网络盘离线/权限被收回/盘符掉线，例如 Z:\ 不存在的盘\输出）；3) 点「开始转换」；4) 看任务页：永久进行中、0/0 页、无移除按钮；顶栏队列 +1 不回落。 | 无 console 报错（后端 orch 线程静默退出，前端只看到 running） | backend/app/pipeline.py:553-582（`t.status="running"` 与 `out_dir.mkdir` 在 try 之前，异常直接杀死线程）；队列计数 backend/app/pipeline.py:486（+1）与 :604（仅在正常收尾时 −1）；前端隐藏移除按钮 frontend/src/pages/TasksPage.tsx:381-385；服务端 409 backend/app/api/routes.py:514-516 | G9（Lead 亦在源码版/打包版独立复现） |
| Q-02 | P2 | 扫描不存在/不可读目录失败后，往合并清单里塞「演示数据」（12 文件 / 36 页），且「开始」仍可点 | 分件页「原图像存储文件夹」填 Z:\不存在的盘\扫描件 → 回车 → 看合并清单与「开始」按钮。 | toast.warning：扫描接口未就绪（400 {"detail":"目录不存在：Z:\\不存在的盘\\扫描件"}），已载入演示数据 | frontend/src/pages/SplitPage.tsx:94-120（mockScan）、:282-291（catch 里 setMock(true) 并塞 scan）、:645-647（canStart 只看 hasSource） | G2 |
| Q-03 | P2 | 预览/扫描失败的错误文案把「路径不存在」说成「预览接口未就绪 / 服务没起」 | 分件页源目录填 Z:\不存在的盘\扫描件（不回车）→ 点「预览」。 | toast.warning：预览接口未就绪（400 {"detail":"目录不存在：…"}），表格显示的是本地推导结果 | frontend/src/pages/SplitPage.tsx:638-641、frontend/src/pages/ConvertPage.tsx:537-539 | G10 |
| Q-04 | P2 | 设置页的「默认命名模板 / 默认布局 / 默认每卷合并」只写不读，分件合并页仍用硬编码默认值 | 设置页改命名模板为 {file_no}、布局选「平铺」、勾「默认每卷合并」→ 切到分件页→分件合并：命名仍是 {file_no}_{title}、布局仍是 by_volume、每卷合并未勾。 | 无（静默不生效） | frontend/src/pages/SettingsPage.tsx:63-66（写）；frontend/src/pages/SplitPage.tsx:84-92（DEFAULT_EXTRA 硬编码）；frontend/src/components/dense/prefs.tsx（键定义，分件页未引用） | E5（Lead 已在源码版/打包版确认） |
| Q-05 | P3 | 分件合并页「布局」下拉显示英文枚举 by_volume / flat，而不是中文标签 | 分件页→分件合并→看「布局」下拉。 | 无 | frontend/src/components/archive/SplitSheetOptions.tsx:103-116（Select 未传 items，base-ui 的 SelectValue 无法把值解析成标签）；对照 MergeOptions.tsx:53-58 的注释与写法 | E5 |
| Q-06 | P3 | 文档元数据没改：窗口标题是 frontend，html lang=en（全中文界面） | 打开 http://127.0.0.1:8010/ → 看标签页标题；控制台执行 document.documentElement.lang。 | 无 | frontend/index.html:2（lang="en"）、:5（<title>frontend</title>） | A5 |
| Q-07 | P2 | 切页签即卸载页面：已上传的文件清单、任务结果面板、分件表全部丢失 | 转换页上传若干文件 → 点侧栏「任务」→ 点回「转换」：清单空。 | 无 | frontend/src/App.tsx:224-247（`{nav === "convert" && <ConvertPage/>}` 条件渲染，卸载即丢 state） | B6 |
| Q-08 | P3 | 分件页同一份统计显示两遍（Section 标题旁 + 表格上方汇总条） | 分件页→分件合并→导入任意分件表→看「分件表」分区顶部两行文字。 | 无 | frontend/src/pages/SplitPage.tsx:936-937（Section summary）与 frontend/src/components/archive/SheetSummary.tsx:43-56（同四项再渲染一次） | C4（截图 c-split/05-c4-sheet-imported.png） |
| Q-09 | P2 | 「合并后/转换后存储文件夹」只是全局输出根：产物实际落在多一层时间戳子目录里 | 任意跑一个转换/分件任务 → 打开输出文件夹对比路径行显示的路径与实际落盘位置。 | 无 | frontend/src/pages/ConvertPage.tsx:502-518 与 SplitPage.tsx:605-619（buildOptions 无 output_dir）；backend/app/pipeline.py:557-563（custom 为空时拼 `时间戳_id` 子目录） | B4 / C9（产物目录名 `<时间戳>_<id6>` 已记录在用例「实际」里） |
| Q-10 | P3 | 输出目录清空后无任何提示：输入框空了，状态栏仍显示旧路径，点开始又写回旧目录 | 转换页把「转换后存储文件夹」清空 → 点页面别处 → 看 toast 与状态栏。 | 无（静默忽略） | frontend/src/components/archive/FolderBar.tsx:99-113；frontend/src/pages/ConvertPage.tsx:474-484、frontend/src/pages/SplitPage.tsx:349-359（`if (!next || next === outputDir) return`） | E8 |
| Q-11 | P2 | 输出文件被删/清掉后，结果页提示「该文件不支持预览」，不说文件已丢失（并静默 404） | 跑一个 1 页任务 → 等已完成 → 到磁盘上删掉该任务的输出目录 → 结果页点该任务的输出文件。 | Failed to load resource: the server responded with a status of 404 (Not Found) GET /api/preview/<tid>?file=sample1.pdf&page=0&dpi=130 | frontend/src/pages/PreviewPage.tsx:231（onError 统一 setFailed(true)）、:220-221（提示文案「该文件不支持预览」）；backend/app/api/routes.py:586-591（404「文件已被清理」没有被前端区分） | G11（A3 冒烟里那几条 404 也来自同类失效输出） |
| Q-12 | P2 | 提交没有 in-flight 互斥：转换页同一帧内点两次「开始转换」会建出两个任务 | 转换页选好文件 → 同一帧内触发两次 click（或把 dblclick 间隔调成 0）→ 任务页出现两条同样的任务。 | 无（两个请求都 200） | frontend/src/pages/ConvertPage.tsx:545-568（submit 开头没有 in-flight 判断，只靠 setBusy 之后的 disabled）；frontend/src/pages/SplitPage.tsx:655-683 同样写法 | G4（分件页未复现）；Lead 在转换页复现 |
| Q-13 | P1 | （引用 Lead 结论，本套件未覆盖）侧躺 90/270 页自动转正判反，产物变成 180° 颠倒 | 见 Lead 的复现记录（拿含侧躺页的扫描图，对比自动转正前后与 base+180 的像素差）。 | 无 | backend/app/core/orient.py（`_orient_frame` 的补正角）；backend/app/pipeline.py 旋转阶段调用 | 未覆盖（Lead 已用像素级证据确认） |

**Q-01（P0）输出目录不可创建时，任务永久停在「进行中 / 0 页」，删不掉，队列数字永不回落**

- 期望：任务应立刻变「失败」，并在任务行/日志里给出「输出目录不可写：<路径>（<系统错误>）」；队列深度回到 0；允许「从列表移除」。
- 实际：点「开始转换」后 toast 正常提示「已开始转换」，任务页该行永远显示「进行中 / 0/0 页」，没有任何错误文案（日志只有一行「任务创建」）；行内没有「从列表移除」（服务端 409「任务仍在进行，不能清理」）；顶栏「队列 N」与状态栏队列深度永久 +1。只能重启软件，重启后任务记录全丢。
- 复现：1)「转换」页上传 1 张 PNG；2) 把「转换后存储文件夹」设成一个当前可写、随后变得不可创建的目录（本套件用「目录被同名文件占用」模拟；等价于网络盘离线/权限被收回/盘符掉线，例如 Z:\ 不存在的盘\输出）；3) 点「开始转换」；4) 看任务页：永久进行中、0/0 页、无移除按钮；顶栏队列 +1 不回落。
- console 原文：`无 console 报错（后端 orch 线程静默退出，前端只看到 running）`
- 源码定位：backend/app/pipeline.py:553-582（`t.status="running"` 与 `out_dir.mkdir` 在 try 之前，异常直接杀死线程）；队列计数 backend/app/pipeline.py:486（+1）与 :604（仅在正常收尾时 −1）；前端隐藏移除按钮 frontend/src/pages/TasksPage.tsx:381-385；服务端 409 backend/app/api/routes.py:514-516
- 建议：把 out_dir 解析与 mkdir 挪进 try，except OSError 时置 status=error + error 文案并 publish；`finally` 里统一 `metrics.queue_depth -= 1`；cancel/remove 对 error/cancelled 一律放行。

**Q-02（P2）扫描不存在/不可读目录失败后，往合并清单里塞「演示数据」（12 文件 / 36 页），且「开始」仍可点**

- 期望：扫描失败只提示错误（目录不存在 / 不可读），合并清单保持空态，「开始」保持禁用。
- 实际：toast 是黄色 warning「扫描接口未就绪（400 {"detail":"目录不存在：…"}），已载入演示数据」，合并清单出现 3 个伪造分组（001-002-0001/0002/0003，共 36 页），状态栏只有 9px 小字「演示数据」，「开始」按钮可点——用户完全可以拿假数据提交出一个真任务。
- 复现：分件页「原图像存储文件夹」填 Z:\不存在的盘\扫描件 → 回车 → 看合并清单与「开始」按钮。
- console 原文：`toast.warning：扫描接口未就绪（400 {"detail":"目录不存在：Z:\\不存在的盘\\扫描件"}），已载入演示数据`
- 源码定位：frontend/src/pages/SplitPage.tsx:94-120（mockScan）、:282-291（catch 里 setMock(true) 并塞 scan）、:645-647（canStart 只看 hasSource）
- 建议：删掉 mock 分支：失败就清空 scan/分组并禁用开始；若确实要留演示模式，必须显著标注且禁止提交。

**Q-03（P2）预览/扫描失败的错误文案把「路径不存在」说成「预览接口未就绪 / 服务没起」**

- 期望：提示应指向真实原因（目录不存在、路径不可读、参数非法），不需要用户去猜服务有没有起。
- 实际：坏路径点「预览」弹「预览接口未就绪（400 …），表格显示的是本地推导结果」，把参数错误归咎于接口；转换页则是「预览失败：400 …」。用户第一反应是重启软件。
- 复现：分件页源目录填 Z:\不存在的盘\扫描件（不回车）→ 点「预览」。
- console 原文：`toast.warning：预览接口未就绪（400 {"detail":"目录不存在：…"}），表格显示的是本地推导结果`
- 源码定位：frontend/src/pages/SplitPage.tsx:638-641、frontend/src/pages/ConvertPage.tsx:537-539
- 建议：catch 里按 HTTP 状态分派文案：400 → 直接展示后端 detail；5xx/网络错误才说「接口未就绪」。

**Q-04（P2）设置页的「默认命名模板 / 默认布局 / 默认每卷合并」只写不读，分件合并页仍用硬编码默认值**

- 期望：设置页保存后，分件合并页的「命名」「布局」「每卷合并」应取到这些默认值。
- 实际：设置页把值写进 localStorage（ov.name_pattern / ov.layout / ov.merge_volume），但分件合并页的 DEFAULT_EXTRA 写死 `{file_no}_{title}` / `by_volume` / `false`，从不读这些键；刷新、切页签都不生效。
- 复现：设置页改命名模板为 {file_no}、布局选「平铺」、勾「默认每卷合并」→ 切到分件页→分件合并：命名仍是 {file_no}_{title}、布局仍是 by_volume、每卷合并未勾。
- console 原文：`无（静默不生效）`
- 源码定位：frontend/src/pages/SettingsPage.tsx:63-66（写）；frontend/src/pages/SplitPage.tsx:84-92（DEFAULT_EXTRA 硬编码）；frontend/src/components/dense/prefs.tsx（键定义，分件页未引用）
- 建议：SplitPage 初始化时 readPref 三个键，并让设置页的「恢复默认」同步；或者干脆删掉这三个设置项，避免假开关。

**Q-05（P3）分件合并页「布局」下拉显示英文枚举 by_volume / flat，而不是中文标签**

- 期望：下拉应显示「按案卷分目录」「平铺」。
- 实际：触发器直接显示 by_volume（默认）或 flat；展开后的选项是中文，选中后触发器又变回英文。
- 复现：分件页→分件合并→看「布局」下拉。
- console 原文：`无`
- 源码定位：frontend/src/components/archive/SplitSheetOptions.tsx:103-116（Select 未传 items，base-ui 的 SelectValue 无法把值解析成标签）；对照 MergeOptions.tsx:53-58 的注释与写法
- 建议：给 Select 传 items=[{value:"by_volume",label:"按案卷分目录"},{value:"flat",label:"平铺"}]。

**Q-06（P3）文档元数据没改：窗口标题是 frontend，html lang=en（全中文界面）**

- 期望：窗口标题含产品名（如「OV 双层 PDF 转换器」），html lang="zh-CN"。
- 实际：document.title = "frontend"（脚手架默认值）；documentElement.lang = "en"。浏览器标签页/录屏/截图里看不出这是什么软件，读屏软件也会用英文规则读中文。
- 复现：打开 http://127.0.0.1:8010/ → 看标签页标题；控制台执行 document.documentElement.lang。
- console 原文：`无`
- 源码定位：frontend/index.html:2（lang="en"）、:5（<title>frontend</title>）
- 建议：title 改成产品名，lang 改 zh-CN。

**Q-07（P2）切页签即卸载页面：已上传的文件清单、任务结果面板、分件表全部丢失**

- 期望：切到任务页看进度再切回来，已选文件与任务面板应还在（或至少提示「面板已重置，可重新选择」）。
- 实际：点「任务」再回「转换」，待转换清单回到空态、本次结果面板消失；分件页的分件表上传同理。39 个扫描件的大批次用户会白等一次上传。
- 复现：转换页上传若干文件 → 点侧栏「任务」→ 点回「转换」：清单空。
- console 原文：`无`
- 源码定位：frontend/src/App.tsx:224-247（`{nav === "convert" && <ConvertPage/>}` 条件渲染，卸载即丢 state）
- 建议：页面状态提到 App/Context 或改用 keep-alive；至少把上传清单与 taskId 存 sessionStorage。

**Q-08（P3）分件页同一份统计显示两遍（Section 标题旁 + 表格上方汇总条）**

- 期望：「共 40 页 · 已覆盖 40 页 · 3 件 · 2 卷」只出现一次，另一处放真正不同的信息（如校验状态/问题行数）。
- 实际：Section 头写「共 40 页 · 已覆盖 40 页 · 3 件 · 2 卷」，紧接着的 SheetSummary 又重复同样四项，只多了空洞/重叠/校验通过与「服务端校验」。密集界面里白占一行高度，还挤掉表格可视行数。
- 复现：分件页→分件合并→导入任意分件表→看「分件表」分区顶部两行文字。
- console 原文：`无`
- 源码定位：frontend/src/pages/SplitPage.tsx:936-937（Section summary）与 frontend/src/components/archive/SheetSummary.tsx:43-56（同四项再渲染一次）
- 建议：Section summary 只留「校验状态 + 问题行数」，把页数/件数/卷数交给 SheetSummary。

**Q-09（P2）「合并后/转换后存储文件夹」只是全局输出根：产物实际落在多一层时间戳子目录里**

- 期望：路径行写着「合并后存储文件夹 D:\…\out」，产物就该直接出现在 out 下（或文案明确写「产物会在 out\<批次>\」）。
- 实际：任务产物在 out\20261106_053322_4386c0\…；前端 buildOptions 从不发 output_dir，后端只在 options.output_dir 存在时才用该目录。用户在 out 根下看不到文件，要再点进时间戳目录找。
- 复现：任意跑一个转换/分件任务 → 打开输出文件夹对比路径行显示的路径与实际落盘位置。
- console 原文：`无`
- 源码定位：frontend/src/pages/ConvertPage.tsx:502-518 与 SplitPage.tsx:605-619（buildOptions 无 output_dir）；backend/app/pipeline.py:557-563（custom 为空时拼 `时间戳_id` 子目录）
- 建议：要么把 output_dir 传给后端，要么把界面文案改成「输出根目录（每批自动建子目录）」。

**Q-10（P3）输出目录清空后无任何提示：输入框空了，状态栏仍显示旧路径，点开始又写回旧目录**

- 期望：清空并失焦应提示「输出目录不能为空」，或把输入框恢复成当前生效路径。
- 实际：commitOutput 对空串直接 return，不弹 toast；输入框留空、状态栏还是旧路径，提交时后端仍用旧目录，用户以为改成功了。
- 复现：转换页把「转换后存储文件夹」清空 → 点页面别处 → 看 toast 与状态栏。
- console 原文：`无（静默忽略）`
- 源码定位：frontend/src/components/archive/FolderBar.tsx:99-113；frontend/src/pages/ConvertPage.tsx:474-484、frontend/src/pages/SplitPage.tsx:349-359（`if (!next || next === outputDir) return`）
- 建议：空值时 toast.error + 输入框回填当前配置值。

**Q-11（P2）输出文件被删/清掉后，结果页提示「该文件不支持预览」，不说文件已丢失（并静默 404）**

- 期望：应明确提示「输出文件已被清理，请重跑任务」；控制台不应留下无解释的 404。
- 实际：任务记录里仍挂着 sample1.pdf，点开预览：预览区只有「该文件不支持预览」，网络面板是 404 /api/preview/<tid>?file=sample1.pdf，用户会以为 PDF 损坏或格式不支持。
- 复现：跑一个 1 页任务 → 等已完成 → 到磁盘上删掉该任务的输出目录 → 结果页点该任务的输出文件。
- console 原文：`Failed to load resource: the server responded with a status of 404 (Not Found) GET /api/preview/<tid>?file=sample1.pdf&page=0&dpi=130`
- 源码定位：frontend/src/pages/PreviewPage.tsx:231（onError 统一 setFailed(true)）、:220-221（提示文案「该文件不支持预览」）；backend/app/api/routes.py:586-591（404「文件已被清理」没有被前端区分）
- 建议：区分 404 与「格式不支持」：预览图失败时先拿状态码，404 → 提示「输出文件已被清理」；或在文件树上对不存在的输出打灰标。

**Q-12（P2）提交没有 in-flight 互斥：转换页同一帧内点两次「开始转换」会建出两个任务**

- 期望：一次点击只建一个任务；按钮进入 loading 后应屏蔽后续点击（含同一帧内的第二次）。
- 实际：Lead 实测：转换页连续两次 click → 建了 2 个任务，各跑一遍 OCR（1944ms + 2487ms），输出重复。本套件在**分件页**用真实鼠标 dblclick 未复现（两次 click 之间发生重渲染、按钮已 disabled），因此这条应记为「分件页未复现 / 转换页可复现」的竞态，而不是「已修复」。
- 复现：转换页选好文件 → 同一帧内触发两次 click（或把 dblclick 间隔调成 0）→ 任务页出现两条同样的任务。
- console 原文：`无（两个请求都 200）`
- 源码定位：frontend/src/pages/ConvertPage.tsx:545-568（submit 开头没有 in-flight 判断，只靠 setBusy 之后的 disabled）；frontend/src/pages/SplitPage.tsx:655-683 同样写法
- 建议：用 useRef 做 in-flight 锁（进入 submit 立刻置真并 return 后续调用），或给 api.submit 带幂等键。

**Q-13（P1）（引用 Lead 结论，本套件未覆盖）侧躺 90/270 页自动转正判反，产物变成 180° 颠倒**

- 期望：自动转正后页面正向可读。
- 实际：Lead 用像素级对比确认 `_orient_frame` 返回的补正角把页面转成了 180° 颠倒（与 `base+180` 的平均像素差 0.0）。本套件没有侧躺扫描页样张，未做独立复现。
- 复现：见 Lead 的复现记录（拿含侧躺页的扫描图，对比自动转正前后与 base+180 的像素差）。
- console 原文：`无`
- 源码定位：backend/app/core/orient.py（`_orient_frame` 的补正角）；backend/app/pipeline.py 旋转阶段调用
- 建议：按 Lead 的结论修正补正角方向，并补一个「侧躺页 → 正向」的像素级回归测试。

## 人真的用这个软件时的别扭点

1. **输出目录不在「设置」里** — 设置页六行全是默认参数，底部用一整段话解释「输出目录改为在合并 / 转换页的路径行里直接选择」。想改输出位置，得先猜它藏在哪个页面的路径行里——第一次用的人几乎都会先去设置页找（E1、E6）。
2. **灰色主按钮不告诉人为什么灰** — 转换页没选文件时「开始转换 / 预览」都是 disabled，但没有 tooltip；分件页的「开始」至少用外层 span 的 title 写了「先选择原图像存储文件夹」。同一个产品两种待遇，用户只能瞎点（G1）。
3. **任务卡死后没有出口** — Q-01 的僵尸任务：行里没有移除按钮，清理已结束也不动它，取消按钮点了也只是把 cancelled 置真（线程早死了）。用户唯一的出路是重启软件——而任务记录在内存里，重启等于全丢，日志也一起没。
4. **切页签像「刷新了一下」** — 上传完 40 个扫描件，去任务页看进度，回来发现清单空了（Q-07）。密集界面里页签切换太随意，而这种丢失没有任何提示，很容易让人以为文件被吃掉了。
5. **「演示数据」是用来骗人的** — 扫描失败后清单里出现整整齐齐的 001-002-0001 三组数据，状态栏只有 9px 的「演示数据」小字，「开始」还亮着。给客户演示时按下去就会写出一批假 PDF（Q-02）。
6. **「预览」在上传模式下只是弹一句话** — 上传模式点预览只得到「预览需要本机文件夹路径（浏览器上传模式在提交后由后端解析）」——既没说为什么，也没给替代方案，按钮却一直是亮的（B3）。
7. **多页 TIFF / PDF 的页数在上传阶段算不出来却照样显示「合计」** — 上传 sample_multi.tiff（3 页）时页数列是「—」，底部「合计 2 页」只算了两个 PNG；提交后才变成 5 页。合计数字先错后对，容易被当成软件算错（B1、B4）。
8. **「打开 / 打开输出文件夹」直接拉起资源管理器** — 这两个按钮点下去就是系统窗口，批量验收时很容易一次弹好几个窗口盖住界面。本套件只断言存在、不点击（D4）。
9. **帮助页是一堵墙** — 216 行纯文本、没有搜索、没有折叠，只有左侧 4 个锚点。想查「页号规则」得先判断它属于哪一章再滚动（F3）。
10. **任务卡住时「队列 5」永远降不下来** — 顶栏队列数字是用户唯一的「还在忙吗」信号；Q-01 一旦发生，它就永久虚高，之后所有判断都失真。状态栏的吞吐/CPU 也一起变得不可信。
11. **中式界面配英文外壳** — 标签页标题是 frontend、html lang=en（Q-06）。截图发群里、投屏演示时第一眼就不像成品。
12. **下拉里出现 by_volume 这种内部枚举** — 分件合并页的「布局」直接显示 by_volume（Q-05）。档案岗的用户不会知道 flat / by_volume 是什么，而展开选项又是中文，前后不一致。
13. **输出目录「填了就算」，产物却在下一层** — 路径行写着 D:\…\out，实际文件在 out\20261106_053322_4386c0\，用户打开文件夹先看到一堆时间戳目录，还得靠时间猜哪一批是刚才的（Q-09）。
14. **「三子模式」在界面上只有两个** — 任务书说「批量合并 / 直接合并 / 分件合并」三子模式，界面只有「直接合并」「分件合并」两个按钮，「批量合并」是页面标题。对外文档与界面用词需要统一（C1）。

## 复现与证据说明

- 截图：`tests/.artifacts/ui/<场景>/NN-<描述>.png`，文件名前缀为场景内截图序号，失败用例额外有 `fail-<编号>` 截图。
- console / network：每个失败用例自动记录当次运行的 console.error、pageerror 与 ≥400 响应；`tests/.artifacts/ui/summary.json` 保存全部用例的原始记录。
- 清理行为：D7 会真实点击「清理已结束」，本次运行清掉了当时的全部已结束任务记录（未勾选「同时删除输出文件」，磁盘产物保留）；G8 取消并移除了本套件自己提交的任务。
- 未点击的按钮：`打开输出文件夹` / `打开`（会拉起 Windows 资源管理器窗口），只断言其存在、文案与可用状态（D4）。
- 未修改 frontend / backend 源码，也未建 git commit。
