// @vitest-environment jsdom
/**
 * P0-1 撤销毁章防护（真 TipTap/ProseMirror 实例，非 mock）：
 * - 载入整章不入撤销栈，载入后点撤销正文不动（原 bug：296→0 自动保存）
 * - 切章清空上一章撤销/重做栈，其余插件状态保留
 * - 小步撤销/重做照常；撤销到空/大幅删减被守卫拦下，确认重放后可重做恢复
 * - 空章判定
 */
import { describe, it, expect, afterEach } from 'vitest';
import { Editor, Extension } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { undoDepth, redoDepth } from '@tiptap/pm/history';
import {
  createHistoryShrinkGuard,
  isAtSavedBaseline,
  isDrasticHistoryShrink,
  isEmptyChapterContent,
  plainTextLength,
  replaceEditorContentWithoutHistory,
  type BlockedHistoryShrink,
} from './undoSafety';

const LONG = '雾桥夜话正文段落。'.repeat(40); // 360 字

let editor: Editor | null = null;
function makeEditor(opts: { guard?: ReturnType<typeof createHistoryShrinkGuard>; counter?: boolean } = {}) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const extensions: any[] = opts.guard ? [StarterKit, opts.guard.extension] : [StarterKit];
  if (opts.counter) {
    const key = new PluginKey('counter');
    extensions.push(Extension.create({
      name: 'counter',
      addProseMirrorPlugins: () => [new Plugin({
        key,
        state: {
          init: () => 0,
          apply: (tr, prev) => (tr.getMeta('bump') ? prev + 1 : prev),
        },
      })],
    }));
    (makeEditor as any).counterKey = key;
  }
  editor = new Editor({
    element: el,
    extensions,
    content: '',
    editorProps: (opts.guard ? { filterTransaction: opts.guard.filterTransaction } : {}) as any,
  });
  return editor;
}
afterEach(() => {
  editor?.destroy();
  editor = null;
  document.body.innerHTML = '';
});

describe('载入不入撤销栈（P0-1 根因）', () => {
  it('载入后 undoDepth=0，点撤销正文不动', () => {
    const ed = makeEditor();
    replaceEditorContentWithoutHistory(ed, `<p>${LONG}</p>`);
    expect(ed.getText()).toContain('雾桥夜话');
    expect(undoDepth(ed.state)).toBe(0);
    expect(ed.can().undo()).toBe(false);
    ed.chain().focus().undo().run();
    expect(ed.getText().length).toBeGreaterThan(300);
  });

  it('载入后正常编辑可撤销/重做（小步不打扰）', () => {
    const ed = makeEditor();
    replaceEditorContentWithoutHistory(ed, `<p>${LONG}</p>`);
    ed.chain().focus('end').insertContent('新添一句。').run();
    expect(ed.getText()).toContain('新添一句');
    ed.chain().focus().undo().run();
    expect(ed.getText()).not.toContain('新添一句');
    expect(ed.getText().length).toBeGreaterThan(300);
    ed.chain().focus().redo().run();
    expect(ed.getText()).toContain('新添一句');
  });

  it('切章清空上一章撤销/重做栈，非 history 插件状态保留', () => {
    const ed = makeEditor({ counter: true });
    replaceEditorContentWithoutHistory(ed, `<p>${LONG}</p>`);
    ed.chain().focus('end').insertContent('上一章的编辑。').run();
    ed.view.dispatch(ed.state.tr.setMeta('bump', true));
    expect(undoDepth(ed.state)).toBeGreaterThan(0);
    // 切到下一章
    replaceEditorContentWithoutHistory(ed, '<p>第二章正文，落雨。</p>');
    expect(ed.getText()).toContain('第二章正文');
    expect(undoDepth(ed.state)).toBe(0);
    expect(redoDepth(ed.state)).toBe(0);
    const key = (makeEditor as any).counterKey as PluginKey;
    expect(key.getState(ed.state)).toBe(1);
    ed.chain().focus().undo().run();
    expect(ed.getText()).toContain('第二章正文');
  });
});

