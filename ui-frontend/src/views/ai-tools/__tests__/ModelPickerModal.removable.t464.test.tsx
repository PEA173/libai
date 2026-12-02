// @vitest-environment jsdom
/**
 * T-464 a / b / c / f：**已添加的模型必须能取消勾选**（用户直接提出）。
 *
 * 现场（用户截图）：候选里 gemini-2.5-pro 已勾选 + 行尾「已添加」，但灰掉不可点 ——
 * 用户原话「已添加的模型无法取消勾选」。
 *
 * 口径（T-464 改契约，旧 → 新）：
 *   · 旧（T-457）：已添加 = 勾选 + disabled（"本弹窗是添加语义，取消勾选会被误读成删除"）；
 *   · 新（本文件）：已添加 = 勾选 + 可点；取消勾选 ⇒ 行灰掉加删除线 + 标签转「待移除」，
 *     但**不等于立刻删**：真正落库要等用户点保存（ModelManagerModal）并确认一次。
 *
 * 本文件钉：
 *   a. 已添加项可点击（不再 disabled）+ 取消勾选后出现「待移除」标记（DOM 断言）；
 *   b. 再勾回来 ⇒ 标记消失、不产生移除（断言）；
 *   c. 底部按钮文案三态：只有新增 / 只有移除 / 两者都有（参数化 3 例）；
 *   f. 全选不影响已添加项（已添加的仍勾选、不产生移除）；
 *   e-2. 刷新后（existingIds 里不再有它）候选里它变回「未添加」。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, within, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import ModelPickerModal from '../ModelPickerModal';
import type { ModelPickerItem } from '../ModelPickerModal';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    }),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {} unobserve() {} disconnect() {}
  };
}

const ADDED = ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-3.8-flash'];
const FRESH = ['deep-research-preview-04-2026', 'gemini-2.5-flash-lite'];
const CANDIDATES: ModelPickerItem[] = [...ADDED, ...FRESH].map(id => ({ id, name: id }));

const rows = () => screen.getAllByTestId('mm-picker-row');
const rowFor = (id: string) => {
  const row = rows().find(r => r.getAttribute('data-model-id') === id);
  if (!row) throw new Error('没有这一行: ' + id);
  return row;
};
const boxOf = (id: string) => within(rowFor(id)).getByRole('checkbox') as HTMLInputElement;
const addBtn = () => screen.getByTestId('mm-picker-add');

const openPicker = (existingIds: string[] = ADDED, onConfirm = vi.fn()) => {
  render(
    <ModelPickerModal
      open
      models={CANDIDATES}
      existingIds={existingIds}
      onCancel={() => {}}
      onConfirm={onConfirm}
    />,
  );
  return onConfirm;
};

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('T-464 a. 已添加项可点击；取消勾选后出现「待移除」标记', () => {
  it('三条已添加项都不再 disabled，且默认勾着', () => {
    openPicker();
    for (const id of ADDED) {
      expect(boxOf(id)).not.toBeDisabled();
      expect(boxOf(id).checked).toBe(true);
      expect(rowFor(id).getAttribute('data-removed')).toBe('false');
    }
  });

  it('点一条已添加项 ⇒ 取消勾选 + 行标「待移除」+ 行内 id 加删除线（DOM 断言）', () => {
    openPicker();

    fireEvent.click(boxOf('gemini-2.5-pro'));

    const row = rowFor('gemini-2.5-pro');
    expect(boxOf('gemini-2.5-pro').checked).toBe(false);
    expect(row.getAttribute('data-removed')).toBe('true');
    // 标签从「已添加」转成「待移除」
    expect(within(row).queryByTestId('mm-picker-added')).toBeNull();
    expect(within(row).getByTestId('mm-picker-removed').textContent).toBe('待移除');
    // 行变灰 + 删除线（不是只换个字）
    const idEl = within(row).getByTestId('mm-picker-id') as HTMLElement;
    expect(idEl.style.textDecoration).toBe('line-through');
    expect((row as HTMLElement).style.opacity).toBe('0.55');
    // 别的已添加行不受牵连
    expect(rowFor('gemini-2.5-flash').getAttribute('data-removed')).toBe('false');
  });

  it('「已添加」标签保留（说明现在已连接），只是不再禁用', () => {
    openPicker();
    expect(within(rowFor('gemini-2.5-flash')).getByTestId('mm-picker-added').textContent).toBe('已添加');
    expect(boxOf('gemini-2.5-flash')).not.toBeDisabled();
  });
});

describe('T-464 b. 再勾回来 ⇒ 标记消失、不产生移除', () => {
  it('取消勾选再勾回来：data-removed 回到 false、待移除标记消失、移除计数归零', () => {
    const onConfirm = openPicker();

    fireEvent.click(boxOf('gemini-2.5-pro'));
    expect(rowFor('gemini-2.5-pro').getAttribute('data-removed')).toBe('true');

    fireEvent.click(boxOf('gemini-2.5-pro'));

    const row = rowFor('gemini-2.5-pro');
    expect(boxOf('gemini-2.5-pro').checked).toBe(true);
    expect(row.getAttribute('data-removed')).toBe('false');
    expect(within(row).queryByTestId('mm-picker-removed')).toBeNull();
    expect(within(row).getByTestId('mm-picker-added').textContent).toBe('已添加');
    // 没有任何改动 ⇒ 按钮回到禁用，也就交不出「移除」
    expect(addBtn().getAttribute('data-remove-count')).toBe('0');
    expect(addBtn()).toBeDisabled();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('勾一个新项后确认：第一个参数是新项，第二个参数（待移除）为空', () => {
    const onConfirm = openPicker();
    fireEvent.click(boxOf('gemini-2.5-pro'));
    fireEvent.click(boxOf('gemini-2.5-pro'));
    fireEvent.click(boxOf('gemini-2.5-flash-lite'));

    fireEvent.click(addBtn());

    const [added, removed] = onConfirm.mock.calls[0] as [ModelPickerItem[], ModelPickerItem[]];
    expect(added.map(m => m.id)).toEqual(['gemini-2.5-flash-lite']);
    expect(removed).toEqual([]);
  });
});

describe('T-464 c. 底部按钮文案三态（参数化 3 例）', () => {
  const cases: Array<{ name: string; add: string[]; remove: string[]; label: string }> = [
    { name: '只有新增', add: [FRESH[0], FRESH[1]], remove: [], label: '添加所选(2)' },
    { name: '只有移除', add: [], remove: [ADDED[0], ADDED[1]], label: '保存更改（移除 2）' },
    { name: '两者都有', add: [FRESH[0]], remove: [ADDED[2]], label: '保存更改（新增 1 / 移除 1）' },
  ];

  it.each(cases)('$name ⇒ 按钮文案 = 「$label」', ({ add: toAdd, remove: toRemove, label }) => {
    openPicker();
    // 刚打开：没有任何改动，按钮禁用且是「添加所选」
    expect(addBtn().textContent).toBe('添加所选');
    expect(addBtn()).toBeDisabled();

    toAdd.forEach(id => fireEvent.click(boxOf(id)));
    toRemove.forEach(id => fireEvent.click(boxOf(id)));

    expect(addBtn().textContent).toBe(label);
    expect(addBtn()).not.toBeDisabled();
    expect(addBtn().getAttribute('data-add-count')).toBe(String(toAdd.length));
    expect(addBtn().getAttribute('data-remove-count')).toBe(String(toRemove.length));
  });

  it('确认时把「新增」和「待移除」分成两个参数交出去', () => {
    const onConfirm = openPicker();
    fireEvent.click(boxOf(FRESH[0]));
    fireEvent.click(boxOf(ADDED[2]));

    fireEvent.click(addBtn());

    const [added, removed] = onConfirm.mock.calls[0] as [ModelPickerItem[], ModelPickerItem[]];
    expect(added.map(m => m.id)).toEqual([FRESH[0]]);
    expect(removed.map(m => m.id)).toEqual([ADDED[2]]);
  });
});

describe('T-464 f. 全选不影响已添加项', () => {
  it('点「全选」：只勾未添加项，已添加的仍勾着且不产生移除；再点「取消全选」也不动它们', () => {
    openPicker();

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    for (const id of ADDED) {
      expect(boxOf(id).checked).toBe(true);
      expect(rowFor(id).getAttribute('data-removed')).toBe('false');
    }
    for (const id of FRESH) expect(boxOf(id).checked).toBe(true);
    expect(addBtn().getAttribute('data-remove-count')).toBe('0');
    expect(addBtn().textContent).toBe('添加所选(2)');

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    for (const id of ADDED) {
      expect(boxOf(id).checked).toBe(true);
      expect(rowFor(id).getAttribute('data-removed')).toBe('false');
    }
    for (const id of FRESH) expect(boxOf(id).checked).toBe(false);
    expect(addBtn()).toBeDisabled();
  });
});

describe('T-464 e-2. 刷新后（它已不在目录里）候选里变回「未添加」', () => {
  it('existingIds 里没有它 ⇒ 空框、可勾、没有「已添加」标注', () => {
    // 移除生效后再拉一次候选：目录里只剩还留着的那两条
    openPicker(['gemini-2.5-flash', 'gemini-3.8-flash']);

    const row = rowFor('gemini-2.5-pro');
    expect(row.getAttribute('data-added')).toBe('false');
    expect(row.getAttribute('data-removed')).toBe('false');
    expect(boxOf('gemini-2.5-pro').checked).toBe(false);
    expect(boxOf('gemini-2.5-pro')).not.toBeDisabled();
    expect(within(row).queryByTestId('mm-picker-added')).toBeNull();
    expect(within(row).queryByTestId('mm-picker-removed')).toBeNull();
  });
});
