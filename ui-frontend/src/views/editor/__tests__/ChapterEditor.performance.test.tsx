// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

describe('G-14: 编辑器大字数渲染卡顿与输入重排优化', () => {
  it('验证 components.css 中已为 .ProseMirror p 配置 content-visibility: auto 虚拟滚动', () => {
    const cssPath = resolve(__dirname, '../../../design-system/components.css');
    const cssContent = readFileSync(cssPath, 'utf-8');

    expect(cssContent).toContain('.ProseMirror p');
    expect(cssContent).toContain('content-visibility: auto');
    // 估高宁高勿低（低估会让滚到底时最后一行被体检条挡半行）
    expect(cssContent).toContain('contain-intrinsic-size: auto 4.5em');
  });

  it('验证 ChapterEditor 中使用 O(1) doc.content.size 追踪删除而非全篇 getText()', () => {
    const editorPath = resolve(__dirname, '../ChapterEditor.tsx');
    const editorCode = readFileSync(editorPath, 'utf-8');

    // 严禁在 onUpdate 中遍历全篇 getText()，防止超万字卡顿丢字
    expect(editorCode).toContain('const newDocSize = _editor.state.doc.content.size');
    expect(editorCode).toContain('prevDocSizeRef.current = newDocSize');
    expect(editorCode).not.toContain('const newText = _editor.getText();');
  });

  it('模拟 O(1) 增量与减量状态判定算法', () => {
    let deletionTriggered = false;
    const trackDeletion = () => {
      deletionTriggered = true;
    };

    let prevDocSize = 25000; // 模拟 2.5 万字的大章节
    let newDocSize = 24999; // 删除 1 个字符

    if (newDocSize < prevDocSize) {
      trackDeletion();
    }
    prevDocSize = newDocSize;

    expect(deletionTriggered).toBe(true);

    // 模拟追加输入 5 个字符
    deletionTriggered = false;
    newDocSize = 25004;
    if (newDocSize < prevDocSize) {
      trackDeletion();
    }
    prevDocSize = newDocSize;

    expect(deletionTriggered).toBe(false);
    expect(prevDocSize).toBe(25004);
  });
});
