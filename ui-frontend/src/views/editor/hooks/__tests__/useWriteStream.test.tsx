// @vitest-environment jsdom
/**
 * useWriteStream 单测（P2 复活 /ai/write/stream）
 *
 * 用真实 TipTap Editor（jsdom）验证契约（P0-2 门禁隔离口径）：
 * 1. 流式增量只进隔离预览，过门禁后按段落插入正文末尾，原文前缀不动；
 * 2. 停止：已生成部分隔离待采纳（不直接插入）、abort 被调用、话术含「已停止」；
 * 3. 失败：话术含「续写中断」（失败按失败收尾，不许伪装成完成）；
 * 4. 撤销：整篇恢复开始前快照，编辑态还原。
 * 门禁拦截细节见 useWriteStream.gate.test.tsx / writeStreamGate.test.ts。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { useWriteStream } from '../useWriteStream';
import { aiWriteStream } from '../../../../api/ai';

const ORIGINAL_HTML = '<p>原文第一段。</p><p>原文第二段。</p>';

let capturedCb: {
  onDelta: (d: string) => void;
  onDone: (report?: Record<string, any>) => void;
  onError: (e: string) => void;
} | null = null;
const abortSpy = vi.fn();

vi.mock('../../../../api/ai', () => ({
  aiWriteStream: vi.fn((_payload, _model, cb) => {
    capturedCb = cb;
    return { abort: abortSpy } as unknown as AbortController;
  }),
}));

function makeEditor(): Editor {
  return new Editor({
    element: document.createElement('div'),
    extensions: [StarterKit],
    content: ORIGINAL_HTML,
  });
}

function flushTimers(ms = 260) {
  return new Promise(r => setTimeout(r, ms));
}

describe('useWriteStream', () => {
  beforeEach(() => {
    capturedCb = null;
    abortSpy.mockClear();
    localStorage.clear();
    sessionStorage.clear();
  });

  function setup(backendEditable = true) {
    const editor = makeEditor();
    editor.setEditable(backendEditable);
    const utils = renderHook(() =>
      useWriteStream({ editor, novelId: 'n1', chapterId: 'c1', chapterNumber: 1, title: '测试章', modelId: 'm1' }),
    );
    return { editor, ...utils };
  }

  it('流式增量按段落插入正文末尾，原文前缀不动', async () => {    const { editor, result } = setup();
    act(() => { result.current.startWrite('续写要求', 0); });
    expect(editor.isEditable).toBe(false); // 写期间锁定

    act(() => { capturedCb!.onDelta('新增第一段全文。\n\n新增第二段全文。'); });
    await flushTimers();
    act(() => { capturedCb!.onDone({ defects: [], gate_passed: true }); });
    await flushTimers();

    const html = editor.getHTML();
    expect(html.startsWith(ORIGINAL_HTML)).toBe(true); // 原文前缀分毫不动
    expect(html).toContain('<p>新增第一段全文。</p>');
    expect(html).toContain('<p>新增第二段全文。</p>');
    expect(result.current.writeState.active).toBe(false);
    expect(result.current.writeState.finishedLabel).toContain('续写完成');
    expect(editor.isEditable).toBe(true); // 收尾还原编辑态
  });

  it('停止：已生成部分隔离待采纳，abort 被调用，收尾含「已停止」', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('', 600); });
    act(() => { capturedCb!.onDelta('写到一半的内容。'); });
    await flushTimers();
    act(() => { result.current.stopWrite(); });

    expect(abortSpy).toHaveBeenCalled();
    // 未经门禁审计不直接插入正文，隔离待采纳；采纳后才写入且可撤销
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.pending?.text).toContain('写到一半的内容。');
    expect(result.current.writeState.finishedLabel).toContain('已停止');
    act(() => { result.current.adoptPending(); });
    expect(editor.getHTML()).toContain('写到一半的内容。');
    expect(result.current.writeState.canUndo).toBe(true);
    expect(editor.isEditable).toBe(true);
  });

  it('失败按失败收尾：话术含「续写中断」', async () => {
    const { result } = setup();
    act(() => { result.current.startWrite('', 600); });
    act(() => { capturedCb!.onError('API错误 (HTTP 429): 速率限制'); });

    expect(result.current.writeState.finishedLabel).toContain('续写中断');
    expect(result.current.writeState.finishedLabel).toContain('429');
    expect(result.current.writeState.active).toBe(false);
  });

  it('中断后支持从断点继续续写，且撤销能恢复至初始快照', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('描写战斗', 0); });
    act(() => { capturedCb!.onDelta('前半截战斗激烈。'); });
    await flushTimers();
    // 模拟网络异常中断
    act(() => { capturedCb!.onError('网络抖动连接断开'); });
    await flushTimers();

    expect(result.current.writeState.finishedLabel).toContain('续写中断');
    expect(result.current.writeState.canResume).toBe(true);
    // 中断部分隔离待采纳、未插入正文，故无可撤销项（丢弃即等价）
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.canUndo).toBe(false);

    // 从断点继续续写
    act(() => { result.current.resumeWrite(); });
    expect(result.current.writeState.active).toBe(true);
    act(() => { capturedCb!.onDelta('后半截战斗结束。'); });
    await flushTimers();
    act(() => { capturedCb!.onDone({ defects: [], gate_passed: true }); });
    await flushTimers();

    expect(result.current.writeState.active).toBe(false);
    expect(result.current.writeState.finishedLabel).toContain('续写完成');
    expect(editor.getHTML()).toContain('前半截战斗激烈。');
    expect(editor.getHTML()).toContain('后半截战斗结束。');

    // 撤销能完整恢复到最早的 ORIGINAL_HTML
    act(() => { result.current.undoWrite(); });
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.canUndo).toBe(false);
  });

  it('撤销：整篇恢复快照，可撤销态清空', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('', 0); });
    // 单段增量隔离预览，过门禁后收尾时一次性落稿
    act(() => { capturedCb!.onDelta('一大段AI续写内容。'); });
    act(() => { capturedCb!.onDone({ defects: [], gate_passed: true }); });
    await flushTimers();
    expect(editor.getHTML()).not.toBe(ORIGINAL_HTML);

    act(() => { result.current.undoWrite(); });
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.canUndo).toBe(false);
  });

  it('直写请求携带本地创作策略（lockedSpans → locked_spans 归一）', () => {
    localStorage.setItem('enhancement_policy_v2_n1', JSON.stringify({
      goals: ['de_ai'],
      boundaries: ['pov'],
      lockedSpans: [{ index: 0, text: ' 锁定句。 ' }],
      customPrompt: '别写雨夜',
    }));
    const { result } = setup();

    act(() => { result.current.startWrite('继续写', 100); });

    const payload = vi.mocked(aiWriteStream).mock.calls.at(-1)![0] as any;
    expect(payload.strategy.goals).toEqual(['de_ai']);
    expect(payload.strategy.boundaries).toEqual(['pov']);
    expect(payload.strategy.locked_spans).toEqual([{ index: 0, text: '锁定句。' }]);
    expect(payload.strategy.custom_prompt).toBe('别写雨夜');
  });
});
