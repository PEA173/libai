// @vitest-environment jsdom
/**
 * 浏览器快捷键：主进程侧纯函数（T-331 缺口③ · 测试 e / f）
 *
 * e. 映射：Ctrl+L→focus-address、F5→reload、Ctrl+F→find、Ctrl+T→new-tab、
 *    Ctrl+W→close-tab、Alt+←/→→back/forward（外加 Ctrl+R / Ctrl+Shift+R 两个刷新变体）
 * f. 门控：只有「浏览器标签获得焦点」（webview guest）才接管；应用界面 / 应用输入框一律放行
 *
 * 这两个文件都是纯函数、零 Electron 依赖，所以能在普通 vitest 里跑 —— 这正是当初把它
 * 从 main.mjs 拆出来的原因。
 */
import { describe, expect, it } from 'vitest';
import {
  NAVIGATION_ACTIONS,
  RENDERER_ACTIONS,
  SHORTCUT_TABLE,
  isNavigationAction,
  matchShortcut,
  resolveBrowserShortcut,
} from '../../../../../desktop/shortcutPolicy.mjs';

const webviewCtx = { focus: 'webview' as const };

describe('e. 快捷键映射（主进程纯函数）', () => {
  it.each([
    ['Ctrl+L', { key: 'l', control: true }, 'focus-address'],
    ['F5', { key: 'F5' }, 'reload'],
    ['Ctrl+R', { key: 'r', control: true }, 'reload'],
    ['Ctrl+Shift+R', { key: 'r', control: true, shift: true }, 'reload-hard'],
    ['Ctrl+F', { key: 'f', control: true }, 'find'],
    ['Ctrl+T', { key: 't', control: true }, 'new-tab'],
    ['Ctrl+W', { key: 'w', control: true }, 'close-tab'],
    ['Alt+←', { key: 'ArrowLeft', alt: true }, 'back'],
    ['Alt+→', { key: 'ArrowRight', alt: true }, 'forward'],
  ])('%s → %s', (_label, input, action) => {
    expect(resolveBrowserShortcut({ type: 'keyDown', ...input }, webviewCtx)?.action).toBe(action);
  });

  it('大小写不敏感（Shift 之外的 e.key 是大写字母也认）', () => {
    expect(resolveBrowserShortcut({ type: 'keyDown', key: 'L', control: true }, webviewCtx)?.action).toBe('focus-address');
  });

  it('meta（mac 的 Cmd）与 control 等价', () => {
    expect(resolveBrowserShortcut({ type: 'keyDown', key: 'f', meta: true }, webviewCtx)?.action).toBe('find');
  });

  it('未映射的组合一律不拦（不能把网页自己的键抢走）', () => {
    expect(matchShortcut({ key: 'l' })).toBeNull();
    expect(matchShortcut({ key: 'f', control: true, shift: true })).toBeNull();
    expect(matchShortcut({ key: 'a', control: true })).toBeNull();
    expect(matchShortcut({ key: 'Tab' })).toBeNull();
    expect(matchShortcut({ key: 'ArrowLeft' })).toBeNull();
  });

  it('keyUp 与按住不放（autoRepeat）不重复触发', () => {
    expect(matchShortcut({ type: 'keyUp', key: 'l', control: true })).toBeNull();
    expect(matchShortcut({ key: 'F5', isAutoRepeat: true })).toBeNull();
  });

  it('动作归类：导航类主进程做，UI 类发回渲染层，两张表不重叠且覆盖整张映射表', () => {
    const all = new Set([...NAVIGATION_ACTIONS, ...RENDERER_ACTIONS]);
    for (const row of SHORTCUT_TABLE) expect(all.has(row.action)).toBe(true);
    for (const action of NAVIGATION_ACTIONS) expect(RENDERER_ACTIONS.includes(action)).toBe(false);
    expect(isNavigationAction('reload')).toBe(true);
    expect(isNavigationAction('focus-address')).toBe(false);
  });
});

describe('f. 只在浏览器标签获得焦点时接管', () => {
  const ctrlL = { type: 'keyDown', key: 'l', control: true };
  const f5 = { type: 'keyDown', key: 'F5' };

  it('webview（浏览器标签）→ 接管', () => {
    expect(resolveBrowserShortcut(ctrlL, { focus: 'webview' })?.action).toBe('focus-address');
    expect(resolveBrowserShortcut(f5, { focus: 'webview' })?.action).toBe('reload');
  });

  it.each(['app', 'app-input', 'other'])('focus=%s（应用界面 / 应用输入框 / 其它）→ 不接管', (focus) => {
    expect(resolveBrowserShortcut(ctrlL, { focus: focus as 'app' })).toBeNull();
    expect(resolveBrowserShortcut(f5, { focus: focus as 'app' })).toBeNull();
    expect(resolveBrowserShortcut({ key: 't', control: true }, { focus: focus as 'app' })).toBeNull();
    expect(resolveBrowserShortcut({ key: 'w', control: true }, { focus: focus as 'app' })).toBeNull();
  });

  it('没给 context（默认应用界面）→ 不接管', () => {
    expect(resolveBrowserShortcut(ctrlL)).toBeNull();
  });
});
