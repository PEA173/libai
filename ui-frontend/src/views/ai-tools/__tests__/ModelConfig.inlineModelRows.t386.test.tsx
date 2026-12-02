// @vitest-environment jsdom
/**
 * T-386：模型编辑照 DSH 本体（提供商弹窗里的行内编辑，不是弹窗）+ 密钥池（多密钥轮换）。
 *
 * 用户口径（先给行内描述，后给本体真实截图，后者更准，以截图为准）：
 *   提供商卡片 → 展开后：提供商名 / API 密钥 / ▾自定义设置（API 地址 → 模型目录 → 模型行 → + 添加模型）
 *   模型行 = [模型 ID][模型名][删除]，**没有 chevron、没有「高级」、没有那四个字段**
 *
 * 钉住（任务书 a–j，按最终口径调整）：
 *   a. 点列表行编辑 ⇒ 不开独立弹窗；提供商弹窗打开并显示该行（行内一直是可编辑的）
 *   b. 行折叠态就是「两个输入 + 删除」，没有「高级」按钮，也没有那四个字段
 *   c. 「+ 添加模型」追加空行；删除行生效
 *   d. 档位不在模型行出现（档位只在提供商层声明）
 *   e. 目录没给窗口 ⇒ 行内不显示任何窗口文案（不写 256K/32K、不写「未知」）
 *   f. 保存只改模型 ID/名称，其它字段 contextWindow/maxTokens/reasoningEfforts/enabled 原样保留
 *   g. 密钥列表可加到三条，提交体里带 label 与 enabled
 *   h. 删除一条密钥 ⇒ 只剩另一条
 *   i. 眼睛切换掩码/明文；关掉某条 enabled ⇒ 只有该条 false
 *   j. 不清空旧密钥：界面没动就整段不提交（不会变成空数组）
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

import ModelConfig from '../ModelConfig';
import { ModelManagerModal } from '@/components/ai/ModelManagerModal';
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

/** 两条云端模型：cfg-openai 是要编辑的目标行；cfg-openai-mini 带着必须原样保留的字段 */
const CLOUD_MODELS = [
  {
    id: 'cfg-openai', provider: 'openai', model: 'gpt-4o', name: 'gpt-4o',
    baseUrl: 'https://api.openai.com/v1', maxTokens: 8192, contextWindow: 128000,
    temperature: 1, enabled: true, isDefault: true, capabilities: ['chat'],
    apiKeys: [
      { keyId: 'k1', maskedKey: 'sk-a****z9Qx', label: '主密钥', enabled: true },
      { keyId: 'k2', maskedKey: 'sk-b****q7Tt', label: '备用', enabled: false },
    ],
  },
  {
    id: 'cfg-openai-mini', provider: 'openai', model: 'gpt-4o-mini', name: 'gpt-4o-mini',
    baseUrl: 'https://api.openai.com/v1', maxTokens: 4096, contextWindow: 200000,
    temperature: 1, enabled: false, isDefault: false, capabilities: ['chat'],
    reasoningEfforts: ['low', 'high'],
    apiKeys: [
      { keyId: 'k1', maskedKey: 'sk-a****z9Qx', label: '主密钥', enabled: true },
      { keyId: 'k2', maskedKey: 'sk-b****q7Tt', label: '备用', enabled: false },
    ],
  },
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

const allRows = () => Array.from(document.querySelectorAll('[data-testid="mm-model-row"]')) as HTMLElement[];

const rowByConfig = (configId: string): HTMLElement => {
  const el = document.querySelector('[data-testid="mm-model-row"][data-row-config="' + configId + '"]');
  if (!el) throw new Error('没有找到这一行：' + configId);
  return el as HTMLElement;
};

const saveAndGetBody = async () => {
  fetchMock.mockClear();
  const btn = document.querySelector('[data-testid="mm-save"]') as HTMLElement;
  if (!btn) throw new Error('没有保存按钮');
  await act(async () => { fireEvent.click(btn); });
  await waitFor(() => {
    if (!fetchMock.mock.calls.some(c => String(c[0]).includes('/ai/model-config'))) {
      throw new Error('没发出保存请求');
    }
  });
  const call = fetchMock.mock.calls.find(c =>
    String(c[0]).includes('/ai/model-config') && (c[1] as any)?.method === 'PUT');
  return JSON.parse(String((call?.[1] as any)?.body));
};

const renderProviderModal = async (props: Record<string, unknown>) => {
  const view = render(<ModelManagerModal open onClose={() => {}} {...props} />);
  await settle();
  await settle();
  return view;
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

describe('T-386 a. 云端模型的编辑 = 提供商弹窗里的行内行，不是独立弹窗', () => {
  it('点列表行铅笔 ⇒ 不开「编辑模型」弹窗，提供商弹窗里能看到那一行（可直接编辑）', async () => {
    seedModels(CLOUD_MODELS);
    render(<MemoryRouter><ModelConfig /></MemoryRouter>);
    await settle();

    const pencils = Array.from(document.querySelectorAll('[data-testid="model-row-edit"]')) as HTMLElement[];
    expect(pencils.length).toBeGreaterThan(0);
    expect(pencils[0].getAttribute('aria-label')).toBe('编辑模型');

    await act(async () => { fireEvent.click(pencils[0]); });
    await settle();
    await settle();

    const titles = Array.from(document.querySelectorAll('.ant-modal-title'))
      .map(el => (el.textContent || '').trim());
    expect(titles).not.toContain('编辑模型');

    expect(document.querySelector('[data-testid="mm-root"]')).not.toBeNull();
    const row = rowByConfig('cfg-openai');
    // 行内一直是可编辑态：两个输入框直接就是模型 ID 与模型名
    expect((row.querySelector('[data-testid="mm-row-id"]') as HTMLInputElement).value).toBe('gpt-4o');
    expect((row.querySelector('[data-testid="mm-row-name"]') as HTMLInputElement).value).toBe('gpt-4o');
    // 从列表行进来 → 「自定义设置」自动展开（模型目录就在里面）
    expect(document.querySelector('[data-testid="mm-advanced"]')).not.toBeNull();
  });

  it('本机模型（local）仍走「本机模型设置」弹窗，且弹窗里没有云端字段', async () => {
    seedModels([{
      id: 'cfg-local', provider: 'local-engine', model: 'qwen2.5-7b', name: 'qwen2.5-7b',
      baseUrl: 'http://127.0.0.1:8080/v1', maxTokens: 4096, temperature: 0.7, enabled: true, isDefault: true,
      capabilities: ['chat'],
    }]);
    render(<MemoryRouter><ModelConfig /></MemoryRouter>);
    await settle();

    const pencil = document.querySelector('[data-testid="model-row-edit"]') as HTMLElement;
    expect(pencil.getAttribute('data-local')).toBe('true');
    expect(pencil.getAttribute('aria-label')).toBe('本机模型设置');

    await act(async () => { fireEvent.click(pencil); });
    await settle();
    await waitFor(() => {
      if (!document.querySelector('.ant-modal-title')) throw new Error('弹窗没打开');
    });
    expect(document.querySelector('.ant-modal-title')?.textContent).toContain('本机模型设置');
    expect(screen.queryByText('API 密钥')).toBeNull();
    expect(screen.queryByText('接口地址')).toBeNull();
  });
});

describe('T-386 b/c/d/e. 模型行 = 两个输入 + 删除（本体截图形态）', () => {
  it('b. 行里只有模型 ID、模型名、删除；没有「高级」，也没有那四个字段', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai', initialModelId: 'cfg-openai' });

    const row = rowByConfig('cfg-openai');
    expect(row.querySelectorAll('input').length).toBe(2);
    expect(row.querySelectorAll('button').length).toBe(1);
    expect(row.querySelector('[data-testid="mm-row-id"]')).not.toBeNull();
    expect(row.querySelector('[data-testid="mm-row-name"]')).not.toBeNull();
    expect(row.querySelector('[data-testid="mm-row-remove"]')).not.toBeNull();
    // 「高级」按钮与四个字段在整份 DOM 里 0 命中
    expect(row.querySelector('[data-testid="mm-row-advanced"]')).toBeNull();
    expect(document.querySelector('[data-testid="mm-row-window"]')).toBeNull();
    expect(document.querySelector('[data-testid="mm-row-maxout"]')).toBeNull();
    expect(document.querySelector('[data-testid="mm-row-input-types"]')).toBeNull();
    expect(document.querySelector('[data-testid="mm-row-reasoning"]')).toBeNull();
    expect(screen.queryAllByText('高级').length).toBe(0);
    expect(screen.queryAllByText('上下文窗口').length).toBe(0);
  });

  it('c. 「+ 添加模型」追加一条空行；删除行之后它就不在了', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai', initialModelId: 'cfg-openai' });
    expect(allRows().length).toBe(2);

    await act(async () => { fireEvent.click(screen.getByTestId('mm-add-model')); });
    await settle();
    const rows = allRows();
    expect(rows.length).toBe(3);
    const added = rows[rows.length - 1];
    expect((added.querySelector('[data-testid="mm-row-id"]') as HTMLInputElement).value).toBe('');
    expect((added.querySelector('[data-testid="mm-row-name"]') as HTMLInputElement).value).toBe('');

    await act(async () => {
      fireEvent.click(added.querySelector('[data-testid="mm-row-remove"]') as HTMLElement);
    });
    await settle();
    expect(allRows().length).toBe(2);
  });

  it('d. 档位不在模型行出现（行上就算声明过档位也不渲染控件）', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai', initialModelId: 'cfg-openai' });
    // cfg-openai-mini 自己声明了 reasoningEfforts: ['low','high']
    expect(document.querySelector('[data-testid="mm-row-reasoning"]')).toBeNull();
    expect(screen.queryAllByText('推理档位').length).toBe(0);
  });

  it('e. 目录没给窗口 ⇒ 行内不显示任何窗口文案（不写 256K/32K、不写「未知」）', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai', initialModelId: 'cfg-openai' });
    const text = allRows().map(row => row.textContent || '').join(' ');
    expect(text).not.toContain('256K');
    expect(text).not.toContain('32K');
    expect(text).not.toContain('未知');
    // 整份弹窗里也没有这两个占位痕迹
    expect(document.body.textContent || '').not.toContain('256K');
    expect(document.body.textContent || '').not.toContain('32K');
  });
});

