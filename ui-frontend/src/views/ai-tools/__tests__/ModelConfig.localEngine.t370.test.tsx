// @vitest-environment jsdom
/**
 * T-370：本地视觉模型归位 —— 它不该以「自定义 OpenAI 兼容」的云端身份出现。
 *
 * 现场：模型配置里「自定义 OpenAI 兼容」卡片下混着 nemotron 两个云端模型和
 * qwen2.5-vl-3b-instruct（窗口显示「未识别」）。后者其实是我们自己的本地视觉引擎
 * （backend/app/services/vision_engine.py 起在 127.0.0.1:8090 的 llama-server，
 * 启动参数 -c 4096），历史数据里被手工登记成 provider=custom 才混进去的。
 *
 * 钉住九件事：
 *   a. 它归到「本地模型」分组（DOM 断言），不在「自定义 OpenAI 兼容」卡片里
 *   b. 窗口显示 4096，来源标注是引擎启动参数（读的是 /ai/engines/vision/status 的 context_window）
 *   c. 能力标签含「视觉」
 *   d. 本地分组里没有「密钥轮换」字样（本地不吃云端那套），云端组仍照常显示
 *   e. 读时归一：provider=custom + base_url 指向 127.0.0.1:8090 的脏数据也归到本地
 *   f. 真未知窗口的模型仍显示「未识别」，不填假数字
 *   g. 引擎 stopped 时模型仍在列表里，只标「未启动」；状态接口挂了也不编窗口数字
 *   h. 归一判据是纯函数，边界自己单测（端口/主机/模型标识）
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, waitFor, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

const getMock = vi.fn();
const postMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...a: any[]) => getMock(...a),
    post: (...a: any[]) => postMock(...a),
    put: (...a: any[]) => getMock(...a),
  },
  aiClient: {
    get: (...a: any[]) => getMock(...a),
    post: (...a: any[]) => postMock(...a),
  },
}));

const catalogMock = vi.fn();
vi.mock('@/api/providers', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, fetchProviderCatalog: (...args: any[]) => catalogMock(...args) };
});

vi.mock('@/stores/useDownloadStore', () => {
  const state: any = {
    downloads: {},
    downloadStates: {},
    startDownload: vi.fn(),
    pauseDownload: vi.fn(),
    resumeDownload: vi.fn(),
    cancelDownload: vi.fn(),
    syncFromBackend: vi.fn(async () => {}),
    getFileStatus: () => undefined,
  };
  return { useDownloadStore: Object.assign(() => state, { getState: () => state }) };
});

import ModelConfig, {
  LOCAL_ENGINE_PROVIDER,
  LOCAL_ENGINE_GROUP_NAME,
  isLocalEngineModel,
  loopbackPortOf,
  describeEngineState,
} from '../ModelConfig';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { catalogSnapshot } from '@/test/providerCatalogMock';

const installMatchMedia = () => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    }),
  });
};
installMatchMedia();
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {} unobserve() {} disconnect() {}
  };
}

/** 现场那条数据：手工登记成云端 custom，其实指向本机 llama-server */
const VISION_MODEL = {
  id: '1793398897609',
  provider: 'custom',
  model: 'qwen2.5-vl-3b-instruct',
  name: '本地视觉模型 Qwen2.5-VL-3B（封面分析）',
  baseUrl: 'http://127.0.0.1:8090/v1',
  maxTokens: 8192,
  temperature: 1,
  enabled: true,
  isDefault: false,
  capabilities: ['chat', 'vision'],
  apiKeys: [{ keyId: 'local-llama-server', label: '本地 llama-server', maskedKey: '****', enabled: true }],
};

/** 真正的云端成员：两个密钥，云端组该显示「密钥自动轮换」 */
const CLOUD_MODEL = {
  id: 'nemotron-nano',
  provider: 'custom',
  model: 'nemotron-3-nano:30b',
  name: 'nemotron-3-nano:30b',
  baseUrl: 'https://ollama.com/v1',
  maxTokens: 8192,
  temperature: 1,
  enabled: true,
  contextWindow: 1048576,
  apiKeys: [
    { keyId: 'k1', label: '密钥 1', maskedKey: 'sk-****1', enabled: true },
    { keyId: 'k2', label: '密钥 2', maskedKey: 'sk-****2', enabled: true },
  ],
};

/** 真未知窗口：不许为了好看填数字 */
const MYSTERY_MODEL = {
  id: 'mystery-model',
  provider: 'custom',
  model: 'totally-unknown-model-xyz',
  name: 'totally-unknown-model-xyz',
  baseUrl: 'https://example.invalid/v1',
  maxTokens: 4096,
  temperature: 1,
  enabled: true,
  apiKeys: [{ keyId: 'k3', label: '密钥 3', maskedKey: 'sk-****3', enabled: true }],
};

