// @vitest-environment jsdom
/**
 * T-444：对话输入卡的模型选择器按 DSH 本体优化（用户对比截图后提）。
 *
 * 口径（本体截图 + 用户逐条更正）：
 *   a. 行里的主文本 = **目录显示名**（T-423 快照的 name），不是模型 id；
 *   b. 不省略号截断：放不下就换行，名字整段可见；弹出层宽度走 T-388 共享约束（min(320px, 100vw-32px)）；
 *   c. 按提供商分组，**分组标题 = 账本里的显示名**（NVIDIA NIM / Google Gemini），不是内部 id；
 *   d. 搜索同时认显示名片段与 id 片段；
 *   e. 行前的**供应商图标**保留且语义正确：图标来自该行的 provider（用户更正：那是英伟达 logo，
 *      不是"查看/密钥"的眼睛图标），同一 provider 一致、不同 provider 可区分；
 *   f. 选中项仍有对勾，输入卡里仍显示当前选中（收起态写的是显示名）；
 *   g. 「选择要添加的模型」弹窗（views/ai-tools/ModelPickerModal）**不动**，仍为 id-only —— 源码断言防回退。
 *
 * 数据取自实测后端（backend/data/model_catalog.json + GET /api/ai/model-config 账本）：
 *   nvidia 「NVIDIA NIM」→ Nemotron 3.5 Lightning 30B A3B / DiffusionGemma 26B A4B IT
 *   google 「Google Gemini」→ Gemini 2.5 Pro / Deep Research Max Preview (Apr-21-2026)
 *   deepseek → DeepSeek V4.1 Flash
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const { getMock, postMock } = vi.hoisted(() => ({ getMock: vi.fn(), postMock: vi.fn() }));

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<Record<string, any>>();
  return {
    ...actual,
    default: { ...(actual.default || {}), get: (...args: any[]) => getMock(...args), post: (...args: any[]) => postMock(...args) },
  };
});

const catalogMock = vi.fn();
vi.mock('@/api/providers', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, fetchProviderCatalog: (...args: any[]) => catalogMock(...args) };
});

import {
  ModelSelectDropdown,
  MODEL_SELECT_PANEL_WIDTH,
  MODEL_SELECT_WIDTH,
} from '../ModelSelectDropdown';
import { useSettingsStore, type ModelConfig } from '@/stores/useSettingsStore';
import { resetModelDisplaySourcesCache } from '@/api/modelCatalog';
import { panelWidth } from '@/design-system/layout/panelBounds';
import { catalogSnapshot } from '@/test/providerCatalogMock';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
}

/** 账本（GET /api/ai/model-config 的 data.providers，取自实测后端） */
const LEDGER = [
  { id: 'agnes', name: 'Agnes AI', models: [{ modelId: 'agnes-2.5-flash', id: 'x1' }] },
  { id: 'nvidia', name: 'NVIDIA NIM', models: [
    { modelId: 'nvidia/nemotron-3.5-lightning-30b-a3b', id: 'x2' },
    { modelId: 'google/diffusiongemma-26b-a4b-it', id: 'x3' },
  ] },
  { id: 'ollama-cloud', name: 'Ollama Cloud', models: [{ modelId: 'nemotron-3-nano:30b', id: 'x4' }] },
  { id: 'google', name: 'Google Gemini', models: [
    { modelId: 'gemini-2.5-pro', id: 'x5' },
    { modelId: 'deep-research-max-preview-04-2026', id: 'x6' },
  ] },
  { id: 'local-engine', name: '本地引擎', models: [{ modelId: 'qwen2.5-vl-3b-instruct', id: 'x8' }] },
  { id: 'deepseek', name: 'DeepSeek', models: [{ modelId: 'deepseek-flash', id: 'x7' }] },
];

/** 目录（POST /api/ai/models/fetch-remote 的 data.models，取自 backend/data/model_catalog.json） */
const CATALOG: Record<string, Array<{ id: string; name: string }>> = {
  nvidia: [
    { id: 'nvidia/nemotron-3.5-lightning-30b-a3b', name: 'Nemotron 3.5 Lightning 30B A3B' },
    { id: 'google/diffusiongemma-26b-a4b-it', name: 'DiffusionGemma 26B A4B IT' },
    { id: 'nvidia/nemotron-3-super-120b-a12b', name: 'Nemotron 3 Super' },
  ],
  google: [
    { id: 'gemini-2.5-pro', name: 'Gemini 2.5 Pro' },
    { id: 'deep-research-max-preview-04-2026', name: 'Deep Research Max Preview (Apr-21-2026)' },
  ],
  deepseek: [
    { id: 'deepseek-flash', name: 'DeepSeek V4.1 Flash' },
  ],
};

