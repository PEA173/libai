// @vitest-environment jsdom
/**
 * 切标签保活 + 保活上限（T-331 缺口② · 测试 c / d）
 *
 * c. 两个 webview 常驻：切走不销毁（实例数不变、元素还是同一个），切回内容仍在
 * d. 开到第 7 个：最久未用且当前不可见的那个被销毁（纯函数 + 池行为各测一遍）
 *
 * 为什么钉「元素是同一个」：Electron 的 <webview> 一旦被重新 appendChild 或离开文档，
 * guest 进程就重来一次（等同刷新）。所以「保活」的判据只能是元素身份不变，
 * 而不是「重新加载后又出现了内容」。
 */
import { afterEach, describe, expect, it } from 'vitest';
import {
  MAX_LIVE_WEBVIEWS,
  WEBVIEW_LAYER_ID,
  getWebviewPool,
  pickEvictionVictim,
  resetWebviewPool,
  type EvictionCandidate,
} from '../webviewPool';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

const noop = () => undefined;
const tick = () => new Promise((resolve) => setTimeout(resolve, 2));
const webviews = () => Array.from(document.querySelectorAll('webview'));

afterEach(() => {
  resetWebviewPool();
  document.body.innerHTML = '';
  useEditorTabsStore.getState().resetTabs();
});

describe('d. 保活上限：纯函数 pickEvictionVictim', () => {
  const base = (over: Partial<EvictionCandidate> & { sessionId: string }): EvictionCandidate => ({
    lastUsedAt: 0,
    visible: false,
    live: true,
    ...over,
  });

  it('没到上限就不销毁任何人', () => {
    const entries = [base({ sessionId: 'a', lastUsedAt: 1 }), base({ sessionId: 'b', lastUsedAt: 2 })];
    expect(pickEvictionVictim(entries, 6, 'c')).toBeNull();
  });

  it('到上限后销毁「最久未用且不可见」的那个', () => {
    const entries = Array.from({ length: MAX_LIVE_WEBVIEWS }, (_v, i) =>
      base({ sessionId: 's' + (i + 1), lastUsedAt: i + 1 }),
    );
    expect(pickEvictionVictim(entries, MAX_LIVE_WEBVIEWS, 'new')).toBe('s1');
  });

  it('当前可见的那个不动，退而销毁第二久未用的', () => {
    const entries = Array.from({ length: MAX_LIVE_WEBVIEWS }, (_v, i) =>
      base({ sessionId: 's' + (i + 1), lastUsedAt: i + 1, visible: i === 0 }),
    );
    expect(pickEvictionVictim(entries, MAX_LIVE_WEBVIEWS, 'new')).toBe('s2');
  });

  it('已经被销毁（live:false）的条目不参与计数', () => {
    const entries = Array.from({ length: MAX_LIVE_WEBVIEWS }, (_v, i) =>
      base({ sessionId: 's' + (i + 1), lastUsedAt: i + 1 }),
    );
    entries[0] = base({ sessionId: 's1', lastUsedAt: 1, live: false });
    expect(pickEvictionVictim(entries, MAX_LIVE_WEBVIEWS, 'new')).toBeNull();
  });

  it('正被创建的那个（exclude）不参与候选', () => {
    const entries = [base({ sessionId: 'a', lastUsedAt: 1 })];
    expect(pickEvictionVictim(entries, 1, 'a')).toBeNull();
  });
});

