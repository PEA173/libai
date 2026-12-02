// @vitest-environment jsdom
/**
 * T-401：模型配置页消费后端已就绪的 providers 账本（C-8 剩余）。
 *
 * 用户口径：
 *   每个提供商一张卡：`提供商名 · 协议 · N 个模型 · M 份密钥`（例：nvidia · openai · 4 个模型 · 1 份密钥），
 *   卡里只放它自己的模型行（行内编辑 T-386 不动），右侧「编辑 / 删除」，密钥在 provider 层改。
 *   **数字一律读后端** data.providers 的 modelCount / keyCount，前端不自己数密钥。
 *
 * 钉住（任务书 a–g）：
 *   a. 3 个 provider（模型数 4/2/1、密钥数 1/2/0）⇒ 3 张卡，数字与桩一致
 *   b. 卡片内模型行只显示属于该 provider 的（不串组）
 *   c. 协议标签正确（openai / gemini / anthropic / ollama 参数化）
 *   d. 点「密钥（N）」开密钥列表，N 与后端一致
 *   e. 删除 provider 二次确认；下面有模型时提示明确（连带删几个模型）
 *   f. 空态：providers 为空 ⇒ 显示「连接提供商开始」
 *   g. 数字口径：密钥数只读后端（本地 apiKeys 更少也不影响显示）
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, waitFor, cleanup, act, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

const getMock = vi.fn();
const postMock = vi.fn();
const putMock = vi.fn();
const deleteMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...a: any[]) => getMock(...a),
    post: (...a: any[]) => postMock(...a),
    put: (...a: any[]) => putMock(...a),
    delete: (...a: any[]) => deleteMock(...a),
  },
  aiClient: {
    get: (...a: any[]) => getMock(...a),
    post: (...a: any[]) => postMock(...a),
    put: (...a: any[]) => putMock(...a),
    delete: (...a: any[]) => deleteMock(...a),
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

import ModelConfig from '../ModelConfig';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { catalogSnapshot } from '@/test/providerCatalogMock';
import { readProviderLedger, providerSummaryText } from '../providerLedger';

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

const model = (id: string, provider: string, name: string, keyId = 'k1') => ({
  id,
  provider,
  model: id,
  name,
  baseUrl: `https://api.${provider}.example/v1`,
  maxTokens: 8192,
  temperature: 1,
  enabled: true,
  isDefault: false,
  capabilities: ['chat'],
  apiKeys: [{ keyId, label: '主力', maskedKey: 'sk-a****z9Qx', enabled: true }],
});

/** 三家的模型行：nvidia 4 个 / agnes 2 个 / ollama-cloud 1 个 */
const MODELS = [
  model('nv-1', 'nvidia', 'nemotron-1'),
  model('nv-2', 'nvidia', 'nemotron-2'),
  model('nv-3', 'nvidia', 'nemotron-3'),
  model('nv-4', 'nvidia', 'nemotron-4'),
  model('ag-1', 'agnes', 'agnes-chat-1'),
  model('ag-2', 'agnes', 'agnes-chat-2'),
  model('oc-1', 'ollama-cloud', 'nemotron-3-nano'),
];

const provider = (over: Record<string, any>) => ({
  id: 'nvidia',
  name: 'NVIDIA NIM',
  baseUrl: 'https://api.nvidia.example/v1',
  protocol: 'openai',
  enabled: true,
  modelCount: 0,
  keyCount: 0,
  apiKeys: [],
  models: [],
  ...over,
});

/** 后端账本桩：模型数 4/2/1、密钥数 1/2/0（与任务书 a 一致） */
const LEDGER_ROWS = [
  provider({
    id: 'nvidia', name: 'NVIDIA NIM', protocol: 'openai', modelCount: 4, keyCount: 1,
    models: [{ id: 'nv-1' }, { id: 'nv-2' }, { id: 'nv-3' }, { id: 'nv-4' }],
  }),
  provider({
    id: 'agnes', name: 'Agnes AI', baseUrl: 'https://api.agnes.example/v1', protocol: 'openai',
    modelCount: 2, keyCount: 2,
    models: [{ id: 'ag-1' }, { id: 'ag-2' }],
  }),
  provider({
    id: 'ollama-cloud', name: 'Ollama Cloud', baseUrl: 'https://ollama.com/v1', protocol: 'openai',
    modelCount: 1, keyCount: 0,
    models: [{ id: 'oc-1' }],
  }),
];

const fetchMock = vi.fn();
const jsonOk = (payload: any) => Promise.resolve({ ok: true, status: 200, json: async () => payload });

const settle = async () => {
  await act(async () => { await new Promise<void>((resolve) => setTimeout(resolve, 0)); });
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
    addModel: vi.fn(async () => {}),
  } as never);
};

