// @vitest-environment jsdom
/**
 * 「打开即显示」的两条钉子（2026-10-05 用户：「启动浏览器的速度极慢，必须做到打开即显示」）。
 *
 * 真实画面要等后端第一帧，实测 400~500ms；而新标签页是**确定的静态页**，
 * 前端完全可以先本地画一份。这里钉两件事：
 *  1. 本地新标签页自己就是能用的（搜索框回车 → onSearch；点磁贴 → onOpen），
 *     不是「看着能点却没反应」的装饰；
 *  2. 它**常驻**：首帧到达不撤，只有真的导航到别的网址才撤（2026-10-14 改）。
 *     常用网站现在可在侧栏编辑，用户看到的新标签页必须是这份可编辑的；
 *     后端 NEW_TAB_HTML 里那份磁贴是写死的常量，让它露面就等于「改完侧栏再开新标签，
 *     刚删掉的网站又回来了」。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

const { createMock } = vi.hoisted(() => ({ createMock: vi.fn() }));

vi.mock('@/api/webBrowser', () => ({
  webBrowserApi: {
    create: (...a: unknown[]) => createMock(...a),
    navigate: vi.fn(() => Promise.resolve({ data: {} })),
    back: vi.fn(() => Promise.resolve({ data: {} })),
    forward: vi.fn(() => Promise.resolve({ data: {} })),
    reload: vi.fn(() => Promise.resolve({ data: {} })),
    close: vi.fn(() => Promise.resolve({ data: {} })),
    probe: vi.fn(() => Promise.resolve({ data: { is_url: false } })),
  },
  browserStreamUrl: (id: string) => `ws://test/${id}`,
  browserErrorText: (e: unknown) => String(e),
  toBrowserPageState: (d: unknown) => d,
  addressTargetFor: (_p: unknown, raw: string) => raw,
  // 帧走二进制通道：BrowserEngine 用它切分「8 字节头 + JPEG」，mock 少这个导出会
  // 在 onmessage 里直接抛（帧永远画不出来）。
  FRAME_HEADER_BYTES: 8,
}));

import NewTabInstant from '@/components/browser/NewTabInstant';
import BrowserEngine from '@/components/browser/BrowserEngine';
import { BROWSER_TIP_HOME } from '@/design-system/copy/plainCopy';
import { webBrowserApi } from '@/api/webBrowser';

/** 读 canvas 上留的诊断标记（frame=真实帧像素，vp=后端 CSS 视口） */
function canvasDataset(field: 'frame' | 'vp' = 'frame'): string {
  const c = document.querySelector('canvas');
  return ((c as HTMLCanvasElement | null)?.dataset as Record<string, string> | undefined)?.[field] ?? '';
}

/** 最小 WebSocket 替身：只记实例与消息，不真连 */
class FakeWS {
  static all: FakeWS[] = [];
  binaryType = 'blob';
  onmessage: ((ev: { data: string | ArrayBuffer }) => void) | null = null;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;
  readyState = 1;
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeWS.all.push(this);
  }
  send() {}
  close() {
    this.readyState = 3;
  }
}

/** 造一条二进制帧消息：8 字节头（大端 uint32 宽、高）+ 假 JPEG 字节 */
function makeFrame(w: number, h: number): ArrayBuffer {
  const buf = new ArrayBuffer(8 + 4);
  const dv = new DataView(buf);
  dv.setUint32(0, w);
  dv.setUint32(4, h);
  return buf;
}

