/**
 * useInlineAI — 内联 AI 浮层 + 润色 Hook
 * 从 ChapterEditor.tsx 提取（原行 797-978）
 *
 * 职责：
 *  1. 监听编辑器选区，显示内联 AI 浮层
 *  2. 处理内联 AI 操作（续写、扩写、缩写等）
 *  3. 润色面板状态与操作
 */
import { useState, useEffect, useCallback, useRef } from 'react';
import { Editor } from '@tiptap/react';
import { message } from 'antd';
import { aiChatStream } from '../../../api/ai';
import { resolveCreativePanelEndpoint } from '../../../api/agentTierEntry';
import type { AiChangeSnapshot } from '../extensions/AiChangeHighlight';
import {
  aiChangeHighlightKey,
  clearAiChangeHighlight,
  highlightAiChange,
} from '../extensions/AiChangeHighlight';
import { type StyleProfile } from '../../../utils/styleProfile';
import { buildAISystemPrompt, type CanonicalContext } from '../../../utils/assembleAIContext';
import { getEditorContext } from '../../../api/canonical';
import { assembleContext } from '../../../utils/contextAssembly';
import { INLINE_AI_ACTIONS } from '../editorTypes';
import type { InlineAIPopupState, InlineAIResultState } from '../editorTypes';
import { classifyAIError } from '@/utils/aiErrorHandler';
import { useConnectionStore } from '@/stores/useConnectionStore';
import {
  captureSelectionAnchor,
  resolveSelectionAnchor,
  ANCHOR_BLOCK_MESSAGES,
  type SelectionAnchor,
} from './selectionAnchor';

/**
 * G-01 闭环：基于前文和选区文本分析叙事视角，生成硬性人称锁定指令
 */
export function detectPerspectiveDirective(precedingText: string, targetText: string): string {
  const combined = (precedingText + ' ' + targetText).slice(-3000);
  const narrationOnly = combined.replace(/“[^”]*”|"[^"]*"/g, '');
  const firstPersonMatches = narrationOnly.match(/我|我们|俺|在下|鄙人/g) || [];
  const thirdPersonMatches = narrationOnly.match(/他|她|他们|她们/g) || [];

  if (firstPersonMatches.length >= 2 && firstPersonMatches.length >= thirdPersonMatches.length * 0.8) {
    return '\n\n【叙事视角硬性约束 - 最高优先级】：当前篇章/段落为【第一人称主视角（以“我”为叙述者）】。严禁擅自篡改或切换视角！所有未加引号的旁白、心理活动和动作描写必须严格保持第一人称“我”，绝对禁止将“我”替换为第三人称（如“他/她”或主角人物名称）！';
  }
  if (thirdPersonMatches.length >= 2 || (thirdPersonMatches.length >= 1 && firstPersonMatches.length === 0)) {
    return '\n\n【叙事视角硬性约束 - 最高优先级】：当前篇章/段落为【第三人称视角】。除人物角色直接引语/台词对话外，叙事旁白严禁随意跳跃为第一人称“我”，严格保持第三人称客观叙述！';
  }
  return '';
}

/**
 * 选区 AI 上下文口径：contextEnabled 只控制章节正文前文。
 * 关（默认、按本书记忆）= 只送选区本身，不塞本章前 2000 字、不塞选区前 1500 字；
 * 开 = 才带章首 + 前文。选区本身是作者显式划的，属显式引用，两种状态都带。
 * 人物/关系/世界/时间线等非正文上下文（Canonical）默认接通，不受此开关影响。
 */
export function buildInlineContext(input: {
  contextEnabled?: boolean;
  contextCharCount?: number;
  selectedText: string;
  precedingText?: string;
  chapterHead?: string;
  selectedLabel?: string;
}): { contextBlock: string; precedingForPrompt: string; chapterHeadForPrompt: string; contextNote: string } {
  const label = input.selectedLabel || '当前选中内容';
  if (!input.contextEnabled) {
    return {
      contextBlock: `\n\n【${label}】：\n${input.selectedText}\n\n`,
      precedingForPrompt: '',
      chapterHeadForPrompt: '',
      contextNote: `本轮仅带选区（${input.selectedText.length} 字）+ 非正文上下文（人物/设定）· 正文前文未带入`,
    };
  }
  const budget = Math.max(500, Math.min(30000, input.contextCharCount || 2000));
  const precedingForPrompt = (input.precedingText || '').slice(-budget);
  const chapterHeadForPrompt = (input.chapterHead || '').slice(0, Math.min(2000, budget));
  return {
    contextBlock: precedingForPrompt
      ? `\n\n【前文上下文（光标位置之前的内容）】：\n${precedingForPrompt}\n\n【${label}】：\n${input.selectedText}\n\n`
      : `\n\n【${label}】：\n${input.selectedText}\n\n`,
    precedingForPrompt,
    chapterHeadForPrompt,
    contextNote: `本轮带选区（${input.selectedText.length} 字）+ 前文 ${precedingForPrompt.length} 字 + 章首 ${chapterHeadForPrompt.length} 字 · 上下文关联已开`,
  };
}