/** 后端 GET /api/ai/model-config：data.providers 就是账本 */
const apiResponder = (providers: any[]) => (url: string) => {
  if (String(url).includes('/ai/model-config') && !String(url).includes('key-pools')) {
    return Promise.resolve({ code: 0, data: { models: [], providers } });
  }
  if (String(url).includes('/ai/engines/vision/status')) {
    return Promise.resolve({ code: 0, data: { state: 'stopped', model: '', managed: false } });
  }
  return Promise.resolve({ code: 0, data: [] });
};

const renderPage = async () => {
  const view = render(<MemoryRouter><ModelConfig /></MemoryRouter>);
  await settle();
  return view;
};

const cards = () => Array.from(document.querySelectorAll('[data-testid="provider-group"]')) as HTMLElement[];
const cardOf = (providerId: string): HTMLElement | null =>
  document.querySelector('[data-testid="provider-group"][data-provider="' + providerId + '"]') as HTMLElement | null;
const summaryOf = (providerId: string): HTMLElement | null =>
  document.querySelector('[data-testid="provider-summary"][data-provider="' + providerId + '"]') as HTMLElement | null;

beforeEach(() => {
  installMatchMedia();
  getMock.mockReset().mockImplementation(apiResponder(LEDGER_ROWS));
  postMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  putMock.mockReset().mockImplementation(async () => ({ code: 0, data: { providers: [] } }));
  deleteMock.mockReset().mockImplementation(async () => ({ code: 0, data: { message: 'ok' } }));
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('/ai/model-config')) return jsonOk({ code: 0 });
    return jsonOk({ code: 0, data: {} });
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  seedModels(MODELS);
});

afterEach(() => {
  vi.clearAllMocks();
  cleanup();
});

describe('T-401 a/b · 按后端 providers 分组，卡内模型不串组', () => {
  it('a. 三个 provider（4/2/1 个模型、1/2/0 份密钥）⇒ 三张卡，数字与桩一致', async () => {
    await renderPage();
    await waitFor(() => expect(cards().length).toBe(3));

    expect(cards().map(c => c.getAttribute('data-provider')).sort())
      .toEqual(['agnes', 'nvidia', 'ollama-cloud']);

    const nvidia = summaryOf('nvidia')!;
    expect(nvidia.getAttribute('data-model-count')).toBe('4');
    expect(nvidia.getAttribute('data-key-count')).toBe('1');
    expect(nvidia.textContent).toBe('openai · 4 个模型 · 1 份密钥');

    const agnes = summaryOf('agnes')!;
    expect(agnes.getAttribute('data-model-count')).toBe('2');
    expect(agnes.getAttribute('data-key-count')).toBe('2');
    expect(agnes.textContent).toBe('openai · 2 个模型 · 2 份密钥');

    const cloud = summaryOf('ollama-cloud')!;
    expect(cloud.getAttribute('data-model-count')).toBe('1');
    expect(cloud.getAttribute('data-key-count')).toBe('0');
    expect(cloud.textContent).toBe('openai · 1 个模型 · 0 份密钥');
  });

  it('b. nvidia 卡里只有 nvidia 的模型行（agnes / ollama-cloud 的不许出现）', async () => {
    await renderPage();
    await waitFor(() => expect(cardOf('nvidia')).not.toBeNull());

    const nvidia = cardOf('nvidia')!.textContent || '';
    expect(nvidia).toContain('nemotron-1');
    expect(nvidia).toContain('nemotron-4');
    expect(nvidia).not.toContain('agnes-chat-1');
    expect(nvidia).not.toContain('nemotron-3-nano');

    const agnes = cardOf('agnes')!.textContent || '';
    expect(agnes).toContain('agnes-chat-1');
    expect(agnes).toContain('agnes-chat-2');
    expect(agnes).not.toContain('nemotron-1');
  });
});

describe('T-401 c · 协议标签来自后端 protocol 字段', () => {
  it.each([
    ['openai', 'openai'],
    ['gemini', 'gemini'],
    ['anthropic', 'anthropic'],
    ['ollama', 'ollama'],
  ])('c. protocol=%s 的卡片把协议显示成 %s', async (protocol) => {
    getMock.mockImplementation(apiResponder([
      provider({
        id: 'p-' + protocol, name: 'P ' + protocol, protocol,
        baseUrl: 'https://api.' + protocol + '.example/v1',
        modelCount: 1, keyCount: 3, models: [{ id: 'nv-1' }],
      }),
    ]));
    seedModels([]);
    await renderPage();

    await waitFor(() => expect(summaryOf('p-' + protocol)).not.toBeNull());
    const summary = summaryOf('p-' + protocol)!;
    expect(summary.getAttribute('data-protocol')).toBe(protocol);
    expect(summary.textContent).toBe(protocol + ' · 1 个模型 · 3 份密钥');
  });
});

