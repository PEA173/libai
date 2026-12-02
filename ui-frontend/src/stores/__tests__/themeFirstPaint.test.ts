// @vitest-environment jsdom
/**
 * T-469 ② · 首帧不闪浅色（审计 D1-2）
 *
 * 本体把引导脚本内联在 <head>（boot-theme.ts:22-36），脚本执行前已是最终色。
 * 我们的等价物是 index.html 里的内联脚本。这里不读注释、直接**跑那段真代码**：
 * 把 localStorage / matchMedia 摆成各种用户状态，看它写出的
 * documentElement.dataset.theme 与 color-scheme 是不是终态。
 *
 * 「首帧」的证明方式：脚本自己写 data-theme，不等 React 的 useEffect；
 * 另有一条断言钉住它在 <head> 内、且在模块脚本之前（顺序即执行时机）。
 */
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { SETTINGS_STORAGE_KEY } from '../useSettingsStore';

const HTML_PATH = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '../../../index.html',
);

function readHtml(): string {
  return readFileSync(HTML_PATH, 'utf8');
}

/** 取出 <head> 里那段内联主题脚本（唯一一个没有 src 的 <script>）。 */
function extractBootstrap(html: string): string {
  const match = html.match(/<script>([\s\S]*?)<\/script>/);
  if (!match) throw new Error('index.html 里没有内联引导脚本');
  return match[1];
}

function runBootstrap(code: string) {
  // eslint-disable-next-line no-new-func
  new Function(code)();
}

function resetDocument() {
  const root = document.documentElement;
  root.removeAttribute('data-theme');
  root.classList.remove('dark');
  root.style.colorScheme = '';
}

function stubSystemPrefersDark(prefersDark: boolean) {
  (window as unknown as { matchMedia: unknown }).matchMedia = (query: string) => ({
    matches: prefersDark,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
}

describe('T-469 ② 首帧引导脚本存在且在 <head> 内、样式与模块脚本之前', () => {
  it('index.html 的 <head> 里有内联脚本，位置在 </head> 与 </body> 之前', () => {
    const html = readHtml();
    expect(html).toContain('<script>');
    const scriptAt = html.indexOf('<script>');
    const headEnd = html.indexOf('</head>');
    const moduleAt = html.indexOf('type="module"');
    expect(scriptAt).toBeGreaterThan(-1);
    expect(scriptAt).toBeLessThan(headEnd);
    // 模块脚本（React 入口）之后才轮到它，就没有「首帧」可言了
    expect(scriptAt).toBeLessThan(moduleAt);
    // 引导脚本必须自己设 data-theme 与 color-scheme，不能只设其中一个
    const code = extractBootstrap(html);
    expect(code).toContain('data-theme');
    expect(code).toContain('colorScheme');
  });

  it('脚本读的持久化键与 store 的 persist name 是同一个', () => {
    expect(SETTINGS_STORAGE_KEY).toBe('settings-storage-v9.3');
    expect(extractBootstrap(readHtml())).toContain(SETTINGS_STORAGE_KEY);
  });
});

describe('T-469 ② 真跑脚本：首帧就是最终色', () => {
  const code = extractBootstrap(readHtml());

  beforeEach(() => {
    resetDocument();
    window.localStorage.clear();
  });
  afterEach(() => {
    resetDocument();
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it.each([
    ['没有存储 + 系统深色', undefined, true, 'dark'],
    ['没有存储 + 系统浅色', undefined, false, 'light'],
    ['themeMode=system + 系统深色', { themeMode: 'system' }, true, 'dark'],
    ['themeMode=system + 系统浅色', { themeMode: 'system' }, false, 'light'],
    ['显式 dark + 系统浅色（不许被系统改）', { themeMode: 'dark' }, false, 'dark'],
    ['显式 light + 系统深色（不许被系统改）', { themeMode: 'light' }, true, 'light'],
    ['老存储只有 theme=dark', { theme: 'dark' }, false, 'dark'],
    ['老存储只有 theme=light', { theme: 'light' }, true, 'light'],
  ] as const)('%s ⇒ 首帧 data-theme=%s', (_label, state, prefersDark, expected) => {
    if (state) {
      window.localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify({ state, version: 3 }));
    }
    stubSystemPrefersDark(prefersDark);
    runBootstrap(code);
    const root = document.documentElement;
    expect(root.dataset.theme).toBe(expected);
    expect(root.style.colorScheme).toBe(expected);
    expect(root.classList.contains('dark')).toBe(expected === 'dark');
  });

  it('存储内容坏掉（非 JSON）⇒ 退回 system，不抛、不留白属性', () => {
    window.localStorage.setItem(SETTINGS_STORAGE_KEY, '{not json');
    stubSystemPrefersDark(true);
    expect(() => runBootstrap(code)).not.toThrow();
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('脚本只读不写：不改写 localStorage（用户的选择不会被首帧脚本覆盖）', () => {
    const seed = JSON.stringify({ state: { themeMode: 'light' }, version: 3 });
    window.localStorage.setItem(SETTINGS_STORAGE_KEY, seed);
    stubSystemPrefersDark(true);
    runBootstrap(code);
    expect(window.localStorage.getItem(SETTINGS_STORAGE_KEY)).toBe(seed);
    expect(document.documentElement.dataset.theme).toBe('light');
  });
});
