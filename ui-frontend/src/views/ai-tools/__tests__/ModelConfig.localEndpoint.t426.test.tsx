// @vitest-environment jsdom
/**
 * T-426：本地模型被当成云端、要求 API 密钥 —— 界面口径。
 *
 * 现场（用户截图）：模型切换行写着
 *
 *     本地视觉模型 Qwen2.5-VL-3B（封面分析） [视觉]      ● 连接失败
 *     custom · qwen2.5-vl-3b-instruct · ⚠ 未配密钥
 *
 * 可它是本机 llama-server（127.0.0.1:8090），本来就不要密钥；引擎只是没启动。
 *
 * 钉住四件事：
 *   a. isLocalEndpoint 判据：回环 / 私网 ⇒ 真，公网 ⇒ 假（8 例参数化）
 *   b. 本地模型行：不出现「未配密钥」「连接失败」，出现「本地免 Key」
 *   c. 本地模型状态 = 引擎是否在跑：stopped ⇒ 未启动 + 启动提示；ready ⇒ 运行中
 *   d. 云端模型行不受影响：仍然显示密钥状态与连接探测结果
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, act } from '@testing-library/react';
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

import ModelConfig, { LOCAL_ENGINE_PROVIDER, describeEngineState } from '../ModelConfig';
import { isLocalEndpoint, localProviderDisplayName, localEngineStateLabel, localEngineHint } from '../localEndpoint';
import ModelSwitcherPanel from '@/components/ModelSwitcherPanel';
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

/** 迁移后的样子：provider 是账本 id（local-engine），地址仍是本机 8090 */
const LOCAL_MODEL = {
  id: '1793398897609',
  provider: LOCAL_ENGINE_PROVIDER,
  model: 'qwen2.5-vl-3b-instruct',
  name: '本地视觉模型 Qwen2.5-VL-3B（封面分析）',
  baseUrl: 'http://127.0.0.1:8090/v1',
  maxTokens: 8192,
  temperature: 1,
  enabled: true,
  capabilities: ['chat', 'vision'],
};

/** 云端对照：自定义但指向公网 —— 仍然要密钥、仍然做连接探测 */
const CLOUD_MODEL = {
  id: 'cloud-agnes',
  provider: 'custom',
  model: 'agnes-2.5-flash',
  name: 'agnes-2.5-flash',
  baseUrl: 'https://api.agnes-ai.cn/v1',
  maxTokens: 8192,
  temperature: 1,
  enabled: true,
  capabilities: ['chat'],
};

const fetchMock = vi.fn();
const jsonOk = (payload: any) => Promise.resolve({ ok: true, status: 200, json: async () => payload });
const settle = async () => {
  await act(async () => {
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
  });
};

