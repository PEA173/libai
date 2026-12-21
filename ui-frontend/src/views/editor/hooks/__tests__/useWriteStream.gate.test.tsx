// @vitest-environment jsdom
/**
 * useWriteStream 门禁隔离单测（编辑器 P0-2）
 * 未过 hook/state 门禁 / 重复拼接 / 半截句 / 字数偏差超阈值：
 * 文本只进隔离待采纳区，不得插入正文（也就不会触发自动保存）；
 * 作者确认采纳才写入，丢弃则正文分毫不动。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { useWriteStream } from '../useWriteStream';

const ORIGINAL_HTML = '<p>原文第一段。</p><p>原文第二段。</p>';
let capturedCb: any = null;
const abortSpy = vi.fn();

vi.mock('../../../../api/ai', () => ({
  aiWriteStream: vi.fn((_payload: any, _model: any, cb: any) => {
    capturedCb = cb;
    return { abort: abortSpy } as unknown as AbortController;
  }),
}));

function setup() {
  const editor = new Editor({
    element: document.createElement('div'),
    extensions: [StarterKit],
    content: ORIGINAL_HTML,
  });
  const utils = renderHook(() =>
    useWriteStream({ editor, novelId: 'n1', chapterId: 'c1', chapterNumber: 1, title: '测试章', modelId: 'm1' }),
  );
  return { editor, ...utils };
}
const tick = (ms = 260) => new Promise(r => setTimeout(r, ms));

describe('useWriteStream 门禁隔离', () => {
  beforeEach(() => {
    capturedCb = null;
    abortSpy.mockClear();
    localStorage.clear();
    sessionStorage.clear();
  });

  it('流式期间不插入正文（隔离预览），过门禁才一次性写入', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('', 0); });
    act(() => { capturedCb.onDelta('新增第一段全文，情节推进。\n\n新增第二段全文，钩子落下？'); });
    await tick();
    // 流式中：正文未动（不会触发自动保存），预览可见
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.previewText).toContain('新增第一段');
    act(() => { capturedCb.onDone({ defects: [], hook_ok: true, state_changed: true }); });
    await tick();
    expect(editor.getHTML()).toContain('新增第一段全文');
    expect(result.current.writeState.pending).toBeNull();
    expect(result.current.writeState.finishedLabel).toContain('续写完成');
    expect(result.current.writeState.canUndo).toBe(true);
    // 撤销仍恢复快照
    act(() => { result.current.undoWrite(); });
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
  });

  it('未过 hook/state 门禁：不插入不保存，隔离待采纳并明示', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('', 500); });
    act(() => { capturedCb.onDelta('黑伞女子收伞站在桥头，雨水落在青石板上，她看着林澈没有说话。'); });
    await tick();
    act(() => { capturedCb.onDone({ defects: ['hook', 'state'], hook_ok: false, state_changed: false }); });
    await tick();
    expect(editor.getHTML()).toBe(ORIGINAL_HTML); // 未插入
    expect(result.current.writeState.pending?.text).toContain('黑伞女子');
    expect(result.current.writeState.finishedLabel).toContain('未插入正文');
    expect(result.current.writeState.finishedLabel).toMatch(/钩子|hook/);
    expect(result.current.writeState.canUndo).toBe(false);
    expect(editor.isEditable).toBe(true);
    // 丢弃：正文不动，待采纳清空
    act(() => { result.current.discardPending(); });
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.pending).toBeNull();
  });

  it('未过门禁后作者确认采纳：才写入正文，且可撤销', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('', 0); });
    act(() => { capturedCb.onDelta('她收起伞，站在桥头看着他，雾气漫过鞋面。'); });
    act(() => { capturedCb.onDone({ defects: ['hook'] }); });
    await tick();
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    act(() => { result.current.adoptPending(); });
    expect(editor.getHTML()).toContain('她收起伞');
    expect(result.current.writeState.pending).toBeNull();
    expect(result.current.writeState.canUndo).toBe(true);
    act(() => { result.current.undoWrite(); });
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
  });

  it('重复拼接+半截句：即使后端 defects 为空也拦截待确认', async () => {
    const { editor, result } = setup();
    const scene = '黑伞女子收起伞，站在桥头看着林澈，雨水顺着伞尖落在青石板上。';
    act(() => { result.current.startWrite('', 0); });
    act(() => { capturedCb.onDelta(`${scene}\n\n${scene}\n\n"你\n\n林澈`); });
    act(() => { capturedCb.onDone({ defects: [] }); });
    await tick();
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.pending).not.toBeNull();
    expect(result.current.writeState.finishedLabel).toMatch(/重复|半截|未闭合/);
  });

  it('目标500出1108字：字数偏差拦截并明示', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('', 500); });
    act(() => { capturedCb.onDelta('雾'.repeat(1107) + '。'); });
    act(() => { capturedCb.onDone({ defects: [] }); });
    await tick();
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.finishedLabel).toContain('1108');
    expect(result.current.writeState.finishedLabel).toContain('500');
  });

  it('停止生成：已生成部分隔离待采纳，不直接插入；采纳后写入', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('', 600); });
    act(() => { capturedCb.onDelta('写到一半的内容，情节正在推进。'); });
    await tick();
    act(() => { result.current.stopWrite(); });
    expect(abortSpy).toHaveBeenCalled();
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.finishedLabel).toContain('已停止');
    expect(result.current.writeState.pending?.text).toContain('写到一半');
    act(() => { result.current.adoptPending(); });
    expect(editor.getHTML()).toContain('写到一半的内容');
  });

  it('中断后断点续写：缓冲保留，续完过门禁整段写入，撤销回原稿', async () => {
    const { editor, result } = setup();
    act(() => { result.current.startWrite('描写战斗', 0); });
    act(() => { capturedCb.onDelta('前半截战斗激烈，刀光逼近。'); });
    await tick();
    act(() => { capturedCb.onError('网络抖动连接断开'); });
    await tick();
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    expect(result.current.writeState.finishedLabel).toContain('续写中断');
    expect(result.current.writeState.canResume).toBe(true);
    act(() => { result.current.resumeWrite(); });
    expect(result.current.writeState.active).toBe(true);
    act(() => { capturedCb.onDelta('后半截战斗结束，他收刀入鞘？'); });
    act(() => { capturedCb.onDone({ defects: [] }); });
    await tick();
    expect(editor.getHTML()).toContain('前半截战斗激烈');
    expect(editor.getHTML()).toContain('后半截战斗结束');
    act(() => { result.current.undoWrite(); });
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
  });

  it('切章收起待采纳、回原章恢复，不误采纳进别章', async () => {
    const editor = new Editor({
      element: document.createElement('div'),
      extensions: [StarterKit],
      content: ORIGINAL_HTML,
    });
    const { result, rerender } = renderHook(
      ({ cid }: { cid: string }) => useWriteStream({
        editor, novelId: 'n1', chapterId: cid, chapterNumber: 1, title: '测试章', modelId: 'm1',
      }),
      { initialProps: { cid: 'c1' } },
    );
    act(() => { result.current.startWrite('', 0); });
    act(() => { capturedCb.onDelta('她收起伞，站在桥头看着他，雾气漫过鞋面。'); });
    act(() => { capturedCb.onDone({ defects: ['hook'] }); });
    await tick();
    expect(result.current.writeState.pending).not.toBeNull();
    rerender({ cid: 'c2' });
    await tick();
    expect(result.current.writeState.pending).toBeNull();
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
    rerender({ cid: 'c1' });
    await tick();
    expect(result.current.writeState.pending?.text).toContain('她收起伞');
    expect(editor.getHTML()).toBe(ORIGINAL_HTML);
  });

  it('有待采纳时不许开新续写（防快照被覆盖丢稿）', async () => {
    const { result } = setup();
    act(() => { result.current.startWrite('', 0); });
    act(() => { capturedCb.onDelta('她收起伞，站在桥头看着他。'); });
    act(() => { capturedCb.onDone({ defects: ['state'] }); });
    await tick();
    let ok = true;
    act(() => { ok = result.current.startWrite('', 0); });
    expect(ok).toBe(false);
    expect(result.current.writeState.pending).not.toBeNull();
  });
});