/** 脏数据：provider 写着 custom，但 base_url 指向本机引擎端口，模型名也不认识 —— 仍须归本地 */
const DIRTY_LOOPBACK_MODEL = {
  id: 'dirty-8090',
  provider: 'custom',
  model: 'legacy-local-vl',
  name: 'legacy-local-vl',
  baseUrl: 'http://127.0.0.1:8090/v1',
  maxTokens: 4096,
  temperature: 1,
  enabled: true,
};

const fetchMock = vi.fn();
const jsonOk = (payload: any) => Promise.resolve({ ok: true, status: 200, json: async () => payload });

const settle = async () => {
  await act(async () => {
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
  });
};

const renderPage = async () => {
  const view = render(<MemoryRouter><ModelConfig /></MemoryRouter>);
  await settle();
  return view;
};

const seedModels = (models: any[]) => {
  useSettingsStore.setState({
    theme: 'light',
    models,
    currentModelId: models[0]?.id ?? null,
    featureModelMapping: {},
    modelConnectionStatus: {},
    manuallyDisconnected: {},
    fetchModels: vi.fn(async () => {}),
    deleteModel: vi.fn(async () => {}),
    setCurrentModel: vi.fn(async () => {}),
    setModelConnectionStatus: vi.fn(),
    setFeatureModelMapping: vi.fn(),
    toggleModelEnabled: vi.fn(),
    toggleProviderEnabled: vi.fn(),
    addRunningModel: vi.fn(),
  } as never);
};

const groupOf = (provider: string): HTMLElement | null =>
  document.querySelector('[data-testid="provider-group"][data-provider="' + provider + '"]');

const groupText = (provider: string): string => groupOf(provider)?.textContent || '';

const engineStatusResponder = (state: string, contextWindow?: number) => (url: string) => {
  if (String(url).includes('/ai/engines/vision/status')) {
    return Promise.resolve({
      code: 0,
      data: { state, model: 'qwen2.5-vl-3b-instruct', context_window: contextWindow, managed: false },
    });
  }
  return Promise.resolve({ code: 0, data: [] });
};

beforeEach(() => {
  installMatchMedia();
  getMock.mockReset().mockImplementation(engineStatusResponder('stopped', 4096));
  postMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('/ai/model-config')) return jsonOk({ code: 0 });
    return jsonOk({ code: 0, data: {} });
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  seedModels([VISION_MODEL, CLOUD_MODEL, MYSTERY_MODEL]);
});

afterEach(() => {
  vi.clearAllMocks();
  cleanup();
});

describe('T-370 a/b/c/d · 本地视觉模型在列表里的样子', () => {
  it('a. 归在「本地模型」分组，不在「自定义 OpenAI 兼容」卡片下', async () => {
    await renderPage();

    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());
    const local = groupText(LOCAL_ENGINE_PROVIDER);
    expect(local).toContain(LOCAL_ENGINE_GROUP_NAME);
    expect(local).toContain('qwen2.5-vl-3b-instruct');

    // 云端那张卡片不能再有它（卡片标题仍是「自定义 OpenAI 兼容」）
    const cloud = groupText('custom');
    expect(cloud).toContain('自定义 OpenAI 兼容');
    expect(cloud).not.toContain('qwen2.5-vl-3b-instruct');
    expect(cloud).toContain('nemotron-3-nano:30b');
  });

  it('b. 窗口显示 4096，来源是引擎启动参数（不是「未识别」也不是编的）', async () => {
    await renderPage();
    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());

    const badge = groupOf(LOCAL_ENGINE_PROVIDER)!
      .querySelector('[data-testid="model-window-badge"]') as HTMLElement | null;
    expect(badge).not.toBeNull();
    const text = badge!.textContent || '';
    expect(text.includes('4,096') || text.includes('4096')).toBe(true);
    expect(badge!.getAttribute('data-source')).toBe('engine');
    expect(text).toContain('引擎启动参数');
    expect(text).not.toContain('未识别');
    // 数字来自引擎状态端点，不是前端写死的
    expect(getMock).toHaveBeenCalledWith('/ai/engines/vision/status');
  });

  it('c. 能力标签含「视觉」', async () => {
    await renderPage();
    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());

    const visionTag = groupOf(LOCAL_ENGINE_PROVIDER)!
      .querySelector('[data-testid="model-capability-vision"]');
    expect(visionTag).not.toBeNull();
    expect(visionTag!.textContent).toContain('视觉');
  });

  it('d. 本地分组不出现「密钥轮换」；云端分组照常显示', async () => {
    await renderPage();
    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());

    const local = groupText(LOCAL_ENGINE_PROVIDER);
    expect(local).toContain('本地免 Key');
    expect(local).not.toContain('密钥轮换');
    expect(local).not.toContain('密钥自动轮换');

    // 反向对照：云端组那两个密钥还在，说明这条断言不是空过
    expect(groupText('custom')).toContain('密钥自动轮换');
  });
});

