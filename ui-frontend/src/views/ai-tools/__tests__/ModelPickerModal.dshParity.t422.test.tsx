// @vitest-environment jsdom
/**
 * T-422：模型选择弹窗与 DSH 本体对齐（本体源码
 * packages/client/ui-settings-models/src/client/ModelListEditor.tsx:413-466）。
 *
 * 钉住的都是「本体有/没有」这类可判真假的事：
 * b. 全选按钮文案随可见项全勾动态切换，无可见项时 disabled（本体 :438-446）；
 * c. 没有 50 条上限：120 个候选就渲染 120 行（本体无分页）；
 * d. 没有「已勾选 N 项」也没有「50 / 50」这类计数（本体没有）；
 * e. 行只写 model id，全名放 title 悬停（本体 :457-459）；
 * g. 空态两态分开：搜索没匹配 vs 这家一条都没给（本体 :445-446）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, within, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import ModelPickerModal from '../ModelPickerModal';
import type { ModelPickerItem } from '../ModelPickerModal';
import SharedPickerDefault, { ModelPickerModal as SharedPickerNamed } from '@/components/ai/ModelPickerModal';
import { ModelPickerModal as Implementation } from '../ModelPickerModal';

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

/** 一批候选；id 与 name 故意不同，用来验证「界面写 id、title 写全名」 */
const candidates = (n: number): ModelPickerItem[] =>
  Array.from({ length: n }, (_, i) => ({
    id: `model-${i}`,
    name: `示例模型全名 ${i}`,
    uid: `openai::model-${i}`,
    provider: 'openai',
    providerName: 'OpenAI',
  }));

const open = (models: ModelPickerItem[]) => render(
  <ModelPickerModal open models={models} onCancel={() => {}} onConfirm={() => {}} />,
);

const rows = () => screen.queryAllByTestId('mm-picker-row');
const selectAllBtn = () => screen.getByTestId('mm-picker-selectall');
const checkedCount = () => rows().filter(r => (within(r).getByRole('checkbox') as HTMLInputElement).checked).length;

