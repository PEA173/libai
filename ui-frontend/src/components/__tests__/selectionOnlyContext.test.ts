// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import {
  assistantMethodBlockText,
  assistantMethodCardCount,
  getSelectedOrEditorContent,
  setAssistantMethodBlock,
} from '../GlobalAIAssistant.types';

/** 认知 P0：正文不自动进模型 —— 无选区时必须返回空，绝不静默抓整章。 */
describe('getSelectedOrEditorContent 只认显式选区', () => {
  afterEach(() => {
    document.body.innerHTML = '';
    window.getSelection()?.removeAllRanges();
  });

  it('没有选区时即使编辑器有正文也返回空', () => {
    document.body.innerHTML =
      '<div class="tiptap"><div contenteditable="true">这是整章正文，共很多字。</div></div>';
    window.getSelection()?.removeAllRanges();

    expect(getSelectedOrEditorContent()).toBe('');
  });

  it('有选区时只返回选中的文本', () => {
    document.body.innerHTML =
      '<div class="tiptap"><div contenteditable="true">第一段。第二段。</div></div>';
    const el = document.querySelector('[contenteditable]') as HTMLElement;
    const range = document.createRange();
    range.selectNodeContents(el);
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);

    expect(getSelectedOrEditorContent()).toBe('第一段。第二段。');
  });

  it('方法卡块可被「本轮上下文」清单读到', () => {
    setAssistantMethodBlock('方法卡正文', [1, 2]);
    expect(assistantMethodCardCount()).toBe(2);
    expect(assistantMethodBlockText()).toContain('方法卡正文');
    setAssistantMethodBlock('', []);
    expect(assistantMethodBlockText()).toBe('');
  });
});