describe('T-401 d/g · 密钥数只读后端', () => {
  it('d. 点「密钥（N）」开密钥列表，N 与后端 keyCount 一致', async () => {
    await renderPage();
    await waitFor(() => expect(cardOf('agnes')).not.toBeNull());

    const btn = cardOf('agnes')!.querySelector('[data-testid="provider-keys"]') as HTMLElement;
    expect(btn).not.toBeNull();
    expect(btn.textContent).toContain('密钥（2）');
    expect(btn.getAttribute('data-key-count')).toBe('2');

    fireEvent.click(btn);
    await waitFor(() => expect(document.querySelector('[data-testid="mm-key-list"]')).not.toBeNull());
  });

  it('g. 后端说 5 份密钥，模型行上只有 1 条 apiKey —— 显示后端那个 5', async () => {
    getMock.mockImplementation(apiResponder([
      provider({ id: 'nvidia', name: 'NVIDIA NIM', protocol: 'openai', modelCount: 1, keyCount: 5, models: [{ id: 'nv-1' }] }),
    ]));
    await renderPage();

    await waitFor(() => expect(summaryOf('nvidia')).not.toBeNull());
    expect(summaryOf('nvidia')!.getAttribute('data-key-count')).toBe('5');
    expect(summaryOf('nvidia')!.textContent).toBe('openai · 1 个模型 · 5 份密钥');
    const keysBtn = cardOf('nvidia')!.querySelector('[data-testid="provider-keys"]') as HTMLElement;
    expect(keysBtn.textContent).toContain('密钥（5）');
  });

  it('g2. 读账本的纯函数：没有 providers 段 ⇒ null（退回本地聚合），空数组 ⇒ 空态', () => {
    expect(readProviderLedger({ code: 0, data: { models: [] } })).toBeNull();
    expect(readProviderLedger({ code: 0, data: [] })).toBeNull();
    expect(readProviderLedger(undefined)).toBeNull();
    expect(readProviderLedger({ code: 0, data: { providers: [] } })).toEqual([]);
    // 摘要文案只照抄传进来的数字
    expect(providerSummaryText({ protocol: 'openai', modelCount: 4, keyCount: 1, isLocalFamily: false }))
      .toBe('openai · 4 个模型 · 1 份密钥');
  });
});

describe('T-401 e · 删除要二次确认，下面还有模型时说清楚', () => {
  it('e. 点删除 ⇒ 先出确认，文案点明会连带删掉 2 个模型', async () => {
    await renderPage();
    await waitFor(() => expect(cardOf('agnes')).not.toBeNull());

    const del = cardOf('agnes')!.querySelector('[data-testid="provider-delete"]') as HTMLElement;
    expect(del).not.toBeNull();
    fireEvent.click(del);
    await settle();

    const confirmText = document.body.textContent || '';
    expect(confirmText).toContain('删除这个提供商？');
    expect(confirmText).toContain('这家提供商下面还有 2 个模型');
    expect(confirmText).toContain('密钥也一并清空');
    // 还没确认：一条删除请求都不该发出去
    expect(deleteMock).not.toHaveBeenCalled();
  });

  it('e2. 确认后：逐条删模型 + 提供商层清空密钥并停用', async () => {
    await renderPage();
    await waitFor(() => expect(cardOf('agnes')).not.toBeNull());

    fireEvent.click(cardOf('agnes')!.querySelector('[data-testid="provider-delete"]') as HTMLElement);
    await settle();
    const ok = document.querySelector('[data-testid="provider-delete-ok"]') as HTMLElement;
    expect(ok).not.toBeNull();
    await act(async () => { fireEvent.click(ok); });
    await settle();

    const deleted = deleteMock.mock.calls.map(c => String(c[0]));
    expect(deleted).toContain('/ai/config/models/ag-1');
    expect(deleted).toContain('/ai/config/models/ag-2');
    expect(deleted).not.toContain('/ai/config/models/nv-1');

    const putCall = putMock.mock.calls.find(c => String(c[0]).includes('/ai/model-config/providers'));
    expect(putCall).toBeTruthy();
    expect((putCall as any[])[1]).toEqual({ providers: [{ id: 'agnes', enabled: false, apiKeys: [] }] });
  });
});

describe('T-401 f · 空态', () => {
  it('f. providers 为空 ⇒ 显示「连接提供商开始」并给可点的下一步', async () => {
    getMock.mockImplementation(apiResponder([]));
    seedModels([]);
    await renderPage();
    await settle();

    expect(cards().length).toBe(0);
    const empty = document.querySelector('[data-testid="provider-empty-title"]');
    expect(empty).not.toBeNull();
    expect(empty!.textContent).toBe('连接提供商开始');
    expect(document.body.textContent).toContain('连接提供商');
  });
});
