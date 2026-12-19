/**
 * @deprecated 死文件（2026-12-19 功能漏排查 C-04 标注）：零生产引用，
 * 仅专属测试还在 import。AI 面板已统一为 GlobalAIAssistant 一个面板
 * 按上下文切换（见 components/ai/panelCapabilities.ts），不要再往
 * 本文件接新能力。本批先标注不删：整删需连带专属测试一起处理，
 * 与并行修复批同改易冲突，留待统一死代码清理批整删。
 */
/**
 * AIChatPanel.tsx
 * 右侧 AI 对话面板子组件 —— 从 ChapterEditor.tsx 拆分而出
 *
 * 功能：
 *  - 模型配置栏（Select 选择模型 + ModelStatusIndicator + 测试连接 + 模型配置展开面板）
 *  - 消息列表（用户/AI 气泡 + 来源审计标签 + 自动滚动到底部）
 *  - 输入区（联网搜索开关 + 上传文件/图片 + TextArea + 发送按钮）
 */
import React, { useRef, useEffect, useMemo, useState, useCallback } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { Button, Tooltip, Select, Input, Dropdown, Tag, message } from 'antd';
import {
  SendOutlined,
  LoadingOutlined,
  SettingOutlined,
  CloseCircleOutlined,
  DisconnectOutlined,
  PictureOutlined,
  PlayCircleOutlined,
  TagOutlined,
  ArrowDownOutlined,
  SearchOutlined,
  FileTextOutlined,
} from '@ant-design/icons';

import type { ThemeColors, AIMessage, ChatAnchor } from './editorTypes';
import ModelStatusIndicator from '../../components/ModelStatusIndicator';
import { buildConversationMarkdown } from '../../components/ai/ConversationExport';
import { AssistantFailureNotice } from '@/components/ai/AssistantFailureNotice';
// P1-9：Ctrl+F 迁入快捷键注册表（chat.find）
import { useRegisterShortcutHandler } from '../../hooks/useKeyboardShortcuts';
// 同步自全局 AI 助手的能力（2026-10-22 判据：安全权限类必同步、会话内容类按需同步）
import { AgentPermissionPicker } from '../../components/ai/AgentPermissionPicker';
// T-364：联网三态控件是三面板共用的同一份（共享件自带图标记法/文案/无障碍名）
import {
  ComposerWebSearchToggle,
  type WebSearchMode,
} from '../../components/ai/ComposerWebSearchToggle';
// P1-7：「规则」开关与联网同一颗家族；状态真源同样在共享件的单一存储键里
import {
  ComposerAuthorRulesToggle,
  type AuthorRulesMode,
} from '../../components/ai/ComposerAuthorRulesToggle';
import { ComposerLeaderModeToggle } from '../../components/ai/ComposerLeaderModeToggle';
// ===== T-363：以下七件是**共享件**，与全局面板 / 孵化面板同一份实现 =====
// 用户原话：「孵化ai、创作ai，总是和全局ai不一样」。这个面板以前自己拼步骤卡、
// 自己写输入区（antd Button 竖排）、没有排队、没有审批宿主、模型控件直接摸 AIModelControl；
// 现在一律从共享件取，本文件只保留业务差异（@锚定 / 联网 / 生图 / 辩论）。
import { ComposerBar } from '../../components/ai/ComposerBar';
import ContextMeter from '../../components/ai/ContextMeter';
import { InputContextMenu } from '../../components/ai/InputContextMenu';
import { useAssistantInputContextMenu } from '../../components/ai/assistant/useAssistantInputContextMenu';
import { MessageSteps } from '../../components/ai/MessageSteps';
import { MessageQueuePanel, useMessageQueue } from '../../components/ai/MessageQueue';
import { TracePanel } from '../../components/ai/TracePanel';
import { MemoryCapsuleEntry, MemoryCapsuleDrawer, MemoryCapsuleBody, useMemoryCapsule } from '../../components/ai/MemoryCapsuleEntry';
import { MEMORY_CAPSULE_HINT } from '../../design-system/copy/plainCopy';
import { ApprovalHost } from '../../components/ai/ApprovalHost';
import { nudgeApprovalPull } from '../../components/ai/AIWriteApprovalHost';
import { useAiPanelComposerSlot } from '../../components/ai/AiPanelFrame';
import { createPortal } from 'react-dom';
import { ModelManagerModal } from '../../components/ai/ModelManagerModal';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { useNovelStore } from '../../stores/useNovelStore';
import { zhErr } from '../../api/client';
import { aiApi } from '../../api/ai';
// P1 统一对话基座：渲染管线与样式与全局面板同源（chat-renderer 共享包）
import { renderMessageContent } from '../../components/ai/chat-renderer';
import { getMarkdownCSS } from '../../components/GlobalAIAssistant.css';
import {
  InspirationTab,
  CreativeListTab,
  FusionTab,
} from './CreativeAIPanels';
import { listFusionSessions, createFusionSession, addFusionAsset } from '../../api/fusion';
import type { InspirationObject } from '../../api/inspirationBox';
import { useDebateStore } from '../../stores/useDebateStore';
import { buildNovelCitationChips, citationTarget } from '../../components/ai/sourceCitations';
// T-217 三个入口统一落库（全局/孵化/创作面板共用 chat_threads + chat_messages）
import { useChatThread } from '../../components/ai/useChatThread';
import type { ChatThreadTarget } from '../../api/chatThreads';

/** 创作 AI Drawer 内嵌选项卡（就地展开，不跳转独立页面） */
export type CreativeAITabKey =
  | 'chat'
  | 'inspiration'
  | 'characters'
  | 'world'
  | 'outline'
  | 'reference'
  | 'fusion';

const { TextArea } = Input;

/* ========== Props 接口 ========== */

/**
 * 连接状态说明行的唯一判据（T-210 缺陷③）。
 *
 * 正常态由右侧 ModelStatusIndicator 的绿色胶囊表达一次就够了，旧实现在胶囊下面又画了
 * 一条绿色「✓ 已连接」横条 —— 同一状态说两遍还白占一行高度。所以：
 *   - success / idle：不出现任何说明行（返回 null）；
 *   - error：允许一行中性人话（不外泄 HTTP 码、端点名、内部错误串）。
 */
export function connectionBarCopy(
  status: 'idle' | 'success' | 'error',
  message?: string,
): { text: string } | null {
  if (status !== 'error') return null;
  const raw = (message || '').trim();
  const leaksInternal = /http\s*\d{3}|status\s*code|errno|traceback|[A-Z]{4,}_[A-Z_]+|\/api\//i.test(raw);
  if (!raw || leaksInternal || raw === '已连接') {
    return { text: '模型连接异常，请稍后再试；可点右侧状态灯重新测速' };
  }
  return { text: raw };
}