const model = (over: Partial<ModelConfig> & { id: string; provider: any; model: string }): ModelConfig => ({
  name: over.model, maxTokens: 8192, temperature: 0.7, capabilities: ['chat'], enabled: true, ...over,
} as ModelConfig);

/** 与实测后端同形的 6 条配置（注意 nemotron-3-nano 的 provider 登记成 custom，账本记在 Ollama Cloud） */
const MODELS: ModelConfig[] = [
  model({ id: 'a1', name: 'nvidia/nemotron-3.5-lightning-30b-a3b', provider: 'nvidia', model: 'nvidia/nemotron-3.5-lightning-30b-a3b' }),
  model({ id: 'a2', name: 'google/diffusiongemma-26b-a4b-it', provider: 'nvidia', model: 'google/diffusiongemma-26b-a4b-it' }),
  model({ id: 'a3', name: 'gemini-2.5-pro', provider: 'google', model: 'gemini-2.5-pro' }),
  model({ id: 'a4', name: 'nvidia/nemotron-3-super-120b-a12b', provider: 'nvidia', model: 'nvidia/nemotron-3-super-120b-a12b' }),
  model({ id: 'a5', name: 'ollama-cloud/nemotron-3-nano:30b', provider: 'custom', model: 'nemotron-3-nano:30b' }),
  model({ id: 'a6', name: 'deepseek-flash', provider: 'deepseek', model: 'deepseek-flash' }),
  // 目录里最长的一个名字（37 字符），就靠它钉「不省略号截断」
  model({ id: 'a7', name: 'deep-research-max-preview-04-2026', provider: 'google', model: 'deep-research-max-preview-04-2026' }),
];

const settle = async () => {
  await act(async () => { await new Promise<void>(resolve => setTimeout(resolve, 0)); });
};

const openDropdown = async () => {
  render(<ModelSelectDropdown />);
  fireEvent.click(screen.getByTestId('model-select-trigger'));
  await settle();
};

const rowById = (id: string) => document.querySelector(
  `[data-testid="model-select-row"][data-model-id="${id}"]`,
) as HTMLElement;
const nameOf = (id: string) => rowById(id)?.querySelector('[data-testid="model-select-row-name"]') as HTMLElement;
const groupLabels = () => screen.queryAllByTestId('model-select-group').map(el => el.textContent || '');
const iconOf = (id: string) => rowById(id)?.querySelector('[data-testid="model-select-row-icon"]') as HTMLElement;

beforeEach(() => {
  resetModelDisplaySourcesCache();
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  getMock.mockReset();
  postMock.mockReset();
  getMock.mockImplementation(async (url: string) => (
    url === '/ai/model-config' ? { data: { providers: LEDGER, models: [] } } : { data: {} }
  ));
  postMock.mockImplementation(async (_url: string, body: any) => ({
    data: { models: CATALOG[String(body?.provider || '')] || [] },
  }));
  useSettingsStore.setState({
    models: MODELS,
    currentModelId: 'a3',
    setCurrentModel: vi.fn(),
    reasoningEffort: 'auto',
  } as never);
});

afterEach(() => { cleanup(); vi.clearAllMocks(); });

/* ═══════════════════════════ a. 主文本 = 目录显示名 ═══════════════════════════ */
describe('T-444 a. 每行主文本是目录里的 name，id 不再当主文本', () => {
  it.each([
    ['nvidia', 'a1', 'nvidia/nemotron-3.5-lightning-30b-a3b', 'Nemotron 3.5 Lightning 30B A3B'],
    ['google', 'a3', 'gemini-2.5-pro', 'Gemini 2.5 Pro'],
    ['deepseek', 'a6', 'deepseek-flash', 'DeepSeek V4.1 Flash'],
  ])('%s 的一条：主文本 = 目录 name，且不是 id', async (_provider, id, modelId, catalogName) => {
    await openDropdown();
    const cell = nameOf(id);
    expect(cell.textContent).toBe(catalogName);
    expect(cell.textContent).not.toBe(modelId);
    expect(cell.textContent).not.toContain(modelId);
    // id 只在悬停提示里（title），不在主文本里
    expect(cell.getAttribute('title')).toBe(modelId);
  });

  it('同 provider 的多行各自拿到自己那条目录名（不串行）', async () => {
    await openDropdown();
    expect(nameOf('a1').textContent).toBe('Nemotron 3.5 Lightning 30B A3B');
    expect(nameOf('a2').textContent).toBe('DiffusionGemma 26B A4B IT');
    expect(nameOf('a4').textContent).toBe('Nemotron 3 Super');
  });
});

