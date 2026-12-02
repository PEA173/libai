/**
 * 双流派融合②③：AI 改动的高亮与快照回滚
 *
 * 高亮走 ProseMirror Decoration（不改文档结构，回滚/撤销都不会留下垃圾节点），
 * 区间由插件状态持有并随每次编辑自动 map——作者在 AI 改动之后还会继续手改，
 * 硬记 position 必然漂移，交给 mapping 才不会回滚错位置。
 */
import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

export interface AiChangeSnapshot {
  id: string;
  /** 动作名（改写/扩写/润色…） */
  label: string;
  /** 改动前的原文（纯文本，供 Diff 对比显示） */
  before: string;
  /** 改动后写进正文的文本 */
  after: string;
  /** 全篇改动前的完整 HTML（供一键全篇撤销回滚恢复排版） */
  beforeHtml?: string;
  at: string;
}

export const aiChangeHighlightKey = new PluginKey<DecorationSet>('aiChangeHighlight');

const aiChangePlugin = new Plugin<DecorationSet>({
  key: aiChangeHighlightKey,
  state: {
    init: () => DecorationSet.empty,
    apply(tr, old) {
      const meta = tr.getMeta(aiChangeHighlightKey);
      if (meta === null) return DecorationSet.empty; // 清除
      if (meta && typeof meta.from === 'number' && typeof meta.to === 'number' && meta.to > meta.from) {
        // ProseMirror 规则：Inline decoration 严禁跨越 block 节点边界
        // 因此通过 nodesBetween 遍历每个 textblock 并在块内分别创建 inline decoration
        const decos: Decoration[] = [];
        tr.doc.nodesBetween(meta.from, meta.to, (node, pos) => {
          if (node.isTextblock) {
            const start = Math.max(meta.from, pos + 1);
            const end = Math.min(meta.to, pos + node.nodeSize - 1);
            if (end > start) {
              decos.push(Decoration.inline(start, end, { class: 'ai-change-mark' }));
            }
          }
        });
        return DecorationSet.create(tr.doc, decos);
      }
      return old.map(tr.mapping, tr.doc);
    },
  },
  props: {
    decorations(state) {
      return aiChangeHighlightKey.getState(state);
    },
  },
});

export const AiChangeHighlight = Extension.create({
  name: 'aiChangeHighlight',
  addProseMirrorPlugins() {
    return [aiChangePlugin];
  },
});

/** 高亮正文里刚被 AI 改动的那一段 */
export function highlightAiChange(editor: any, from: number, to: number) {
  if (!editor?.view) return;
  const { state } = editor.view;
  const max = state.doc.content.size;
  const a = Math.max(0, Math.min(from, max));
  const b = Math.max(a, Math.min(to, max));
  if (b <= a) return;
  editor.view.dispatch(state.tr.setMeta(aiChangeHighlightKey, { from: a, to: b }));
}

/** 清掉高亮（作者点「改动没问题」或回滚后） */
export function clearAiChangeHighlight(editor: any) {
  if (!editor?.view) return;
  editor.view.dispatch(editor.view.state.tr.setMeta(aiChangeHighlightKey, null));
}

/**
 * P1-2: 证据源与引用动态回查闪烁高亮。
 * 将光标与选区定位到对应段落后，添加高亮装饰并在 2.8 秒后优雅淡出。
 */
export function flashCitationHighlight(editor: any, from: number, to: number) {
  if (!editor?.view) return;
  highlightAiChange(editor, from, to);
  setTimeout(() => {
    clearAiChangeHighlight(editor);
  }, 2800);
}

