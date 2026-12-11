// @vitest-environment jsdom
/**
 * 切标签保活（T-331 缺口②）+ 「开多少标签都不重载」（2026-12-12 用户要求）
 *
 * c. 两个 webview 常驻：切走不销毁（实例数不变、元素还是同一个），切回内容仍在
 * d. 开 12 个 / 16 个以上也不回收任何一个 —— 以前超过 6 个就按 LRU 卸掉一个，
 *    用户切回来等于重新加载（滚动位置、填了一半的表单、播放进度全丢）。
 *    现在只有「标签被关掉」才会真销毁。
 *
 * 为什么钉「元素是同一个」：Electron 的 <webview> 一旦被重新 appendChild 或离开文档，
 * guest 进程就重来一次（等同刷新）。所以「保活」的判据只能是元素身份不变，
 * 而不是「重新加载后又出现了内容」。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  WEBVIEW_LAYER_ID,
  WEBVIEW_MEMORY_WARN_AT,
  getWebviewPool,
  resetWebviewPool,
} from '../webviewPool';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

const noop = () => undefined;
const tick = () => new Promise((resolve) => setTimeout(resolve, 2));
const webviews = () => Array.from(document.querySelectorAll('webview'));
const slot = (id: string) => document.querySelector(`[data-lizui-webview-slot="${id}"]`) as HTMLElement | null;

afterEach(() => {
  resetWebviewPool();
  document.body.innerHTML = '';
  useEditorTabsStore.getState().resetTabs();
  vi.restoreAllMocks();
});

/** 开 N 个标签，返回每个标签的 webview 元素（顺序同 tab-1…tab-N） */
async function openTabs(count: number): Promise<Array<Element | null>> {
  const pool = getWebviewPool();
  for (let i = 1; i <= count; i += 1) {
    pool.acquire('tab-' + i, { onState: noop }, `https://${i}.example/`);
    await tick();
  }
  return Array.from({ length: count }, (_v, i) => slot('tab-' + (i + 1))?.querySelector('webview') ?? null);
}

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

    const hostA = slot('tab-a') as HTMLElement;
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

describe('d. 开多少标签都不回收（切回来不重载）', () => {
  it('连续开 12 个标签：12 个 webview 同时存活，最早那个没被销毁', async () => {
    const els = await openTabs(12);
    const pool = getWebviewPool();
    expect(els.every(Boolean)).toBe(true);
    expect(webviews()).toHaveLength(12);
    expect(pool.liveCount()).toBe(12);
    // 第一个标签的 webview 仍是创建时那个元素（没有被回收后重建）
    expect(slot('tab-1')?.querySelector('webview')).toBe(els[0]);
  });

  it('开满之后再切回第一个标签：同一个元素、地址和滚动位置都还在', async () => {
    const els = await openTabs(12);
    const pool = getWebviewPool();
    const first = els[0] as HTMLElement & Record<string, unknown>;
    let scrollTop = 0;
    first.getURL = () => 'https://1.example/chapter-88';
    first.executeJavaScript = () => Promise.resolve(scrollTop);

    pool.setVisible('tab-1', true);
    first.dispatchEvent(new Event('did-navigate'));
    scrollTop = 1234;
    pool.setVisible('tab-1', false);
    await tick();
    pool.setVisible('tab-1', true);

    expect(slot('tab-1')?.querySelector('webview')).toBe(first);
    await expect((first.executeJavaScript as () => Promise<unknown>)()).resolves.toBe(1234);
    expect(pool.liveCount()).toBe(12);
  });

  it('只有关掉标签才让存活数下降', async () => {
    await openTabs(10);
    const pool = getWebviewPool();
    expect(pool.liveCount()).toBe(10);
    pool.setVisible('tab-3', false);
    pool.setVisible('tab-4', false);
    expect(pool.liveCount()).toBe(10);
    pool.release('tab-3');
    expect(pool.liveCount()).toBe(9);
    expect(webviews()).toHaveLength(9);
  });

  it('超过软阈值只在控制台提示一次，照样不卸载任何 webview', async () => {
    const info = vi.spyOn(console, 'info').mockImplementation(() => undefined);
    await openTabs(WEBVIEW_MEMORY_WARN_AT + 1);
    const pool = getWebviewPool();
    expect(pool.liveCount()).toBe(WEBVIEW_MEMORY_WARN_AT + 1);
    expect(webviews()).toHaveLength(WEBVIEW_MEMORY_WARN_AT + 1);
    const notices = info.mock.calls.filter((c) => String(c[0]).includes('同时存活'));
    expect(notices.length).toBe(1);
    expect(String(notices[0][0])).toContain('不会自动重载');
  });
});
