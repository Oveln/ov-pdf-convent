<!--
  这是交付说明的模板（唯一维护处）：desktop/build_release.py 构建结束时会读取本文件，
  把占位符替换成本次构建的真实版本/大小/时间，输出到 release/README.md。
  直接改 release/README.md 会在下次构建时被覆盖；要改文案请改这里。
-->
# OV 双层 PDF 转换器 · 交付包说明

版本 **@@VERSION@@**　|　构建时间 @@BUILD_TIME@@

本文件由 `desktop/build_release.py` 在构建结束时自动生成，表格里的产物信息与本次构建一致。

## 这个软件是做什么的

Windows 桌面程序：把扫描件（图片 / 多页 TIFF / PDF）转成**双层 PDF**（原图像 + 可搜索、可复制的隐形文本层），
也支持图片转 PDF、PDF 转图片、按分件表拆分合并、卷内目录导出等。程序完全在本机运行，转换过程不联网。

## 目录内容

| 路径 | 用途 |
|---|---|
| `installer/@@SETUP_NAME@@` | **安装包**（推荐给普通用户）：向导式安装、开始菜单/桌面快捷方式、在「应用和功能」里可卸载 |
| `green/OV双层PDF转换器/` | **免安装绿色版目录**：双击 `OV双层PDF转换器.exe` 直接用，不写注册表，适合内网/无管理员权限的机器 |
| `green/@@ZIP_NAME@@` | 绿色版压缩包（整个目录打包）：解压即用，U 盘拷贝与分发首选 |
| `README.md` | 本说明 |

本次构建产物：

| 产物 | 大小 | 构建时间 |
|---|---|---|
| 绿色版目录（@@GREEN_FILES@@ 个文件，含 `_internal/`） | @@GREEN_SIZE@@ | @@GREEN_DATE@@ |
| 绿色版主程序 `OV双层PDF转换器.exe` | @@EXE_SIZE@@ | @@EXE_DATE@@ |
| 绿色版压缩包 `@@ZIP_NAME@@` | @@ZIP_SIZE@@ | @@ZIP_DATE@@ |
| 安装包 `@@SETUP_NAME@@` | @@SETUP_SIZE@@ | @@SETUP_DATE@@ |

## 快速开始

### 方式一：安装包（推荐）

1. 双击 `installer/@@SETUP_NAME@@`；
2. 按向导下一步即可——**不需要管理员权限**，装到当前用户目录；
3. 从开始菜单（或桌面，安装时勾选的话）打开「OV双层PDF转换器」。

### 方式二：绿色版（免安装）

1. 解压 `green/@@ZIP_NAME@@`；
2. 双击解压出来的 `OV双层PDF转换器/OV双层PDF转换器.exe`；
3. 想换机器/换目录时，**整个 `OV双层PDF转换器` 文件夹一起拷走**，不要只拷 exe（原因见下）。

## 重要：绿色版必须整目录使用

程序是 PyInstaller 的 **onedir** 形态：exe 只是启动器，真正的 Python 运行库、OCR 模型、前端页面都在同级的
`_internal/` 目录里。只把 exe 单独拷到桌面（或微信/QQ 发送）会提示「缺少 _internal 目录」，无法运行。
安装包不受此影响——安装过程会自动铺开整个目录。

## 安装包行为

- **按用户安装**：`PrivilegesRequired=lowest`，默认装到 `%LOCALAPPDATA%\Programs\OV双层PDF转换器`，
  不需要管理员权限，也不弹 UAC。
- **覆盖升级**：AppId 固定为 `{8A1C3B2D-4E5F-46A0-9B8C-7D6E5F4A3B2C}`。安装同 AppId 的新版本安装包会
  **原地覆盖升级**旧版，并保留程序目录里的 `data/`（界面设置、引擎配置等）。
- 安装/升级前会自动结束正在运行的旧实例，避免文件占用导致升级失败。
- **卸载**：Windows 设置 → 应用 → 安装的应用 → OV双层PDF转换器。
  卸载只删程序文件；`data/`、`logs/` 里的运行数据如需清理请手动删除。
