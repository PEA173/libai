// @vitest-environment jsdom
/**
 * 内联 AI 浮层的两个定时器纪律（`useInlineAI`）。
 *
 * 旧写法是 `setTimeout(() => setInlineAIPopup(...), 200)`——句柄都没留，于是：
 * ① 组件卸载后它照样开火，往已经卸载的树上 setState；
 * ② 取消旧选区后 200ms 内选中新一段文字，那个为旧选区arms 的"隐藏"仍会开火，
 *    把刚出现的浮层关掉（用户看到的就是"选中了却没出浮层"，得再选一次）。
 * 两条断言分别钉住这两件事。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';

vi.mock('@tiptap/react', () => ({
  Editor: class {},
  useEditor: () => null,
  EditorContent: () => null,
}));
vi.mock('@/api/ai', () => ({ aiChatStream: vi.fn(async () => {}) }));
vi.mock('@/views/editor/extensions/AiChangeHighlight', () => ({
  aiChangeHighlightKey: 'stub',
  clearAiChangeHighlight: vi.fn(),
  highlightAiChange: vi.fn(),
}));

import { useInlineAI } from '../useInlineAI';

/** 假 editor：只实现这个 hook 真正用到的那部分，并把选区回调扣下来供测试触发 */
function makeEditor() {
  const state = {
    selection: { from: 0, to: 0, empty: true },
    doc: { textBetween: () => '选中的一段正文' },
  };
  const box: { handler: (() => void) | null } = { handler: null };
  const editor = {
    state,
    view: { coordsAtPos: () => ({ left: 120, top: 240 }) },
    on: (_ev: string, cb: () => void) => { box.handler = cb; },
    off: () => { box.handler = null; },
  };
  return { editor: editor as never, state, box };
}

/** 假 editor 只实现 hook 用到的那部分，类型上以 never 通过（真 Editor 需要整个 ProseMirror 实例） */
const params = (editor: never) => ({
  editor,
  chapterTitle: '第一章',
  activeStyleProfile: null,
  selectedModel: 'm1',
  rightCollapsed: true,
  workbenchCollapsed: true,
  workbenchWidth: 0,
});

beforeEach(() => {
  vi.useFakeTimers();
  // 浮层定位要读 .tiptap 的矩形；jsdom 给全 0 也够走通显示分支
  const stage = document.createElement('div');
  stage.className = 'tiptap';
  document.body.appendChild(stage);
});

afterEach(() => {
  vi.useRealTimers();
  document.body.replaceChildren();
});

describe('useInlineAI 的选区定时器', () => {
  it('卸载之后不留还在飞的定时器（旧写法会往已卸载的树上 setState）', () => {
    const { editor, box } = makeEditor();
    const { unmount } = renderHook(() => useInlineAI(params(editor)));

    // 取消选区 → 排一个"200ms 后隐藏"
    act(() => { box.handler?.(); });
    expect(vi.getTimerCount()).toBeGreaterThan(0);

    unmount();
    expect(vi.getTimerCount(), `卸载后还剩 ${vi.getTimerCount()} 个定时器`).toBe(0);
  });

  it('取消旧选区后 200ms 内选中新文字：旧定时器不许把刚出现的浮层关掉', () => {
    const { editor, state, box } = makeEditor();
    const { result } = renderHook(() => useInlineAI(params(editor)));

    // ① 空选区：排上"隐藏"
    act(() => { box.handler?.(); });
    // ② 200ms 之内选中一段新文字：应显示浮层，并作废那个"隐藏"
    act(() => {
      state.selection = { from: 3, to: 9, empty: false } as never;
      box.handler?.();
    });
    expect(result.current.inlineAIPopup.visible).toBe(true);

    act(() => { vi.advanceTimersByTime(500); });
    expect(
      result.current.inlineAIPopup.visible,
      '浮层被上一个选区留下的定时器关掉了——用户看到的是"选中了却没反应"',
    ).toBe(true);
  });
});
