// @vitest-environment jsdom
/**
 * T-457 d/e：已连接的模型在候选里显示为「已勾选 + 已添加」。
 *
 * 现场（用户截图）：目录里已有 gemini-2.5-flash，候选里同一条却是空框、没有任何状态标记 ——
 * 用户看不出「我连到哪一步了」。
 *
 * 本文件钉：
 *   d. 已连接 3 个 + 可新增 2 个 ⇒ 列表共 5 行，其中 3 行已勾选 / 标「已添加」（DOM 断言）；
 *   e. 顶部全选只影响未添加项：点完全选，已添加的 3 行仍然勾着，确认时只交出新勾的 2 个。
 *
 * **T-464 改契约（旧 → 新）**：旧契约是「已添加项 disabled、点不动」，
 * 用户原话「已添加的模型无法取消勾选」⇒ 新契约是可点、可取消勾选（标「待移除」，
 * 保存时才真正移除，见 ModelPickerModal.removable.t464.test.tsx）。
 * 本文件里所有 toBeDisabled() 断言已按新契约改成 not.toBeDisabled()，用例一条没删。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, within, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import ModelPickerModal from '../ModelPickerModal';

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
const CANDIDATES = [...ADDED, ...FRESH].map(id => ({ id, name: id }));

const rows = () => screen.getAllByTestId('mm-picker-row');
const rowFor = (id: string) => {
  const row = rows().find(r => r.getAttribute('data-model-id') === id);
  if (!row) throw new Error('没有这一行: ' + id);
  return row;
};
const boxOf = (id: string) => within(rowFor(id)).getByRole('checkbox') as HTMLInputElement;

const openPicker = (onConfirm = vi.fn()) => {
  render(
    <ModelPickerModal
      open
      models={CANDIDATES}
      existingIds={ADDED}
      onCancel={() => {}}
      onConfirm={onConfirm}
    />,
  );
  return onConfirm;
};

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('T-457 d. 候选里已连接的模型：已勾选 + 标「已添加」（T-464 起可取消勾选）', () => {
  it('3 个已连接 + 2 个可新增 ⇒ 5 行，其中 3 行是勾着的「已添加」', () => {
    openPicker();

    expect(rows().length).toBe(5);

    // 逐个钉（不是只测一条）：目录里已有的 3 个 id 都必须是「勾选 + 禁用 + 已添加」
    for (const id of ADDED) {
      const row = rowFor(id);
      expect(row.getAttribute('data-added')).toBe('true');
      expect(boxOf(id).checked).toBe(true);
      // T-464 新契约：不再 disabled（旧契约这里断言的是 toBeDisabled）
      expect(boxOf(id)).not.toBeDisabled();
      expect(within(row).getByTestId('mm-picker-added').textContent).toBe('已添加');
    }

    // 可新增的两条：不勾、可勾、没有「已添加」标注
    for (const id of FRESH) {
      const row = rowFor(id);
      expect(row.getAttribute('data-added')).toBe('false');
      expect(boxOf(id).checked).toBe(false);
      expect(boxOf(id)).not.toBeDisabled();
      expect(within(row).queryByTestId('mm-picker-added')).toBeNull();
    }

    // 首帧就是勾选态：不需要任何交互
    expect(screen.getByTestId('mm-picker-add')).toBeDisabled();
  });

  it('旧契约「点不动」→ 新契约：点已添加那一行就取消勾选、转成「待移除」', () => {
    openPicker();
    fireEvent.click(boxOf('gemini-2.5-flash'));

    expect(boxOf('gemini-2.5-flash').checked).toBe(false);
    expect(rowFor('gemini-2.5-flash').getAttribute('data-removed')).toBe('true');
    expect(within(rowFor('gemini-2.5-flash')).getByTestId('mm-picker-removed').textContent)
      .toBe('待移除');
    // 取消勾选 ≠ 立刻删：按钮从「添加所选」变成「保存更改」，等用户去点保存
    expect(screen.getByTestId('mm-picker-add')).not.toBeDisabled();
  });
});

describe('T-457 e. 全选只作用于未添加项', () => {
  it('点「全选」：2 个未添加被勾上，3 个已添加仍然勾着；「添加所选」只交出新勾的 2 个', () => {
    const onConfirm = openPicker();

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));

    // 已添加的 3 行不受影响（T-464 起它们可点，但全选不许把它们勾掉）
    for (const id of ADDED) {
      expect(boxOf(id).checked).toBe(true);
      expect(boxOf(id)).not.toBeDisabled();
      expect(rowFor(id).getAttribute('data-removed')).toBe('false');
    }
    // 未添加的 2 行被勾上
    for (const id of FRESH) expect(boxOf(id).checked).toBe(true);

    // 按钮可用性只看「新勾选」：2 个新项 ⇒ 可点
    const addBtn = screen.getByTestId('mm-picker-add');
    expect(addBtn).not.toBeDisabled();
    fireEvent.click(addBtn);

    expect(onConfirm).toHaveBeenCalledTimes(1);
    const picked = (onConfirm.mock.calls[0][0] as { id: string }[]).map(m => m.id);
    expect(picked.sort()).toEqual([...FRESH].sort());
  });

  it('再点一次「取消全选」：只取消未添加的，已添加的一条都不动', () => {
    openPicker();
    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    fireEvent.click(screen.getByTestId('mm-picker-selectall'));

    for (const id of ADDED) expect(boxOf(id).checked).toBe(true);
    for (const id of FRESH) expect(boxOf(id).checked).toBe(false);
    expect(screen.getByTestId('mm-picker-add')).toBeDisabled();
  });
});
