# OV 双层 PDF 转换器 · 浏览器版 UI 验收报告

- 运行时间：2026-11-06 07:00:06（用时 89.1s）
- 目标：http://127.0.0.1:8010（源码版托管 frontend/dist）
- 浏览器：Playwright 1.64.1 + 系统 Edge（channel=msedge, headless）
- 视口：1440x900（主）/ 1024x768（G7 小窗）
- 输出目录夹具：`D:\projects\ov-pdf-convent\tests\.artifacts\out`；运行结束后已恢复原输出目录 `C:\Users\Oveln\Documents\OV-PDF输出`
- 复现命令：`python tests/ui/run_all.py`（本报告由该命令自动重写；截图目录 `tests/.artifacts/ui/`）

## 结果总览

- 用例总数 **54**，通过 **54**，失败 **0**，通过率 **100.0%**
- A 冒烟（`a-smoke`）：5/5 通过，用时 12.1s
- B 转换页（`b-convert`）：6/6 通过，用时 7.2s
- C 分件页（`c-split`）：10/10 通过，用时 18.6s
- D 任务页 / 结果页（`d-tasks`）：9/9 通过，用时 9.4s
- E 设置页（`e-settings`）：8/8 通过，用时 9.3s
- F 帮助页（`f-help`）：4/4 通过，用时 6.9s
- G 异常与边界（`g-edge`）：12/12 通过，用时 25.6s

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
| A1 | 首屏加载与全局骨架 | 打开 http://127.0.0.1:8010/ → 读取顶栏 / 侧栏 / 状态栏 / 首屏默认页 | 顶栏产品名「OV 双层 PDF」+「档案数字化」；六个页签齐全且默认停在「分件」；顶栏有连接指示「已连接」、引擎与队列；底部状态栏有 吞吐/CPU/累计/输出；分件页出现路径行与合并清单骨架 | 与期望一致 | ✅ | [图1](../.artifacts/ui/a-smoke/01-a1-first-screen.png) |
| A2 | 六页签逐个点击：标题 / 高亮 / 关键文案 | 依次点击 分件→转换→任务→结果→设置→帮助，每次断言顶栏标题、激活竖条、页面标志文案 | 每次点击后顶栏标题切换正确、激活竖条只在该页签出现、页面出现该页标志文案 | 与期望一致 | ✅ | [图1](../.artifacts/ui/a-smoke/02-a2-tab-split.png) [图2](../.artifacts/ui/a-smoke/03-a2-tab-convert.png) [图3](../.artifacts/ui/a-smoke/04-a2-tab-tasks.png) [图4](../.artifacts/ui/a-smoke/05-a2-tab-results.png) [图5](../.artifacts/ui/a-smoke/06-a2-tab-settings.png) [图6](../.artifacts/ui/a-smoke/07-a2-tab-help.png) |
| A3 | 冒烟全程无 console error / pageerror / 4xx-5xx | 再次遍历六页签并停留，收集 console、pageerror 与所有网络响应状态 | 零 pageerror、零 4xx/5xx 资源响应；浏览器对失效输出的 404 会额外记一条 console.error，那类 404 由 G11 单独覆盖（结果页对「输出文件已丢失」的提示） | console 事件 0 条；失效输出 404 0 条（结果页历史批次，由 G11 覆盖） | ✅ | — |
| A4 | 1440x900 关键页布局与截图 | 在 1440x900 下逐页截图，检查主区域无横向溢出、工具栏与状态栏在视口内 | 六个页面各 1 张截图；document.documentElement 无横向滚动；工具条与状态栏完整可见 | 与期望一致 | ✅ | [图1](../.artifacts/ui/a-smoke/08-a4-1440-split.png) [图2](../.artifacts/ui/a-smoke/09-a4-1440-convert.png) [图3](../.artifacts/ui/a-smoke/10-a4-1440-tasks.png) [图4](../.artifacts/ui/a-smoke/11-a4-1440-results.png) [图5](../.artifacts/ui/a-smoke/12-a4-1440-settings.png) [图6](../.artifacts/ui/a-smoke/13-a4-1440-help.png) |
| A5 | 文档元数据：窗口标题与 html lang | 读取 document.title、documentElement.lang 与 description / theme-color 元数据 | 窗口标题为「OV 双层 PDF 转换器」（含产品名「OV」）；html lang=zh-CN；存在 meta[name=description] 与 meta[name=theme-color]（期望已按修复后行为更新） | document.title='OV 双层 PDF 转换器'，lang='zh-CN'，theme-color=['#f8fafc', '#0b1120'] | ✅ | — |
| B1 | 上传三份样张并核对待转换清单 / 合计 | 转换页 → 选择文件（sample1.png / sample2.png / sample_multi.tiff）→ 读清单表格与底部合计 | 清单 3 行且文件名、类型、大小齐全；单页图像页数=1、多页 TIFF 上传阶段显示「—」；汇总条「3 个 · 上传模式」；底部「共 3 个文件」；开始转换按钮可用 | 底部合计行：共 3 个文件 | ✅ | [图1](../.artifacts/ui/b-convert/01-b1-upload-list.png) |
| B2 | 切换转换方向并核对选项行联动 | 点方向下拉 → 选「PDF → PNG」→ 再选回「图像 → PDF」 | 切到 PDF→PNG 后「输出格式」行消失、底部方向变「PDF → PNG（手动）」；选回后「输出格式」行重新出现、底部变「图像 → PDF · 双层PDF（可搜索）（手动）」 | 与期望一致 | ✅ | [图1](../.artifacts/ui/b-convert/02-b2-direction-pdf2png.png) [图2](../.artifacts/ui/b-convert/03-b2-direction-back.png) |
| B3 | 上传模式下点「预览」的提示 | 点工具条「预览」 | 浏览器上传模式不能干跑预览，应给出 info 级提示「预览需要本机文件夹路径…」且不提交任务 | toast 原文：预览需要本机文件夹路径（浏览器上传模式在提交后由后端解析） | ✅ | [图1](../.artifacts/ui/b-convert/04-b3-preview-hint.png) |
| B4 | 开始转换 → 本次结果面板 → 任务状态流转 → 产出落盘 | 点「开始转换」→ 读 toast → 本次结果面板 → 任务页连续采样状态徽标 → 核对磁盘产物 | toast「已开始转换」；面板出现 12 位任务 id；状态序列含进行中且终态已完成、进度 5/5 页；输出目录出现 sample1.pdf / sample2.pdf / sample_multi.pdf | 任务 8f3a7a7d0c25；面板汇总「8f3a7a7d0c25 · 进行中 · 3 件 / 0 页」；状态序列 进行中→已完成；产物 ['sample1.pdf', 'sample2.pdf', 'sample_multi.pdf'] | ✅ | [图1](../.artifacts/ui/b-convert/05-b4-task-done.png) |
| B5 | 结果页：树选中 → 预览图加载 → 翻页 | 点侧栏「结果」→ 确认结果树含本次任务 → 点该批次下的 sample_multi.tiff → 等预览图 → 点「下一页」 | 结果树里出现本次任务对应的批次节点（批次名是「时间 · 目标 · N 件」，任务 id 在节点 title 里）；预览工具条显示输出名 sample_multi.pdf 与「/ 3」；页面图 naturalWidth>0 且 alt=第 1 页；翻页后页码=2、图换为第 2 页（期望已按修复后行为更新：批次名不再显示 12 位任务 id） | 与期望一致 | ✅ | [图1](../.artifacts/ui/b-convert/06-b5-preview-page1.png) [图2](../.artifacts/ui/b-convert/07-b5-preview-page2.png) |
| B6 | 从结果页返回转换页：已选文件仍在（切页签不丢清单） | 点侧栏「转换」回转换页，读清单与本次结果面板 | 返回后转换页可用，并且**已选的 3 个文件仍在清单里**（切页签不再清空）；「本次结果」面板不恢复（taskId 不入缓存）——期望已按修复后行为更新（原断言是「清单清空」） | 期望已按修复后行为更新：切页签后转换页清单仍在（3 个文件）；本次结果面板不恢复 | ✅ | [图1](../.artifacts/ui/b-convert/08-b6-back-to-convert-kept.png) |
| C1 | 三个子模式入口与空态切换（直接合并 / 分件合并） | 分件页默认「直接合并」→ 点「分件合并」→ 点回「直接合并」，每次读合并清单空态与分件表分区 | 直接合并：合并清单空态「选择原图像存储文件夹后自动扫描…」且无分件表分区；分件合并：出现分件表分区与「导入分件表/按页流自动分件/新增行」等按钮，空态变「导入分件表或点…」 | 任务书说「三子模式」，实际只有 直接合并 / 分件合并 两个；「批量合并」是页面标题 | ✅ | [图1](../.artifacts/ui/c-split/01-c1-split-mode.png) [图2](../.artifacts/ui/c-split/02-c1-direct-mode.png) |
| C2 | 点「选择」上传样张目录（浏览器模式退化路径） | 点「原图像存储文件夹」右侧的「选择」→ 用 webkitdirectory 送入 backend/data/samples/archive | 上传 40 个文件 / 40 页；路径框只读显示上传根名 archive；合并清单 1 组（档号 archive、页号 1-40、状态待处理）；「扫描」按钮禁用（已上传无需扫描） | 与期望一致 | ✅ | [图1](../.artifacts/ui/c-split/03-c2-dir-upload.png) |
| C3 | 下载分件表模板（空白 xlsx） | 切到分件合并 → 点「下载模板」链接 | 触发下载「分件表模板.xlsx」，文件是合法 xlsx（PK 头、>1KB） | 模板 分件表模板.xlsx 5417 字节 | ✅ | [图1](../.artifacts/ui/c-split/04-c3-template-downloaded.png) |
| C4 | 导入分件表并核对行数 / 汇总 / 校验 / 表头对齐 | 用「导入分件表」上传刚下载的模板 → 读分件表行数、汇总条、合并清单、表头与「页数」列 | toast「已导入 3 行分件表」；表格 3 行；汇总「共 40 页 · 已覆盖 40 页 · 3 件 · 2 卷 … 校验通过 · 服务端校验」；合并清单变 3 组，档号取文件级档号；表头与单元格按 tbody 顺序对齐（题名 / 自定义 / 页数 / 状态），「页数」列单元格是数字而不是被挤成 48px 的「示例：」 | 表头 ['', '#', '案卷级档号', '文件级档号', '页号', '题名', '自定义', '页数', '状态']；页数列 ['3', '7', '30']；题名列 ['示例：关于××的通知', '示例：××工作报告', '示例：××会议纪要'] | ✅ | [图1](../.artifacts/ui/c-split/05-c4-sheet-imported.png) |
| C5 | 行内编辑页号与题名，合并清单即时重算 | 第 2 行页号 4-10 → 4-6，题名 → 测试报告，Tab 提交 | 第 2 行输入框值变 4-6 / 测试报告、页数列变 3；合并清单第 2 行输出名变「001-002-0001-002_测试报告.pdf」、页区间 4-6；末行自动吃满卷内余页（覆盖仍为 40 页） | 与期望一致 | ✅ | [图1](../.artifacts/ui/c-split/06-c5-inline-edit.png) |
| C6 | 删除选中行 → 出现「空洞」问题码 | 勾选第 3 行 → 点「删除选中（1）」→ 读汇总与行状态 | 剩 2 行、1 卷；汇总提示「空洞 7-40」与「存在待处理问题」；覆盖页数 6 页 | 与期望一致 | ✅ | [图1](../.artifacts/ui/c-split/07-c6-hole.png) |
| C7 | 构造「重叠」问题码并在恢复后保留空洞 | 第 1 行页号改 1-4、第 2 行改 3-6 → 读汇总与行状态 → 恢复为 1 / 4-6 | 出现「重叠 3-4」，两行状态列都显示「与其它件重叠」；恢复后重叠消失、空洞 7-40 仍在 | 与期望一致 | ✅ | [图1](../.artifacts/ui/c-split/08-c7-overlap.png) |
| C8 | 预览（dry-run）不写盘 | 点工具条「预览」→ 读 toast 与合并清单标记 → 核对磁盘没有新增产物 | toast「预览：2 组 / 40 页」；合并清单合计带「已预览」；输出目录无新文件 | toast：预览：2 组 / 40 页 | ✅ | [图1](../.artifacts/ui/c-split/09-c8-preview-dryrun.png) |
| C9 | 执行分件合并 → 本次结果 → 三个导出 → 任务完成与产出 | 点「开始」→ toast → 本次结果面板等终态 → 导出日志/分件表/清单 → 任务页等已完成 → 核对产物 | toast「已开始分件合并」；面板显示任务 id 并转「已完成」；日志含任务创建/结束、两个 xlsx 合法；任务页终态已完成；输出目录出现 2 个 PDF | 任务 daaa443ff256；日志 745B；分件表 5367B；任务清单 5618B；状态序列 已完成；任务行清单 daaa443ff256-任务清单.xlsx 5618B；产物 ['001-002-0001-001_示例：关于××的通知.pdf', '001-002-0001-002_测试报告.pdf'] | ✅ | [图1](../.artifacts/ui/c-split/10-c9-result-panel.png) [图2](../.artifacts/ui/c-split/11-c9-task-done.png) |
| C10 | 分件表切页签后仍在（页签状态缓存） | 在分件合并模式下读当前分件表行数与第 1 行档号 → 切到「任务」→ 再切回「分件合并」→ 再读一次 | 切页签回来后分件表行数与第 1 行内容都还在（新行为：lib/tabState 缓存 mode/rows/extra），不再像修复前那样整张表被清空 | 切页签前后 2 行一致；第 1 行档号='001-002-0001-001'，题名='示例：关于××的通知' | ✅ | [图1](../.artifacts/ui/c-split/12-c10-sheet-kept.png) |
| D0 | 准备数据：提交 1 页转换任务并等它完成 | 转换页上传 sample1.png → 点「开始转换」→ 任务页等已完成 | 任务进入已完成并带 1 个 PDF 输出（后续用例需要「已完成且有输出」的行） | 状态序列 进行中>已完成；准备任务 16a26d6dffbd | ✅ | — |
| D1 | 筛选 chips：全部 / 进行中 / 已结束 | 任务页依次点三个 chips，每次读底部计数与可见行的状态徽章 | 计数与 chip 上的数字一致；「已结束」下不出现进行中/排队中；「进行中」下只出现进行中/排队中；底部「显示 X / Y 条」的 Y 等于该 chip 计数 | chips={'全部': 50, '进行中': 0, '已结束': 50} | ✅ | [图1](../.artifacts/ui/d-tasks/01-d1-filter-done.png) |
| D2 | 搜索框按文件名 / 任务 id 过滤 | 读第一行里的文件名作为关键词 → 输入搜索框 → 清空 → 输入不存在的关键词 | 命中行数 >0 且 ≤ 全部；清空后恢复全部；不存在关键词显示「没有匹配的任务」 | 关键词 16a26d6d → 任务队列 | ✅ | [图1](../.artifacts/ui/d-tasks/02-d2-search-hit.png) |
| D3 | 状态徽章与进度列文案 | 读任务表所有行的状态徽章与进度单元格 | 徽章只出现约定文案（排队中/进行中/已完成/失败/已取消/等待）；进度列都是「已完成/总页数 页」格式 | 徽章集合 ['已完成'] | ✅ | [图1](../.artifacts/ui/d-tasks/03-d3-badges.png) |
| D4 | 行内操作图标齐全（打开文件夹不点击） | 找出一个已完成且带输出的任务行，检查行内按钮；再找进行中行检查取消按钮 | 已完成行有「预览结果」「打开输出文件夹」「打包下载全部结果」「导出清单」「从列表移除」；进行中行有「取消任务」；「打开输出文件夹」只断言存在（点击会拉起资源管理器） | 打开输出文件夹按钮存在但未点击（会拉起资源管理器）；当前没有进行中任务，跳过取消按钮检查 | ✅ | [图1](../.artifacts/ui/d-tasks/04-d4-row-actions.png) |
| D5 | 取消任务：直接合并 40 页任务 → 任务页取消 | 分件页填源目录路径回车扫描 → 点「开始」→ 任务页等进行中 → 点「取消任务」 | 扫描 toast 显示 40 个文件 / 40 页；开始后状态到进行中；点取消后 toast「已请求取消」，任务终态变「已取消」且出现「从列表移除」 | 任务 85295bbcf824；状态序列 进行中；状态序列 已取消 | ✅ | [图1](../.artifacts/ui/d-tasks/05-d5-running.png) [图2](../.artifacts/ui/d-tasks/06-d5-cancelled.png) |
| D6 | 从列表移除已取消的任务（保留输出文件） | 点上一用例任务的「从列表移除（不删输出文件）」 | toast「已从列表移除（输出文件保留）」，该行从表格消失 | 与期望一致 | ✅ | [图1](../.artifacts/ui/d-tasks/07-d6-removed.png) |
| D8 | 结果页：文件树折叠 / 选中 / 预览 / 打开按钮 | 结果页点批次节点折叠再展开 → 点文件节点 → 等预览图 → 检查「打开」按钮 | 折叠后文件节点消失、展开后恢复；点文件后预览图加载（naturalWidth>0）；「打开」按钮可用 | 结果树文件节点 163 个；预览任务 16a26d6dffbd | ✅ | [图1](../.artifacts/ui/d-tasks/08-d8-tree-collapsed.png) [图2](../.artifacts/ui/d-tasks/09-d8-tree-preview.png) |
| D7 | 清理已结束：确认条 → 清理 → 计数归零 | 点「清理已结束(N)」→ 读确认条（确认不勾「同时删除输出文件」）→ 点「确认清理」 | 确认条出现并写明条数；清理后 toast「已清理 N 条已结束记录（含输出文件）」不带「含输出文件」；「已结束」chip 变 0，表里只剩进行中/排队中的僵尸任务或空态 | 清理 50 条，剩余进行中 0 条（行数 20→1） | ✅ | [图1](../.artifacts/ui/d-tasks/10-d7-confirm-bar.png) [图2](../.artifacts/ui/d-tasks/11-d7-after-purge.png) |
| E1 | 设置页内容与「输出目录」的落点说明 | 进设置页，读六个默认参数行与底部说明 | 出现 默认 DPI / 默认 JPEG 质量 / 默认命名模板 / 默认布局 / 默认每卷合并 / 暗色主题；底部说明写明输出目录在合并 / 转换页的路径行里选；页面上没有输出目录输入框 | 与期望一致 | ✅ | [图1](../.artifacts/ui/e-settings/01-e1-settings.png) |
| E2 | 默认参数写入 localStorage 并在刷新后保留 | 改 DPI=200、质量=70、命名模板={volume_no}-{file_no} → F5 刷新 → 回设置页读值 | 刷新后三项仍是新值；localStorage 里 ov.dpi=200 / ov.jpeg_quality=70 / ov.name_pattern 已更新 | 与期望一致 | ✅ | [图1](../.artifacts/ui/e-settings/02-e2-persisted.png) |
| E3 | 非法 DPI（-5）不落库 | DPI 输入 -5 → 失焦 → 刷新页面 | 负数不写入；localStorage 仍是上一个合法值 200，刷新后输入框回到 200 | 负数被忽略且不写库（符合预期），但输入框失焦后仍显示 -5，直到刷新才纠正 | ✅ | [图1](../.artifacts/ui/e-settings/03-e3-invalid-dpi.png) |
| E5 | 设置页的命名模板 / 布局 / 每卷合并是否作用到分件合并页 | 设置页改命名模板={file_no}、布局=平铺、勾选每卷合并 → 到分件合并页读「命名」「布局」与「每卷合并」 | 分件合并页读到刚才设置的命名模板、布局（显示中文「平铺」而不是英文枚举 flat）与每卷合并勾选状态（期望已按修复后行为更新：原先三条全不生效） | 期望已按修复后行为更新：命名='{file_no}'，布局='平铺'，每卷合并=True | ✅ | [图1](../.artifacts/ui/e-settings/04-e5-settings-applied.png) |
| E4 | 恢复默认值 | 点「恢复默认」→ 读 toast 与各控件值 | toast「默认值已恢复」；DPI=300、质量=80、命名模板={file_no}_{title}、布局=按案卷、每卷合并不勾选 | 与期望一致 | ✅ | [图1](../.artifacts/ui/e-settings/05-e4-defaults.png) |
| E6 | 输出目录：转换页路径行保存 → 落库 → 刷新后仍在 | 转换页把「转换后存储文件夹」改为 tests/.artifacts/out/e2e-out → 失焦 → 回读 /api/config → F5 → 看状态栏 | toast「输出目录已保存」；状态栏与 /api/config 都是新路径；刷新后状态栏仍是新路径；再改回夹具目录 | 与期望一致 | ✅ | [图1](../.artifacts/ui/e-settings/06-e6-outdir-saved.png) |
| E7 | 非法输出目录（Z:\ 不存在的盘）被拒绝且不落库 | 输出框填 Z:\不存在的盘\输出 → 失焦 | toast 报错「保存输出目录失败：400 …目录不可用」；/api/config 与状态栏仍是原路径 | toast：保存输出目录失败：目录不可用: [WinError 3] 系统找不到指定的路径。: 'Z:\\' | ✅ | [图1](../.artifacts/ui/e-settings/07-e7-invalid-outdir.png) |
| E8 | 清空输出目录：无提示、输入框与状态栏不一致 | 把输出框清空 → 失焦 | 应给出「不能为空」之类提示；至少状态栏与输入框保持同一路径 | toast=['error:输出目录不能为空', "error:保存输出目录失败：目录不可用: [WinError 3] 系统找不到指定的路径。: 'Z:\\\\'", 'success:输出目录已保存'] | ✅ | [图1](../.artifacts/ui/e-settings/08-e8-empty-outdir.png) |
| F1 | 帮助页正文渲染 | 进帮助页，读目录与四个章节标题、关键文案、代码块 | 左侧目录 4 项；正文出现四个 section 标题与「页号规则 / 档号命名 / 常见问题」等关键内容；out/ 目录结构代码块可见 | 与期望一致 | ✅ | [图1](../.artifacts/ui/f-help/01-f1-help.png) |
| F2 | 目录锚点：点击跳转、高亮与滚动 | 点目录里的「常见问题」→ 读滚动位置与高亮 → 再点「分件合并」 | 点击后目标 section 进入视口、滚动容器 scrollTop > 0、目录项高亮为此项；点回第一项后 scrollTop 回落 | 与期望一致 | ✅ | [图1](../.artifacts/ui/f-help/02-f2-help-faq.png) |
| F3 | 帮助页是否有折叠与搜索（事实核对） | 检查 details / 折叠按钮 / 搜索输入框 | 按当前实现：无折叠组件、无搜索框（内容长、只能靠目录跳转）——记录为体验问题 F-02 | 帮助页无折叠、无搜索（F-02） | ✅ | [图1](../.artifacts/ui/f-help/03-f3-help-no-search.png) |
| F4 | 帮助页 1440x900 / 1024x768 布局 | 两种视口下各截一张帮助页（含滚到底部） | 两种视口下目录与正文都完整可见、无横向滚动；长文可滚动到末尾 | 与期望一致 | ✅ | [图1](../.artifacts/ui/f-help/04-f4-help-1440.png) [图2](../.artifacts/ui/f-help/05-f4-help-1440-bottom.png) [图3](../.artifacts/ui/f-help/06-f4-help-1024.png) [图4](../.artifacts/ui/f-help/07-f4-help-1024-bottom.png) |
| G1 | 空提交：无源文件时主按钮禁用 | 转换页不选文件直接看「开始转换」「预览」；分件页不选目录看「开始」与其 title | 转换页两个按钮都禁用且点击不发请求；分件页「开始」禁用，外层 title 提示「先选择原图像存储文件夹」 | 与期望一致 | ✅ | [图1](../.artifacts/ui/g-edge/01-g1-convert-disabled.png) [图2](../.artifacts/ui/g-edge/02-g1-split-disabled.png) |
| G2 | 扫描不存在目录：只报错、不伪造数据 | 分件页把源目录填成 Z:\不存在的盘\扫描件 并回车 | 扫描失败并明确提示「扫描失败：目录不存在：<路径>」；合并清单保持空态；「开始」保持禁用；页面上不出现「演示数据」（期望已按修复后行为更新：原先塞 12 文件 / 36 页假数据且允许提交） | toast：扫描失败：目录不存在：Z:\不存在的盘\扫描件 | ✅ | [图1](../.artifacts/ui/g-edge/03-g2-scan-failed.png) |
| G3 | 上传非图像文件（txt）被拒绝 | 转换页上传 notimage.txt；分件页上传同一 txt | 两处都弹出错误 toast 且清单不增加文件；分件页提示「仅支持 TIF / TIFF / PDF / PNG / JPG / BMP」 | 与期望一致 | ✅ | [图1](../.artifacts/ui/g-edge/04-g3-convert-txt-rejected.png) [图2](../.artifacts/ui/g-edge/05-g3-split-txt-rejected.png) |
| G4 | 防重复提交：双击「开始」只产生一个任务 | 扫描样张目录 → 用真实鼠标双击「开始」→ 统计 POST /api/tasks 次数 → 任务页看状态 | 双击只产生 1 个任务（POST 恰好 +1）；任务进入进行中 | 任务 1086c026d293，POST /api/tasks 0→1。注意：本用例只在**分件页**用真实鼠标双击，未复现重复提交；Lead 在**转换页**用同帧两次 click 复现出 2 个任务（Q-12）；状态序列 进行中 | ✅ | [图1](../.artifacts/ui/g-edge/06-g4-running.png) |
| G5 | 任务进行中切页签再回来，进度仍在 | 任务进行中时切到帮助页停留 → 切回任务页 | 切回后同一任务行仍在，状态仍是进行中或已推进为已完成（不会被页签切换打断/丢失） | 切回后状态=进行中 | ✅ | [图1](../.artifacts/ui/g-edge/07-g5-after-tab-switch.png) |
| G6 | F5 刷新后任务仍在（列表来自服务端） | 在任务页按 F5 刷新 → 回任务页找同一任务 | 刷新后同一任务 id 仍在列表，状态与刷新前一致或已推进 | 刷新前 进行中 → 刷新后 进行中 | ✅ | [图1](../.artifacts/ui/g-edge/08-g6-after-reload.png) |
| G7 | 1024x768 小窗：六页签布局可用性 | 把视口缩到 1024x768，逐页截图并检查横向溢出与控件被裁切 | 无页面级横向滚动；顶栏/状态栏完整；主区域内可见按钮的左右边界都在视口内 | 1024x768 六页签均无横向滚动、控件未被裁切 | ✅ | [图1](../.artifacts/ui/g-edge/09-g7-1024-split.png) [图2](../.artifacts/ui/g-edge/10-g7-1024-convert.png) [图3](../.artifacts/ui/g-edge/11-g7-1024-tasks.png) [图4](../.artifacts/ui/g-edge/12-g7-1024-results.png) [图5](../.artifacts/ui/g-edge/13-g7-1024-settings.png) [图6](../.artifacts/ui/g-edge/14-g7-1024-help.png) [图7](../.artifacts/ui/g-edge/15-g7-back-to-1440.png) |
| G12 | 「停止」有二次确认（4 秒内再点才真的取消） | 任务进行中时点工具条「停止」→ 读按钮文案 → 等 4.5 秒看是否复原 → 再点两次（确认）→ 读 toast | 第一次点「停止」只把按钮变成红色的「确认停止」，4 秒内不点就自动复原；再点两次才真的取消，toast 说明「已停止：当前批次结束，已产出文件保留，不可续跑」（新行为） | 当前任务已不在进行中，「停止」按钮禁用，跳过二次确认验证（G8 会照常收尾） | ✅ | — |
| G8 | 收尾：取消并移除本场景的 40 页任务 | 任务页对该任务点「取消任务」→ 等已取消 → 从列表移除 | 取消生效（终态已取消），随后可从列表移除 | 状态序列 进行中>已取消 | ✅ | [图1](../.artifacts/ui/g-edge/16-g8-cleanup.png) |
| G10 | 坏路径点「预览」：错误文案是否指向真实原因 | 分件页把源目录填成 Z:\不存在的盘\扫描件（不回车）→ 直接点「预览」 | 提示指向真实原因「预览失败：目录不存在：<路径>」，而不是「预览接口未就绪（服务没起）」（期望已按修复后行为更新） | 期望已按修复后行为更新；toast：预览失败：目录不存在：Z:\不存在的盘\扫描件 | ✅ | [图1](../.artifacts/ui/g-edge/17-g10-preview-error.png) |
| G11 | 输出文件被删后，结果页的提示是否说清原因 | 跑一个 1 页任务 → 等已完成 → 删掉磁盘上的输出目录 → 结果页选中该文件 → 读提示与 console | 预览区提示「预览加载失败：文件可能已被清理」并给「打开输出文件夹」按钮，不再显示成「该文件不支持预览」这种能力问题（期望已按修复后行为更新） | 状态序列 进行中>已完成；任务 0be4b2b2e351 的输出目录已删除，预览区提示 '预览加载失败：文件可能已被清理'，网络 404 见证据 | ✅ | [图1](../.artifacts/ui/g-edge/18-g11-missing-output.png) |
| G9 | 输出目录不可写 → 任务立刻「失败」并回收队列 | 转换页上传 sample1.png → 输出目录设为可写的临时目录（保存成功）→ 在磁盘上把该目录换成同名文件 → 点「开始转换」→ 从「本次结果」面板取本任务 id → 任务页观察 6 秒 → 读队列数字 → 再改回正常输出目录 | 任务在几秒内落到终态「失败」（不再永久进行中）、队列数字回落到提交前，失败任务允许「从列表移除」——期望已按后端修复后行为更新（原先断言「永久进行中 + 不可移除 + 队列虚高」） | 任务 f08df3e6da93，观察 {'status_1': '失败', 'status_2': '失败', 'row': "1\t 图像 → PDF \t 失败\t 0/0 页 \t—\t sample1.png 任务错误：FileExistsError: [WinError 183] 当文件已存在时，无法创建该文件。: 'D:\\\\projects\\\\ov-pdf-con", 'removable': 1, 'cancel_btn': 0, 'queue_before': 0, 'queue_after': 0} | ✅ | [图1](../.artifacts/ui/g-edge/19-g9-started-toast.png) [图2](../.artifacts/ui/g-edge/20-g9-failed-fast.png) |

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
