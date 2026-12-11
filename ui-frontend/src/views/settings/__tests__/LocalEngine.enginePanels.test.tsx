// @vitest-environment jsdom
/**
 * 两个引擎面板的折叠与排序（2026-12-11 用户要求）：
 *  - 每张卡自己能展开/收起，收起时标题栏仍看得出端口/PID/已加载模型数；
 *  - 正在运行的引擎自动排在另一套引擎上面，不用用户自己往下找。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/react';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';
import type { EngineInfo, LocalEngineSnapshot } from '../../../api/localEngine';

const mockFetchSnapshot = vi.fn();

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

const getMock = vi.fn(async (url?: string, _config?: unknown) => {
  if (String(url).includes('/health/local-model-recs')) {
    return { success: true, data: { writing_zone: [], analysis_zone: [], learning_zone: [] } };
  }
  if (String(url).includes('/ollama/local-models')) {
    return {
      success: true,
      data: { models: [], total_size_human: '0 B', models_dir: 'D:/libai/models', is_custom_dir: false },
    };
  }
  return { success: true, data: {} };
});

vi.mock('../../../api/client', () => ({
  default: {
    get: (url?: string, config?: unknown) => getMock(url, config),
    post: async () => ({ success: true }),
  },
  aiClient: {
    get: (url?: string, config?: unknown) => getMock(url, config),
    post: async () => ({ success: true }),
  },
}));

vi.mock('../../../api/health', async () => {
  const actual = await vi.importActual<any>('../../../api/health');
  return {
    ...actual,
    healthApi: {
      ...(actual.healthApi || {}),
      getHardwareDiagnostic: async () => ({
        success: true,
        data: { os: 'Windows', cpu_cores: 8, ram_gb: 16, gpu_name: 'GTX 1060', vram_gb: 6, ollama_status: 'offline', registry_version: 'test', recommendations: [] },
      }),
      getDiskSpace: async () => ({ success: true, data: { free_gb: 100, total_gb: 500, path: 'D:' } }),
    },
  };
});

// eslint-disable-next-line import/first
import { LocalEngine } from '../LocalEngine';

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

const makeEngine = (over: Partial<EngineInfo> & Pick<EngineInfo, 'name' | 'label'>): EngineInfo => ({
  running: false,
  port: 8080,
  host: '127.0.0.1',
  baseUrl: 'http://127.0.0.1:8080',
  pid: null,
  processName: '',
  uptimeSeconds: null,
  binaryPresent: true,
  binaryPath: '',
  binarySource: 'embedded',
  model: null,
  loadedModels: [],
  installedModels: [],
  portOpen: false,
  error: null,
  engineState: 'stopped',
  listenerIsEngine: null,
  probeAttempts: 1,
  runtimeState: 'STOPPED',
  gpuLayers: null,
  flashAttn: 'unknown',
  lastBenchmark: null,
  accel: null,
  ...over,
} as EngineInfo);

const llama = makeEngine({ name: 'llama_server', label: 'llama-server', port: 18080 });
const ollama = makeEngine({
  name: 'ollama',
  label: 'Ollama',
  port: 11434,
  baseUrl: 'http://127.0.0.1:11434',
  pid: 6772,
  running: true,
  engineState: 'ready',
  portOpen: true,
  uptimeSeconds: 286,
  runtimeState: 'RUNNING',
});

const snapshot: LocalEngineSnapshot = {
  generatedAt: '2026-12-11T00:00:00',
  engines: [llama, ollama], // 后端给的原始顺序：没在跑的在前
  active: { activeModel: null, provider: null, engine: 'ollama' },
  vram: {
    gpuName: 'GTX 1060', totalVramGb: 6, usedVramGb: 0, freeVramGb: 6,
    effectiveFreeVramGb: 5.2, level: 'medium', text: '', hasGpu: true,
    modelName: '', inferenceMode: 'idle',
  },
  recommendations: [],
  downloadedModels: [{ filename: '已有一个模型.gguf', sizeGb: 1.2, source: 'gguf_file' }],
  hasDownloadedModels: true,
  modelsScan: {
    ggufCount: 1, ollamaModelsDir: 'D:/models', ollamaModelsDirInAppDir: true,
    ollamaModelsFromTags: 0, ollamaModelsFromFiles: 1, ollamaTagsOk: false, listAuthoritative: true,
  },
  ollamaPerf: { kvCacheType: 'q8_0', flashAttentionEnabled: false, flashAttentionSupported: false },
  warnings: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  mockFetchSnapshot.mockResolvedValue(snapshot);
});

describe('本地推理引擎：两张引擎卡', () => {
  it('正在运行的 Ollama 排在未运行的 llama-server 上方', async () => {
    const { container } = render(<App><LocalEngine /></App>);
    await waitFor(() => expect(container.textContent || '').toContain('运行中'));

    // 页头副标题里也提到 llama-server，所以按「卡片标题」判定顺序，别用整页文本
    const titles = Array.from(container.querySelectorAll('.ant-card-head-title')).map((el) => el.textContent || '');
    const ollamaAt = titles.findIndex((t) => t.includes('Ollama'));
    const llamaAt = titles.findIndex((t) => t.includes('llama-server'));
    expect(ollamaAt).toBeGreaterThanOrEqual(0);
    expect(llamaAt).toBeGreaterThanOrEqual(0);
    expect(ollamaAt).toBeLessThan(llamaAt);
    const text = container.textContent || '';
    // 排序只挪卡片，不丢状态标签与已运行时长
    expect(text).toContain('运行中');
    expect(text).toContain('已运行');
    expect(text).toContain('当前使用中');
  });

  it('每张卡各自可收起/展开，收起时标题栏仍给摘要', async () => {
    const { container } = render(<App><LocalEngine /></App>);
    await waitFor(() => expect(container.textContent || '').toContain('诊断信息'));

    // 只认带 aria-controls 的引擎折叠按钮，页面里还有别的「收起」文案
    const engineToggles = () =>
      Array.from(container.querySelectorAll<HTMLButtonElement>('button[aria-controls^="engine-body-"]'));
    expect(engineToggles()).toHaveLength(2);
    expect(engineToggles()[0]).toHaveAttribute('aria-expanded', 'true');

    // 收起第一张（运行中那张）
    fireEvent.click(engineToggles()[0]);
    await waitFor(() => expect(engineToggles()[0]).toHaveAttribute('aria-expanded', 'false'));
    const body = document.getElementById('engine-body-ollama');
    expect(body).not.toBeVisible();
    expect(container.textContent).toContain('端口 11434 · PID 6772 · 0 个已加载模型');
    expect(document.getElementById('engine-body-llama_server')).toBeVisible();

    // 再展开回来
    fireEvent.click(engineToggles()[0]);
    await waitFor(() => expect(document.getElementById('engine-body-ollama')).toBeVisible());
    expect(engineToggles().every((b) => b.getAttribute('aria-expanded') === 'true')).toBe(true);
  });

  it('收起不改变排序：运行中那张仍在上方', async () => {
    const { container } = render(<App><LocalEngine /></App>);
    await waitFor(() => expect(container.textContent || '').toContain('诊断信息'));

    const toggles = Array.from(container.querySelectorAll<HTMLButtonElement>('button[aria-controls^="engine-body-"]'));
    fireEvent.click(toggles[0]);
    await waitFor(() => expect(toggles[0]).toHaveAttribute('aria-expanded', 'false'));
    const titles = Array.from(container.querySelectorAll('.ant-card-head-title')).map((el) => el.textContent || '');
    expect(titles.findIndex((t) => t.includes('Ollama'))).toBeLessThan(titles.findIndex((t) => t.includes('llama-server')));
  });
});
