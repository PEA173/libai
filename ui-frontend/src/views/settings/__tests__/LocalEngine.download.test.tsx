// @vitest-environment jsdom
/**
 * 推荐模型「下载」必须点得动（2026-12-11 现场：点了没反应）。
 *
 * 根因是下载入口写成了 <Button href=... target="_blank">：桌面壳把 target=_blank 一律
 * deny 掉，改成「发一条 IPC 让渲染层开应用内标签」，而设置页没有任何浏览器标签承接，
 * 于是链接静默死掉 —— 用户看到的就是「点了没反应」。
 *
 * 现在下载走应用内下载器（useDownloadStore）：点下去立刻在卡片上变成进度条，
 * 完成后后端自动注册，页面还能自动刷新看到它。这里钉四件事：
 *  1. 单文件点「下载 GGUF」→ 真发起下载，key 用仓库里的真实文件名；
 *  2. 分片逐片下载，每一片各自独立的状态位（不能互相覆盖）；
 *  3. 下载中的样子：进度、体积、暂停/取消都看得见；
 *  4. 不再出现 <a target="_blank">，那正是原来那条静默路径。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';
import type { LocalEngineSnapshot, RecommendedModel } from '../../../api/localEngine';

const mockFetchSnapshot = vi.fn();
const mockPost = vi.fn(async (_url?: string, _body?: unknown) => ({ success: true, data: { status: 'downloading' } }));
const mockGet = vi.fn(async (_url?: string, _config?: unknown) => ({ success: true, data: {} }));

vi.mock('../../../api/localEngine', async () => {
  const actual = await vi.importActual<any>('../../../api/localEngine');
  return {
    ...actual,
    fetchLocalEngineSnapshot: () => mockFetchSnapshot(),
    startOllamaEngine: vi.fn(),
    unloadOllamaModel: vi.fn(),
    runEngineBenchmark: vi.fn(),
  };
});

vi.mock('../../../api/client', () => ({
  default: {
    post: (url: string, body?: unknown) => mockPost(url, body),
    get: (url: string, config?: unknown) => mockGet(url, config),
  },
}));

// eslint-disable-next-line import/first
import { LocalEngine } from '../LocalEngine';
// eslint-disable-next-line import/first
import { useDownloadStore } from '../../../stores/useDownloadStore';

(globalThis as any).ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
(globalThis as any).matchMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: vi.fn(),
  removeListener: vi.fn(),
  addEventListener: vi.fn(),
  removeEventListener: vi.fn(),
  dispatchEvent: vi.fn(),
});

const SINGLE_FILE = 'model-q4_k_m.gguf';
const SINGLE_URL =
  'https://modelscope.cn/api/v1/models/qwen/Qwen2.5-1.5B-Instruct-GGUF/repo?Revision=master&FilePath=model-q4_k_m.gguf';
const SHARD_1_FILE = 'model-00001-of-00002.gguf';
const SHARD_2_FILE = 'model-00002-of-00002.gguf';
const SHARD_1 =
  'https://modelscope.cn/api/v1/models/qwen/Qwen2.5-7B-Instruct-GGUF/repo?Revision=master&FilePath=model-00001-of-00002.gguf';
const SHARD_2 =
  'https://modelscope.cn/api/v1/models/qwen/Qwen2.5-7B-Instruct-GGUF/repo?Revision=master&FilePath=model-00002-of-00002.gguf';

const singleModel: RecommendedModel = {
  name: 'Qwen2.5-1.5B-Instruct',
  zone: 'writing',
  zoneLabel: '写作',
  tag: 'Q4_K_M',
  params: '1.5B',
  sizeGb: 1.1,
  vramEstimateGb: 1.6,
  fitsFreeVram: true,
  downloadUrl: SINGLE_URL,
  repoPath: 'qwen/Qwen2.5-1.5B-Instruct-GGUF',
  description: '中文理解优秀，打字延迟极低',
  files: [
    { filename: SINGLE_FILE, downloadUrl: SINGLE_URL, shardIndex: null, shardCount: 1 },
  ],
  isSharded: false,
  shardCount: 1,
};

const shardedModel: RecommendedModel = {
  ...singleModel,
  name: 'Qwen2.5-7B-Instruct',
  params: '7B',
  sizeGb: 4.7,
  vramEstimateGb: 5.4,
  downloadUrl: SHARD_1,
  repoPath: 'qwen/Qwen2.5-7B-Instruct-GGUF',
  files: [
    { filename: SHARD_1_FILE, downloadUrl: SHARD_1, shardIndex: 1, shardCount: 2 },
    { filename: SHARD_2_FILE, downloadUrl: SHARD_2, shardIndex: 2, shardCount: 2 },
  ],
  isSharded: true,
  shardCount: 2,
};

const makeSnapshot = (recommendations: RecommendedModel[]): LocalEngineSnapshot => ({
  generatedAt: '2026-12-11T00:00:00',
  engines: [],
  active: { activeModel: null, provider: null, engine: null },
  vram: {
    gpuName: 'RTX 4060',
    totalVramGb: 8,
    usedVramGb: 0,
    freeVramGb: 8,
    effectiveFreeVramGb: 7.4,
    level: 'high',
    text: '',
    hasGpu: true,
    modelName: '',
    inferenceMode: 'idle',
  },
  recommendations,
  downloadedModels: [],
  hasDownloadedModels: false,
  modelsScan: {
    ggufCount: 0,
    ollamaModelsDir: '',
    ollamaModelsDirInAppDir: true,
    ollamaModelsFromTags: 0,
    ollamaModelsFromFiles: 0,
    ollamaTagsOk: true,
    listAuthoritative: true,
  },
  ollamaPerf: { kvCacheType: 'q8_0', flashAttentionEnabled: false, flashAttentionSupported: false },
  warnings: [],
});

const openExternal = vi.fn(async () => true);

beforeEach(() => {
  vi.clearAllMocks();
  openExternal.mockResolvedValue(true);
  (window as unknown as Record<string, unknown>).__LIZUI_SHELL__ = {
    kind: 'electron',
    version: '1.0.63',
    openExternal,
  };
  useDownloadStore.setState({ downloads: {}, timers: {} });
});

afterEach(() => {
  Object.values(useDownloadStore.getState().timers).forEach((timer) => clearInterval(timer));
  useDownloadStore.setState({ downloads: {}, timers: {} });
  delete (window as unknown as Record<string, unknown>).__LIZUI_SHELL__;
});

/** 下载入口在「完整模型库」那一档里 —— 三块已并成一张卡，默认落在「按显存分级」 */
const renderPage = async () => {
  const view = render(<App><LocalEngine /></App>);
  const summary = await screen.findByText(/推荐里没有合适的/);
  let node: HTMLElement | null = summary;
  while (node) { if (node.tagName === 'DETAILS') (node as HTMLDetailsElement).open = true; node = node.parentElement; }
  /* 分段用 fireEvent 点：userEvent 的 pointer 序列在本页（三条长清单 + 轮询）上单次要十几秒，
     而这几个用例要证的是「点下去真的发起下载」，不是指针事件的真实时序 */
  fireEvent.click(screen.getByRole('radio', { name: '完整模型库' }));
  return view;
};

