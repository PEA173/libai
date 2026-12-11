// @vitest-environment jsdom
/**
 * T-381：「全网 GGUF 模型检索」的关键词高亮与结果可判断性。
 *
 * 用户原话：「目前大部分是模糊搜索，且没有关键字符高亮显示」。
 * 这里钉住前端这一半：命中词各自一个 span（DOM 断言）、非命中文字一字不改、
 * 第三方仓库名里的 <script> 只当文字显示、大小写不敏感但保留原文、空态中性不撒谎。
 * 后端的分词/排序/放宽在 backend/tests/test_gguf_search_relevance_t381.py 里断言。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, fireEvent, waitFor, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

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

import { App } from 'antd';
import {
  HighlightedText,
  splitSearchTerms,
  highlightSegments,
  parseGgufQuant,
} from '../modelConfigHelpers';
import { GgufSearchCard } from '../localModelPanels';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { catalogSnapshot } from '@/test/providerCatalogMock';
import {
  GGUF_SEARCH_EMPTY,
  GGUF_SEARCH_EMPTY_HINT,
  GGUF_SEARCH_RELAXED,
  GGUF_SEARCH_RELAXED_EMPTY,
} from '@/design-system/copy/plainCopy';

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

const SEARCH_PLACEHOLDER = '输入模型关键词，如 gemma、qwen、llama...';

/** 一条 HF 结果：名字里带查询词，作者/简介也可能带 */
const hitRow = (over: Record<string, any> = {}) => ({
  repo_id: 'Qwen/Qwen2.5-3B-Instruct-GGUF',
  name: 'Qwen2.5-3B-Instruct-GGUF',
  author: 'Qwen',
  description: 'Qwen 3B instruct 量化版',
  provider: 'Hugging Face',
  url: 'https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF',
  downloads: 1200,
  likes: 34,
  match_score: 85,
  matches: [{ field: 'name', terms: ['qwen'] }],
  gguf_files: [{ filename: 'qwen2.5-3b-instruct-q4_k_m.gguf', size_gb: 2.1, is_recommended: true, suitability: { can_run: true } }],
  ...over,
});

const jsonOk = (payload: any) => Promise.resolve({ ok: true, status: 200, json: async () => payload });
const fetchMock = vi.fn();

const settle = async () => {
  await act(async () => {
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
  });
};

