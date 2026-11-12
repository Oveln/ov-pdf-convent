# 交付验收工具（独立 QA）

针对 `release/` 下的交付产物做**独立、可重复**验收：不 import 产品代码、不改产品文件，
只运行交付的 exe / 安装包 / 绿色包，并通过公开 HTTP API 与文件证据判定 PASS/FAIL。

## 一条命令

```powershell
# 仓库根目录；默认验收 release/README.md 标注的当前版本
backend\.venv\Scripts\python.exe tests\delivery\run_acceptance.py
```

结果：

- 控制台 PASS/FAIL 表 + 结束汇总；
- 证据目录 `.tmp\delivery\<时间戳>\`（`results.json` / `summary.md` / `console.log` / 诊断与 API 原始输出 / 抽样产物 / 安装日志）；
- 退出码：`0` 无 FAIL（PENDING/BLOCKED 不算失败）、`1` 有 FAIL、`2` 运行环境不满足。

## 常用参数

| 参数 | 说明 |
|---|---|
| `--expect-version 1.1.0` | 指定被测版本（默认从 `release/README.md` 推断） |
| `--port 8123` | 独立端口（默认 8123，避免与打包版 8000/源码 8010 冲突） |
| `--app-dir <目录>` | 直接验收某个已解压/已安装目录，跳过 zip 解压 |
| `--zip <路径>` / `--green-dir <目录>` / `--installer <路径>` | 覆盖默认产物路径（演练旧版本时用） |
| `--allow-system-install` | **执行真实安装/升级/卸载**。需要当前会话可写 HKCU 与开始菜单；执行前自动备份真实安装的卸载注册项/快捷方式，结束还原并逐项核对 |
| `--skip-installer` | 跳过安装器执行用例（只留静态核对） |
| `--only artifacts,green,installer,cleanup` | 只跑指定分组（例如 `--only installer --allow-system-install` 只补安装器组） |
| `--keep` | 保留临时解压/安装目录（排障用） |

## 覆盖范围

- **A 交付目录**：产物齐全、版本命名/README/源码一致、SHA256、zip 结构（单顶层目录、exe/_internal/前端/说明文档、无 logs/data）、zip 与绿色目录主程序一致、`setup.iss` 安装行为静态核对。
- **G 绿色版解压即用**：解压 → `--diagnose` 关键项 → `--server-only`（1.1.0+）无窗口起服务 → `/api/system`（`app_version`/`frozen`）→ 前端 index → `image2pdf`（双层 PDF、中文可搜索文本层、页数）、`pdf2png`、`split_merge`（2 件 + 案卷合并 + 卷内目录）→ 错误路径（不存在目录 400 中文、损坏图像任务 error + 日志 + 队列回落、输出目录不可用）→ 停止清理 → 缺 `_internal` / 缺前端资源的启动前检查。
- **I 安装器**（需 `--allow-system-install` + 可写 HKCU/开始菜单）：静默安装到 `.tmp` 独立目录、安装目录结构、开始菜单/桌面快捷方式、卸载注册项、安装版 `--diagnose`/服务接口、1.0.0→目标版本覆盖升级（保留 `data\config.json`、结束运行中实例）、静默卸载（程序文件/快捷方式/注册项清理、用户 data 保留）。
- **Z 环境与清理**：真实 `%LOCALAPPDATA%` 安装未被污染、结束无残留进程/端口、临时目录清理。

## 状态说明

| 状态 | 含义 |
|---|---|
| `PASS` / `FAIL` | 实跑通过 / 实跑失败（FAIL 必附原因与证据路径） |
| `PENDING` | 该要求属于更新版本才有的能力（如 1.0.0 没有 `app_version`/`--server-only`），记录实测差异、待新版本验收 |
| `BLOCKED` | 当前会话环境无法执行（典型：低完整性沙箱不能写 HKCU/开始菜单，安装器会失败），已附实测拒绝证据；换正常/提权会话 + `--allow-system-install` 可执行 |
| `SKIP` | 显式跳过 |

## 无窗口起服务的实现（重要）

- **1.1.0+**：直接使用产品能力 `OV双层PDF转换器.exe --server-only`（阻塞、无窗口、无托盘），`OV_PORT` 指定端口；脚本轮询 `/api/system` 就绪后开始验收，结束时终止进程树并确认端口释放。
- **1.0.0（没有该参数）**：QA 兼容技巧——启动 exe 后一旦本地服务就绪，按“线程创建时间”识别并挂起 launcher 主线程，使窗口/退出逻辑停住、服务线程继续工作；结束时 TerminateProcess 清理。**不修改任何产品文件**。
- 两种方式都只在 `.tmp` 下的解压/安装目录运行，数据目录随 exe 落在临时目录，不碰真实安装。

## 沙箱限制与沙箱外补跑

本仓库日常会话是 Windows Low 完整性沙箱（`whoami /groups` 可见 `Mandatory Label\Low`）：
注册表 `HKCU\...\Uninstall` 与开始菜单写入被系统拒绝（脚本 `I01` 会用 `reg add`/目录写探针实测并留证）。
因此安装/升级/卸载默认标 `BLOCKED`。

在**普通终端**或 `danger-full-access` 会话执行完整安装器验收：

```powershell
backend\.venv\Scripts\python.exe tests\delivery\run_acceptance.py --allow-system-install
```

脚本会：

1. 读取并备份现有 `OV双层PDF转换器` 的卸载注册项（`reg export`）与开始菜单/桌面快捷方式到证据目录；
2. 只向 `.tmp\delivery\<时间戳>\install` 安装（显式 `/DIR=`），绝不安装到真实 `%LOCALAPPDATA%`；
3. 结束/失败都还原备份，并核对 `InstallLocation`、快捷方式、真实安装主程序 SHA256 未变（用例 `I90`/`Z01`）。

## 已知边界（脚本自身）

- 仅支持 Windows；依赖 `backend\.venv`（`requests` + `pymupdf`）。
- 1.0.0 的“挂起主线程”是 QA 技巧，产品本身不支持；1.1.0+ 请以 `--server-only` 为准。
- 安装器用例要求真实安装到临时目录，会短暂创建开始菜单快捷方式与卸载注册项；脚本已做备份/还原，但请在无人使用的机器/会话执行。
- 只验收“交付产物”，不做源码级单元测试（另有 `tests/run_backend_pytest.py`）。