interface AIChatPanelProps {
  theme: ThemeColors;
  isDark: boolean;
  // 模型
  selectedModel: string;
  setSelectedModel: (v: string) => void;
  models: any[];
  handleModelChange: (modelId: string) => void;
  connectionStatus: 'idle' | 'success' | 'error';
  connectionMessage: string;
  modelConfigOpen: boolean;
  setModelConfigOpen: (v: boolean) => void;
  // 消息
  aiMessages: AIMessage[];
  setAiMessages: React.Dispatch<React.SetStateAction<AIMessage[]>>;
  aiInput: string;
  setAiInput: (v: string) => void;
  aiLoading: boolean;
  /** T-363：可指定这一条的内容（插话 / 排队发出），不传就发输入框里那一条 */
  handleSendMessage: (textOverride?: string) => Promise<void>;
  /** 双流派融合①：正文选区「问 AI」的自增信号——变化时切回对话页签并聚焦输入框 */
  sendToChatSignal?: number;
  handleClearChatHistory: () => Promise<void>;
  // 导航
  navigate: (path: string) => void;
  // V27 跨书参考通道
  referenceNovelIds: number[];
  setReferenceNovelIds: (v: number[]) => void;
  /** 联网三态（自动 / 强制 / 关）——真源在共享件的单一存储键里（T-364） */
  webSearchMode: WebSearchMode;
  setWebSearchMode: (mode: WebSearchMode) => void;
  /** P1-7：作者规则两态（开/关）——真源同上，ChapterEditor 持有并下传 */
  authorRulesMode?: AuthorRulesMode;
  setAuthorRulesMode?: (mode: AuthorRulesMode) => void;
  leaderMode?: boolean;
  setLeaderMode?: (next: boolean) => void;
  // 统一底座创作 AI：绑定当前作品/章节，供头部展示与选中文本联动
  currentNovelTitle?: string;
  currentChapterNo?: number;
  currentChapterTitle?: string;
  // 对选中文本/外部资料的收集动作（加入灵感/素材，走既有收集弹窗）
  onCollectSelection?: (text: string) => void;
  // 生图完成后插入编辑器正文（由 ChapterEditor 提供，落点在当前章节光标处/末尾）
  onInsertImage?: (imageHtml: string) => void;
  // 评审团讨论（内联模式）
  debateMode?: boolean;
  setDebateMode?: (v: boolean) => void;
  /** P1：停止当前流式生成（ChapterEditor abort chatAbortRef，已生成内容保留） */
  onStopStreaming?: () => void;
  /** P3：@上下文锚定（ChapterEditor 持有状态与注入，本面板只管 UI） */
  chatAnchors?: ChatAnchor[];
  onAddAnchor?: (type: ChatAnchor['type']) => void;
  onRemoveAnchor?: (idx: number) => void;
  onStartDebate?: (topic: string) => Promise<boolean>;
  debateTopic?: string;
  debateMessages?: any[];
  debateStatus?: string;
  debateLoading?: boolean;
  onDebateStep?: () => void;
  onDebateOracle?: (oracle: string) => Promise<boolean>;
  onDebateRefresh?: () => void;
  /** 点击事件消息时打开辩论面板 */
  onOpenDebate?: () => void;
  /** 消息发送完成后回调（用于辩论模式自动推进） */
  onSendMessage?: () => void;
  /** T-217 统一对话落库：本面板代表的对话范围（创作面板必须带 projectId + chapterId） */
  chatThread?: ChatThreadTarget | null;
}

/** 灵感来源类型 → 融合资产来源类型（资产层映射，不新建平行类型） */
function mapInspirationToFusionSource(src?: string): 'book' | 'inspiration' | 'analysis' | 'reading' | 'ranking' | 'ai_reader' | 'manual' | 'fusion_result' {
  switch (src) {
    case 'manual': return 'manual';
    case 'imported_work': return 'book';
    case 'analysis_result':
    case 'book_analysis': return 'analysis';
    case 'reading': return 'reading';
    case 'ranking': return 'ranking';
    case 'ai_reader': return 'ai_reader';
    case 'fusion_result': return 'fusion_result';
    default: return 'inspiration';
  }
}

/* ========== 组件 ========== */

/**
 * T-363：把本组件的输入区 portal 进壳（AiPanelFrame）的 ④ 区。
 * 创作面板的输入区在 AIChatPanel 内部（消息状态也在这里），而位置必须由三处共同的
 * 壳决定 —— 所以输入区「长什么样」归本文件，「放在哪」归壳。
 * 没有 slot（单独挂载本面板，例如单测）时就地渲染，行为不变。
 */
function ComposerPortal({ children }: { children: React.ReactNode }) {
  const slot = useAiPanelComposerSlot();
  if (!slot) return <>{children}</>;
  if (!slot.host) return null;
  return createPortal(children, slot.host);
}

