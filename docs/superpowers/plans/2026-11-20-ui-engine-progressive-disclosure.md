# 设置页与模型引擎渐进展示实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans to implement this plan task-by-task.

**Goal:** 让普通用户先看到必要设置与实际引擎状态，把低频线程调节、运行库安装/切换与排障内容按需展开，同时完整保留现有数据和后端行为。

**Architecture:** SettingsPage 使用原生 details/summary 收起并行线程数；EnginePanel 默认显示精简摘要（配置、下次选择、GPU设备、实际加载状态），另用原生 details 展开包列表、安装、切换、镜像和诊断。原有 API、持久化键和引擎宿主不变。

**Tech Stack:** React 19、TypeScript、Tailwind CSS、现有 Python/Playwright UI 验收框架。

**Spec:** docs/superpowers/specs/2026-11-20-ui-engine-simplification-design.md（本计划仅执行第一阶段前端呈现；GPU/worker 端到端调优另立后续计划）。

## Global Constraints

- 保留 DPI、质量、命名、布局、每卷合并、主题的 localStorage 键和值，不重置或迁移用户偏好。
- 并行线程数仍从 /api/config 读取并写回；现有数值与校验保持不变。
- 引擎始终默认 auto；手动切换、安装、完整兼容原因和 CPU 回退仍可访问。
- 区分所配置的引擎、下一任务解析出的引擎、真正已加载的引擎，不把预选状态冒充已运行 GPU。
- 不修改 OCR batch、rank、worker 数默认、模型精度或后端 API；GPU 性能以可复现的端到端基准为准。
- 新折叠必须使用原生 details/summary 键盘语义，并以稳定 testid 供 UI 自动化定位。

## Review Focus

- 设置值刷新后仍保存且高级区默认关闭：由 E1/E2 验证常用行、折叠状态和 localStorage 值。
- 当前没有已加载引擎时不显示伪造的活动设备：由 H1/H2 对照 /api/engines 的 setting/chosen/engaged。
- 无可用 GPU 或 GPU包不可用时仍能看见当前选择并在管理区查明原因：由 H1/H5 验证。
- 安装、切换和镜像探测从高级区仍可执行：由 H3/H4/H5 验证。
- 正在运行任务时后端拒绝引擎切换：由现有 tests/backend/test_pipeline_workers.py 覆盖，不因前端重排而改变。

---

### Task 1: 把线程调节移入高级设置

**Files:**
- Modify: frontend/src/pages/SettingsPage.tsx
- Test: tests/ui/test_flow_e_settings.py

**Interfaces:**
- Consumes: existing workers state, api.getConfig(), api.saveWorkers(), and the six existing common preference controls.
- Produces: a closed-by-default details element with data-testid=advanced-settings; its summary is labeled 高级设置 and contains the existing worker control without changing its API or validation.

- [x] **Step 1: Write failing E1 assertions** — assert the six common controls and concise output-directory hint remain visible; assert workers is initially not visible, then open the advanced-settings summary and verify the current worker value appears.
- [x] **Step 2: Run the focused UI test to verify it fails** — Run: .\backend\.venv\Scripts\python.exe tests\ui\run_all.py --only e. Expected: E1 fails because the worker input is currently always visible / the new details selector is absent.
- [x] **Step 3: Implement the disclosure in SettingsPage.tsx** — wrap the existing worker row in native details/summary; remove the implementation-heavy localStorage/config.json footer, retaining only the output-directory location hint; do not move or rewrite the six common inputs.
- [x] **Step 4: Re-run E settings UI tests** — Run: .\backend\.venv\Scripts\python.exe tests\ui\run_all.py --only e. Expected: all E cases pass and prior preference persistence behavior is unchanged.

### Task 2: Keep engine status visible and tuck management details away

**Files:**
- Modify: frontend/src/components/engine/EnginePanel.tsx
- Modify: tests/ui/test_flow_h_engine.py

**Interfaces:**
- Consumes: existing GET /api/engines response, api.setEngineActive(), api.installEngine(), api.engineInstallStatus(), and api.engineMirrors(). EnginePanel remains a no-props component.
- Produces: a default summary with configured selection, next resolved pack/provider, host GPU summary, and explicit ‘not loaded yet’ vs ‘loaded name/device’; a closed details element with data-testid=engine-manager containing the existing package list, switch/install controls, refresh, mirror probe, and diagnostics.

- [x] **Step 1: Update H1/H3/H4/H5 assertions** — H1 verifies concise status is visible and package/diagnostic rows are absent until opening engine-manager; H3/H4/H5 explicitly open that disclosure before using the existing controls. H2 continues comparing configured/chosen state with API data and confirms loaded status is reported separately.
- [x] **Step 2: Run focused H tests to verify they fail** — Run: .\backend\.venv\Scripts\python.exe tests\ui\run_all.py --only h. Expected: H1 fails because the detail region is currently expanded and lacks the new testid.
- [x] **Step 3: Implement the summary and details in EnginePanel.tsx** — preserve all API calls, errors, download progress, install, switch, and mirror behavior; relocate only their presentation into the details element; retain auto selection in the summary. Never claim a GPU is loaded when engaged is empty or '-'.
- [x] **Step 4: Re-run H engine UI tests** — Run: .\backend\.venv\Scripts\python.exe tests\ui\run_all.py --only h. Expected: all H cases pass with the manager closed by default and all existing management functions working after opening.