describe('T-370 e/f/g · 归一 / 诚实 / 可用性独立于运行状态', () => {
  it('e. provider=custom 但 base_url 指向 127.0.0.1:8090 的脏数据也归到本地', async () => {
    seedModels([DIRTY_LOOPBACK_MODEL, CLOUD_MODEL]);
    await renderPage();
    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());

    expect(groupText(LOCAL_ENGINE_PROVIDER)).toContain('legacy-local-vl');
    expect(groupText('custom')).not.toContain('legacy-local-vl');
    // 它同样拿到引擎窗口
    const badge = groupOf(LOCAL_ENGINE_PROVIDER)!
      .querySelector('[data-testid="model-window-badge"]') as HTMLElement | null;
    expect(badge!.getAttribute('data-source')).toBe('engine');
  });

  it('f. 真未知窗口的模型仍显示「未识别」，不填数字', async () => {
    await renderPage();
    await waitFor(() => expect(groupOf('custom')).not.toBeNull());

    const unknownBadge = groupOf('custom')!
      .querySelector('[data-testid="model-window-badge"][data-source="unknown"]') as HTMLElement | null;
    expect(unknownBadge).not.toBeNull();
    const text = unknownBadge!.textContent || '';
    expect(text).toContain('未识别');
    expect(text.includes('4096')).toBe(false);
  });

  it('g. 引擎停止时模型仍在列表里，只标「未启动」', async () => {
    await renderPage();
    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());

    const stateTag = groupOf(LOCAL_ENGINE_PROVIDER)!
      .querySelector('[data-testid="vision-engine-state"]');
    expect(stateTag).not.toBeNull();
    expect(stateTag!.textContent).toBe('未启动');
    // 可用性 ≠ 运行状态：模型行照样在
    expect(groupText(LOCAL_ENGINE_PROVIDER)).toContain('qwen2.5-vl-3b-instruct');
  });

  it('g2. 状态接口挂了也不编窗口数字：仍显示模型，窗口如实退回「未识别」', async () => {
    getMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ai/engines/vision/status')) {
        return Promise.reject(new Error('network down'));
      }
      return { code: 0, data: [] };
    });
    await renderPage();
    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());

    const text = groupText(LOCAL_ENGINE_PROVIDER);
    expect(text).toContain('qwen2.5-vl-3b-instruct');
    expect(text).toContain('未识别');
    expect(text.includes('4096')).toBe(false);
  });
});

describe('T-370 h · 归一判据（纯函数）', () => {
  it('本机回环端口解析：只认 127.0.0.1 / localhost / ::1', () => {
    expect(loopbackPortOf('http://127.0.0.1:8090/v1')).toBe(8090);
    expect(loopbackPortOf('127.0.0.1:8090')).toBe(8090);
    expect(loopbackPortOf('http://localhost:8090')).toBe(8090);
    expect(loopbackPortOf('https://api.openai.com/v1')).toBeNull();
    expect(loopbackPortOf('')).toBeNull();
    expect(loopbackPortOf(undefined)).toBeNull();
  });

  it('三种形状都算本地引擎；云端模型不算', () => {
    expect(isLocalEngineModel({ provider: LOCAL_ENGINE_PROVIDER })).toBe(true);
    expect(isLocalEngineModel({ provider: 'custom', baseUrl: 'http://127.0.0.1:8090/v1' })).toBe(true);
    expect(isLocalEngineModel({ provider: 'openai', modelId: 'qwen2.5-vl-3b-instruct' })).toBe(true);
    expect(isLocalEngineModel({ provider: 'custom', baseUrl: 'https://ollama.com/v1', modelId: 'nemotron-3-nano:30b' })).toBe(false);
    expect(isLocalEngineModel({ provider: 'custom', baseUrl: 'http://127.0.0.1:11434/v1', modelId: 'qwen2.5:7b' })).toBe(false);
    expect(isLocalEngineModel(null)).toBe(false);
  });

  it('引擎状态是中性人话', () => {
    expect(describeEngineState('ready')).toBe('运行中');
    // T-426：本地端点只有三态（运行中 / 启动中 / 未启动）——暖机就是「启动中」
    expect(describeEngineState('warming')).toBe('启动中');
    expect(describeEngineState('stopped')).toBe('未启动');
    expect(describeEngineState('')).toBe('未启动');
    expect(describeEngineState(undefined)).toBe('未启动');
  });
});
