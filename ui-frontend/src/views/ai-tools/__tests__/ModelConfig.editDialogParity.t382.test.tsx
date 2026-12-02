// @vitest-environment jsdom
/**
 * T-382（口径已被 T-386 覆盖并改写）：编辑模型不再是独立字段弹窗。
 *
 * 历史：T-382 把「编辑模型」弹窗的字段对齐了本体；T-386 之后用户给的本体截图显示，
 * 本体根本没有这个弹窗——模型行是在提供商编辑器里行内编辑的。所以本文件改为钉住：
 *   a. 云端模型点编辑 ⇒ 不出现任何字段表单弹窗（0 个 .ant-form-item），改成提供商编辑器
 *   b. 本机模型（GGUF / Ollama）⇒ 仍然是「本机模型设置」表单弹窗（本体没有这些字段）
 *   c. 这个表单弹窗宽度/高度受视口约束（不出窗口，T-388 统一规则）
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

/** 提供商编辑器在 components/ai/ModelManagerModal.tsx（它有自己的测试），这里用桩钉住「打开的是它」 */
vi.mock('@/components/ai/ModelManagerModal', () => ({
  ModelManagerModal: (props: any) => (props.open
    ? (
      <div
        data-testid="provider-editor-stub"
        data-provider={props.initialProvider || ''}
        data-model={props.initialModelId || ''}
      />
    )
    : null),
}));

import ModelConfig from '../ModelConfig';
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

const CLOUD_ONLY = [{
  id: 'cfg-openai', provider: 'openai', model: 'gpt-4o', name: 'gpt-4o',
  baseUrl: 'https://api.openai.com/v1', maxTokens: 8192, contextWindow: 128000,
  temperature: 1, enabled: true, isDefault: true, capabilities: ['chat'],
  apiKeys: [{ keyId: 'k1', maskedKey: 'sk-a****z9Qx', label: '主密钥', enabled: true }],
}];

const LOCAL_ENGINE_ONLY = [{
  id: 'cfg-local-engine', provider: 'local-engine', model: 'qwen2.5-7b', name: 'qwen2.5-7b',
  baseUrl: 'http://127.0.0.1:8080/v1', maxTokens: 4096, temperature: 0.7,
  enabled: true, isDefault: true, capabilities: ['chat'],
}];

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

const clickEditEntry = async () => {
  const pencil = await waitFor(() => {
    const el = document.querySelector('[data-testid="model-row-edit"]');
    if (!el) throw new Error('没有找到编辑入口');
    return el as HTMLElement;
  });
  await act(async () => { fireEvent.click(pencil); });
  await settle();
};

beforeEach(() => {
  getMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  postMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('/ai/model-config')) return jsonOk({ code: 0 });
    return jsonOk({ code: 0, data: {} });
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
});

afterEach(() => {
  vi.clearAllMocks();
  cleanup();
});

describe('T-382/T-386 a. 云端模型没有字段表单弹窗', () => {
  it('点编辑 ⇒ 0 个 .ant-form-item；没有「编辑模型」标题；打开的是提供商编辑器（带该模型 id）', async () => {
    seedModels(CLOUD_ONLY);
    render(<MemoryRouter><ModelConfig /></MemoryRouter>);
    await settle();
    await clickEditEntry();

    // 本机弹窗是 forceRender（关着也在 DOM 里），所以只对「可见」弹窗断言：
    // 眼下可见的没有任何字段表单，也就是没有「编辑模型」那套字段弹窗
    const visibleWraps = Array.from(document.querySelectorAll('.ant-modal-wrap'))
      .filter(wrap => (wrap as HTMLElement).style.display !== 'none');
    const visibleFormItems = visibleWraps.reduce(
      (sum, wrap) => sum + wrap.querySelectorAll('.ant-form-item').length, 0);
    expect(visibleFormItems).toBe(0);
    const titles = Array.from(document.querySelectorAll('.ant-modal-title'))
      .map(el => (el.textContent || '').trim());
    expect(titles).not.toContain('编辑模型');

    const stub = await screen.findByTestId('provider-editor-stub');
    expect(stub.getAttribute('data-provider')).toBe('openai');
    expect(stub.getAttribute('data-model')).toBe('cfg-openai');
  });
});

describe('T-382/T-386 b. 本机模型仍有「本机模型设置」表单弹窗', () => {
  it('点本机行 ⇒ 弹窗标题「本机模型设置」，字段是 GGUF 文件路径一类；没有密钥/地址输入', async () => {
    seedModels(LOCAL_ENGINE_ONLY);
    render(<MemoryRouter><ModelConfig /></MemoryRouter>);
    await settle();
    await clickEditEntry();

    const title = await waitFor(() => {
      const el = document.querySelector('.ant-modal-title');
      if (!el) throw new Error('弹窗没打开');
      return el;
    });
    expect(title.textContent).toContain('本机模型设置');
    // 本机字段在
    expect(screen.getByText('模型文件路径 (.gguf)')).toBeInTheDocument();
    // 云端字段不在
    expect(screen.queryByText('API 密钥')).toBeNull();
    expect(screen.queryByText('接口地址')).toBeNull();
    expect(screen.queryByText('输入类型')).toBeNull();
  });

  it('c. 本机弹窗宽高受视口约束（maxWidth / maxHeight 用 calc(100vw|100vh) 并内部滚动）', async () => {
    seedModels(LOCAL_ENGINE_ONLY);
    render(<MemoryRouter><ModelConfig /></MemoryRouter>);
    await settle();
    await clickEditEntry();

    const modal = await waitFor(() => {
      const el = document.querySelector('.ant-modal');
      if (!el) throw new Error('弹窗不在 DOM 里');
      return el as HTMLElement;
    });
    /* T-419：约束统一由 panelBounds 提供，弹窗里不再手写 calc(100vh - 260px)。
       宽度上限落在 .ant-modal 的 max-width；高度上限落在 .ant-modal-container
       （v6 的视觉框）且必须扣掉 Modal 的顶部偏移；内容区自己滚。 */
    const modalStyle = modal.getAttribute('style') || '';
    expect(modalStyle).toContain('calc(100vw - 32px)');

    const container = document.querySelector('.ant-modal-container') as HTMLElement | null;
    expect(container).not.toBeNull();
    const containerStyle = container?.getAttribute('style') || '';
    expect(containerStyle).toContain('calc(100vh');
    expect(containerStyle).toContain('var(--ds-panel-modal-top');
    expect(containerStyle).toContain('flex-direction: column');

    const body = document.querySelector('.ant-modal-body') as HTMLElement | null;
    expect(body).not.toBeNull();
    const bodyStyle = body?.getAttribute('style') || '';
    expect(bodyStyle).toContain('overflow: auto');
    expect(bodyStyle).toContain('min-height: 0');
  });
});
