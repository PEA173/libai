/**
 * useEditorAIAdapter — 章节编辑器的统一 AI 上下文适配器（阶段 2）
 *
 * 职责：
 * - 在 ChapterEditor 挂载期间向 useAIContextStore 注册当前作品/章节上下文；
 * - 不注入快捷指令芯片：续写只留工具栏门禁版、改写只留选区浮条、检查只留审稿菜单；
 * - 向统一 AI 助手每条回复注入一键写回动作（「追加到正文」「替换选区」）；
 * - 只把用户**显式选中**的文本提供给统一 AI 助手；正文不会被自动送进模型输入。
 */
import { useEffect, useRef } from 'react';
import { message } from 'antd';
import { useAIContextStore } from '@/stores/useAIContextStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { creativeEvolutionApi } from '@/api/creative';
import { highlightAiChange, type AiChangeSnapshot } from '../extensions/AiChangeHighlight';

/** 面板写回留痕事件：useInlineAI 监听后把快照并入 AiChangeBar（高亮/对比/回滚同一体系） */
export const PANEL_AI_WRITE_EVENT = 'libai:panel-ai-write';

export interface UseEditorAIAdapterParams {
  activeNovelId: string;
  currentNovel: { id?: string | number; title?: string } | null;
  currentChapter: { id?: string | number; title?: string; content?: string } | null;
  chapterNumber: number;
  chapterTitle: string;
  chapterContent: string;
  editor: any;
  debouncedSetUnsaved: () => void;
}

/** 清理 AI 回复里可能包裹正文的 Markdown 代码块，提取纯文本段落 */
function extractWritableProse(raw: string): string {
  const trimmed = (raw || '').trim();
  const fenced = trimmed.match(/^```(?:\w*)\n([\s\S]*?)\n```$/);
  return (fenced ? fenced[1] : trimmed).trim();
}

