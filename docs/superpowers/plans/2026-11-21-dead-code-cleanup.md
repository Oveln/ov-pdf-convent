# 死代码清理与架构整理（2026-11-21）

## 目标
删除无用目录与死代码，收敛到「Electron 工作台 + 浏览器排障版」双入口架构，全套测试保持通过。

## 分析结论（证据）
- 前端反向导入图（入口 main.tsx，解析 @/ 别名与动态 import）：47/55 可达；
  死文件 7 个：ui/{card,label,progress,separator,table,tabs}.tsx、lib/utils.ts。
- backend/app：手写导入图显示的"不可达"模块全部有测试/脚本/spec 引用或经 __init__ 转发，
  engine_pack 系可插拔引擎核心（测试覆盖）→ **不删任何后端模块**。
- backend/scripts（25 个，索引 README 明言"不要搬动"）：外部零引用的一次性脚本 8 个。
- 遗留 pywebview 交付管线（desktop 一半文件 + 根目录 3 个入口 + tests/delivery + shot.ps1）
  已被 Electron 交付取代；release/ 产物目录已删（1.7GB）。
- api.ts 的 pywebview 兼容分支随 launcher.py 一并失去宿主（测试仅 frontend-bridge.test.cjs
  以 mock 验证 Electron 桥优先级，需同步改）。

## 任务
### T1 删除 pywebview 遗留交付管线
git rm：desktop/{launcher.py,build_release.py,ov-pdf-convert.spec,setup.iss,languages/,README-release.md,使用说明-先读我.txt,安装前必读.txt,shot.ps1}；
根目录 {启动-绿色版.bat,诊断.bat,diagnose.sh}；tests/delivery/ 整目录（验收对象是 release/ 产物）。
保留：desktop/{backend_server.py,backend-server.spec,README-electron.md,icon.ico,make_icon.py}；
启动.bat（Electron dev）、启动-浏览器版.bat、start.sh、start-browser.sh。
### T2 前端死代码
删除 7 个死文件（删前 grep 复核零引用）；api.ts 移除 pywebview 分支（legacy pick、
pywebviewready 监听、isDesktop 判定收敛为 ovDesktop）；desktop-bridge.d.ts 同步；
tests/electron/frontend-bridge.test.cjs 去掉 pywebview mock。
### T3 backend/scripts 一次性探针
删除：rot_probe{,2,3,4}.py、ui_probe.py、bench2.py、smoke_e2e_split.py、smoke_stream.py（8 个）。
更新 scripts/README.md 索引（分组表、"需要先起服务"清单、25→17 计数）。
保留 e2e*（7）、引擎包（4）、exam120 三件套、bench/check/make_samples/smoke/test_sheet/verify_alignment。
### T4 文档与注释同步
version.py、routes.py 中 setup.iss 交叉校验注释改为 Electron 打包说明；
README.md：三个入口→两个、构建交付包→electron-builder、更新机制重写、测试章节去 tests/delivery、
目录地图更新；.gitignore 去掉 /release/；docs/README.md 索引行修正；
用户操作手册.md、项目现状与架构.md 顶部加"界面已重写为 Electron 工作台"指引；
scripts/README「需要先起服务」行去 rot_probe*/ui_probe。
### T5 全量验证
① frontend 构建通过；② node --test tests/electron（22，含改动后的 bridge 用例）；
③ 后端 pytest 全量（8010 在线，基线 580）；④ 安全 pytest 7；
⑤ UI Playwright 全量 76（隔离 9011，沿用已验证流程）；⑥ grep 守卫：非归档文档无已删文件名残留。
### T6 清理报告 + 提交
docs/测试报告/死代码清理-20261121.md；chore 提交。

## 风险与对策
- UI 套件依赖浏览器版入口与后端 API，与被删管线无交集；若 E/H 用例断言桌面判定文案，
  先查 tests/ui 再动 api.ts。
- 打包管线（desktop/backend-server.spec）不动，无需重新冻结验证。
