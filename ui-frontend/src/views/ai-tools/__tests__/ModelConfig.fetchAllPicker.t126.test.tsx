// @vitest-environment jsdom
/**
 * T-126R：一键拉取的「勾选式」口径（与模型管理弹窗共用 ModelPickerModal）
 *
 * 钉住四件事：
 * a. 点「一键拉取模型」只弹勾选对话框、不落库；勾 2 条只新增这 2 条（断言具体 modelId）
 * b. 多提供商混合时每行标明来源；全选只作用于可见项
 * c. 已在配置里的项**不进候选**（T-422 改按 DSH 本体口径：候选集合本身不含已添加项）
 * f. 后端 code:0 + 空数组 ⇒ 显示「这家没有返回模型列表」（不是失败提示）
 *
 * T-216 修补「假绿」：本文件原来**没给目录**也能过——
 *   · 行上的「来源提供商」到 `/OpenAI/i` 是本地 PROVIDER_LOGOS 的名字兜住的；
 *   · 新增条目上的 baseUrl 是 STORE_MODELS 自带的地址 / 本地 PRESET_TEMPLATES 兜住的。
 * 现在两处本地表都删了，目录是这个用例必须提供的前提；再配三条反向用例：
 *   g. 目录为空 ⇒ 地址留空、不发请求、提示中性（不回退任何本地地址）；
 *   h. 目录只有 2 家 ⇒ 下拉就是 2 家；
 *   i. 展示名全部来自目录（改 mock 里的名字 ⇒ 界面跟着变）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within, cleanup, act } from '@testing-library/react';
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

/** 供应商目录（T-195 之后前端无本地表）：只把"目录接口"换成固定快照 */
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

/** 每个用例都要重新装：vi.restoreAllMocks / clearAllMocks 会把 mockImplementation 清空，
 *  而 antd 的 responsiveObserver 一旦拿到没有 addEventListener 的对象就会在 render 里抛错 */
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

/** 已连接的两家云端提供商（openai / deepseek），各带一个已在配置里的模型 */
const STORE_MODELS = [
  {
    id: 'cfg-openai', provider: 'openai', model: 'gpt-4o', name: 'gpt-4o',
    baseUrl: 'https://api.openai.com/v1', maxTokens: 8192, temperature: 1, enabled: true, isDefault: true,
  },
  {
    id: 'cfg-deepseek', provider: 'deepseek', model: 'deepseek-chat', name: 'deepseek-chat',
    baseUrl: 'https://api.deepseek.com/v1', maxTokens: 8192, temperature: 1, enabled: true, isDefault: false,
  },
];

/** 两家提供商各自返回的模型（真机同形状：id/name/context_length） */
const REMOTE_BY_PROVIDER: Record<string, any[]> = {
  openai: [
    { id: 'gpt-4o', name: 'gpt-4o', context_length: 128000 },        // 已在配置里
    { id: 'gpt-4o-mini', name: 'gpt-4o-mini', context_length: 128000 },
    { id: 'o3-mini', name: 'o3-mini' },
  ],
  deepseek: [
    { id: 'deepseek-chat', name: 'deepseek-chat' },                   // 已在配置里
    { id: 'deepseek-reasoner', name: 'deepseek-reasoner' },
  ],
};

const fetchMock = vi.fn();

const jsonOk = (payload: any) => Promise.resolve({
  ok: true, status: 200, json: async () => payload,
});

const routeFetch = () => {
  fetchMock.mockImplementation(async (url: string, init?: any) => {
    if (String(url).includes('/ai/models/fetch-remote')) {
      const provider = JSON.parse(init?.body || '{}').provider;
      return jsonOk({ code: 0, data: { models: REMOTE_BY_PROVIDER[provider] || [] } });
    }
    if (String(url).includes('/ai/model-config')) {
      return jsonOk({ code: 0 });
    }
    return jsonOk({ code: 0, data: {} });
  });
};

/** 目录是异步到的：等它落地再点按钮，否则组件里读到的还是"空目录"那一帧 */
const settleCatalog = async () => {
  await act(async () => {
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
  });
};