describe('c. 切标签保活：webview 常驻层', () => {
  it('两个标签各自的 webview 同时存在，切走保持 display:block 且通过 visibility/opacity/transform 隐藏', async () => {
    const pool = getWebviewPool();
    pool.acquire('tab-a', { onState: noop }, 'https://a.example/');
    await tick();
    pool.acquire('tab-b', { onState: noop }, 'https://b.example/');
    pool.setVisible('tab-a', true);
    pool.setVisible('tab-b', true);

    expect(webviews()).toHaveLength(2);
    const layer = document.getElementById(WEBVIEW_LAYER_ID);
    expect(layer).not.toBeNull();
    // 常驻层挂在 body 上：不在任何路由组件里，切路由动不到它
    expect(layer?.parentElement).toBe(document.body);

    const hostA = document.querySelector('[data-lizui-webview-slot="tab-a"]') as HTMLElement;
    const beforeA = hostA.querySelector('webview');
    expect(beforeA).not.toBeNull();

    // 切走 tab-a：保持 display:block（防 Electron <webview> 合成层丢失白屏），用 visibility/opacity/pointerEvents/transform 隐藏
    pool.setVisible('tab-a', false);
    expect(hostA.style.display).toBe('block');
    expect(hostA.style.visibility).toBe('hidden');
    expect(hostA.style.opacity).toBe('0');
    expect(hostA.style.pointerEvents).toBe('none');
    expect(hostA.style.transform).toContain('-200vw');
    expect(webviews()).toHaveLength(2);
    expect(hostA.querySelector('webview')).toBe(beforeA);
    expect((beforeA as Element).isConnected).toBe(true);

    // 切回 tab-a：还是同一个元素，恢复可见
    pool.setVisible('tab-a', true);
    expect(hostA.style.display).toBe('block');
    expect(hostA.style.visibility).toBe('visible');
    expect(hostA.style.opacity).toBe('1');
    expect(hostA.style.pointerEvents).toBe('auto');
    expect(hostA.style.transform).toBe('none');
    expect(hostA.querySelector('webview')).toBe(beforeA);
    expect(pool.liveCount()).toBe(2);
  });

  it('切回时页面状态还在（同一个元素 + 它自己的 URL / 滚动位置）', async () => {
    const pool = getWebviewPool();
    const states: string[] = [];
    pool.acquire('tab-s', { onState: (s) => states.push(s.url) }, 'https://keep.example/');
    const wv = document.querySelector('[data-lizui-webview-slot="tab-s"] webview') as
      | (HTMLElement & Record<string, unknown>)
      | null;
    expect(wv).not.toBeNull();
    // 桩：真机上这些是 Electron 给的；jsdom 里 <webview> 只是未知元素
    let scrollTop = 0;
    if (wv) {
      wv.getURL = () => 'https://keep.example/page';
      wv.executeJavaScript = () => Promise.resolve(scrollTop);
    }
    pool.setVisible('tab-s', true);
    wv?.dispatchEvent(new Event('did-navigate'));
    scrollTop = 420;

    pool.setVisible('tab-s', false);
    await tick();
    pool.setVisible('tab-s', true);

    expect(document.querySelector('[data-lizui-webview-slot="tab-s"] webview')).toBe(wv);
    expect(states[states.length - 1]).toBe('https://keep.example/page');
    const readScroll = wv?.executeJavaScript as () => Promise<unknown>;
    await expect(readScroll()).resolves.toBe(420);
  });

  it('标签真被关掉（store 里没了这个 key）才销毁', async () => {
    useEditorTabsStore.getState().openTab({ key: 'tab-x', kind: 'browser', id: 'tab-x', path: '/browser/tab-x', title: '新标签页' });
    const pool = getWebviewPool();
    pool.acquire('tab-x', { onState: noop }, 'https://x.example/');
    expect(webviews()).toHaveLength(1);

    // 只是切走：不动
    pool.setVisible('tab-x', false);
    expect(webviews()).toHaveLength(1);

    // 关掉标签：销毁
    useEditorTabsStore.getState().closeTab('tab-x');
    expect(webviews()).toHaveLength(0);
    expect(pool.has('tab-x')).toBe(false);
  });

  it('开到第 7 个：最久未用的那个 webview 被销毁，宿主槽位保留', async () => {
    const pool = getWebviewPool();
    for (let i = 1; i <= MAX_LIVE_WEBVIEWS + 1; i += 1) {
      pool.acquire('tab-' + i, { onState: noop }, 'https://' + i + '.example/');
      await tick();
    }
    expect(pool.liveCount()).toBe(MAX_LIVE_WEBVIEWS);
    expect(webviews()).toHaveLength(MAX_LIVE_WEBVIEWS);
    const slot1 = document.querySelector('[data-lizui-webview-slot="tab-1"]');
    const slot7 = document.querySelector('[data-lizui-webview-slot="tab-7"]');
    expect(slot1?.querySelector('webview')).toBeNull();
    expect(slot7?.querySelector('webview')).not.toBeNull();
    // 被销毁的标签切回来时能重建（不是永久失去）
    pool.acquire('tab-1', { onState: noop });
    expect(document.querySelector('[data-lizui-webview-slot="tab-1"] webview')).not.toBeNull();
    expect(pool.liveCount()).toBe(MAX_LIVE_WEBVIEWS);
  });

  it('PDF 目标不会把 webview 导航到裸 PDF（换成本应用的查看器页）', async () => {
    const pool = getWebviewPool();
    pool.acquire('tab-pdf', { onState: noop });
    const wv = document.querySelector('[data-lizui-webview-slot="tab-pdf"] webview') as
      | (HTMLElement & Record<string, unknown>)
      | null;
    let loaded = '';
    if (wv) {
      wv.getURL = () => loaded;
      wv.loadURL = (url: string) => {
        loaded = url;
      };
    }
    pool.acquire('tab-pdf', { onState: noop })?.loadURL('https://a.example/report.pdf');
    expect(loaded).toContain('/pdf-viewer.html?');
    expect(loaded).toContain('lizui-pdf%3A%2F%2Ffetch%2F');
  });
});