describe('推荐模型下载入口', () => {
  it('单文件：点「下载 GGUF」立刻开始下载，key 用仓库里的真实文件名', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot([singleModel]));
    await renderPage();

    const button = await screen.findByRole('button', { name: /下载 GGUF/ });
    fireEvent.click(button);

    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    expect(mockPost.mock.calls[0]?.[0]).toBe('/health/download-model');
    expect(mockPost.mock.calls[0]?.[1] as Record<string, unknown>).toEqual({
      model_name: SINGLE_FILE,
      download_url: SINGLE_URL,
    });
    // 立刻进入「下载中」：卡片上不再只是那个原封不动的按钮
    await waitFor(() =>
      expect(useDownloadStore.getState().downloads[SINGLE_FILE]?.status).toBe('downloading'),
    );
  });

  it('分片：每片独立发起，两片各有自己的状态位（不互相覆盖）', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot([shardedModel]));
    await renderPage();

    const first = await screen.findByRole('button', { name: /下载第 1 片/ });
    fireEvent.click(first);
    await waitFor(() =>
      expect(useDownloadStore.getState().downloads[SHARD_1_FILE]?.status).toBe('downloading'),
    );

    const second = screen.getByRole('button', { name: /下载第 2 片/ });
    fireEvent.click(second);
    await waitFor(() =>
      expect(useDownloadStore.getState().downloads[SHARD_2_FILE]?.status).toBe('downloading'),
    );

    expect(mockPost.mock.calls.map((call) => (call[1] as { download_url?: string } | undefined)?.download_url)).toEqual([
      SHARD_1,
      SHARD_2,
    ]);
  }, 90000); // 两条分片各带一个 1s 轮询，jsdom 上 waitFor 的单次 flush 会被拖到十几秒，语义断言不放宽

  it('下载中要看得见进度：百分比、体积、暂停与取消都在卡片上', async () => {
    useDownloadStore.setState({
      downloads: {
        [SINGLE_FILE]: {
          status: 'downloading',
          progress: 42,
          bytes: 512 * 1024 * 1024,
          total: 1024 * 1024 * 1024,
          speed: 20 * 1024 * 1024,
          lastBytes: 0,
          lastTime: Date.now(),
          download_url: SINGLE_URL,
        },
      },
      timers: {},
    });
    mockFetchSnapshot.mockResolvedValue(makeSnapshot([singleModel]));
    await renderPage();

    await screen.findByText(/42%/);
    expect(screen.getByText(/512 MB \/ 1\.00 GB/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /暂停/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /取消/ })).toBeInTheDocument();
  });

  it('「用浏览器下载」仍然可用：交给系统浏览器，参数就是那条直链', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot([singleModel]));
    await renderPage();

    const browserLink = await screen.findByRole('button', { name: /用浏览器下载/ });
    fireEvent.click(browserLink);

    await waitFor(() => expect(openExternal).toHaveBeenCalledWith(SINGLE_URL));
  });

  it('下载入口不是 <a target="_blank">：那条路在桌面壳里会被拦成「没反应」', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot([singleModel, shardedModel]));
    const { container } = await renderPage();

    await screen.findByRole('button', { name: /下载 GGUF/ });
    expect(container.querySelectorAll('a[target="_blank"]')).toHaveLength(0);
  });
});
