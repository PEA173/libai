// @vitest-environment jsdom
/**
 * T-369：模型配置页只留一个「添加模型」入口 —— 「连接提供商（货架）」。
 *
 * 用户原话「模型配置中有两个添加模型，只保留连接供应商这个」：
 * 顶栏原来那一排是 [+ 连接提供商(货架)] [手动添加…] [一键拉取模型] [一键修复]，
 * 现在中间那个被**彻底删除**（按钮 + 只服务它的 openCreate + 两处指向它的文案），
 * 共用弹层留着 —— 它同时是「编辑模型」的弹层（见 e）。
 *
 * 钉住六件事：
 *   a. 顶栏不再有那个按钮（DOM 层 role 查询为空、全页无该文案）
 *   b. 其余三个入口都在、都可用（连接提供商真的能开面板）
 *   c. 源码里该文案 0 命中（含空态与提示文案）
 *   d. 空态仍给出可执行的下一步，且写的是「连接提供商」
 *   e. 共用弹层仍能从「编辑模型」打开（这就是它被保留、没跟着按钮一起删的理由）
 *   f. 只剩货架之后的动作链没断：一键拉取在没有云端提供商时给中性提示
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import fs from 'node:fs';
import path from 'node:path';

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
import { useSettingsStore } from '@/stores/useSettingsStore';
import { catalogSnapshot } from '@/test/providerCatalogMock';

/** 被删掉的那个入口的文案：拼出来，好让 c 用例的源码扫描也把自己这份测试算进去 */
const REMOVED_LABEL = ['手动', '添加模型'].join('');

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

const fetchMock = vi.fn();
const jsonOk = (payload: any) => Promise.resolve({ ok: true, status: 200, json: async () => payload });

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

/** 「编辑模型」入口：图标按钮，没有文本，只能按图标类名找 */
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

const allButtonTexts = () => Array.from(document.querySelectorAll('button')).map(b => (b.textContent || '').trim());

beforeEach(() => {
  installMatchMedia();
  getMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  postMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('/ai/model-config')) return jsonOk({ code: 0 });
    return jsonOk({ code: 0, data: {} });
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  seedModels(STORE_MODELS);
});

afterEach(() => {
  vi.clearAllMocks();
  cleanup();
});

describe('T-369 a. 顶栏不再有第二个添加入口', () => {
  it('按 role 查不到那个按钮，整页也找不到这条文案', async () => {
    await renderPage();

    // 顶栏的另外三个还在，页面确实是渲染出来了（不是空页导致"查不到"）
    expect(screen.getByRole('button', { name: /一键拉取模型/ })).toBeInTheDocument();

    expect(screen.queryByRole('button', { name: new RegExp(REMOVED_LABEL) })).toBeNull();
    expect(allButtonTexts().some(t => t.includes(REMOVED_LABEL))).toBe(false);
    expect(document.body.textContent).not.toContain(REMOVED_LABEL);
  });
});

describe('T-369 b. 其余三个入口仍在且可用', () => {
  it('连接提供商 / 一键拉取模型 / 补齐缺失配置 三个按钮都在，且都没被禁用', async () => {
    await renderPage();

    const connect = screen.getByRole('button', { name: /连接提供商/ });
    const fetchAll = screen.getByRole('button', { name: /一键拉取模型/ });
    const repair = screen.getByRole('button', { name: /补齐缺失配置/ });

    for (const btn of [connect, fetchAll, repair]) {
      expect(btn).toBeInTheDocument();
      expect(btn).toBeEnabled();
    }
  });

  it('「连接提供商」点得动：真的打开提供商面板（不是假按钮）', async () => {
    await renderPage();
    expect(screen.queryByTestId('mm-tabs')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /连接提供商/ }));

    await waitFor(() => expect(screen.getByTestId('mm-tabs')).toBeInTheDocument());
  });
});

describe('T-369 c. 源码里该文案 0 命中', () => {
  it('ui-frontend/src 下的产品源码（不含测试）里搜不到这条文案', async () => {
    const root = path.resolve(__dirname, '../../../');
    const hits: string[] = [];

    const walk = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          if (entry.name === '__tests__' || entry.name === 'node_modules') continue;
          walk(full);
          continue;
        }
        if (!/\.(ts|tsx)$/.test(entry.name)) continue;
        if (/\.(test|spec)\.(ts|tsx)$/.test(entry.name)) continue;
        const text = fs.readFileSync(full, 'utf8');
        if (text.includes(REMOVED_LABEL)) hits.push(path.relative(root, full));
      }
    };
    walk(root);

    expect(hits).toEqual([]);
    // 反向确认扫描真的扫到了东西（否则"0 命中"可能只是路径错了）
    expect(fs.readFileSync(path.resolve(root, 'views/ai-tools/ModelConfig.tsx'), 'utf8'))
      .toContain('一键拉取模型');
  });
});

describe('T-369 d. 空态仍给出可执行的下一步', () => {
  it('一个模型都没有时：文案写「连接提供商」，下面还有那颗能点的按钮', async () => {
    seedModels([]);
    await renderPage();

    const text = document.body.textContent || '';
    expect(text).toContain('未找到匹配的模型或提供商');
    expect(text).toContain('连接提供商');
    // 空态不许再指向任何已被删掉的入口
    expect(text).not.toContain(REMOVED_LABEL);

    const startBtn = screen.getByRole('button', { name: /从精选货架连接提供商/ });
    expect(startBtn).toBeEnabled();
    fireEvent.click(startBtn);
    await waitFor(() => expect(screen.getByTestId('mm-tabs')).toBeInTheDocument());
  });
});

describe('T-369 e / T-386：编辑入口改成提供商弹窗里的行内行（不再有独立「编辑模型」弹窗）', () => {
  it('点模型行上的编辑图标 ⇒ 不开「编辑模型」弹窗，提供商弹窗打开并显示这一行', async () => {
    await renderPage();

    fireEvent.click(await editEntryBtn());

    // ① 独立弹窗彻底没了：没有任何弹窗标题叫「编辑模型」
    const titles = Array.from(document.querySelectorAll('.ant-modal-title'))
      .map(el => (el.textContent || '').trim());
    expect(titles).not.toContain('编辑模型');

    // ② 打开的是提供商弹窗（密钥与地址都在这里），并且带着这一条模型的行
    await waitFor(() => expect(screen.getByTestId('mm-root')).toBeInTheDocument());
    await waitFor(() => {
      const row = document.querySelector('[data-testid="mm-model-row"][data-row-config="cfg-openai"]');
      expect(row).not.toBeNull();
    });
  });
});

describe('T-369 f. 只剩货架之后，后续动作链没断', () => {
  it('没有云端提供商时点「一键拉取模型」：提示去「连接提供商」，不假装成功', async () => {
    seedModels([]);
    await renderPage();

    fireEvent.click(screen.getByRole('button', { name: /一键拉取模型/ }));

    await waitFor(() => {
      expect(document.body.textContent).toContain('连接提供商');
      expect(document.body.textContent).toContain('还没有已连接的云端提供商');
    });
    // 没有候选就一条都不许写配置
    expect(fetchMock.mock.calls.filter(c => String(c[0]).includes('/ai/model-config')).length).toBe(0);
  });
});