- 快捷方式：开始菜单固定创建；桌面图标是可选任务（安装时勾选）。

## 系统要求

- **Windows 10 / 11（64 位）**。Windows 7 / 8 未验证。
- 建议装有 Microsoft Edge **WebView2 Runtime**（Win11 内置；Win10 一般跟随 Edge 自动具备）：
  - 有：用原生窗口打开（无地址栏、无标签页、有任务栏图标）；
  - 没有：自动降级为 Edge / Chrome 的「应用窗口」，功能不受影响；再不行退回默认浏览器。
    安装包检测不到 WebView2 时只提示、不阻断安装。
- 磁盘：绿色版目录约 300 MB；运行时的 OCR 缓存、日志会额外占用 `data/` 下空间。
- 首次启动要预热 OCR 模型，可能比后续启动慢几秒。
- 显卡加速可选：默认使用内置 CPU 引擎；AMD / Intel / NVIDIA 显卡可另装 DirectML 引擎包（设置 → 引擎），
  随包只带 CPU 兜底引擎，安装包因此不含数百 MB 的 GPU 运行库。

## 数据与输出位置

- 程序数据（配置、日志、WebView 存储）：程序目录下的 `data/`、`logs/`。
  - 启动日志：`logs/app.log`；崩溃信息：`logs/crash.log`；自检报告：`logs/diagnose.txt`。
- 转换结果默认输出到 `文档\OV-PDF输出`，可在界面设置里修改。

## 出问题先自检

```powershell
# 在绿色版目录 / 安装目录中执行：
.\OV双层PDF转换器.exe --diagnose
```

诊断会检查打包态、前端资源、端口、WebView2、OCR/onnxruntime 导入情况，并写入 `logs\diagnose.txt`。

| 现象 | 原因 / 处理 |
|---|---|
| 双击提示「缺少 _internal 目录」 | 只拷了 exe。请整目录拷贝，或改用安装包。 |
| 双击没反应 / 窗口一闪就没 | 多为杀毒软件拦截首次启动：看 `logs\app.log`、`logs\crash.log`，或先跑 `--diagnose`。 |
| 端口 8000 被占用 | 本程序已实例会直接复用；被别的程序占用时可换端口（环境变量 `OV_PORT` 或设置页）。 |
| 识别很慢 | 默认走内置 CPU 引擎；有 AMD/Intel/NVIDIA 显卡时可在「设置 → 引擎」安装 DirectML 引擎包。 |
| 只在别的电脑上打不开 | 确认是同一 Windows 版本/架构，且杀毒软件没有拦截；用 `--diagnose` 看缺什么。 |

## 从源码重新构建

交付包是**编译产物**，随时可由源码一键重建（`release/` 已加入 `.gitignore`，不入库）：

```powershell
# 完整构建：前端 → 应用包 → 绿色版 zip → 安装包
backend\.venv\Scripts\python.exe desktop\build_release.py

# 分段构建（省时间）
backend\.venv\Scripts\python.exe desktop\build_release.py --skip-frontend   # 前端 dist 已最新
backend\.venv\Scripts\python.exe desktop\build_release.py --skip-app        # 只重打 zip / 安装包
backend\.venv\Scripts\python.exe desktop\build_release.py --skip-installer  # 没装 Inno Setup 6 时只出绿色版
```

依赖：后端 Python 环境（`uv sync`，含 PyInstaller）、Node.js + pnpm、Inno Setup 6（只有安装包需要）。
版本号只改 `desktop/setup.iss` 里的 `MyAppVersion`，脚本会自动同步到所有产物文件名和本说明。

## 源码方式运行（开发 / 非 Windows）

桌面原生窗口与安装包是 Windows 专属产物。源码方式运行见仓库根目录 `README.md`；
Linux / macOS / 开发机上用根目录的 `start.sh` 一键起服务，默认是**浏览器模式**（访问 http://127.0.0.1:8000）。