beforeEach(() => { installMatchMedia(); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('T-422 b. 全选/取消全选：文案动态 + 无可见项时 disabled', () => {
  it('一条候选都没有：按钮 disabled 且文案就是「全选」', () => {
    open([]);
    expect(selectAllBtn().textContent).toBe('全选');
    expect(selectAllBtn()).toBeDisabled();
  });

  it('点全选 ⇒ 文案变「取消全选」且全部勾上', () => {
    open(candidates(3));
    expect(checkedCount()).toBe(0);
    fireEvent.click(selectAllBtn());
    expect(selectAllBtn().textContent).toBe('取消全选');
    expect(checkedCount()).toBe(3);
  });

  it('再点一次 ⇒ 全清且文案回到「全选」', () => {
    open(candidates(3));
    fireEvent.click(selectAllBtn());
    fireEvent.click(selectAllBtn());
    expect(selectAllBtn().textContent).toBe('全选');
    expect(checkedCount()).toBe(0);
  });

  it('搜索搜不到任何行 ⇒ 按钮 disabled（与本体 visibleCandidates.length === 0 同口径）', () => {
    open(candidates(3));
    fireEvent.change(screen.getByPlaceholderText('搜索模型'), { target: { value: '没有这个东西' } });
    expect(rows().length).toBe(0);
    expect(selectAllBtn()).toBeDisabled();
  });

  it('只勾了一部分 ⇒ 文案仍是「全选」（不是取消全选）', () => {
    open(candidates(3));
    fireEvent.click(within(rows()[0]).getByRole('checkbox'));
    expect(checkedCount()).toBe(1);
    expect(selectAllBtn().textContent).toBe('全选');
  });
});

describe('T-422 c. 没有 50 条上限：120 个候选就渲染 120 行', () => {
  it('列表行数 == 传入候选条数（不截断、不分页）', () => {
    open(candidates(120));
    expect(rows().length).toBe(120);
    // 第 120 行也在（没有停在 50）
    expect(rows()[119].getAttribute('data-model-id')).toBe('model-119');
    // 全选 120 条也不掉一条
    fireEvent.click(selectAllBtn());
    expect(checkedCount()).toBe(120);
    expect(selectAllBtn().textContent).toBe('取消全选');
  });
});

describe('T-422 d. 计数与分页文案一律不出现', () => {
  it('DOM 里没有「已勾选 N 项」也没有「50 / 50」这类数字比值', () => {
    const { container } = open(candidates(120));
    const text = container.textContent || '';
    expect(text).not.toContain('已勾选');
    // 「N / M」这种分母式计数：本体没有，出现就会让人怀疑数据被截断
    expect(text).not.toMatch(/\d+\s*\/\s*\d+/);
    // 勾了几项也不许回显成计数
    fireEvent.click(selectAllBtn());
    expect(container.textContent || '').not.toContain('已勾选');
  });
});

describe('T-422 e. 行内容：只写 id，全名在 title 属性里', () => {
  it('行文本 = model id；title = 全名', () => {
    open(candidates(2));
    const first = rows()[0];
    const idEl = within(first).getByTestId('mm-picker-id');
    expect(idEl.textContent).toBe('model-0');
    expect(idEl.getAttribute('title')).toBe('示例模型全名 0');
    // 全名不占行内可见文本
    expect(first.textContent || '').not.toContain('示例模型全名 0');
  });
});

describe('T-457 f2（改口径）. existingIds：已连接项留在候选里，显示为已勾选 + 已添加', () => {
  /**
   * 旧口径（T-422）把已添加项整个从候选里过滤掉 —— 用户看不到「哪些已经连过」。
   * T-457 起：行留在列表里，状态摆在行上。
   * T-464：旧契约「取消不了」→ 新契约「可取消勾选，取消后标待移除、保存时才生效」，
   * 所以本块里的 toBeDisabled() 断言已改成 not.toBeDisabled()（用例只改契约、没删）。
   */
  it('已添加的那一行仍在列表里，勾着、标「已添加」（T-464：可点、可取消）', () => {
    const list = candidates(3);
    render(
      <ModelPickerModal
        open
        models={list}
        existingIds={['model-0']}
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    );
    expect(rows().map(r => r.getAttribute('data-model-id'))).toEqual(['model-0', 'model-1', 'model-2']);
    const added = rows()[0];
    expect(added.getAttribute('data-added')).toBe('true');
    const box = within(added).getByRole('checkbox') as HTMLInputElement;
    expect(box.checked).toBe(true);
    // 旧契约（T-457）：toBeDisabled()；新契约（T-464）：可点 —— 取消勾选=待移除
    expect(box).not.toBeDisabled();
    expect(within(added).getByTestId('mm-picker-added').textContent).toBe('已添加');
    rows().slice(1).forEach(r => {
      const b = within(r).getByRole('checkbox') as HTMLInputElement;
      expect(b).not.toBeDisabled();
      expect(b.checked).toBe(false);
      expect(within(r).queryByTestId('mm-picker-added')).toBeNull();
    });
  });

  it('全都已添加时：每行都是「已勾选 + 已添加」，「添加所选」保持禁用', () => {
    const list = candidates(3);
    render(
      <ModelPickerModal
        open
        models={list}
        existingIds={list.map(m => m.id)}
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    );
    expect(rows().length).toBe(3);
    rows().forEach(r => {
      expect(r.getAttribute('data-added')).toBe('true');
      expect((within(r).getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
      expect(within(r).getByTestId('mm-picker-added').textContent).toBe('已添加');
    });
    expect(screen.getByTestId('mm-picker-add')).toBeDisabled();
    expect(selectAllBtn()).toBeDisabled();
  });

  it('已在目录里、但这次没被服务商返回的 id：补一行在末尾，状态照样看得见', () => {
    const list = candidates(2);
    render(
      <ModelPickerModal
        open
        models={list}
        existingIds={['model-0', 'gemini-2.5-flash']}
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    );
    const ids = rows().map(r => r.getAttribute('data-model-id'));
    expect(ids).toEqual(['model-0', 'model-1', 'gemini-2.5-flash']);
    const extra = rows()[2];
    expect(extra.getAttribute('data-added')).toBe('true');
    expect((within(extra).getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
  });
});

describe('T-422 收口：两扇门拿到的是同一份实现', () => {
  it('components/ai 的转出口 === views/ai-tools 的实现本体（含 default 导出）', () => {
    expect(SharedPickerNamed).toBe(Implementation);
    expect(SharedPickerDefault).toBe(Implementation);
  });
});

describe('T-422 g. 空态两态分开', () => {
  it('这家一条都没返回 ⇒ 「这家没有返回模型」', () => {
    open([]);
    expect(screen.getByTestId('mm-picker-empty').textContent).toBe('这家没有返回模型');
  });

  it('有候选但搜索没匹配 ⇒ 「没有匹配的模型」', () => {
    open(candidates(3));
    fireEvent.change(screen.getByPlaceholderText('搜索模型'), { target: { value: 'zzz' } });
    expect(screen.getByTestId('mm-picker-empty').textContent).toBe('没有匹配的模型');
  });
});
