# Electron 文档工作台实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans for the controller and scoped independent implementers.

**Goal:** 重写 OV 界面为参考工作台风格，提供可实际运行的 Electron 桌面外壳。

**Architecture:** 复用 React 业务状态和 Python 转换流水线，替换导航、页面工作面与路径表单；Electron 托管专属 FastAPI sidecar。任务队列与输出文件共享任务中心。GPU 仅迁入可验证且适配 OCR 的状态/管理机制。

**Tech Stack:** React、TypeScript、Tailwind、Electron、FastAPI、Python、Playwright、Node test runner。

**Spec:** docs/superpowers/specs/2026-11-21-electron-workbench-design.md

## Global Constraints
- 参考工程只读；不改变用户 PDF/OCR 输出和默认算法参数。
- 保留存量设置和深链；不触碰真实数据；不自动提交或推送。
- 继续当前 checkout，所有写入分配互不重叠的文件域。
- 桌面 preload 只暴露窄桥，contextIsolation/sandbox 开启，nodeIntegration 关闭；专属后端 API/WS 使用会话 token。
- GPU 设备、选中运行库、实际加载分开；不伪造利用率。

## Review Focus
- 结果深链及从任务跳转时保持选中任务，清理后回到有效状态。
- 1024px 下路径、长文件名与多操作栏不挤出窗口。
- 原生目录选择取消/非法参数，不误提交或切为上传。
- 后端启动失败/进程退出不留下悬空窗口和孤儿引擎。
- 未授权本地 HTTP/WS 客户端与外部导航不能取得桌面桥。

### Task 1: Electron 外壳与后端生命周期
**Files:** Create package.json, electron/*, scripts/electron-*.mjs, desktop/backend_server.py, desktop/backend-server.spec, tests/electron/*; modify frontend/src/lib/api.ts and add bridge declarations; narrowly modify backend/app/main.py plus isolated security middleware/tests if needed.
**Interfaces:** preload exposes window.ovDesktop.pickFolder(initial?: string): Promise<string>, pickFile(types?: string[]): Promise<string>, getInfo(): object/Promise<object>. Existing api.pickFolder/pickFile/isDesktop/onDesktopReady use it first and keep browser/legacy fallback. Backend serves existing /api and /ws unchanged to authorized desktop renderer.
- [x] Write and run failing tests for bridge validation, loopback/readiness, child shutdown, and API/WS authorization.
- [x] Implement safe Electron startup, native dialogs, lifecycle, single instance, sidecar bootstrap and build commands.
- [x] Test backend cleanup, startup failure and bridge cancellation; build/check new modules.
- [x] Run actual Electron smoke in isolated data directory, capture screenshot, close and verify child exits.

### Task 2: 工作台外壳与任务中心
**Files:** frontend/src/App.tsx, components/shell/{AppShell,SideRail,TopBar,StatusBar,PageToolbar,Section,nav}, index.css; new TaskCenterTabs and tests/ui/test_flow_i_workbench.py; adapt tests/ui/pwlib.py, test_flow_a_smoke.py and runner.
**Interfaces:** NavKey remains existing union, results highlights tasks nav; tasks/results get labelled subnavigation and retain focusTaskId.
- [x] Write UI assertions for full label navigation, shared task center, results deep link, keyboard expansion and small-screen bounds; observe failures.
- [x] Implement reference palette, 180px labelled sidebar, readable surfaces, headers, scoped table density, semantic accordion controls and shared task center tabs.
- [x] Update helper locators for changed user-visible navigation while retaining workflow assertions.
- [x] Build and run smoke/workbench suites at 1440 and 1024 widths.

### Task 3: 合并、转换、设置与引擎工作面
**Files:** pages/{SplitPage,ConvertPage,SettingsPage,TasksPage,ResultsPage}, components/archive/FolderBar, components/shell/FirstRunGuide; engine/EnginePanel and corresponding UI tests.
**Interfaces:** Preserve all backend requests and persistence keys. File-actions menu wraps existing export actions; common path form retains controlled value/commit/pick callbacks. Settings passes actual task busy state into EnginePanel if used.
- [x] Add failing behavior tests for file-actions disclosure, native/browser path layout, and busy engine guard before changing behavior.
- [x] Implement two-row path form, grouped mode controls, primary actions, file menu, coherent settings blocks and engine status hierarchy.
- [x] Preserve cancel, duplicate-submit prevention, parsing, validation, preview and row progress behavior.
- [x] Run complete UI suite and targeted engine/worker tests; inspect actual rendered screenshots.

### Task 4: 整体验证与交付说明
**Files:** docs/手册/Electron工作台.md; screenshots under docs/img/workbench-20261121; task ledger under .superpowers/sdd/2026-11-21-electron-workbench.
- [x] Run frontend build/lint, Node desktop tests, complete backend pytest, complete browser UI suite, and Electron end-to-end smoke.
- [ ] Independently review diff against spec; address material findings and repeat affected tests.
- [x] Verify git diff --check, test-server shutdown, user-data isolation, and no report churn.
- [ ] Record exact results, startup instructions and known package boundaries; leave changes reviewable without commit.