const seedModels = () => {
  useSettingsStore.setState({
    theme: 'light',
    models: [],
    currentModelId: null,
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

/**
 * 2026-12-11：这块从「模型配置」迁到「本地推理引擎」，测试改成直接渲染该面板。
 * 断言仍然只针对面板本身（高亮 / 结果可判断 / 空态），不依赖宿主页面。
 */
const renderPage = async () => {
  const view = render(<App><GgufSearchCard /></App>);
  await settle();
  return view;
};

const searchInput = () => document.querySelector('input[placeholder="' + SEARCH_PLACEHOLDER + '"]') as HTMLInputElement;

const runSearch = async (query: string) => {
  const input = searchInput();
  expect(input).not.toBeNull();
  fireEvent.change(input, { target: { value: query } });
  const button = Array.from(document.querySelectorAll('button')).find(
    (btn) => (btn.textContent || '').includes('检索'),
  ) as HTMLButtonElement | undefined;
  expect(button).toBeTruthy();
  fireEvent.click(button!);
  await settle();
};

const searchResponse = (payload: Record<string, any>) => ({
  code: 0,
  success: true,
  data: [],
  relaxed: false,
  terms: [],
  ...payload,
});

beforeEach(() => {
  installMatchMedia();
  getMock.mockReset().mockResolvedValue({ code: 0, data: [] });
  postMock.mockReset().mockImplementation(async () => ({ code: 0, data: [] }));
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('/ai/model-config')) return jsonOk({ code: 0 });
    return jsonOk({ code: 0, data: {} });
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  seedModels();
  window.localStorage.clear();
});

afterEach(() => {
  vi.clearAllMocks();
  cleanup();
});

/* ── 纯函数：分词 / 分段 / 量化解析 ─────────────────────────────── */
describe('T-381 0 · 高亮分词的纯函数', () => {
  it('按空白切词、去空、去重、小写', () => {
    expect(splitSearchTerms('qwen 3b gguf')).toEqual(['qwen', '3b', 'gguf']);
    expect(splitSearchTerms('  QWEN   Qwen ')).toEqual(['qwen']);
    expect(splitSearchTerms('')).toEqual([]);
  });

  it('分段：命中段与非命中段拼回去等于原文，大小写保持原文', () => {
    const segments = highlightSegments('Qwen2.5-3B', ['qwen', '3b']);
    expect(segments.map((s) => s.text).join('')).toBe('Qwen2.5-3B');
    expect(segments.filter((s) => s.hit).map((s) => s.text)).toEqual(['Qwen', '3B']);
  });

  it('分段：重叠的词合并成一段，不重复渲染', () => {
    const segments = highlightSegments('qwen3', ['qwen', 'qwen3']);
    expect(segments.filter((s) => s.hit).map((s) => s.text)).toEqual(['qwen3']);
  });

  it('量化规格能从名字/文件名解析出来，解析不出返回空串（不编）', () => {
    expect(parseGgufQuant('qwen2.5-3b-instruct-q4_k_m.gguf')).toBe('Q4_K_M');
    expect(parseGgufQuant('Qwen3-4B-GGUF')).toBe('');
    expect(parseGgufQuant('gemma-3-4b-it-Q8_0.gguf')).toBe('Q8_0');
  });
});

describe('T-381 f · 命中词在自己的 span 里，非命中文字不变', () => {
  it('名字/作者/简介的命中词各自成段，其余文字原样', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({ data: [hitRow()], terms: ['qwen'] });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('qwen');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-result-name"]')).not.toBeNull());
    const nameCell = document.querySelector('[data-testid="gguf-result-name"]') as HTMLElement;

    // 文字一字不改
    expect(nameCell.textContent).toBe('Qwen2.5-3B-Instruct-GGUF');
    // 命中词单独成段
    const hits = Array.from(nameCell.querySelectorAll('[data-hit="1"]')).map((el) => el.textContent);
    expect(hits).toEqual(['Qwen']);
    const missText = Array.from(nameCell.querySelectorAll('[data-hit="0"]'))
      .map((el) => el.textContent).join('');
    expect(missText).toBe('2.5-3B-Instruct-GGUF');

    // 作者/简介同样高亮
    const meta = document.querySelector('[data-testid="gguf-result-meta"]') as HTMLElement;
    expect(meta).not.toBeNull();
    const metaHits = Array.from(meta.querySelectorAll('[data-hit="1"]')).map((el) => el.textContent);
    expect(metaHits).toContain('Qwen');
    expect(meta.textContent).toContain('作者：');
    expect(meta.textContent).toContain('Qwen 3B instruct 量化版');
  });

  it('后端没带 terms 时，按用户查询词自己切（不会整块不高亮）', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({ data: [hitRow()] });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('QWEN');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-result-name"]')).not.toBeNull());
    const hits = Array.from(document.querySelectorAll('[data-testid="gguf-result-name"] [data-hit="1"]'))
      .map((el) => el.textContent);
    expect(hits).toContain('Qwen');
  });
});

describe('T-381 g · 第三方仓库名里的脚本只当文字显示', () => {
  it('名字含 <script> 时不产生脚本节点，按文本显示', async () => {
    const dangerous = '<script>window.__t381_xss = 1</script>Qwen3-GGUF';
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({
          data: [hitRow({ name: dangerous, repo_id: 'evil/' + dangerous, description: '<img src=x onerror=alert(1)>qwen' })],
          terms: ['qwen'],
        });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('qwen');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-result-name"]')).not.toBeNull());
    const nameCell = document.querySelector('[data-testid="gguf-result-name"]') as HTMLElement;
    expect(nameCell.textContent).toBe(dangerous);
    expect(nameCell.querySelectorAll('script')).toHaveLength(0);
    expect(nameCell.querySelectorAll('img')).toHaveLength(0);
    expect(document.querySelector('script[src]')).toBeNull();
    expect((window as any).__t381_xss).toBeUndefined();

    const meta = document.querySelector('[data-testid="gguf-result-meta"]') as HTMLElement;
    expect(meta.querySelectorAll('img')).toHaveLength(0);
    expect(meta.textContent).toContain('<img src=x onerror=alert(1)>');
  });
});