describe('撤销到空/大幅删减守卫', () => {
  it('撤销 AI 整段插入（撤到空）被拦，确认重放后可重做恢复', () => {
    const blocked: BlockedHistoryShrink[] = [];
    const guard = createHistoryShrinkGuard((b) => blocked.push(b));
    const ed = makeEditor({ guard });
    replaceEditorContentWithoutHistory(ed, '<p></p>');
    ed.chain().focus().insertContent(`<p>${LONG}</p>`).run();
    expect(ed.getText().length).toBeGreaterThan(300);
    // 撤销这次插入 = 撤到空，必须先确认
    ed.chain().focus().undo().run();
    expect(blocked).toHaveLength(1);
    expect(blocked[0].nextLen).toBe(0);
    expect(ed.getText().length).toBeGreaterThan(300); // 拦下后正文不动
    // 作者确认 → 重放
    expect(guard.replay(ed, blocked[0])).toBe(true);
    expect(ed.getText().trim()).toBe('');
    // 重做恢复（增字方向不拦）
    ed.chain().focus().redo().run();
    expect(ed.getText().length).toBeGreaterThan(300);
  });

  it('确认期间正文已变则放弃重放', () => {
    const blocked: BlockedHistoryShrink[] = [];
    const guard = createHistoryShrinkGuard((b) => blocked.push(b));
    const ed = makeEditor({ guard });
    replaceEditorContentWithoutHistory(ed, '<p></p>');
    ed.chain().focus().insertContent(`<p>${LONG}</p>`).run();
    ed.chain().focus().undo().run();
    expect(blocked).toHaveLength(1);
    ed.chain().focus('end').insertContent('又打了字。').run();
    expect(guard.replay(ed, blocked[0])).toBe(false);
    expect(ed.getText()).toContain('又打了字');
  });

  it('isDrasticHistoryShrink 阈值', () => {
    expect(isDrasticHistoryShrink(296, 0)).toBe(true);
    expect(isDrasticHistoryShrink(1000, 100)).toBe(true);
    expect(isDrasticHistoryShrink(1000, 900)).toBe(false); // 小步
    expect(isDrasticHistoryShrink(100, 0)).toBe(true);
    expect(isDrasticHistoryShrink(10, 0)).toBe(false); // 短章不打扰
    expect(isDrasticHistoryShrink(100, 100)).toBe(false);
    expect(isDrasticHistoryShrink(100, 200)).toBe(false); // 重做恢复方向
  });
});

describe('空章判定', () => {
  it('plainTextLength / isEmptyChapterContent', () => {
    expect(plainTextLength('<p>雾桥 夜话</p>')).toBe(4);
    expect(isEmptyChapterContent('<p></p>')).toBe(true);
    expect(isEmptyChapterContent('<p>&nbsp;</p>')).toBe(true);
    expect(isEmptyChapterContent('')).toBe(true);
    expect(isEmptyChapterContent('<p>字</p>')).toBe(false);
  });
});

describe('已落库基线比对（线C：刷新假报未保存）', () => {
  it('正文等价（空段/实体/标签空白差异）→ 在基线，不报未保存', () => {
    expect(isAtSavedBaseline('<p>林烬走进残骸堆。</p>', '<p>林烬走进残骸堆。</p><p></p>')).toBe(true);
    expect(isAtSavedBaseline('<p>甲&nbsp;乙</p>', '<p>甲 乙</p>')).toBe(true);
    expect(isAtSavedBaseline('', '<p></p>')).toBe(true);
  });
  it('正文真改动 → 不在基线', () => {
    expect(isAtSavedBaseline('<p>林烬走进残骸堆。</p>', '<p>林烬走进残骸堆，又回头。</p>')).toBe(false);
    expect(isAtSavedBaseline('<p>甲</p>', '<p>乙</p>')).toBe(false);
  });
  it('无基线 → false（不误判已保存）', () => {
    expect(isAtSavedBaseline(null, '<p>甲</p>')).toBe(false);
    expect(isAtSavedBaseline(undefined, '')).toBe(false);
  });
});
