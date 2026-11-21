# Electron 独立桌面工程

复用现有 React / FastAPI / Python OCR 流水线。Electron 是唯一界面外壳（浏览器入口与上传流已于 2026-11-21 移除）。旧 pywebview 启动器与 release 构建管线已于 2026-11-21 移除，不参与此构建。

## 开发

使用 Node 24+、pnpm 和现有 backend/.venv。前端依赖与 lock 仍由 frontend 独立管理。

~~~powershell
pnpm install --prefer-offline --ignore-scripts
node node_modules/electron/install.js
pnpm electron:dev
~~~

启动前会 typecheck/build 前端，已构建时可用 pnpm electron:start。无需启动 Vite 或替代本地 Web GUI。

开发解释器默认 backend/.venv/Scripts/python.exe（非 Windows 为 bin/python）；OV_ELECTRON_PYTHON 可覆盖开发解释器。Python 一次性绑定 127.0.0.1 的系统动态端口，避免先找空端口再绑定的竞争，不使用 8010。

## 数据和偏好

- 开发默认复用 backend/data，保留 config.json、引擎、worker 设置和已装运行库。
- 打包优先复用 exe 旁旧 data 文件夹；portable 版本按 PORTABLE_EXECUTABLE_DIR 寻找。没有旧 data 时使用 Electron userData/backend-data。
- OV_ELECTRON_DATA_DIR 优先，其次 OV_DATA_DIR。可显式指定旧安装数据目录，不自动移动或覆盖旧数据；更换安装位置时应显式指定旧目录。
- 输出继续遵循后端规则：已保存 output_dir > OV_OUTPUT_DIR > 文档/OV-PDF输出。Electron 不覆盖此优先级。
- getInfo 返回实际 dataDir、logDir、mainLogDir，供帮助页展示。
- DPI、命名、主题等 ov.* localStorage 小偏好通过受限同步桥原子保存到 userData/desktop-preferences.json。仅允许字符串，总量 128 KiB，每次修改确认落盘。在导入 App 前恢复，避免动态端口更换丢失设置或主题应用过早。
- sessionStorage 的上传/分件缓存只属于当前后端进程，不跨重启恢复，也不占偏好限额；切页及同进程刷新不变。
- 偏好文件损坏时保留为 .corrupt-时间戳备份，使用默认值继续打开，并显示可关闭提示及记录日志；备份失败时保留原文件，拒绝覆盖。

测试必须指定独立 OV_ELECTRON_USER_DATA、OV_ELECTRON_DATA_DIR、OV_OUTPUT_DIR，不指向真实数据；内置 smoke 自动隔离与清理。

## 安全与退出

BrowserWindow 禁用 nodeIntegration，开启 contextIsolation、sandbox、webSecurity，禁用 webview。preload 仅开放 pickFolder / pickFile / getInfo 和受限 loadPreferences / savePreferences，不开放任意文件读取、命令或 IPC 通道。

IPC 校验拥有窗口的 main frame、webContents、页面 URL 与参数；选择取消返回空串。独立 session 只向精确后端 HTTP/WS origin 注入随机 256-bit token，并先去除伪造 token 头。token 不进入 URL、页面或 getInfo。阻止外部请求、导航、新窗、iframe、webview、权限申请；下载只允许所属会话的同源资源及本地 blob。

有 token 时 backend middleware 保护 HTTP（包括静态文件）和 WS，并校验 Host / Origin；无 token 直连（开发/测试手动 uvicorn）仍是普通回环服务。就绪需要真实服务启动、受保护健康检查与实际 PID 对应。

每用户单实例，第二次启动聚焦已有窗口；同一用户的多个便携副本共享该实例范围。OV_ELECTRON_USER_DATA 是测试/高级覆盖，不应通过不同 profile 并发写同一个 data。退出检查 queued/running 任务，默认继续运行；状态不可确认时也询问。冷启动退出会取消启动。正常退出先通过专属 stdin 优雅 shutdown，超时有界终止进程树。Windows 侧车使用 kill-on-close Job Object，POSIX 使用进程组；Python 同时清理引擎后代。主进程崩溃产生 stdin EOF 也会停止侧车。

启动失败显示可读原因及日志。主进程日志是 mainLogDir/electron.log，侧车日志是 logDir/electron-backend.log。

## 构建

~~~powershell
pnpm electron:sidecar
pnpm electron:pack
pnpm electron:dist
~~~

使用 backend/.venv 的 PyInstaller。输出只写 build/electron-sidecar、build/electron-pyinstaller、build/electron-dist，不覆盖旧 release。版本来自 backend/app/version.py。侧车包含 CPU 引擎、模型与运行库，GPU 运行库继续由后端管理；不把 Chromium GPU 当作 OCR GPU。

目录版必须保留整个 build/electron-dist/win-unpacked（含 resources/backend），不能单独复制 exe。当前不做签名，正式签名和发布由后续交付流程决定。

## 验证

~~~powershell
pnpm test
backend/.venv/Scripts/python.exe -m pytest tests/backend/test_desktop_security.py -q
node tests/electron/verify-sidecar.cjs
backend/.venv/Scripts/python.exe tests/electron/verify-sidecar-ocr.py
pnpm electron:smoke
~~~

Electron smoke 检查真实 HTTP、API、WS、IPC、取消、参数、相对下载、外部导航/新窗、退出，以及不同动态端口重启的 DPI/主题，结果与截图写 tests/electron/artifacts。启动脚本只在子进程中移除继承的 ELECTRON_RUN_AS_NODE。

本机 D: 项目目录中的原生 runtime 在进入 JS 前以 0x80000003 退出；同版本完整 dist 复制到 C: 新普通权限临时目录后，保持 sandbox 开启的真实 Electron smoke 已通过。具体 Windows 权限项未修改、未最终归因。开发启动可显式设置 OV_ELECTRON_EXECUTABLE 指向该完整同版本目录中的 electron.exe；脚本验证绝对路径、完整资源和版本，不会自动反复复制，也不依赖参考工程路径。便携版从原路径启动的验收与最终运行命令见本任务 electron-report。
