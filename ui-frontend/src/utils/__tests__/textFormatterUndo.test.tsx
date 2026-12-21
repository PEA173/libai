// @vitest-environment jsdom
/**
 * 智能排版双档撤销真恢复（2026-12-21 全查）：
 * 保格式档删空段/首尾空白、清格式档重建段落，两档都必须一步撤销回原文，
 * 且保格式档不碰加粗。
 */
import { describe, expect, it } from 'vitest';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { planKeepFormatCleanupDetailed, smartFormatNovelContent } from '../textFormatter';

function makeEditor(content: string): Editor {
  return new Editor({
    element: document.createElement('div'),
    extensions: [StarterKit],
    content,
  });
}

describe('智能排版撤销真恢复', () => {
  it('保格式档：删空段与首尾空白，加粗保留，一步撤销回原文', () => {
    const original = '<p>　　<strong>雾起青冥</strong>  </p><p></p><p>第二段</p>';
    const editor = makeEditor(original);
    const beforeHtml = editor.getHTML();
    const { ranges } = planKeepFormatCleanupDetailed(editor.state.doc as any);
    expect(ranges.length).toBeGreaterThan(0);
    const tr = editor.state.tr;
    for (const r of ranges) tr.delete(r.from, r.to);
    editor.view.dispatch(tr);
    expect(editor.getHTML()).toContain('<strong>雾起青冥</strong>');
    expect(editor.getText()).not.toContain('　');
    editor.chain().focus().undo().run();
    expect(editor.getHTML()).toBe(beforeHtml);
    editor.destroy();
  });

  it('清格式档：标点规范化且清加粗，一步撤销回原文', () => {
    const original = '<p><strong>他说:"你好,世界!"</strong></p><p>第二段...</p>';
    const editor = makeEditor(original);
    const { html } = smartFormatNovelContent(editor.getText());
    editor.chain().focus().selectAll().deleteSelection().insertContent(html).run();
    expect(editor.getHTML()).not.toContain('<strong>');
    expect(editor.getText()).toContain('他说：“你好，世界！”');
    editor.chain().focus().undo().run();
    expect(editor.getHTML()).toBe(original);
    editor.destroy();
  });
});
