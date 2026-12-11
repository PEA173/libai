/**
 * windowOpenPolicy.mjs — 桌面壳的「纯决策」层
 *
 * 为什么单独一个文件：这些判断（新窗口该去哪、webview 允许带什么偏好）是**业务规则**，
 * 值得被单测钉住；而 main.mjs 一旦 import electron，就只能在 Electron 运行时里跑，
 * 普通 Node 的 vitest 加载不了。所以这里零依赖，main.mjs 只负责「拿决策 → 执行副作用」。
 */

/** 主进程 → 渲染进程：让前端在应用内新开一个内置浏览器标签 */
export const OPEN_IN_NEW_TAB_CHANNEL = 'lizui:open-in-new-tab';

/** 内置浏览器的固定分区：登录态（cookie/localStorage）跟着这个分区持久化 */
export const WEBVIEW_PARTITION = 'persist:lizui-browser';


const HTTP_RE = /^https?:\/\//i;

/** 只认 http/https —— webview 与 window.open 都不该出现别的协议 */
export function isHttpUrl(value) {
  return typeof value === 'string' && HTTP_RE.test(value.trim());
}

/**
 * window.open / target=_blank 的落点决策。
 *
 * 用户明确要求「和真正的浏览器一样」：新窗口必须开到**应用内新标签**（复用内置浏览器的
 * 会话、标签条、前进后退），而不是弹一个没有地址栏的系统窗口。所以 http(s) 一律 deny
 * 原生窗口 + 把 url 交回渲染层；其它协议（mailto:、自定义 app 协议）没法在一个
 * 网页视图里渲染，直接拦下并留日志，不做静默的「点了没反应」之外的展开动作。
 *
 * @param {string} rawUrl
 * @param {string} [disposition] Electron 给的 'foreground-tab' / 'background-tab' / 'new-window' / 'default'
 * @returns {{action: 'deny'|'allow', url: string, reason: string, disposition?: string}}
 */
export function decideWindowOpen(rawUrl, disposition = 'foreground-tab') {
  const url = typeof rawUrl === 'string' ? rawUrl.trim() : '';
  if (!url) return { action: 'deny', url: '', reason: 'empty' };
  if (isHttpUrl(url)) return { action: 'deny', url, reason: 'in-app-tab', disposition };
  return { action: 'deny', url: '', reason: 'blocked-scheme' };
}

/**
 * will-attach-webview 的安全校验：**把渲染层能碰的东西收窄到确定值**。
 *
 * 前端创建 <webview> 时不给任何 webPreferences（也不需要），但主进程不能假设它没给：
 * 一旦某天有人往标签里塞 preload 或 nodeIntegration，注入面就从「网页」扩到「本机」。
 * 所以这里逐项钉死，并把 preload 整个删掉（网页视图不需要桥，新窗口由主进程接管）。
 *
 * @param {Record<string, any>} webPreferences 渲染层给的（不可信）
 * @param {Record<string, any>} params will-attach-webview 的 params
 */
export function sanitizeWebviewPreferences(webPreferences = {}, params = {}) {
  const next = { ...webPreferences };
  delete next.preload;
  next.nodeIntegration = false;
  next.nodeIntegrationInSubFrames = false;
  next.contextIsolation = true;
  next.sandbox = true;
  next.webSecurity = true;
  next.allowRunningInsecureContent = false;
  // PDF：Chromium 的内置阅读器是插件，不开这一项打开 PDF 会变成下载或空白
  next.plugins = true;
  // 隐藏标签的计时器 / rAF 降频。2026-12-12 起内置浏览器不再回收 guest（开多少标签都保活），
  // 靠这条让「挂在后台的十几个标签」不各跑一份满速定时器；页面本身不卸载、不重载，
  // 声音也照常播（节流不打断媒体管线）。显式钉 true：渲染层的 webpreferences 属性改不动它。
  next.backgroundThrottling = true;
  next.partition =
    typeof next.partition === 'string' && next.partition.startsWith('persist:')
      ? next.partition
      : WEBVIEW_PARTITION;

  const src = typeof params?.src === 'string' ? params.src.trim() : '';
  const allowed = src === '' || src === 'about:blank' || isHttpUrl(src);
  return { webPreferences: next, allowed, reason: allowed ? 'ok' : 'blocked-src' };
}

/**
 * 右键菜单模板（纯数据，不含 Menu 实例）。
 *
 * 为什么必须有：Electron 的 <webview> **没有**浏览器默认右键菜单 —— 不接这条事件，
 * 用户右键就是干脆什么都不发生，而这正是「不像真浏览器」的典型症候。
 * 这里按 Chromium 给的真实 params 生成与 Chrome 同构的条目，main.mjs 只负责
 * 把 role/id 翻成 Menu 项并弹出来。
 *
 * @param {Record<string, any>} params context-menu 事件参数（linkURL / selectionText / isEditable / editFlags…）
 * @param {{canGoBack?: boolean, canGoForward?: boolean}} [nav]
 * @returns {Array<Record<string, any>>}
 */
export function buildContextMenuTemplate(params = {}, nav = {}) {
  const p = params || {};
  const page = [];
  if (p.linkURL) {
    page.push({ id: 'open-link-in-new-tab', label: '在新标签页中打开链接' });
    page.push({ id: 'copy-link-address', label: '复制链接地址' });
  }
  if (p.selectionText) {
    page.push({ id: 'copy', label: '复制', role: 'copy' });
  }
  if (p.isEditable) {
    page.push({ id: 'cut', label: '剪切', role: 'cut', enabled: Boolean(p.editFlags?.canCut) });
    page.push({ id: 'paste', label: '粘贴', role: 'paste', enabled: Boolean(p.editFlags?.canPaste) });
  }
  page.push({ id: 'select-all', label: '全选', role: 'selectAll' });
  if (p.isEditable || p.selectionText) {
    page.push({ type: 'separator' });
    page.push({ id: 'copy-page-address', label: '复制网页地址' });
  }

  return [
    { id: 'back', label: '后退', enabled: Boolean(nav.canGoBack) },
    { id: 'forward', label: '前进', enabled: Boolean(nav.canGoForward) },
    { id: 'reload', label: '重新加载' },
    { type: 'separator' },
    ...page,
  ];
}
