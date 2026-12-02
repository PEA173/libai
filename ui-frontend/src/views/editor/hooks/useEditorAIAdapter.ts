/**
 * useEditorAIAdapter — 章节编辑器的统一 AI 上下文适配器（阶段 2）
 *
 * 职责：
 * - 在 ChapterEditor 挂载期间向 useAIContextStore 注册当前作品/章节上下文；
 * - 向统一 AI 助手注入编辑器专属快捷指令芯片（续写、润色、逻辑检查、章末钩子）；
 * - 向统一 AI 助手每条回复注入一键写回动作（「追加到正文」「替换选区」）；
 * - 实时把当前选区与最新草稿尾段提供给统一 AI 助手的上下文装配器。
 */
import { useEffect, useRef } from 'react';
import { message } from 'antd';
import { useAIContextStore } from '@/stores/useAIContextStore';
import { creativeEvolutionApi } from '@/api/creative';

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
  chapterContent,
  editor,
  debouncedSetUnsaved,
}: UseEditorAIAdapterParams) {
  const editorRef = useRef(editor);
  editorRef.current = editor;
  const contentRef = useRef(chapterContent);
  contentRef.current = chapterContent;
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

  useEffect(() => {
    if (!activeNovelId) return;

    const getSelectionText = (): string => {
      const ed = editorRef.current;
      if (!ed?.state?.selection) return '';
      const { from, to } = ed.state.selection;
      if (from === to) return '';
      return ed.state.doc.textBetween(from, to, '\n').trim();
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
      unsavedRef.current();
      message.success('已追加写入当前章节正文');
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
      ed.chain().focus().deleteRange({ from, to }).insertContentAt(from, paragraphs || prose).run();
      unsavedRef.current();
      message.success('已替换当前选中段落');
    };

    useAIContextStore.getState().registerContext({
      scope: 'editor',
      targetId: String(activeNovelId),
      targetTitle: novelTitle,
      subLabel,
      chapterId,
      quickPrompts: [
        {
          id: 'editor-continue',
          label: '续写下一段',
          prompt: `请紧接《${novelTitle}》${subLabel}${chapterTitle ? `（${chapterTitle}）` : ''}当前结尾，自然续写 500 字左右正文，保持文风一致、画面感强、无多余解释。`,
        },
        {
          id: 'editor-polish',
          label: '润色去AI味',
          prompt: '请润色我当前选中的段落（若未选中则润色本章末尾 3 段），消除翻译腔与机械句式，增强动作细节与对白张力，直接输出润色后的正文。',
        },
        {
          id: 'editor-audit',
          label: '检查节奏与人设',
          prompt: `请审读《${novelTitle}》${subLabel}当前正文，指出人物动机、节奏拖沓点或设定冲突，并给出具体修改建议。`,
        },
        {
          id: 'editor-hook',
          label: '推演章末钩子',
          prompt: `基于${subLabel}当前剧情进展，给出 3 个强悬念的章末钩子设计方案，方便我挑选推进下一章。`,
        },
      ],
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
        const ed = editorRef.current;
        const liveText = typeof ed?.getText === 'function' ? ed.getText() : '';
        const plainDraft = (liveText || contentRef.current || '').replace(/<[^>]+>/g, '').trim();
        const extraLines: string[] = [];
        if (evolutionBlockRef.current) {
          extraLines.push(evolutionBlockRef.current);
        }
        if (selectedText) {
          extraLines.push(`【作者当前在编辑器选中的正文片段（优先针对此片段处理）】\n"""\n${selectedText.slice(0, 2000)}\n"""`);
        }
        if (plainDraft) {
          const tail = plainDraft.length > 1500 ? plainDraft.slice(-1500) : plainDraft;
          extraLines.push(`【编辑器最新实时草稿尾段（共 ${plainDraft.length} 字）】\n"""\n${tail}\n"""`);
        }
        return {
          scope: 'editor',
          novelId: activeNovelId,
          chapterId,
          selectedText,
          extraPromptBlock: extraLines.join('\n\n'),
        };
      },
    });

    return () => {
      useAIContextStore.getState().clearContext('editor');
    };
  }, [activeNovelId, novelTitle, subLabel, chapterId, chapterTitle]);
}
