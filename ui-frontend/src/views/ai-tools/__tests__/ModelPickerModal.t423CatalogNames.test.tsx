// @vitest-environment jsdom
/**
 * T-423：选择弹窗里的**名称与条数来自 DSH 内置目录**（用户原话：要和 DSH 一样）。
 *
 * 数据形状就是后端 `POST /api/ai/models/fetch-remote` 命中内置目录之后的返回：
 * `{code:0, data:{count, adapter:'catalog', models:[{id, name, context_length, max_output_tokens}]}}`。
 * ModelConfig 把 `id/name` 原样交给弹窗（T-422 的口径：行写 id、全名放 title 悬停），
 * 所以「名称来自目录」这件事在弹窗这一层就能钉死：title 必须等于目录全名，且不该等于 id。
 *
 * 期望值取自 backend/data/model_catalog.json（DSH 0.2.1-rc.3 / pi-ai 1.1.0 的真实条目）：
 *   deepseek → deepseek-flash「DeepSeek V4.1 Flash」、deepseek-v4-pro「DeepSeek V4 Pro」
 *   cerebras → gpt-oss-120b「GPT OSS 120B」、qwen-3.8-27b「Qwen3.8 27B」
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import ModelPickerModal from '../ModelPickerModal';
import type { ModelPickerItem } from '../ModelPickerModal';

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

/** 后端目录口径的一条 → 弹窗候选（ModelConfig 的转换只有这几个字段） */
interface CatalogEntry { id: string; name: string; contextWindow: number | null; maxOutput: number | null }

const CATALOG: Record<string, { providerName: string; rows: CatalogEntry[] }> = {
  deepseek: {
    providerName: 'DeepSeek',
    rows: [
      { id: 'deepseek-flash', name: 'DeepSeek V4.1 Flash', contextWindow: 1000000, maxOutput: 384000 },
      { id: 'deepseek-v4-pro', name: 'DeepSeek V4 Pro', contextWindow: 1000000, maxOutput: 384000 },
    ],
  },
  cerebras: {
    providerName: 'Cerebras',
    rows: [
      { id: 'gpt-oss-120b', name: 'GPT OSS 120B', contextWindow: 131072, maxOutput: 40960 },
      { id: 'qwen-3.8-27b', name: 'Qwen3.8 27B', contextWindow: 131072, maxOutput: 40960 },
    ],
  },
};

const itemsOf = (provider: keyof typeof CATALOG): ModelPickerItem[] =>
  CATALOG[provider].rows.map(row => ({
    id: row.id,
    name: row.name,
    uid: `${provider}::${row.id}`,
    provider,
    providerName: CATALOG[provider].providerName,
  }));

const open = (models: ModelPickerItem[]) => render(
  <ModelPickerModal open models={models} onCancel={() => {}} onConfirm={() => {}} />,
);

const rows = () => screen.queryAllByTestId('mm-picker-row');
const idCells = () => screen.queryAllByTestId('mm-picker-id');

beforeEach(() => { installMatchMedia(); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('T-423 f. 弹窗条数 = 目录条数', () => {
  it('deepseek：目录 2 条就渲染 2 行，顺序与目录一致', () => {
    open(itemsOf('deepseek'));
    const rendered = rows().map(r => r.getAttribute('data-model-id'));
    expect(rendered).toEqual(CATALOG.deepseek.rows.map(r => r.id));
    expect(rendered).toHaveLength(CATALOG.deepseek.rows.length);
  });

  it('cerebras：目录 2 条就渲染 2 行（条数不靠灰行/占位凑）', () => {
    open(itemsOf('cerebras'));
    expect(rows()).toHaveLength(CATALOG.cerebras.rows.length);
    expect(rows().map(r => r.getAttribute('data-model-id')))
      .toEqual(CATALOG.cerebras.rows.map(r => r.id));
  });
});

describe('T-423 f. 弹窗名称 = 目录名称（不是拿 id 顶替）', () => {
  it('每行 title 是目录全名，且与该行的 id 不同', () => {
    open(itemsOf('deepseek'));
    const titles = idCells().map(cell => cell.getAttribute('title'));
    expect(titles).toEqual(CATALOG.deepseek.rows.map(r => r.name));
    expect(titles).not.toEqual(CATALOG.deepseek.rows.map(r => r.id));
    expect(titles[0]).toBe('DeepSeek V4.1 Flash');
  });

  it('搜索按目录全名命中的是该模型（名称参与检索）', () => {
    open(itemsOf('deepseek'));
    fireEvent.change(screen.getByTestId('mm-picker-search'), { target: { value: 'V4.1 Flash' } });
    expect(rows().map(r => r.getAttribute('data-model-id'))).toEqual(['deepseek-flash']);
  });
});
