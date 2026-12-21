// @vitest-environment jsdom
/**
 * 编辑器 UI/P1 线（2026-12-19）：行宽档位 / 快捷键收编 / 高亮防抖 / 浮层分组
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { Schema } from '@tiptap/pm/model';
import { EditorState } from '@tiptap/pm/state';
import { EditorView } from '@tiptap/pm/view';

import {
  EDITOR_LINE_WIDTH_OPTIONS,
  EDITOR_PAPER_PADDING_X,
  editorLineWidthOption,
  readEditorLineWidth,
  writeEditorLineWidth,
} from '../lineWidthPrefs';
import { SHORTCUT_REGISTRY, findComboConflict } from '../../../hooks/useKeyboardShortcuts';
import {
  buildEntityDecorations,
  ENTITY_HIGHLIGHT_DEBOUNCE_MS,
  EntityHighlighter,
  entityHighlighterPluginKey,
} from '../extensions/EntityHighlighter';
import { buildTabooDecorations, TABOO_HIGHLIGHT_DEBOUNCE_MS } from '../extensions/TabooWordHighlighter';
import InlineAIPopup, { INLINE_POPUP_CLOSE_EVENT } from '../InlineAIPopup';
import { getThemedColors } from '../editorTypes';

const schema = new Schema({
  nodes: {
    doc: { content: 'paragraph+' },
    paragraph: { content: 'text*', group: 'block', toDOM: () => ['p', 0] as any },
    text: { group: 'inline' },
  },
});
const docOf = (text: string) =>
  schema.node('doc', null, [schema.node('paragraph', null, [schema.text(text)])]);

describe('P0-6 行宽档位', () => {
  beforeEach(() => localStorage.clear());
  it('默认标准档 760px 纸面 ≈42 字/行', () => {
    expect(readEditorLineWidth()).toBe('standard');
    const opt = editorLineWidthOption('standard');
    expect(opt.paperMaxWidth).toBe(760);
    expect(Math.floor((opt.paperMaxWidth! - EDITOR_PAPER_PADDING_X * 2) / 16)).toBe(42);
  });
  it('档位写入持久化且非法值回落默认', () => {
    writeEditorLineWidth('wide');
    expect(readEditorLineWidth()).toBe('wide');
    localStorage.setItem('lzh_editor_line_width', 'bogus');
    expect(readEditorLineWidth()).toBe('standard');
    expect(EDITOR_LINE_WIDTH_OPTIONS.map((o) => o.key)).toEqual(['narrow', 'standard', 'wide', 'full']);
  });
});

describe('P1-3 快捷键收编', () => {
  it('editor.find/replace/zen/esc 在注册表且键位正确', () => {
    const comboOf = (id: string) => SHORTCUT_REGISTRY.find((d) => d.id === id)?.defaultCombo;
    expect(comboOf('editor.find')).toBe('Mod+F');
    expect(comboOf('editor.replace')).toBe('Mod+H');
    expect(comboOf('editor.zen')).toBe('F11');
    expect(comboOf('editor.esc')).toBe('Escape');
  });
  it('派发顺序分层：助手查找 → 正文查找；正文 Esc → 助手 Esc', () => {
    const order = SHORTCUT_REGISTRY.map((d) => d.id);
    expect(order.indexOf('assistant.find')).toBeLessThan(order.indexOf('editor.find'));
    expect(order.indexOf('editor.esc')).toBeLessThan(order.indexOf('assistant.esc'));
    expect(order.indexOf('approval.deny')).toBeLessThan(order.indexOf('editor.esc'));
  });
  it('同 scope 无撞键（manuscript 与 editor/panel 跨 scope 同键合法）', () => {
    for (const def of SHORTCUT_REGISTRY) {
      expect(findComboConflict(def.id, def.defaultCombo, {}), def.id).toBeUndefined();
    }
  });
});

describe('P1-4 高亮合并扫描 + 防抖', () => {
  it('实体长名优先且不产生重叠 decoration', () => {
    const doc = docOf('雾桥夜话里，林雾桥站在雾桥上。');
    const set = buildEntityDecorations(doc, [
      { id: '1', name: '雾桥', type: 'world' },
      { id: '2', name: '雾桥夜话', type: 'world' },
      { id: '3', name: '林雾桥', type: 'character' },
    ]);
    const found = set.find().map((d) => doc.textBetween(d.from, d.to));
    expect(found).toEqual(['雾桥夜话', '林雾桥', '雾桥']);
  });
  it('避讳词合并扫描命中全部', () => {
    const doc = docOf('他说不清，心里翻涌着说不清的滋味。');
    const set = buildTabooDecorations(doc, [{ id: 't1', word: '说不清', severity: 'medium' }]);
    expect(set.find().length).toBe(2);
  });
  it('防抖 200ms：连续打字不重建，停手后才刷新新命中', () => {
    expect(ENTITY_HIGHLIGHT_DEBOUNCE_MS).toBe(200);
    expect(TABOO_HIGHLIGHT_DEBOUNCE_MS).toBe(200);
    vi.useFakeTimers();
    try {
      const ext = EntityHighlighter.configure({
        entities: [{ id: '1', name: '林雾桥', type: 'character' }],
      });
      const plugins = (ext as any).config.addProseMirrorPlugins.call({
        options: ext.options,
        editor: null,
      });
      const state = EditorState.create({ doc: docOf('桥头站着一个人。'), plugins });
      const dom = document.createElement('div');
      document.body.appendChild(dom);
      const view = new EditorView(dom, { state });
      const count = () =>
        entityHighlighterPluginKey.getState(view.state)?.decorations.find().length ?? -1;
      expect(count()).toBe(0);
      // 打字插入实体名：防抖窗口内高亮不刷新（只映射）
      view.dispatch(view.state.tr.insertText('林雾桥', 1));
      expect(count()).toBe(0);
      act(() => { vi.advanceTimersByTime(199); });
      expect(count()).toBe(0);
      act(() => { vi.advanceTimersByTime(1); });
      expect(count()).toBe(1);
      view.destroy();
      dom.remove();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('P1-1 选区浮层分组与互斥', () => {
  const baseProps = {
    editor: null,
    theme: getThemedColors(false),
    popup: { visible: true, x: 400, y: 200, text: '一段选中的文字' },
    result: { visible: false, x: 0, y: 0, title: '', content: '', originalText: '', loading: false },
    setResult: vi.fn(),
    handleInlineAI: vi.fn(async () => {}),
    applyInlineResult: vi.fn(),
    onSaveToInspiration: vi.fn(async () => {}),
    onOpenTabooSinker: vi.fn(),
    onOpenLoreSinker: vi.fn(),
    onSendToChat: vi.fn(),
    onToggleLock: vi.fn(),
  };
  it('改写类常显，收藏/设定类收进「更多」', () => {
    render(<InlineAIPopup {...baseProps} />);
    expect(screen.getByTestId('inline-ai-row-rewrite')).toBeTruthy();
    expect(screen.getByText('润色')).toBeTruthy();
    expect(screen.getByText('问 AI')).toBeTruthy();
    expect(screen.queryByText('收藏为灵感')).toBeNull();
    expect(screen.queryByText('存进设定库')).toBeNull();
    fireEvent.click(screen.getByTestId('inline-ai-more-toggle'));
    expect(screen.getByTestId('inline-ai-row-more')).toBeTruthy();
    expect(screen.getByText('收藏为灵感')).toBeTruthy();
    expect(screen.getByText('存进设定库')).toBeTruthy();
    expect(screen.getByText('设为禁用词')).toBeTruthy();
  });
  it('收藏为灵感走宿主回调（带书名/章节出处），浮层不裸调接口丢出处', async () => {
    const onSaveToInspiration = vi.fn(async () => {});
    render(<InlineAIPopup {...baseProps} onSaveToInspiration={onSaveToInspiration} />);
    fireEvent.click(screen.getByTestId('inline-ai-more-toggle'));
    await act(async () => { fireEvent.click(screen.getByText('收藏为灵感')); });
    expect(onSaveToInspiration).toHaveBeenCalledWith('一段选中的文字');
  });
  it('没有永远打不开的「创建设定」死子菜单，存设定只留沉淀弹窗一个入口', () => {
    render(<InlineAIPopup {...baseProps} />);
    fireEvent.click(screen.getByTestId('inline-ai-more-toggle'));
    expect(screen.queryByText('创建设定')).toBeNull();
    expect(screen.getByTestId('inline-ai-lore-sinker')).toBeTruthy();
  });
  it('Esc 关闭事件收起浮层', () => {
    render(<InlineAIPopup {...baseProps} />);
    expect(screen.getByTestId('inline-ai-popup')).toBeTruthy();
    act(() => { window.dispatchEvent(new Event(INLINE_POPUP_CLOSE_EVENT)); });
    expect(screen.queryByTestId('inline-ai-popup')).toBeNull();
  });
});