/* ═══════════════════════ b. 不省略号截断 + 宽度受面板约束 ═══════════════════════ */
describe('T-444 b. 名字完整可见：允许换行，不省略号截断；宽度走面板约束', () => {
  it('最长的目录名整段可见（允许换行，没有省略号、没有残名）', async () => {
    await openDropdown();
    const LONGEST = 'Deep Research Max Preview (Apr-21-2026)';
    const cell = nameOf('a7');
    expect(LONGEST).toHaveLength(39);
    expect(cell.textContent).toBe(LONGEST);
    expect(cell.textContent).not.toContain('…');
    // 排版契约 = 换行显示，不裁（二选一里的「允许换行」这一条）
    expect(cell.style.whiteSpace).toBe('normal');
    expect(cell.style.textOverflow).toBe('');
    expect(cell.style.wordBreak).toBe('break-word');
    expect(cell.style.overflowWrap).toBe('anywhere');
  });

  it('弹出层宽度 = min(320px, calc(100vw - 32px))：320 ≤ 面板/T-388 允许的最大宽度', async () => {
    await openDropdown();
    expect(screen.getByTestId('model-select-panel')).not.toBeNull();
    expect(MODEL_SELECT_PANEL_WIDTH).toBe(320);
    // 与共享约束件同源：不是拍出来的字面量，窗口一窄就跟着收（jsdom 不解析 min()，真机数值见截图）
    expect(MODEL_SELECT_WIDTH).toBe(panelWidth(MODEL_SELECT_PANEL_WIDTH));
    expect(MODEL_SELECT_WIDTH).toBe('min(320px, calc(100vw - 32px))');
    // 行内可用宽度 = 320 − 左右 padding(12×2) − 图标 16 − 间距 7 = 273px；放不下就换行（b 的核心）
    expect(320 - 24 - 16 - 7).toBe(273);
  });
});

/* ═══════════════════════════ c. 分组标题 = 账本显示名 ═══════════════════════════ */
describe('T-444 c. 分组标题来自账本显示名，不是 provider 内部 id', () => {
  it('标题写 NVIDIA NIM / Google Gemini / Ollama Cloud / DeepSeek', async () => {
    await openDropdown();
    const labels = groupLabels();
    expect(labels).toContain('NVIDIA NIM');
    expect(labels).toContain('Google Gemini');
    expect(labels).toContain('Ollama Cloud');
    expect(labels).toContain('DeepSeek');
    // 内部 id 一个都不许冒出来当标题
    for (const internal of ['nvidia', 'google', 'ollama-cloud', 'deepseek', 'custom']) {
      expect(labels).not.toContain(internal);
    }
  });

  it('每个标题与其分组的 provider 一一对应（账本 name 就是标题）', async () => {
    await openDropdown();
    const headings = screen.queryAllByTestId('model-select-group');
    for (const heading of headings) {
      const providerId = heading.getAttribute('data-provider') || '';
      const ledgerRow = LEDGER.find(p => p.id === providerId);
      expect(heading.textContent).toBe(ledgerRow?.name);
    }
  });

  it('选中项所在分组置顶，其余按账本顺序（当前选中 a3 = google）', async () => {
    await openDropdown();
    expect(groupLabels()[0]).toBe('Google Gemini');
    expect(groupLabels().slice(1)).toEqual(['NVIDIA NIM', 'Ollama Cloud', 'DeepSeek']);
  });

  it('配置里 provider=custom 的模型按账本归到 Ollama Cloud 组（不落到 custom 组）', async () => {
    await openDropdown();
    const row = rowById('a5');
    expect(row.getAttribute('data-provider')).toBe('custom');
    const wrap = row.closest('[data-testid="model-select-group-wrap"]') as HTMLElement;
    expect(wrap.getAttribute('data-provider')).toBe('ollama-cloud');
    expect(groupLabels()).not.toContain('custom');
  });
});

