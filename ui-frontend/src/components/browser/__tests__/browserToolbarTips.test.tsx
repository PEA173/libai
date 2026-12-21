// @vitest-environment jsdom
/**
 * T-341 ②：工具条每个按钮都有中文悬停说明，且说明只从 plainCopy 出
 *
 * 用户的原话是「每个按钮都要有中文悬停说明」。这条不能靠肉眼数：
 *   - 源码断言：每个 data-testid="browser-btn-*" 的按钮都带 aria-label + title，
 *     且文案来自 plainCopy 常量（不是组件里临时写的字符串）；
 *   - 文案断言：plainCopy 里每个 BROWSER_TIP_* 非空、含中文、去掉括号里的快捷键后
 *     不含英文单词；
 *   - 运行时断言：真渲染出来的工具条，每个按钮的 title 都过同一套判定。
 */
import { existsSync, readFileSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import * as copy from '@/design-system/copy/plainCopy';

const { createMock } = vi.hoisted(() => ({ createMock: vi.fn() }));

vi.mock('@/api/webBrowser', () => ({
  webBrowserApi: {
    create: (...a: unknown[]) => createMock(...a),
    navigate: vi.fn(() => Promise.resolve({ data: {} })),
    back: vi.fn(() => Promise.resolve({ data: {} })),
    forward: vi.fn(() => Promise.resolve({ data: {} })),
    reload: vi.fn(() => Promise.resolve({ data: {} })),
    stop: vi.fn(() => Promise.resolve({ data: {} })),
    still: vi.fn(() => Promise.resolve(null)),
    probe: vi.fn(() => Promise.resolve({ data: { is_url: false } })),
    close: vi.fn(() => Promise.resolve({ data: {} })),
    openExternal: vi.fn(() => Promise.resolve({ data: {} })),
  },
  browserStreamUrl: (id: string) => `ws://test/${id}`,
  browserErrorText: (e: unknown) => String(e),
  toBrowserPageState: (d: unknown) => d,
  addressTargetFor: (_p: unknown, raw: string) => raw,
  bingSearchUrl: (q: string) => `https://www.bing.com/search?q=${encodeURIComponent(q)}`,
  FRAME_HEADER_BYTES: 8,
}));

import BrowserEngine from '../BrowserEngine';

/** 源码断言要读真文件：从 ui-frontend 或仓库根跑都能找到 */
function readEngineSource(): string {
  const candidates = [
    'src/components/browser/BrowserEngine.tsx',
    'ui-frontend/src/components/browser/BrowserEngine.tsx',
  ].map((p) => resolvePath(process.cwd(), p));
  const hit = candidates.find((p) => existsSync(p));
  if (!hit) throw new Error('找不到 BrowserEngine.tsx：' + candidates.join(' / '));
  return readFileSync(hit, 'utf8');
}

const ENGINE_SRC = readEngineSource();

const CHINESE = /[\u4e00-\u9fa5]/;
/** 去掉「（快捷键）」括注后不许再有英文单词：快捷键是键名，不是英文说明 */
function withoutKeyHint(text: string): string {
  return text.replace(/（[^）]*）/g, '').replace(/\([^)]*\)/g, '');
}
function isChineseCopy(text: string): boolean {
  const body = withoutKeyHint(text).trim();
  return body.length > 0 && CHINESE.test(body) && !/[A-Za-z]{2,}/.test(body);
}

/** 源码里每个工具条按钮的 testid（含只在特定状态下出现的） */
const EXPECTED_TIDS = [
  'browser-btn-back',
  'browser-btn-forward',
  'browser-btn-stop',
  'browser-btn-reload',
  'browser-btn-home',
  'browser-btn-go',
  'browser-btn-clear-address',
  'browser-btn-copy-url',
  'browser-btn-reader-inline',
  'browser-btn-bookmark',
  'browser-btn-find',
  'browser-btn-reader',
  'browser-btn-capture',
  'browser-btn-history',
  'browser-btn-bookmarks',
  'browser-btn-bookmark-delete',
  'browser-btn-zoom',
  'browser-btn-more',
  'browser-btn-fullscreen',
  'browser-btn-open-external',
];