export function useEditorAIAdapter({
  activeNovelId,
  currentNovel,
  currentChapter,
  chapterNumber,
  chapterTitle,
  editor,
  debouncedSetUnsaved,
}: UseEditorAIAdapterParams) {
  const editorRef = useRef(editor);
  editorRef.current = editor;
  const unsavedRef = useRef(debouncedSetUnsaved);
  unsavedRef.current = debouncedSetUnsaved;
  const evolutionBlockRef = useRef<string>('');

  const novelTitle = currentNovel?.title || '当前作品';
  const chapterId = currentChapter?.id ? String(currentChapter.id) : undefined;
  const subLabel = `第 ${Math.max(1, chapterNumber)} 章`;

  // 自动拉取本作沉淀的四维创作经验，挂载到统一 AI 助手上下文（越写越懂作者）
  useEffect(() => {
    if (!activeNovelId) {
      evolutionBlockRef.current = '';
      return;
    }
    let cancelled = false;
    void creativeEvolutionApi.list(activeNovelId).then((res) => {
      if (!cancelled) {
        evolutionBlockRef.current = res.prompt_block || '';
      }
    }).catch((err) => {
      console.warn('[useEditorAIAdapter] 加载本作经验资产失败:', err);
    });
    return () => { cancelled = true; };
  }, [activeNovelId]);

  const registeredTargetRef = useRef<string>('');
  // 真卸载才注销（A9）：依赖变化（切章）只重注册，不走 clearContext 闪断，
  // 也不冲掉用户手动解绑/会话筛选。
  useEffect(
    () => () => {
      const st = useAIContextStore.getState();
      if (registeredTargetRef.current) {
        st.clearContext('editor', registeredTargetRef.current);
      }
      st.clearMissingContext('editor');
    },
    [],
  );

  useEffect(() => {
    if (!activeNovelId) {
      // A9：本应绑定作品却没绑上——明示未绑定，不静默回落通用对话
      const st = useAIContextStore.getState();
      if (registeredTargetRef.current) {
        st.clearContext('editor', registeredTargetRef.current);
        registeredTargetRef.current = '';
      }
      st.setMissingContext({
        scope: 'editor',
        reason: '未绑定作品：作品还没加载好或加载失败，写回与作品上下文暂不可用。',
      });
      return;
    }
    registeredTargetRef.current = String(activeNovelId);

    const getSelectionText = (): string => {
      const ed = editorRef.current;
      if (!ed?.state?.selection) return '';
      const { from, to } = ed.state.selection;
      if (from === to) {
        // 编辑器状态还没同步时以 DOM 选区兜底
        return (window.getSelection()?.toString().trim() || '').slice(0, 2000);
      }
      return ed.state.doc.textBetween(from, to, '\n').trim();
    };

    const emitPanelWriteTrace = (label: string, before: string, after: string) => {
      const snapshot: AiChangeSnapshot = {
        id: `ac_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
        label,
        before,
        after,
        at: new Date().toISOString(),
      };
      window.dispatchEvent(new CustomEvent(PANEL_AI_WRITE_EVENT, { detail: snapshot }));
    };

    const appendToBody = (rawContent: string) => {
      const prose = extractWritableProse(rawContent);
      if (!prose) {
        message.warning('该回复暂无可写入的正文内容');
        return;
      }
      const ed = editorRef.current;
      if (!ed?.commands) {
        message.error('编辑器尚未就绪，请稍后再试');
        return;
      }
      const paragraphs = prose
        .split(/\n+/)
        .map((p) => p.trim())
        .filter(Boolean)
        .map((p) => `<p>${p.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')}</p>`)
        .join('');
      const endPos = ed.state.doc.content.size;
      ed.chain().focus().insertContentAt(endPos, paragraphs || prose).run();
      highlightAiChange(ed, endPos, ed.state.doc.content.size);
      emitPanelWriteTrace('面板追加到正文', '', prose);
      unsavedRef.current();
      message.success('已追加写入当前章节正文（可在正文上方改动条回滚）');
    };

    const replaceSelection = (rawContent: string) => {
      const prose = extractWritableProse(rawContent);
      if (!prose) {
        message.warning('该回复暂无可替换的正文内容');
        return;
      }
      const ed = editorRef.current;
      if (!ed?.state?.selection) {
        message.error('编辑器尚未就绪，请稍后再试');
        return;
      }
      const { from, to } = ed.state.selection;
      if (from === to) {
        message.info('请先在左侧正文中选中要替换的段落，再点击「替换选区」');
        return;
      }
      const paragraphs = prose
        .split(/\n+/)
        .map((p) => p.trim())
        .filter(Boolean)
        .map((p) => `<p>${p.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')}</p>`)
        .join('');
      const beforeText = ed.state.doc.textBetween(from, to, '\n');
      ed.chain().focus().deleteRange({ from, to }).insertContentAt(from, paragraphs || prose).run();
      highlightAiChange(ed, from, ed.state.selection.from);
      emitPanelWriteTrace('面板替换选区', beforeText, prose);
      unsavedRef.current();
      message.success('已替换当前选中段落（可在正文上方改动条回滚）');
    };

    useAIContextStore.getState().registerContext({
      scope: 'editor',
      targetId: String(activeNovelId),
      targetTitle: novelTitle,
      subLabel,
      chapterId,
      // 菜单合并：编辑器上下文不再注入快捷芯片（续写/润色/检查/推演各有唯一入口）
      messageActions: [
        {
          id: 'append-to-body',
          label: '追加到正文',
          title: '将此回复直接追加写入当前章节末尾',
          onClick: (content) => appendToBody(content),
        },
        {
          id: 'replace-selection',
          label: '替换选区',
          title: '用此回复替换左侧编辑器当前选中的段落',
          onClick: (content) => replaceSelection(content),
        },
      ],
      buildExtraContext: () => {
        const selectedText = getSelectionText();
        const extraLines: string[] = [];
        const extraItems: Array<{
          id: string; label: string; kind: string; chars?: number; removable?: boolean; preview?: string;
        }> = [];
        // 四维创作经验默认注入，但必须可见、可关（设置里可关，也在「本轮上下文」里列出来）
        const evolutionEnabled = useSettingsStore.getState().aiContextEvolutionEnabled !== false;
        if (evolutionEnabled && evolutionBlockRef.current) {
          extraLines.push(evolutionBlockRef.current);
          extraItems.push({
            id: 'evolution',
            label: '四维创作经验',
            kind: 'auto',
            chars: evolutionBlockRef.current.length,
            removable: true,
            preview: evolutionBlockRef.current.slice(0, 160),
          });
        }
        if (selectedText) {
          extraLines.push(`【作者当前在编辑器选中的正文片段（优先针对此片段处理）】\n"""\n${selectedText.slice(0, 2000)}\n"""`);
          extraItems.push({
            id: 'selection',
            label: '选中片段',
            kind: 'explicit',
            chars: selectedText.length,
            removable: false,
            preview: selectedText.slice(0, 160),
          });
        }
        return {
          scope: 'editor',
          novelId: activeNovelId,
          chapterId,
          selectedText,
          extraPromptBlock: extraLines.join('\n\n'),
          extraItems,
        };
      },
    });

  }, [activeNovelId, novelTitle, subLabel, chapterId, chapterTitle]);
}