describe('T-381 h · 大小写不敏感，但显示保持原文', () => {
  it('查 QWEN 命中 Qwen2.5，显示仍是 Qwen2.5', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({
          data: [hitRow({ name: 'Qwen2.5-7B-Instruct-GGUF', repo_id: 'Qwen/Qwen2.5-7B-Instruct-GGUF' })],
          terms: ['qwen'],
        });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('QWEN');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-result-name"]')).not.toBeNull());
    const nameCell = document.querySelector('[data-testid="gguf-result-name"]') as HTMLElement;
    expect(nameCell.textContent).toBe('Qwen2.5-7B-Instruct-GGUF');
    expect(nameCell.textContent).not.toContain('QWEN');
    expect(nameCell.querySelector('[data-hit="1"]')!.textContent).toBe('Qwen');
  });
});

describe('T-381 i · 空态中性，放宽要说清楚', () => {
  it('无结果：给中性文案 + 备选关键词', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({ data: [] });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('zzz-not-a-model');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-search-empty"]')).not.toBeNull());
    const empty = document.querySelector('[data-testid="gguf-search-empty"]') as HTMLElement;
    expect(empty.textContent).toContain(GGUF_SEARCH_EMPTY);
    expect(empty.textContent).toContain(GGUF_SEARCH_EMPTY_HINT);
    expect(empty.textContent).not.toContain('未找到相关 GGUF 模型');
  });

  it('放宽过仍无结果：不撒谎说「就是没有」', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({ data: [], relaxed: true });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('zzz-not-a-model');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-search-empty"]')).not.toBeNull());
    const empty = document.querySelector('[data-testid="gguf-search-empty"]') as HTMLElement;
    expect(empty.textContent).toContain(GGUF_SEARCH_RELAXED_EMPTY);
    expect(empty.textContent).not.toContain(GGUF_SEARCH_EMPTY_HINT);
  });

  it('有结果但已放宽：结果上方摆明「部分只命中一个词」', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({ data: [hitRow()], terms: ['qwen'], relaxed: true });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('qwen 3b');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-search-relaxed"]')).not.toBeNull());
    expect(document.querySelector('[data-testid="gguf-search-relaxed"]')!.textContent).toContain(GGUF_SEARCH_RELAXED);
  });
});

describe('T-381 9 · 结果可判断：来源 / 星标 / 参数量 / 量化', () => {
  it('一条结果里看得到来源、星标、同名规格与量化', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/ollama/remote-search')) {
        return searchResponse({ data: [hitRow()], terms: ['qwen'] });
      }
      return { code: 0, data: [] };
    });

    await renderPage();
    await runSearch('qwen');

    await waitFor(() => expect(document.querySelector('[data-testid="gguf-result-name"]')).not.toBeNull());
    const text = document.body.textContent || '';
    expect(text).toContain('Hugging Face');
    expect(text).toContain('星标');
    expect(text).toContain('Q4_K_M');
    expect(text).toContain('3B');
  });
});

describe('T-381 · HighlightedText 独立渲染（不依赖整页）', () => {
  it('命中词成 span，非命中为纯文本', () => {
    const { container } = render(<HighlightedText text="Qwen2.5-3B" terms={['qwen']} />);
    expect(container.textContent).toBe('Qwen2.5-3B');
    expect(container.querySelectorAll('[data-hit="1"]')).toHaveLength(1);
  });

  it('空文本不渲染任何东西', () => {
    const { container } = render(<HighlightedText text="" terms={['qwen']} />);
    expect(container.textContent).toBe('');
  });
});
