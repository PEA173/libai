// @vitest-environment jsdom
/**
 * 选区改写采纳的正文安全（第1批 P0）：
 * 锁定一段改写、采纳时只能替换锁定段，其他段一字不动；
 * 等待期间正文被改过/选区挪走/有相同句，采纳不许错段覆盖，定位不准就拦截。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';

vi.mock('@tiptap/react', () => ({
  Editor: class {},
  useEditor: () => null,
  EditorContent: () => null,
}));
vi.mock('@/api/ai', () => ({
  aiChatStream: vi.fn(async (_msgs: unknown, _opts: unknown, cb: any) => {
    cb.onChunk('改写后的锁定段。');
    cb.onDone?.(undefined, {});
  }),
}));
vi.mock('@/api/agentTierEntry', () => ({
  resolveCreativePanelEndpoint: vi.fn(async () => 'stub-endpoint'),
}));
vi.mock('@/views/editor/extensions/AiChangeHighlight', () => ({
  aiChangeHighlightKey: 'stub',
  clearAiChangeHighlight: vi.fn(),
  highlightAiChange: vi.fn(),
}));

import { useInlineAI } from '../useInlineAI';
import { INLINE_AI_ACTIONS } from '../../editorTypes';

/** 迷你 ProseMirror 文档：段落数组 + PM 位置（段节点占 2：开/闭） */
function makeEditor(initialParas: string[]) {
  const paras = [...initialParas];
  const paraStart = (i: number) => paras.slice(0, i).reduce((s, p) => s + p.length + 2, 0);
  const docSize = () => paras.reduce((s, p) => s + p.length + 2, 0);
  const posToLoc = (pos: number) => {
    for (let i = 0; i < paras.length; i++) {
      const start = paraStart(i);
      if (pos <= start + 1 + paras[i].length) {
        return { para: i, ch: Math.max(0, Math.min(paras[i].length, pos - start - 1)) };
      }
    }
    return { para: paras.length - 1, ch: paras[paras.length - 1].length };
  };
  const rangeOfPara = (i: number) => {
    const start = paraStart(i);
    return { from: start + 1, to: start + 1 + paras[i].length };
  };
  const replaceRange = (from: number, to: number, text: string) => {
    const a = posToLoc(from);
    const b = posToLoc(to);
    const merged = paras[a.para].slice(0, a.ch) + text + paras[b.para].slice(b.ch);
    paras.splice(a.para, b.para - a.para + 1, ...merged.split('\n'));
  };

  const selection = { from: 0, to: 0, empty: true };
  const setSel = (from: number, to: number) => {
    selection.from = from;
    selection.to = to;
    selection.empty = from === to;
  };
  const doc = {
    get content() { return { size: docSize() }; },
    textBetween(from: number, to: number, sep = ' ') {
      const parts: string[] = [];
      for (let i = 0; i < paras.length; i++) {
        const r = rangeOfPara(i);
        const s = Math.max(from, r.from);
        const e = Math.min(to, r.to);
        if (e > s) parts.push(paras[i].slice(s - r.from, e - r.from));
        else if (from < r.from && to > r.to) parts.push('');
      }
      return parts.join(sep);
    },
    descendants(cb: (node: any, pos: number) => boolean | void) {
      for (let i = 0; i < paras.length; i++) {
        if (cb({ isBlock: true, isText: false }, paraStart(i)) === false) return;
        if (paras[i] && cb({ isBlock: false, isText: true, text: paras[i] }, paraStart(i) + 1) === false) return;
      }
    },
  };
  const chainObj: any = {
    focus: () => chainObj,
    setTextSelection: (r: { from: number; to: number }) => { setSel(r.from, r.to); return chainObj; },
    deleteSelection: () => { replaceRange(selection.from, selection.to, ''); setSel(selection.from, selection.from); return chainObj; },
    insertContent: (text: string) => {
      replaceRange(selection.from, selection.to, text);
      setSel(selection.from + text.length, selection.from + text.length);
      return chainObj;
    },
    run: () => true,
  };
  const box: { handler: (() => void) | null } = { handler: null };
  const editor: any = {
    state: { selection, doc },
    view: { coordsAtPos: () => ({ left: 200, top: 300, bottom: 320 }) },
    on: (_ev: string, cb: () => void) => { box.handler = cb; },
    off: () => { box.handler = null; },
    chain: () => chainObj,
    commands: { setTextSelection: (r: { from: number; to: number }) => setSel(r.from, r.to) },
    getText: () => paras.join('\n\n'),
    getHTML: () => paras.map((p) => `<p>${p}</p>`).join(''),
  };
  return { editor, paras, rangeOfPara, setSel, box, replaceRange };
}

