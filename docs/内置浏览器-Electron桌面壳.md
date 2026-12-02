# 内置浏览器：Electron 桌面壳 + 真 Chromium（<webview>）— T-328

> 用户原话：「必须做到和真正的浏览器一样」。
> 根因：内置浏览器原来是**后端 Playwright Chromium + CDP 帧 → <canvas> 屏幕流**。
> canvas 是「像素」，天生没有选中文字、没有浏览器右键菜单、没有 PDF 阅读器、
> 没有视频解码、也没有输入法候选框定位。要「一样」，只能把页面交给真 Chromium 自己渲染。

## 1. 怎么启动（开发环境）

```powershell
# ① 后端 + Redis（仓库根）
.\start-redis.ps1
cd backend; python -m uvicorn app.main:app --reload --port 8000

# ② 前端 dev server（另一个窗口）
cd ui-frontend; npm run dev        # http://127.0.0.1:5200

# ③ 桌面壳（第三个窗口）
cd desktop
npm install                        # 只装 electron / electron-builder（devDependency）
npm run dev                        # 窗口加载 http://127.0.0.1:5200
```

- 换地址：`LIZUI_SHELL_URL=http://127.0.0.1:5201 npm run dev`。
- 前端没起来时主进程每 500ms 重试并打印 `[shell] 等待前端 dev server…`，不白屏。
- `npm run smoke`：无人值守自检（不需要前后端），跑完自动退出，exit 0 = 全通过。
- 日志固定落 `desktop/_shell.log`（Windows 上 electron.exe 是 GUI 子系统程序，从终端
  重定向 stdout 经常一个字节都拿不到，实测 2026-11-01）。

## 2. 两条渲染分支（都在代码里，web 降级不删）

| 分支 | 判据 | 渲染 | 代码位置 |
|---|---|---|---|
| 桌面壳（Electron） | `window.__LIZUI_SHELL__?.kind === 'electron'` | `<webview>` 真 Chromium | `ui-frontend/src/components/browser/ElectronWebview.tsx`；分支点在 `BrowserEngine.tsx` 的 `shellMode ?` 三目 |
| 系统浏览器 | 没有壳标记（undefined） | 原来的 canvas 屏幕流（后端 Playwright + WS 帧） | `BrowserEngine.tsx` 里 `<canvas ref={canvasRef} …>` 那一支，一行未改 |

支撑文件：

| 文件 | 作用 |
|---|---|
| `desktop/main.mjs` | 主进程：窗口、新窗口落点、右键菜单、下载、证书错误、`will-attach-webview` 安全校验 |
| `desktop/preload.mjs` | 只暴露 `window.__LIZUI_SHELL__ = { kind, version, onOpenInNewTab }`，不交 ipcRenderer |
| `desktop/windowOpenPolicy.mjs` | 零依赖纯决策：新窗口落点、webview 偏好收窄、右键菜单模板（可单测） |
| `desktop/smoke.mjs` | 无人值守自检（下面 10 项的机器证据都出自这里） |
| `ui-frontend/src/components/browser/shellBridge.ts` | 壳检测 + 新窗口订阅 + 地址栏本地解析 `shellAddressTarget` |
| `ui-frontend/src/components/browser/shellNewTab.ts` | `target=_blank` → 应用内新标签（写 useEditorTabsStore） |
| `ui-frontend/src/components/browser/BrowserTab.tsx` | 订阅主进程「新窗口」→ 开标签并导航；把初始网址交给新标签 |

双向同步：`<webview>` 的 `did-navigate` / `did-navigate-in-page` / `page-title-updated` /
`did-start-loading` / `did-stop-loading` → `handleWebviewState` → 地址栏、标签名、
前进/后退可用状态、加载进度条；反向（地址栏回车、后退/前进/刷新/停止/主页、缩放、
页内查找）都直连 `<webview>` 的方法，不再绕后端。

## 3. 「和真浏览器一样」逐项结论

证据来源：`cd desktop && npm run smoke`（结果落 `desktop/_smoke-result.json` 与
`_smoke-result.jsonl`，同一份结论在**纯 data: 页面**和**真应用页面 http://127.0.0.1:5200**
下各跑过一遍，均 15 通过 / 1 失败）。

