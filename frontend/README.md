# frontend —— 前端（React + TypeScript + Vite）

界面源码：`src/`（`pages/` 页面、`components/` 组件、`lib/` API 与类型）。
构建产物 `dist/` 由后端托管，作为 Electron 桌面交付的前端输入（界面只跑 Electron 工作台；UI 验收在纯浏览器里注入 ovDesktop 桥 mock 驱动同一构建）。

## 常用命令

```bash
pnpm install     # 首次
pnpm dev         # 开发模式 http://localhost:5173，/api 与 /ws 代理到 127.0.0.1:8000
pnpm build       # tsc -b && vite build → dist/
pnpm lint        # oxlint
```

## 说明

- 构建目标是「老浏览器也能开」：`browserslist`（chrome/edge/firefox 90+、safari 14+）+ `lightningcss` 降级（oklch→rgb、展开 `@layer`）。
- 生产/交付构建用仓库根目录的一条命令统一出包（Electron 便携版）：

```powershell
pnpm electron:build
```

- 更完整的架构、接口与运行说明见**仓库根目录的 [README.md](../README.md)**。