beforeEach(() => {
  createMock.mockReset();
  // 常用网站现在读 localStorage：不清理的话上一个用例改过的列表会串到下一个用例
  localStorage.clear();
  // 新标签页的 navigate 返回值每个用例各不相同，必须回到「仍在新标签页」的默认形状
  vi.mocked(webBrowserApi.navigate).mockResolvedValue({ data: {} } as never);
  FakeWS.all = [];
  (globalThis as any).WebSocket = FakeWS;
  // 帧解码走 createImageBitmap（工作线程解码），jsdom 没有它
  (globalThis as any).createImageBitmap = vi.fn(() =>
    Promise.resolve({ width: 2880, height: 1800, close: () => {} }),
  );
  if (!window.matchMedia) {
    (window as any).matchMedia = () => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    });
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('本地新标签页（NewTabInstant）', () => {
  it('搜索框回车把关键词（去空白）交给 onSearch；空输入不触发', () => {
    const onSearch = vi.fn();
    render(<NewTabInstant onSearch={onSearch} onOpen={() => {}} />);
    const input = screen.getByPlaceholderText('搜索或输入网址');

    fireEvent.change(input, { target: { value: '  天气  ' } });
    fireEvent.submit(input.closest('form')!);
    expect(onSearch).toHaveBeenCalledWith('天气');

    fireEvent.change(input, { target: { value: '   ' } });
    fireEvent.submit(input.closest('form')!);
    expect(onSearch, '空白也当搜索发出去就是打扰').toHaveBeenCalledTimes(1);
  });

  it('八个磁贴点击交给 onOpen（逐个核对 URL，防止两份新标签页各说各话）', () => {
    const onOpen = vi.fn();
    render(<NewTabInstant onSearch={() => {}} onOpen={onOpen} />);

    fireEvent.click(screen.getByTitle('百度'));
    expect(onOpen).toHaveBeenLastCalledWith('https://www.baidu.com');
    fireEvent.click(screen.getByTitle('哔哩哔哩'));
    expect(onOpen).toHaveBeenLastCalledWith('https://www.bilibili.com');
    fireEvent.click(screen.getByTitle('GitHub'));
    expect(onOpen).toHaveBeenLastCalledWith('https://github.com');

    // 磁贴一共 8 个：漏一个就是「常用网站」少一格
    expect(screen.getAllByRole('link')).toHaveLength(8);
  });
});

describe('BrowserEngine：首帧前先本地画新标签页', () => {
  it('后端还没给第一帧 → 显示本地新标签页，而不是「正在启动浏览器…」', () => {
    // 永不 resolve：模拟「建页 + 建流 + 首帧」还没回来
    createMock.mockImplementation(() => new Promise(() => {}));
    render(<BrowserEngine sessionId="s1" />);

    expect(screen.getByPlaceholderText('搜索或输入网址')).toBeInTheDocument();
    expect(screen.queryByText('正在启动浏览器…')).toBeNull();
  });

  it('首帧到达 → 本地新标签页**不**撤（常用网站可编辑，必须由它接管）', async () => {
    createMock.mockResolvedValue({ data: {} });
    render(<BrowserEngine sessionId="s2" />);

    await waitFor(() => expect(FakeWS.all).toHaveLength(1));
    act(() => {
      FakeWS.all[0].onmessage?.({ data: makeFrame(800, 600) });
    });
    // 等一帧真的画上去（否则可能只是还没轮到）：vp 记的是后端 CSS 视口
    await waitFor(() => expect(canvasDataset('vp')).toBe('800x600'));

    // 关键钉子：首帧落地后本地新标签页仍在。退回「首帧即卸载」会让用户
    // 看到后端写死的磁贴，把自己刚删掉的网站又显示出来。
    expect(screen.getByPlaceholderText('搜索或输入网址')).toBeInTheDocument();
  });

  it('真的导航到网址后 → 本地新标签页才撤掉', async () => {
    createMock.mockResolvedValue({ data: {} });
    // navigate 是模块级 vi.fn，单独把返回值改成「已离开新标签页」的形状
    vi.mocked(webBrowserApi.navigate).mockResolvedValue({
      data: { url: 'https://www.baidu.com/' },
    } as never);
    render(<BrowserEngine sessionId="s3" />);

    await waitFor(() => expect(FakeWS.all).toHaveLength(1));
    // 点磁贴 → navigate → state.url 不再是空白页 → 本地新标签页交棒给 canvas
    fireEvent.click(screen.getByTitle('百度'));

    await waitFor(() =>
      expect(screen.queryByPlaceholderText('搜索或输入网址')).toBeNull(),
    );
  });

  it('带初始网址的标签点「主页」→ 本地新标签页必须接管', async () => {
    createMock.mockResolvedValue({ data: { url: 'https://example.com/' } });
    vi.mocked(webBrowserApi.navigate).mockResolvedValue({
      data: { url: 'about:blank' },
    } as never);
    render(<BrowserEngine sessionId="s4" initialUrl="https://example.com" />);

    await waitFor(() => expect(FakeWS.all).toHaveLength(1));
    // 还在目标页上时不能出现新标签页——给一个那是错误预期
    expect(screen.queryByPlaceholderText('搜索或输入网址')).toBeNull();

    // 点主页回到 about:blank：此刻无论带没带 initialUrl 都得由本地新标签页接管，
    // 否则会露出后端 NEW_TAB_HTML 里那份写死的磁贴（用户刚删掉的网站又回来了）
    fireEvent.click(screen.getByLabelText(BROWSER_TIP_HOME));

    await waitFor(() =>
      expect(screen.getByPlaceholderText('搜索或输入网址')).toBeInTheDocument(),
    );
  });
});