const renderPage = async () => {
  const view = render(<MemoryRouter><ModelConfig /></MemoryRouter>);
  await settleCatalog();
  return view;
};

const fetchAllBtn = async () => screen.findByRole('button', { name: /一键拉取模型/ });

/** 共用弹层的另一扇门：「编辑模型」图标按钮（无文本，按图标类名定位）。
 *  T-369 删掉顶栏那个手动添加入口后，弹层只剩这一个门。 */
const editEntryBtn = async () => {
  const icon = await waitFor(() => {
    const el = document.querySelector('.anticon-edit');
    if (!el) throw new Error('没有找到「编辑模型」入口');
    return el;
  });
  const btn = icon.closest('button');
  if (!btn) throw new Error('「编辑模型」入口不是按钮');
  return btn as HTMLElement;
};

const openPicker = async () => {
  await renderPage();
  fireEvent.click(await fetchAllBtn());
  await screen.findByText('选择要添加的模型');
};

const rows = () => screen.getAllByTestId('mm-picker-row');
const rowFor = (provider: string, id: string) => {
  const row = rows().find(r =>
    r.getAttribute('data-model-id') === id && r.getAttribute('data-provider') === provider);
  if (!row) throw new Error(`没有这一行: ${provider}/${id}`);
  return row;
};
const clickRow = (provider: string, id: string) =>
  fireEvent.click(within(rowFor(provider, id)).getByRole('checkbox'));
const setSearch = (value: string) =>
  fireEvent.change(screen.getByPlaceholderText('搜索模型'), { target: { value } });
/** 勾了几行：读行的勾选状态，不读任何计数文案（T-422 已删「已勾选 N 项」） */
const checkedRows = () => rows()
  .filter(r => (within(r).getByRole('checkbox') as HTMLInputElement).checked).length;

/** 读取真正落库的 PUT 体（整表 models） */
const putBodies = () => fetchMock.mock.calls
  .filter(c => String(c[0]).includes('/ai/model-config'))
  .map(c => JSON.parse(c[1].body));
const addedModelIds = () => {
  const bodies = putBodies();
  if (bodies.length === 0) return [];
  const models: any[] = bodies[bodies.length - 1].models;
  return models.map(m => m.modelId);
};