describe('T-386 f/g/h/i/j. 保存口径：只改 ID/名称；别的字段原样保留；密钥池增删启停', () => {
  it('f. 改名称保存 ⇒ 目标行与其它行的 contextWindow / maxTokens / reasoningEfforts / enabled 全保留', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai', initialModelId: 'cfg-openai' });
    const nameInput = rowByConfig('cfg-openai').querySelector('[data-testid="mm-row-name"]') as HTMLInputElement;
    await act(async () => { fireEvent.change(nameInput, { target: { value: 'gpt-4o 改名' } }); });
    await settle();

    const body = await saveAndGetBody();
    const target = (body.models as any[]).find(m => m.id === 'cfg-openai');
    expect(target.name).toBe('gpt-4o 改名');
    // 界面不编辑的字段不许被抹：目标行自己的也留着
    expect(target.contextWindow).toBe(128000);
    expect(target.maxTokens).toBe(8192);
    expect(target.enabled).toBe(true);

    const other = (body.models as any[]).find(m => m.id === 'cfg-openai-mini');
    expect(other).toBeTruthy();
    expect(other.contextWindow).toBe(200000);
    expect(other.maxTokens).toBe(4096);
    expect(other.reasoningEfforts).toEqual(['low', 'high']);
    expect(other.enabled).toBe(false);
    expect(other.capabilities).toEqual(['chat']);
  });

  it('g. 密钥加到三条 ⇒ 提交的 apiKeys 三条，且带 label 与 enabled', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai' });
    await act(async () => { fireEvent.click(screen.getByTestId('mm-key-add')); });
    await settle();
    const keyRows = Array.from(document.querySelectorAll('[data-testid="mm-key-row"]')) as HTMLElement[];
    expect(keyRows.length).toBe(3);
    const fresh = keyRows[keyRows.length - 1];
    await act(async () => {
      fireEvent.change(fresh.querySelector('input[type="password"]') as HTMLInputElement, { target: { value: 'sk-third-secret' } });
    });
    await act(async () => {
      fireEvent.change(fresh.querySelector('[data-testid="mm-key-label"]') as HTMLInputElement, { target: { value: '备用2' } });
    });
    await settle();

    const body = await saveAndGetBody();
    const keys = (body.models as any[])[0].apiKeys as any[];
    expect(keys.length).toBe(3);
    expect(keys[0]).toEqual({ keyId: 'k1', label: '主密钥', enabled: true });
    expect(keys[2]).toMatchObject({ keyId: 'new', key: 'sk-third-secret', label: '备用2', enabled: true });
  });

  it('h. 删掉一条密钥 ⇒ 只剩另一条，且不是被删的那条', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai' });
    const rows = Array.from(document.querySelectorAll('[data-testid="mm-key-row"]')) as HTMLElement[];
    expect(rows.length).toBe(2);
    await act(async () => {
      fireEvent.click(rows[1].querySelector('[data-testid="mm-key-remove"]') as HTMLElement);
    });
    await settle();

    const body = await saveAndGetBody();
    const keys = (body.models as any[])[0].apiKeys as any[];
    expect(keys.length).toBe(1);
    expect(keys[0].keyId).toBe('k1');
  });

  it('i. 眼睛切换掩码/明文；关掉某条 enabled ⇒ 只有该条 false', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai' });

    // 新填一条明文密钥 → 眼睛可以在 password / text 之间切
    await act(async () => { fireEvent.click(screen.getByTestId('mm-key-add')); });
    await settle();
    let rows = Array.from(document.querySelectorAll('[data-testid="mm-key-row"]')) as HTMLElement[];
    const fresh = rows[rows.length - 1];
    await act(async () => {
      fireEvent.change(fresh.querySelector('input[type="password"]') as HTMLInputElement, { target: { value: 'sk-plain-visible' } });
    });
    await settle();
    const eye = fresh.querySelector('[data-testid="mm-key-eye"]') as HTMLElement;
    let input = fresh.querySelector('input') as HTMLInputElement;
    expect(input.type).toBe('password');
    await act(async () => { fireEvent.click(eye); });
    await settle();
    input = fresh.querySelector('input') as HTMLInputElement;
    expect(input.type).toBe('text');
    expect(input.value).toBe('sk-plain-visible');
    await act(async () => {
      fireEvent.click(fresh.querySelector('[data-testid="mm-key-eye"]') as HTMLElement);
    });
    await settle();
    input = fresh.querySelector('input') as HTMLInputElement;
    expect(input.type).toBe('password');

    // 停用第一条（原为启用）→ 只有它变 false
    rows = Array.from(document.querySelectorAll('[data-testid="mm-key-row"]')) as HTMLElement[];
    await act(async () => {
      fireEvent.click(rows[0].querySelector('button[role="switch"]') as HTMLElement);
    });
    await settle();
    const body = await saveAndGetBody();
    const keys = (body.models as any[])[0].apiKeys as any[];
    expect(keys.find(k => k.keyId === 'k1').enabled).toBe(false);
    expect(keys.find(k => k.keyId === 'k2').enabled).toBe(false);
    expect(keys.find(k => k.keyId === 'new').enabled).toBe(true);
  });

  it('j. 界面没动过密钥 ⇒ 整段不提交（不会变成空数组）', async () => {
    seedModels(CLOUD_MODELS);
    await renderProviderModal({ initialProvider: 'openai', initialModelId: 'cfg-openai' });
    const nameInput = rowByConfig('cfg-openai').querySelector('[data-testid="mm-row-name"]') as HTMLInputElement;
    await act(async () => { fireEvent.change(nameInput, { target: { value: 'gpt-4o 再改名' } }); });
    await settle();

    const body = await saveAndGetBody();
    for (const model of body.models as any[]) {
      if ('apiKeys' in model) {
        expect(Array.isArray(model.apiKeys)).toBe(true);
        expect((model.apiKeys as any[]).length).toBeGreaterThan(0);
      }
    }
    expect((body.models as any[]).some(m => Array.isArray(m.apiKeys) && m.apiKeys.length === 0)).toBe(false);
  });
});