const REWRITE = INLINE_AI_ACTIONS[0];
const params = (editor: any, extra: Record<string, unknown> = {}) => ({
  editor,
  chapterTitle: '第一章',
  activeStyleProfile: null,
  selectedModel: 'm1',
  rightCollapsed: true,
  workbenchCollapsed: true,
  workbenchWidth: 0,
  ...extra,
} as any);

beforeEach(() => {
  const stage = document.createElement('div');
  stage.className = 'tiptap';
  document.body.appendChild(stage);
});
afterEach(() => { document.body.replaceChildren(); });

describe('选区锁定改写采纳：只换锁定段', () => {
  it('锁定甲段、当前选着乙段时改写采纳：甲被替换，乙丙一字不动', async () => {
    const { editor, paras, rangeOfPara, setSel } = makeEditor([
      '甲段原文在这里。', '乙段原文不要动。', '丙段原文也不要动。',
    ]);
    const lockedRange = rangeOfPara(0);
    const { result } = renderHook(() => useInlineAI(params(editor, {
      lockedSelectedText: '甲段原文在这里。',
      lockedSelection: { ...lockedRange, text: '甲段原文在这里。' },
    })));
    // 作者锁定甲段后，又划选了乙段，再点改写（改的应是锁定段）
    const b = rangeOfPara(1);
    setSel(b.from, b.to);
    await act(async () => { await result.current.handleInlineAI(REWRITE); });
    expect(result.current.inlineAIResult.content).toContain('改写后的锁定段');
    act(() => { result.current.applyInlineResult(); });
    expect(paras).toEqual(['改写后的锁定段。', '乙段原文不要动。', '丙段原文也不要动。']);
  });

  it('普通选区改写后选区挪到另一段：采纳仍只换原选段', async () => {
    const { editor, paras, rangeOfPara, setSel, box } = makeEditor([
      '第一段要改写。', '第二段别碰它。',
    ]);
    const { result } = renderHook(() => useInlineAI(params(editor)));
    const a = rangeOfPara(0);
    setSel(a.from, a.to);
    act(() => { box.handler?.(); });
    await act(async () => { await result.current.handleInlineAI(REWRITE); });
    const b = rangeOfPara(1);
    setSel(b.from, b.to); // 等待期间作者又选了第二段
    act(() => { result.current.applyInlineResult(); });
    expect(paras).toEqual(['改写后的锁定段。', '第二段别碰它。']);
  });

  it('等待期间原选段被手改：采纳拦截，正文一字不动、结果卡不消失', async () => {
    const { editor, paras, rangeOfPara, setSel, box } = makeEditor([
      '原选段的文字。', '另一段相同的陪衬。',
    ]);
    const { result } = renderHook(() => useInlineAI(params(editor)));
    const a = rangeOfPara(0);
    setSel(a.from, a.to);
    act(() => { box.handler?.(); });
    await act(async () => { await result.current.handleInlineAI(REWRITE); });
    paras[0] = '作者手改过的新文字。';
    setSel(1, 1);
    act(() => { result.current.applyInlineResult(); });
    expect(paras).toEqual(['作者手改过的新文字。', '另一段相同的陪衬。']);
    expect(result.current.inlineAIResult.visible).toBe(true);
  });

  it('相同句出现两次、改的是第二处且位置被前文编辑推移：只换第二处', async () => {
    const { editor, paras, rangeOfPara, setSel, box } = makeEditor([
      '开头段落交代背景。', '他笑了。', '中间段落推进剧情。', '他笑了。', '结尾段落收束。',
    ]);
    const { result } = renderHook(() => useInlineAI(params(editor)));
    const second = rangeOfPara(3);
    setSel(second.from, second.to);
    act(() => { box.handler?.(); });
    await act(async () => { await result.current.handleInlineAI(REWRITE); });
    paras[0] = '开头段落交代背景，又补了一句新的交代。'; // 前文变长，位置推移
    setSel(1, 1);
    act(() => { result.current.applyInlineResult(); });
    expect(paras[1]).toBe('他笑了。');
    expect(paras[3]).toBe('改写后的锁定段。');
    expect(paras[4]).toBe('结尾段落收束。');
  });

  it('原选段被改、别处还有一句相同的：不许拿别处那句顶替覆盖', async () => {
    const { editor, paras, rangeOfPara, setSel, box } = makeEditor([
      '他笑了。', '中间段落推进剧情。', '他笑了。',
    ]);
    const { result } = renderHook(() => useInlineAI(params(editor)));
    const first = rangeOfPara(0);
    setSel(first.from, first.to);
    act(() => { box.handler?.(); });
    await act(async () => { await result.current.handleInlineAI(REWRITE); });
    paras[0] = '他哭了。'; // 原选段已变
    setSel(1, 1);
    act(() => { result.current.applyInlineResult(); });
    expect(paras).toEqual(['他哭了。', '中间段落推进剧情。', '他笑了。']);
    expect(result.current.inlineAIResult.visible).toBe(true);
  });
});