/* ========== Hook 参数接口 ========== */
export interface UseInlineAIParams {
  editor: Editor | null;
  chapterTitle: string;
  activeStyleProfile: StyleProfile | null;
  selectedModel: string;
  setAiTab?: (tab: string) => void;
  canonicalContext?: CanonicalContext | null;
  currentChapterOrder?: number;
  /** 当前作品 id（记忆隔离：内联 AI 召回/写入按 novel 归属，不落 global） */
  novelId?: string;
  /** 锁定选中文本：若非空则优先使用该文本而非当前动态选区 */
  lockedSelectedText?: string;
  /** 锁定当时的选区位置（与 lockedSelectedText 同源；采纳定位靠它，不靠当前选区） */
  lockedSelection?: { from: number; to: number; text: string } | null;
  /** 当前章节 id（采纳时核对没切章，切了就拦截不写） */
  chapterId?: string;
  /** 右侧 AI 助手面板是否折叠 */
  rightCollapsed?: boolean;
  /** 写作工作区是否折叠 */
  workbenchCollapsed?: boolean;
  /** 写作工作区宽度（px，仅 workbenchCollapsed=false 时生效） */
  workbenchWidth?: number;
  /** 双流派融合⑤：AI 改动写入正文后回调（参数为改动后的文本），用于触发「创作后回写设定」 */
  onAiEditApplied?: (afterText: string) => void;
  /** 正文前文开关。关（默认）时划词/润色只送选区本身；非正文上下文默认带入。 */
  contextEnabled?: boolean;
  contextCharCount?: number;
}

/* ========== Hook 返回值接口 ========== */
export interface UseInlineAIReturn {
  inlineAIPopup: InlineAIPopupState;
  inlineAIResult: InlineAIResultState;
  setInlineAIResult: React.Dispatch<React.SetStateAction<InlineAIResultState>>;
  polishMode: boolean;
  polishStyle: string;
  setPolishStyle: (v: string) => void;
  polishResult: string;
  polishThinking: string;
  polishLoading: boolean;
  polishSelectedText: string;
  setPolishMode: (v: boolean) => void;
  setPolishResult: (v: string) => void;
  setPolishSelectedText: (v: string) => void;
  handleInlineAI: (action: typeof INLINE_AI_ACTIONS[0]) => Promise<void>;
  stopInlineAI: () => void;
  applyInlineResult: (overrideContent?: string) => void;
  handlePolish: () => Promise<void>;
  /** P0-2 标注数据：本轮润色带了什么（浮层/面板渲染用） */
  polishContextNote: string;
  stopPolish: () => void;
  applyPolishResult: (overrideContent?: string) => void;
  openPolishWithSelection: () => void;
  /** 双流派融合③：AI 改动快照（最新一条在末尾），供「对比/回滚」使用 */
  aiChangeSnapshots: AiChangeSnapshot[];
  /** 回滚最近一次 AI 改动；区间已被后续编辑改动到无法定位时返回 false */
  rollbackLastAiChange: () => boolean;
  /** 作者确认改动没问题：清掉高亮与快照 */
  dismissAiChange: () => void;
  /** 全篇 AI 改动应用（内阁终审润色/成果物导入），带对比条与可回滚快照 */
  applyWholeDocumentAiEdit: (newContent: string, label: string) => boolean;
}

