/**
 * P0 数据安全线源码级守卫（真链路要编辑器实例+后端，行为级在 hooks 测试里）：
 * - P0-5 URL 书 id 为真源、水合强制同步、chapterList URL 优先
 * - P0-1 切章失败不切 selectedChapter、不无条件标 saved；标题 bump 版本
 * - P0-2 useInlineAI 接 contextEnabled；润色不抓前 300 字
 * - P0-3 查找栏 hooks 在提前 return 之前（排查线已修，钉住防回潮）
 * - P0-4 选区字数/上次保存时间 prop 接通；字数文案与含标点口径一致
 */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const read = (rel: string) => readFileSync(resolve(__dirname, rel), 'utf-8');
const editorSrc = read('../ChapterEditor.tsx');
const inlineSrc = read('../hooks/useInlineAI.ts');
const findSrc = read('../EditorFindReplaceBar.tsx');
const statusSrc = read('../EditorStatusBar.tsx');

describe('P0-5 直达/刷新不打开错书', () => {
  it('URL id 强制同步 currentNovel（独立于加载守卫）', () => {
    expect(editorSrc).toContain('URL 书 id 为真源');
    expect(editorSrc).toContain('if (meta) setCurrentNovel(meta);');
  });
  it('chapterList 以 URL novelId 优先且字符串比较', () => {
    expect(editorSrc).toContain('const activeNovelId = novelId || currentNovel?.id');
    expect(editorSrc).toContain('String(ch.novelId) === String(activeNovelId)');
  });
});

describe('P0-1 切章守卫与标题版本', () => {
  it('handleSelectChapter 加载成功才切选中态，失败明示未切换', () => {
    expect(editorSrc).toContain('章节加载失败，未切换章节');
    expect(editorSrc).toContain('当前章保存失败，未切换章节');
    // 旧串稿写法：切章末尾无条件标 saved 已删除
    expect(editorSrc).not.toContain('        setSaveStatus(\'saved\');\n      }\n    }\n  }, [chapterList, editor, localChapterId, novelId');
  });
  it('loadChapterContent 失败抛错、IDB 草稿恢复提示', () => {
    expect(editorSrc).toContain("throw new Error('章节正文响应为空')");
    expect(editorSrc).toContain('发现未保存到服务端的本地草稿');
    expect(editorSrc).toContain('_offlineModified');
  });
  it('标题一行式：章号弹窗保留 + 章名输入 + 字数/30 计数，超30不截断', () => {
    expect(editorSrc).toContain('ds-chapter-title-row');
    expect(editorSrc).toContain('data-testid="chapter-title-count"');
    expect(editorSrc).toContain('{displayChapterTitle.length}/30');
    expect(editorSrc).toContain('placeholder="请输入标题"');
    // 章号仍点开移动弹窗
    expect(editorSrc).toContain('移动到第');
    expect(editorSrc).not.toContain('maxLength={30}');
  });
  it('标题改动 bump 内容版本', () => {
    const titleBlock = editorSrc.slice(editorSrc.indexOf('placeholder="请输入标题"') - 800, editorSrc.indexOf('placeholder="请输入标题"'));
    expect(titleBlock).toContain('notifyContentChanged()');
  });
});

describe('P0-2 选区 AI 口径', () => {
  it('ChapterEditor 把 contextEnabled 传给 useInlineAI', () => {
    expect(editorSrc).toContain('contextEnabled,\n    // 双流派融合⑤');
  });
  it('润色无选区不抓本章前 300 字', () => {
    expect(inlineSrc).not.toContain('editor.getText().slice(0, 300)');
    expect(inlineSrc).toContain('未选区时不会自动抓取本章正文');
  });
  it('关时不无条件塞章首/前文', () => {
    expect(inlineSrc).not.toContain('const editorContent = editor.getText().slice(0, 2000);');
    expect(inlineSrc).toContain('buildInlineContext');
  });
});

describe('P0-3/P0-4 捡漏', () => {
  it('查找栏所有 hooks 在 if (!open) return null 之前', () => {
    const retIdx = findSrc.indexOf('if (!open) return null;');
    expect(retIdx).toBeGreaterThan(0);
    const after = findSrc.slice(retIdx);
    expect(after).not.toMatch(/useEffect\(|useState\(|useRef\(|useCallback\(/);
  });
  it('状态栏 prop 接通：选区字数 + 上次保存时间', () => {
    expect(editorSrc).toContain('selectedTextCount={selectedTextCount}');
    expect(editorSrc).toContain('lastSavedAt={lastSavedAt}');
  });
  it('字数文案与含标点口径一致', () => {
    expect(statusSrc).toContain('正文字数（含标点，不含空白换行）');
    expect(statusSrc).not.toContain('正文字数（汉字/字母/数字）');
  });
});