### Task 3: Integration verification

**Files:**
- Test: frontend TypeScript build, tests/ui/test_flow_e_settings.py, tests/ui/test_flow_h_engine.py, tests/backend/test_engine_pack.py, tests/backend/test_pipeline_workers.py.

- [x] **Step 1: Build the frontend** — Run from frontend with the workspace-bundled pnpm/node. Expected: TypeScript and Vite build succeed.
- [x] **Step 2: Run E and H UI scenarios together** — Run: .\backend\.venv\Scripts\python.exe tests\ui\run_all.py --only e,h. Expected: all cases pass, output-directory config is restored, and the UI report has no failures.
- [x] **Step 3: Run backend regression tests** — Run from backend with backend/.venv/Scripts/python.exe -m pytest tests/backend/test_engine_pack.py tests/backend/test_pipeline_workers.py -q. Expected: all tests pass, including engine selection, fallback, thread isolation, and active-task switch guard.
- [x] **Step 4: Review diff and confirm no runtime tuning changed** — Verify only the planned UI/docs/tests files changed; confirm no OCR defaults, runtime manifests, or backend API behavior changed. Keep the larger GPU tuning goal active until end-to-end worker sweeps justify a safe change.

---

### Task 4: Close review gaps in progressive disclosure and engine status

**Files:**
- Modify: frontend/src/pages/SettingsPage.tsx
- Modify: frontend/src/components/engine/EnginePanel.tsx
- Test: tests/ui/test_flow_e_settings.py
- Test: tests/ui/test_flow_h_engine.py

**Interfaces:**
- Consumes: existing native `<details>/<summary>`, `GET /api/engines`, and install/status endpoints.
- Produces: visible disclosure chevrons; unknown/loading and failure states that do not claim no engine/GPU; H5 coverage for the install request without performing a download.

- [x] **Step 1: Add regression assertions** — E1/H1 assert both summaries display a visible disclosure indicator; H5 uses a complete controlled engine response, asserts the unavailable pack's install button is enabled, then intercepts the existing POST and status routes to verify the UI reports completion without a real download; H6 holds `GET /api/engines` pending and asserts the selection/load/device rows say loading, not no-engine/no-GPU; H7 returns an HTTP failure and asserts an explicit failure state with no no-engine/no-GPU claim.
- [x] **Step 2: Run E/H against the existing build** — Run: `backend/.venv/Scripts/python.exe tests/ui/run_all.py --only e,h`. Expected: the new disclosure and loading/error assertions fail against the current frontend; H5's install-path assertion may pass because the button and handler already exist, demonstrating the missing coverage rather than a product regression.
- [x] **Step 3: Implement minimal UI corrections** — Add a rotating `ChevronRight` to each native summary; render a neutral loading/failure placeholder until `data` exists; only render `無可用引擎` and the no-GPU fallback when a successful engine response confirms those conditions. Preserve the API and existing install/switch behavior.
- [x] **Step 4: Rebuild and rerun E/H** — Run the frontend production build and E/H UI scenarios. Expected: all E/H cases pass, including keyboard expansion and mocked install workflow.

### Task 5: Show current values in collapsed disclosure summaries

**Files:**
- Modify: frontend/src/pages/SettingsPage.tsx
- Modify: frontend/src/components/engine/EnginePanel.tsx
- Test: tests/ui/test_flow_e_settings.py
- Test: tests/ui/test_flow_h_engine.py

**Interfaces:**
- Consumes: the existing `/api/config.workers` load result and `/api/engines.packs` response.
- Produces: a concise current worker count and engine-pack count on the corresponding closed disclosure summaries; unavailable/loading counts must remain explicit rather than using an unverified default.

- [x] **Step 1: Add the assertions first** — E1 waits until workers are enabled and asserts the closed summary shows that loaded value; H1 checks that the closed engine-management summary shows the count from `/api/engines.packs`.
- [x] **Step 2: Run the focused tests and observe RED** — Run `tests/ui/run_all.py --only e,h`; expected: E1 and H1 fail specifically because their summary counts are absent.
- [x] **Step 3: Implement minimal status summaries** — Settings displays `读取中…`, `尚未确认`, or the loaded worker count; EnginePanel shows the package count only when engine data loaded, retaining its action description otherwise.
- [x] **Step 4: Rebuild and rerun UI suites** — Run the frontend production build and E/H scenarios; expected 15/15. Then rerun the backend engine/worker regression suite.
