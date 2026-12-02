/**
 * browserShortcuts.ts — 主进程截到浏览器快捷键之后，渲染层这一侧的落点
 *
 * 焦点在内嵌页面里时，键盘事件进的是 webview 的 guest，渲染层的 window 收不到 keydown。
 * 所以主进程用 before-input-event 截住 KeyEvent，再按 action 发 IPC 回来（见
 * desktop/shortcutPolicy.mjs 与 desktop/main.mjs）。这个文件只做一件事：
 * 把 action 派发给「当前挂着的浏览器标签」，没有任何全局状态。
 *
 * 导航类动作（F5 / Ctrl+R / Ctrl+Shift+R / Alt+←→）由主进程直接在 guest 上执行，
 * 不走这里 —— 少一跳，也不会出现「渲染层还没挂上就按了键」的空窗。
 */
import { subscribeShellBrowserShortcut } from './shellBridge';

export type BrowserShortcutAction =
  | 'focus-address'
  | 'reload'
  | 'reload-hard'
  | 'find'
  | 'new-tab'
  | 'close-tab'
  | 'back'
  | 'forward';

/** 需要渲染层执行的动作（与 desktop/shortcutPolicy.mjs 的 RENDERER_ACTIONS 对齐） */
export const RENDERER_SHORTCUT_ACTIONS: BrowserShortcutAction[] = [
  'focus-address',
  'find',
  'new-tab',
  'close-tab',
];

export type BrowserShortcutHandlers = Partial<Record<BrowserShortcutAction, () => void>>;

/**
 * 派发一个动作；有处理器返回 true，没有返回 false。
 * 单独抽出来是为了能在 jsdom 里直接测「哪个 action 打到了哪个处理器」，不用装 IPC。
 */
export function dispatchShortcut(action: string, handlers: BrowserShortcutHandlers): boolean {
  const run = handlers[action as BrowserShortcutAction];
  if (typeof run !== 'function') return false;
  run();
  return true;
}

/** 订阅主进程的快捷键 IPC；返回取消订阅函数（React effect 的 cleanup 直接用） */
export function subscribeBrowserShortcuts(handlers: BrowserShortcutHandlers): () => void {
  return subscribeShellBrowserShortcut(({ action }) => {
    dispatchShortcut(action, handlers);
  });
}