beforeEach(() => {
  installMatchMedia();
  getMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  postMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  fetchMock.mockReset();
  routeFetch();
  // 默认：真实的目录快照（openai / deepseek / nvidia / agnes / ollama / custom）
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  useSettingsStore.setState({
    theme: 'light',
    models: STORE_MODELS,
    currentModelId: 'cfg-openai',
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
});

afterEach(() => {
  // 只清 spy，不 restore 全局桩（restore 会把 matchMedia 桩清成 undefined）
  vi.clearAllMocks();
});

describe('T-126R a. 一键拉取 ⇒ 勾选对话框；只勾 2 条只新增 2 条', () => {
  it('拉取只弹对话框不落库，勾选后只把勾中的写进配置', async () => {
    await renderPage();
    fireEvent.click(await fetchAllBtn());
    await screen.findByText('选择要添加的模型');

    // 对话框要素：与模型管理弹窗同一个实现
    expect(screen.getByPlaceholderText('搜索模型')).toBeInTheDocument();
    expect(screen.getByTestId('mm-picker-selectall')).toBeInTheDocument();
    expect(screen.getByTestId('mm-picker-add')).toBeInTheDocument();
    // 候选 = 5 条远端 - 2 条已在配置里 = 3 条（已添加的不进候选）
    expect(rows().length).toBe(3);
    // 拉取阶段一次都不许写配置
    expect(putBodies().length).toBe(0);

    clickRow('openai', 'gpt-4o-mini');
    clickRow('deepseek', 'deepseek-reasoner');
    expect(checkedRows()).toBe(2);

    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(putBodies().length).toBe(1));
    const ids = addedModelIds();
    // 存量 2 条 + 新增 2 条：没勾的 o3-mini 一条都不许进来
    expect(ids).toEqual([
      'gpt-4o', 'deepseek-chat', 'gpt-4o-mini', 'deepseek-reasoner',
    ]);
    expect(ids).not.toContain('o3-mini');
    // 新增条目带的是各自提供商的地址
    const body = putBodies()[0];
    const byId = new Map(body.models.map((m: any) => [m.modelId, m]));
    expect((byId.get('gpt-4o-mini') as any).provider).toBe('openai');
    expect((byId.get('gpt-4o-mini') as any).baseUrl).toBe('https://api.openai.com/v1');
    expect((byId.get('gpt-4o-mini') as any).contextWindow).toBe(128000);
    expect((byId.get('deepseek-reasoner') as any).provider).toBe('deepseek');
    expect((byId.get('deepseek-reasoner') as any).enabled).toBe(true);
  });
});

describe('T-126R b. 多提供商混合：每行标明来源，全选只加可见项', () => {
  it('每行都带来源提供商，全选不搜索时新增全部可选（候选 3 条，已在配置里的不在候选里）', async () => {
    await openPicker();

    // 每一行都能看到来源
    rows().forEach(row => {
      const provider = row.getAttribute('data-provider') || '';
      expect(provider).not.toBe('');
      expect(within(row).getByTestId('mm-picker-provider').textContent?.trim().length).toBeGreaterThan(0);
    });
    // 名字必须**逐字**来自目录：/OpenAI/i 这种正则连原始 id 'openai' 都算命中，
    // 于是本地名字表被删掉后它照样绿——真绿要卡到大小写与整词（T-216）。
    expect(within(rowFor('openai', 'o3-mini')).getByTestId('mm-picker-provider').textContent).toBe('OpenAI');
    expect(within(rowFor('deepseek', 'deepseek-reasoner')).getByTestId('mm-picker-provider').textContent).toBe('DeepSeek');

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect(checkedRows()).toBe(3);
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(putBodies().length).toBe(1));
    const ids = addedModelIds();
    expect(ids).toContain('gpt-4o-mini');
    expect(ids).toContain('o3-mini');
    expect(ids).toContain('deepseek-reasoner');
  });

  it('按提供商搜索后再全选 ⇒ 只添加该家可见且未添加的项', async () => {
    await openPicker();
    setSearch('deepseek');
    // deepseek-chat 已在配置里 ⇒ 不在候选；搜索命中只剩 deepseek-reasoner
    expect(rows().length).toBe(1);

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect(checkedRows()).toBe(1);
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(putBodies().length).toBe(1));
    const ids = addedModelIds();
    expect(ids).toContain('deepseek-reasoner');
    // 过滤外的两家 openai 模型一条都不许进来
    expect(ids).not.toContain('gpt-4o-mini');
    expect(ids).not.toContain('o3-mini');
  });
});

describe('T-422 f. 已在配置里的项：不进候选（DSH 本体口径，不是置灰「已添加」）', () => {
  it('已在配置里的模型连行都不出现；DOM 里没有「已添加」字样', async () => {
    await openPicker();

    const ids = rows().map(r => r.getAttribute('data-model-id'));
    expect(ids).toEqual(['gpt-4o-mini', 'o3-mini', 'deepseek-reasoner']);
    expect(ids).not.toContain('gpt-4o');
    expect(ids).not.toContain('deepseek-chat');
    expect(document.body.textContent || '').not.toContain('已添加');
    // 剩下的每一行都可勾（不再有灰行）
    rows().forEach(r => {
      expect(within(r).getByRole('checkbox')).not.toBeDisabled();
    });
  });
});