export default function AIChatPanel(props: AIChatPanelProps) {
  const {
    theme: THEME,
    isDark,
    // 模型
    selectedModel,
    models,
    handleModelChange,
    connectionStatus,
    connectionMessage,
    modelConfigOpen,
    setModelConfigOpen,
    // 消息
    aiMessages,
    setAiMessages,
    aiInput,
    setAiInput,
    aiLoading,
    handleSendMessage,
    // 双流派融合①：正文选区「问 AI」
    sendToChatSignal = 0,
    // 导航
    navigate,
    // V27 跨书参考通道
    referenceNovelIds,
    setReferenceNovelIds,
    webSearchMode,
    setWebSearchMode,
    authorRulesMode = 'on',
    setAuthorRulesMode = () => {},
    leaderMode = false,
    setLeaderMode = () => {},
    // 统一底座创作 AI 绑定（头部已由 ChapterEditor 渲染，此处仅保留收集动作）
    onCollectSelection: _onCollectSelection,
    onInsertImage,
    // 评审团讨论（内联模式）
    debateMode = false,
    setDebateMode,
    onStopStreaming,
    // P3 @上下文锚定
    chatAnchors = [],
    onAddAnchor,
    onRemoveAnchor,
    onStartDebate,
    debateTopic,
    debateMessages = [],
    debateStatus = 'unknown',
    debateLoading = false,
    onDebateStep,
    onDebateOracle,
    onDebateRefresh,
    onOpenDebate,
    onSendMessage,
    chatThread = null,
  } = props;

  // onStartDebate 已保留为 prop 以兼容外部调用，但首次输入不再作为议题（按需求已取消）
  void onStartDebate;
  const disconnectModel = useSettingsStore(s => s.disconnectModel);
  const allNovels = useNovelStore(s => s.novels);
  const currentNovel = useNovelStore(s => s.currentNovel);
  const debateSnapshot = useDebateStore(s => s.snapshot);

  // 创作 AI 输入框右键菜单（与全局 AI 助手同源：撤销/重做/剪切/复制/粘贴/删除/全选）
  const composerInputRef = useRef<HTMLTextAreaElement | null>(null);
  const {
    inputContextMenu,
    handleInputContextMenu,
    closeInputContextMenu,
    handleInputContextMenuAction,
  } = useAssistantInputContextMenu({
    inputRef: composerInputRef,
    updateInputValue: setAiInput,
  });

  /* --- 双流派融合①：正文选区「问 AI」→ 切回对话页签 + 聚焦到引用末尾 --- */
  useEffect(() => {
    if (!sendToChatSignal) return;
    setAiTab('chat');
    const timer = setTimeout(() => {
      const ta = document.querySelector('[data-ai-chat-input] textarea') as HTMLTextAreaElement | null;
      if (!ta) return;
      ta.focus();
      const end = ta.value.length;
      ta.setSelectionRange(end, end);
    }, 80);
    return () => clearTimeout(timer);
  }, [sendToChatSignal]);

  /* --- 自动滚动到底部（粘性跟随：仅当用户停留在底部时才跟随，不打断上翻阅读） --- */
  const messagesWrapRef = useRef<HTMLDivElement>(null);
  const [stickToBottom, setStickToBottom] = useState(true);
  const lastMsgIdRef = useRef<string>('');

  /** 距底部 < 80px 视为"停留在底部" */
  const handleMessagesScroll = useCallback((e: React.UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    setStickToBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 80);
  }, []);

  const scrollToBottomInstant = useCallback(() => {
    const el = messagesWrapRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, []);

  /* 换一部作品 = 换一段历史对话：必须贴顶，让首条 AI 消息从面板顶部开始读。
     只在「对话身份变化」这一帧贴顶，之后仍按粘底规则跟随新消息/流式输出。 */
  const convKeyRef = useRef<string>('__init__');
  const historyTopGuardRef = useRef<number>(0);
  const convKey = String((currentNovel as any)?.id ?? (currentNovel as any)?.novel_id ?? '');
  useEffect(() => {
    if (convKeyRef.current === convKey) return;
    convKeyRef.current = convKey;
    historyTopGuardRef.current = Date.now();
    const el = messagesWrapRef.current;
    if (el) el.scrollTop = 0;
  }, [convKey]);

  // 流式输出 / 新消息到达时：仅在粘底状态下跟随（换书后的历史渲染窗口除外）
  useEffect(() => {
    if (Date.now() - historyTopGuardRef.current < 800) return;
    if (!stickToBottom) return;
    scrollToBottomInstant();
  }, [aiMessages, debateMessages, stickToBottom, scrollToBottomInstant]);

  /* T-396（T-393 遗留）：工具一有动静就叫醒审批宿主 —— 写工具被权限门拦下的那一刻工单
     已经生成了，但后端没有推送通道，本面板也拿不到 SSE 的工具回调，只能把"工具条目变多"
     当作"有动静"的信号，别让首卡干等 4 秒一轮的稳态轮询。 */
  const toolActivityRef = useRef(0);
  useEffect(() => {
    const count = aiMessages[aiMessages.length - 1]?.toolCalls?.length ?? 0;
    if (count > 0 && count !== toolActivityRef.current) {
      toolActivityRef.current = count;
      nudgeApprovalPull();
    }
  }, [aiMessages]);

  // 用户发新消息时恢复粘底（期望看到回复）
  useEffect(() => {
    const last = aiMessages[aiMessages.length - 1];
    if (last && last.id !== lastMsgIdRef.current) {
      lastMsgIdRef.current = last.id;
      if (last.role === 'user') setStickToBottom(true);
    }
  }, [aiMessages]);


  /* --- T-217 统一对话落库 ---------------------------------------------------
     进入面板 → 恢复该范围（作品 + 章节 + 阶段）最近一条线程的历史消息；
     新消息产生 → 追加进同一条线程（msg_key 幂等，重复渲染不会重复写）。
     落库失败一律降级为「本次不持久化」，不阻断对话。 */
  const chatThreadTarget = useMemo<ChatThreadTarget | null>(() => {
    if (!chatThread) return null;
    return {
      scope: chatThread.scope,
      projectId: chatThread.projectId != null ? String(chatThread.projectId) : '',
      chapterId: chatThread.chapterId != null ? String(chatThread.chapterId) : '',
      stage: chatThread.stage != null ? String(chatThread.stage) : '',
    };
  }, [
    chatThread?.scope,
    chatThread?.projectId,
    chatThread?.chapterId,
    chatThread?.stage,
  ]);

  const aiMessagesRef = useRef<AIMessage[]>(aiMessages);
  aiMessagesRef.current = aiMessages;

  const { persist: persistChatTurn } = useChatThread(chatThreadTarget, {
    onRestore: (restored) => {
      const current = Array.isArray(aiMessagesRef.current) ? aiMessagesRef.current : [];
      // 面板里已经有真实内容（含正在进行的这一轮）时不覆盖
      if (current.some((m) => m && m.id !== 'welcome')) return;
      const mapped: AIMessage[] = restored
        .filter((m) => m && (m.role === 'user' || m.role === 'assistant'))
        .map((m) => ({
          id: String(m.id),
          role: m.role === 'user' ? 'user' : 'assistant',
          content: m.content,
          timestamp: m.createdAt || new Date().toISOString(),
        }));
      if (mapped.length === 0) return;
      setAiMessages(mapped);
    },
  });

  useEffect(() => {
    if (!chatThreadTarget) return;
    const list = Array.isArray(aiMessages) ? aiMessages : [];
    for (const m of list) {
      if (!m || !m.id || m.id === 'welcome') continue;
      if (m.isStreaming || m.status === 'error') continue;
      if (!m.content || !m.content.trim()) continue;
      void persistChatTurn({
        role: m.role === 'user' ? 'user' : 'assistant',
        content: m.content,
        key: m.id,
        model: selectedModel || undefined,
      });
    }
  }, [aiMessages, chatThreadTarget, persistChatTurn, selectedModel]);

  /* --- 生图状态（生成中新消息展示） --- */
  const [generatingImage, setGeneratingImage] = useState(false);

  /**
   * 生图：取当前 aiInput 作为 prompt，挑选 image 能力模型生成，
   * 成功后以「图片消息」形式 push 到消息列表（content 以 ![ 开头），并提供插入正文回调。
   */
  const handleGenerateImage = useCallback(async () => {
    const prompt = (aiInput || '').trim();
    if (!prompt || generatingImage) return;
    const capModel = (models || []).find(
      (m: any) => (m.capabilities || []).includes('image')
    );
    if (!capModel) {
      message.error('未找到可用的生图模型，请先在模型配置中添加带 image 能力的模型');
      return;
    }
    setGeneratingImage(true);
    const userMsgId = `u-img-${Date.now()}`;
    const assistantMsgId = `a-img-${Date.now()}`;
    const now = new Date().toISOString();
    try {
      setAiMessages((prev: AIMessage[]) => [
        ...prev,
        { id: userMsgId, role: 'user', content: prompt, timestamp: now },
        { id: assistantMsgId, role: 'assistant', content: '⏳ 正在生成图片…', timestamp: now, isStreaming: true },
      ]);
      const firstKey = (capModel.apiKeys || []).find(
        (k: any) => k.enabled !== false
      );
      const imgParams = (capModel as any).imageParams || {};
      const resp: any = await aiApi.generateImage({
        prompt,
        provider: capModel.provider,
        modelId: capModel.model,
        baseUrl: capModel.baseUrl || '',
        ...(capModel.apiKey ? { apiKey: capModel.apiKey } : {}),
        ...(firstKey?.keyId ? { keyId: firstKey.keyId } : {}),
        width: imgParams.width || 1024,
        height: imgParams.height || 1024,
        steps: imgParams.steps,
        guidanceScale: imgParams.guidanceScale,
        seed: imgParams.seed,
        negativePrompt: imgParams.negativePrompt,
      });
      const result = (resp as any)?.data ?? resp;
      let imgMarkdown = '';
      if (result?.imageBase64) {
        imgMarkdown = `![生成图片](data:image/png;base64,${result.imageBase64})`;
      } else if (result?.imageUrl) {
        imgMarkdown = `![生成图片](${result.imageUrl})`;
      } else {
        throw new Error(result?.detail || '生图未返回结果');
      }
      setAiMessages((prev: AIMessage[]) =>
        prev.map((m) =>
          m.id === assistantMsgId ? { ...m, content: imgMarkdown, isStreaming: false } : m
        )
      );
      setAiInput('');
    } catch (err: any) {
      const errMsg = err?.response?.data?.detail || err?.message || '生图失败';
      message.error(errMsg);
      setAiMessages((prev: AIMessage[]) =>
        prev
          .filter((m) => m.id !== userMsgId && m.id !== assistantMsgId)
      );
    } finally {
      setGeneratingImage(false);
    }
  }, [aiInput, generatingImage, models, setAiInput, setAiMessages]);

  /* --- 内嵌选项卡：默认对话，其他子面板通过 outer tabs 切换 --- */
  const [aiTab, setAiTab] = useState<CreativeAITabKey>('chat');

  /* ===== 同步自全局 AI 助手：对话/轨迹视图切换 + 记忆胶囊 + 消息搜索 + 导出 Markdown ===== */
  // 对话/轨迹切换：轨迹视图复用全局 TracePanel（自包含组件，仅 onClose prop）
  const [chatViewTab, setChatViewTab] = useState<'chat' | 'trace'>('chat');
  // 消息搜索（Ctrl+F）：仅过滤展示层，不动 ChapterEditor 的消息状态
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchText, setSearchText] = useState('');
  /* T-409：记忆胶囊 = 全局同一份记忆（/api/ai/memory/list + /ai/memory/search）。
     数据、搜索、删除都在 useMemoryCapsule 里（与孵化面板同一个实现），本文件不再自带一份 fetch。 */
  const memory = useMemoryCapsule();

  // Ctrl+F 唤起消息搜索（对话页签内；辩论模式下不劫持）
  // → P1-9 迁入快捷键注册表（chat.find，editor scope）：键位定义/改键/冲突检测
  //   都在 useKeyboardShortcuts 一份；「非对话页签/辩论模式」返回 false 让位，
  //   全局助手开着时它的 assistant.find（panel scope）先到，不再双开两个搜索。
  useRegisterShortcutHandler('chat.find', () => {
    if (aiTab !== 'chat' || debateMode) return false;
    setSearchOpen(true);
  });

  // 关键词过滤（展示层）：大小写不敏感匹配消息正文
  const visibleMessages = React.useMemo(() => {
    const list = Array.isArray(aiMessages) ? aiMessages : [];
    const q = searchText.trim().toLowerCase();
    if (!searchOpen || !q) return list;
    return list.filter((m) => String(m?.content || '').toLowerCase().includes(q));
  }, [aiMessages, searchOpen, searchText]);

  /** 导出对话 Markdown（与全局助手 handleExportChat 同一口径） */
  const handleExportChat = useCallback(() => {
    const msgs = (Array.isArray(aiMessages) ? aiMessages : [])
      .filter((m) => m?.id !== 'welcome' && m?.status !== 'error');
    if (msgs.length === 0) {
      message.warning('当前对话为空，暂无可导出的内容');
      return;
    }
    const md = buildConversationMarkdown(msgs as any, {
      title: '创作AI对话记录',
      subtitleLines: [`所属作品：${currentNovel?.title || '未命名'}`],
      roleLabels: { user: '作者', assistant: 'AI', system: '系统' },
    });
    try {
      const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `创作AI对话记录_${new Date().toISOString().slice(0, 10)}.md`;
      a.click();
      URL.revokeObjectURL(url);
      message.success('对话记录已导出为 Markdown 文件');
    } catch {
      message.error('导出失败：浏览器下载被拦截或存储异常');
    }
  }, [aiMessages, currentNovel]);

  /* --- 意见输入（未开会时底部输入框兼作议题入口） --- */
  const [oracleInput, setOracleInput] = useState('');
  const [oracleLoading, setOracleLoading] = useState(false);
  const debateStarted = !!debateTopic || debateMessages.length > 0;

  const handleSendOracle = useCallback(async () => {
    const text = oracleInput.trim();
    if (!text) return;
    setOracleLoading(true);
    try {
      // 已取消“首次输入作为议题”：不再用用户输入创建议题
      if (!debateStarted) {
        // 自动以隐藏的默认议题创建讨论，再把当前输入作为作者意见发送
        if (onStartDebate) {
          const defaultTopic = '章节内容综合评审';
          const okStart = await onStartDebate(defaultTopic);
          if (!okStart) return;
          // debateStarted 状态由外部 store 异步更新，直接按新辩论已创建处理
          if (onDebateOracle) {
            const okOracle = await onDebateOracle(text);
            if (okOracle) {
              setOracleInput('');
              if (onDebateStep) await onDebateStep();
            }
          } else {
            setOracleInput('');
          }
        }
        return;
      }
      if (debateStarted && onDebateOracle) {
        const ok = await onDebateOracle(text);
        if (ok) {
          setOracleInput('');
          // 取消手动推进：意见发送成功后自动推进
          if (onDebateStep && debateStatus !== 'completed') {
            await onDebateStep();
          }
        }
      }
    } finally {
      setOracleLoading(false);
    }
  }, [oracleInput, onDebateOracle, onStartDebate, debateStarted, onDebateStep, debateStatus]);

  /* --- 当前作品 id（供内嵌面板与融合资产溯源） --- */
  const currentNovelId = currentNovel?.id;

  /* ===== T-363：消息排队（与全局面板 / 孵化面板同一份实现）=====
     Enter 生成中 = 入队（不丢字）；Ctrl+Enter = 插话（先停这一轮，再立刻发这条）。
     队列按「作品 + 章节」隔离：切章看到的是那一章自己的队列。 */
  const queue = useMessageQueue({
    sessionKey: 'creative:' + String(currentNovelId ?? '') + ':' + String(chatThread?.chapterId ?? ''),
    isStreaming: aiLoading,
    send: (content) => {
      void handleSendMessage(content);
    },
  });

  /** 排队项的「立即发送」：生成中只插到队首、不打断当前这一轮（2026-12-11 用户改口径） */
  const handleSendQueuedNow = (id: string) => {
    if (aiLoading) {
      queue.promoteToFront(id);
      return;
    }
    const item = queue.takeForSendNow(id);
    if (!item) return;
    void handleSendMessage(item.content);
  };

  /** 将资产内容注入对话输入框并切回对话 Tab */
  const handleSendToChat = useCallback(
    (text: string) => {
      setAiInput(text);
      setAiTab('chat');
    },
    [setAiInput],
  );

  /** 灵感资产 → 融合工作台（复用 FusionSession，不重建融合系统） */
  const handleAddToFusion = useCallback(
    async (inspiration: InspirationObject) => {
      try {
        const sessions = await listFusionSessions();
        let session = (Array.isArray(sessions) ? sessions : []).find(
          s => s.status === 'active' || s.status === 'draft',
        );
        if (!session) {
          session = await createFusionSession({ name: `融合会话 ${new Date().toLocaleString('zh-CN')}` });
        }
        if (!session?.id) throw new Error('无法创建融合会话');
        const srcType = mapInspirationToFusionSource(inspiration.source_type);
        const { duplicate } = await addFusionAsset(session.id, {
          source_inspiration_id: inspiration.id,
          source_type: srcType,
          source_work_id: currentNovelId || inspiration.owner_id || undefined,
          title: inspiration.title,
          content: inspiration.user_note || inspiration.title,
          source_excerpt: inspiration.user_note || '',
        });
        message.success(duplicate ? '该灵感已在融合会话中' : `已加入融合会话「${session.name}」`);
        setAiTab('fusion');
      } catch (e) {
        message.error(`加入融合失败：${zhErr(e)}`);
      }
    },
    [currentNovelId],
  );

  /** 进入完整融合工作台（作者明确要求时导航，其余一律就地展开） */
  const handleOpenFusionWorkspace = useCallback(
    (sessionId?: string) => {
      navigate(sessionId ? `/fusion/${sessionId}` : '/fusion');
    },
    [navigate],
  );

  /* --- 当前模型配置（展开面板用） --- */
  const currentModel = models.find(m => m.id === selectedModel);

  // 连接状态说明行：success/idle 一律 null（胶囊已表达），只有 error 才给一行中性人话
  const connectionBar = connectionBarCopy(connectionStatus, connectionMessage);

  /* --- 参考来源候选：排除当前创作作品的其他书架作品 --- */
  const [modelManagerOpen, setModelManagerOpen] = useState(false);
  const referenceOptions = React.useMemo(() => {
    return (Array.isArray(allNovels) ? allNovels : [])
      .filter(n => n && n.id !== currentNovelId && n.title)
      .map(n => ({
        value: Number(n.id),
        label: `${n.title}${n.author ? `（${n.author}）` : ''}`,
      }));
  }, [allNovels, currentNovelId]);

  return (
    <>
      {/* P1：Markdown/代码块/工具卡片样式与全局面板同源（此路由下全局面板不挂载） */}
      <style>{getMarkdownCSS(isDark)}</style>
      {/* ========== 模型配置栏（紧凑单行：模型选择 + 测试 + 配置） ========== */}
      <div
        style={{
          padding: '6px 0',
          borderBottom: `1px solid ${THEME.border}`,
          background: 'transparent',
          flexShrink: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {/* T-363：模型 + 思考强度不再单独占这一行 —— 它是输入卡底行的控件
              （与全局面板同一个 AiPanelModelBar，见下面的 ComposerBar）。这里只留状态灯。 */}
          <ModelStatusIndicator modelId={selectedModel} isDark={isDark} />
          <Tooltip title="管理模型与提供商">
            <Button
              size="small"
              icon={<SettingOutlined />}
              onClick={() => {
                setModelManagerOpen(true);
                if (setModelConfigOpen) setModelConfigOpen(false);
              }}
              style={{ borderColor: THEME.border, color: THEME.textSecondary }}
            />
          </Tooltip>
        </div>

        {/* 连接状态说明：正常态不画（右侧胶囊已表达），只有异常才允许一行中性说明 */}
        {connectionBar ? (
          <div
            data-testid="connection-bar"
            style={{
              marginTop: 4,
              padding: '3px 8px',
              borderRadius: 4,
              fontSize: 11,
              background: 'var(--ds-error-soft)',
              color: 'var(--ds-error)',
              display: 'flex',
              alignItems: 'center',
              gap: 4,
            }}
          >
            <CloseCircleOutlined />
            {connectionBar.text}
          </div>
        ) : null}

        {/* 模型配置展开面板 */}
        {modelConfigOpen && (
          <div
            style={{
              marginTop: 6,
              padding: 8,
              borderRadius: 6,
              border: `1px solid ${THEME.border}`,
              background: THEME.bg,
            }}
          >
            <div style={{ fontSize: 11, color: THEME.textTertiary, marginBottom: 4 }}>
              当前模型配置
            </div>
            {currentModel && (
              <div style={{ fontSize: 11, color: THEME.textSecondary, lineHeight: 1.8 }}>
                <div>
                  <span style={{ color: THEME.textTertiary }}>模型：</span>
                  {currentModel.model}
                </div>
                <div>
                  <span style={{ color: THEME.textTertiary }}>提供商：</span>
                  {currentModel.provider}
                </div>
                <div>
                  <span style={{ color: THEME.textTertiary }}>API地址：</span>
                  {currentModel.baseUrl || '默认'}
                </div>
                <div>
                  <span style={{ color: THEME.textTertiary }}>API Key：</span>
                  {(() => {
                    // P0-A：store 不存明文 apiKey，密钥状态在 apiKeys 池（keyId/maskedKey）
                    const firstKey = (currentModel.apiKeys || []).find(
                      (k: { maskedKey?: string; enabled?: boolean }) => k.enabled !== false
                    );
                    if (firstKey?.maskedKey) return firstKey.maskedKey;
                    return currentModel.apiKey
                      ? '****' + String(currentModel.apiKey).slice(-4)
                      : '未设置';
                  })()}
                </div>
              </div>
            )}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 }}>
              <Button
                type="link"
                size="small"
                onClick={() => navigate('/ai/models')}
                style={{ padding: 0, fontSize: 11 }}
              >
                前往完整配置 →
              </Button>
              {currentModel && (
                <Button
                  type="link"
                  size="small"
                  danger
                  icon={<DisconnectOutlined />}
                  onClick={() => {
                    if (selectedModel) {
                      disconnectModel(selectedModel);
                    }
                  }}
                  style={{ padding: 0, fontSize: 11 }}
                >
                  断开连接
                </Button>
              )}
            </div>
          </div>
        )}
      </div>

      {/* ========== 对话 Tab：消息列表 + 输入区 ========== */}
      {aiTab === 'chat' && (
        <>
      <style>{`
        @keyframes blink {
          0%, 80%, 100% { opacity: 0.2; }
          40% { opacity: 1; }
        }
      `}</style>
      {/* 同步自全局 AI 助手：对话/轨迹视图切换 + 记忆胶囊 / 消息搜索 / 导出 Markdown 工具行（辩论模式下隐藏） */}
      {!debateMode && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '2px 0 4px',
            flexShrink: 0,
            gap: 8,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexShrink: 0 }}>
            {([['chat', '对话'], ['trace', '轨迹']] as const).map(([key, label]) => (
              <button
                key={key}
                type="button"
                data-testid={'creation-view-tab-' + key}
                role="tab"
                aria-selected={chatViewTab === key}
                onClick={() => setChatViewTab(key)}
                style={{
                  position: 'relative',
                  padding: '4px 2px',
                  background: 'none',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: 12.5,
                  fontWeight: chatViewTab === key ? 600 : 450,
                  color: chatViewTab === key ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
                  outline: 'none',
                }}
              >
                {label}
                {chatViewTab === key && (
                  <span
                    style={{
                      position: 'absolute',
                      bottom: -1,
                      left: 0,
                      right: 0,
                      height: 2,
                      background: THEME.accent,
                      borderRadius: 2,
                    }}
                  />
                )}
              </button>
            ))}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 2, minWidth: 0 }}>
            {searchOpen && (
              <Input
                size="small"
                allowClear
                autoFocus
                prefix={<SearchOutlined style={{ color: THEME.textTertiary, fontSize: 12 }} />}
                placeholder="搜索消息内容…"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    setSearchOpen(false);
                    setSearchText('');
                  }
                }}
                style={{ width: 150, fontSize: 12 }}
              />
            )}
            {searchOpen && searchText.trim() && (
              <span style={{ fontSize: 11, color: THEME.textTertiary, flexShrink: 0 }}>
                {visibleMessages.length} 条
              </span>
            )}
            {/* T-363：记忆胶囊入口用共享件（图标/无障碍名/抽屉与全局面板同一份） */}
            <MemoryCapsuleEntry onClick={memory.toggle} active={memory.open} />
            <Tooltip title={searchOpen ? '关闭搜索 (Esc)' : '搜索消息 (Ctrl+F)'}>
              <Button
                type="text"
                size="small"
                icon={<SearchOutlined />}
                onClick={() => {
                  if (searchOpen) {
                    setSearchOpen(false);
                    setSearchText('');
                  } else {
                    setSearchOpen(true);
                  }
                }}
                aria-label="搜索消息"
                style={{ color: searchOpen ? 'var(--ds-accent)' : 'var(--ds-text-secondary)' }}
              />
            </Tooltip>
            <Tooltip title="导出对话 Markdown">
              <Button
                type="text"
                size="small"
                icon={<FileTextOutlined />}
                onClick={handleExportChat}
                aria-label="导出对话 Markdown"
                style={{ color: 'var(--ds-text-secondary)' }}
              />
            </Tooltip>
          </div>
        </div>
      )}
      {/* 轨迹视图：复用全局 TracePanel（自包含，Esc/关闭按钮切回对话） */}
      {!debateMode && chatViewTab === 'trace' ? (
        <div style={{ flex: 1, minHeight: 0, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
          <TracePanel
            onClose={() => setChatViewTab('chat')}
            model={selectedModel || undefined}
            prompts={aiMessages.filter((m) => m.role === 'user').map((m) => m.content)}
          />
        </div>
      ) : (
      <>
      {/* ========== 消息列表（对话 or 辩论模式） ========== */}
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0, position: 'relative' }}>
      {/* --- 辩论模式：固定头部信息面板（不随消息滚动） --- */}
      {debateMode && (
        <div style={{ flexShrink: 0, paddingBottom: 8, borderBottom: `1px solid ${THEME.border}`, marginBottom: 4 }}>
          <div style={{ display: 'flex', gap: 10, padding: '8px 12px', background: 'var(--ds-surface-hover)', borderRadius: 8, marginBottom: 4 }}>
            {[{ label: '剧情', color: 'var(--ds-error)' }, { label: '人设', color: 'var(--ds-warning)' }, { label: '文笔', color: 'var(--ds-success)' }, { label: '主编', color: 'var(--ds-accent)' }].map(a => (
              <div key={a.label} style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 11, color: a.color }}>
                <div style={{ width: 6, height: 6, borderRadius: '50%', background: a.color }} />{a.label}
              </div>
            ))}
          </div>
          {/* 议题显示已取消：不再展示“议题：”横幅 */}
          {false && debateTopic && (
            <div style={{ padding: '6px 12px', background: 'var(--ds-accent-soft)', borderRadius: 6, borderLeft: '3px solid var(--ds-accent)', fontSize: 12, color: THEME.textSecondary }}>
              <span style={{ color: 'var(--ds-accent)', fontWeight: 500 }}>议题：</span>{debateTopic}
            </div>
          )}
          {debateSnapshot?.model_name && !debateTopic && debateMessages.length === 0 && (
            <div style={{ fontSize: 10, color: THEME.textTertiary, padding: '2px 12px 6px' }}>模型快照：{debateSnapshot.model_name} ({debateSnapshot.provider})</div>
          )}
          {debateLoading && !debateMessages.length && (
            <div style={{ textAlign: 'center', padding: '4px 12px', color: THEME.textTertiary, fontSize: 12 }}>评审团正在讨论中...</div>
          )}
        </div>
      )}
      <div
        ref={messagesWrapRef}
        onScroll={handleMessagesScroll}
        style={{
          flex: 1,
          minHeight: 0,
          overflow: 'auto',
          padding: '8px 0',
          display: 'flex',
          flexDirection: 'column',
          gap: debateMode ? 8 : 10,
          justifyContent: 'flex-start',
        }}
      >
        {/* --- 讨论模式：渲染评审团发言 --- */}
        {debateMode && (
          <>
            {debateMessages.map((msg: any, idx: number) => {
              const isOracle = msg.is_oracle === 1 || msg.is_oracle === true;
              const isEventMsg = msg.content && (msg.content.includes('完成发言') || msg.content.includes('开始发言') || msg.content.includes('神谕'));
              return (
                <div
                  key={idx}
                  onClick={() => {
                    if (isEventMsg && onOpenDebate) {
                      onOpenDebate();
                    }
                  }}
                  style={{ display: 'flex', gap: 8, cursor: isEventMsg && onOpenDebate ? 'pointer' : 'default' }}
                >
                  <div style={{ width: 28, height: 28, borderRadius: '50%', background: msg.color || 'var(--ds-accent)', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, fontSize: 11, color: 'var(--ds-text-inverse)', fontWeight: 600, boxShadow: isOracle ? '0 0 8px var(--ds-accent)' : 'none' }}>
                    {msg.agent_name?.slice(0, 2) || 'AI'}
                  </div>
                  <div style={{ maxWidth: '90%', padding: '8px 12px', borderRadius: '10px 10px 10px 2px', background: isOracle ? 'var(--ds-accent-soft)' : 'var(--ds-surface-hover)', border: isOracle ? '1px solid var(--ds-accent)' : `1px solid ${THEME.border}`, fontSize: 13, lineHeight: 1.7, color: isOracle ? 'var(--ds-accent)' : THEME.textPrimary, wordBreak: 'break-word' }}>
                    <div style={{ display: 'flex', gap: 6, marginBottom: 3, alignItems: 'center' }}>
                      <span style={{ fontWeight: 600, fontSize: 11, color: msg.color || 'var(--ds-accent)' }}>{msg.agent_name}</span>
                      {isOracle && <span style={{ fontSize: 9, color: 'var(--ds-accent)', background: 'var(--ds-accent-soft)', padding: '0 4px', borderRadius: 4 }}>你的意见</span>}
                    </div>
                    <span style={{ color: 'var(--ds-text-primary)' }}>{msg.content}</span>
                  </div>
                </div>
              );
            })}
          </>
        )}
        {/* --- 对话模式：渲染普通聊天消息（搜索激活时为过滤结果） --- */}
        {!debateMode && searchOpen && searchText.trim() && visibleMessages.length === 0 && (
          <div style={{ textAlign: 'center', padding: '24px 12px', color: THEME.textTertiary, fontSize: 12 }}>
            未找到包含「{searchText.trim()}」的消息
          </div>
        )}
        {!debateMode && visibleMessages.map(msg => (
          <div key={msg.id} style={{ display: 'flex', justifyContent: msg.role === 'user' ? 'flex-end' : 'flex-start', gap: 8 }}>
            <div
              style={{
                flex: msg.role === 'assistant' ? 1 : undefined,
                minWidth: 0,
                maxWidth: msg.role === 'user' ? '85%' : '100%',
                display: 'flex',
                flexDirection: 'column',
                alignItems: msg.role === 'assistant' ? 'flex-start' : 'flex-end',
                gap: 4,
              }}
            >
              {(() => {
                // 时间线穿插渲染：思考块/紧凑工具行/正文段按 SSE 到达序嵌排；
                // 旧消息无 timeline 回退到「ThinkingBlock + ExecutionProcessBlock 顶部堆叠 + 整段正文」
                const hasTimeline = Array.isArray(msg.timeline) && msg.timeline.length > 0;
                const streaming = Boolean(msg.isStreaming);
                const bubbleStyle: React.CSSProperties = {
                  maxWidth: '100%',
                  padding: '8px 12px',
                  borderRadius: msg.role === 'user' ? '14px 14px 4px 14px' : '12px 12px 12px 4px',
                  background:
                    msg.role === 'user'
                      ? isDark
                        ? 'var(--ds-surface-subtle)'
                        : 'var(--ds-accent)'
                      : isDark
                        ? 'var(--ds-surface-hover)'
                        : 'var(--ds-surface)',
                  border: isDark && msg.role !== 'user' ? 'none' : '1px solid var(--ds-border)',
                  color:
                    msg.role === 'user'
                      ? isDark
                        ? 'var(--ds-text-primary)'
                        : 'var(--ds-text-on-brand)'
                      : msg.status === 'error'
                        ? 'var(--ds-error)'
                        : THEME.textPrimary,
                  fontSize: 13,
                  lineHeight: 1.6,
                  ...(msg.role === 'user' ? { whiteSpace: 'pre-wrap' as const } : {}),
                  wordBreak: 'break-word',
                };
                if (hasTimeline && msg.role === 'assistant') {
                  return (
                    <MessageSteps
                      timeline={msg.timeline!}
                      isDark={isDark}
                      isStreaming={streaming}
                      contentStyle={{ ...bubbleStyle, color: THEME.textPrimary, width: '100%' }}
                    />
                  );
                }
                return (
                  <>
                    {/* T-363：思考 / 工具 / 代码 / 结果一律走共享 MessageSteps
                        （与全局面板、孵化面板同一个组件、同一个 testid） */}
                    {msg.role === 'assistant' && (
                      <div style={{ maxWidth: '90%' }}>
                        <MessageSteps
                          thinking={msg.thinking}
                          toolCalls={msg.toolCalls}
                          isDark={isDark}
                          isStreaming={msg.isStreaming}
                        />
                      </div>
                    )}
                    <div style={bubbleStyle}>
                {(() => {
                  // 失败提示独立成卡：原因 / 下一步 / 详细错误；已生成正文在下方继续显示。
                  if (msg.role === 'assistant' && msg.status === 'error') {
                    return (
                      <AssistantFailureNotice
                        reason={msg.failureReason || '模型这一轮没有完成'}
                        kind={msg.errorType}
                        suggestion={msg.failureNextStep}
                        detail={msg.failureDetail}
                        raw={msg.failureRaw}
                        isDark={isDark}
                      />
                    );
                  }
                  // 生图消息：content 为 ![alt](src)，渲染为可插入正文的图片卡片
                  const imgM = (msg.content || '').match(/^!\[.*\]\((.+)\)$/);
                  if (msg.role === 'assistant' && imgM) {
                    const src = imgM[1];
                    return (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, minWidth: 240 }}>
                        <img
                          src={src}
                          alt="生成图片"
                          onClick={() => window.open(src, '_blank')}
                          onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                          style={{ maxWidth: '100%', maxHeight: 280, borderRadius: 8, cursor: 'pointer' }}
                        />
                        <div style={{ display: 'flex', gap: 6 }}>
                          <Button
                            size="small"
                            type="primary"
                            icon={<PictureOutlined />}
                            onClick={() => onInsertImage?.(`<img src="${src}" style="max-width:100%;border-radius:8px;" alt="生成图片" />`)}
                            style={{ fontSize: 11, height: 24 }}
                          >
                            插入正文
                          </Button>
                          <Button
                            size="small"
                            onClick={() => window.open(src, '_blank')}
                            style={{ fontSize: 11, height: 24 }}
                          >
                            查看大图
                          </Button>
                        </div>
                      </div>
                    );
                  }
                  return null;
                })()}
                {(() => {
                  const imgM = (msg.content || '').match(/^!\[.*\]\(.+\)$/);
                  if (imgM) return null;
                  // 失败前已生成的正文照常渲染；错误卡只负责说明失败，不覆盖正文。
                  if (msg.role === 'assistant') {
                    const body = msg.content || msg.partialContent || '';
                    return body.trim() ? renderMessageContent(body) : null;
                  }
                  return msg.content || (msg.isStreaming ? '' : '');
                })()}
                {msg.isStreaming && !msg.content && (
                  <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                    <span style={{ animation: 'blink 1.4s infinite both', animationDelay: '0s' }}>●</span>
                    <span style={{ animation: 'blink 1.4s infinite both', animationDelay: '0.2s' }}>●</span>
                    <span style={{ animation: 'blink 1.4s infinite both', animationDelay: '0.4s' }}>●</span>
                  </span>
                )}
                {msg.isStreaming && msg.content && (
                  <span style={{ display: 'inline-block', width: 2, height: 14, background: THEME.accent, marginLeft: 2, animation: 'blink 1s infinite' }} />
                )}
              </div>
                  </>
                );
              })()}
              {/* P0-1：本轮上下文清单——带了什么、多少字，与全局助手同一口径可查 */}
              {msg.role === 'assistant' && (msg.contextManifest?.items?.length ?? 0) > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, maxWidth: '90%' }}>
                  {msg.contextManifest!.items.map((item) => (
                    <span
                      key={item.id}
                      title={item.detail || item.preview || item.label}
                      style={{
                        fontSize: 10, color: THEME.textTertiary,
                        border: `1px solid ${THEME.border}`, borderRadius: 4, padding: '1px 6px',
                        maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                      }}
                    >
                      {item.label}{typeof item.chars === 'number' ? ` · ${item.chars}字` : ''}
                    </span>
                  ))}
                </div>
              )}
              {/* P1：来源审计（联网/知识库引用）——novel 来源按「作品+章节」展开，跳转走 /chapters/:id */}
              {msg.role === 'assistant' && (msg.sources?.length ?? 0) > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, maxWidth: '90%' }}>
                  {msg.sources!.flatMap((s, i) => {
                    if (s.type === 'web' || s.source === 'web') {
                      return [(
                        <a
                          key={`web-${i}-${s.url || ''}`}
                          href={s.url || '#'}
                          target="_blank"
                          rel="noopener noreferrer"
                          title={s.url}
                          style={{
                            fontSize: 10, color: THEME.textTertiary, textDecoration: 'none',
                            border: `1px solid ${THEME.border}`, borderRadius: 4, padding: '1px 6px',
                          }}
                        >
                          🌐 {(s.title || s.url || '来源').slice(0, 24)}
                        </a>
                      )];
                    }
                    return buildNovelCitationChips(s).map((chip) => {
                      const target = citationTarget(chip);
                      return (
                        <span
                          key={chip.key}
                          title={chip.title}
                          onClick={() => { if (target) navigate(target); }}
                          style={{
                            fontSize: 10, color: THEME.textTertiary,
                            border: `1px solid ${THEME.border}`, borderRadius: 4, padding: '1px 6px',
                            cursor: target ? 'pointer' : 'default',
                            maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                          }}
                        >
                          📖 {chip.label}
                        </span>
                      );
                    });
                  })}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
      {/* 上翻阅读时显示"回到底部"，点击恢复粘底跟随 */}
      {!stickToBottom && (
        <Tooltip title="回到底部">
          <Button
            shape="circle"
            size="small"
            icon={<ArrowDownOutlined />}
            onClick={() => { setStickToBottom(true); scrollToBottomInstant(); }}
            aria-label="回到底部"
            style={{
              position: 'absolute',
              right: 14,
              bottom: 12,
              zIndex: DS_Z.control,
              boxShadow: 'var(--ds-shadow-floating)',
            }}
          />
        </Tooltip>
      )}
      </div>
      </>
      )}

      {/* ========== 输入区（对话 or 辩论模式）==========
          T-363：这块只决定「输入区长什么样」；「放在哪」由壳的 ④ 区决定（ComposerPortal）。 */}
      <ComposerPortal>
      <div style={{ padding: 0, flexShrink: 0 }}>
        {/* 功能按钮行 */}
        {debateMode ? (
          /* --- 辩论模式：操作按钮 --- */
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 6 }}>
            <Button size="small" type="text" onClick={() => setDebateMode?.(false)} style={{ color: THEME.textTertiary, fontSize: 12, height: 26 }}>
              返回对话
            </Button>
            <div style={{ flex: 1 }} />
            <Button size="small" onClick={onDebateRefresh} style={{ color: THEME.textTertiary, fontSize: 12, height: 26 }}>
              刷新
            </Button>
            {/* 手动“推进”已取消：改为提交意见后自动推进 */}
            {false && (
              <Button size="small" type="primary" icon={<PlayCircleOutlined />} onClick={onDebateStep} loading={debateLoading} disabled={debateStatus === 'completed' || !debateStarted}
                style={{ background: debateStatus === 'completed' ? THEME.border : 'var(--ds-success)', border: 'none', fontSize: 12, height: 26 }}>
                {debateStatus === 'completed' ? '已结束' : '推进'}
              </Button>
            )}
          </div>
        ) : (
          <>
          {/* T-363：@ 锚定 / 联网 / 生图 三颗按钮搬进输入卡底行（ComposerBar 的 extras），
              与全局面板的「附件 · 模型+强度 · 发送」同一行、同一个位置。
              原来它们自占一行常驻在会话区上方，三处面板各有各的位置。
              「上传文件」与「评审团」按钮的下线与理由见 docs/T-363-三面板一致.md。 */}
          </>
        )}
        {debateMode ? (
          /* 辩论态是「提交作者意见」，语义上不是对话 —— 保留单行输入（业务差异） */
          <div
            style={{
              display: 'flex',
              gap: 6,
              alignItems: 'flex-end',
              background: 'var(--ds-surface-hover)',
              border: `1px solid ${THEME.border}`,
              borderRadius: 10,
              padding: '6px 6px 6px 10px',
            }}
          >
            <div data-ai-chat-input style={{ flex: 1 }}>
              <TextArea
                value={oracleInput}
                onChange={(e) => setOracleInput(e.target.value)}
                placeholder="写下你的意见...(回车发送)"
                autoSize={{ minRows: 1, maxRows: 4 }}
                onPressEnter={(e) => {
                  if (e.shiftKey) return; // Shift+Enter 换行
                  e.preventDefault();
                  handleSendOracle();
                }}
                style={{
                  background: 'transparent',
                  border: 'none',
                  boxShadow: 'none',
                  color: THEME.textPrimary,
                  fontSize: 13,
                  padding: 0,
                  resize: 'none',
                }}
              />
            </div>
            <Button
              type="primary"
              icon={oracleLoading ? <LoadingOutlined /> : <SendOutlined />}
              onClick={async () => {
                await handleSendOracle();
                onSendMessage?.();
              }}
              disabled={!oracleInput.trim() || oracleLoading}
              style={{
                background: oracleInput.trim()
                  ? 'var(--ds-accent)'
                  : THEME.border,
                border: 'none',
                borderRadius: 8,
                width: 32,
                height: 32,
                flexShrink: 0,
              }}
            />
          </div>
        ) : (
          <>
            {/* 排队区：与全局 / 孵化同一份 MessageQueuePanel，位置在输入卡正上方 */}
            <MessageQueuePanel
              items={queue.items}
              paused={queue.paused}
              onEdit={queue.update}
              onSendNow={handleSendQueuedNow}
              onDelete={queue.remove}
            />
            {/* 输入卡（T-363 共享件）：底行左=联网（本面板无附件通道，不渲染），右=模型+强度 → 发送
                （T-402 按本体镜像：模型贴发送放右侧） */}
            <div data-ai-chat-input>
              <ComposerBar
                testId="creation-composer"
                inputTestId="creation-input"
                sendTestId="creation-send"
                value={aiInput}
                onChange={setAiInput}
                onInputElement={(el) => { composerInputRef.current = el; }}
                onInputContextMenu={handleInputContextMenu}
                onSend={(text) => {
                  queue.resume();
                  void handleSendMessage(text).then(() => onSendMessage?.());
                }}
                onEnqueue={(text) => {
                  if (queue.enqueue(text)) setAiInput('');
                }}
                onInterrupt={(text) => {
                  // T-441：Ctrl+Enter 不再打断当前这轮（内核没有 steer 通道）—— 只入队
                  if (queue.enqueue(text)) setAiInput('');
                }}
                onStop={onStopStreaming}
                busy={aiLoading}
                enableVoice
                placeholder="输入你的问题或指令..."
                compact
                capsuleSlot={chatAnchors.length > 0 ? (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
              {chatAnchors.map((a, idx) => (
                <Tag
                  key={`${a.type}-${idx}`}
                  closable
                  onClose={(e) => { e.preventDefault(); onRemoveAnchor?.(idx); }}
                  style={{ fontSize: 11, marginInlineEnd: 0, maxWidth: 240, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                >
                  @{a.label}
                </Tag>
              ))}
            </div>
                ) : undefined}
                isDark={isDark}
                afterAttach={
                  <>
                    <ComposerWebSearchToggle
                      mode={webSearchMode}
                      onChange={setWebSearchMode}
                      disabled={aiLoading}
                    />
                    <ComposerLeaderModeToggle enabled={leaderMode} onChange={setLeaderMode} disabled={aiLoading} />
                    <ComposerAuthorRulesToggle
                      mode={authorRulesMode}
                      onChange={setAuthorRulesMode}
                      disabled={aiLoading}
                      novelId={currentNovelId}
                    />
                    {/* 放手程度与全局同位置：输入工具行（原在顶部模型行） */}
                    <AgentPermissionPicker isDark={isDark} />
                  </>
                }
                modelId={selectedModel}
                onModelChange={handleModelChange}
                extras={
                  <>
                    {/* @ 锚定 / 生图是创作面板的业务差异，位置仍在这张输入卡里。
                        联网开关（T-364）已改成三面板共用的共享件，走 afterAttach 槽位 ——
                        固定顺序 📎 → 联网 → 模型 · 强度 → 发送，不再挤在 extras 里。 */}
                    <Dropdown
                      trigger={['click']}
                      menu={{
                        items: [
                          { key: 'characters', label: '角色设定' },
                          { key: 'world', label: '世界观词条' },
                          { key: 'foreshadowing', label: '伏笔清单' },
                          { key: 'causality', label: '因果链条' },
                          { key: 'outline', label: '当前大纲' },
                          { key: 'selection', label: '正文选中文本' },
                        ],
                        onClick: ({ key }) => onAddAnchor?.(key as ChatAnchor['type']),
                      }}
                    >
                      <Tooltip title="@ 引用作品上下文：角色 / 世界观 / 伏笔 / 大纲 / 正文选中段落（发送时注入，作者可删）">
                        <Button
                          type="text"
                          size="small"
                          aria-label="@ 引用作品上下文"
                          icon={<TagOutlined />}
                          disabled={!onAddAnchor}
                          style={{
                            color: chatAnchors.length > 0 ? THEME.accent : THEME.textTertiary,
                            fontSize: 16,
                            height: 28,
                            width: 28,
                            borderRadius: 6,
                          }}
                        />
                      </Tooltip>
                    </Dropdown>
                    <Tooltip title="生成图片（以当前输入为 prompt，插入消息后可再插入正文）">
                      <Button
                        type="text"
                        size="small"
                        icon={generatingImage ? <LoadingOutlined /> : <PictureOutlined />}
                        onClick={handleGenerateImage}
                        disabled={generatingImage}
                        aria-label="生成图片"
                        style={{
                          color: generatingImage ? THEME.accent : THEME.textTertiary,
                          fontSize: 16,
                          height: 28,
                          width: 28,
                          borderRadius: 6,
                        }}
                      />
                    </Tooltip>
                  </>
                }
                footerRight={
                  <ContextMeter
                    novelId={currentNovelId}
                    chapterId={chatThread?.chapterId != null ? String(chatThread.chapterId) : undefined}
                    modelId={selectedModel || undefined}
                    messages={aiMessages}
                    draft={aiInput}
                  />
                }
              />
            </div>
          </>
        )}
      </div>
      </ComposerPortal>
        </>
      )}

      {/* ========== 灵感 Tab（读灵感资产层，可就地加入融合） ========== */}
      {aiTab === 'inspiration' && (
        <InspirationTab
          theme={THEME}
          isDark={isDark}
          onSendToChat={handleSendToChat}
          onAddToFusion={handleAddToFusion}
        />
      )}

      {/* ========== 人物 / 世界观 / 大纲 Tab（读 creative 表，非平行数据库） ========== */}
      {aiTab === 'characters' && (
        <CreativeListTab theme={THEME} isDark={isDark} novelId={currentNovelId} kind="characters" onSendToChat={handleSendToChat} />
      )}
      {aiTab === 'world' && (
        <CreativeListTab theme={THEME} isDark={isDark} novelId={currentNovelId} kind="world" onSendToChat={handleSendToChat} />
      )}
      {aiTab === 'outline' && (
        <CreativeListTab theme={THEME} isDark={isDark} novelId={currentNovelId} kind="outline" onSendToChat={handleSendToChat} />
      )}

      {/* ========== 参考 Tab（受控引用配置：跨书 + 联网，融入 AI 助手本体） ========== */}
      {aiTab === 'reference' && (
        <div style={{ flex: 1, overflow: 'auto', padding: '12px' }}>
          <div
            style={{
              padding: '8px 10px',
              borderRadius: 8,
              border: `1px solid ${THEME.border}`,
              background: 'var(--ds-accent-soft)',
              marginBottom: 10,
            }}
          >
            <div style={{ fontSize: 11, color: THEME.textTertiary, marginBottom: 6 }}>
              受控引用（跨书参考不串书 · 联网按需自动判断）
            </div>
            <Select
              mode="multiple"
              size="small"
              value={referenceNovelIds}
              onChange={setReferenceNovelIds}
              placeholder="勾选其他作品作参考（留空则仅回答当前作品）"
              options={referenceOptions}
              style={{ width: '100%' }}
              maxTagCount="responsive"
              notFoundContent="书架暂无其他作品"
              allowClear
            />
          </div>
          <div style={{ fontSize: 11, color: THEME.textTertiary, lineHeight: 1.7 }}>
            勾选的参考作品仅作为受控上下文注入，AI 回答不会把其他作品内容直接写进当前正文。
            联网检索的开关在下面输入框底行（自动 / 强制 / 关），不在这里重复放第二颗。
          </div>
        </div>
      )}

      {/* ========== 融合 Tab（复用 FusionSession，不重建融合系统） ========== */}
      {aiTab === 'fusion' && (
        <FusionTab
          theme={THEME}
          isDark={isDark}
          onSendToChat={handleSendToChat}
          onOpenWorkspace={handleOpenFusionWorkspace}
        />
      )}

      {/* 现代 OpenCode 模型管理中枢弹窗 */}
      <ModelManagerModal
        open={modelManagerOpen}
        onClose={() => setModelManagerOpen(false)}
        isDark={isDark}
      />

      {/* 同步自全局 AI 助手：记忆胶囊（跨会话沉淀的关键设定/结论，可查看 + 搜索 + 删除）
          T-409：抽屉与列表内容都走共享件（MemoryCapsuleDrawer + MemoryCapsuleBody）——
          与孵化面板读同一份记忆、同一套按钮，不再各写一份 fetch 与列表。 */}
      <MemoryCapsuleDrawer
        open={memory.open}
        onClose={memory.close}
        count={memory.items.length}
        hint={MEMORY_CAPSULE_HINT}
      >
        <MemoryCapsuleBody capsule={memory} />
      </MemoryCapsuleDrawer>

      {/* 审批卡片栈：与全局面板同一个宿主（独占槽位，三处不会叠两摞卡片） */}
      <ApprovalHost />
      <InputContextMenu
        menu={inputContextMenu}
        isDark={isDark}
        onClose={closeInputContextMenu}
        onAction={handleInputContextMenuAction}
      />
    </>
  );
}
