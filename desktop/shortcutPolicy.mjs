/**
 * shortcutPolicy.mjs — 内置浏览器快捷键的「映射 + 该不该接管」纯决策层
 *
 * 为什么要单独一个文件：快捷键映射和焦点门控是**业务规则**，值得被单测钉住；
 * 而 main.mjs 一旦 import electron 就只能在 Electron 运行时里跑，普通 Node 的
 * vitest 加载不了（同 windowOpenPolicy.mjs 的理由）。
 *
 * 为什么必须由主进程接管：焦点在内嵌页面里时，键盘事件进的是 webview 的 guest
 * webContents，渲染层的 window 根本收不到 keydown。所以只能在主进程用
 * before-input-event 截，再按 action 分派（导航类主进程直接做，UI 类发回渲染层）。
 *
 * 为什么不能抢应用自己的快捷键：接管面**只开在浏览器标签**上 —— 主进程只给
 * type === 'webview' 的 webContents 挂 before-input-event，应用界面（编辑区、
 * 设置页、AI 面板）的按键永远走原来的路。resolveBrowserShortcut 里还有第二道
 * focus 判定，两道都过才拦。
 */

/** 主进程 → 渲染层：在浏览器标签里执行一个 UI 动作（聚焦地址栏 / 页内查找 / 新标签 / 关标签） */
export const BROWSER_SHORTCUT_CHANNEL = 'lizui:browser-shortcut';

/**
 * 快捷键表（唯一真源）。测试按这张表参数化，文档与界面提示也照它写。
 * keys 只用于日志与报告；匹配看 key/primary/alt/shift。
 */
export const SHORTCUT_TABLE = [
  { action: 'focus-address', keys: 'Ctrl+L', key: 'l', primary: true, alt: false, shift: false },
  { action: 'reload', keys: 'F5', key: 'F5', primary: false, alt: false, shift: false },
  { action: 'reload', keys: 'Ctrl+R', key: 'r', primary: true, alt: false, shift: false },
  { action: 'reload-hard', keys: 'Ctrl+Shift+R', key: 'r', primary: true, alt: false, shift: true },
  { action: 'find', keys: 'Ctrl+F', key: 'f', primary: true, alt: false, shift: false },
  { action: 'new-tab', keys: 'Ctrl+T', key: 't', primary: true, alt: false, shift: false },
  { action: 'close-tab', keys: 'Ctrl+W', key: 'w', primary: true, alt: false, shift: false },
  { action: 'back', keys: 'Alt+←', key: 'ArrowLeft', primary: false, alt: true, shift: false },
  { action: 'forward', keys: 'Alt+→', key: 'ArrowRight', primary: false, alt: true, shift: false },
];

/** 主进程自己执行、不需要渲染层参与的动作 */
export const NAVIGATION_ACTIONS = ['reload', 'reload-hard', 'back', 'forward'];
/** 需要渲染层配合的动作（聚焦地址栏 / 开查找栏 / 开新标签 / 关当前标签） */
export const RENDERER_ACTIONS = ['focus-address', 'find', 'new-tab', 'close-tab'];

/** 唯一配得上「浏览器标签获得焦点」的来源标记 */
const BROWSER_FOCUS = 'webview';

/** before-input-event 的 input 归一化：Electron 用 control/meta，有的调用方写成 ctrl */
function normalizeInput(input = {}) {
  const rawKey = typeof input.key === 'string' ? input.key : '';
  return {
    key: rawKey.length === 1 ? rawKey.toLowerCase() : rawKey,
    primary: Boolean(input.control ?? input.ctrl) || Boolean(input.meta),
    alt: Boolean(input.alt),
    shift: Boolean(input.shift),
    type: typeof input.type === 'string' ? input.type : 'keyDown',
    autoRepeat: Boolean(input.isAutoRepeat ?? input.autoRepeat),
  };
}

/**
 * 键位 → 动作（不看焦点）。命中返回表项副本，未命中返回 null。
 * @param {Record<string, unknown>} input before-input-event 的 input
 */
export function matchShortcut(input) {
  const n = normalizeInput(input);
  if (n.type !== 'keyDown' || n.autoRepeat || !n.key) return null;
  for (const row of SHORTCUT_TABLE) {
    if (row.key !== n.key) continue;
    if (row.primary !== n.primary) continue;
    if (row.alt !== n.alt) continue;
    if (row.shift !== n.shift) continue;
    return { ...row };
  }
  return null;
}

/**
 * 键位 → 该不该接管（焦点门控之后）。
 *
 * @param {Record<string, unknown>} input before-input-event 的 input
 * @param {{focus?: 'webview'|'app'|'app-input'|'other'}} [context]
 *        focus 由调用方按「这个 webContents 是什么」给出：webview guest = 'webview'；
 *        应用界面 = 'app'；应用界面里的输入框 = 'app-input'（显式区分只是为了让日志与
 *        测试读得懂，二者一律放行）。
 * @returns {{action: string, keys: string}|null}
 */
export function resolveBrowserShortcut(input, context = {}) {
  const focus = context.focus || 'app';
  if (focus !== BROWSER_FOCUS) return null;
  const hit = matchShortcut(input);
  return hit ? { action: hit.action, keys: hit.keys } : null;
}

/** 主进程侧是否自己处理该动作（否则发 IPC 给渲染层） */
export function isNavigationAction(action) {
  return NAVIGATION_ACTIONS.includes(action);
}