describe('T-422 c/h. 没有 50 条上限：桩回 120 条 ⇒ 行数 119（120 - 1 条已添加），顶部提示说 120', () => {
  it('取到多少说多少：候选不截断到 50，提示条数 = 真实取得条数', async () => {
    // 只问一家：openai；桩返回 120 条，其中 gpt-4o 已在配置里
    useSettingsStore.setState({ models: [STORE_MODELS[0]] } as never);
    const many = Array.from({ length: 120 }, (_, i) => ({ id: `stub-model-${i}`, name: `示例模型 ${i}` }));
    many[7] = { id: 'gpt-4o', name: 'gpt-4o' } as any;
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ai/models/fetch-remote')) {
        return jsonOk({ code: 0, data: { models: many, count: many.length } });
      }
      return jsonOk({ code: 0, data: {} });
    });

    await renderPage();
    fireEvent.click(await fetchAllBtn());
    await screen.findByText('选择要添加的模型');

    // 120 取到 - 1 已添加 = 119 行，一行都不许被截断
    expect(rows().length).toBe(119);
    expect(rows().some(r => r.getAttribute('data-model-id') === 'stub-model-119')).toBe(true);

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect(checkedRows()).toBe(119);
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(putBodies().length).toBe(1));
    expect(addedModelIds().length).toBe(119 + 1); // 存量 1 条 + 新增 119 条
    // 提示说的是真实取得条数（120），不是候选数（119）
    await waitFor(() => {
      expect(document.body.textContent).toContain('这次取到 120 个模型，已添加 119 个');
    });
  });
});

describe('T-126R f. 后端返回 code:0 + 空数组 ⇒ 「这家没有返回模型列表」', () => {
  it('只有一家候选提供商且它返回空列表：提示中性文案，不弹空对话框、不写配置', async () => {
    // 单家提供商 ⇒ 文案就是那句「这家没有返回模型列表」
    useSettingsStore.setState({ models: [STORE_MODELS[0]] } as never);
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ai/models/fetch-remote')) {
        return jsonOk({ code: 0, message: '该提供商未返回模型列表', data: { models: [] } });
      }
      return jsonOk({ code: 0, data: {} });
    });

    await renderPage();
    fireEvent.click(await fetchAllBtn());

    await waitFor(() => {
      expect(document.body.textContent).toContain('这家没有返回模型列表');
    });
    expect(screen.queryByText('选择要添加的模型')).toBeNull();
    expect(screen.queryAllByTestId('mm-picker-row').length).toBe(0);
    expect(putBodies().length).toBe(0);
    // 空列表不是失败：不许出现失败提示
    expect(document.body.textContent).not.toContain('获取模型列表失败');
  });
});
describe('T-216 g. 目录为空 ⇒ 端点地址留空、提示中性（不回退任何本地地址表）', () => {
  it('目录一家都没有 + 存量模型没存地址：地址框留空、不去请求、不落库、提示不带端点名', async () => {
    catalogMock.mockResolvedValue(catalogSnapshot([]));
    // 存量配置里没有 baseUrl：地址唯一可能的来源就是目录（本地 PRESET_TEMPLATES 已删）
    useSettingsStore.setState({
      models: [{ ...STORE_MODELS[0], baseUrl: '' }],
    } as never);

    await renderPage();
    fireEvent.click(await fetchAllBtn());

    await waitFor(() => {
      expect(document.body.textContent).toContain('拉取失败');
    });
    // 没地址就不猜一个去请求：一次 fetch-remote 都不许发
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).includes('/ai/models/fetch-remote')).length).toBe(0);
    // 不弹勾选对话框、不写配置
    expect(screen.queryByText('选择要添加的模型')).toBeNull();
    expect(putBodies().length).toBe(0);
    // 提示中性：不回显端点地址/接口路径
    const text = document.body.textContent || '';
    expect(text).not.toContain('https://');
    expect(text).not.toContain('/ai/models/fetch-remote');
  });

  it('T-369 共用弹层改从「编辑模型」打开：提供商弹窗里地址留空，不塞一家假供应商', async () => {
    catalogMock.mockResolvedValue(catalogSnapshot([]));
    // 存量模型没存地址：地址唯一可能的来源就是目录（本地表已删）
    useSettingsStore.setState({ models: [{ ...STORE_MODELS[0], baseUrl: '' }] } as never);
    await renderPage();

    fireEvent.click(await editEntryBtn());
    // T-386：编辑改在提供商弹窗里行内进行；地址框的值只能来自目录或存量配置
    const address = await screen.findByTestId('mm-baseurl') as HTMLInputElement;
    expect(address.value).toBe('');
    expect((document.body.textContent || '')).not.toContain('api.openai.com');
  });
});

