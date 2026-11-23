# Electron 文档工作台

当前源码的桌面入口只有 Electron 工作台（浏览器版入口与上传流已于 2026-11-21 移除）。PDF、TIFF、OCR 仍由本机 Python 后端处理。既有 release 安装包不会随源码更新自动变化。

## 页面使用

- 分件合并：选择原图像文件夹、输出根目录，选“直接合并”或“分件合并”，核对清单后开始。合并选项默认折叠；缺页、重叠等校验未通过时不能开始。
- 通用转换：先选转换方向，再选源与输出位置；格式、旋转、ZIP 等选项按方向显示。
- 文件操作：清单、元数据、日志从右上“文件操作”菜单导出；键盘 Enter/Space 打开、Escape 关闭。
- 任务中心：任务队列与输出文件在同一个入口；从任务行打开预览后会定位到对应任务。
- 设置：顶部用“引擎 + GPU 设备”选择算力，点击“应用配置”一起保存；DPI、质量与主题即时保存。命名、布局、每卷合并只在合并选项中调整；并行线程数与运行库管理按需展开。

![合并工作台](../img/workbench-20261121/merge.png)

设置已在 2026-11-21 精简为引擎与 GPU 设备选择；此前截图不代表当前设置布局。

## 从源码启动

需要 Node.js、pnpm、uv；已有后端虚拟环境时不必重新安装 Python 依赖。

```powershell
cd D:/projects/ov-pdf-convent
pnpm install
pnpm --dir frontend install
# 仅后端环境尚未建立时：
cd backend
uv sync
cd ..
pnpm electron:dev
```

Windows 可双击根目录 `启动.bat`。**本机已知限制**：若从 D: 项目依赖目录启动时窗口未出现即退出（0x80000003），可将同版本完整 Electron 运行时放在普通权限目录，并设置 `OV_ELECTRON_EXECUTABLE` 指向其 electron.exe 后运行 `pnpm electron:start`（脚本会校验目录完整性与版本）；本机已验证此方式可正常启动。`pnpm electron:start` 使用已有前端构建；`pnpm electron:dev` 先构建再启动。macOS/Linux 源码入口为 `bash start.sh`，尚未进行这两个平台的实机验证。

## 桌面数据与进程

Electron 为当前窗口启动专属 loopback Python 后端并使用动态端口；等待后端就绪后再打开工作台。API、WebSocket、预览和下载使用同一会话，不向外部页面开放桌面桥。退出时回收后端和派生引擎；正在运行任务时先确认是否停止。

开发默认复用 `backend/data`。打包版优先复用可执行文件旁已有 `data` 目录（含旧绿色版留下的数据），否则使用 Electron 用户数据目录。可以通过 `OV_ELECTRON_DATA_DIR` 或 `OV_DATA_DIR` 显式指定旧数据目录；不会移动、清空或覆盖旧数据。帮助页会显示当前实际的数据目录、处理日志目录和桌面日志目录。

界面偏好使用独立的受限 `ov.*` 存储，避免动态端口导致设置丢失。页签清单与上传镜像属于当前后端会话，重启后需要重新选择来源，不把过大的分件表写入桌面偏好文件。

## GPU 与运行库

设置页选择自动、CPU 或 GPU 引擎，再选兼容的 GPU 设备；同名设备按适配器编号区分，选择 CPU 时禁用 GPU 设备。“应用配置”保存两项并对下一个任务生效，运行中禁用切换和安装。

DirectML 使用 DXGI 枚举顺序传入真实设备编号，自动设备优先选择显存最大的兼容显卡。设备拔除或更换后若提示不可用，请重新选择或切回自动。状态每五秒查询，运行状态行显示最近加载的引擎与设备；这不等于 GPU 正在计算或 GPU 利用率。

吞吐是页/秒，CPU 占用来自系统采样，两者均不是 GPU 使用率。本轮保留已测量的一线程一 OCR 引擎并发机制；没有无基准地改线程、批次、精度或引擎默认值。

## 构建与验证

```powershell
pnpm test
pnpm electron:smoke
pnpm electron:sidecar
pnpm electron:pack
pnpm electron:dist
```

`electron:sidecar` 生成独立 PyInstaller 后端；`electron:pack` 生成可运行的目录，`electron:dist` 生成 NSIS 安装包与单文件便携版。新产物写入 `build/electron-*`，不覆盖已有 `release` 正式交付物。

安装包为 per-user 安装（`perMachine: false`，免管理员权限），可选安装目录，自动创建桌面与开始菜单快捷方式；`deleteAppDataOnUninstall: false` 保证卸载不删用户数据。安装版数据目录是 `%APPDATA%\OV 文档工作台\backend-data`，便携版优先复用 exe 旁的 `data\`。

应用图标统一取 `desktop/icon.ico`：主程序 exe 由 electron-builder 写入，侧车 exe 由 PyInstaller 写入，窗口图标随 `extraResources` 一起分发。打包配置只关闭代码签名（`signExecutable: false`），**不要**改回 `signAndEditExecutable: false` —— 那会跳过整个 exe 资源编辑，产物会退回 Electron 默认图标。`tests/electron/packaging.test.cjs` 守住这条约束。

发布前至少跑 `pnpm test`、后端 `pytest tests/backend`、`tests/ui/run_all.py`，并实际启动一次 `build/electron-dist/win-unpacked/` 确认窗口出现、后端就绪。本机从 D: 项目目录直接启动打包产物会以 0x80000003 退出（与源码模式同一环境限制），把整个目录复制到普通权限目录再启动即可验证。

验证状态与本机边界见 [本次验证记录](../测试报告/Electron工作台重写验证-20261121.md)。
