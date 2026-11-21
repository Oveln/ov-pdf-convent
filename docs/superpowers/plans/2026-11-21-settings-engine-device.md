# Settings engine and device Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 精简设置并让所选 GPU 真正传入 OCR 会话。

**Architecture:** 使用 DXGI 枚举获取与 DirectML device_id 一致的适配器编号及稳定 LUID。宿主统一验证并保存 engine/gpu_device，装配时将 device_id 放入 params；前端用两个下拉框保存配置，保留折叠安装管理。

**Tech Stack:** Electron, React/TypeScript, Python/FastAPI, ctypes DXGI, ONNX Runtime DirectML.

**Spec:** ../specs/2026-11-21-settings-engine-device-design.md

## Global Constraints

- 不增加第三方依赖。
- 运行中禁止更换引擎或设备，失败不覆盖已保存配置。
- 如需子代理，仅使用用户指定的 gpt-6.1 sol；当前路由不可用，因此直接实施。

## Review Focus

1. 双卡、同名卡、软件适配器：保留真实 DXGI 索引，不能按显示名称去重。
2. 设备拔除或探测失败：手动 GPU 报错，自动选择允许 CPU 回退。
3. 切换 CPU 后：旧 GPU 不应阻断 CPU 使用。
4. 保存失败或后台轮询：已保存值和用户草稿不能互相覆盖。
5. 旧配置：缺少设备字段兼容自动；作业默认选项移除后仍可在作业页调整。

### Task 1: GPU 设备契约与执行链路

**Files:** backend/app/settings.py; backend/app/api/routes.py; backend/app/core/ocr/engine_pack/{probe,host,registry}.py; backend/runtimes/win-x64-amd-dml/adapter.py; tests/backend/test_engine_devices.py

**Interfaces:** GET /api/engines 增加 gpu_device: string（auto 或 DXGI LUID），facts.gpus 增加 id/index，packs 增加 compatible_devices。POST /api/engines/active 接受 engine 与可选 gpu_device；省略设备保持旧客户端兼容。

- [ ] 添加双卡、失效设备、CPU、兼容性、保存失败不更改配置、会话 device_id 与名称对应的失败测试并运行确认。
- [ ] 使用 ctypes 枚举 DXGI EnumAdapters1，软件卡过滤后仍保留原始 index，稳定 ID 使用 LUID。探测异常时仅保留注册表硬件事实，不赋予可选执行编号。
- [ ] 在宿主按设备筛选 Facts，验证引擎兼容性，单次写 engine/gpu_device，缓存包含设备。装配时向 worker context 注入真实设备编号；DirectML 标签匹配所用编号。
- [ ] 运行设备及引擎、API、worker 回归测试。

### Task 2: 精简设置与选择交互

**Files:** frontend/src/components/engine/EnginePanel.tsx; frontend/src/pages/SettingsPage.tsx; frontend/src/lib/{api,engineTypes}.ts; frontend/src/components/dense/prefs.tsx; 作业页调用处; tests/ui/test_flow_{f_help,h_engine}.py（按实际测试位置调整）。

**Interfaces:** 消费 Task 1 的接口；选择为草稿，点击应用一次保存引擎+设备，运行中与保存中禁用；轮询仅更新状态。

- [ ] 添加选择设备、失败保留配置与 CPU 禁用设备交互测试，确认新交互尚不存在。
- [ ] 增加引擎与 GPU 下拉、应用按钮，状态收敛为一行；运行库安装及诊断保持折叠。
- [ ] 删除全局重复的文件组织设置入口，作业页使用明确默认值与自身缓存，保留 DPI/质量/主题和高级并发设置。
- [ ] 更新既有 UI 断言，验证选择持久化、运行时锁定、加载失败、轮询与安装管理。

### Task 3: 集成验收与提交

- [ ] 更新当前手册与配置说明。
- [ ] 完整 backend pytest、pnpm test、frontend build 与 UI 全套通过。
- [ ] 运行真实 Electron，验证可见窗口、后端连接及设置操作；实际 OCR 测试选中设备传递及输出。
- [ ] 审查最终 diff，修复问题后提交。