/* ========== Hook ========== */
export function useInlineAI({
  editor,
  chapterTitle,
  activeStyleProfile: _activeStyleProfile,
  selectedModel,
  canonicalContext,
  currentChapterOrder,
  novelId,
  lockedSelectedText,
  lockedSelection,
  chapterId,
  rightCollapsed = false,
  workbenchCollapsed = false,
  workbenchWidth = 0,
  onAiEditApplied,
  contextEnabled = false,
  contextCharCount = 2000,
}: UseInlineAIParams): UseInlineAIReturn {
  /* ---- 内联AI浮层状态 ---- */
  const [inlineAIPopup, setInlineAIPopup] = useState<InlineAIPopupState>({
    visible: false, x: 0, y: 0, text: '',
  });
  const [inlineAIResult, setInlineAIResult] = useState<InlineAIResultState>({
    visible: false, x: 0, y: 0, title: '', content: '', originalText: '', loading: false,
  });

  /* ---- 润色面板状态 ---- */
  const [polishMode, setPolishMode] = useState(false);
  const [polishStyle, setPolishStyle] = useState('default');
  const [polishResult, setPolishResult] = useState('');
  const [polishThinking, setPolishThinking] = useState('');
  const [polishLoading, setPolishLoading] = useState(false);
  const [polishSelectedText, setPolishSelectedText] = useState('');
  const [polishContextNote, setPolishContextNote] = useState('');

  const inlineAbortRef = useRef<AbortController | null>(null);
  // 非正文上下文默认接通：人物/关系/世界/时间线按作品拉取缓存，
  // 不随正文前文开关关闭；拉不到不阻断选区 AI。
  const canonicalCacheRef = useRef<{ novelId: string; ctx: CanonicalContext | null }>({
    novelId: '',
    ctx: null,
  });
  const resolveCanonicalContext = useCallback(async (): Promise<CanonicalContext | null> => {
    if (canonicalContext) return canonicalContext;
    if (!novelId) return null;
    if (canonicalCacheRef.current.novelId === novelId && canonicalCacheRef.current.ctx) {
      return canonicalCacheRef.current.ctx;
    }
    try {
      const ctx = await getEditorContext(novelId, currentChapterOrder);
      canonicalCacheRef.current = { novelId, ctx };
      return ctx;
    } catch {
      return null;
    }
  }, [canonicalContext, novelId, currentChapterOrder]);
  const polishAbortRef = useRef<AbortController | null>(null);

  // 当全局右键菜单打开时，自动收起内联划词浮层，防止双浮层在选区上方重叠打架
  useEffect(() => {
    const onCtxOpened = () => {
      setInlineAIPopup((prev) => (prev.visible ? { ...prev, visible: false } : prev));
    };
    window.addEventListener('ctx-menu:opened', onCtxOpened);
    return () => window.removeEventListener('ctx-menu:opened', onCtxOpened);
  }, []);

  const stopInlineAI = useCallback(() => {
    if (inlineAbortRef.current) {
      inlineAbortRef.current.abort();
      inlineAbortRef.current = null;
    }
    setInlineAIResult((prev) => ({
      ...prev,
      loading: false,
      content: prev.content ? `${prev.content}\n（已停止生成）` : '（已停止生成）',
    }));
  }, []);

  const stopPolish = useCallback(() => {
    if (polishAbortRef.current) {
      polishAbortRef.current.abort();
      polishAbortRef.current = null;
    }
    setPolishLoading(false);
  }, []);

  /* ---- 动态计算编辑器可用边界（自适应任意面板布局） ---- */
  const computeEditorBounds = () => {
    const tiptap = document.querySelector<HTMLElement>('.tiptap');
    const editorRect = tiptap?.getBoundingClientRect();
    if (!editorRect) return { left: 0, width: Infinity };

    // 左侧不再有编辑器内 280px 目录抽屉（目录已桥进壳侧栏），可用区从根容器左缘起算
    const rightPanelWidth = (workbenchCollapsed ? 0 : workbenchWidth + 4) + (rightCollapsed ? 0 : 360);

    // 以视口为基准计算可用区域
    const rootLeft = editorRect.left;       // 编辑器根容器左边缘（视口坐标）
    const rootRight = rootLeft + editorRect.width;  // 根容器右边缘
    const availLeft = 0;                    // 可用区左边界（相对于根容器）
    const availRight = Math.min(rootRight - rootLeft, editorRect.width - rightPanelWidth); // 可用区右边界
    const availWidth = Math.max(availRight - availLeft, 0);

    return { left: availLeft, width: availWidth };
  };

  /** 发起 AI 改写时的定位锚（位置+原文+前后文指纹+章节）：采纳只认它，
      不认当前选区、不搜第一处相同文字，核不准就拦截（见 selectionAnchor） */
  const selectionAnchorRef = useRef<SelectionAnchor | null>(null);
  const chapterIdRef = useRef(chapterId || '');
  useEffect(() => { chapterIdRef.current = chapterId || ''; }, [chapterId]);

  /* ---- 监听编辑器选中文本，显示内联AI浮层 ---- */
  /* 延迟隐藏浮层的那个定时器必须留句柄，两个理由各对应一种坏法：
     ① 卸载时不清 → 200ms 后往已经卸载的树上 setState；
     ② 连续选区变化会叠出好几个"200ms 后隐藏"，其中任一个都能把用户刚选中的
        浮层关掉（取消旧选区 → 200ms 内选中新一段文字 → 旧定时器照旧开火）。
     "隐藏"这件事只允许最后一个定时器说话。 */
  const hidePopupTimerRef = useRef<number | null>(null);
  /** 组件还在不在：流式失败时那个 1.5s 兜底回写要判它 */
  const aliveRef = useRef(true);
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      if (hidePopupTimerRef.current !== null) window.clearTimeout(hidePopupTimerRef.current);
      hidePopupTimerRef.current = null;
    };
  }, []);

  useEffect(() => {
    const handleSelectionChange = () => {
      // 查找替换栏开着时不弹选区浮层：跳转匹配的程序化选中不是用户要改写
      if ((window as any).__libaiFindReplaceOpen) {
        setInlineAIPopup((p) => ({ ...p, visible: false }));
        return;
      }
      const { from, to, empty } = editor?.state.selection || { from: 0, to: 0, empty: true };
      if (empty || !editor) {
        // 延迟隐藏，避免点击浮层按钮时立即消失
        if (hidePopupTimerRef.current !== null) window.clearTimeout(hidePopupTimerRef.current);
        hidePopupTimerRef.current = window.setTimeout(() => {
          hidePopupTimerRef.current = null;
          setInlineAIPopup((p) => ({ ...p, visible: false }));
        }, 200);
        return;
      }
      // 下面要么显示浮层、要么什么都不做，两种情况都不该再让在飞的"隐藏"开火
      if (hidePopupTimerRef.current !== null) {
        window.clearTimeout(hidePopupTimerRef.current);
        hidePopupTimerRef.current = null;
      }
      const text = editor.state.doc.textBetween(from, to, ' ');
      if (text.trim().length > 0 && text.trim().length < 5000) {
        // 获取选区的视口坐标
        const coords = editor.view.coordsAtPos(from);
        const editorRect = document.querySelector<HTMLElement>('.tiptap')?.getBoundingClientRect();
        if (editorRect) {
          const bounds = computeEditorBounds();
          // Popper 式边界碰撞修正：左右两侧均动态适配
          const POPUP_HALF_WIDTH = 180; // 浮层约 360px 宽，一半为 180
          let x = coords.left - editorRect.left;
          if (x < bounds.left + POPUP_HALF_WIDTH) x = bounds.left + POPUP_HALF_WIDTH;
          if (bounds.width > 0 && x > bounds.left + bounds.width - POPUP_HALF_WIDTH)
            x = bounds.left + bounds.width - POPUP_HALF_WIDTH;
          setInlineAIPopup({
            visible: true,
            x,
            y: coords.top - editorRect.top,
            text: text.trim(),
            below: coords.top < 210,
          });
        }
      }
    };

    editor?.on('selectionUpdate', handleSelectionChange);
    return () => {
      editor?.off('selectionUpdate', handleSelectionChange);
      // 换编辑器实例（切章节）时，旧实例留下的"200ms 后隐藏"不能再作用到新正文上
      if (hidePopupTimerRef.current !== null) window.clearTimeout(hidePopupTimerRef.current);
      hidePopupTimerRef.current = null;
    };
  }, [editor]);

  /* ---- 内联AI操作处理 ---- */
  const handleInlineAI = async (action: typeof INLINE_AI_ACTIONS[0]) => {
    const selectedText = lockedSelectedText || inlineAIPopup.text;
    if (!selectedText || !editor) return;

    /* 定位锚：锁定段用锁定当时的位置，普通选区用当前选区；
       两者原文对不上（锁定后又选了别的段）时绝不拿当前选区位置冒充，
       退到全文唯一命中，多处相同/找不到就明示重选，不带猜的位置生成。 */
    const anchorRange = lockedSelectedText
      ? (lockedSelection && lockedSelection.text.trim() === lockedSelectedText.trim()
          ? { from: lockedSelection.from, to: lockedSelection.to }
          : null)
      : { from: editor.state.selection.from, to: editor.state.selection.to };
    const anchor = captureSelectionAnchor(
      editor.state.doc, anchorRange, selectedText, chapterIdRef.current,
    );
    if (!anchor) {
      message.warning('定位不到要改写的那一段（可能已被改动，或正文里有多处相同文字），请重新选中那一段再改写');
      return;
    }
    selectionAnchorRef.current = anchor;

    setInlineAIPopup({ visible: false, x: 0, y: 0, text: '' });

    // 润色操作：记录选区并同步润色模式，同时触发内联 Hunk 审查生成
    if (action.label === '润色') {
      setPolishSelectedText(selectedText);
      setPolishMode(true);
    }

    const editorRect = document.querySelector<HTMLElement>('.tiptap')?.getBoundingClientRect();
    const coords = editor.view.coordsAtPos(anchor.from);
    // Popper 式边界碰撞修正（动态适配任意面板布局）
    const bounds = computeEditorBounds();
    const POPUP_HALF_WIDTH = 200; // 结果面板约 400px 宽
    let x = editorRect ? coords.left - editorRect.left : 200;
    if (bounds.width > 0) {
      if (x < bounds.left + POPUP_HALF_WIDTH) x = bounds.left + POPUP_HALF_WIDTH;
      if (x > bounds.left + bounds.width - POPUP_HALF_WIDTH) x = bounds.left + bounds.width - POPUP_HALF_WIDTH;
    } else {
      if (x < POPUP_HALF_WIDTH) x = POPUP_HALF_WIDTH;
    }
    const y = editorRect ? coords.bottom - editorRect.top + 8 : 100;

    setInlineAIResult({
      visible: true, x, y,
      title: `AI ${action.label}`,
      content: '',
      originalText: selectedText,
      loading: true,
    });

    let wasAborted = false;
    try {
      // P0-2：关时不读整章/前文进 prompt，只送选区本身（显式引用）。
      const from = anchor.from;
      const inlineCtx = buildInlineContext({
        contextEnabled,
        contextCharCount,
        selectedText,
        precedingText: contextEnabled
          ? editor.state.doc.textBetween(Math.max(0, from - Math.max(500, contextCharCount)), from, ' ').trim()
          : '',
        chapterHead: contextEnabled ? editor.getText().slice(0, 2000) : '',
      });
      setInlineAIResult((prev) => ({ ...prev, contextNote: inlineCtx.contextNote }));
      const editorContent = inlineCtx.chapterHeadForPrompt;
      const baseSystemPrompt = contextEnabled
        ? `你是一个专业的中文小说写作AI助手。当前章节标题：${chapterTitle}。当前章节内容摘要：${editorContent}。请全流程使用100%简体中文，严禁使用英文，严禁输出系统指令或自检草稿，直接给出中文生成结果，不要多余解释。`
        : `你是一个专业的中文小说写作AI助手。当前章节标题：${chapterTitle}。本轮未提供章节正文（上下文关联已关），只根据作者选中的文本处理，不要假装读过本章。请全流程使用100%简体中文，严禁使用英文，严禁输出系统指令或自检草稿，直接给出中文生成结果，不要多余解释。`;
      // G-003: 统一上下文组装 (Style+Governance via assembleContext)
      const ctx = assembleContext({ userInstruction: selectedText, chapterContent: editorContent.slice(0, 1000) });
      const styleGov = ctx.sections.filter(s => s.type === 'style' || s.type === 'governance').map(s => s.content).join('\n\n');
      const enhancedBase = styleGov ? `${baseSystemPrompt}\n\n${styleGov}` : baseSystemPrompt;
      const perspectiveDirective = detectPerspectiveDirective(inlineCtx.precedingForPrompt, selectedText);
      const enhancedBaseWithPerspective = enhancedBase + perspectiveDirective;

      // Canonical 非正文上下文（人物/关系/世界/时间线）默认接通，不随正文开关关
      const systemPrompt = buildAISystemPrompt(
        enhancedBaseWithPerspective,
        await resolveCanonicalContext(),
        currentChapterOrder,
      );
      const contextBlock = inlineCtx.contextBlock;

      const messages = [
        { role: 'system', content: systemPrompt },
        { role: 'user', content: action.prompt + contextBlock },
      ];

      // 使用流式 API
      let accumulatedContent = '';
      let accumulatedThinking = '';
      let streamToolDecision: InlineAIResultState['toolDecision'] = undefined;
      let streamSources: InlineAIResultState['sources'] = undefined;
      let streamUsage: InlineAIResultState['usage'] = undefined;

      const chatEndpoint = await resolveCreativePanelEndpoint();
      const abortController = new AbortController();
      inlineAbortRef.current = abortController;
      await new Promise<void>((resolve, reject) => {
        aiChatStream(
          messages,
          { temperature: 1, modelId: selectedModel, endpoint: chatEndpoint, signal: abortController.signal, novelId: novelId ? Number(novelId) : undefined },
          {
            onChunk: (accumulated: string) => {
              accumulatedContent = accumulated;
              setInlineAIResult((prev) => ({ ...prev, content: accumulatedContent }));
            },
            onThinking: (thinking: string) => {
              accumulatedThinking = thinking;
              setInlineAIResult((prev) => ({ ...prev, thinking: accumulatedThinking }));
            },
            onToolDecision: (td) => {
              streamToolDecision = td;
              setInlineAIResult((prev) => ({ ...prev, toolDecision: td }));
            },
            onSources: (srcs) => {
              streamSources = srcs;
              setInlineAIResult((prev) => ({ ...prev, sources: srcs }));
            },
            onDone: (usage, finalData) => {
              streamUsage = usage ?? undefined;
              if (finalData?.thinking) accumulatedThinking = finalData.thinking;
              if (finalData?.toolDecision) streamToolDecision = finalData.toolDecision;
              if (finalData?.sources) streamSources = finalData.sources;
              if (finalData?.aborted) wasAborted = true;
              resolve();
            },
            onError: (error: string) => {
              reject(new Error(error));
            },
          },
        );
      });

      if (wasAborted || abortController.signal.aborted) {
        setInlineAIResult((prev) => ({
          ...prev,
          content: accumulatedContent ? `${accumulatedContent}（已停止生成）` : '（已停止生成）',
          loading: false,
          thinking: accumulatedThinking,
          toolDecision: streamToolDecision,
          sources: streamSources,
          usage: streamUsage,
        }));
        return;
      }

      setInlineAIResult((prev) => ({
        ...prev,
        content: accumulatedContent || '操作完成',
        loading: false,
        thinking: accumulatedThinking,
        toolDecision: streamToolDecision,
        sources: streamSources,
        usage: streamUsage,
      }));
    } catch (err: any) {
      if (err?.name === 'AbortError' || inlineAbortRef.current?.signal.aborted || wasAborted) {
        return;
      }
      // V27.2：失败就报失败。原来这里在 1.5s 后伪造一段
      // "[xx结果] 这是AI对选中内容的xx结果…原始文本：xxx"填进结果框，
      // 而「采纳」会把它写进正文——后端没连上时作者点一下就污染了稿子。
      // content 留空，采纳守卫（!content）自然拒绝；错误文案单独一个字段渲染。
      const classified = classifyAIError(err, {
        backendUnreachable: useConnectionStore.getState().isOnline === false,
      });
      setTimeout(() => {
        // 1.5s 足够用户切走章节/关掉编辑器；树没了就不许再往它身上写状态
        if (!aliveRef.current) return;
        setInlineAIResult((prev) => ({
          ...prev,
          content: '',
          error: `AI 未返回内容：${classified.short}`,
          loading: false,
        }));
      }, 1500);
    } finally {
      inlineAbortRef.current = null;
    }
  };

  /* ---- 双流派融合②③：AI 改动快照 + 高亮 + 回滚 ----
     快照只记「改动前原文」，位置交给 ProseMirror decoration 自己 map——
     作者在 AI 改动之后还会继续手改，硬记 position 必然漂移。 */
  const [aiChangeSnapshots, setAiChangeSnapshots] = useState<AiChangeSnapshot[]>([]);


  // 双流派融合⑤：改动采纳后通知外层（走 ref，避免回调身份变化把 applyAiEdit 连环重建）
  const onAiEditAppliedRef = useRef(onAiEditApplied);
  useEffect(() => { onAiEditAppliedRef.current = onAiEditApplied; });
  // 菜单合并：统一面板「追加到正文/替换选区」写回也进同一留痕体系（AiChangeBar 对比/回滚）
  useEffect(() => {
    const onPanelWrite = (e: Event) => {
      const snap = (e as CustomEvent<AiChangeSnapshot>).detail;
      if (!snap?.id) return;
      setAiChangeSnapshots((prev) => [...prev.slice(-9), snap]);
      onAiEditAppliedRef.current?.(snap.after);
    };
    window.addEventListener('libai:panel-ai-write', onPanelWrite);
    return () => window.removeEventListener('libai:panel-ai-write', onPanelWrite);
  }, []);

  const applyAiEdit = useCallback((newText: string, label: string, expectedText?: string): boolean => {
    if (!editor || !newText) return false;
    const { from, to } = editor.state.selection;
    const before = editor.state.doc.textBetween(from, to, ' ');
    // 最后一道闸：要替换的原文与发起改写时的原文对不上，宁可不写
    if (expectedText !== undefined && before.trim() !== expectedText.trim()) return false;
    editor.chain().focus().deleteSelection().insertContent(newText).run();
    const endPos = editor.state.selection.from;
    highlightAiChange(editor, from, endPos);
    setAiChangeSnapshots((prev) => [
      ...prev.slice(-9),
      {
        id: `ac_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
        label,
        before,
        after: newText,
        at: new Date().toISOString(),
      },
    ]);
    onAiEditAppliedRef.current?.(newText);
    return true;
  }, [editor]);

  /** 全篇 AI 改动应用（内阁终审润色/成果物导入）：带对比条与可回滚快照 */
  const applyWholeDocumentAiEdit = useCallback((newContent: string, label: string): boolean => {
    if (!editor || !newContent) return false;
    const beforeText = editor.getText();
    const beforeHtml = editor.getHTML();
    editor.commands.setContent(newContent);
    const newEnd = editor.state.doc.content.size;
    highlightAiChange(editor, 0, newEnd);
    setAiChangeSnapshots((prev) => [
      ...prev.slice(-9),
      {
        id: `ac_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
        label,
        before: beforeText,
        after: editor.getText(),
        beforeHtml,
        at: new Date().toISOString(),
      },
    ]);
    onAiEditAppliedRef.current?.(newContent);
    return true;
  }, [editor]);

  /** 回滚最近一次 AI 改动：高亮区间由 decoration 持有，已被后续编辑 map 过 */
  const rollbackLastAiChange = useCallback((): boolean => {
    const snap = aiChangeSnapshots[aiChangeSnapshots.length - 1];
    if (!editor || !snap) return false;
    const ds = aiChangeHighlightKey.getState(editor.state);
    let from = -1;
    let to = -1;
    ds?.find().forEach((d: any) => {
      from = d.from;
      to = d.to;
    });
    if (from < 0 || to <= from) {
      if (snap.beforeHtml !== undefined) {
        editor.commands.setContent(snap.beforeHtml);
        clearAiChangeHighlight(editor);
        setAiChangeSnapshots((prev) => prev.slice(0, -1));
        message.success('已回滚全篇 AI 改动');
        return true;
      }
      if (snap.before !== undefined) {
        editor.commands.setContent(snap.before);
        clearAiChangeHighlight(editor);
        setAiChangeSnapshots((prev) => prev.slice(0, -1));
        message.success('已回滚全篇 AI 改动');
        return true;
      }
      message.warning('这段 AI 改动之后又被改动过，已经定位不到原来的区间，无法自动回滚');
      return false;
    }
    editor.chain().focus().setTextSelection({ from, to }).deleteSelection().insertContent(snap.before).run();
    clearAiChangeHighlight(editor);
    setAiChangeSnapshots((prev) => prev.slice(0, -1));
    message.success('已回滚这次 AI 改动');
    return true;
  }, [editor, aiChangeSnapshots]);

  const dismissAiChange = useCallback(() => {
    if (editor) clearAiChangeHighlight(editor);
    setAiChangeSnapshots([]);
  }, [editor]);

  /* ---- 采纳内联AI结果 ---- */
  const applyInlineResult = (overrideContent?: string) => {
    const textToApply = overrideContent ?? inlineAIResult.content;
    if (!editor || !textToApply) return;
    const anchor = selectionAnchorRef.current;
    if (!anchor) {
      message.warning('这份改写结果没有对应的原选段记录，为防覆盖错段，未写入正文。结果卡保留，可复制内容。');
      return;
    }
    const resolved = resolveSelectionAnchor(editor.state.doc, anchor, chapterIdRef.current);
    if (!resolved.ok) {
      // 拦截不关卡：作者能复制结果，或重新选中再改写
      message.warning(ANCHOR_BLOCK_MESSAGES[resolved.reason]);
      return;
    }
    editor.commands.setTextSelection({ from: resolved.from, to: resolved.to });
    const ok = applyAiEdit(textToApply, inlineAIResult.title || 'AI 改写', anchor.text);
    if (!ok) {
      message.warning(ANCHOR_BLOCK_MESSAGES.changed);
      return;
    }
    selectionAnchorRef.current = null;
    setInlineAIResult({ visible: false, x: 0, y: 0, title: '', content: '', originalText: '', loading: false });
    message.success('已采纳AI建议（可在正文中对比/回滚）');
  };

  /* ---- 润色操作 ---- */
  const handlePolish = async () => {
    const text = polishSelectedText || (editor ? editor.state.doc.textBetween(
      editor.state.selection.from, editor.state.selection.to, ' '
    ) : '');
    // P0-2：无选区不自动抓本章前 300 字当润色对象（正文不自动进模型）；
    // 要润色整段请先划选，或在对话里显式引用本章。
    if (!text.trim()) {
      message.warning('请先在正文中划选要润色的文本（未选区时不会自动抓取本章正文）');
      return;
    }
    if (editor) {
      // 从选区浮层进润色时锚已在 handleInlineAI 记好（原文一致就沿用）；
      // 从润色面板直接发起时按当前选区捕获。定位不准不生成，免得采纳时猜。
      const existing = selectionAnchorRef.current;
      if (!existing || existing.text !== text.trim() || existing.chapterKey !== chapterIdRef.current) {
        const anchor = captureSelectionAnchor(
          editor.state.doc,
          { from: editor.state.selection.from, to: editor.state.selection.to },
          text,
          chapterIdRef.current,
        );
        if (!anchor) {
          message.warning('定位不到要润色的那一段（可能已被改动，或正文里有多处相同文字），请重新选中再润色');
          return;
        }
        selectionAnchorRef.current = anchor;
      }
    }
    setPolishLoading(true);
    setPolishResult('');
    setPolishThinking('');
    let wasAborted = false;
    try {
      // 与划词同一口径——关时只送待润色选区，不带章首/前文；非正文 Canonical 默认带。
      const from = editor ? editor.state.selection.from : 0;
      const inlineCtx = buildInlineContext({
        contextEnabled,
        contextCharCount,
        selectedText: text,
        precedingText: contextEnabled && editor
          ? editor.state.doc.textBetween(Math.max(0, from - Math.max(500, contextCharCount)), from, ' ').trim()
          : '',
        chapterHead: contextEnabled ? (editor?.getText().slice(0, 2000) || '') : '',
        selectedLabel: '待润色正文',
      });
      setPolishContextNote(inlineCtx.contextNote);
      const editorContent = inlineCtx.chapterHeadForPrompt;
      const baseSystemPrompt = contextEnabled
        ? `你是一个专业的中文小说写作AI助手。当前章节标题：${chapterTitle}。当前章节内容摘要：${editorContent}。请全流程使用100%简体中文对用户提供的文本进行润色，风格：${polishStyle}，强度：0.7。严禁使用英文，严禁输出系统指令或自检草稿，直接给出中文润色结果，不要多余解释。`
        : `你是一个专业的中文小说写作AI助手。当前章节标题：${chapterTitle}。本轮未提供章节正文（上下文关联已关），只润色作者选中的文本。请全流程使用100%简体中文对用户提供的文本进行润色，风格：${polishStyle}，强度：0.7。严禁使用英文，严禁输出系统指令或自检草稿，直接给出中文润色结果，不要多余解释。`;
      const polishCtx = assembleContext({ userInstruction: text, chapterContent: editorContent.slice(0, 800) });
      const polishStyleGov = polishCtx.sections.filter(s => s.type === 'style' || s.type === 'governance').map(s => s.content).join('\n\n');
      const polishEnhancedBase = polishStyleGov ? `${baseSystemPrompt}\n\n${polishStyleGov}` : baseSystemPrompt;
      const perspectiveDirective = detectPerspectiveDirective(inlineCtx.precedingForPrompt, text);
      const polishEnhancedBaseWithPerspective = polishEnhancedBase + perspectiveDirective;
      const systemPrompt = buildAISystemPrompt(
        polishEnhancedBaseWithPerspective,
        await resolveCanonicalContext(),
        currentChapterOrder,
      );

      const contextBlock = inlineCtx.precedingForPrompt
        ? `【前文剧情上下文（仅供承接参考，不要改动前文）】：\n${inlineCtx.precedingForPrompt}\n\n`
        : '';
      const userPrompt = `${contextBlock}【待润色正文】：\n${text}\n\n【润色要求】：在严格保持上述人称视角与角色口吻的前提下进行润色，直接返回润色后的正文，不要包含前文剧情。`;

      const messages = [
        { role: 'system', content: systemPrompt },
        { role: 'user', content: userPrompt },
      ];

      let accumulatedContent = '';

      const chatEndpoint = await resolveCreativePanelEndpoint();
      const abortController = new AbortController();
      polishAbortRef.current = abortController;
      await new Promise<void>((resolve, reject) => {
        aiChatStream(
          messages,
          { temperature: 1, modelId: selectedModel, endpoint: chatEndpoint, signal: abortController.signal, novelId: novelId ? Number(novelId) : undefined },
          {
            onChunk: (accumulated: string) => {
              accumulatedContent = accumulated;
              setPolishResult(accumulatedContent);
            },
            onThinking: (thinking: string) => {
              setPolishThinking(thinking);
            },
            onDone: (_usage, finalData) => {
              if (finalData?.aborted) wasAborted = true;
              resolve();
            },
            onError: (error: string) => {
              reject(new Error(error));
            },
          },
        );
      });
      if (wasAborted || abortController.signal.aborted) {
        setPolishLoading(false);
        return;
      }
    } catch (err: any) {
      if (err?.name === 'AbortError' || polishAbortRef.current?.signal.aborted || wasAborted) {
        return;
      }
      // V27.2：不再伪造"[润色结果] 对以下文本进行了xx风格润色：…"
      // ——那段东西会被 applyPolishResult 原样替换进正文（还会把原文截到 200 字）。
      const classified = classifyAIError(err, {
        backendUnreachable: useConnectionStore.getState().isOnline === false,
      });
      setPolishResult('');
      message.error(`润色失败：${classified.short}`);
    } finally {
      polishAbortRef.current = null;
      setPolishLoading(false);
    }
  };

  const applyPolishResult = (overrideContent?: string) => {
    const textToApply = overrideContent ?? polishResult;
    if (!editor || !textToApply) return;
    const anchor = selectionAnchorRef.current;
    if (!anchor) {
      message.warning('这份润色结果没有对应的原选段记录，为防覆盖错段，未写入正文。');
      return;
    }
    const resolved = resolveSelectionAnchor(editor.state.doc, anchor, chapterIdRef.current);
    if (!resolved.ok) {
      message.warning(ANCHOR_BLOCK_MESSAGES[resolved.reason]);
      return;
    }
    editor.commands.setTextSelection({ from: resolved.from, to: resolved.to });
    const ok = applyAiEdit(textToApply, 'AI 润色', anchor.text);
    if (!ok) {
      message.warning(ANCHOR_BLOCK_MESSAGES.changed);
      return;
    }
    selectionAnchorRef.current = null;
    setPolishResult('');
    setPolishMode(false);
    setPolishSelectedText('');
    message.success('已采纳润色结果（可在正文中对比/回滚）');
  };

  const openPolishWithSelection = () => {
    if (editor) {
      const text = editor.state.doc.textBetween(
        editor.state.selection.from, editor.state.selection.to, ' '
      );
      setPolishSelectedText(text);
    }
    setPolishMode(true);
  };

  return {
    inlineAIPopup,
    inlineAIResult,
    setInlineAIResult,
    polishMode,
    polishStyle,
    setPolishStyle,
    polishResult,
    polishThinking,
    polishLoading,
    polishSelectedText,
    setPolishMode,
    setPolishResult,
    setPolishSelectedText,
    handleInlineAI,
    stopInlineAI,
    applyInlineResult,
    handlePolish,
    polishContextNote,
    stopPolish,
    applyPolishResult,
    openPolishWithSelection,
    // 双流派融合②③：AI 改动的可追溯与可撤销
    aiChangeSnapshots,
    rollbackLastAiChange,
    dismissAiChange,
    applyWholeDocumentAiEdit,
  };
}
