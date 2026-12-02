# desktop/ — 梨最好食 桌面壳

Electron 外壳，只做一件事：把现在跑在系统浏览器里的 Web 前端装进桌面窗口，并把
**内置浏览器**换成真 Chromium（`<webview>`），这样选中复制、右键菜单、下载、PDF、
视频、输入法候选框、多标签、登录态都按真浏览器的方式工作。

## 启动开发环境

前置：后端与前端 dev server 都跑起来（桌面壳只加载它们，不自己起）。

```powershell
# 1) 仓库根：Redis + 后端 :8000（或直接 .\start-all.ps1）
.\start-redis.ps1
cd backend; python -m uvicorn app.main:app --reload --port 8000

# 2) 另一个窗口：前端 :5200
cd ui-frontend; npm run dev

# 3) 再一个窗口：桌面壳
cd desktop; npm install   # 只装 electron / electron-builder（devDependency）
npm run dev
```

- 默认加载 `http://127.0.0.1:5200`；换地址用 `LIZUI_SHELL_URL=http://127.0.0.1:5201 npm run dev`。
- 前端还没起来时主进程每 500ms 重试并打印 `[shell] 等待前端 dev server…`，不会白屏静默。
- `npm run smoke`：不依赖前后端，自检 preload 标记 + `<webview>` 能否真的创建出来，跑完自行退出（exit 0 表示通过）。

## 文件

| 文件 | 作用 |
|---|---|
| `main.mjs` | 主进程：建窗口、新窗口落点、下载、证书错误、`will-attach-webview` 安全校验、去掉应用菜单、浏览器快捷键接管、`lizui-pdf://` 取字节 |
| `preload.mjs` | 只暴露 `window.__LIZUI_SHELL__`（kind/version/onOpenInNewTab/onBrowserShortcut），不交 ipcRenderer |
| `windowOpenPolicy.mjs` | 纯决策函数（零 electron 依赖），供主进程使用、供 vitest 单测 |
| `shortcutPolicy.mjs` | 纯决策：浏览器快捷键表 + `resolveBrowserShortcut`（只管浏览器标签，不抢应用快捷键） |
| `pdfProxyPolicy.mjs` | 纯决策：`lizui-pdf://` 编解码与请求/响应头（PDF 跨站取字节用） |
| `verify-pdf-lazy.mjs` | 构建产物断言：首屏 bundle 不含 pdf.js、pdf.js 是独立 chunk、离线资源就位 |
| `smoke.mjs` | 无人值守自检（27 项），跑真实 `<webview>` |
| `fixtures/probe.webm` | 视频真播探针（1.2s / 160×120 / VP8，11.7KB） |

## 自检（npm run smoke）

`npm run smoke` 会起一个本地 fixture server，用真实 `<webview>` 把「像不像真浏览器」逐项验一遍，
结果写 `_smoke-result.json` / `_smoke-result.jsonl`，主窗口截图写 `_shell-window.png`：
选中复制、右键菜单、下载落盘、PDF、视频编解码、前进/后退/刷新、多标签、新窗口、登录态。
对着真应用跑也支持：

```powershell
$env:LIZUI_SHELL_SMOKE_URL = "http://127.0.0.1:5200"; npm run smoke
```

**前置**：PDF 那两项要用到构建产物里的查看器页，所以先 `cd ui-frontend && npm run build`
（或者让 dev server 停在 5200，冒烟会退回用它）。没有产物时这两项会明确 FAIL，不会假装通过。

结论（详见 `docs/T-331-内置浏览器三缺口与去菜单-修复报告.md`）：

- **PDF 由应用自己的查看器渲染**：Electron 不带 Chrome 的 PDF 阅读器（普通 BrowserWindow 里
  同样是 `document.embeds = 0`），所以 PDF 一律换成应用内 `pdf-viewer.html`（pdf.js），
  跨站 PDF 走 `lizui-pdf://` 由主进程代取字节（不吃 CORS）。首屏 bundle 里没有 pdf.js。
- **切标签保活**：webview 常驻在 `#lizui-webview-layer`（不在路由树里），切走只 `display:none`；
  最多保活 6 个，超出按最久未用销毁；只有标签被关掉才真销毁。
- **浏览器快捷键**：焦点在内嵌页面里时由主进程 `before-input-event` 接管
  （Ctrl+L / F5 / Ctrl+R / Ctrl+Shift+R / Ctrl+F / Ctrl+T / Ctrl+W / Alt+←→），
  只挂在 webview 的 guest 上，应用界面一个键都不抢。
- **应用菜单已彻底移除**：`Menu.setApplicationMenu(null)`。刷新/前进后退改由主进程快捷键提供，
  开发者工具补回 F12 / Ctrl+Shift+I，复制粘贴等编辑命令本来就由 Chromium 自己处理（实测通）。
  右键菜单不受影响（那是 `context-menu` 事件自建的）。
- **allowpopups 必须写**：Electron 45 里不写这个属性，`window.open` 根本不会交到
  `setWindowOpenHandler`（点了没反应）。写了之后主进程一律 deny 并转成应用内新标签，
  系统窗口仍然不会出现。
- **本机注意**：如果 shell 里带了 `ELECTRON_RUN_AS_NODE=1`，`electron` 会退化成纯 Node 并报
  `does not provide an export named 'BrowserWindow'` —— 先 `unset ELECTRON_RUN_AS_NODE`。

## 打包（本阶段不做）

`npm run build` 走 electron-builder，但安装包属于后续 D 阶段，需要补齐的东西见
`docs/内置浏览器-Electron桌面壳.md` 的「打包后续清单」。