const seedModels = (models: any[], connection?: { status?: Record<string, string>; errors?: Record<string, string> }) => {
  useSettingsStore.setState({
    theme: 'light',
    models,
    currentModelId: models[0]?.id ?? null,
    featureModelMapping: {},
    modelConnectionStatus: connection?.status ?? {},
    modelConnectionErrors: connection?.errors ?? {},
    modelLatency: {},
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

const engineResponder = (state: string) => (url: string) => {
  if (String(url).includes('/ai/engines/vision/status')) {
    return Promise.resolve({ code: 0, data: { state, model: 'qwen2.5-vl-3b-instruct', context_window: 4096 } });
  }
  return Promise.resolve({ code: 0, data: [] });
};

beforeEach(() => {
  installMatchMedia();
  getMock.mockReset().mockImplementation(engineResponder('stopped'));
  postMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('/api/ollama/status')) return jsonOk({ success: true, data: { is_running: false } });
    if (String(url).includes('/ai/model-config')) return jsonOk({ code: 0 });
    return jsonOk({ code: 0, data: {} });
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  seedModels([LOCAL_MODEL, CLOUD_MODEL]);
});

afterEach(() => {
  vi.clearAllMocks();
  cleanup();
});

const openPanel = () => {
  render(
    <MemoryRouter initialEntries={['/']}>
      <ModelSwitcherPanel>
        <button type="button">状态栏触发器</button>
      </ModelSwitcherPanel>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByText('状态栏触发器'));
};

/** 面板里的单行（本地/云端要分开断言：同一面板里两种行都在） */
const rowOf = (id: string): HTMLElement | null =>
  document.querySelector('[data-testid="msp-row"][data-model-id="' + id + '"]');
const rowTextOf = (id: string): string => rowOf(id)?.textContent || '';

const groupOf = (provider: string): HTMLElement | null =>
  document.querySelector('[data-testid="provider-group"][data-provider="' + provider + '"]');
const groupText = (provider: string): string => groupOf(provider)?.textContent || '';

// ------------------------------------------------------------- a. 判据（8 例）
describe('T-426 a · isLocalEndpoint 判据', () => {
  it.each([
    ['http://127.0.0.1:8090/v1', true],
    ['http://localhost:11434', true],
    ['http://[::1]:8090/v1', true],
    ['http://10.1.2.3/v1', true],
    ['http://192.168.1.5:8080/v1', true],
    ['http://172.20.0.1:8000/v1', true],
    ['https://api.agnes-ai.cn/v1', false],
    ['http://8.8.8.8/v1', false],
  ])('%s ⇒ %s', (url, expected) => {
    expect(isLocalEndpoint(url as string)).toBe(expected);
  });

  it('provider 属于本地家族 ⇒ 本地（地址写成什么都不影响）', () => {
    expect(isLocalEndpoint('', 'local-engine')).toBe(true);
    expect(isLocalEndpoint('https://example.com/v1', 'ollama')).toBe(true);
    expect(isLocalEndpoint('https://example.com/v1', 'custom')).toBe(false);
  });

  it('展示名与状态文案：本地引擎按账本叫「本地引擎」，状态只有三态', () => {
    expect(localProviderDisplayName('local-engine')).toBe('本地引擎');
    expect(localProviderDisplayName('custom')).toBe('custom');
    expect(localEngineStateLabel('ready')).toBe('运行中');
    expect(localEngineStateLabel('warming')).toBe('启动中');
    expect(localEngineStateLabel('stopped')).toBe('未启动');
    expect(localEngineHint('stopped')).toBe('去『本地推理引擎』点启动');
    expect(localEngineHint('ready')).toBe('');
  });
});

// ------------------------------------------- b. 本地模型行：不出现云端那两句话
describe('T-426 b · 本地模型行不出现「未配密钥」「连接失败」', () => {
  it('模型配置页：本地引擎卡片写「本地免 Key」，没有密钥/连接字样', async () => {
    render(<MemoryRouter><ModelConfig /></MemoryRouter>);
    await settle();

    await waitFor(() => expect(groupOf(LOCAL_ENGINE_PROVIDER)).not.toBeNull());
    const local = groupText(LOCAL_ENGINE_PROVIDER);
    expect(local).toContain('本地免 Key');
    expect(local).not.toContain('未配密钥');
    expect(local).not.toContain('连接失败');
    // 云端卡片仍然按云端口径（免 Key 是本地专属）
    expect(groupText('custom')).not.toContain('本地免 Key');
  });

  it('切换行：provider 显示「本地引擎」+「本地免 Key」，没有「⚠ 未配密钥」', async () => {
    openPanel();
    await settle();

    await waitFor(() => expect(rowOf(LOCAL_MODEL.id)).not.toBeNull());
    const localRow = rowTextOf(LOCAL_MODEL.id);
    expect(localRow).toContain('本地引擎');
    expect(localRow).toContain('本地免 Key');
    expect(localRow).not.toContain('未配密钥');
    expect(localRow).not.toContain('连接失败');
    // provider 不再写 custom，也不再裸露路由串
    expect(localRow).not.toContain('custom');
  });
});

// ------------------------------------- c. 本地模型状态 = 引擎是否在跑（不去鉴权探测）
describe('T-426 c · 本地模型状态只看引擎在不在跑', () => {
  it('引擎 stopped ⇒ 「未启动」+ 可执行的启动提示', async () => {
    getMock.mockImplementation(engineResponder('stopped'));
    openPanel();

    await waitFor(() => {
      const node = document.querySelector('[data-testid="msp-engine-state"]');
      expect(node).not.toBeNull();
      expect(node!.textContent).toBe('未启动');
      expect(node!.getAttribute('title')).toBe('去『本地推理引擎』点启动');
    });
    expect(document.body.textContent || '').not.toContain('连接失败');
  });

  it('引擎 ready ⇒ 「运行中」', async () => {
    getMock.mockImplementation(engineResponder('ready'));
    openPanel();

    await waitFor(() => {
      const node = document.querySelector('[data-testid="msp-engine-state"]');
      expect(node).not.toBeNull();
      expect(node!.textContent).toBe('运行中');
    });
  });

  it('引擎 warming ⇒ 「启动中」（与后端 describe_state 同口径）', () => {
    expect(describeEngineState('warming')).toBe('启动中');
  });
});

// ------------------------------------------------- d. 云端模型行不受影响
describe('T-426 d · 云端模型行仍按云端口径', () => {
  it('没有密钥就显示「未配密钥」，探测失败就说连接失败', async () => {
    seedModels([CLOUD_MODEL], {
      status: { 'cloud-agnes': 'error' },
      errors: { 'cloud-agnes': '连接失败: HTTP 401' },
    });
    openPanel();
    await settle();

    await waitFor(() => expect(rowOf(CLOUD_MODEL.id)).not.toBeNull());
    const cloudRow = rowTextOf(CLOUD_MODEL.id);
    // 云端：没有密钥就照实说「未配密钥」，探测失败就显示探测结论（这里是 401 鉴权）
    expect(cloudRow).toContain('未配密钥');
    expect(cloudRow).toContain('认证失败');
    expect(cloudRow).not.toContain('本地免 Key');
    expect(cloudRow).not.toContain('未启动');
  });
});