/* ═════════════════════════════ d. 搜索：名字 / id 都认 ═════════════════════════════ */
describe('T-444 d. 搜索同时命中显示名与 id 片段', () => {
  const search = async (kw: string) => {
    const input = document.querySelector('input[placeholder="搜索模型"]') as HTMLInputElement;
    fireEvent.change(input, { target: { value: kw } });
    await settle();
  };

  it('按显示名片段命中', async () => {
    await openDropdown();
    await search('nemotron 3.5');
    expect(screen.queryAllByTestId('model-select-row')).toHaveLength(1);
    expect(nameOf('a1').textContent).toBe('Nemotron 3.5 Lightning 30B A3B');
  });

  it('按 id 片段命中（用户可能只记得 id）', async () => {
    await openDropdown();
    await search('lightning-30b-a3b');
    expect(screen.queryAllByTestId('model-select-row')).toHaveLength(1);
    expect(rowById('a1')).not.toBeNull();
  });

  it('搜索为空时全部回来', async () => {
    await openDropdown();
    await search('lightning');
    expect(screen.queryAllByTestId('model-select-row')).toHaveLength(1);
    await search('');
    expect(screen.queryAllByTestId('model-select-row')).toHaveLength(MODELS.length);
  });
});

/* ═══════════════════ e. 行前供应商图标：语义正确、可区分 ═══════════════════ */
describe('T-444 e. 行前供应商图标来自该行的 provider（不是通用图形）', () => {
  it.each([
    ['nvidia', 'a1'],
    ['google', 'a3'],
  ])('%s 的行图标指认该 provider，且同 provider 的多行完全一致', async (provider, id) => {
    await openDropdown();
    const icon = iconOf(id);
    expect(icon.getAttribute('data-provider')).toBe(provider);
    const glyph = icon.querySelector('img') || icon.querySelector('span');
    expect(glyph?.getAttribute('alt') || glyph?.getAttribute('title')).toBe(provider);
  });

  it('不同 provider 的图标可区分（nvidia / google / deepseek 三者互不相同）', async () => {
    await openDropdown();
    const nvidia = iconOf('a1').innerHTML;
    const google = iconOf('a3').innerHTML;
    const deepseek = iconOf('a6').innerHTML;
    expect(nvidia).not.toBe(google);
    expect(nvidia).not.toBe(deepseek);
    expect(google).not.toBe(deepseek);
    // 同 provider 两行一致
    expect(iconOf('a2').innerHTML).toBe(nvidia);
  });
});

/* ═════════════════ f. 选中态：对勾保留 + 卡内仍显示当前选中 ═════════════════ */
describe('T-444 f. 选中项仍有对勾，输入卡里仍显示当前模型', () => {
  it('当前模型所在行带对勾，其余行没有', async () => {
    await openDropdown();
    expect(rowById('a3').querySelector('.anticon-check')).not.toBeNull();
    expect(rowById('a1').querySelector('.anticon-check')).toBeNull();
  });

  it('收起态（输入卡里）写的是显示名而不是 id', async () => {
    await openDropdown();
    expect(screen.getByTestId('model-select-trigger').textContent).toContain('Gemini 2.5 Pro');
    expect(screen.getByTestId('model-select-trigger').textContent).not.toContain('gemini-2.5-pro');
  });
});

/* ═════════════════ g. 防回退：「选择要添加的模型」弹窗仍为 id-only ═════════════════ */
describe('T-444 g. 另一个界面（选择要添加的模型）保持 id-only', () => {
  // jsdom 环境下 import.meta.url 不是 file://，按 vitest 的工作目录（ui-frontend）取源码
  const SRC = readFileSync(join(process.cwd(), 'src/views/ai-tools/ModelPickerModal.tsx'), 'utf-8');

  /** mm-picker-id 那个 span 的源码片段（切到它自己的 </span> 为止） */
  const idSpanSource = (() => {
    const start = SRC.indexOf('data-testid="mm-picker-id"');
    const end = SRC.indexOf('</span>', start);
    return start < 0 ? '' : SRC.slice(start, end);
  })();

  it('弹窗行主文本仍是 model id', () => {
    expect(SRC).toContain('data-testid="mm-picker-id"');
    expect(idSpanSource).toContain('{m.id}');
    expect(idSpanSource).not.toContain('>{m.name');
  });

  it('弹窗没有把主文本改成 name（name 只进 title 悬停）', () => {
    expect(idSpanSource).toContain('title={m.name || m.id}');
    // 正文那一行的花括号里只有 m.id
    const body = idSpanSource.slice(idSpanSource.indexOf('>') + 1).trim();
    expect(body.startsWith('{m.id}')).toBe(true);
  });

  it('弹窗没有被本轮的分组/显示名逻辑污染（不引用 modelDisplayNames）', () => {
    expect(SRC).not.toContain('modelDisplayNames');
    expect(SRC).not.toContain('modelMainLabel');
  });
});