| # | 项 | 结论 | 证据 / 原因 |
|---|---|---|---|
| 1 | 选中复制 | ✅ 做到 | 页内真实选中（`window.getSelection()` = "copy probe 梨最好食"）→ 向 guest 发真 Ctrl+C → `clipboard.readText()` 读回同一串 |
| 2 | 右键菜单 | ✅ 做到（自建） | Electron **没有**浏览器默认右键菜单，所以主进程接 `context-menu` 按 Chromium 的 params 造一份。真右键（sendInputEvent）触发后模板为：后退/前进/重新加载/复制/全选/复制网页地址；`selectionText` = "copy probe 梨最好食" |
| 3 | 下载 | ✅ 做到 | `will-download` 落到系统下载目录：`F:\Users\91537\Downloads\t328-probe.txt`，内容 "t328-download-probe"，done=completed |
| 4 | PDF 内嵌 | ❌ 做不到（本机构建） | `document.contentType` 正确识别 `application/pdf`，但 `document.embeds = 0`（无 PDFium 阅读器）。对照组：**普通 BrowserWindow + plugins:true 打开同一个 PDF 也是 embeds=0** ⇒ Electron 45 不带 Chrome 的 PDF 阅读器扩展，不是 webview 的锅。见「后续清单」第 1 条 |
| 5 | 视频 | ⚠️ 起播前提达成 | webview 内 `canPlayType`：`video/mp4=maybe`、`avc1.42E01E=probably`、`video/webm=maybe` ⇒ H.264/WebM 解码可用。未做真实码流播放（需要真实视频源，本机离线 fixture 造不出合法码流） |
| 6 | 输入法 | ⚠️ 需人工 | 中文输入法候选框定位无法自动断言（要真的装 IME + 人眼）。但这一点正是 canvas 方案**做不到**的：候选框由 Chromium + IMM32 贴在真实输入框上，canvas 里没有输入框。webview 是原生输入框，行为与浏览器一致 |
| 7 | 多标签 | ⚠️ 半 | 两个 `<webview>` 同时独立加载（`?tab=a` / `?tab=b`，各自标题 URL 互不干扰）✅；**切标签保活 ❌** —— 标签是路由（`/browser/:tabId`），切走会卸载 BrowserEngine → webview 被销毁，切回来是重新加载（滚动/表单状态丢）。修法见「后续清单」第 2 条 |
| 8 | 前进/后退/刷新 | ✅ 做到 | 新建 webview：load `?nav=2` → `canGoBack=true` → goBack 回到 `?nav=1` 且 `canGoForward=true` → goForward 回 `?nav=2` → reload 成功 |
| 9 | 登录态 | ✅ 做到 | 在 `persist:lizui-browser` 分区写 `document.cookie='lizui_probe=1'` → 销毁 webview → 新建同源页 → cookie 仍在（before/after 都是 `lizui_probe=1`） |
| 10 | 新窗口 | ✅ 做到 | `window.open(url,'_blank')` 与 `<a target="_blank">` 点击都被主进程 `setWindowOpenHandler` 拦下，url 经 preload 回到渲染层（收到的 url 与期望完全一致），**没有弹系统窗口** |

### 一处刻意的偏差：webview 写了 allowpopups

任务书写的是 `allowpopups=false`。实测（`desktop/_smoke.log`）Electron 45 的语义是：

- **不写**这个属性 → `window.open` 被 webview 内部直接掐掉，主进程 `setWindowOpenHandler`
  **收不到请求**，表现就是「点链接没反应」（先按任务书写法实现，烟测连挂两条）；
- **写**这个属性 → 请求交到主进程，而主进程 `decideWindowOpen` 一律 `{action:'deny'}` +
  转成应用内新标签，系统窗口依然不会出现。

所以最终写法是「开 allowpopups + 主进程一律 deny」，满足的是用户要的结果（新窗口进应用内新标签、
不弹系统窗），而不是字面上的属性值。这条已同步到 `ElectronWebview.tsx` 的注释与单测断言。

## 4. 测试与棘轮

