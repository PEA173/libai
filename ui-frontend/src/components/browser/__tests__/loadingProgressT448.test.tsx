// @vitest-environment jsdom
/**
 * 顶部加载进度 + 地址栏搜索的真实走向（T-448）。
 *
 * 用户原话「跳转页面时加载条从一半开始」：原来那条内层的宽度写死 45%，而且
 * `animation: browser-progress` 引用的 @keyframes 全工程不存在 —— 它一出现就是一半。
 *
 * 这里钉三件事：
 *   1. 进度模型从 0 起、单调爬升、不越过 90%；
 *   2. 每次导航（navSeq 变）进度**重新从 0 开始** —— 连续三次导航断言序列；
 *   3. 地址栏输入「番茄小说」时真正打开的是当前引擎的模板地址（中文已编码），
 *      而「example.com」这类网址直接打开、不被搜索吞掉。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

const { navigateMock, probeMock, createMock } = vi.hoisted(() => ({
  navigateMock: vi.fn(),
  probeMock: vi.fn(),
  createMock: vi.fn(),
}));

vi.mock('@/api/webBrowser', () => ({
  webBrowserApi: {
    create: (...a: unknown[]) => createMock(...a),
    navigate: (...a: unknown[]) => navigateMock(...a),
    probe: (...a: unknown[]) => probeMock(...a),
    back: vi.fn(() => Promise.resolve({ data: {} })),
    forward: vi.fn(() => Promise.resolve({ data: {} })),
    reload: vi.fn(() => Promise.resolve({ data: {} })),
    close: vi.fn(() => Promise.resolve({ data: {} })),
    stop: vi.fn(() => Promise.resolve({ data: {} })),
  },
  browserStreamUrl: (id: string) => `ws://test/${id}`,
  browserErrorText: (e: unknown) => String(e),
  toBrowserPageState: (d: unknown) => d,
  FRAME_HEADER_BYTES: 8,
}));

import BrowserEngine from '@/components/browser/BrowserEngine';
import {
  PROGRESS_CEILING,
  PROGRESS_TICK_MS,
  creepProgress,
  progressPercent,
  useLoadingProgress,
} from '@/components/browser/loadingProgress';
import {
  LS_SEARCH_ENGINE_DEFAULT,
  LS_SEARCH_ENGINES,
  SEARCH_ENGINE_PRESETS,
} from '@/components/browser/searchEngines';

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

const FANQIE = SEARCH_ENGINE_PRESETS[0].engine;

function useFanqieDefaultEngine() {
  localStorage.setItem(LS_SEARCH_ENGINES, JSON.stringify([FANQIE]));
  localStorage.setItem(LS_SEARCH_ENGINE_DEFAULT, FANQIE.id);
}

beforeEach(() => {
  localStorage.clear();
  navigateMock.mockReset();
  probeMock.mockReset();
  createMock.mockReset();
  createMock.mockResolvedValue({ data: {} });
  probeMock.mockResolvedValue({ data: { is_url: false } });
  FakeWS.all = [];
  (globalThis as any).WebSocket = FakeWS;
  (globalThis as any).createImageBitmap = vi.fn(() =>
    Promise.resolve({ width: 800, height: 600, close: () => {} }),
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
  vi.useRealTimers();
});

function Probe({ seq, active }: { seq: number; active: boolean }) {
  const value = useLoadingProgress(seq, active);
  return <div data-testid="probe" data-value={String(progressPercent(value))} />;
}

function readProbe(): string {
  return screen.getByTestId('probe').getAttribute('data-value') as string;
}

describe('进度模型：从 0 起，不撒谎', () => {
  it('从 0 单调爬升，封顶 90%，百分比是整数', () => {
    expect(progressPercent(0)).toBe(0);
    let v = 0;
    const seen = [0];
    for (let i = 0; i < 40; i += 1) {
      const next = creepProgress(v);
      expect(next).toBeGreaterThanOrEqual(v);
      expect(next).toBeLessThanOrEqual(PROGRESS_CEILING);
      v = next;
      seen.push(v);
    }
    // 渐近逼近天花板，40 拍后已经在 89% 以上但永远不会越过 90%
    expect(v).toBeGreaterThan(0.89);
    expect(v).toBeLessThanOrEqual(PROGRESS_CEILING);
    expect(progressPercent(0.9)).toBe(90);
  });

  it('三次导航都从 0 开始（断言序列）', () => {
    vi.useFakeTimers();
    const { rerender } = render(<Probe seq={1} active={false} />);
    rerender(<Probe seq={1} active={true} />);

    const starts: string[] = [];
    const peaks: string[] = [];
    for (const seq of [1, 2, 3]) {
      if (seq > 1) rerender(<Probe seq={seq} active={true} />);
      starts.push(readProbe());
      act(() => {
        vi.advanceTimersByTime(PROGRESS_TICK_MS * 3);
      });
      peaks.push(readProbe());
    }
    expect(starts).toEqual(['0', '0', '0']);
    // 每次都在爬（不是停在 0，也不是一上来就 45%）
    for (const peak of peaks) expect(Number(peak)).toBeGreaterThan(0);
  });
});

describe('BrowserEngine：加载条每次导航都归零', () => {
  it('连续三次导航 → 进度序列全是 0，navSeq 递增', () => {
    useFanqieDefaultEngine();
    // navigate 永不 resolve：加载状态保持，进度条可观察
    navigateMock.mockImplementation(() => new Promise(() => {}));
    render(<BrowserEngine sessionId="s-progress" />);

    const input = screen.getByTestId('browser-address');
    const seqs: string[] = [];
    const progress: string[] = [];
    for (let round = 0; round < 3; round += 1) {
      fireEvent.change(input, { target: { value: '番茄小说' } });
      fireEvent.click(screen.getByTestId('browser-btn-go'));
      const bar = screen.getByTestId('browser-progress-bar');
      seqs.push(bar.getAttribute('data-nav-seq') as string);
      progress.push(bar.getAttribute('data-progress') as string);
    }
    expect(seqs).toEqual(['1', '2', '3']);
    expect(progress).toEqual(['0', '0', '0']);
    expect(navigateMock).toHaveBeenCalledTimes(3);
  });
});

describe('地址栏：网址直接开，其余用当前引擎搜（4 例参数化）', () => {
  it.each([
    ['番茄小说', 'https://fanqienovel.com/search/%E7%95%AA%E8%8C%84%E5%B0%8F%E8%AF%B4'],
    [
      '死亡游戏:开局欺诈师',
      'https://fanqienovel.com/search/%E6%AD%BB%E4%BA%A1%E6%B8%B8%E6%88%8F%3A%E5%BC%80%E5%B1%80%E6%AC%BA%E8%AF%88%E5%B8%88',
    ],
    ['example.com', 'https://example.com'],
    ['https://a.b/c', 'https://a.b/c'],
  ])('输入「%s」→ 打开 %s', async (input, expected) => {
    useFanqieDefaultEngine();
    navigateMock.mockResolvedValue({ data: {} });
    render(<BrowserEngine sessionId={`s-${input}`} />);

    const box = screen.getByTestId('browser-address');
    fireEvent.change(box, { target: { value: input } });
    await act(async () => {
      fireEvent.click(screen.getByTestId('browser-btn-go'));
    });

    expect(navigateMock).toHaveBeenCalled();
    expect(navigateMock.mock.calls[0][1]).toBe(expected);
  });
});