describe('T-216 h. 目录只有 2 家 ⇒ 名字只来自这 2 家', () => {
  it('提供商下拉只读目录：目录给 2 家，下拉里就只有这 2 家', async () => {
    catalogMock.mockResolvedValue(catalogSnapshot(['openai', 'deepseek']));
    await renderPage();

    fireEvent.click(await editEntryBtn());
    // T-386：编辑在提供商弹窗里；提供商下拉只读目录
    const select = await screen.findByTestId('mm-provider');
    expect(select.textContent).toContain('OpenAI');
    await act(async () => {
      const trigger = (select.querySelector('.ant-select-selector')
        || select.firstElementChild
        || select) as HTMLElement;
      fireEvent.mouseDown(trigger);
    });
    await waitFor(() => {
      if (!document.querySelector('.ant-select-item-option')) throw new Error('下拉没展开');
    });
    const optionTexts = Array.from(document.querySelectorAll('.ant-select-item-option'))
      .map(el => (el.getAttribute('title') || el.textContent || '').trim())
      .filter(Boolean);
    expect(optionTexts.length).toBe(2);
    const joined = optionTexts.join(' ');
    expect(joined).toContain('OpenAI');
    expect(joined).toContain('DeepSeek');
    expect(joined).not.toContain('NVIDIA');
  });
});

describe('T-216 i. 展示名全部来自目录（改 mock 里的名字 ⇒ 界面跟着变）', () => {
  it('把目录里的 OpenAI 改名，勾选行与分组标题跟着改（证明名字没被本地表兜着）', async () => {
    const renamed = catalogSnapshot(['openai', 'deepseek']);
    renamed.providers = renamed.providers.map((p) => (p.id === 'openai' ? { ...p, name: '改名后的供应商甲' } : p));

    // 第一次：默认目录 ⇒ 行上写 OpenAI
    catalogMock.mockResolvedValue(catalogSnapshot(['openai', 'deepseek']));
    await openPicker();
    expect(within(rowFor('openai', 'o3-mini')).getByTestId('mm-picker-provider').textContent).toBe('OpenAI');
    cleanup();

    // 第二次：目录改名 ⇒ 同一行跟着改（本地表已删，没有第二份名字可用）
    catalogMock.mockResolvedValue(renamed);
    await openPicker();
    expect(within(rowFor('openai', 'o3-mini')).getByTestId('mm-picker-provider').textContent).toBe('改名后的供应商甲');
  });
});

describe('T-216 j. 新增条目的接口地址来自目录（本地地址表已删，改目录 ⇒ 落库地址跟着改）', () => {
  it('目录把 openai 地址换成别的值，落库的 baseUrl 就是目录那个，不是 api.openai.com', async () => {
    const snap = catalogSnapshot(['openai']);
    snap.providers = snap.providers.map((p) => ({
      ...p,
      baseUrl: 'https://catalog-only.example/v1',
      baseUrls: { api: 'https://catalog-only.example/v1' },
    }));
    catalogMock.mockResolvedValue(snap);
    // 存量配置里没有地址：唯一来源只剩目录
    useSettingsStore.setState({ models: [{ ...STORE_MODELS[0], baseUrl: '' }] } as never);

    await openPicker();
    clickRow('openai', 'gpt-4o-mini');
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(putBodies().length).toBe(1));
    const body = putBodies()[0];
    const byId = new Map(body.models.map((m: any) => [m.modelId, m]));
    expect((byId.get('gpt-4o-mini') as any).baseUrl).toBe('https://catalog-only.example/v1');
    expect((byId.get('gpt-4o-mini') as any).baseUrl).not.toBe('https://api.openai.com/v1');
  });
});