beforeEach(() => {
  createMock.mockReset();
  createMock.mockImplementation(() => new Promise(() => {}));
  localStorage.clear();
  if (!window.matchMedia) {
    (window as unknown as Record<string, unknown>).matchMedia = () => ({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    });
  }
});

afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

describe('d. 工具条每个按钮都有非空中文说明', () => {
  it('源码断言：每个按钮都带 aria-label + title，且文案来自 plainCopy 常量', () => {
    const missing: string[] = [];
    for (const tid of EXPECTED_TIDS) {
      const at = ENGINE_SRC.indexOf(`data-testid="${tid}"`);
      if (at < 0) {
        missing.push(tid + '（源码里没有这个 testid）');
        continue;
      }
      // aria-label 写在 testid 之前、title 写在之后：两头都留出窗口
      const block = ENGINE_SRC.slice(Math.max(0, at - 260), at + 480);
      if (!/aria-label=\{/.test(block)) missing.push(tid + '（缺 aria-label）');
      if (!/title=\{/.test(block)) missing.push(tid + '（缺 title 悬停说明）');
      if (!/BROWSER_TIP_|browserZoomTip|browserTip\(/.test(block)) {
        missing.push(tid + '（文案不是 plainCopy 常量）');
      }
    }
    expect(missing, '这些按钮的悬停说明不合格：' + missing.join(' / ')).toEqual([]);
  });

  it('源码断言：工具条里不再有硬编码的 Tooltip 文案', () => {
    const toolbarStart = ENGINE_SRC.indexOf('data-testid="browser-toolbar"');
    expect(toolbarStart).toBeGreaterThan(0);
    const toolbar = ENGINE_SRC.slice(toolbarStart, ENGINE_SRC.indexOf('browser-page'));
    const hardcoded = toolbar.match(/<Tooltip title="[^"]*"/g) ?? [];
    expect(hardcoded, '这些还写死在组件里：' + hardcoded.join(' / ')).toEqual([]);
  });

  it('文案断言：plainCopy 里每个 BROWSER_TIP_* 非空、中文、无英文单词', () => {
    const tips = Object.entries(copy).filter(
      ([name, value]) => name.startsWith('BROWSER_TIP_') && typeof value === 'string',
    ) as Array<[string, string]>;
    expect(tips.length, '工具条说明至少这么多条').toBeGreaterThanOrEqual(20);
    const bad = tips.filter(([, v]) => !isChineseCopy(v)).map(([k, v]) => k + '=' + v);
    expect(bad, '不合格的说明文案：' + bad.join(' / ')).toEqual([]);
  });

  it('运行时断言：渲染出来的工具条里，每个按钮的 title 都过同一套判定', () => {
    render(<BrowserEngine sessionId="t341-d" />);
    const toolbar = screen.getByTestId('browser-toolbar');
    const buttons = Array.from(toolbar.querySelectorAll('button'));
    expect(buttons.length, '工具条按钮数量不对').toBeGreaterThanOrEqual(12);

    const bad = buttons
      .map((b) => ({ text: b.getAttribute('title') ?? '', label: b.getAttribute('aria-label') ?? '' }))
      .filter((x) => !isChineseCopy(x.text) || !CHINESE.test(x.label));
    expect(bad, '这些按钮的悬停说明不合格：' + JSON.stringify(bad)).toEqual([]);
  });

  it('「自适应」是纯文字按钮：说明写清它做什么，而不是复述按钮上的两个字', () => {
    render(<BrowserEngine sessionId="t341-d2" />);
    const zoom = screen.getByTestId('browser-btn-zoom');
    expect(zoom.textContent).toContain('自适应');
    const tip = zoom.getAttribute('title') ?? '';
    expect(tip).toBe(copy.BROWSER_TIP_RESPONSIVE);
    expect(tip.length).toBeGreaterThan('自适应'.length);
    expect(tip).toContain('宽度');
  });
});