| 命令 | 结果 |
|---|---|
| `cd ui-frontend && npx vitest run src/components/browser tests/shellWindowOpenPolicy.test.ts` | **5 文件 / 32 用例全绿**（含既有 `instantNewTab.test.tsx` 6 条） |
| `cd desktop && npm run smoke` | **15 通过 / 1 失败**（唯一失败是第 4 项 PDF，属 Electron 构建能力） |
| `npx tsc --noEmit` | 本单触及的文件（`components/browser/**`）**0 错误**；仓库整体当时有 10 条错误，全部落在 `src/components/__tests__/T329.aiPanelAnatomy.test.tsx`（另一任务正在写的文件，与本单无关） |
| `python verify_style.py` | 通过 11 / 警告 1 / **失败 0**（本单新增文件硬编码色值 0） |
| `python verify_logic.py` | 通过 16 / 警告 8 / **失败 0** |
| `python verify_system.py` | 失败 1 —— 同样只是上面那条 T329 文件里的 TS 错误 |

新增单测（4 个文件）：

- `src/components/browser/__tests__/shellBridge.test.tsx`：壳标记只在 Electron 里成立、
  形状不对一律当 web、地址栏本地解析（https/http/必应三分支）。
- `src/components/browser/__tests__/webviewBranch.test.tsx`：**web 模式渲染 canvas 且无 webview**、
  **桌面壳渲染 webview 且无 canvas**；`did-navigate`/`did-start-loading`/`did-stop-loading`/
  `page-title-updated` 与地址栏、前进后退、标签名的同步；地址栏回车直连 `loadURL`。
- `src/components/browser/__tests__/shellNewTab.test.tsx`：新窗口 → 标签 store 多一条
  `kind:'browser'` 标签 + 初始网址挂对 + 路由切过去。
- `tests/shellWindowOpenPolicy.test.ts`：主进程纯决策（新窗口落点、webview 偏好收窄、
  右键菜单模板）+ 装配检查（`setWindowOpenHandler`/`will-download`/`certificate-error`/
  `will-attach-webview`/`webviewTag:true`/preload 只暴露一个对象/依赖只有两个）。

## 5. 打包（后续 D 阶段，本单不做）

`desktop/package.json` 已带 `build` 脚本（electron-builder）与最小 `build` 段，但**没有**做安装包。
真要出安装包还需要：

1. 前端产物：`ui-frontend` 先 `npm run build` 出 `dist/`，壳改为加载 `file://…/dist/index.html`
   （现在只加载 dev server），并处理 history 路由的 `base` 与 `BrowserRouter` 的 file 协议。
2. 后端：把 `uvicorn` 作为 sidecar 一起打进去（或改成本机服务 + 启动器），
   并在壳启动时做端口探测/拉起，否则装完只有前端。
3. 图标 `build/icon.ico`、`appId`/`productName` 复核（现在是 `com.lizuihaoshi.novel` / 梨最好食）。
4. `files` 白名单补 `smoke.mjs` 之外的运行期文件（现在只列 `main.mjs`/`preload.mjs`/`windowOpenPolicy.mjs`）。
5. 自动更新通道（electron-updater）与签名证书；`asar` 下 webview preload 路径要改成 `app.asar` 内路径。

## 6. 后续清单（本单发现的真缺口，只列不改）

1. **PDF 内嵌**：Electron 不带 Chrome 的 PDF 阅读器。要么在主进程把 `application/pdf`
   的导航接管成「下载」或「外部打开」，要么在前端加 pdf.js 预览页（后者才叫「和浏览器一样」）。
2. **切标签保活**：把各浏览器标签的 `<webview>` 挂到一个常驻层按 tabId 显示/隐藏，
   而不是随路由卸载；否则切回来永远重新加载（Chrome 语义是保留）。
3. 阅读器模式 / 网页捕获截图：这两条建立在后端那份页面副本上（取正文、截图），
   桌面壳里没有通道，已按「能用的才展示」在桌面壳下**整块不渲染**；要恢复得给壳补本地实现。
4. 证书错误目前「只告警不拦」（按任务书），上生产前建议改成白名单域名 + 明确提示。
5. **浏览器快捷键在网页内不生效**：Ctrl+L / Ctrl+F / F5 / Ctrl+D 等是挂在前端
   `window` 上的，焦点在 `<webview>` 里时按键被网页进程吃掉，只有焦点在地址栏/工具栏时
   才响应。修法：主进程监听 `contents.on('before-input-event')` 转成应用动作（Chrome 就是这么做的）。
6. 浏览器引擎的选择器（`data-lizui-webview-host`）与 `shellMode` 判定都是单次求值；
   若将来做「壳内热切换」（不重启就切 canvas/webview），需要改成可响应 store。
