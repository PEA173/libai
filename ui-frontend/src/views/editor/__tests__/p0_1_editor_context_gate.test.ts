/**
 * P0-1 编辑器创作面板：正文改显式引用，两入口统一上下文策略。
 *
 * 旧现场：handleSendMessage 每轮无条件 buildSmartChapterContext 整章拼进
 * system，contextEnabled 开关存在但不参与发送，关了照样带；历史全量发送；
 * 不带 novelId；context_manifest 没接，带了什么查不到。
 * 这里用源码级断言钉住发送口径（真发送要模型+编辑器实例，单测不跑全链路）。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const editorSrc = readFileSync(
  resolve(__dirname, '../ChapterEditor.tsx'),
  'utf-8',
);

describe('P0-1 编辑器面板正文显式引用', () => {
  it('整章正文只在 contextEnabled 开时带，两条发送路径都 gate', () => {
    const gated = editorSrc.match(/contextEnabled \? buildSmartChapterContext\(editor, contextCharCount\) : ''/g) ?? [];
    expect(gated.length).toBe(2);
    // 不许再有无条件取整章的写法
    expect(editorSrc).not.toContain('const chapterContext = buildSmartChapterContext(editor);');
  });

  it('contextEnabled 默认关（已存偏好才算显式选择）', () => {
    expect(editorSrc).toContain("return v !== null ? v === 'true' : false;");
  });

  it('关时 system 明说未提供正文，不许模型假装读过', () => {
    expect(editorSrc).toContain('本轮未提供章节正文（上下文关联已关）');
  });

  it('历史截断与全局助手一致（最近 20 条）', () => {
    const slices = editorSrc.match(/\.slice\(-20\)/g) ?? [];
    expect(slices.length).toBeGreaterThanOrEqual(2);
  });

  it('发送带 novelId 并接 context_manifest', () => {
    expect(editorSrc).toContain('novelId: Number(currentNovel?.id)');
    expect(editorSrc).toContain('onContextManifest:');
  });
});
