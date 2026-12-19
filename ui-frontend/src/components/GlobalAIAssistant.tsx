import React, { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate } from 'react-router-dom';
import { Dropdown, message as antdMessage, Modal, Switch } from 'antd';
import { DS_Z } from '@/design-system/tokens/layers';
import { rankCustomSlashCommands, rankSlashCommands } from '@/utils/commandRanking';
import { AssistantShell } from './ai/AssistantShell';
import FloatingAssistantBall from './ai/FloatingAssistantBall';
import { Icon } from '@/design-system/icons';
import { buildFailureInfo, pickFailureReason, preservePartialAssistantText } from './ai/failureCopy';
import { memoryApi, agentPlanApi, executeAgentTool } from '../api/ai';
import { methodCardsApi } from '../api/learningMethods';
import { useSettingsStore, DEFAULT_CUSTOM_SLASH_COMMANDS } from '../stores/useSettingsStore';
// P1-9：快捷键迁入注册表（Ctrl+K / Ctrl+F / Esc 的键位定义与改键都在 useKeyboardShortcuts）
import { useRegisterShortcutHandler } from '../hooks/useKeyboardShortcuts';
import type { CustomSlashCommand } from '../stores/useSettingsStore';
import { useNovelStore } from '../stores/useNovelStore';
import { useRankingStore } from '../stores/useRankingStore';
import { useEditorTabsStore } from '../stores/useEditorTabsStore';
import { useIncubationStore } from '../stores/useIncubationStore';
import { projectDisplayName } from './incubation/projectDelete';
import { addLockedSpanToPolicy } from '@/views/editor/enhancementTypes';
import { useGlobalAIStore, type ProactiveAction } from '../stores/useGlobalAIStore';
import { useAIContextStore } from '../stores/useAIContextStore';
import {
  useGlobalAIAssistantStore,
  computeEffectivePanelWidth,
  chatListWidthFor,
  chatListFits,
  CHAT_LIST_MIN_WIDTH,
} from '../stores/useGlobalAIAssistantStore';
import { useWorkbenchConsoleStore } from '../stores/useWorkbenchConsoleStore';
import PanelSidebarToggleIcon from './icons/PanelSidebarToggleIcon';
import { aiChat, aiChatWithUsage, aiChatStream, groupChatSingleRetry, groupChatStream, generateChatSummaryTitle, listMemories, deleteMemory, aiApi, steerChat, answerChatQuestion, forkChatSession } from '@/api/ai';
import type { ChatUsage, ChatFailureDetails, ToolDecisionInfo, ChatSource, ChatContextManifest, ChatContextManifestItem, QualityGateInfo, ChatTodoItem, ChatTodoCounts, ChatGoalState, ChatScheduleItem, ChatScheduleEvent, ChatSubagentInfo, ChatWorkflowState, ChatWorkflowEvent, ChatJobEvent } from '@/api/ai';
import type { MessageTimelineItem } from '@/api/ai';
import { charactersApi, worldApi } from '@/api/creative';
import { chatApi } from '@/api/chat';
import client from '@/api/client';
import { getFusionSession, digestFusionSources } from '@/api/fusion';
import { skillApi } from '@/api/skill';
import { FUSION_TEXT_BUDGET } from '@/views/fusion/fusionSourceScope';
import { ProviderAvatar } from '@/components/ProviderAvatar';
import { AgentPermissionPicker } from '@/components/ai/AgentPermissionPicker';
import { nudgeApprovalPull, usePendingApprovalCount } from '@/components/ai/AIWriteApprovalHost';
import { ApprovalHost } from '@/components/ai/ApprovalHost';
import { pickSessionModel } from '@/components/ai/sessionModel';
import { ScrollToLatestButton } from './ai/ScrollToLatestButton';
import { MessageSearchBar } from './ai/MessageSearch';
import { JarvisCognitiveBar } from './ai/JarvisCognitiveBar';
import { CrossSessionSearchDropdown } from './ai/CrossSessionSearchDropdown';
import { AIContextMenu } from './ai/AIContextMenu';
// T-217 统一对话落库（全局入口 scope=global，与孵化/创作面板同一套表）
import { useChatThread } from './ai/useChatThread';
import chatThreads from '../api/chatThreads';
import { ExportConversationButton } from './ai/ConversationExport';
import { notifyDesktop, summarizeReplyForNotify } from '@/lib/desktopNotify';
import { AssistantTrajectoryView, TrajectoryTabLabel } from './ai/AssistantTrajectory';
import { ContextMeter } from './ai/ContextMeter';
// T-349：会话摘要标题（手动「生成 AI 摘要」按钮已删，改为自动生成、显示在列表里）
import {
  withManualTitle,
  withSummaryTitle,
  countableMessages,
  SUMMARY_TITLE_MAX_CHARS,
} from './ai/sessionTitle';
import { useAutoSummaryTitle } from './ai/useAutoSummaryTitle';
import { AssistantHeaderTools } from './ai/AssistantHeaderTools';
// T-458：复制只有一份实现（纯函数取原文 + 诚实回退）
import { copyTextOf, copyConversationText, writeClipboardText } from './ai/messageClipboard';
// T-364：「联网」是三面板共用的输入卡底行控件（不再挂顶部工具区，也不再各写一份）
import { ComposerWebSearchToggle, useWebSearchMode, webSearchPayload } from './ai/ComposerWebSearchToggle';
import { ComposerLeaderModeToggle, useLeaderMode } from './ai/ComposerLeaderModeToggle';
// P1-7：「规则」开关与联网同一颗家族（三面板共用一份 store，弹层显示本轮注入的规则全文）
import {
  ComposerAuthorRulesToggle,
  useAuthorRulesMode,
  authorRulesPayload,
} from './ai/ComposerAuthorRulesToggle';
// T-375：输入卡不再是本文件自拼的第三套，直接用孵化/创作同一份 ComposerBar
import { ComposerBar } from './ai/ComposerBar';
// T-398：步骤卡统一走共享 MessageSteps（三面板对齐）
import { MessageSteps } from './ai/MessageSteps';
import { AgentActionBottomDock } from './ai/InlineActionConfirmCard';
import { AgentTaskStrip, AgentScheduleDrawer } from './ai/AgentTaskPanels';
import { AgentRuntimePanel, EMPTY_AGENT_RUNTIME, type AgentRuntimeState } from './ai/AgentRuntimePanels';
import type { AgentTodoState } from './ai/AgentTaskPanels';
import QuestionCard from '@/components/ai/QuestionCard';
import { InputContextMenu } from './ai/InputContextMenu';
import { WebSearchResultsBlock, renderMessageContent } from './GlobalAIAssistant.components';

import {
  AiPanelTitle,
  aiPanelToolButtonStyle,
} from './ai/AiPanelAnatomy';
import {
  AI_PANEL_CONTEXT,
  AI_PANEL_CONTEXT_HINT,
  AI_PANEL_CONTEXT_MENU_TITLE,
  AI_PANEL_GROUP,
  AI_MSG_EDIT_EMPTY,
  COPY_MSG_DONE,
  COPY_MSG_FAILED,
  COPY_ALL_EMPTY,
  copyAllDone,
  exportDone,
  SESSION_REFRESH_DONE,
  SESSION_REFRESH_EMPTY,
  pendingActionMore,
  MEMORY_CAPSULE_SEARCH_PLACEHOLDER,
} from '@/design-system/copy/plainCopy';
// T-354：消息排队（状态机 + 排队 UI 都在这一份里，见文件头注释的三条纪律）
import {
  useMessageQueue,
  runInterruptSend,
  runComposerInterrupt,
  MessageQueuePanel,
} from './GlobalAIAssistant.queue';
import type { ChatUserQuestion, ProtocolGuardInfo } from '@/api/ai';

import { ConversationTurnTimeline } from '@/components/ai/ConversationTurnTimeline';
// T-229：对话列表的占位行与可拖拽宽度
import { ChatListResizeHandle } from './ai/ChatListResizeHandle';
import { GlobalChatListColumn } from './ai/GlobalChatListColumn';
import {
  nextNewChatDraft,
  newChatSessionId,
  isDraftPending,
  type NewChatDraft,
} from './ai/newChatDraft';
import type { GroupModelOption, GroupConversationEntry, GroupSSEStatus } from '@/api/ai';
import { v4 as uuidv4 } from 'uuid';
import { ensureModelReady, withTimeout, checkOneModelReady } from '@/lib/modelReadyGuard';
import { classifyAIError, rawAIErrorText } from '@/utils/aiErrorHandler';
import { applyQualityGateToCommit } from '@/utils/qualityGateCommit';
import { apiJson } from '@/lib/apiFetch';
import { useConnectionStore } from '@/stores/useConnectionStore';
import {
  normalizeAlternativeVersions,
  onToolProgressShared,
  AssistantModelConfigPanel,
  GroupModelSelectorModal,
  SlashAndContextMenus,
  AssistantEmptyState,
  AssistantMessageGroupView,
  AssistantMessageItem,
  AssistantMemoryDrawer,
  ArisCarryBar,
  useArisCarry,
  arisCarryLabel,
  AssistantModalsHost,
  useAssistantPanelResize,
  useAssistantScrollAndStats,
  useAssistantInputContextMenu,
  type AIAssistantState,
} from './ai/assistant';
import {
  deriveFollowUpSuggestions,
  getTabKindIcon,
  getTabKindLabel,
} from './ai/assistant/followUpSuggestions';
import AgentCardRenderer from './ai/AgentCardRenderer';

export const MAX_VISIBLE_ACTION_DOCKS = 2;
export { MEMORY_CAPSULE_SEARCH_PLACEHOLDER };

/** T-391 / T-398：全局面板正文与步骤卡统一走 renderMessageContent 与 MessageSteps 共享体系 */
export function renderGlobalMessageSteps(msg: Message, isDark: boolean) {
  const extraResults = (msg as { webSearchResults?: any[] }).webSearchResults;
  return (
    <>
      {msg.timeline && (
        <MessageSteps
          timeline={msg.timeline}
          isDark={isDark}
          isStreaming={msg.status === 'streaming'}
          contentClassName="ai-message-content"
        />
      )}
      {renderMessageContent(msg.content)}
      {extraResults && (
        <WebSearchResultsBlock results={extraResults} isDark={isDark} />
      )}
    </>
  );
}

/* 工具协议净化收成单点：实现在 ai/toolProtocolSanitizer.ts，这里只做本地引入 + 旧名字转发。
 * 旧调用方（消息收尾、流式 onChunk）继续用同一套函数，不再各自维护一份正则。 */
import {
  stripToolProtocolArtifacts,
  finalizeAssistantText,
} from './ai/toolProtocolSanitizer';

export {
  stripToolProtocolArtifacts,
  stripToolProtocolArtifactsDetailed,
  finalizeAssistantText,
  sanitizeForRender,
  TOOL_MARKER_ANOMALY_THRESHOLD,
  TOOL_PROTOCOL_EMPTY_HINT,
  TOOL_CALLING_HINT,
  type ToolArtifactStripResult,
} from './ai/toolProtocolSanitizer';

import { getCSS } from './GlobalAIAssistant.css';
import {
  type Message, type ChatSession,
  type MessageActionCard, type TargetNovelItem,
  type SelectionAction, type PageRecommendation,
  type ToolProgressEvent, mergeToolProgress,
  CURRENT_SESSION_KEY, DRAFT_KEY,
  SLASH_COMMANDS,
  buildAssistantSystemPrompt, setAssistantMethodBlock, setAssistantMethodBlockLoader,
  setAssistantMethodUsageReporter, reportAssistantMethodUsage, ensureAssistantMethodBlock,
  ruleBasedCritic, isMinimalContextRequest, cleanThinkingText,
  clearHistory, loadSessions, saveSessions, generateSimpleTitle, getPageTitle,
  normalizeInterruptedSessions,
  reassignIncubationSessions, type SessionsReassignDetail,
  getSelectedOrEditorContent, getPageRecommendationPool, shufflePick, RECOMMENDATION_DISPLAY_COUNT,
  assistantMethodCardCount, assistantMethodBlockText,
  type LivePageContext, type CitationReport,
} from './GlobalAIAssistant.types';
import { getActiveBrowserPage } from './browser/browserEvents';
import { openSkillPanel } from './skill/skillPanelEvents';
import { AgentPlanModePanel, type PlanStepItem } from './ai/AgentPlanModePanel';
import { type ArtifactDeliverable } from './ai/AgentArtifactCanvasDrawer';
import { usePresentedArtifacts, presentedFilesFrom } from './ai/presentedArtifacts';
import { resolveUnverifiedClaims } from './ai/unverifiedClaimBadge';
import {
  ATTACHMENT_INLINE_MAX_CHARS,
  ATTACHMENT_INLINE_TOTAL_MAX_CHARS,
  shouldOffloadAttachment,
  slimHistoryEntry,
} from './ai/chatPayloadOptimizer';
import { storeSessionAttachment } from '../api/ai';
import { useTraceStore } from '../stores/useTraceStore';
import { useViewportWidth } from '../hooks/useViewportWidth';

/* ================================================================
 *  全局 AI 助手
 *  功能：悬浮触发器 + 侧边栏面板 + 划词菜单 + Ctrl+K + SSE流式
 *  新增：12项写作辅助功能（质量审计、角色检查、伏笔追踪、情绪曲线、
 *        多版本续写、读者视角、竞品对标、大纲生成、风格切换、
 *        世界观检查、写作统计、节奏分析、对话优化）
 * ================================================================ */

/* ==================== 主组件 ==================== */

/** 附件内联直喂上限（超过自动走后端无损托管 + 按需翻阅工具，不再硬截断丢弃） */
const ATTACHMENT_MAX_CHARS = ATTACHMENT_INLINE_MAX_CHARS;
const ATTACHMENT_TOTAL_MAX_CHARS = ATTACHMENT_INLINE_TOTAL_MAX_CHARS;

const AIAssistant: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  // 编辑区多标签状态（用于感知当前处于哪个特定标签或文档，如浏览器、孵化或特定小说）
  // 优先精确匹配 pathname，避免 /ranking 抢先命中 /ranking/insight 等独立子标签
  const openEditorTabs = useEditorTabsStore((s) => s.tabs);
  const activeEditorTab = useEditorTabsStore(
    (s) =>
      s.tabs.find((t) => t.path.split('?')[0] === location.pathname) ??
      s.tabs.find((t) => t.path === location.pathname || location.pathname.startsWith(`${t.path.split('?')[0]}/`)),
  );
  const activeTabKind = activeEditorTab?.kind;
  const rankingPlatform = useRankingStore((s) => s.selectedPlatform);
  const rankingChannel = useRankingStore((s) => s.selectedChannel);
  const rankingCategory = useRankingStore((s) => s.selectedSubCategory);
  const rankingTopBookTitle = useRankingStore((s) => s.rankedBooks[0]?.name || '');
  /* C-6（2026-12-18 定版）：当前页引用**默认关**——正文/页面环境不自动进
     模型，显式点面板里的「+ 引用当前页」才进；选择持久化，用户开过就记住。
     旧口径默认开（Chrome Gemini 式自动分享）已废弃，无旧持久化值可兼容，
     故所有人首次都落到默认关。 */
  const [shareCurrentTab, setShareCurrentTabState] = useState<boolean>(() => {
    try { return localStorage.getItem('lizuihaoshi-share-current-tab') === '1'; } catch { return false; }
  });
  const setShareCurrentTab = (next: boolean) => {
    setShareCurrentTabState(next);
    try { localStorage.setItem('lizuihaoshi-share-current-tab', next ? '1' : '0'); } catch { /* 隐私模式写不进不阻断 */ }
  };
  // 认知 L4：本轮 AI 实际收到的上下文（前端注入项 + 后端 context_manifest）+ 明细弹层
  const [lastContextManifest, setLastContextManifest] = useState<ChatContextManifest | null>(null);
  const [lastFrontendContextItems, setLastFrontendContextItems] = useState<ChatContextManifestItem[]>([]);
  // 清单必须能回答“哪一会话、哪条助手消息实际收到了这些上下文”，否则切会话会串显。
  const [contextManifestOwner, setContextManifestOwner] = useState<{ sessionId: string; messageId: string } | null>(null);
  const [contextManifestOpen, setContextManifestOpen] = useState(false);
  // 清单里展开查看的输入侧片段（null = 全部收起）
  const [expandedContextItemId, setExpandedContextItemId] = useState<string | null>(null);
  const [extraSharedTabKeys, setExtraSharedTabKeys] = useState<string[]>([]);
  const activeTabShareLabel = useMemo(() => {
    if (activeEditorTab?.kind === 'browser') {
      const liveBrowserTitle = (getActiveBrowserPage()?.title || '').trim();
      if (liveBrowserTitle && liveBrowserTitle !== '新标签页') return liveBrowserTitle;
    }
    return (activeEditorTab?.title || '').trim() || getPageTitle(location.pathname) || '当前页面';
  }, [activeEditorTab?.kind, activeEditorTab?.title, location.pathname]);
  const activeTabShareIcon = useMemo(
    () => (activeEditorTab ? getTabKindIcon(activeEditorTab) : '📑'),
    [activeEditorTab],
  );
  const extraSharedTabs = useMemo(
    () => openEditorTabs.filter((t) => extraSharedTabKeys.includes(t.key) && t.key !== activeEditorTab?.key),
    [openEditorTabs, extraSharedTabKeys, activeEditorTab?.key],
  );
  const theme = useSettingsStore((s) => s.theme);
  const models = useSettingsStore((s) => s.models);
  const currentModelId = useSettingsStore((s) => s.currentModelId);
  const customSlashCommands = useSettingsStore((s) => s.customSlashCommands);
  const setCustomSlashCommands = useSettingsStore((s) => s.setCustomSlashCommands);
  const setCurrentModel = useSettingsStore((s) => s.setCurrentModel);
  const aiContextEvolutionEnabled = useSettingsStore((s) => s.aiContextEvolutionEnabled);
  const setAiContextEvolutionEnabled = useSettingsStore((s) => s.setAiContextEvolutionEnabled);
  const aiMemoryRecallEnabled = useSettingsStore((s) => s.aiMemoryRecallEnabled);
  const setAiMemoryRecallEnabled = useSettingsStore((s) => s.setAiMemoryRecallEnabled);
  const aiWorkbenchContractEnabled = useSettingsStore((s) => s.aiWorkbenchContractEnabled);
  const setAiWorkbenchContractEnabled = useSettingsStore((s) => s.setAiWorkbenchContractEnabled);
  // 同屏展开状态：细粒度订阅，避免无关字段触发 6800 行组件重渲染
  const isOpen = useGlobalAIAssistantStore((s) => s.isOpen);
  const setOpen = useGlobalAIAssistantStore((s) => s.setOpen);
  const toggleOpen = useGlobalAIAssistantStore((s) => s.toggleOpen);
  const sidebarCollapsed = useGlobalAIAssistantStore((s) => s.sidebarCollapsed);
  const toggleSidebarCollapsed = useGlobalAIAssistantStore((s) => s.toggleSidebarCollapsed);
  const panelWidth = useGlobalAIAssistantStore((s) => s.panelWidth);
  const setPanelWidth = useGlobalAIAssistantStore((s) => s.setPanelWidth);
  const setChatListAndPanelWidth = useGlobalAIAssistantStore((s) => s.setChatListAndPanelWidth);
  const floatMode = useGlobalAIAssistantStore((s) => s.floatMode);
  const panelPos = useGlobalAIAssistantStore((s) => s.panelPos);
  const setPanelPos = useGlobalAIAssistantStore((s) => s.setPanelPos);
  const setFloatMode = useGlobalAIAssistantStore((s) => s.setFloatMode);
  const embeddedOpen = useGlobalAIAssistantStore((s) => s.embeddedOpen);
  const ballPos = useGlobalAIAssistantStore((s) => s.ballPos);
  const pendingPrompt = useGlobalAIAssistantStore((s) => s.pendingPrompt);
  const clearPendingPrompt = useGlobalAIAssistantStore((s) => s.clearPendingPrompt);
  // 统一 AI 上下文总线：感知当前所在作品/孵化项目，驱动顶栏上下文胶囊与会话筛选
  const activeAIContext = useAIContextStore((s) => s.activeContext);
  const aiContextDetached = useAIContextStore((s) => s.detached);
  const activePartitionKey =
    !activeAIContext || aiContextDetached
      ? 'global'
      : `${activeAIContext.scope}:${(activeAIContext.targetId || activeAIContext.targetTitle || '').trim()}`;
  const setAIContextDetached = useAIContextStore((s) => s.setDetached);
  const missingAIContext = useAIContextStore((s) => s.missingContext);
  // A1：待审批工单数（面板收起时悬浮球 waiting 含待审批，不只认提问卡）
  const pendingApprovalCount = usePendingApprovalCount();
  // A7：作者规则只随创作上下文的 targetId，孵化/通用/解绑明示不注入，禁残留 currentNovel
  const authorRulesNovelId =
    activeAIContext?.scope === 'editor' && !aiContextDetached
      ? activeAIContext.targetId
      : undefined;
  const authorRulesUnavailableReason = authorRulesNovelId
    ? undefined
    : activeAIContext?.scope === 'incubation' && !aiContextDetached
      ? '孵化上下文不注入作品铁律：这里没有绑定的作品，专属铁律请到创作上下文里编辑。'
      : activeAIContext && aiContextDetached
        ? '已解绑上下文，本轮不注入作品铁律；点上下文胶囊恢复绑定后生效。'
        : '通用对话未绑定作品，本轮不注入作品铁律；到创作页打开作品后生效。';
  const aiSessionFilter = useAIContextStore((s) => s.sessionFilter);
  const setAISessionFilter = useAIContextStore((s) => s.setSessionFilter);
  const isDark = theme === 'dark';
  // DeepSeek Harness 风格：对话 / 轨迹 顶栏 Tab 切换
  const [mainViewTab, setMainViewTab] = useState<'chat' | 'trace'>('chat');
  const [quickPromptsExpanded, setQuickPromptsExpanded] = useState(false);
  const activeTrace = useTraceStore((s) => s.activeTrace);
  const traceEventsCount = activeTrace?.events?.length || 0;
  const textSecondary = 'var(--ds-text-secondary)';
  const textTertiary = 'var(--ds-text-tertiary)';
  const accent = 'var(--ds-accent)';

  // 多模态模式：chat / image / video
  const [aiMode, setAiMode] = useState<'chat' | 'image' | 'video'>('chat');

  // 惰性初始化会话：彻底修复原 useRef(loadSessions()) 每次渲染都同步 JSON.parse 全量 localStorage 的严重卡顿
  const [state, setState] = useState<AIAssistantState>(() => {
    const initialSessions = loadSessions();
    const stored = localStorage.getItem(CURRENT_SESSION_KEY);
    const initialSessionId =
      stored && initialSessions.some((s) => s.id === stored)
        ? stored
        : initialSessions.length > 0
          ? initialSessions[0].id
          : null;
    return {
      messages: initialSessionId
        ? (initialSessions.find((s) => s.id === initialSessionId)?.messages ?? [])
        : [],
      inputText: localStorage.getItem(DRAFT_KEY) || '',
      isStreaming: false,
      showSlashMenu: false,
      slashFilter: '',
      slashSelectedIdx: 0,
      showContextPicker: false,
      contextPickerFilter: '',
      contextPickerIdx: 0,
      showMentionMenu: false,
      mentionFilter: '',
      mentionIdx: 0,
      selectionPopup: null,
      isGroupMode: false,
      selectedGroupModels: [],
      showGroupSelector: false,
      groupRounds: 2,
      groupMode: 'auto',
      groupReviewerModelId: '',
      groupProgress: null,
      replyDraft: null,
      showMemoryDrawer: false,
      memories: [],
      selectedMsgIds: new Set(),
      contextMenu: null,
      attachments: [],
      contextAnchors: [],
      sessions: initialSessions,
      currentSessionId: initialSessionId,
      sessionSearchText: '',
    };
  });

  /* P1-4：会话级模型 —— 优先用当前会话记录的模型；会话没有记录（老数据/新会话）
     才回落到全局选中模型。这样切会话不会把上一段的模型带过来。 */
  const resolveChatModel = useCallback(() => {
    const sid = state.currentSessionId;
    const session = sid ? state.sessions.find((s) => s.id === sid) : null;
    const settingsState = useSettingsStore.getState();
    const match = pickSessionModel(session, settingsState.models);
    if (match) return match;
    return settingsState.getCurrentChatModel?.() ?? settingsState.getCurrentModel();
  }, [state.currentSessionId, state.sessions]);

  /* T-364：联网三态（自判 / 强制 / 关）不再存本面板 state —— 三处面板共用一个存储键、
     一份模块级真值（components/ai/ComposerWebSearchToggle.tsx），切换即刻三处同值。 */
  const [webSearchMode, setWebSearchMode] = useWebSearchMode();
  const [leaderMode, setLeaderMode] = useLeaderMode();

  /* P1-7：作者规则两态（开/关）—— 三处共用一个存储键、一份模块级真值（同联网口径）。 */
  const [authorRulesMode, setAuthorRulesMode] = useAuthorRulesMode();

  /* ===== T-357 就地编辑 =====
     用户原话：「编辑消息改成直接在那条消息中编辑」。编辑态只活在这份本地 state 里：
     消息本身不动（取消就是什么都不做），保存时再拿新文字重发。
     ref 镜像草稿，键盘/按钮回调读到的永远是最新值，不受闭包延迟影响。 */
  const [editingMessage, setEditingMessage] = useState<{ id: string; draft: string } | null>(null);
  const editingMessageRef = useRef<{ id: string; draft: string } | null>(null);
  const editTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const editingMsgId = editingMessage?.id ?? null;

  // Agent 操作确认弹窗显示状态
  const [actionModalOpen, setActionModalOpen] = useState(false);

  // 现代 Agent 规划模式 (Plan Mode) 状态
  const [isPlanMode, setIsPlanMode] = useState(false);
  /** P0-3：内核正在等回答的提问（DSH 阻塞式，不是“提问即结束”） */
  const [liveQuestion, setLiveQuestion] = useState<{
    questions: ChatUserQuestion[]; callId: string; sessionId?: string;
    /** reconcile 从任务表恢复的卡（后端不再 waiting 时可被对账清掉） */
    restored?: boolean;
    /** 跨会话兜底领养的卡（桌面壳/Edge 会话 id 不一致）：明示来源，只走后端 answer */
    foreign?: boolean;
  } | null>(null);
  /** 已经提交过答案的提问 callId：本轮 finalize 时不得再把这张提问卡塞回历史消息（否则选完又会冒出来） */
  const answeredQuestionCallIdsRef = useRef<Set<string>>((() => {
    try {
      const raw = sessionStorage.getItem('lzh:answered-question-call-ids');
      const list = raw ? JSON.parse(raw) : [];
      return new Set(Array.isArray(list) ? list.map(String) : []);
    } catch { return new Set<string>(); }
  })());
  const markQuestionAnswered = useCallback((callId: string) => {
    if (!callId) return;
    answeredQuestionCallIdsRef.current.add(String(callId));
    try {
      sessionStorage.setItem(
        'lzh:answered-question-call-ids',
        JSON.stringify([...answeredQuestionCallIdsRef.current].slice(-200)));
    } catch { /* 存储不可用时退回内存 */ }
  }, []);
  const liveQuestionRef = useRef<typeof liveQuestion>(null);
  const lastFusionRef = useRef<{ chatSessionId: string; fusionSessionId: string; fusionMeta?: Record<string, unknown> } | null>(null);
  liveQuestionRef.current = liveQuestion;
  /**
   * T-458：计划模式的**意图**要跟着请求走。
   * buildContextAwarePrompt 是普通函数、调用点散在若干回调里，闭包可能拿到旧的 isPlanMode，
   * 所以用 ref 读最新值；同时保证「点了开关但请求里没带意图」这种纯 UI 开关不会再出现。
   */
  const planModeRef = useRef(false);
  useEffect(() => { planModeRef.current = isPlanMode; }, [isPlanMode]);
  const [isPlanGenerating, setIsPlanGenerating] = useState(false);
  const [planGoal, setPlanGoal] = useState('制定小说全流程创作与重构行动方案');
  const [planSteps, setPlanSteps] = useState<PlanStepItem[]>([]);
  const [isPlanExecuting, setIsPlanExecuting] = useState(false);
  const [planTaskId, setPlanTaskId] = useState<string>('');

  // 成果物画布 (Artifact Canvas) 状态，真实动态，初始从 localStorage 或空列表加载
  const [artifactCanvasOpen, setArtifactCanvasOpen] = useState(false);
  const [artifacts, setArtifacts] = useState<ArtifactDeliverable[]>(() => {
    try {
      const saved = localStorage.getItem('global_ai_artifacts');
      return saved ? JSON.parse(saved) : [];
    } catch {
      return [];
    }
  });
  const [activeArtifactId, setActiveArtifactId] = useState<string>('');

  // T-466：内核 present 的投递帧 → 画布条目（三个流式入口共用同一个处理器）
  const onPresentedArtifacts = usePresentedArtifacts(setArtifacts, setActiveArtifactId);

  /* ===== P0-7：Todo / Goal / Schedule 状态（内核工具的真实投影） ===== */
  const [agentTodo, setAgentTodo] = useState<AgentTodoState | null>(null);
  const [agentGoal, setAgentGoal] = useState<ChatGoalState | null>(null);
  const [agentGoalPending, setAgentGoalPending] = useState('');
  const [agentSchedule, setAgentSchedule] = useState<ChatScheduleItem[]>([]);
  const [showScheduleDrawer, setShowScheduleDrawer] = useState(false);
  /* P1-1：子代理 / 工作流 / 后台作业（内核事件投影，按会话持久化） */
  const [agentRuntime, setAgentRuntime] = useState<AgentRuntimeState>(EMPTY_AGENT_RUNTIME);
  const agentStateLoadedRef = useRef('');
  const agentStateKey = `lzh:agent-state:${state.currentSessionId || 'draft'}`;

  // 主动提醒：不依赖用户再发一句话。轮询只领取通知，不自动发起 LLM 回合。
  useEffect(() => {
    let disposed = false;
    let checking = false;
    const checkDue = async () => {
      if (disposed || checking || document.visibilityState === 'hidden') return;
      const sid = String(stateRef.current.currentSessionId || '').trim();
      if (!sid) return;
      checking = true;
      try {
        const resp = await client.post<any, any>('/agent/schedule/due', { session_id: sid, limit: 10 });
        const payload = resp?.data?.data ?? resp?.data ?? {};
        const items = Array.isArray(payload.items) ? payload.items : [];
        for (const item of items) {
          if (!item || typeof item !== 'object') continue;
          const title = String(item.title || '定时提醒');
          const prompt = String(item.prompt || '').trim();
          const ownerSid = String(item.session_id || '').trim();
          const content = prompt ? `${title}：${prompt}` : title;
          antdMessage.info({
            key: `schedule-due-${String(item.id || title)}`,
            content: ownerSid && ownerSid !== sid ? (
              <button
                type="button"
                className="ai-reference-chip"
                style={{ height: 'auto', minHeight: 22, textAlign: 'left' }}
                onClick={() => switchToSession(ownerSid)}
              >
                {content}（点击回到会话）
              </button>
            ) : content,
            duration: 10,
          });
        }
        if (items.length > 0) {
          try {
            const listResp = await client.post<any, any>('/agent/tools/execute', {
              tool: 'lzh_schedule_list', arguments: {}, session_id: sid,
            });
            const result = listResp?.data?.data?.result ?? listResp?.data?.result;
            const nextItems = Array.isArray(result?.items) ? result.items : [];
            setAgentSchedule(nextItems);
          } catch {
            // 通知已成功，列表刷新失败不重复领取/重复弹窗。
          }
        }
      } catch {
        // 后端暂不可用时静默等待下一轮；不能用重复弹窗打扰用户。
      } finally {
        checking = false;
      }
    };
    const timer = window.setInterval(() => { void checkDue(); }, 30_000);
    const onVisible = () => { if (document.visibilityState === 'visible') void checkDue(); };
    document.addEventListener('visibilitychange', onVisible);
    void checkDue();
    return () => {
      disposed = true;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
    // switchToSession 是稳定回调；只让轮询读取最新 stateRef，避免整段重建定时器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 按会话恢复；新会话从 draft 接棒时把正在跑的状态带过去，避免首轮中途清空
  useEffect(() => {
    const key = agentStateKey;
    if (agentStateLoadedRef.current === key) return;
    const previous = agentStateLoadedRef.current;
    agentStateLoadedRef.current = key;
    const carry = previous === 'lzh:agent-state:draft' || previous === '';
    if (carry) {
      try {
        localStorage.setItem(key, JSON.stringify({
          todo: agentTodo, goal: agentGoal, goalPending: agentGoalPending, schedule: agentSchedule,
          runtime: agentRuntime,
        }));
      } catch {
        // 存储不可用：状态只活在本轮
      }
      return;
    }
    try {
      const raw = localStorage.getItem(key);
      if (!raw) {
        setAgentTodo(null);
        setAgentGoal(null);
        setAgentGoalPending('');
        setAgentSchedule([]);
        setAgentRuntime(EMPTY_AGENT_RUNTIME);
        return;
      }
      const data = JSON.parse(raw);
      setAgentTodo(data?.todo && Array.isArray(data.todo.todos) ? data.todo : null);
      setAgentGoal(data?.goal && typeof data.goal === 'object' && typeof data.goal.id === 'string' ? data.goal : null);
      setAgentGoalPending(typeof data?.goalPending === 'string' ? data.goalPending : '');
      setAgentSchedule(Array.isArray(data?.schedule) ? data.schedule.filter((x: any) => x && typeof x.id === 'string') : []);
      setAgentRuntime(
        data?.runtime && Array.isArray(data.runtime.subagents)
          ? {
            subagents: data.runtime.subagents,
            workflow: data.runtime.workflow && typeof data.runtime.workflow === 'object' ? data.runtime.workflow : null,
            jobs: Array.isArray(data.runtime.jobs) ? data.runtime.jobs : [],
          }
          : EMPTY_AGENT_RUNTIME,
      );
    } catch {
      setAgentTodo(null);
      setAgentGoal(null);
      setAgentGoalPending('');
      setAgentSchedule([]);
      setAgentRuntime(EMPTY_AGENT_RUNTIME);
    }
  }, [agentStateKey, agentTodo, agentGoal, agentGoalPending, agentSchedule, agentRuntime]);

  // 状态变化即落盘（刷新后仍在）
  useEffect(() => {
    if (agentStateLoadedRef.current !== agentStateKey) return;
    try {
      localStorage.setItem(agentStateKey, JSON.stringify({
        todo: agentTodo,
        goal: agentGoal,
        goalPending: agentGoalPending,
        schedule: agentSchedule.slice(0, 50),
        runtime: {
          subagents: agentRuntime.subagents.slice(-20),
          workflow: agentRuntime.workflow,
          jobs: agentRuntime.jobs.slice(-10),
        },
      }));
    } catch {
      // 存储满 / 隐私模式：状态只活在本轮，不影响对话
    }
  }, [agentStateKey, agentTodo, agentGoal, agentGoalPending, agentSchedule, agentRuntime]);

  // P0-2：挂载/切会话先向后端任务表对账，快照覆盖 localStorage 投影
  // （事件是输入、表是真源；投影只作缓存，冲突以快照为准）。
  useEffect(() => {
    const sid = String(state.currentSessionId || '').trim();
    let disposed = false;
    const reconcile = async () => {
      try {
        const resp = await client.get<any, any>('/ai/agent-tasks/snapshot', {
          params: { session_id: sid },
        });
        if (disposed) return;
        // client 拦截器已解包到 body 本身，resp 就是 {task, waiting_task}；
        // 之前只读 resp.data.* 永远是 undefined，快照对账等于没跑（实测卡不恢复）
        const task = resp?.task ?? resp?.data?.data?.task ?? resp?.data?.task ?? null;
        const waitingTask = resp?.waiting_task ?? resp?.data?.data?.waiting_task ?? resp?.data?.waiting_task ?? null;
        if ((!task || typeof task !== 'object') && !waitingTask) return;
        if (!task || typeof task !== 'object') {
          const wpq = waitingTask?.pending_question;
          if (waitingTask?.status === 'waiting_user' && wpq && Array.isArray(wpq.questions) && wpq.questions.length > 0
            && !answeredQuestionCallIdsRef.current.has(String(wpq.call_id || ''))) {
            setLiveQuestion((prev: any) => prev ?? {
              questions: wpq.questions,
              callId: String(wpq.call_id || ''),
              sessionId: String(waitingTask.session_id || sid),
              restored: true,
              foreign: String(waitingTask.session_id || sid) !== sid,
            });
          }
          return;
        }
        const steps = Array.isArray(task.steps) ? task.steps : [];
        if (steps.length > 0) {
          const todos = steps.map((step: any) => ({
            content: String(step?.title || ''),
            status: (['pending', 'in_progress', 'completed'].includes(step?.status)
              ? step.status
              : step?.status === 'done' ? 'completed' : 'pending') as ChatTodoItem['status'],
          }));
          setAgentTodo({
            todos,
            counts: {
              pending: todos.filter((t: ChatTodoItem) => t.status === 'pending').length,
              inProgress: todos.filter((t: ChatTodoItem) => t.status === 'in_progress').length,
              completed: todos.filter((t: ChatTodoItem) => t.status === 'completed').length,
            },
          });
        }
        // 提问卡恢复：waiting_user 的 pending_question 必须把卡片带回来，
        // 否则刷新/切会话后界面只剩「正在思考」，后端却在等回答（实测卡住）
        const pq = task.pending_question;
        if (task.status === 'waiting_user' && pq && Array.isArray(pq.questions) && pq.questions.length > 0
          && !answeredQuestionCallIdsRef.current.has(String(pq.call_id || ''))) {
          setLiveQuestion({
            questions: pq.questions,
            callId: String(pq.call_id || ''),
            sessionId: sid,
            restored: true,
          });
        } else if (waitingTask?.status === 'waiting_user'
          && Array.isArray(waitingTask?.pending_question?.questions)
          && waitingTask.pending_question.questions.length > 0
          && !answeredQuestionCallIdsRef.current.has(String(waitingTask.pending_question.call_id || ''))) {
          // 跨会话兜底：桌面壳与浏览器各存一份会话 id，本会话查不到时
          // 用最近一条等回答的任务把提问卡带回来，避免假死在「正在思考」
          setLiveQuestion((prev: any) => prev ?? {
            questions: waitingTask.pending_question.questions,
            callId: String(waitingTask.pending_question.call_id || ''),
            sessionId: String(waitingTask.session_id || sid),
            restored: true,
            foreign: String(waitingTask.session_id || sid) !== sid,
          });
        }
        // 自愈轮询只推不清修（批2）：恢复卡在后端已非 waiting（另一壳答完/
        // 过期/被续轮收掉）时清掉，不留幽灵卡占位阻塞真卡。
        const _waitingCallIds = new Set([
          task.status === 'waiting_user' ? String(pq?.call_id || '') : '',
          waitingTask?.status === 'waiting_user'
            ? String(waitingTask?.pending_question?.call_id || '') : '',
        ].filter(Boolean));
        setLiveQuestion((prev: any) => (
          prev?.restored && prev.callId && !_waitingCallIds.has(String(prev.callId))
            ? null : prev));
        if (typeof task.goal === 'string' && task.goal.trim()) {
          setAgentGoal({
            id: String(task.task_id || sid),
            revision: 0,
            objective: task.goal,
            phase: task.status === 'paused' ? 'paused'
              : task.status === 'done' ? 'complete' : 'active',
          });
        }
      } catch {
        // 后端暂不可用：保留 localStorage 投影，不打扰用户
      }
    };
    void reconcile();
    // 提问卡丢失自愈：流式帧丢了/热更新没重跑 effect 时，10 秒内从任务表把卡带回来，
    // 不让界面停在「正在思考」而后端在等回答
    const timer = window.setInterval(() => { void reconcile(); }, 10000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [state.currentSessionId]);

  const onTodoEvent = useCallback((todos: ChatTodoItem[], counts: ChatTodoCounts) => {
    setAgentTodo({ todos, counts });
  }, []);

  const onGoalEvent = useCallback((goal: ChatGoalState | null, meta?: { pending?: boolean; objective?: string }) => {
    setAgentGoal(goal);
    setAgentGoalPending(!goal && meta?.pending ? (meta.objective || '正在创建目标') : '');
  }, []);

  const onScheduleEvent = useCallback((event: ChatScheduleEvent) => {
    setAgentSchedule((prev) => {
      if (event.action === 'list') return event.items;
      if (event.action === 'delete') return prev.filter((item) => item.id !== event.id);
      if (event.item) {
        const index = prev.findIndex((item) => item.id === event.item!.id);
        if (index >= 0) {
          const next = [...prev];
          next[index] = event.item;
          return next;
        }
        return [...prev, event.item];
      }
      return prev;
    });
  }, []);

  /* ===== P1-1：子代理 / 工作流 / 后台作业（内核事件，只累积不推理） ===== */
  const onSubagentStarted = useCallback((info: ChatSubagentInfo) => {
    setAgentRuntime((prev) => ({
      ...prev,
      subagents: [...prev.subagents.filter((x) => x.runId !== info.runId), info],
    }));
  }, []);

  const onSubagentFinished = useCallback((info: ChatSubagentInfo) => {
    setAgentRuntime((prev) => {
      const exists = prev.subagents.some((x) => x.runId === info.runId);
      return {
        ...prev,
        subagents: exists
          ? prev.subagents.map((x) => (x.runId === info.runId ? { ...x, ...info, role: info.role || x.role, startedAt: x.startedAt } : x))
          : [...prev.subagents, info],
      };
    });
  }, []);

  const onWorkflowEvent = useCallback((event: ChatWorkflowEvent) => {
    setAgentRuntime((prev) => {
      const workflowId = String(event.workflowId || prev.workflow?.workflowId || '');
      if (!workflowId) return prev;
      const base: ChatWorkflowState = prev.workflow && prev.workflow.workflowId === workflowId
        ? prev.workflow
        : { workflowId, title: '', phase: '', logs: [], agents: [], status: 'running' };
      const next: ChatWorkflowState = { ...base };
      const metaTitle = String((event.meta as Record<string, unknown> | undefined)?.title
        ?? (event.meta as Record<string, unknown> | undefined)?.name ?? '');
      if (event.type === 'workflow_started') {
        next.status = 'running';
        if (metaTitle || event.title) next.title = metaTitle || String(event.title);
      } else if (event.type === 'workflow_phase') {
        next.phase = String(event.title || next.phase);
      } else if (event.type === 'workflow_log') {
        next.logs = [...next.logs, { seq: next.logs.length + 1, message: String(event.message || '') }].slice(-30);
      } else if (event.type === 'workflow_agent_started') {
        const seq = Number(event.seq || 0);
        next.agents = [
          ...next.agents.filter((a) => a.seq !== seq),
          { seq, label: String(event.label || ''), phase: event.phase, childId: event.childId },
        ];
      } else if (event.type === 'workflow_agent_finished') {
        next.agents = next.agents.map((a) => (
          a.seq === Number(event.seq || 0) ? { ...a, outcome: event.outcome } : a
        ));
      } else if (event.type === 'workflow_result') {
        next.status = event.stopReason === 'completed' ? 'done' : 'failed';
        next.result = {
          stopReason: String(event.stopReason || ''),
          error: event.error ? String(event.error) : undefined,
          agentsStarted: event.agentsStarted,
        };
      }
      return { ...prev, workflow: next };
    });
  }, []);

  const onJobEvent = useCallback((event: ChatJobEvent) => {
    setAgentRuntime((prev) => {
      const jobId = String((event.job || {}).id ?? (event.job || {}).jobId ?? '');
      const jobs = jobId
        ? [...prev.jobs.filter((x) => String((x.job || {}).id ?? (x.job || {}).jobId ?? '') !== jobId), event]
        : [...prev.jobs, event];
      return { ...prev, jobs: jobs.slice(-10) };
    });
  }, []);

  // 成果物自动持久化
  useEffect(() => {
    try {
      localStorage.setItem('global_ai_artifacts', JSON.stringify(artifacts.slice(0, 30)));
    } catch {
      // 忽略存储异常
    }
  }, [artifacts]);

  // 真实动态生成/重新生成规划
  const handleRegeneratePlan = useCallback(async (customGoal?: string) => {
    const targetGoal = (customGoal || planGoal || '').trim() || '制定当前作品创作或技术开发执行方案';
    setPlanGoal(targetGoal);
    setIsPlanGenerating(true);
    const activeNovelId = useNovelStore.getState().currentNovel?.id;
    try {
      const editorCtx = getSelectedOrEditorContent();
      const res = await agentPlanApi.generate({
        goal: targetGoal,
        novel_id: activeNovelId || undefined,
        context: editorCtx ? editorCtx.slice(0, 1000) : undefined,
      });
      if (res && res.success && Array.isArray(res.steps)) {
        setPlanSteps(res.steps);
        if (res.goal) setPlanGoal(res.goal);
        if (res.task_id || res.plan_id) setPlanTaskId(res.task_id || res.plan_id);
        antdMessage.success(`已成功为目标【${targetGoal.slice(0, 18)}】生成 ${res.steps.length} 步执行蓝图！`);
      } else {
        throw new Error(res?.error || '生成规划失败');
      }
    } catch (err: any) {
      console.error('[GlobalAIAssistant] 生成规划异常:', err);
      antdMessage.error(`生成规划失败: ${err?.message || '未知错误'}`);
    } finally {
      setIsPlanGenerating(false);
    }
  }, [planGoal]);

  // 任务状态恢复：主动拉取后端持久化状态，同步已完成/已批准步骤，防重放与故障恢复
  const handleRefreshPlanStatus = useCallback(async () => {
    const tid = planTaskId || planSteps[0]?.task_id || planSteps[0]?.plan_id;
    if (!tid) return;
    const activeNovelId = useNovelStore.getState().currentNovel?.id;
    try {
      const res = await agentPlanApi.getTaskStatus(tid, activeNovelId || undefined);
      if (res && res.success && res.found && Array.isArray(res.steps)) {
        setPlanSteps(res.steps);
        if (res.goal) setPlanGoal(res.goal);
        antdMessage.success('已同步最新任务执行与持久化入库进度');
      }
    } catch (err: any) {
      console.warn('[GlobalAIAssistant] 刷新任务状态异常:', err);
    }
  }, [planTaskId, planSteps]);

  // 真实调度执行单个规划步骤（支持带审批凭证二次执行）
  const handleExecutePlanStep = useCallback(async (stepId: string, approvalTicketId?: string) => {
    const targetStep = planSteps.find((s) => s.id === stepId);
    if (!targetStep) return;

    setPlanSteps((prev) =>
      prev.map((s) => (s.id === stepId ? { ...s, status: 'running' } : s))
    );

    const activeNovelId = useNovelStore.getState().currentNovel?.id;
    try {
      const res = await agentPlanApi.executeStep({
        step_id: stepId,
        step: targetStep,
        goal: planGoal || '执行 Agent 规划步骤',
        novel_id: activeNovelId || undefined,
        approval_ticket_id: approvalTicketId || targetStep.approvalTicket?.ticket_id,
        task_id: targetStep.task_id,
        plan_version: targetStep.plan_version,
      });

      if (res && res.success) {
        if (res.status === 'pending_approval') {
          setPlanSteps((prev) =>
            prev.map((s) =>
              s.id === stepId
                ? {
                    ...s,
                    status: 'pending_approval',
                    approvalTicket: res.approval_ticket,
                    resultSummary: res.resultSummary || `步骤【${targetStep.title}】方案已生成，等待作者审批写入`,
                  }
                : s
            )
          );
          if (res.artifact) {
            setArtifacts((prev) => [res.artifact, ...prev]);
            setActiveArtifactId(res.artifact.id);
          }
          antdMessage.warning(`步骤【${targetStep.title}】拟调用写工具，已签发审批提案，请在面板中审查并点击「批准写入」！`);
        } else {
          setPlanSteps((prev) =>
            prev.map((s) =>
              s.id === stepId
                ? {
                    ...s,
                    status: 'completed',
                    approvalTicket: undefined,
                    resultSummary: res.resultSummary || `步骤【${targetStep.title}】执行完成`,
                  }
                : s
            )
          );
          if (res.artifact) {
            setArtifacts((prev) => [res.artifact, ...prev]);
            setActiveArtifactId(res.artifact.id);
            antdMessage.success(`步骤完成，产物《${res.artifact.title}》已生成至画布！`);
          }
        }
        return res;
      } else {
        throw new Error(res?.error || '执行步骤失败');
      }
    } catch (err: any) {
      console.error('[GlobalAIAssistant] 执行步骤异常:', err);
      setPlanSteps((prev) =>
        prev.map((s) => (s.id === stepId ? { ...s, status: 'failed', resultSummary: `执行失败: ${err?.message || '未知错误'}` } : s))
      );
      throw err;
    }
  }, [planSteps, planGoal]);

  // 用户批准规划步骤的写操作提案（统一调用 /api/ai/agent-plan/approve-step 闭环）
  const handleApprovePlanStep = useCallback(async (stepId: string, approvalTicketId?: string) => {
    const targetStep = planSteps.find((s) => s.id === stepId);
    if (!targetStep) return;
    const ticketId = approvalTicketId || targetStep.approvalTicket?.ticket_id;
    if (!ticketId) {
      antdMessage.error('缺少审批凭据 ID');
      return;
    }

    setPlanSteps((prev) =>
      prev.map((s) => (s.id === stepId ? { ...s, status: 'running' } : s))
    );

    const activeNovelId = useNovelStore.getState().currentNovel?.id;
    try {
      const res = await agentPlanApi.approveStep({
        ticket_id: ticketId,
        action: 'approve',
        step: targetStep,
        goal: planGoal || '执行已批准的规划步骤',
        novel_id: activeNovelId || undefined,
        task_id: targetStep.task_id,
        plan_version: targetStep.plan_version,
      });

      if (res && res.success) {
        setPlanSteps((prev) =>
          prev.map((s) =>
            s.id === stepId
              ? {
                  ...s,
                  status: 'completed',
                  approvalTicket: undefined,
                  resultSummary: res.resultSummary || `步骤【${targetStep.title}】已批准并完成底层数据写入`,
                }
              : s
          )
        );
        if (res.artifact) {
          setArtifacts((prev) => [res.artifact, ...prev]);
          setActiveArtifactId(res.artifact.id);
          antdMessage.success(`写入成功，产物《${res.artifact.title}》已生成至画布！`);
        }
        return res;
      } else {
        throw new Error(res?.error || '批准执行失败');
      }
    } catch (err: any) {
      console.error('[GlobalAIAssistant] 批准写操作异常:', err);
      setPlanSteps((prev) =>
        prev.map((s) => (s.id === stepId ? { ...s, status: 'failed', resultSummary: `写入失败: ${err?.message || '未知错误'}` } : s))
      );
      antdMessage.error(`批准写入失败: ${err?.message || '未知错误'}`);
      throw err;
    }
  }, [planSteps, planGoal]);

  // 用户拒绝规划步骤的写操作提案
  const handleRejectPlanStep = useCallback(async (stepId: string, approvalTicketId?: string) => {
    try {
      if (approvalTicketId) {
        await agentPlanApi.approveStep({ ticket_id: approvalTicketId, action: 'reject' });
      }
      setPlanSteps((prev) =>
        prev.map((s) => (s.id === stepId ? { ...s, status: 'failed', resultSummary: '作者已拒绝该步骤的写操作执行' } : s))
      );
      antdMessage.info('已拒绝该写操作执行');
    } catch (err: any) {
      console.error('[GlobalAIAssistant] 拒绝写操作异常:', err);
      antdMessage.error(`拒绝失败: ${err?.message || '未知错误'}`);
    }
  }, []);

  // 连续自动执行所有步骤（遇到写操作审批门禁时自动安全暂停，绝不假冒全部完成）
  const handleExecuteAllPlanSteps = useCallback(async () => {
    if (planSteps.length === 0) return;
    setIsPlanExecuting(true);
    let pausedForApproval = false;
    try {
      for (const step of planSteps) {
        if (step.status !== 'completed') {
          const res = await handleExecutePlanStep(step.id);
          if (res?.status === 'pending_approval') {
            pausedForApproval = true;
            antdMessage.info(`⏸️ 自动执行已安全暂停：步骤【${step.title}】拟写入底层数据，等待作者审批`);
            break;
          }
        }
      }
      if (!pausedForApproval) {
        antdMessage.success('🎉 恭喜！Agent 任务规划的所有步骤已全部顺利达成！');
      }
    } catch (err: any) {
      console.error('[GlobalAIAssistant] 自动执行中断:', err);
      antdMessage.error(`自动执行中断: ${err?.message || '未知错误'}`);
    } finally {
      setIsPlanExecuting(false);
    }
  }, [planSteps, handleExecutePlanStep]);

  // 获取所有待确认/审批操作卡片消息（新→旧）。
  // T-348：底部常驻舱最多铺两条，其余收进「还有 N 条」——否则多条工单会一列铺满、
  // 把输入框整个顶出屏幕。
  const pendingActionMsgs = useMemo(() => {
    const out: Message[] = [];
    for (let i = state.messages.length - 1; i >= 0; i--) {
      const m = state.messages[i];
      if (m.actionCard && (m.actionCard.status === 'pending' || m.actionCard.status === 'submitting')) {
        out.push(m);
      }
    }
    return out;
  }, [state.messages]);
  const latestPendingMsg = pendingActionMsgs.length > 0 ? pendingActionMsgs[0] : null;
  // 监听来自全局确认面板执行成功/取消事件，在对话流中追加结构化操作记录
  useEffect(() => {
    const handleNovelsDeleted = (e: Event) => {
      try {
        const customEvent = e as CustomEvent;
        const deletedItems = customEvent.detail?.deletedItems as TargetNovelItem[] | undefined;
        if (Array.isArray(deletedItems) && deletedItems.length > 0) {
          const titlesStr = deletedItems.map((n) => `• 《${n.title}》（ID: ${n.id}）`).join('\n');
          const confirmDoneMsg: Message = {
            id: uuidv4(),
            role: 'assistant',
            content: `## 🗑️ 已彻底清理选中的 ${deletedItems.length} 部小说\n\n已成功从数据库中物理级联删除以下作品，书架数据已实时刷新：\n\n${titlesStr}`,
            timestamp: new Date().toISOString(),
            status: 'done',
          };
          setState((s) => ({
            ...s,
            messages: [...s.messages, confirmDoneMsg],
          }));
        }
      } catch (err) {
        console.error('[GlobalAIAssistant] 追加删除成功消息异常:', err);
      }
    };

    const handleNovelsDeleteCancelled = () => {
      try {
        const cancelMsg: Message = {
          id: uuidv4(),
          role: 'assistant',
          content: '已取消本次删除操作，未对书架上的任何小说进行修改。',
          timestamp: new Date().toISOString(),
          status: 'done',
        };
        setState((s) => ({
          ...s,
          messages: [...s.messages, cancelMsg],
        }));
      } catch (err) {
        console.error('[GlobalAIAssistant] 追加取消删除消息异常:', err);
      }
    };

    const handleActionExecuted = (e: Event) => {
      try {
        const customEvent = e as CustomEvent;
        const tool = customEvent.detail?.tool;
        const result = customEvent.detail?.result;
        setState((s) => ({
          ...s,
          messages: s.messages.map((m) => {
            const list = (m.toolCalls || []).map((t) =>
              t.name === tool && (t.status === 'pending_confirm' || t.status === 'running')
                ? {
                    ...t,
                    status: 'success' as const,
                    message: '已批准执行',
                    result: typeof result === 'string' ? result : JSON.stringify(result || ''),
                  }
                : t
            );
            return { ...m, toolCalls: list };
          }),
        }));
      } catch (err) {
        console.error('[GlobalAIAssistant] 更新写操作状态异常:', err);
      }
    };

    const handleActionRejected = (e: Event) => {
      try {
        const customEvent = e as CustomEvent;
        const tool = customEvent.detail?.tool;
        setState((s) => ({
          ...s,
          messages: s.messages.map((m) => {
            const list = (m.toolCalls || []).map((t) =>
              t.name === tool && t.status === 'pending_confirm'
                ? {
                    ...t,
                    status: 'error' as const,
                    message: '已拒绝执行',
                    error: '作者拒绝了该操作提议',
                  }
                : t
            );
            return { ...m, toolCalls: list };
          }),
        }));
      } catch (err) {
        console.error('[GlobalAIAssistant] 更新拒绝状态异常:', err);
      }
    };

    const handleAgentConfirmDeleteNovels = (e: Event) => {
      try {
        const customEvent = e as CustomEvent;
        const novels = (customEvent.detail?.novels as TargetNovelItem[]) || [];
        const message = customEvent.detail?.message || '';
        const proposalToken = String(customEvent.detail?.proposalToken || '');
        const proposalIds = Array.isArray(customEvent.detail?.proposalIds)
          ? customEvent.detail.proposalIds.map(String)
          : novels.map((n) => String(n.id));
        if (!Array.isArray(novels) || novels.length === 0) return;

        const newCard: MessageActionCard = {
          type: 'confirm_delete_novels',
          title:
            novels.length === 1
              ? `确认彻底删除作品《${novels[0].title}》？`
              : `确认批量彻底清理选中的 ${novels.length} 部作品？`,
          description:
            '此操作将永久级联删除作品正文、目录与关联设定，物理数据库记录将彻底抹除，不可撤销。',
          novels,
          proposalToken,
          proposalIds,
          status: 'pending',
        };

        setState((s) => {
          const lastIdx = s.messages.length - 1;
          const lastMsg = s.messages[lastIdx];
          if (lastMsg && lastMsg.role === 'assistant') {
            return {
              ...s,
              messages: s.messages.map((m, idx) =>
                idx === lastIdx ? { ...m, actionCard: newCard } : m
              ),
            };
          } else {
            const newAssistantMsg: Message = {
              id: uuidv4(),
              role: 'assistant',
              content:
                message ||
                (novels.length === 1
                  ? `请在下方确认是否彻底删除小说《${novels[0].title}》（ID: ${novels[0].id}）。注意：该操作将永久物理删除该作品及其所有章节与关联设定，不可撤销。`
                  : `检测到书架上有 ${novels.length} 部测试作品，请在下方核对并勾选您需要清理的作品：`),
              timestamp: new Date().toISOString(),
              status: 'done',
              actionCard: newCard,
            };
            return {
              ...s,
              messages: [...s.messages, newAssistantMsg],
            };
          }
        });
        // 通过底部常驻审批舱 AgentActionBottomDock 与消息流内联卡片让用户直观审批，不遮挡全局工作台
        setActionModalOpen(false);
      } catch (err) {
        console.error('[GlobalAIAssistant] 接收删除确认卡片异常:', err);
      }
    };

    const handleAgentConfirmRequest = (e: Event) => {
      try {
        const customEvent = e as CustomEvent;
        const { title, content } = customEvent.detail || {};
        const newCard: MessageActionCard = {
          type: 'confirm_action',
          title: title || 'Agent 操作确认',
          description: content || 'Agent 请求执行修改操作，是否允许？',
          status: 'pending',
        };
        const newMsg: Message = {
          id: uuidv4(),
          role: 'assistant',
          content: `Agent 请求执行此操作，请在下方卡片中审查并确认：\n\n${content || ''}`,
          timestamp: new Date().toISOString(),
          status: 'done',
          actionCard: newCard,
        };
        setState((s) => ({
          ...s,
          messages: [...s.messages, newMsg],
        }));
        // 通过底部常驻审批舱与消息流内联卡片让用户直观审批
        setActionModalOpen(false);
      } catch (err) {
        console.error('[GlobalAIAssistant] 接收操作审批请求异常:', err);
      }
    };

    window.addEventListener('agent-novels-deleted', handleNovelsDeleted);
    window.addEventListener('agent-novels-delete-cancelled', handleNovelsDeleteCancelled);
    window.addEventListener('agent-action-executed', handleActionExecuted);
    window.addEventListener('agent-action-rejected', handleActionRejected);
    window.addEventListener('agent-confirm-delete-novels', handleAgentConfirmDeleteNovels);
    window.addEventListener('agent-confirm-request', handleAgentConfirmRequest);
    return () => {
      window.removeEventListener('agent-novels-deleted', handleNovelsDeleted);
      window.removeEventListener('agent-novels-delete-cancelled', handleNovelsDeleteCancelled);
      window.removeEventListener('agent-action-executed', handleActionExecuted);
      window.removeEventListener('agent-action-rejected', handleActionRejected);
      window.removeEventListener('agent-confirm-delete-novels', handleAgentConfirmDeleteNovels);
      window.removeEventListener('agent-confirm-request', handleAgentConfirmRequest);
    };
  }, []);

  const handleConfirmActionCard = useCallback(
    async (msgId: string, card: MessageActionCard, selectedNovelIds?: (string | number)[]) => {
      if (card.type === 'confirm_delete_novels') {
        const targetIds =
          selectedNovelIds && selectedNovelIds.length > 0
            ? selectedNovelIds.map(String)
            : ((card.novels || []) as TargetNovelItem[]).map((n) => String(n.id));
        if (targetIds.length === 0) {
          antdMessage.warning('请至少选择一部要删除的作品');
          return;
        }

        // 1. 设置卡片为提交中
        setState((s) => ({
          ...s,
          messages: s.messages.map((m) =>
            m.id === msgId && m.actionCard
              ? { ...m, actionCard: { ...m.actionCard, status: 'submitting' as const } }
              : m
          ),
        }));

        // 2. 0ms 乐观更新 store，书架无需刷新立即抹除
        const targetSet = new Set(targetIds);
        const deletedNovels = ((card.novels || []) as TargetNovelItem[]).filter((n) => targetSet.has(String(n.id)));
        const novelStore = useNovelStore.getState();
        if (novelStore.novels) {
          useNovelStore.setState({
            novels: novelStore.novels.filter((n) => !targetSet.has(String(n.id))),
          });
        }

        try {
          // 3. 经一次性确认凭据 + 统一写裁决执行；提案清单参与签名，不能追加外部 ID。
          const proposalIds = card.proposalIds?.length
            ? card.proposalIds
            : ((card.novels || []) as TargetNovelItem[]).map((n) => String(n.id));
          if (!card.proposalToken) {
            throw new Error('确认已失效，请重新生成删除卡片');
          }
          const deleteRes: any = await executeAgentTool(
            'confirm_delete_novels',
            { novel_ids: targetIds, proposal_ids: proposalIds },
            card.proposalToken,
          );
          if (deleteRes?.success === false) {
            throw new Error(deleteRes.error || deleteRes.message || '删除失败，请稍后重试');
          }

          // 4. 原地变更卡片状态为已确认
          const nowStr = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
          setState((s) => ({
            ...s,
            messages: s.messages.map((m) =>
              m.id === msgId && m.actionCard
                ? {
                    ...m,
                    actionCard: {
                      ...m.actionCard,
                      status: 'confirmed' as const,
                      executedAt: nowStr,
                    },
                  }
                : m
            ),
          }));

          antdMessage.success(`已彻底清理 ${targetIds.length} 部小说`);

          // 5. 广播删除成功事件供书架与列表兜底同步
          window.dispatchEvent(
            new CustomEvent('agent-novels-deleted', {
              detail: { deletedItems: deletedNovels },
            })
          );

          // 6. 后台静默刷新确保 SQLite 真实一致
          novelStore.loadNovels?.();
        } catch (err: any) {
          console.error('[GlobalAIAssistant] 彻底删除作品失败:', err);
          antdMessage.error(err?.response?.data?.detail || err?.message || '删除失败，请稍后重试');
          novelStore.loadNovels?.();
          setState((s) => ({
            ...s,
            messages: s.messages.map((m) =>
              m.id === msgId && m.actionCard
                ? { ...m, actionCard: { ...m.actionCard, status: 'pending' as const } }
                : m
            ),
          }));
        }
      } else if (card.type === 'confirm_action') {
        const nowStr = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
        setState((s) => ({
          ...s,
          messages: s.messages.map((m) =>
            m.id === msgId && m.actionCard
              ? {
                  ...m,
                  actionCard: {
                    ...m.actionCard,
                    status: 'confirmed' as const,
                    executedAt: nowStr,
                  },
                }
              : m
          ),
        }));
        window.dispatchEvent(
          new CustomEvent('agent-confirm-response', { detail: { confirmed: true } })
        );
      }
    },
    []
  );

  const handleCancelActionCard = useCallback(
    (msgId: string, card: MessageActionCard) => {
      const nowStr = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
      setState((s) => ({
        ...s,
        messages: s.messages.map((m) =>
          m.id === msgId && m.actionCard
            ? {
                ...m,
                actionCard: {
                  ...m.actionCard,
                  status: 'cancelled' as const,
                  executedAt: nowStr,
                },
              }
            : m
        ),
      }));

      if (card.type === 'confirm_delete_novels') {
        window.dispatchEvent(new CustomEvent('agent-novels-delete-cancelled'));
      } else if (card.type === 'confirm_action') {
        window.dispatchEvent(
          new CustomEvent('agent-confirm-response', { detail: { confirmed: false } })
        );
      }
    },
    []
  );
  const [showContextAnchorMenu, setShowContextAnchorMenu] = useState(false);
  // 跨会话情节记忆管理状态（Item 9）
  const [episodicMemories, setEpisodicMemories] = useState<any[]>([]);
  const [episodicSearch, setEpisodicSearch] = useState<string>('');
  const [memoryTab, setMemoryTab] = useState<'episodic' | 'group' | 'preference'>('episodic');
  // T-348：记忆胶囊是个弹层，得知道「锚在哪颗按钮下方」——所以留一个盒子拿它的 DOM
  const [memoryAnchorEl, setMemoryAnchorEl] = useState<HTMLElement | null>(null);

  // V16: 文件上传
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [showInlineText, setShowInlineText] = useState<Set<string>>(new Set());

  // 斜杠菜单 Portal 定位状态
  const [slashMenuPos, setSlashMenuPos] = useState<{ top: number; left: number; width: number } | null>(null);

  // 自定义指令管理弹窗状态
  const [cmdManageVisible, setCmdManageVisible] = useState(false);
  const [cmdEditVisible, setCmdEditVisible] = useState(false);
  const [editingCmd, setEditingCmd] = useState<CustomSlashCommand | null>(null);
  const [editForm, setEditForm] = useState({ label: '', desc: '', prompt: '' });

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const messagesContainerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const eventSourceRef = useRef<EventSource | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  // 回合代际：旧请求的迟到 done/error 不得清理新回合，也不得覆盖新会话状态。
  const turnEpochRef = useRef(0);
  // 已发出但尚未收尾的消息：停止不等于内核已经退出，删除会话必须等它真正结束。
  const pendingTurnMsgIdsRef = useRef<Set<string>>(new Set());
  const panelRef = useRef<HTMLDivElement>(null);
  const messageStartTimeRef = useRef<Map<string, number>>(new Map());
  const userHasScrolledUpRef = useRef(false);
  const scrollRafRef = useRef<number | null>(null);
  const pendingContentRef = useRef<Map<string, Partial<Pick<Message, 'content' | 'thinking' | 'timeline'>>>>(new Map());
  const contentRafRef = useRef<number | null>(null);
  const contentTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // 窗口宽度必须参与计算：原来 useMemo 的依赖里没有它，
  // 面板宽度会停在旧视口算出的值，而壳的 marginRight 是另一套时机 → 面板遮盖内容区
  const viewportWidth = useViewportWidth();
  /* 对话列表这一列此刻占多宽（0 = 收起 / 视口放不下）。
     这个量同时喂给面板宽度和 MainLayout 的让位，两处必须同源：
     以前把「列表在不在」当布尔传进公式，展开时目标宽度写死成主面板宽，
     于是总宽不变、260px 全从聊天列里切走（用户 2026-10-01 报的「向右挤压」，
     实测 1440 下展开前后总宽都是 520、聊天列 520→260；900 视口只剩 88px）。 */
  const chatListWidth = chatListWidthFor(sidebarCollapsed, viewportWidth);
  const effectivePanelWidth = useMemo(
    () => computeEffectivePanelWidth(panelWidth, chatListWidth, viewportWidth),
    [panelWidth, chatListWidth, viewportWidth]
  );
  /* 窄面板/窄视口强制收起对话列表：列表固定 260px，撑不进去了
     （头部竖排/主区消失，2026-10-01 用户实测）。
     只影响渲染，不写回 store——宽窗口下的展开偏好保留。
     阈值由 chatListFits 从「列表 + 聊天列下限 + 内容区保底」算出，不再硬编码 760。 */
  const sidebarCollapsedEff = chatListWidth === 0;
  // T-229：列表展开时，面板左缘那颗把手由 ChatListResizeHandle 独家提供（见 sidebar），
  // 壳自带的把手让开——同一位置只许有一个把手（两者都走 applyChatListDrag 数学）。
  const shellResizeEnabled = sidebarCollapsedEff;

  /* ---------- T-229：新建对话的占位态（只在前端内存里） ----------
     用户 2026-10 报「点新对话后列表里没有记录」：老逻辑只把当前会话归档，
     新开的空会话在首条消息前不落库 ⇒ 列表一条新行都没有。
     占位存在这里（组件 state），所以它天生不进 localStorage、不进线程表：
     刷新后未开始的占位自然消失，已开始的会话本来就在库里，一条不少。 */
  const [draftSession, setDraftSession] = useState<NewChatDraft | null>(null);
  const draftSessionRef = useRef<NewChatDraft | null>(null);
  draftSessionRef.current = draftSession;
  /** 占位行此刻在不在列表里（有消息 / 已有会话 id 之后就不画替身） */
  const draftPending = isDraftPending(draftSession, {
    hasMessages: state.messages.length > 0,
    currentSessionId: state.currentSessionId,
  });
  /** 列表已拖到最窄：手把那里会浮出"收起"，列表底部要留出内缩，不许压住最后一行 */
  const atChatListMinWidth = chatListWidth > 0 && chatListWidth <= CHAT_LIST_MIN_WIDTH;
  const { isResizingPanel, handleChatListReset, handlePanelResizeStart } =
    useAssistantPanelResize({
      panelWidth,
      setPanelWidth,
      setChatListAndPanelWidth,
    });

  /* ---------- 作者确认过的创作方法卡 → 助手 system ---------- */
  // /api/ai/chat 是透传接口，方法卡只能由前端带进去；块由后端拼好（与孵化 Copilot 同一份口径）。
  // 挂载先取一次，发送前再 ensure 一次：只靠挂载会在"打开就发"时抢跑，实测那样 system 里没有方法卡。
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await methodCardsApi.promptBlock();
        if (alive) setAssistantMethodBlock(r.block || '', Array.isArray(r.card_ids) ? r.card_ids : []);
      } catch (e) {
        // 拿不到就少一段上下文，不许因此打断对话；但要在控制台留痕，别让它像"作者没有确认过卡"
        console.warn('[GlobalAIAssistant] 方法卡注入块没取到，本轮对话不带方法上下文', e);
      }
    };
    setAssistantMethodBlockLoader(load);
    setAssistantMethodUsageReporter((ids) => {
      // 上报失败只留痕：这是计数，不是对话的一部分，不能因为它把用户的话卡住
      void methodCardsApi.markUsed(ids).catch((e) => {
        console.warn('[GlobalAIAssistant] 方法卡用量上报失败', e);
      });
    });
    void load();
    return () => { alive = false; };
  }, []);

  /* ---------- 左侧对话栏收起（同屏宽度由 store 控制） ---------- */

  const {
    showScrollBtn,
    setShowScrollBtn,
    activeTurnId,
    hoveredTurnId,
    setHoveredTurnId,
    sessionLoading,
    setSessionLoading,
    conversationTurns,
    jumpToTurn,
    handleMessagesScroll,
    scrollToBottom,
    sessionStats,
    latestAssistantUsage,
  } = useAssistantScrollAndStats({
    messages: state.messages,
    messagesContainerRef,
    messagesEndRef,
    userHasScrolledUpRef,
  });

  /* ---------- Phase 3: 消息搜索 (Ctrl+F) ---------- */
  const [showSearchBar, setShowSearchBar] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchMatchIdx, setSearchMatchIdx] = useState(0);
  const [searchScope, setSearchScope] = useState<'current' | 'all'>('current');
  const searchInputRef = useRef<HTMLInputElement>(null);

  // 搜索匹配的消息 ID 列表（本会话）
  const searchMatchIds = useMemo(() => {
    if (!searchQuery.trim() || searchScope !== 'current') return [];
    const q = searchQuery.toLowerCase();
    return state.messages
      .filter(m => m.content?.toLowerCase().includes(q))
      .map(m => m.id);
  }, [state.messages, searchQuery, searchScope]);

  // 后端 FTS5 全文索引跨会话搜索匹配结果
  const [backendSearchResults, setBackendSearchResults] = useState<Array<{ sessionId: string; sessionTitle: string; messageId: string; snippet: string; sender: string }>>([]);

  // 跨会话异步查询后端 SQLite FTS5 全文索引（对标 Qoder / 真实后台索引检索）
  useEffect(() => {
    if (searchScope !== 'all' || !searchQuery.trim()) {
      setBackendSearchResults([]);
      return;
    }
    const timer = setTimeout(async () => {
      try {
        const res = await memoryApi.search(searchQuery.trim(), 40);
        if (res && res.data && Array.isArray(res.data)) {
          const mapped = res.data.map((item: any) => ({
            sessionId: item.sessionId || 'session-history',
            sessionTitle: '后台记忆索引库',
            messageId: item.id || `mem-${item.timestamp}`,
            snippet: item.snippet || item.content?.slice(0, 100) || '',
            sender: item.role === 'user' ? '作者' : 'AI',
          }));
          setBackendSearchResults(mapped);
        }
      } catch (err) {
        console.warn('[GlobalAIAssistant] 后端记忆全文检索失败，降级为前端检索:', err);
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [searchQuery, searchScope]);

  // 跨会话搜索匹配结果（融合前端内存会话遍历 + 后端 SQLite FTS5 全文索引，对标 Qoder 范式）
  const crossSessionMatches = useMemo(() => {
    if (searchScope !== 'all' || !searchQuery.trim()) return [];
    const q = searchQuery.toLowerCase();
    const localResults: Array<{ sessionId: string; sessionTitle: string; messageId: string; snippet: string; sender: string }> = [];
    state.sessions.forEach((sess) => {
      sess.messages?.forEach((m) => {
        if (m.content && m.content.toLowerCase().includes(q)) {
          const idx = m.content.toLowerCase().indexOf(q);
          const start = Math.max(0, idx - 20);
          const end = Math.min(m.content.length, idx + q.length + 30);
          localResults.push({
            sessionId: sess.id,
            sessionTitle: sess.title || '未命名会话',
            messageId: m.id,
            snippet: (start > 0 ? '...' : '') + m.content.slice(start, end) + (end < m.content.length ? '...' : ''),
            sender: m.role === 'user' ? '作者' : 'AI',
          });
        }
      });
    });

    // 融合后端 FTS5 结果（基于 messageId 去重）
    const seenIds = new Set(localResults.map((r) => r.messageId));
    const combined = [...localResults];
    backendSearchResults.forEach((br) => {
      if (!seenIds.has(br.messageId)) {
        seenIds.add(br.messageId);
        combined.push(br);
      }
    });

    return combined.slice(0, 40);
  }, [state.sessions, searchScope, searchQuery, backendSearchResults]);

  // Ctrl+F 开搜索 / Esc 关搜索 → 已迁入注册表（assistant.find / assistant.esc，见上）

  // 搜索导航：Enter 下一个，Shift+Enter 上一个
  const handleSearchKeyDown = useCallback((e: React.KeyboardEvent) => {
    if (e.nativeEvent.isComposing || (e as any).isComposing || e.keyCode === 229) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      if (searchMatchIds.length === 0) return;
      const next = e.shiftKey
        ? (searchMatchIdx - 1 + searchMatchIds.length) % searchMatchIds.length
        : (searchMatchIdx + 1) % searchMatchIds.length;
      setSearchMatchIdx(next);
      // 滚动到匹配消息
      const el = document.getElementById(`msg-${searchMatchIds[next]}`);
      el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [searchMatchIds, searchMatchIdx]);

  /* ---------- Phase 6 / T-354: 消息排队（对齐 DSH 本体） ----------
     生成中 Enter = 排队；Ctrl + Enter = 插话（把这句话塞进仍在跑的这一轮，不打断）。
     顺序、并发重入、按会话隔离这些规则全在 useMessageQueue 里；
     这里只负责把「发出去」接到 sendMessage。
     会话键用草稿占位值，保证还没落库的新对话也有自己一份队列。 */
  const {
    items: messageQueue,
    paused: messageQueuePaused,
    enqueue: enqueueMessage,
    update: updateQueuedMessage,
    remove: removeFromQueue,
    takeForSendNow: takeQueuedMessage,
    promoteToFront: promoteQueuedMessage,
    markStopped: markQueueStopped,
    resume: resumeQueue,
  } = useMessageQueue({
    sessionKey: state.currentSessionId ?? '__draft__',
    isStreaming: state.isStreaming,
    // 走队列的发送必须绕过排队判断：不然后续 effect 一拍里 isStreaming 还没落地，
    // 这条会被再塞回队尾（顺序就乱了）。
    send: (content: string, options) => sendMessage(content, undefined, { bypassQueue: true, ...options }),
  });

  /* ---------- stateRef：镜像最新 state，供回调函数同步读取（消除 useState updater 延迟执行问题） ---------- */
  const stateRef = useRef(state);
  useEffect(() => { stateRef.current = state; }, [state]);

  // 分区强隔离：切换对话分区（通用 / 某正式作品 / 某孵化项目）时，主对话区自动同步切到该分区会话，
  // 杜绝上一分区的旧对话残留在当前分区甚至被继续追加混写。
  const sessionBelongsToPartition = useCallback(
    (sess: ChatSession): boolean => {
      if (!activeAIContext || aiContextDetached) {
        return !sess.scope || sess.scope === 'global';
      }
      const targetScope = activeAIContext.scope;
      const targetId = activeAIContext.targetId?.trim() || '';
      const targetTitle = activeAIContext.targetTitle?.trim() || '';
      const scopeMatch = sess.scope
        ? sess.scope === targetScope
        : targetScope === 'incubation'
          ? Boolean(sess.projectId)
          : Boolean(sess.novelId);
      if (!scopeMatch) return false;
      if (targetId) {
        const sidVal = targetScope === 'incubation' ? String(sess.projectId || '') : String(sess.novelId || '');
        if (sidVal) return sidVal === targetId;
      }
      if (targetTitle) {
        return sess.targetTitle === targetTitle || (sess.title || '').includes(targetTitle);
      }
      return true;
    },
    [activeAIContext, aiContextDetached],
  );

  useEffect(() => {
    const cur = stateRef.current;
    if (cur.isStreaming) return;
    const curSess = cur.currentSessionId
      ? cur.sessions.find((s) => s.id === cur.currentSessionId) ?? null
      : null;
    if (curSess && sessionBelongsToPartition(curSess)) {
      return;
    }
    const matched = cur.sessions.find((s) => sessionBelongsToPartition(s)) ?? null;
    if (matched) {
      draftSessionRef.current = null;
      setState((prev) => ({
        ...prev,
        currentSessionId: matched.id,
        messages: matched.messages,
      }));
    } else if (cur.currentSessionId !== null || cur.messages.length > 0) {
      draftSessionRef.current = null;
      setState((prev) => ({
        ...prev,
        currentSessionId: null,
        messages: [],
      }));
    }
  }, [activePartitionKey, sessionBelongsToPartition]);

  /* ---------- pathname Ref：消除 stale closure，确保 buildContextAwarePrompt 始终拿到最新路径 ---------- */
  const pathnameRef = useRef(location.pathname);
  useEffect(() => {
    pathnameRef.current = location.pathname;
  }, [location.pathname]);

  /* ---------- P0-B: 组件挂载时确保模型配置已加载（含 image 能力模型） ---------- */
  useEffect(() => {
    if (models.length === 0) {
      useSettingsStore.getState().fetchModels();
    }
  }, []);

  /* ---------- V30：切换会话 = 换一段历史对话，必须贴顶读起 ----------
     以前无论什么情况都往底部滚，打开旧会话时首条 AI 消息被顶出视野。
     只在会话 id 变化这一帧把滚动位置归零；会话内的新消息仍按下方粘底规则跟随。 */
  const shownSessionRef = useRef<string>('__init__');
  const historyTopGuardRef = useRef<number>(0);
  useEffect(() => {
    const sid = String(state.currentSessionId ?? '');
    if (shownSessionRef.current === sid) return;
    shownSessionRef.current = sid;
    historyTopGuardRef.current = Date.now();
    const el = messagesContainerRef.current;
    if (el) el.scrollTop = 0;
    userHasScrolledUpRef.current = false;
    setShowScrollBtn(false);
  }, [state.currentSessionId]);

  /* ---------- 自动滚动到底部（门控 + rAF 节流，避免每 token 抖动） ---------- */
  useEffect(() => {
    if (Date.now() - historyTopGuardRef.current < 800) return;
    if (userHasScrolledUpRef.current) return;
    if (scrollRafRef.current !== null) return;
    scrollRafRef.current = requestAnimationFrame(() => {
      const el = messagesContainerRef.current;
      if (el) {
        const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
        if (distFromBottom < 300) {
          el.scrollTop = el.scrollHeight;
        }
      } else {
        messagesEndRef.current?.scrollIntoView({ behavior: 'auto' });
      }
      scrollRafRef.current = null;
    });
    return () => {
      if (scrollRafRef.current !== null) {
        cancelAnimationFrame(scrollRafRef.current);
        scrollRafRef.current = null;
      }
    };
  }, [state.messages]);

  /* ---------- V16: 主动对话消息注入（带操作按钮） ---------- */
  const activeIntention = useGlobalAIStore((s) => s.activeIntention);
  const proactiveMessage = useGlobalAIStore((s) => s.proactiveMessage);
  const setProactiveMessage = useGlobalAIStore((s) => s.setProactiveMessage);
  const proactiveMessageData = useGlobalAIStore((s) => s.proactiveMessageData);
  const setProactiveMessageData = useGlobalAIStore((s) => s.setProactiveMessageData);

  useEffect(() => {
    // V16: 优先使用新的数据结构
    if (proactiveMessageData) {
      const proactiveMsg: Message = {
        id: `proactive-${Date.now()}`,
        role: 'assistant',
        content: proactiveMessageData.content,
        timestamp: new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }),
        isGroup: false,
        isProactive: true,
        actions: proactiveMessageData.actions,  // V16: 携带操作按钮
        title: proactiveMessageData.title,
      };
      setState((s) => ({ ...s, messages: [...s.messages, proactiveMsg] }));
      setProactiveMessageData(null); // 消费后清除
    } else if (proactiveMessage) {
      // 向后兼容：旧的纯文本消息
      const proactiveMsg: Message = {
        id: `proactive-${Date.now()}`,
        role: 'assistant',
        content: proactiveMessage,
        timestamp: new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }),
        isGroup: false,
        isProactive: true,
      };
      setState((s) => ({ ...s, messages: [...s.messages, proactiveMsg] }));
      setProactiveMessage(null); // 消费后清除
    }
  }, [proactiveMessage, proactiveMessageData, setProactiveMessage, setProactiveMessageData]);

  /* ---------- 草稿箱：输入框内容自动保存到 LocalStorage ---------- */
  useEffect(() => {
    const timer = setTimeout(() => {
      if (state.inputText.trim()) {
        localStorage.setItem(DRAFT_KEY, state.inputText);
      } else {
        localStorage.removeItem(DRAFT_KEY);
      }
    }, 500); // 防抖：500ms 后保存
    return () => clearTimeout(timer);
  }, [state.inputText]);

  /* ---------- 卸载时清理打字机定时器 ---------- */
  useEffect(() => {
    return () => {
      const ctrl = abortControllerRef.current as any;
      if (ctrl?.abort) ctrl.abort();
    };
  }, []);

  /* ---------- 面板打开时聚焦输入框 ---------- */
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    if (isOpen) {
      timer = setTimeout(() => inputRef.current?.focus(), 300);
    }
    return () => clearTimeout(timer);
  }, [isOpen]);

  /* ---------- Ctrl+K / Ctrl+F / Esc（P1-9：迁入快捷键注册表） ---------- */
  // 旧实现 = 两个 window keydown 监听各管一摊，与审批卡的 Esc 并行同跑
  // （审批 deny 的同时把抽屉关掉——双触发）。现在统一走 useKeyboardShortcuts
  // 的单例派发：审批（approval scope）在注册表里排在助手前面，激活时先消费；
  // 「没开/让位」用返回 false 表达，派发器会继续往下试。
  useRegisterShortcutHandler('assistant.toggle', () => {
    toggleOpen();
  });
  useRegisterShortcutHandler('assistant.find', () => {
    if (!isOpen) return false;
    setShowSearchBar(true);
    setTimeout(() => searchInputRef.current?.focus(), 50);
  });
  useRegisterShortcutHandler('assistant.esc', () => {
    // 搜索栏开着 → 只关搜索（斜杠菜单/风格菜单同理有自己的 Esc，这里不越权）
    if (showSearchBar) {
      setShowSearchBar(false);
      setSearchQuery('');
      setSearchMatchIdx(0);
      return true;
    }
    if (!isOpen) return false;
    // 斜杠菜单开着时 Esc 只该关它（它有自己的 Esc 处理），不能连锁带走整个面板
    if (stateRef.current.showSlashMenu) return false;
    setOpen(false);
    setState((s) => ({ ...s, showSlashMenu: false }));
    return true;
  });

  /* ---------- 快捷弹窗菜单 Portal 定位 + 点击外部关闭（/, #, @） ---------- */
  useEffect(() => {
    const isAnyMenuOpen = state.showSlashMenu || state.showContextPicker || state.showMentionMenu;
    if (!isAnyMenuOpen) {
      setSlashMenuPos(null);
      return;
    }
    const updatePos = () => {
      const el = inputRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      setSlashMenuPos({
        top: rect.top - 8,
        left: rect.left,
        width: rect.width,
      });
    };
    updatePos();
    window.addEventListener('scroll', updatePos, true);
    window.addEventListener('resize', updatePos);

    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      /* T-375：输入区换成共享件 ComposerBar 后，面板里已经没有 .ai-input 这个节点了。
         继续按老类名判「点在输入框里」，等于把输入框内的每一次 mousedown 都当成「点外面」——
         光标刚点进去，/ # @ 三个弹层就被关掉。这里改认真正在用的那个 textarea 节点
         （ComposerBar 通过 onInputElement 把它交到 inputRef）。 */
      const inputEl = inputRef.current;
      const inComposerInput = !!inputEl && (target === inputEl || inputEl.contains(target));
      if (!target.closest('.ai-slash-menu-portal') && !inComposerInput) {
        setState(s => ({
          ...s,
          showSlashMenu: false,
          showContextPicker: false,
          showMentionMenu: false,
        }));
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => {
      window.removeEventListener('scroll', updatePos, true);
      window.removeEventListener('resize', updatePos);
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, [state.showSlashMenu, state.showContextPicker, state.showMentionMenu]);

  /* ---------- 监听设置变更 ---------- */
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      if (detail.enabled !== undefined) {
        if (!detail.enabled) {
          setOpen(false);
        }
      }
      if (detail.show) {
        setOpen(true);
      }
      if (detail.clearMessages) {
        setState((s) => ({ ...s, messages: [] }));
        clearHistory();
      }
    };
    window.addEventListener('ai-assistant-settings-change', handler);
    return () => window.removeEventListener('ai-assistant-settings-change', handler);
  }, []);

  /* ---------- 外部页面预填并唤起助手（插件页「让 Agent 创建插件」等） ---------- */
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent<{ text?: string }>).detail || {};
      const text = String(detail.text || '');
      if (!text) return;
      setState((s) => ({ ...s, inputText: text }));
      setOpen(true);
    };
    window.addEventListener('ai-assistant-prefill', handler);
    return () => window.removeEventListener('ai-assistant-prefill', handler);
  }, [setOpen]);

  /* ---------- 划词菜单（仅在编辑器页面激活） ---------- */
  useEffect(() => {
    if (!location.pathname.startsWith('/chapters/')) return;

    const handleMouseUp = () => {
      const selection = window.getSelection();
      const text = selection?.toString().trim();
      if (text && text.length > 0 && text.length < 2000) {
        const range = selection?.getRangeAt(0);
        if (range) {
          const rect = range.getBoundingClientRect();
          if (panelRef.current && !panelRef.current.contains(range.startContainer as Node)) {
            // 避让左侧侧边栏与右侧 AI 面板
            let leftBound = 16;
            const leftSidebar = document.querySelector('aside.ds-side-bar') || document.querySelector('.workbench-sidebar') || document.querySelector('.app-sidebar');
            if (leftSidebar) {
              const sideRect = leftSidebar.getBoundingClientRect();
              if (sideRect.width > 0 && sideRect.right > 0) {
                leftBound = Math.max(leftBound, sideRect.right + 12);
              }
            }

            let rightBound = window.innerWidth - 16;
            if (panelRef.current) {
              const panelEl = panelRef.current;
              const isPanelOpen = panelEl.classList.contains('ai-panel-open') || isOpen;
              if (isPanelOpen) {
                const panelRect = panelEl.getBoundingClientRect();
                if (panelRect.width > 0 && panelRect.left > 100) {
                  rightBound = Math.min(rightBound, panelRect.left - 12);
                }
              }
            }

            // 浮层预估半宽（约 650px / 2 = 325px）
            const popupHalfWidth = 325;
            let targetX = rect.left + rect.width / 2;
            if (rightBound - leftBound < popupHalfWidth * 2) {
              targetX = (leftBound + rightBound) / 2;
            } else {
              targetX = Math.max(leftBound + popupHalfWidth, Math.min(rightBound - popupHalfWidth, targetX));
            }

            const flipY = rect.top < 65;
            const targetY = flipY ? rect.bottom + 10 : rect.top - 10;

            setState((s) => ({
              ...s,
              selectionPopup: {
                visible: true,
                x: targetX,
                y: targetY,
                text,
                flipY,
              },
            }));
          }
        }
      } else {
        setState((s) => ({ ...s, selectionPopup: null }));
      }
    };

    const handleMouseDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      if (!target.closest('.selection-popup')) {
        setState((s) => ({ ...s, selectionPopup: null }));
      }
    };

    document.addEventListener('mouseup', handleMouseUp);
    document.addEventListener('mousedown', handleMouseDown);
    return () => {
      document.removeEventListener('mouseup', handleMouseUp);
      document.removeEventListener('mousedown', handleMouseDown);
    };
  }, [location.pathname]);

  /* ---------- 写作统计：不再往 localStorage 里写「开面板即计数」的假数据 ----------
     旧实现每次打开面板给当天 sessions +1，words 从不累加（恒 0），
     而 /stats 又把 sessions 当「会话数」、把有 sessions 的天当「连续写作天数」。
     现在 /stats 直接从会话消息内容现算（见 case 'stats'），这里不再写入任何统计。 */

  /* ---------- 构建上下文感知 Prompt ---------- */
  const { currentNovel, currentChapter, novels } = useNovelStore();

  /* ---------- Local-First 书籍专属落盘：currentNovel 用 ref 跟踪，保证回调稳定 ---------- */
  const currentNovelIdRef = useRef<string | null>(null);
  useEffect(() => {
    currentNovelIdRef.current = currentNovel?.id != null ? String(currentNovel.id) : null;
  }, [currentNovel]);

  /** 会话落盘：仅正式作品会话归档到 .novel_assistant/novels/{novel_id}/chats/，孵化/通用会话写全局目录防串书 */
  const flushSessionToDisk = useCallback((session: ChatSession) => {
    if (!session.messages || session.messages.length === 0) return;
    const diskNovelId =
      session.scope === 'editor'
        ? (session.novelId || currentNovelIdRef.current)
        : null;
    chatApi.flushSession({
      session_id: session.id,
      novel_id: diskNovelId,
      title: session.title,
      // P1-4：落盘用会话自己的模型（没有记录才回落全局）
      model: session.model || useSettingsStore.getState().currentModelId || '',
      messages: session.messages.map(m => ({ role: m.role, content: m.content, timestamp: m.timestamp })),
    }).catch((e: any) => console.warn('[AIAssistant] 会话落盘失败（非致命）:', e?.message));
  }, []);

  /* ---------- 批4 P1-3 会话单一真源：服务端 chat_sessions 为真源，
     localStorage 只是缓存。整份会话节流同步（含 timeline/toolCalls/
     thinking/userQuestions 结构化字段）；流式快照 1 秒落一次缓存+
     真源，beforeunload/pagehide 同步落盘，刷新恢复正文与步骤。 ---------- */
  const canonicalSyncAtRef = useRef<Map<string, number>>(new Map());
  const canonicalTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const canonicalPendingRef = useRef<ChatSession | null>(null);
  const snapshotPersistAtRef = useRef(0);
  const scheduleCanonicalSync = useCallback((session: ChatSession) => {
    if (!session?.id || !session.messages?.length) return;
    canonicalPendingRef.current = session;
    const now = Date.now();
    const last = canonicalSyncAtRef.current.get(session.id) || 0;
    const flush = () => {
      const pending = canonicalPendingRef.current;
      if (!pending) return;
      canonicalPendingRef.current = null;
      canonicalSyncAtRef.current.set(pending.id, Date.now());
      void chatThreads.syncCanonical(pending, pending.messages);
    };
    if (now - last >= 1500) {
      flush();
    } else if (canonicalTimerRef.current === null) {
      canonicalTimerRef.current = setTimeout(() => {
        canonicalTimerRef.current = null;
        flush();
      }, 1500 - (now - last));
    }
  }, []);

  /** 当前会话快照（合并未 flush 的流式 patch）→ 本地缓存 + 真源 */
  const persistStreamingSnapshot = useCallback((force = false) => {
    const now = Date.now();
    if (!force && now - snapshotPersistAtRef.current < 1000) return;
    snapshotPersistAtRef.current = now;
    const cur = stateRef.current;
    const sid = cur.currentSessionId;
    if (!sid || cur.messages.length === 0) return;
    const pending = pendingContentRef.current;
    const messages = cur.messages.map((m) => {
      const patch = pending.get(m.id);
      return patch ? { ...m, ...patch } : m;
    });
    const existing = cur.sessions.find((s) => s.id === sid);
    const session: ChatSession = existing
      ? { ...existing, messages, updatedAt: new Date().toISOString() }
      : {
          id: sid, title: generateSimpleTitle(messages), messages,
          createdAt: messages[0]?.timestamp || new Date().toISOString(),
          updatedAt: new Date().toISOString(),
        };
    const sessions = existing
      ? cur.sessions.map((s) => (s.id === sid ? session : s))
      : [session, ...cur.sessions];
    saveSessions(sessions);
    if (force) {
      // 关窗/刷新：sendBeacon 保证真源同步发得出去（普通 fetch 会被取消）
      try {
        const body = JSON.stringify({ session, messages });
        if (!navigator.sendBeacon?.(
          '/api/chat/canonical/sync',
          new Blob([body], { type: 'application/json' }))) {
          void chatThreads.syncCanonical(session, messages);
        }
      } catch {
        void chatThreads.syncCanonical(session, messages);
      }
    } else {
      scheduleCanonicalSync(session);
    }
  }, [scheduleCanonicalSync]);

  useEffect(() => {
    const onUnload = () => persistStreamingSnapshot(true);
    window.addEventListener('beforeunload', onUnload);
    window.addEventListener('pagehide', onUnload);
    return () => {
      window.removeEventListener('beforeunload', onUnload);
      window.removeEventListener('pagehide', onUnload);
    };
  }, [persistStreamingSnapshot]);

  /* 启动对账：真源会话与本地缓存合并（真源 updatedAt 更新或本地缺失
     时以真源为准；本地更新的先同步上去，不覆盖未同步的流式快照）。 */
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const canonical = normalizeInterruptedSessions(
          await chatThreads.listCanonical(50) as ChatSession[]).sessions;
        if (cancelled || !Array.isArray(canonical) || canonical.length === 0) return;
        setState((s) => {
          if (s.isStreaming) return s;
          const byId = new Map(s.sessions.map((sess) => [sess.id, sess]));
          let changed = false;
          for (const remote of canonical as ChatSession[]) {
            if (!remote?.id || !Array.isArray(remote.messages)) continue;
            const local = byId.get(remote.id);
            if (!local) {
              byId.set(remote.id, remote);
              changed = true;
            } else if (String(remote.updatedAt || '') > String(local.updatedAt || '')
              && remote.messages.length >= local.messages.length) {
              byId.set(remote.id, { ...local, ...remote });
              changed = true;
            }
          }
          if (!changed) return s;
          const sessions = Array.from(byId.values())
            .sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
          saveSessions(sessions);
          const current = s.currentSessionId
            ? sessions.find((sess) => sess.id === s.currentSessionId)
            : null;
          return {
            ...s, sessions,
            ...(current ? { messages: current.messages } : {}),
          };
        });
      } catch (e) {
        console.warn('[AIAssistant] 真源对账失败（继续用本地缓存）:', e);
      }
    })();
    return () => { cancelled = true; };
    // 只在挂载时对账一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ---------- 转化继承：孵化会话改挂作品分区（单写者） ---------- */
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent<SessionsReassignDetail>).detail;
      if (!detail?.projectId || !detail?.novelId) return;
      detail.handled = true;
      setState((s) => {
        const { sessions, moved } = reassignIncubationSessions(
          s.sessions, detail.projectId, detail.novelId, detail.title);
        if (moved.length === 0) return s;
        saveSessions(sessions);
        // 归档真移动：先 flush 到作品目录，再删 global 旧份（顺序不可反）
        for (const sess of moved) {
          flushSessionToDisk(sess);
          void chatApi.deleteArchivedSession(sess.id, null).catch(() => {});
        }
        return { ...s, sessions };
      });
    };
    window.addEventListener('global-ai:sessions-reassign', handler);
    return () => window.removeEventListener('global-ai:sessions-reassign', handler);
  }, [flushSessionToDisk]);

  // 不用 useCallback：它依赖 location / 榜单 / 浏览器 tab / 孵化项目等十几个状态，
  // 旧依赖数组只有 currentNovel/currentChapter/novels，会把上一页的上下文带进新页面。
  const buildContextAwarePrompt = (userMessage: string) => {
    // Context Scope Gate：URL/普通 Web 极简通道（与后端 _is_minimal_context_request 一致）
    // 网址/官网/链接/地址、B站/普通 Web 且无创意白名单时，不注入任何创作/榜单/页面环境
    if (isMinimalContextRequest(userMessage)) {
      return userMessage;
    }
    // 使用 ref 而非闭包变量，消除 stale closure 导致的页面感知错误
    const currentPath = pathnameRef.current;
    const pageTitle = getPageTitle(currentPath);

    // 识别当前页面标题
    let contextInfo = shareCurrentTab
      ? `【工作区环境参考（供背景感知，若用户指令与此无关请直接回答用户需求）】用户当前处于「${activeTabShareLabel || pageTitle}」界面。`
      : '';

    // 识别 @ 专家角色定向（Item 7: 多专家协同定向指令注入）
    const expertDirectives: Record<string, string> = {
      '总控Agent': '【专家角色：全局总控 Agent】负责统筹任务拆解、多步骤工具调度、验收标准制定与综合交付。',
      '主笔': '【专家角色：金牌小说主笔】专注于网文正文续写、动作场景描摹、感官细节刻画与戏剧冲突张力。',
      '审读质检': '【专家角色：小说质量守卫】专注于内容质检、核查错别字、毒点雷点、逻辑语病与前后设定冲突。',
      '世界观架构师': '【专家角色：世界观架构师】专注于力量成长体系、势力阵营地理、宗门规则与天地法则严密设计。',
      '角色塑造师': '【专家角色：角色塑造师】专注于人物鲜明性格塑造、反差萌、对白口吻差异化与角色弧光推进。',
      '黄金三章推演': '【专家角色：黄金三章推演师】专注于网文开篇前三章爽点、核心悬念钩子与读者留存率推演。',
    };
    for (const [expName, directive] of Object.entries(expertDirectives)) {
      if (userMessage.includes(`@${expName}`)) {
        contextInfo = contextInfo ? `${directive}\n\n${contextInfo}` : directive;
        break;
      }
    }

    // ===== 确定性上下文注入：按页面类型注入结构化硬数据（仅在用户开启当前标签页分享时注入） =====
    if (shareCurrentTab) {

    // 1. 书架主页：精炼环境提示，真实查询走 list_novels 工具，杜绝全量书名污染提问
    if (currentPath === '/' || currentPath.startsWith('/bookshelf')) {
      contextInfo += `\n- 用户当前处于书架主页，书架目前共有 ${novels.length} 部小说。如果用户需要查询、统计或操作书架作品，可通过小说工具精准获取。`;
    }

    // 2. 章节编辑器 / 作品详情：只注入作品与章节的轻量元数据，**正文一律不进模型输入**。
    //    正文只在用户显式引用（@当前章节 / 选中文本）时进入上下文；否则编辑器里的文字
    //    （包括误写入的模型自述、拒绝文案）会反过来影响下一次回答。
    //    孵化项目（/incubate）、百书熔炉（/fusion）等非正式作品页面严禁带入其他已打开小说的上下文（防跨书污染）
    const inFormalNovelPage = currentPath.startsWith('/chapters/') || currentPath.startsWith('/books/');
    if (!aiContextDetached && inFormalNovelPage && (currentChapter || currentNovel)) {
      const rawText = currentChapter?.content ? currentChapter.content.replace(/<[^>]+>/g, '') : '';
      const metaLines = [
        '## 当前创作上下文（真实数据，仅元数据）',
        `- 小说标题：《${currentNovel?.title || '未命名'}》`,
        `- 小说类型：${Array.isArray(currentNovel?.genre) ? currentNovel.genre.join('/') : (currentNovel as any)?.type || '未分类'}`,
      ];
      if (currentChapter) {
        metaLines.push(`- 当前章节：《${currentChapter.title || '未命名'}》`);
        if (rawText) metaLines.push(`- 章节字数：${rawText.length}`);
      } else if (currentNovel) {
        metaLines.push(`- 作品简介：${currentNovel.synopsis?.substring(0, 300) || '暂无简介'}`);
        metaLines.push(`- 总字数：${currentNovel.wordCount || 0}`);
        metaLines.push(`- 章节数：${currentNovel.chapterCount || 0}`);
      }

      contextInfo += `

${metaLines.join('\n')}
      `;
    }

    // 3. 排行榜 / AI 扫榜页面：注入真实榜单数据（而非禁止 AI 分析）
    if (currentPath.startsWith('/ranking') || currentPath.startsWith('/market')) {
      const rankingState = useRankingStore.getState();
      const { rankedBooks, selectedPlatform, selectedChannel, selectedSubCategory } = rankingState;

      if (rankedBooks.length > 0) {
        // 判断用户是否在询问具体的榜单作品或市场趋势
        const lowerMsg = userMessage.toLowerCase();
        const isAskingRankingDetails = /榜单|排行|扫榜|作品|前十|top|热门|题材|风向|趋势|同类|分析|书单|数据|这些书/.test(lowerMsg);

        // 分类分布统计
        const categoryMap: Record<string, number> = {};
        rankedBooks.slice(0, 30).forEach(b => {
          categoryMap[b.category] = (categoryMap[b.category] || 0) + 1;
        });
        const categoryDist = Object.entries(categoryMap)
          .sort((a, b) => b[1] - a[1])
          .map(([cat, count]) => `${cat}(${count}本)`)
          .join('、');

        // 状态分布
        const serialCount = rankedBooks.slice(0, 30).filter(b => b.status === '连载中').length;
        const completedCount = rankedBooks.slice(0, 30).filter(b => b.status === '已完结').length;

        contextInfo += `
\n## 当前外部市场榜单参考数据（注意：这是外部市场榜单调研数据，非用户本人的创作设定或正文）
- 平台：${selectedPlatform}
- 频道：${selectedChannel}
- 分类：${selectedSubCategory}
- 已加载：${rankedBooks.length} 本
- TOP30 连载/完结：${serialCount}/${completedCount}
- TOP30 分类分布：${categoryDist}`;

        if (isAskingRankingDetails) {
          // 只在用户明确分析榜单时，注入前 15 本榜单作品精炼数据，避免一次性填塞巨大 JSON 导致上下文污染
          const topBooks = rankedBooks.slice(0, 15).map((b, i) => ({
            rank: i + 1,
            name: b.name,
            author: b.author,
            category: b.category,
            status: b.status,
            readCount: b.readCount,
            wordCount: b.wordCount,
            description: b.description?.substring(0, 50) || '',
          }));

          contextInfo += `
\n### TOP15 热门作品精简列表
\`\`\`json
${JSON.stringify(topBooks, null, 2)}
\`\`\`
> 请基于以上外部市场真实榜单数据进行分析，严禁编造数据，也不要把榜单作品误认为用户的作品。`;
        } else {
          contextInfo += `\n> 提示：用户当前停留在榜单页，但未明确要求分析具体榜单书籍，优先解答用户的实际提问。`;
        }
      } else {
        contextInfo += `\n\n## 当前榜单状态：${selectedPlatform} - ${selectedSubCategory}，数据尚未加载。`;
      }
    }

    // 4. 内置浏览器：注入当前标签页标题、会话 ID、URL
    if (currentPath.startsWith('/browser')) {
      const activeTab = useEditorTabsStore.getState().tabs.find(t => t.path === currentPath || currentPath.startsWith(t.path));
      const browserTitle = activeTab?.title || '新标签页';
      contextInfo += `\n\n## 当前内置浏览器页面（真实数据）\n- 页面标题：${browserTitle}\n- 标签页ID：${activeTab?.id || ''}\n- 路径：${currentPath}\n> 用户当前正处于内置浏览器查阅资料。如果用户要求提炼设定、总结长文、考据事实或构思剧情，请以资深网文责编与资料考据专家的视角提供结构化深度支持。`;
    }

    // 5. 小说孵化：注入孵化项目信息
    if (currentPath.startsWith('/incubate')) {
      const m = /^\/incubate\/([^/]+)/.exec(currentPath);
      const projectId = m ? decodeURIComponent(m[1]) : '';
      const incProject = projectId ? useIncubationStore.getState().getProject(projectId) : null;
      if (incProject) {
        const projTitle = projectDisplayName(incProject);
        contextInfo += `\n\n## 当前小说孵化项目（真实数据）\n- 项目名称：${projTitle}\n- 阶段：${incProject.current_stage || '立项'}\n- 核心创意：${incProject.blueprint?.one_liner || '暂无'}\n> 用户当前正在孵化作品。请围绕爆款核心梗、金手指设计、前三章冲突与人设框架提供专业网文孵化指导。`;
      } else {
        contextInfo += `\n\n## 当前小说孵化中心\n> 用户正处于小说孵化流程中。请围绕核心梗构思、题材选择、黄金前三章搭建与防毒点预警提供支持。`;
      }
    }

    // 6. 学习引擎
    if (currentPath.startsWith('/learning') || currentPath.startsWith('/ai/learning')) {
      contextInfo += `\n\n## 当前学习引擎（真实环境）\n> 用户正在使用学习引擎对优秀作品进行拆解与方法论提炼。请围绕黄金三章节奏、情绪心电图、功能性配角塑造及方法卡提炼提供深度解析。`;
    }

    // 7. 梗库系统
    if (currentPath.startsWith('/meme3') || currentPath.startsWith('/trope-library')) {
      contextInfo += `\n\n## 当前梗库系统（真实环境）\n> 用户正在浏览或创作网文设定与经典梗。请围绕梗的创新变异、反套路拆解、跨题材移植与核心看点进行专业分析。`;
    }

    // 8. 灵感暂存箱
    if (currentPath.startsWith('/inspirations')) {
      contextInfo += `\n\n## 当前灵感暂存箱（真实环境）\n> 用户正在整理创作灵感碎片。请围绕灵感串联、二次深度发散、冲突注入与商业可行性评估为作者提供支持。`;
    }

    // 9. 漫剧工坊
    if (currentPath.startsWith('/creative/drama')) {
      contextInfo += `\n\n## 当前漫剧工坊（真实环境）\n> 用户正在进行短剧/漫剧改编创作。请以短剧编剧与分镜导演视角，注重视觉抓手、3秒爆点、口语化台词与每集卡点悬念。`;
    }

    // 10. 创作中心专业可视化工具（图谱/时间线/阵营/冲突/百科）
    if (currentPath.includes('/tools/')) {
      const toolMatch = /\/chapters\/[^/]+\/tools\/([^/?#]+)/.exec(currentPath);
      const toolKey = toolMatch ? toolMatch[1] : '';
      const toolMap: Record<string, string> = {
        graph: '3D/2D 人物关系图谱（拓扑演化）',
        timeline: '时空演化时间线（纪年与大事记）',
        factions: '势力与阵营分布（势力对抗与地图）',
        conflicts: '剧情冲突网络（主角目标与阻力）',
        encyclopedia: '世界观百科设定集（法则/势力/道具/地理）',
        storyline: '故事主线脉络（分卷情节弧线）',
      };
      const toolDesc = toolMap[toolKey] || toolKey || '可视化全景工作台';
      contextInfo += `\n\n## 当前创作全景工具：【${toolDesc}】\n- 关联作品：《${currentNovel?.title || '未命名'}》\n> 用户正在审视作品的宏观全景架构。请围绕人物关系冲突、阵营博弈、时间线因果闭环与世界观法则自洽性提供深度推演与漏洞审查。`;
    }
    } // end if (shareCurrentTab)

    // 用户通过 @ 额外分享的多个打开标签页上下文
    if (extraSharedTabs.length > 0) {
      const novelList = useNovelStore.getState().novels;
      const incProjects = useIncubationStore.getState().projects;
      const rState = useRankingStore.getState();
      const tabBlocks = extraSharedTabs.map((tab) => {
        if (tab.kind === 'novel') {
          const matched = novelList.find((n) => String(n.id) === String(tab.id));
          if (matched) {
            return `- [作品标签页] 《${matched.title}》 | 类型：${Array.isArray(matched.genre) ? matched.genre.join('/') : matched.genre || '未分类'} | 字数：${matched.wordCount || 0} | 章节：${matched.chapterCount || 0}${matched.synopsis ? `\n  简介：${matched.synopsis.slice(0, 220)}` : ''}`;
          }
          return `- [作品标签页] ${tab.title} (${tab.path})`;
        }
        if (tab.kind === 'project') {
          const proj = incProjects.find((p) => String(p.project_id) === String(tab.id));
          if (proj) {
            return `- [孵化项目标签页] 《${projectDisplayName(proj)}》 | 阶段：${proj.current_stage || '立项'} | 题材：${proj.blueprint?.genre || '未定'}${proj.blueprint?.one_liner ? `\n  核心卖点：${proj.blueprint.one_liner.slice(0, 220)}` : ''}`;
          }
          return `- [孵化项目标签页] ${tab.title} (${tab.path})`;
        }
        if (tab.path.startsWith('/ranking') && rState.rankedBooks.length > 0) {
          const topList = rState.rankedBooks
            .slice(0, 8)
            .map((b, i) => `${i + 1}.《${b.name}》(${b.category || '综合'})`)
            .join('、');
          return `- [榜单标签页] ${tab.title}（${rState.selectedPlatform || ''} · ${rState.selectedSubCategory || rState.selectedChannel || ''}）\n  头部作品：${topList}`;
        }
        return `- [${getTabKindLabel(tab)}] ${tab.title} (${tab.path})`;
      });
      contextInfo += `\n\n## 用户额外分享的标签页（共 ${extraSharedTabs.length} 个）\n${tabBlocks.join('\n')}`;
    }

    // T-458：计划模式 → 真的把意图写进这次请求（不是只换个按钮颜色）
    if (planModeRef.current) {
      contextInfo +=
        '\n\n## 本轮工作方式：先出计划再动手\n先给出 3-6 步可执行计划（每步一句、说明产出），再按计划动手；不要跳过计划直接改文件或发命令。';
    }

    // 拼接最终发送给 AI 的 Prompt（环境信息仅供背景感知，非提问牢笼，杜绝模型误判为超纲）
    return contextInfo.trim() ? `${contextInfo.trim()}\n\n【用户指令】\n${userMessage}` : userMessage;
  };

  /* ---------- T-217：全局入口的对话也进统一线程表 ---------- */
  const globalChatTarget = useMemo(() => ({ scope: 'global' as const }), []);
  const { persist: persistGlobalTurn, threadId: globalThreadId } = useChatThread(globalChatTarget, {
    onRestore: (restored, thread) => {
      if (!Array.isArray(restored) || restored.length === 0) return;
      setState((s) => {
        // 线程镜像只在本地为空时兜底；真源对账走 canonical/sessions（批4）
        if (s.sessions.length > 0) return s;
        const sid = thread ? 'thread_' + thread.id : 'thread_' + Date.now();
        const messages: Message[] = restored
          .filter((m) => m && (m.role === 'user' || m.role === 'assistant'))
          .map((m) => ({
            id: String(m.id),
            role: m.role === 'user' ? ('user' as const) : ('assistant' as const),
            content: m.content,
            timestamp: m.createdAt || new Date().toISOString(),
            status: 'done' as const,
          }));
        if (messages.length === 0) return s;
        const now = new Date().toISOString();
        return {
          ...s,
          messages,
          sessions: [{
            id: sid,
            title: thread?.title || '历史对话',
            messages,
            createdAt: restored[0]?.createdAt || now,
            updatedAt: now,
          }],
          currentSessionId: sid,
        };
      });
    },
  });

  /* ---------- 保存当前会话到 localStorage（纯函数，在 setState 内调用） ---------- */
  const saveSessionInState = useCallback((s: AIAssistantState, messages: Message[], sessionIdOverride?: string): Partial<AIAssistantState> => {
    if (messages.length === 0) return { messages };

    // T-229：有占位就用占位的 id —— 列表里那一条原地转正，不会变成两条。
    // 本轮请求已预先确定 id 时必须复用，否则首条请求与本地会话会是两个键。
    const sessionId = sessionIdOverride || newChatSessionId(draftSessionRef.current, s.currentSessionId, () => uuidv4());
    const now = new Date().toISOString();
    const existingIdx = s.sessions.findIndex(sess => sess.id === sessionId);
    // T-349：已存在的会话整条继承（summaryTitle / summaryUpdatedAt / summaryMessageCount /
    // titleManual 全在记录上）—— 从零重建会把这些字段连同手动标题一起抹掉。
    const existing = existingIdx >= 0 ? s.sessions[existingIdx] : null;
    const title = (existing?.title || '').trim() || generateSimpleTitle(messages);

    // P1-4：新会话把当前选中的模型与场景域记进会话记录（老会话保留自己已有的模型与归属）。
    const globalModel = useSettingsStore.getState().getCurrentChatModel?.();
    const aiCtxState = useAIContextStore.getState();
    const boundCtx = !aiCtxState.detached ? aiCtxState.activeContext : null;
    // 百书熔炼从融合工作台触发，页面未注册孵化上下文时 boundCtx 为空，
    // 会话会被误记为通用对话；按熔炼提示词标记纠正归属（老会话也一并纠正）。
    const isFusionSmelt = messages.some((m) => typeof m.content === 'string' && m.content.includes('百书熔炉主控智能体'));
    // 已改挂正式作品的会话不许被熔炼标记打回孵化分区（转化继承守卫）
    const alreadyConverted = existing?.scope === 'editor' && Boolean(existing?.novelId);
    const resolvedScope = isFusionSmelt && !alreadyConverted
      ? 'incubation'
      : (existing?.scope ?? (boundCtx?.scope || 'global'));
    const resolvedProjectId = existing?.projectId ?? (boundCtx?.scope === 'incubation' ? boundCtx.targetId : undefined);
    const resolvedNovelId = existing?.novelId ?? (boundCtx?.scope === 'editor' ? boundCtx.targetId : undefined);
    const resolvedTargetTitle = existing?.targetTitle ?? boundCtx?.targetTitle;

    const sessionToSave: ChatSession = {
      ...(existing ?? {
        id: sessionId, title, messages, createdAt: now, updatedAt: now,
        model: globalModel?.id, modelProvider: globalModel?.provider,
      }),
      id: sessionId,
      title,
      messages,
      createdAt: existing?.createdAt ?? now,
      updatedAt: now,
      scope: resolvedScope,
      ...(resolvedProjectId ? { projectId: resolvedProjectId } : {}),
      ...(resolvedNovelId ? { novelId: resolvedNovelId } : {}),
      ...(resolvedTargetTitle ? { targetTitle: resolvedTargetTitle } : {}),
    };

    let updatedSessions: ChatSession[];
    if (existingIdx >= 0) {
      updatedSessions = s.sessions.map(sess => sess.id === sessionId ? sessionToSave : sess);
    } else {
      updatedSessions = [sessionToSave, ...s.sessions];
    }

    saveSessions(updatedSessions);
    localStorage.setItem(CURRENT_SESSION_KEY, sessionId);
    // 批4 P1-3：整份会话同步进服务端真源（结构化字段随 meta 落库）
    scheduleCanonicalSync(sessionToSave);
    // 磁盘归档只是人类可读备份，不是真源
    flushSessionToDisk(sessionToSave);

    // T-217：同一条消息也进统一对话线程表（msg_key 幂等，重复渲染不会写两遍）
    // T-452：一轮的**两个**收尾都算收尾 —— 'done' 与 'error' 都要落库。
    // 只认 'done' 时失败轮次整条消失：刷新后用户看到的是「问过、助手从没答过」，
    // 库里连一行都没有，等于把一次真实发生过的对话抹掉（L3 实测）。
    // 失败原因不需要新字段：finalizeAsError 已把 classifyAIError 的 detail 写成正文，
    // 刷新后读回来的就是一条带原因的气泡，而不是空白。
    const modelLabel = (() => {
      const cm = useSettingsStore.getState().getCurrentChatModel?.();
      if (!cm) return undefined;
      const parts = [cm.provider, cm.model].filter(Boolean);
      return parts.length > 0 ? parts.join('/') : undefined;
    })();
    // 仅全局通用会话镜像写入 global 统一线程表，避免把孵化/正式作品对话混入通用线程
    if (resolvedScope === 'global') {
      for (const m of messages) {
        if (!m || !m.id) continue;
        if (m.status !== 'done' && m.status !== 'error') continue;
        // 失败轮次只归档真正生成过的正文；失败原因留在本地会话的独立字段里。
        const persistedContent = m.status === 'error' ? (m.partialContent || '') : m.content;
        if (!persistedContent.trim()) continue;
        const asUser = m.role === 'user';
        const meta: Record<string, unknown> = { status: m.status };
        if (typeof m.durationMs === 'number') meta.durationMs = m.durationMs;
        if (m.errorKind) meta.errorKind = m.errorKind;
        if (m.status === 'error' && m.failureReason) meta.failureReason = m.failureReason;
        void persistGlobalTurn({
          role: asUser ? 'user' : 'assistant',
          content: persistedContent,
          key: m.id,
          ...(asUser || !modelLabel ? {} : { model: modelLabel }),
          ...(asUser ? {} : { meta }),
        });
      }
    }

    return { messages, sessions: updatedSessions, currentSessionId: sessionId };
  }, [flushSessionToDisk, persistGlobalTurn, scheduleCanonicalSync]);

  /* ---------- T-349：会话摘要标题（自动生成 + 手动重命名/重新生成） ---------- */
  /**
   * 生成一条会话的摘要标题。
   *  force=false：自动刷新（手动重命名过的会话不动 —— 判定在 withSummaryTitle 里）；
   *  force=true ：用户点「重新生成标题」并二次确认后覆盖手动标题，并回到自动模式。
   * 失败只返回 false：界面不弹窗、不改标题，列表继续显示首条消息截断。
   */
  const generateSessionSummaryTitle = useCallback(async (sessionId: string, force = false): Promise<boolean> => {
    const snapshot = stateRef.current;
    const session = snapshot.sessions.find((s) => s.id === sessionId);
    const messages = session?.messages?.length
      ? session.messages
      : (sessionId === snapshot.currentSessionId ? snapshot.messages : []);
    const material = messages
      .filter((m) => (m.role === 'user' || m.role === 'assistant') && m.status !== 'error' && (m.content || '').trim() !== '')
      .map((m) => ({ role: m.role as string, content: m.content }));
    if (material.length === 0) return false;

    const result = await generateChatSummaryTitle(material);
    if (!result.success) return false;

    const at = new Date().toISOString();
    const messageCount = countableMessages(messages);
    setState((s) => {
      let changed = false;
      const sessions = s.sessions.map((sess) => {
        if (sess.id !== sessionId) return sess;
        const next = withSummaryTitle(sess, result.title, at, messageCount, force);
        if (!next) return sess;
        changed = true;
        return next;
      });
      if (!changed) return s;
      saveSessions(sessions);
      return { ...s, sessions };
    });
    return true;
  }, []);

  /** 用户手动重命名：写入 title 并打 titleManual —— 此后自动标题不再覆盖它 */
  const renameSession = useCallback((sessionId: string, title: string) => {
    const clean = (title || '').trim().slice(0, SUMMARY_TITLE_MAX_CHARS * 2);
    if (!clean) return;
    setState((s) => {
      const sessions = s.sessions.map((sess) => (sess.id === sessionId ? withManualTitle(sess, clean) : sess));
      saveSessions(sessions);
      return { ...s, sessions };
    });
  }, []);

  /**
   * T-403：置顶 / 取消置顶。只写 pinnedAt 一个字段（缺字段=未置顶），
   * 取消置顶时删除该键而不是写空串 —— localStorage 里"没有这个字段"就是老数据的口径。
   */
  const pinSession = useCallback((sessionId: string, pinned: boolean) => {
    const at = new Date().toISOString();
    setState((s) => {
      const sessions = s.sessions.map((sess) => {
        if (sess.id !== sessionId) return sess;
        const next = { ...sess };
        if (pinned) next.pinnedAt = at;
        else delete next.pinnedAt;
        return next;
      });
      saveSessions(sessions);
      return { ...s, sessions };
    });
  }, []);

  /** T-403：归档 / 恢复。归档只是打标记（会话内容一条不少），恢复即去掉标记 */
  const archiveSession = useCallback((sessionId: string, archived: boolean) => {
    const at = new Date().toISOString();
    setState((s) => {
      const sessions = s.sessions.map((sess) => {
        if (sess.id !== sessionId) return sess;
        const next = { ...sess };
        if (archived) next.archivedAt = at;
        else delete next.archivedAt;
        return next;
      });
      saveSessions(sessions);
      return { ...s, sessions };
    });
  }, []);

  /** 「重新生成标题」：手动标题被人为覆盖前必须二次确认（悄悄改名等于替用户作主） */
  const regenerateSessionTitle = useCallback((sessionId: string) => {
    const session = stateRef.current.sessions.find((s) => s.id === sessionId);
    if (!session) return;
    const run = () => { void generateSessionSummaryTitle(sessionId, true); };
    if (!session.titleManual) {
      run();
      return;
    }
    Modal.confirm({
      title: '重新生成标题？',
      content: '这条对话的标题是你手动改过的，重新生成会覆盖它。',
      okText: '重新生成',
      cancelText: '算了',
      onOk: run,
    });
  }, [generateSessionSummaryTitle]);

  /* 自动触发：第一轮回答成功后生成一次，之后每新增 4 条刷新一次（判定在 sessionTitle.ts） */
  const activeSession = useMemo(
    () => state.sessions.find((s) => s.id === state.currentSessionId) ?? null,
    [state.sessions, state.currentSessionId],
  );
  const handleSummaryTitleGenerated = useCallback((patch: {
    sessionId: string; title: string; messageCount: number; at: string;
  }) => {
    setState((s) => {
      let changed = false;
      const sessions = s.sessions.map((sess) => {
        if (sess.id !== patch.sessionId) return sess;
        const next = withSummaryTitle(sess, patch.title, patch.at, patch.messageCount);
        if (!next) return sess;
        changed = true;
        return next;
      });
      if (!changed) return s;
      saveSessions(sessions);
      return { ...s, sessions };
    });
  }, []);
  useAutoSummaryTitle({
    sessionId: state.currentSessionId,
    messages: state.messages,
    session: activeSession,
    streaming: state.isStreaming,
    onGenerated: handleSummaryTitleGenerated,
  });

  /* ---------- 智能意图识别：自动路由到对应能力模型 ---------- */
  const detectIntentAndRoute = useCallback((content: string): 'chat' | 'image' | 'video' => {
    const text = content.trim().toLowerCase();

    // 搜索/查询关键词 —— 优先匹配（包含"搜"的请求走对话，由后端 tool_decision 决定是否联网）
    const searchKeywords = [
      '搜', '搜索', '搜一下', '搜一搜', '查找', '查询', '检索', '找一下', '找一找',
      'b站', 'bilibili', 'youtube', '谷歌', '百度', '知乎', '小红书',
      '搜一下', '帮我搜', '帮我找', '帮我查',
    ];
    if (searchKeywords.some(kw => text.includes(kw))) return 'chat';

    // 生图关键词 —— 需要明确的"生成图片"意图，不能仅匹配"画"字
    const imageKeywords = [
      '生成图', '生图', '作图', '绘图', 'draw', 'generate image', 'create image',
      '画张', '画个', '画一张', '生成一张', '生成一幅', '出图', '出张图',
      '帮我画', '请画', '给我画', '我想要图', '需要图片',
      'ai绘画', 'stable diffusion', 'midjourney', 'dalle', 'flux', 'sdxl',
    ];
    // 生视频关键词
    const videoKeywords = [
      '生成视频', '生视频', '做视频', '制作视频', 'create video', 'generate video',
      '视频生成', 'text to video', 'txt2vid', '视频制作',
      '帮我生成视频', '请生成视频', '我想要视频',
      'wan', 'cogvideo', 'sora', 'luma', 'runway', 'pika',
    ];
    // 优先匹配视频（更具体）
    if (videoKeywords.some(kw => text.includes(kw))) return 'video';
    // 再匹配生图
    if (imageKeywords.some(kw => text.includes(kw))) return 'image';
    // 默认对话
    return 'chat';
  }, []);

  /* ---------- SSE 流式发送消息 ---------- */
  const sendMessage = useCallback(async (content: string, forcedMode?: 'image' | 'video', opts?: {
    bypassQueue?: boolean;
    /** T-357 就地编辑：以这段历史为基底发送（用它替掉当前会话消息，用于改完旧消息后重发） */
    baseMessages?: Message[];
    /** T-357 就地编辑：沿用被编辑那条消息的 id，改完后仍是同一个气泡（DOM 节点不换） */
    userMessageId?: string;
    /** 百书熔炉：仅随本轮请求发送的长文本，不写入聊天历史/localStorage。 */
    ephemeralContext?: string;
    /** 历史气泡中显示的轻量说明，避免把 ephemeralContext 持久化。 */
    displayContent?: string;
    fusionSessionId?: string;
    fusionMeta?: Record<string, unknown>;
  }) => {
    if (!content.trim()) return;
    // 模型守卫：在进入任何 UI 状态/队列逻辑前先检查，防止无意义 loading
    if (!ensureModelReady('AI 对话助手')) return;
    /* T-393：这一轮随时可能撞上写权限门 ⇒ 让审批宿主从「发消息」这一刻起按 500ms 起退避盯着，
       而不是等它 4 秒一轮的轮询（首卡要 < 1s） */
    nudgeApprovalPull();
    // T-354：生成中 Enter ⇒ 排队；Ctrl/Cmd + Enter 与「立即发送」走 bypassQueue（插话，不排队）
    if (state.isStreaming && !opts?.bypassQueue) {
      enqueueMessage(content, {
        ephemeralContext: opts?.ephemeralContext,
        displayContent: opts?.displayContent,
      });
      // 入队后清空输入框（否则排队的那句一直留在框里，用户以为没发出去）
      setState((s) => ({ ...s, inputText: '' }));
      return;
    }
    // 这一轮真的要开始了：解除「已停止」的暂停，队列在本轮回复结束后继续 FIFO 往下发
    resumeQueue();
    /* T-354 插话的时序：abort 之后，上一轮的收尾（catch → finalize）还要晚一拍才跑，
       它会把 isStreaming 掀回 false —— 新一轮刚开就被标成"没在生成"，队列随之多发一条。
       收尾处因此改成"还有别的消息在流式就不掀"（见 finalizeMessage / finalizeAsError）。 */

    // 快捷命令拦截：/plan 与头部菜单、斜杠菜单「plan」同一条路径 ——
    // 都进任务规划面板（isPlanMode 单一状态）。带目标时直接按目标生成计划。
    // （此前 /plan 独走 DSH 内核 plan-mode，同名两套语义，已收敛。）
    if (/^\/plan(\s|$)/.test(content.trim())) {
      const goal = content.trim().replace(/^\/plan\s*/, '').trim();
      setIsPlanMode(true);
      setState((s) => ({ ...s, inputText: '' }));
      if (goal) {
        void handleRegeneratePlan(goal);
      }
      return;
    }

    // 快捷命令拦截：/terminal, /cmd, ! 命令直接实时投影至底部工作台控制台
    const trimmedInput = content.trim();
    if (
      trimmedInput.startsWith('/terminal') ||
      trimmedInput.startsWith('/cmd') ||
      (trimmedInput.startsWith('!') && !trimmedInput.startsWith('!['))
    ) {
      let cmd = '';
      if (trimmedInput.startsWith('/terminal')) {
        cmd = trimmedInput.replace(/^\/terminal\s*/, '').trim();
      } else if (trimmedInput.startsWith('/cmd')) {
        cmd = trimmedInput.replace(/^\/cmd\s*/, '').trim();
      } else {
        cmd = trimmedInput.slice(1).trim();
      }

      if (!cmd) cmd = 'dir';

      // 唤起并投影到底部工作台控制台
      const consoleStore = useWorkbenchConsoleStore.getState();
      consoleStore.setIsOpen(true);
      consoleStore.setActiveTab('terminal');
      void consoleStore.executeCommand(cmd);

      // 在聊天流中仅保留精简卡片通知，绝不倾倒原始长文本刷屏
      const userMsg: Message = {
        id: uuidv4(),
        role: 'user',
        content: trimmedInput,
        timestamp: new Date().toISOString(),
        status: 'done',
      };
      const assistantMsg: Message = {
        id: uuidv4(),
        role: 'assistant',
        content: `已将命令 \`${cmd}\` 实时投影至底部工作台控制台执行。\n\n> 💡 您可通过底部状态栏 **>_ 控制台**（快捷键 \`Ctrl + \`\`）实时查看 ANSI 终端输出流或中断执行。`,
        timestamp: new Date().toISOString(),
        status: 'done',
      };
      setState((s) => ({
        ...s,
        messages: [...s.messages, userMsg, assistantMsg],
      }));
      return;
    }

    // ===== 智能意图识别：自动检测并切换模式（forcedMode 优先，用于输入区显式按钮） =====
    const detectedMode = detectIntentAndRoute(content.trim());
    const effectiveMode = forcedMode || detectedMode; // 显式按钮强制走对应模式
    if (effectiveMode !== aiMode) {
      setAiMode(effectiveMode);
    }

    // 处理引用：将引用内容附加到消息前面
    let finalContent = content.trim();
    if (opts?.ephemeralContext?.trim()) {
      finalContent = `${opts.ephemeralContext.trim()}\n\n${finalContent}`;
    }
    let replyToId: string | undefined;
    let replyToSnippet: string | undefined;
    let replyToAuthor: string | undefined;
    if (state.replyDraft) {
      finalContent = `【引用 ${state.replyDraft.author} 的消息：「${state.replyDraft.snippet}」】\n\n${finalContent}`;
      replyToId = state.replyDraft.msgId;
      replyToSnippet = state.replyDraft.snippet;
      replyToAuthor = state.replyDraft.author;
    }

    // V10 附加上下文锚定内容
    if (state.contextAnchors.length > 0) {
      const anchorText = state.contextAnchors
        .map(a => `【上下文引用 - ${a.label}】\n${a.content}`)
        .join('\n\n');
      finalContent = `${anchorText}\n\n${finalContent}`;
    }

    // 必须在任何 await / setState 之前确定：首条消息不能拿旧闭包的 null 作为 session_id。
    const chatSessionId = newChatSessionId(
      draftSessionRef.current,
      stateRef.current.currentSessionId,
      () => uuidv4(),
    );

    // 手动添加的文本附件（回形针 / 拖拽 / 选文件）：与正文共存，一起进请求体。
    // ≤3万字（合计 ≤5万字）直接内联；超长文件自动无损托管到后端附件库，向 AI 注入目录骨架 + 按需翻阅工具，不再硬截断丢弃。
    if (state.attachments.length > 0) {
      let remaining = ATTACHMENT_TOTAL_MAX_CHARS;
      const attachBlocks: string[] = [];
      for (const a of state.attachments) {
        if (a.isImage) continue; // 图片走独立 content block，不把 base64 当文本
        const raw = String(a.content || '');
        if (shouldOffloadAttachment(raw.length, remaining)) {
          const stored = await storeSessionAttachment(chatSessionId, a.name, raw);
          if (stored?.stub) {
            attachBlocks.push(stored.stub);
            continue;
          }
        }
        const cap = Math.max(0, Math.min(ATTACHMENT_MAX_CHARS, remaining));
        if (cap <= 0) break;
        const body = raw.length > cap
          ? `${raw.slice(0, cap)}\n…（附件过长，已截断；原长 ${raw.length} 字）`
          : raw;
        remaining -= Math.min(raw.length, cap);
        attachBlocks.push(`【文本附件 - ${a.name} (${a.size})】\n${body}`);
      }
      if (attachBlocks.length > 0) finalContent = `${attachBlocks.join('\n\n')}\n\n${finalContent}`;
    }
    const imageAttachments = state.attachments.filter((a) => a.isImage && /^data:image\//.test(a.content));

    // 图片/视频模式不需要上下文感知，直接使用原始内容
    const isMultimodalMode = effectiveMode === 'image' || effectiveMode === 'video';

    const userMsg: Message = {
      id: opts?.userMessageId ?? uuidv4(),
      role: 'user',
      // 历史只保留可读占位与图片名；data URL 仅随本次请求发送，避免 localStorage 膨胀。
      content: (opts?.displayContent || finalContent) + (imageAttachments.length > 0
        ? `\n\n${imageAttachments.map((a) => `[图片：${a.name}]`).join('\n')}`
        : ''),
      timestamp: new Date().toISOString(),
      status: 'done',
      replyToId,
      replyToSnippet,
      replyToAuthor,
    };

    const assistantMsg: Message = {
      id: uuidv4(),
      role: 'assistant',
      content: '',
      timestamp: new Date().toISOString(),
      status: 'streaming',
      // T-430：引擎还没起来（首字前那十多秒是冷启动），界面据此说「正在启动 AI 引擎…」
      engineReady: false,
    };
    messageStartTimeRef.current.set(assistantMsg.id, Date.now());

    const newMessages = [...(opts?.baseMessages ?? state.messages), userMsg];
    const turnEpoch = ++turnEpochRef.current;
    const abortController = new AbortController();
    abortControllerRef.current = abortController;

    // 本地模型冷启动提示：仅在当前模型确实未常驻显存时给出轻量瞬时提示（不写入永久聊天记录）
    const settingsState = useSettingsStore.getState();
    const currentModel = settingsState.getCurrentModel();
    const isLocalModel = currentModel?.provider === 'ollama' || (currentModel as any)?.provider === 'local';
    if (isLocalModel && currentModel) {
      const runningModels = settingsState.runningModels ?? [];
      const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, '');
      const fullTarget = norm(currentModel.model ?? '');
      const baseTarget = norm((currentModel.model ?? '').split(':')[0] ?? '');
      const isRunning = runningModels.some((name: string) => {
        const normName = norm(name);
        const normNameBase = norm(name.split(':')[0] ?? '');
        return (
          (fullTarget && normName === fullTarget) ||
          (baseTarget && (normName === baseTarget || normNameBase === baseTarget))
        );
      });
      if (!isRunning) {
        antdMessage.info({
          key: 'local-model-wake-hint',
          content: '正在载入本地模型到显卡，首次约需 1 分钟，之后将秒级响应…',
          duration: 5,
        });
      }
    }

    newMessages.push(assistantMsg);
    setState((s) => ({
      ...s,
      ...saveSessionInState(s, newMessages, chatSessionId),
      inputText: '',
      showSlashMenu: false,
      replyDraft: null, // 清除引用状态
      attachments: [], // V10 清空附件
      contextAnchors: [], // V10 清空上下文锚定
      isStreaming: true,
    }));

    // 构建上下文感知的消息（仅对话模式需要，生图/生视频不需要）。
    // 必须用 finalContent（引用+锚定+附件拼好的完整内容）而不是原始 content：
    // 之前 UI 气泡里看得见附件、发给模型的请求体里却没有——模型根本收不到这些材料
    // （2026-10-02 浏览器抓包实测：气泡含附件、wire body 不含）。
    // 认知 L4：前端注入项也要进「本轮上下文」清单（页面环境/锚点/附件/经验块/选中片段）。
    const frontendContextItems: ChatContextManifestItem[] = [];
    if (shareCurrentTab) {
      frontendContextItems.push({ id: 'page_env', label: '页面环境（元数据）', kind: 'auto' });
    }
    if (state.contextAnchors.length > 0) {
      frontendContextItems.push({
        id: 'anchors',
        label: `引用锚点 ${state.contextAnchors.length} 项`,
        kind: 'explicit',
      });
    }
    if (state.attachments.length > 0) {
      const attachChars = state.attachments.reduce((n, a) => n + String(a.content || '').length, 0);
      frontendContextItems.push({
        id: 'attachments',
        label: `文本附件 ${state.attachments.length} 个`,
        kind: 'explicit',
        chars: attachChars,
      });
    }
    // 方法卡（前端注入进 system 的块）：必须在清单里可见，不再隐形
    const methodBlock = assistantMethodBlockText();
    if (methodBlock) {
      frontendContextItems.push({
        id: 'method_cards',
        label: `方法卡（${assistantMethodCardCount()} 张）`,
        kind: 'auto',
        chars: methodBlock.length,
        preview: methodBlock.slice(0, 160),
      });
    }
    const contextAwareContent = isMultimodalMode ? content.trim() : (() => {
      const base = buildContextAwarePrompt(finalContent);
      if (activeAIContext && !aiContextDetached && activeAIContext.buildExtraContext) {
        try {
          const extra = activeAIContext.buildExtraContext();
          const extraBlock = typeof extra?.extraPromptBlock === 'string' ? extra.extraPromptBlock.trim() : '';
          const extraItems = (extra as { extraItems?: ChatContextManifestItem[] })?.extraItems;
          if (Array.isArray(extraItems)) frontendContextItems.push(...extraItems);
          if (extraBlock) {
            return `${extraBlock}\n\n${base}`;
          }
        } catch (e) {
          console.warn('[GlobalAIAssistant] 构建场景扩展上下文失败:', e);
        }
      }
      return base;
    })();
    if (abortController.signal.aborted || turnEpochRef.current !== turnEpoch) return;
    setLastFrontendContextItems(frontendContextItems);
    setLastContextManifest(null);
    setContextManifestOwner({ sessionId: chatSessionId, messageId: assistantMsg.id });

    // 剥离历史消息中可能残留的旧上下文前缀，防止 AI 混淆不同页面的感知信息
    const stripContextPrefix = (text: string): string => {
      return text.replace(/^【(?:系统感知环境|工作区环境参考|当前工作区感知)[^]*?(?:【用户指令】|根据上述上下文，请回答用户的指令：)\s*/s, '');
    };

    // 构建对话历史（过滤空消息，避免发送占位符给 API）
    // V27.2：还要剔掉 status==='error' 的轮次。失败文本原来会作为 assistant
    // 轮次一起发给模型——于是模型在后续每一次请求里都"看见自己说过
    // Failed to fetch"，并可能顺着这个口吻继续答。
    const conversationHistory = newMessages
      .filter((m) => m.role !== 'system' && m.content.trim() !== '' && m.status !== 'error')
      .slice(-20);

    // 构建发送给 API 的完整消息数组（System Prompt + 上下文感知历史）
    await ensureAssistantMethodBlock();
    if (abortController.signal.aborted || turnEpochRef.current !== turnEpoch) return;
    reportAssistantMethodUsage();  // 发出去了才算"用上过一次"
    const historyForApi: Array<{
      role: string;
      content: string | Array<Record<string, unknown>>;
    }> = [
      { role: 'system', content: buildAssistantSystemPrompt() },
      ...conversationHistory.map((m, index, arr) => {
        // 最后一条用户消息使用上下文感知的版本
        if (m.role === 'user' && index === arr.length - 1) {
          if (imageAttachments.length > 0 && effectiveMode === 'chat') {
            return {
              role: m.role,
              content: [
                { type: 'text', text: contextAwareContent },
                ...imageAttachments.slice(0, 4).map((a) => ({
                  type: 'image_url', image_url: { url: a.content },
                })),
              ],
            };
          }
          return { role: m.role, content: contextAwareContent };
        }
        // 历史消息剥离旧上下文前缀，并自动折叠早于最近 2 轮的超长历史文本，防止续聊请求体膨胀
        return { role: m.role, content: slimHistoryEntry(stripContextPrefix(m.content), index, arr.length) };
      }),
    ];

    // 控制器在回合开始时已创建，确保等待方法卡期间也能停止。
    pendingTurnMsgIdsRef.current.add(assistantMsg.id);

    // 使用真正的 SSE 流式 API
    let accumulatedContent = '';
    let accumulatedThinking = '';
    let streamToolDecision: ToolDecisionInfo | null = null;
    let streamSources: ChatSource[] = [];
    // C-12：本轮引用回查结论（后端 done.citations）。拿不到就是 null ⇒ 不显示那一行
    let streamCitations: CitationReport | null = null;
    // C-13：后端 done 的本轮证据（unverified_claims / tool_calls）。null = 后端没给 ⇒ 回落本地判定
    let streamUnverifiedClaims: boolean | null = null;
    let streamToolCalls: number | null = null;
    let streamUsage: ChatUsage | null = null;
    // Answer Integrity V1：本轮门禁决策（FAIL 时 finalize 不得提交原文）
    let streamQualityGate: QualityGateInfo | null = null;
    let streamUserQuestions: ChatUserQuestion[] | null = null;
    /** 本轮提问的 callId：用于判断这张卡是否已在流式中被作者答过 */
    let streamQuestionCallId = '';
    let streamTtftMs: number | null = null;
    let streamProtocolGuard: ProtocolGuardInfo | null = null;
    // T-395：本轮实测用时（秒），只来自 done 事件；停止/失败保持 null ⇒ 不显示用时
    let streamTurnElapsed: number | null = null;
    // T-117 修正：catch 的收尾分支要用这个标志，必须声明在 try 之外
    let streamHasToolActivity = false;

    try {
      // V19: 传递 novel_id 以启用 CreativeAgentLoop 创作语境自动注入
      const chatModel = resolveChatModel();
      const inFormalNovelScope =
        !aiContextDetached &&
        (location.pathname.startsWith('/chapters/') || location.pathname.startsWith('/books/'));
      const chatOptions = {
        ...(inFormalNovelScope && currentNovel?.id ? { novelId: Number(currentNovel.id) } : {}),
        // 记忆归属：孵化上下文带 project id，后端按 project:<id> 隔离；
        // 熔炼轮 fusionSessionId 优先（后端判定），此处照带不冲突
        ...((() => {
          const ctx = useAIContextStore.getState();
          return !ctx.detached && ctx.activeContext?.scope === 'incubation' && ctx.activeContext.targetId
            ? { incubationProjectId: ctx.activeContext.targetId }
            : {};
        })()),
        // P1 会话收编：带上当前会话键，后端把本轮对话写入 SQLite（旁路）
        sessionId: chatSessionId,
        signal: abortController.signal,
        ...(chatModel ? { modelId: chatModel.id } : {}),
        webSearch: webSearchPayload(webSearchMode),
        leaderMode,
        authorRules: authorRulesPayload(authorRulesMode),
        // 认知 L4：记忆召回 / 工作台契约走两态开关（默认开；在「本轮上下文」里可关）
        memoryRecall: useSettingsStore.getState().aiMemoryRecallEnabled !== false,
        workbenchContract: useSettingsStore.getState().aiWorkbenchContractEnabled !== false,
        // 熔炼后续轮（方向答复/挑候选/补充回答兜底）也要带 fusionSessionId，
        // 否则后端状态机/通读门禁/质检全失效（此前只有首轮短指令带）。
        ...((() => {
          if (opts?.fusionSessionId) {
            lastFusionRef.current = {
              chatSessionId, fusionSessionId: opts.fusionSessionId,
              fusionMeta: opts.fusionMeta,
            };
            return { fusionSessionId: opts.fusionSessionId, fusionMeta: opts.fusionMeta };
          }
          const last = lastFusionRef.current;
          return last && last.chatSessionId === chatSessionId
            ? { fusionSessionId: last.fusionSessionId, fusionMeta: last.fusionMeta }
            : {};
        })()),
      };

      // ===== 多模态路由：根据检测到的模式分发到不同端点 =====
      if (effectiveMode === 'image' || effectiveMode === 'video') {
        const settingsState = useSettingsStore.getState();
        const cap = effectiveMode === 'image' ? 'image' : 'video';
        const candidates = settingsState.models.filter(m => m.capabilities?.includes(cap));
        // P0: 没有对应能力的模型时，直接报错而不是静默回退到 chat
        if (candidates.length === 0) {
          const capLabel = cap === 'image' ? '图片生成' : '视频生成';
          const durCap = messageStartTimeRef.current.get(assistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(assistantMsg.id) as number) : undefined;
          if (durCap !== undefined) messageStartTimeRef.current.delete(assistantMsg.id);
          setState((s) => {
            const updated = s.messages.map((m) => m.id === assistantMsg.id ? { ...m, content: `⚠️ 未找到支持${capLabel}的模型。请在设置中配置一个具有 "${cap}" 能力的模型。`, status: 'done' as const, ...(durCap !== undefined ? { durationMs: durCap } : {}) } : m);
            const sess = saveSessionInState(s, updated);
            return { ...s, ...sess, messages: updated, isStreaming: false };
          });
          return;
        }

        const targetModel = candidates[0];
        if (!targetModel) {
          const durNoModel2 = messageStartTimeRef.current.get(assistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(assistantMsg.id) as number) : undefined;
          if (durNoModel2 !== undefined) messageStartTimeRef.current.delete(assistantMsg.id);
          setState((s) => {
            const updated = s.messages.map((m) => m.id === assistantMsg.id ? { ...m, content: '⚠️ 未找到可用的生成模型', status: 'done' as const, ...(durNoModel2 !== undefined ? { durationMs: durNoModel2 } : {}) } : m);
            const sess = saveSessionInState(s, updated);
            return { ...s, ...sess, messages: updated, isStreaming: false };
          });
          return;
        }

        if (effectiveMode === 'image') {
          // ===== P0: 图片生成改为 SSE 流式 =====
          const firstKey = (targetModel.apiKeys || []).find(k => k.enabled !== false);
          const imgParams = (targetModel as any).imageParams || {};

          // 立即设置 imageState 为 processing
          setState((s) => ({
            ...s,
            messages: s.messages.map((m) =>
              m.id === assistantMsg.id ? {
                ...m,
                imageState: { status: 'image-processing', message: '正在生成图片…' },
              } : m
            ),
          }));

          let imageResult: { imageBase64?: string; imageUrl?: string; format?: string } | null = null;

          aiApi.generateImageStream(
            {
              prompt: content.trim(),
              provider: targetModel.provider,
              modelId: targetModel.model,
              baseUrl: targetModel.baseUrl || '',
              ...(targetModel.apiKey ? { apiKey: targetModel.apiKey } : {}),
              ...(firstKey?.keyId ? { keyId: firstKey.keyId } : {}),
              width: imgParams.width || 1024,
              height: imgParams.height || 1024,
              steps: imgParams.steps,
              guidanceScale: imgParams.guidanceScale,
              seed: imgParams.seed,
              negativePrompt: imgParams.negativePrompt,
              signal: abortController.signal,
            },
            {
              onStart: () => {
                // image_start 已处理，保持 processing 状态
              },
              onProgress: (message: string) => {
                setState((s) => ({
                  ...s,
                  messages: s.messages.map((m) =>
                    m.id === assistantMsg.id ? {
                      ...m,
                      imageState: { ...m.imageState, status: 'image-processing', message },
                    } : m
                  ),
                }));
              },
              onResult: (result) => {
                imageResult = result;
              },
              onEnd: () => {
                // 构建图片内容
                let imageMarkdown = '';
                if (imageResult?.imageBase64) {
                  imageMarkdown = `![生成图片](data:image/png;base64,${imageResult.imageBase64})`;
                } else if (imageResult?.imageUrl) {
                  imageMarkdown = `![生成图片](${imageResult.imageUrl})`;
                } else {
                  imageMarkdown = '⚠️ 生图未返回结果';
                }
                const durImg = messageStartTimeRef.current.get(assistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(assistantMsg.id) as number) : undefined;
                if (durImg !== undefined) messageStartTimeRef.current.delete(assistantMsg.id);
                setState((s) => {
                  const updated = s.messages.map((m) =>
                    m.id === assistantMsg.id ? {
                      ...m,
                      content: imageMarkdown,
                      status: 'done' as const,
                      ...(durImg !== undefined ? { durationMs: durImg } : {}),
                      imageState: {
                        status: 'completed' as const,
                        message: '图片生成完成',
                        imageBase64: imageResult?.imageBase64,
                        imageUrl: imageResult?.imageUrl,
                        format: imageResult?.format,
                      },
                    } : m
                  );
                  const sess = saveSessionInState(s, updated);
                  return { ...s, ...sess, messages: updated, isStreaming: false };
                });
              },
              onError: (error: string) => {
                const durErr = messageStartTimeRef.current.get(assistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(assistantMsg.id) as number) : undefined;
                if (durErr !== undefined) messageStartTimeRef.current.delete(assistantMsg.id);
                setState((s) => {
                  const updated = s.messages.map((m) =>
                    m.id === assistantMsg.id ? {
                      ...m,
                      status: 'done' as const,
                      ...(durErr !== undefined ? { durationMs: durErr } : {}),
                      imageState: {
                        status: 'error' as const, message: error },
                    } : m
                  );
                  const sess = saveSessionInState(s, updated);
                  return { ...s, ...sess, messages: updated, isStreaming: false };
                });
              },
              onCancelled: () => {
                const durCancel = messageStartTimeRef.current.get(assistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(assistantMsg.id) as number) : undefined;
                if (durCancel !== undefined) messageStartTimeRef.current.delete(assistantMsg.id);
                setState((s) => {
                  const updated = s.messages.map((m) =>
                    m.id === assistantMsg.id ? {
                      ...m,
                      status: 'done' as const,
                      ...(durCancel !== undefined ? { durationMs: durCancel } : {}),
                      imageState: {
                        status: 'cancelled' as const, message: '生图已取消' },
                    } : m
                  );
                  const sess = saveSessionInState(s, updated);
                  return { ...s, ...sess, messages: updated, isStreaming: false };
                });
              },
            },
          );
          return;
        }

        // T-117 修正：这个标志要在 try 之外声明 —— 它在 catch 的收尾分支里也要用，
        // 声明在 try 内会让 catch 拿不到（tsc TS2304，且运行到 abort 分支会 ReferenceError）。
        // 视频生成暂时保持原有 axios 路径
        try {
          const firstKey = (targetModel.apiKeys || []).find(k => k.enabled !== false);
          const baseParams = {
            prompt: content.trim(),
            provider: targetModel.provider,
            modelId: targetModel.model,
            baseUrl: targetModel.baseUrl || '',
            ...(targetModel.apiKey ? { apiKey: targetModel.apiKey } : {}),
            ...(firstKey?.keyId ? { keyId: firstKey.keyId } : {}),
          };
          const vidParams = (targetModel as any).videoParams || {};
          const resp = await aiApi.generateVideo({
            ...baseParams,
            fps: vidParams.fps || 16,
            frames: vidParams.frames || 81,
            width: vidParams.width || 832,
            height: vidParams.height || 480,
          });
          const result = (resp as any)?.data ?? resp;
          if (result?.videoUrl) {
            updateAssistantMessage(assistantMsg.id, `![生成视频](${result.videoUrl})`);
          } else if (result?.videoBase64) {
            updateAssistantMessage(assistantMsg.id, `视频已生成（base64），格式: ${result.format || 'mp4'}`);
          } else {
            updateAssistantMessage(assistantMsg.id, '⚠️ 视频生成未返回结果');
          }
        } catch (err: any) {
          const errMsg = err?.response?.data?.detail || err?.message || '生成失败';
          updateAssistantMessage(assistantMsg.id, `⚠️ ${errMsg}`);
        } finally {
          const durVid = messageStartTimeRef.current.get(assistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(assistantMsg.id) as number) : undefined;
          if (durVid !== undefined) messageStartTimeRef.current.delete(assistantMsg.id);
          setState((s) => {
            const updated = s.messages.map((m) => m.id === assistantMsg.id ? { ...m, status: 'done' as const, ...(durVid !== undefined ? { durationMs: durVid } : {}) } : m);
            const sess = saveSessionInState(s, updated);
            return { ...s, ...sess, messages: updated, isStreaming: false };
          });
        }
        return;
      }

      // ===== 普通对话模式 =====

      // 使用 aiChatStream 进行真正的流式传输
      let streamAborted = false;
      await new Promise<void>((resolve, reject) => {
        aiChatStream(
          historyForApi,
          chatOptions,
          {
            onChunk: (accumulated: string) => {
              accumulatedContent = stripToolProtocolArtifacts(accumulated);
              // 增量批处理：rAF 节流，避免每 token 全量 setState 重绘
              // 单一 RAF 调度器负责按消息 ID 合并更新，避免双层 RAF 引入延迟与跨消息覆盖。
              updateAssistantMessage(assistantMsg.id, accumulatedContent);
            },
            onThinking: (thinking: string) => {
              accumulatedThinking = cleanThinkingText(thinking);
              // 与正文共用节流批处理，避免思考流高频逐 token 触发整棵 6800 行组件重绘卡死主线程
              scheduleStreamPatch(assistantMsg.id, { thinking: accumulatedThinking });
            },
            onTimeline: (tl: MessageTimelineItem[]) => {
              scheduleStreamPatch(assistantMsg.id, { timeline: tl });
            },
            // T-430：引擎起来了（后端 session 帧）⇒ 首字前那行从「正在启动」换成「等待模型」
            onEngineReady: () => {
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, engineReady: true } : m
                ),
              }));
            },
            onToolDecision: (td: ToolDecisionInfo) => {
              streamToolDecision = td;
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, toolDecision: td } : m
                ),
              }));
            },
            onSources: (srcs: ChatSource[]) => {
              streamSources = srcs;
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, sources: srcs } : m
                ),
              }));
            },
            // P0-3：内核/桥接合成的提问事件 ⇒ 立即弹出提问卡（本轮仍在进行）
            onUserQuestion: (questions: ChatUserQuestion[], callId: string, chatSessionId?: string) => {
              if (!questions.length) return;
              setLiveQuestion({ questions, callId, sessionId: chatSessionId });
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, userQuestions: questions } : m
                ),
              }));
            },
            // 认知 L4：后端如实上报本轮注入项（只展示，不改变行为）
            onContextManifest: (manifest: ChatContextManifest) => {
              setLastContextManifest(manifest);
              setContextManifestOwner({ sessionId: chatSessionId, messageId: assistantMsg.id });
            },
            onPresented: (frame: unknown) => {
              onPresentedArtifacts(frame);
              const files = presentedFilesFrom(frame);
              if (files.length > 0) {
                setState((s) => ({
                  ...s,
                  messages: s.messages.map((m) => {
                    if (m.id !== assistantMsg.id) return m;
                    const existing = m.deliverables || [];
                    const seen = new Set(existing.map((e) => e.path.toLowerCase()));
                    const next = [...existing];
                    for (const f of files) {
                      if (!seen.has(f.path.toLowerCase())) {
                        seen.add(f.path.toLowerCase());
                        next.push({ path: f.path, description: f.description });
                      }
                    }
                    return { ...m, deliverables: next };
                  }),
                }));
              }
            },
            // P0-7：内核 todo/goal/schedule 的真实状态投影（三个流式入口共用）
            onTodo: onTodoEvent,
            onGoal: onGoalEvent,
            onSchedule: onScheduleEvent,
            onSubagentStarted,
            onSubagentFinished,
            onWorkflow: onWorkflowEvent,
            onJob: onJobEvent,
            onToolProgress: (progress: ToolProgressEvent) => {
              if (progress.tool === 'llm') return;
              onToolProgressShared(progress);
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) => {
                  if (m.id !== assistantMsg.id) return m;
                  const updatedTools = mergeToolProgress(m.toolCalls, progress);
                  const isRunning = progress.status === 'starting' || progress.status === 'running' || progress.status === 'searching';
                  const toolProgress = isRunning
                    ? { tool: progress.tool, status: progress.status, message: progress.message, timestamp: Date.now() }
                    : undefined;
                  const newStatus = isRunning ? 'tool-running' as const : 'streaming' as const;
                  return { ...m, toolCalls: updatedTools, toolProgress, status: newStatus };
                }),
              }));
              // 技能被 AI 修改后，自动打开面板让作者确认（面板会避开 AI 侧栏）。
              if ((progress.tool === 'skill_update' || progress.tool === 'skill.update') && (progress.status === 'success' || progress.status === 'done')) {
                const argSid = (progress.arguments as any)?.skill_id;
                let sid = typeof argSid === 'string' ? argSid : '';
                if (!sid && progress.result) {
                  try {
                    const parsed = JSON.parse(progress.result);
                    sid = parsed?.skill_id || parsed?.data?.skill_id || '';
                  } catch { /* result 可能不是 JSON，忽略 */ }
                }
                if (sid) openSkillPanel([sid], sid, 'AI 已修改技能，请确认');
              }
            },
            onToolConfirm: (confirmReq) => {
              // P2 确认门：AI 请求执行修改操作，弹出全功能审查选择面板
              window.dispatchEvent(
                new CustomEvent('agent-confirm-action', {
                  detail: {
                    tool: confirmReq.tool,
                    arguments: confirmReq.arguments,
                    cardId: confirmReq.card_id,
                    capability: confirmReq.capability,
                    capabilityLabel: confirmReq.capability_label,
                  },
                })
              );
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) => {
                  if (m.id !== assistantMsg.id) return m;
                  const existingTools = m.toolCalls || [];
                  const existingIdx = existingTools.findIndex(t => t.name === confirmReq.tool);
                  const confirmItem = {
                    id: `tool-${confirmReq.tool}-${Date.now()}`,
                    name: confirmReq.tool,
                    arguments: confirmReq.arguments,
                    status: 'pending_confirm' as any,
                    message: '等待作者审查确认…',
                  };
                  return {
                    ...m,
                    toolCalls: existingIdx >= 0
                      ? existingTools.map((t, idx) => idx === existingIdx ? confirmItem : t)
                      : [...existingTools, confirmItem],
                  };
                }),
              }));
            },
            onDone: (usage, finalData) => {
              // 提问可能在本轮收尾后仍等待回答（headless/超时降级都见过）：
              // 不在 done 清空实时卡片，交给「回答」或「停止生成」清。
              streamUsage = usage;
              if (finalData?.aborted) streamAborted = true;
              if (finalData?.thinking) accumulatedThinking = finalData.thinking;
              if (finalData?.toolDecision) streamToolDecision = finalData.toolDecision;
              if (finalData?.sources) streamSources = finalData.sources;
              if (finalData?.citations) streamCitations = finalData.citations;
              // C-13：后端给了就是唯一真源（false 也算给了）
              if (typeof finalData?.unverifiedClaims === 'boolean') streamUnverifiedClaims = finalData.unverifiedClaims;
              if (typeof finalData?.toolCalls === 'number') streamToolCalls = finalData.toolCalls;
              if (finalData?.hasToolActivity) streamHasToolActivity = true;
              // Answer Integrity V1：记录门禁决策，finalize 时决定是否提交原文
              if (finalData?.qualityGate) streamQualityGate = finalData.qualityGate;
              if (finalData?.userQuestions) streamUserQuestions = finalData.userQuestions;
              if (typeof finalData?.ttftMs === 'number') streamTtftMs = finalData.ttftMs;
              // T-395：轮级用时取后端 done 的实测值；停止（aborted）不给用时
              if (!finalData?.aborted && typeof finalData?.elapsedSeconds === 'number') {
                streamTurnElapsed = finalData.elapsedSeconds;
              }
              if (finalData?.protocolGuard) streamProtocolGuard = finalData.protocolGuard;
              // P1-2: 清除实时工具进度（toolCalls 保留最终结果）
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, toolProgress: undefined } : m
                ),
              }));
              resolve();
            },
            onError: (error: string, failure?: ChatFailureDetails) => {
              const wrapped = new Error(error) as Error & { failure?: ChatFailureDetails };
              wrapped.failure = failure;
              reject(wrapped);
            },
          },
        );
      });

      // 被中止（停止生成/回退/卸载）时跳过 Critic 闭环，直接完成
      // P0-A：搜索/工具调用结果不做 Critic 重写，避免触发非流式 /api/ai/chat 二次请求
      // 双重保险：streamToolDecision 和 streamHasToolActivity 任一为真即跳过 Critic
      const tdInfo1 = streamToolDecision as ToolDecisionInfo | null;
      const usedTools1 = streamHasToolActivity || (tdInfo1 != null && tdInfo1.mode !== 'NO_TOOL');
      if (!streamAborted && !usedTools1) {
      // Critic 闭环：最多重写 2 次，防止死循环
      let criticResult = ruleBasedCritic(accumulatedContent);
      let retryCount = 0;

      while (!criticResult.passed && retryCount < 2) {
        console.warn(`[AIAssistant] Critic 检测到问题 (第${retryCount + 1}次)，触发重写:`, criticResult.issues);
        // Critic 只重写文字，不重复上传本轮图片；图片块转成说明，避免非流式接口收到多模态数组。
        const critiqueHistory: Array<{ role: string; content: string }> = historyForApi.map((m) => {
          if (typeof m.content === 'string') return { role: m.role, content: m.content };
          const text = m.content
            .filter((block) => block.type === 'text' && typeof block.text === 'string')
            .map((block) => String(block.text))
            .join('\n');
          const hasImage = m.content.some((block) => block.type === 'image_url');
          return {
            role: m.role,
            content: hasImage ? `${text}\n\n[用户本轮附带了图片；重写时沿用已读取的图片信息，无需再次请求图片。]` : text,
          };
        });
        const critiqueMessages: Array<{ role: string; content: string }> = [
          ...critiqueHistory,
          { role: 'assistant', content: accumulatedContent },
          { role: 'user', content: `你的上一条回复存在以下问题：\n${criticResult.issues.map((i: string) => `• ${i}`).join('\n')}\n\n请重新回复，确保：\n1. 去除所有夸张修饰词\n2. 保持冷静理性的编辑语气\n3. 用具体分析替代空洞赞美` },
        ];
        const retryRes = await withTimeout(
          aiChatWithUsage(critiqueMessages, chatOptions),
          120_000,
          'AI 对话（Critic 重写）',
        );
        accumulatedContent = retryRes.content;
        // 重写也是真实消耗，累加到本条消息的用量
        if (retryRes.usage) {
          streamUsage = streamUsage ? {
            promptTokens: streamUsage.promptTokens + retryRes.usage.promptTokens,
            completionTokens: streamUsage.completionTokens + retryRes.usage.completionTokens,
            cachedTokens: streamUsage.cachedTokens + retryRes.usage.cachedTokens,
            totalTokens: streamUsage.totalTokens + retryRes.usage.totalTokens,
            llmCalls: (streamUsage.llmCalls || 0) + (retryRes.usage.llmCalls || 0),
          } : retryRes.usage;
        }
        criticResult = ruleBasedCritic(accumulatedContent);
        retryCount++;
      }

      if (retryCount > 0 && criticResult.passed) {
        console.warn(`[AIAssistant] Critic 闭环完成，重写 ${retryCount} 次后通过`);
      } else if (retryCount > 0) {
        console.warn(`[AIAssistant] Critic 闭环完成，重写 ${retryCount} 次后仍有问题，使用最终版本`);
      }
      }

      // 最终完成消息（Answer Integrity V1：按门禁决策提交，FAIL 阻止原文入库）
      const usageWithTtft = streamTtftMs != null ? { ...(streamUsage || {} as ChatUsage), ttftMs: streamTtftMs } : streamUsage;
      finalizeMessage(assistantMsg.id, finalizeAssistantText(accumulatedContent, streamHasToolActivity), usageWithTtft || undefined, streamSources, streamToolDecision || undefined, streamQualityGate, (streamQuestionCallId && answeredQuestionCallIdsRef.current.has(streamQuestionCallId) ? null : streamUserQuestions), streamProtocolGuard, streamHasToolActivity, streamTurnElapsed ?? undefined, streamCitations, streamUnverifiedClaims, streamToolCalls, abortController);
      // 批次 D：页面在后台时用系统通知告知本轮完成（无权限/前台一律静默）
      if (!streamAborted) {
        notifyDesktop({
          title: 'AI 回复已完成',
          body: summarizeReplyForNotify(accumulatedContent),
          tag: `lzh-turn-${assistantMsg.id}`,
        });
      }
    } catch (error: any) {
      if (error.name === 'AbortError') {
        // 用流式期间累积的内容收尾。原来这里读闭包里的 state.messages——那是
        // 发送前的旧数组，流式更新只写进了真实 state，find 结果恒为 undefined，
        // 中止时已生成的部分回答会被置空。
        finalizeMessage(assistantMsg.id, finalizeAssistantText(accumulatedContent, streamHasToolActivity) || '', undefined, undefined, undefined, null, null, null, streamHasToolActivity);
      } else {
        // 归因与文案统一走 aiErrorHandler（原来这里有一份 12 分支的副本，
        // 其余四条失败路径都没用上，于是同一个面板里失败会长成四种样子）
        finalizeAsError(assistantMsg.id, error, abortController, error?.failure);
      }
    }
  // replyDraft/attachments/contextAnchors 必须在依赖里：函数体直接读它们，
  // 缺了就是旧闭包——设置引用/粘贴附件/加锚定后的第一次发送会把内容静默丢掉再清空。
  }, [state.messages, state.isStreaming, state.replyDraft, state.attachments, state.contextAnchors, state.currentSessionId, aiMode, location.pathname, buildContextAwarePrompt, saveSessionInState]);

  /* ---------- 批量更新助手消息流式字段（40ms + rAF 合并 content/thinking/timeline，防止流式输出占满主线程导致点击无响应） ---------- */
  const flushAssistantMessageUpdates = useCallback(() => {
    if (contentTimerRef.current !== null) {
      clearTimeout(contentTimerRef.current);
      contentTimerRef.current = null;
    }
    if (contentRafRef.current !== null) {
      cancelAnimationFrame(contentRafRef.current);
      contentRafRef.current = null;
    }
    const pending = pendingContentRef.current;
    if (pending.size === 0) return;
    pendingContentRef.current = new Map();
    setState((s) => ({
      ...s,
      messages: s.messages.map((m) => {
        const patch = pending.get(m.id);
        return patch ? { ...m, ...patch } : m;
      }),
    }));
    // 批4 P1-3：流式 patch 节流落盘（缓存+真源），刷新不再丢正文/步骤。
    // pending 已清空，persistStreamingSnapshot 读 stateRef 可能滞后一帧，
    // 故把本批 patch 暂存回 ref 供快照合并，下一批 patch 会覆盖同 id。
    for (const [id, patch] of pending) pendingContentRef.current.set(id, patch);
    persistStreamingSnapshot(false);
    pendingContentRef.current = new Map();
  }, [persistStreamingSnapshot]);

  const scheduleStreamPatch = useCallback((msgId: string, patch: Partial<Pick<Message, 'content' | 'thinking' | 'timeline'>>) => {
    const prev = pendingContentRef.current.get(msgId);
    pendingContentRef.current.set(msgId, prev ? { ...prev, ...patch } : patch);
    if (contentTimerRef.current === null && contentRafRef.current === null) {
      contentTimerRef.current = setTimeout(() => {
        contentTimerRef.current = null;
        contentRafRef.current = requestAnimationFrame(() => {
          contentRafRef.current = null;
          flushAssistantMessageUpdates();
        });
      }, 40);
    }
  }, [flushAssistantMessageUpdates]);

  const updateAssistantMessage = useCallback((msgId: string, content: string) => {
    scheduleStreamPatch(msgId, { content });
  }, [scheduleStreamPatch]);

  /* ---------- 完成消息 ---------- */
  const finalizeMessage = useCallback((msgId: string, content: string, usage?: ChatUsage, sources?: Message['sources'], toolDecision?: Message['toolDecision'], qualityGate?: QualityGateInfo | null, userQuestions?: ChatUserQuestion[] | null, protocolGuard?: ProtocolGuardInfo | null, hasToolActivity?: boolean, turnElapsedSecs?: number, citations?: CitationReport | null, backendUnverifiedClaims?: boolean | null, backendToolCalls?: number | null, controller?: AbortController) => {
    flushAssistantMessageUpdates();
    pendingTurnMsgIdsRef.current.delete(msgId);
    const start = messageStartTimeRef.current.get(msgId);
    const durationMs = start ? Date.now() - start : undefined;
    if (start) messageStartTimeRef.current.delete(msgId);
    // P0-8：DSH 路径的提交裁决是强制的。allow_commit=false ⇒ 原文不得写进聊天历史，
    // 以中性占位替代；commit_repaired ⇒ 整段替换为自动修复版；commit_with_disclaimer ⇒
    // 原文 + 声明。判定集中在纯函数里（utils/qualityGateCommit.ts）。
    const qualityMeta = qualityGate ? {
      decision: qualityGate.decision,
      gate_decision: qualityGate.gate_decision,
      blocked: !qualityGate.allow_commit,
      blocker_count: qualityGate.blocker_count,
      major_count: qualityGate.major_count,
      minor_count: qualityGate.minor_count,
      block_reason: qualityGate.block_reason,
      disclaimer: qualityGate.disclaimer,
      mode: qualityGate.mode ?? 'observe',
      rewritten: qualityGate.rewritten ?? false,
      repaired: qualityGate.repaired ?? false,
      severe: qualityGate.severe ?? false,
      guards_status: qualityGate.guards?.status,
      guards_run: qualityGate.guards?.guards_run,
      issue_count: qualityGate.issue_count,
      issues: qualityGate.issues,
    } : null;
    // 主动提问：本轮提出了问题 → 存进消息，渲染成可点击卡片等用户选择
    const askedQuestions = userQuestions && userQuestions.length > 0 ? userQuestions : null;
    // 协议体检命中：流式期间用户已经看到过协议语法，这里**必须**把正文替换成清洗结果，
    // 整段都是语法时用诚实说明顶替（绝不留空白、也不假装答过）。
    const protoGuard = protocolGuard && protocolGuard.found ? protocolGuard : null;
    const contentToStore = protoGuard ? (protoGuard.cleaned || protoGuard.notice) : content;
    const gated = applyQualityGateToCommit(contentToStore, qualityGate);
    const currentState = stateRef.current;
    const targetMsg = currentState.messages.find((m) => m.id === msgId);
    let finalContent = gated.content;
    if (!finalContent && targetMsg?.thinking) {
      finalContent = '（已完成思考）';
    } else if (!finalContent) {
      finalContent = '（无回复内容）';
    }
    // T-390 / C-13：本轮一条工具都没调到，正文里却有链接或「已打开/已检索」⇒ 只是标记事实，
    // 正文原样提交（不改写、不拦截），界面在该条答复下方补一行中性提示。
    //
    // C-13（T-406）：**先用后端 done.unverified_claims**（后端与本地同一份规则，只认后端那份，
    // 免得两处判据分叉）；后端没给这个字段（旧后端）时才回落 isUnverifiedClaim 本地判定 —— 这条
    // 回落路径是兼容旧后端用的，等后端字段全面铺开后可以删。兜底里若后端给了 tool_calls 计数，
    // 用它当「有没有调工具」的真源，比前端自己数更准。
    const unverified = resolveUnverifiedClaims({
      backendFlag: backendUnverifiedClaims,
      backendToolCalls,
      content: finalContent,
      hasToolActivity: Boolean(hasToolActivity) || (targetMsg?.toolCalls?.length ?? 0) > 0,
    });
    setState((s) => {
      const updated = s.messages.map((m) =>
        m.id === msgId ? { ...m, content: finalContent, status: 'done' as const, ...(usage ? { usage } : {}), ...(sources ? { sources } : {}), ...(toolDecision ? { toolDecision } : {}), ...(qualityMeta ? { qualityGate: qualityMeta } : {}), ...(askedQuestions ? { userQuestions: askedQuestions } : {}), ...(durationMs !== undefined ? { durationMs } : {}), ...(turnElapsedSecs !== undefined ? { turnElapsedSecs } : {}), ...(unverified ? { unverifiedClaims: true } : {}), ...(citations ? { citations } : {}) } : m
      );
      const sessionUpdate = saveSessionInState(s, updated);
      // T-354：还有别的消息在流式（插话后新一轮已起来）就不掀 isStreaming，
      // 否则新一轮被标成"没在生成"，排队那边会以为可以发下一条 → 两条一起发。
      const otherStillStreaming = s.messages.some(
        (m) => m.id !== msgId && (m.status === 'streaming' || m.status === 'tool-running'),
      );
      return { ...s, ...sessionUpdate, isStreaming: otherStillStreaming };
    });
    if (!controller || abortControllerRef.current === controller) {
      abortControllerRef.current = null;
    }
    // T-349：摘要标题不在这里生成 —— 触发时机（首轮成功 / 每 4 条刷新 / 手动改名后不再覆盖）
    // 统一由 useAutoSummaryTitle 判定，避免两条路径各算一次而互相打架。
  }, [saveSessionInState]);

  /**
   * 把一次失败**按失败收尾**。
   *
   * 为什么单独一个函数：原来五条失败路径各自处理，其中重试/群聊/主动执行
   * 直接把 `error.message` 当回答内容交给 finalizeMessage，而 finalizeMessage
   * 一律写 status:'done' —— 于是 `Failed to fetch` 变成一条"已完成的 AI 回复"，
   * 被计上 token 估算与耗时、被拿去派生会话标题、还会作为 assistant 轮次
   * 重新发给后续每一次请求（模型会以为它自己说过这句话）。
   */
  const finalizeAsError = useCallback((msgId: string, error: any, controller?: AbortController, failure?: ChatFailureDetails) => {
    // 连接层每 2s 探一次 /api/health：它说离线时，就以"本地后端没起"归因，
    // 而不是把 vite 代理吐回来的空 body 500 说成服务商故障。
    // 先落下最后一帧缓存，防止延迟 RAF 在错误状态落地后再覆盖错误消息。
    flushAssistantMessageUpdates();
    const classified = classifyAIError(error, {
      backendUnreachable: useConnectionStore.getState().isOnline === false,
    });
    // 对话失败即模型状态的最新证据：模型不可用类错误立即落回连接失败，
    // 不再让「模型与配置」/模型切换面板停留在上一次的「在线」。
    if (classified.kind !== 'unknown') {
      const settings = useSettingsStore.getState();
      const failedModelId = resolveChatModel()?.id || settings.currentModelId || '';
      if (failedModelId) {
        settings.setModelConnectionStatus(failedModelId, 'error', classified.short);
      }
    }
    const start = messageStartTimeRef.current.get(msgId);
    const durationMs = start ? Date.now() - start : undefined;
    if (start) messageStartTimeRef.current.delete(msgId);
    // T-459：后端这一轮已经说了"哪一步不行"（error 帧的 content 是一句中文人话），
    // 不能拿本地归因把它盖掉 —— 那正是用户只看到一句「请求失败，未产生回复」的原因。
    // 后端没给（传输层失败 / 英文原文）才退回本地归因，并且一律补一句"下一步"。
    const backendReason = pickFailureReason(rawAIErrorText(error));
    const failureReason = backendReason && /[\u4e00-\u9fa5]/.test(backendReason)
      ? backendReason
      : classified.short;
    // 原始原因优先用 error 帧单独携带的 reason（后端中性 content 常常只有“不可用”）。
    const rawReason = failure?.rawReason || rawAIErrorText(error);
    const failureInfo = buildFailureInfo(failureReason, failure?.reasonKind || classified.kind, {
      suggestion: failure?.suggestion,
      rawReason,
      attempts: failure?.attempts,
    });

    setState((s) => {
      const updated = s.messages.map((m) => {
        if (m.id !== msgId) return m;
        // 失败前已经到达的正文/思考/工具全部保留。旧实现删掉所有 text 段并用失败文案
        // 覆盖 content，用户看到的就是“已经生成的内容被吞了”。失败信息作为独立字段展示，
        // 不再混进正文 content（content 只保存模型真正说过的话）。
        const partialContent = preservePartialAssistantText({
          content: m.content,
          timeline: m.timeline,
        });
        return {
          ...m,
          content: partialContent,
          partialContent: partialContent || undefined,
          status: 'error' as const,
          errorKind: classified.kind,
          failureReason: failureInfo.reason,
          failureNextStep: failureInfo.nextStep,
          failureReasonKind: failure?.reasonKind || undefined,
          failureDetail: failureInfo.detail || undefined,
          failureRaw: failureInfo.raw || undefined,
          failureAttempts: failureInfo.attempts,
          ...(durationMs !== undefined ? { durationMs } : {}),
        };
      });
      const sessionUpdate = saveSessionInState(s, updated);
      // T-354：同 finalizeMessage —— 插话后新一轮在跑，这条失败的收尾不许掀 isStreaming
      const otherStillStreaming = s.messages.some(
        (m) => m.id !== msgId && (m.status === 'streaming' || m.status === 'tool-running'),
      );
      return { ...s, ...sessionUpdate, isStreaming: otherStillStreaming };
    });
    if (!controller || abortControllerRef.current === controller) {
      abortControllerRef.current = null;
    }

    // 传输层失败说明"根本没打通"，此时顶栏那颗绿色「已连接」是假信号：
    // 流式通道走的是原生 fetch，不经过 axios 拦截器，offlineMode 永远不会被置位。
    // 这里必须让连接层**真发一次探测**——syncConnectionStatus 只是把缓存抄进 store、
    // 不发包，用它当"重探"等于什么都没做。离线 Banner 因此能在这一下点击后就对齐，
    // 而不是等下一次 30 秒心跳（实测等心跳要 24 秒）。
    if (classified.transportFailure) {
      void useConnectionStore.getState().recheckBackend?.();
    }
    return classified;
  }, [saveSessionInState, flushAssistantMessageUpdates, resolveChatModel]);

  /* ---------- 停止生成 ---------- */
  const stopGeneration = useCallback(() => {
    // 停止前先提交最后一帧已收到的文本，避免取消后尾部内容滞留在 RAF 缓冲中。
    flushAssistantMessageUpdates();
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    // P0-3：停止后卡片一起收掉，并记入已处理集合 + 通知后端清 waiting，
    // 否则 10 秒快照轮询会把同一张卡反复推回来（实测停止后弹窗常驻）。
    const _lq = liveQuestionRef.current;
    const _curSid = String(stateRef.current.currentSessionId || '').trim();
    // 跨会话守卫（批2）：停止只清本会话的卡（或无归属且本轮在跑），
    // 轮询领养的外会话卡不被本会话的停止空答取消。
    const _ownQuestion = !!_lq && (
      !_lq.sessionId || String(_lq.sessionId) === _curSid);
    if (_lq?.callId && _ownQuestion) {
      markQuestionAnswered(String(_lq.callId));
      const _sid = String(_lq.sessionId || _curSid).trim();
      if (_sid) void answerChatQuestion(_sid, _lq.callId, []).catch(() => {});
    }
    if (_ownQuestion) setLiveQuestion(null);
    setState((s) => {
      const updated = s.messages.map((m) => {
        if (m.status === 'streaming' || m.status === 'tool-running') {
          const st = messageStartTimeRef.current.get(m.id);
          const dur = st ? Date.now() - st : undefined;
          if (st) messageStartTimeRef.current.delete(m.id);
          return { ...m, status: 'done' as const, ...(dur !== undefined ? { durationMs: dur } : {}) };
        }
        // 图片生成中取消时，更新 imageState
        if (m.imageState?.status === 'image-processing') {
          const st = messageStartTimeRef.current.get(m.id);
          const dur = st ? Date.now() - st : undefined;
          if (st) messageStartTimeRef.current.delete(m.id);
          return { ...m, imageState: { ...m.imageState, status: 'cancelled' as const, message: '生图已取消' }, ...(dur !== undefined ? { durationMs: dur } : {}) };
        }
        return m;
      });
      return { ...s, ...saveSessionInState(s, updated), isStreaming: false };
    });
  }, [flushAssistantMessageUpdates]);

  /* ---------- T-354：停止 / 立即发送（插话） ---------- */
  /** 点「停止」：队列**不清空**，只是不再自动往下发（否则用户刚点停止，下一条立刻又开一轮） */
  const handleStopClick = useCallback(() => {
    markQueueStopped();
    stopGeneration();
  }, [markQueueStopped, stopGeneration]);

  useEffect(() => {
    const onAbortFromOverlay = () => {
      handleStopClick();
    };
    window.addEventListener('global-ai:abort-stream', onAbortFromOverlay);
    return () => window.removeEventListener('global-ai:abort-stream', onAbortFromOverlay);
  }, [handleStopClick]);

  /* 「立即发送」旧的 stopAndSendNow 已删除（2026-12-11）：
     它会先 stopGeneration 再发，等于把在写的那段回答丢掉。
     现在「立即发送」只插到队首、不打断当前这一轮（见 handleSendQueuedNow）。 */

  /**
   * Ctrl/Cmd + Enter（P0-6）：优先走 DSH steer —— 把这句话塞进仍在跑的这一轮，
   * 当前回答不中断、已生成内容不丢。只有后端说「没有活跃轮次」时才退回旧行为：
   * 只入队、不停止（当前这轮跑完后自动发出去）。
   * 停止当前这一轮只由停止按钮负责；这里绝不许调 stopGeneration。
   */
  const interruptAndSend = useCallback((content: string) => {
    const cur = stateRef.current;
    if (!cur.isStreaming) {
      runInterruptSend(
        {
          isStreaming: false,
          enqueue: (text: string) => { void sendMessage(text); },
          send: (text: string) => { void sendMessage(text, undefined, { bypassQueue: true }); },
        },
        content,
      );
      return;
    }
    const sid = String(cur.currentSessionId ?? '').trim();
    void steerChat(sid, content).then((steered) => {
      if (steered) return;
      runInterruptSend(
        {
          isStreaming: true,
          enqueue: (text: string) => { void sendMessage(text); },
          send: (text: string) => { void sendMessage(text, undefined, { bypassQueue: true }); },
        },
        content,
      );
    });
  }, [sendMessage]);

  /** P0-3：回答内核正在等待的提问（同一轮继续，不新起一轮） */
  const handleLiveAnswer = useCallback((answers: Array<{ id: string; selected: string[]; custom?: string }>) => {
    const q = liveQuestion;
    if (!q) return;
    const sid = String(q.sessionId || stateRef.current.currentSessionId || '').trim();
    // 记下「这道题已经答过」：本轮收尾 finalizeMessage 即使拿到 done.userQuestions，
    // 也不能把已经答过的提问卡再渲染进历史消息（旧行为会让选完的题又出现在对话框里要再选一次）
    if (q.callId) markQuestionAnswered(String(q.callId));
    // 提交即收起卡片：底部实时卡与消息里的历史提问卡一起清掉，避免答完还占着位置
    setLiveQuestion(null);
    setState((s) => ({
      ...s,
      messages: s.messages.map((m) =>
        m.userQuestions && m.userQuestions.length > 0 ? { ...m, userQuestions: undefined } : m
      ),
    }));
    /** 本轮已经结束（headless 无挂起提问）时，把答案作为下一条用户消息发回，对话继续。
     *  跨会话守卫：卡属于别的会话时绝不把答案发进当前会话（答案污染），
     *  只走后端 answer 接口落卡。 */
    const sendFallbackAnswer = () => {
      const curSid = String(stateRef.current.currentSessionId || '').trim();
      // sessionId 缺失视为不可 fallback（批2）：答案只走后端 answer，
      // 不以补充回答发进当前会话，避免切会话后污染。
      if (!q.sessionId || !curSid || String(q.sessionId) !== curSid) return;
      const text = answers
        .map((a) => {
          const question = q.questions.find((item) => item.id === a.id);
          const picked = [...(a.selected || []), a.custom].filter(Boolean).join('、');
          const body = picked || '（跳过）';
          return question ? `${question.question}\n答：${body}` : body;
        })
        .join('\n');
      if (text.trim()) void sendMessage(`补充回答：\n${text}`);
    };
    void answerChatQuestion(sid, q.callId, answers)
      .then((ok) => {
        if (!ok) sendFallbackAnswer();
      })
      .catch(() => {
        sendFallbackAnswer();
      });
  }, [liveQuestion, sendMessage]);

  /** 队列项的「立即发送」：出队 → 打断 → 立刻发 */
  /* ===== P0-7：目标 / 提醒的控制动作 =====
     不新开后端旁路：点击后把一句明确请求发回对话，由内核的 update_goal /
     schedule_delete / schedule_create 真正执行；成没成由助手的工具结果说话。 */
  const handleGoalAction = useCallback((action: 'pause' | 'resume' | 'complete') => {
    if (!agentGoal) return;
    const verb = action === 'pause' ? '暂停' : action === 'resume' ? '恢复' : '标记完成';
    void sendMessage(`请调用 update_goal 把当前目标（id=${agentGoal.id}，revision=${agentGoal.revision}）${verb}。不要新建目标，也不要改目标内容。`);
  }, [agentGoal, sendMessage]);

  const handleScheduleDelete = useCallback((id: string) => {
    void sendMessage(`请用工具网关调用 lzh_schedule_list 列出定时提醒，再调用 lzh_schedule_delete 删除 ${id}；如果工具名不对，先用 lzh_tools_search 查 schedule。失败就如实说原因。`);
  }, [sendMessage]);

  const handleScheduleCreate = useCallback((title: string, prompt: string, when: string) => {
    void sendMessage(`请用工具网关调用 lzh_schedule_create 创建一个定时提醒：标题「${title}」，到点提醒的内容「${prompt}」，时间：${when}。先把时间换算成 ISO 8601（带时区），重复提醒用 everySeconds；如果工具名不对，先用 lzh_tools_search 查 schedule。只创建一次；写法不支持就告诉我可用的写法。`);
  }, [sendMessage]);

  const handleScheduleRefresh = useCallback(() => {
    void sendMessage('请用工具网关调用 lzh_schedule_list 列出当前会话的所有定时提醒，并把结果原样列出来。');
  }, [sendMessage]);

  /* P1-4：切换模型 = 改当前会话的模型（同时更新全局默认，供新会话继承）。 */
  const handleChatModelChange = useCallback((modelId: string) => {
    setCurrentModel(modelId);
    const picked = useSettingsStore.getState().models.find((m) => m.id === modelId);
    setState((s) => {
      const sid = s.currentSessionId;
      if (!sid) return s;
      const sessions = s.sessions.map((sess) => sess.id === sid
        ? { ...sess, model: modelId, modelProvider: picked?.provider || '' }
        : sess);
      saveSessions(sessions);
      return { ...s, sessions };
    });
  }, [setCurrentModel]);

  /**
   * 队列项上的「立即发送」。
   *
   * 用户口径（2026-12-11）：「排队任务立即发送后不要打断原有任务」。
   * 所以这里**不再**先 stopGeneration 再发（那是把已经写出来的回答丢掉）：
   *   - 空闲：直接发出去（不需要停谁）；
   *   - 生成中：只把这一条插到队首，当前这一轮继续写完整，结束后立刻发它。
   * 想主动中断当前回复，用停止按钮 —— 「立即发送」不再兼任打断。
   */
  const handleSendQueuedNow = useCallback((id: string) => {
    const cur = stateRef.current;
    if (cur.isStreaming) {
      const moved = promoteQueuedMessage(id);
      if (moved) {
        antdMessage.info('已排到下一条，当前回复不会中断');
      }
      return;
    }
    const item = takeQueuedMessage(id);
    if (!item) return;
    void sendMessage(item.content, undefined, {
      bypassQueue: true,
      ephemeralContext: item.ephemeralContext,
      displayContent: item.displayContent,
    });
  }, [promoteQueuedMessage, takeQueuedMessage, sendMessage]);


  /* ---------- 新建对话：保存当前会话到历史列表 + 开始新会话 ---------- */
  const clearMessages = useCallback(() => {
    /* T-229：先把占位落定（连点复用同一条，不堆空会话）。
       读 stateRef 而不是 callback 闭包：这个函数会被键盘快捷键与两处按钮调用，
       闭包里那份 state 可能落后一拍，会让"连点两次"在极端时序下产生两条占位。 */
    const snapshot = stateRef.current;
    const nextDraft = nextNewChatDraft({
      current: draftSessionRef.current,
      hasMessages: snapshot.messages.length > 0,
      currentSessionId: snapshot.currentSessionId,
      now: new Date().toISOString(),
      makeId: () => uuidv4(),
    });
    setDraftSession(nextDraft);
    draftSessionRef.current = nextDraft;

    setState((s) => {
      // 如果当前有消息，先保存为历史会话
      if (s.messages.length > 0) {
        const now = new Date().toISOString();
        const sessionId = s.currentSessionId || uuidv4();
        const existingIdx = s.sessions.findIndex(sess => sess.id === sessionId);
        const title = generateSimpleTitle(s.messages);
        
        const existingSess = existingIdx >= 0 ? s.sessions[existingIdx] : null;
        const sessionToSave: ChatSession = {
          ...(existingSess ?? {}),
          id: sessionId,
          title: existingSess?.titleManual ? existingSess.title : title,
          messages: s.messages,
          createdAt: existingSess?.createdAt ?? now,
          updatedAt: now,
        };
        
        let updatedSessions: ChatSession[];
        if (existingIdx >= 0) {
          // 更新已有会话
          updatedSessions = s.sessions.map(sess => 
            sess.id === sessionId ? sessionToSave : sess
          );
        } else {
          // 新增会话到列表头部
          updatedSessions = [sessionToSave, ...s.sessions];
        }
        
        saveSessions(updatedSessions);
        localStorage.removeItem(CURRENT_SESSION_KEY);
        // Local-First 落盘：新建对话前将当前会话归档，清窗口不破坏本地文件
        flushSessionToDisk(sessionToSave);
        
        return {
          ...s,
          messages: [],
          sessions: updatedSessions,
          currentSessionId: null,
          replyDraft: null,
          selectedMsgIds: new Set(),
        };
      }
      
      // 当前没有消息，直接新建
      localStorage.removeItem(CURRENT_SESSION_KEY);
      return { ...s, messages: [], currentSessionId: null, replyDraft: null, selectedMsgIds: new Set() };
    });
    clearHistory();
  }, [flushSessionToDisk]);

  /* ---------- 切换到指定会话 ---------- */
  const switchToSession = useCallback((sessionId: string) => {
    if (state.isStreaming) {
      antdMessage.warning('请等待当前回复完成后再切换对话');
      return;
    }
    setSessionLoading(true);
    setState((s) => {
      // 先保存当前会话
      let sessions = s.sessions;
      if (s.messages.length > 0 && s.currentSessionId) {
        const idx = sessions.findIndex(sess => sess.id === s.currentSessionId);
        const now = new Date().toISOString();
        const existing = idx >= 0 ? sessions[idx] : null;
        const updated: ChatSession = {
          ...(existing ?? {}),
          id: s.currentSessionId,
          // 已有会话优先保留原名（含手动标题 / 摘要标题 / 分支标记），不要用首条消息重算覆盖
          title: existing?.title || generateSimpleTitle(s.messages),
          messages: s.messages,
          createdAt: existing?.createdAt ?? now,
          updatedAt: now,
        };
        if (idx >= 0) {
          sessions = sessions.map(sess => sess.id === s.currentSessionId ? updated : sess);
        } else {
          sessions = [updated, ...sessions];
        }
        saveSessions(sessions);
        // Local-First 落盘：切换前将当前会话归档
        flushSessionToDisk(updated);
      }
      
      // 加载目标会话
      const target = sessions.find(sess => sess.id === sessionId);
      if (!target) return s;
      
      localStorage.setItem(CURRENT_SESSION_KEY, sessionId);
      return {
        ...s,
        sessions,
        messages: target.messages,
        currentSessionId: sessionId,
        replyDraft: null,
        selectedMsgIds: new Set(),
      };
    });
    // 骨架屏短暂展示后关闭
    setTimeout(() => setSessionLoading(false), 200);
  }, [state.isStreaming, flushSessionToDisk]);

  /* ---------- P0-10：从某条消息处分叉出新会话（产品级分支） ----------
     只继承到这条消息为止的对话内容；父会话原样保留。后端没有 headless
     session/fork，所以分支之后的新 session id 会开一条新的内核会话，前缀
     作为种子（P0-4 的「无 session ⇒ 完整历史摊平」路径）。失败时只提示，
     绝不本地伪造一条"分叉成功"。 */
  const forkFromMessage = useCallback(async (msgId: string) => {
    if (stateRef.current.isStreaming) {
      antdMessage.warning('请等待当前回复完成后再分叉');
      return;
    }
    const current = stateRef.current;
    const parent = current.sessions.find((s) => s.id === current.currentSessionId);
    const conversation = current.messages.filter(
      (m) => m.role !== 'system' && m.content.trim() !== '' && m.status !== 'streaming' && m.status !== 'error',
    );
    const idx = conversation.findIndex((m) => m.id === msgId);
    if (idx < 0) {
      antdMessage.warning('这条消息不在这里了，请刷新后再试');
      return;
    }
    if (!current.currentSessionId) {
      antdMessage.warning('当前会话还没有落库，先发一条再分叉');
      return;
    }
    const prefix = conversation.slice(0, idx + 1);
    const forkTurn = prefix.length;
    const parentTitle = parent?.title || '对话';
    const title = `${parentTitle.slice(0, 100)} · 分支`;
    let newId = uuidv4();
    while (current.sessions.some((s) => s.id === newId)) newId = uuidv4();
    try {
      const result = await forkChatSession({
        sessionId: current.currentSessionId,
        turnSeq: forkTurn,
        title,
        newSessionId: newId,
        messages: prefix.map((m) => ({
          role: m.role === 'assistant' ? 'assistant' : 'user',
          content: m.content,
          created_at: m.timestamp,
        })),
        model: parent?.model || useSettingsStore.getState().getCurrentChatModel?.()?.id || '',
        mode: aiMode || '',
      });
      const now = new Date().toISOString();
      const newSession: ChatSession = {
        id: result.sessionId || newId,
        title: result.title || title,
        messages: prefix.map((m) => ({ ...m })),
        createdAt: now,
        updatedAt: now,
        parentId: current.currentSessionId,
        parentTitle: result.parentTitle || parentTitle,
        forkTurn: result.forkTurn || forkTurn,
        // 分支继承父会话归属（项目/作品分区不丢）
        scope: parent?.scope,
        projectId: parent?.projectId,
        novelId: parent?.novelId,
        targetTitle: parent?.targetTitle,
        // P1-4：分支继承父会话的模型，不跟着全局漂移
        model: parent?.model || useSettingsStore.getState().getCurrentChatModel?.()?.id,
        modelProvider: parent?.modelProvider || useSettingsStore.getState().getCurrentChatModel?.()?.provider,
      };
      setState((s) => {
        const sessions = [newSession, ...s.sessions];
        saveSessions(sessions);
        localStorage.setItem(CURRENT_SESSION_KEY, newSession.id);
        return {
          ...s,
          sessions,
          messages: newSession.messages,
          currentSessionId: newSession.id,
          replyDraft: null,
          selectedMsgIds: new Set(),
        };
      });
      flushSessionToDisk(newSession);
      antdMessage.success(
        result.kernelFork
          ? `已从第 ${forkTurn} 轮分叉出新会话`
          : `已从第 ${forkTurn} 轮分叉出新会话（产品级分支，内核会话将重新开始）`,
      );
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      const reason = typeof detail === 'string' ? detail : (typeof e?.message === 'string' ? e.message : '');
      antdMessage.error(`分叉失败：${reason || '请稍后再试'}`);
    }
  }, [flushSessionToDisk, aiMode]);

  /* ---------- 删除指定会话（同步清理后端归档 + SQLite + localStorage） ---------- */
  const deleteSessionById = useCallback(async (sessionId: string) => {
    // 删除当前会话前先终止在途回合；turn epoch 同时阻止等待中的请求继续发出。
    const deletingCurrent = stateRef.current.currentSessionId === sessionId;
    if (deletingCurrent && (stateRef.current.isStreaming || pendingTurnMsgIdsRef.current.size > 0)) {
      stopGeneration();
      turnEpochRef.current += 1;
      // abort 只代表前端断流；等请求收尾后再删，避免服务端在 DELETE 后又写回一轮。
      for (let i = 0; i < 100 && pendingTurnMsgIdsRef.current.size > 0; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
      if (pendingTurnMsgIdsRef.current.size > 0) {
        antdMessage.warning('当前任务还没有完全停止，请稍后再删除会话');
        return;
      }
    }
    // 1. 删除后端归档文件（JSON + MD + index 条目）
    try {
      const targetSess = stateRef.current.sessions.find((s) => s.id === sessionId);
      await chatApi.deleteArchivedSession(
        sessionId,
        targetSess?.scope === 'editor' ? (targetSess.novelId || currentNovelIdRef.current) : null,
      );
    } catch (e) {
      console.warn('[GlobalAIAssistant] 后端归档删除失败（非致命）:', e);
    }
    // 2. 删除后端 SQLite 记录
    try {
      await client.delete(`/chat/sessions/${sessionId}`);
    } catch (e) {
      console.warn('[GlobalAIAssistant] 后端 SQLite 删除失败（非致命）:', e);
    }
    // 2b. 统一线程是 global 范围共享的，只删这个会话里每条消息的完整 msg_key。
    const sessionMessages = stateRef.current.sessions.find((sess) => sess.id === sessionId)?.messages
      ?? (stateRef.current.currentSessionId === sessionId ? stateRef.current.messages : []);
    const threadMsgKeys = sessionMessages
      .map((m) => `global|::${m.id}`)
      .filter((key) => key !== 'global|::');
    if (globalThreadId !== null && threadMsgKeys.length > 0) {
      try {
        await chatThreads.deleteMessagesByKeys(globalThreadId, threadMsgKeys);
      } catch (e) {
        console.warn('[GlobalAIAssistant] 统一线程消息删除失败（非致命）:', e);
      }
    }
    // 3. 删除前端 localStorage
    setState((s) => {
      const updatedSessions = s.sessions.filter(sess => sess.id !== sessionId);
      saveSessions(updatedSessions);

      // 如果删除的是当前会话，清空消息
      if (s.currentSessionId === sessionId) {
        localStorage.removeItem(CURRENT_SESSION_KEY);
        return {
          ...s,
          sessions: updatedSessions,
          messages: [],
          currentSessionId: null,
          replyDraft: null,
        };
      }

      return { ...s, sessions: updatedSessions };
    });
  }, []);

  /* ---------- 单条消息操作 ---------- */

  /* ---------- T-458：复制 ----------
     用户原话「复制消息无法完整复制」。旧实现有两处硬伤，都在这一版修掉：
       ① 回退分支不看 execCommand 的返回值，剪贴板里还是上一份内容，界面照样报「已复制」→
          用户粘贴出来是残缺的旧文本；
       ② 只复制 msg.content 的**原串**（这点原本是对的，别再改成读 DOM 文本——CSS 截断会传染到剪贴板）。
     现在：文本由 copyTextOf 取（逐字原文），写入由 writeClipboardText 做（API→回退），
     成败如实反馈。 */
  const handleCopyMessage = useCallback(async (msg: Message) => {
    const text = copyTextOf(msg);
    const ok = await writeClipboardText(text);
    if (ok) antdMessage.success(COPY_MSG_DONE);
    else antdMessage.error(COPY_MSG_FAILED);
  }, []);

  /** 整段会话复制：与消息级复制共用同一个纯函数（逐条拼接，正文不改） */
  const handleCopyConversation = useCallback(async () => {
    const list = stateRef.current.messages.filter((m) => m.role !== 'system');
    if (list.length === 0) {
      antdMessage.warning(COPY_ALL_EMPTY);
      return;
    }
    const ok = await writeClipboardText(copyConversationText(list));
    if (ok) antdMessage.success(copyAllDone(list.length));
    else antdMessage.error(COPY_MSG_FAILED);
  }, []);

  /**
   * 重新读取当前会话（点 ↻ 刷新）。
   * 不做「清空重来」：先读磁盘/本地存档里这一段，把它合进状态；已经有更新的内存版本时不覆盖，
   * 只给一句回执。流式期间禁用（否则会和正在写入的这一轮抢同一条消息）。
   */
  const handleRefreshSession = useCallback(async () => {
    if (stateRef.current.isStreaming) return;
    const sessionId = stateRef.current.currentSessionId;
    if (!sessionId) {
      antdMessage.info(SESSION_REFRESH_EMPTY);
      return;
    }
    let restored: ChatSession | null = null;
    // 先问「这段会话在磁盘上有没有归档」：只在本地存在的会话直接去取会得到「归档不存在」，
    // 那是噪音不是故障，用户不该看到它。
    let archivedHere = false;
    try {
      const listed: any = await chatApi.listArchivedSessions(currentNovelIdRef.current);
      const items = listed?.data ?? listed;
      const arr: any[] = Array.isArray(items) ? items : Array.isArray(items?.sessions) ? items.sessions : [];
      archivedHere = arr.some((x) => x && (x.session_id === sessionId || x.id === sessionId));
    } catch (e: any) {
      console.warn('[GlobalAIAssistant] 读取归档索引失败（改用本地存档）:', e?.message);
    }
    if (archivedHere) try {
      const disk: any = await chatApi.loadArchivedSession(sessionId, currentNovelIdRef.current);
      const full = disk?.data ?? disk;
      const msgs = Array.isArray(full?.messages) ? (full.messages as Message[]) : null;
      if (msgs && msgs.length > 0) {
        restored = {
          id: sessionId,
          title: full?.title || '',
          messages: msgs,
          createdAt: full?.created_at || msgs[0]?.timestamp || new Date().toISOString(),
          updatedAt: full?.updated_at || msgs[msgs.length - 1]?.timestamp || new Date().toISOString(),
        } as ChatSession;
      }
    } catch (e: any) {
      console.warn('[GlobalAIAssistant] 读取会话存档失败（改用本地存档）:', e?.message);
    }
    if (!restored) {
      const local = loadSessions().find((s) => s.id === sessionId) || null;
      if (local && local.messages.length > 0) restored = local;
    }
    if (!restored || restored.messages.length === 0) {
      antdMessage.info(SESSION_REFRESH_EMPTY);
      return;
    }
    const next = restored;
    setState((s) => {
      // 内存里已经有更长的版本（这期间又追加了新消息）就不回退
      if (s.messages.length > next.messages.length) return s;
      return { ...s, messages: next.messages };
    });
    antdMessage.success(SESSION_REFRESH_DONE);
  }, []);

  // 删除单条消息：用户消息连带删除紧随其后的助手消息
  const handleDeleteMessage = useCallback((msgId: string) => {
    setState((s) => {
      const idx = s.messages.findIndex((m) => m.id === msgId);
      if (idx === -1) return s;
      const msg = s.messages[idx];
      const deleteIds = new Set<string>([msgId]);
      // 如果删除的是用户消息，连带删除紧随其后的助手消息（一问一答对偶）
      if (msg.role === 'user') {
        const nextMsg = s.messages[idx + 1];
        if (nextMsg && nextMsg.role === 'assistant') {
          deleteIds.add(nextMsg.id);
        }
      }
      const updated = s.messages.filter((m) => !deleteIds.has(m.id));
      return { ...s, ...saveSessionInState(s, updated) };
    });
  }, []);

  /* ===== 就地编辑（T-357）=====
     点铅笔 → 这条用户消息气泡内变输入框（预填原文、光标落末尾）；
     Enter /「保存并重新发送」→ 用新文字替换这条消息、移除它之后的所有回复、自动重发；
     Shift+Enter 换行；Esc /「取消」→ 一切不动。 */
  const handleStartEditMessage = useCallback((msgId: string) => {
    const cur = stateRef.current;
    // 流式中不许编辑：这一轮还在写，改了会和在途事件抢同一条消息
    if (cur.isStreaming) return;
    const target = cur.messages.find((m) => m.id === msgId);
    if (!target || target.role !== 'user') return;
    const next = { id: msgId, draft: target.content };
    editingMessageRef.current = next;
    setEditingMessage(next);
  }, []);

  const handleEditDraftChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const cur = editingMessageRef.current;
    if (!cur) return;
    const next = { ...cur, draft: e.target.value };
    editingMessageRef.current = next;
    setEditingMessage(next);
  }, []);

  const handleCancelEditMessage = useCallback(() => {
    editingMessageRef.current = null;
    setEditingMessage(null);
  }, []);

  const handleSaveEditMessage = useCallback(() => {
    const editing = editingMessageRef.current;
    if (!editing) return;
    const cur = stateRef.current;
    if (cur.isStreaming) return;
    const idx = cur.messages.findIndex((m) => m.id === editing.id);
    if (idx === -1) {
      handleCancelEditMessage();
      return;
    }
    const targetUser = cur.messages[idx];
    const nextText = editing.draft.trim();
    if (!nextText) {
      antdMessage.warning(AI_MSG_EDIT_EMPTY);
      return;
    }
    if (nextText === String(targetUser?.content ?? '').trim()) {
      // 没有实际修改：只退出编辑态，不删除后续回答、不重新执行有副作用的工具。
      handleCancelEditMessage();
      return;
    }
    handleCancelEditMessage();
    // 防御性中止：正常路径编辑态已经挡住流式
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    // 只把「这条之前」的历史交出去：改完的正文由 sendMessage 作为新一轮用户消息落位，
    // 这条之后的所有回复（旧上下文的产物）随之整段作废 —— 这就是「移除后续回复 + 重发」
    // P1-3: 归档旧提问与回答版本到 alternatives 池中
    const userPool = targetUser.alternatives || [targetUser.content];
    const newUserPool = userPool.includes(nextText) ? userPool : [...userPool, nextText];
    const newAltIdx = newUserPool.indexOf(nextText);
    cur.messages[idx].alternatives = newUserPool;
    cur.messages[idx].alternativeIndex = newAltIdx;

    const baseMessages = cur.messages.slice(0, idx);
    void sendMessage(nextText, undefined, { baseMessages, userMessageId: editing.id });
  }, [handleCancelEditMessage, sendMessage]);

  const handleEditKeyDown = useCallback((e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      // 输入法组字中的 Enter 是「选词」，不是「保存」
      if (e.nativeEvent.isComposing || (e.nativeEvent as unknown as { keyCode?: number }).keyCode === 229) return;
      e.preventDefault();
      handleSaveEditMessage();
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      handleCancelEditMessage();
    }
  }, [handleSaveEditMessage, handleCancelEditMessage]);

  // 编辑框挂上后立刻聚焦，光标落在原文末尾
  useEffect(() => {
    if (!editingMsgId) return;
    const el = editTextareaRef.current;
    if (!el) return;
    el.focus();
    const end = el.value.length;
    el.setSelectionRange(end, end);
  }, [editingMsgId]);

  // 重新生成：保留旧回答到 alternatives，生成新回答，不回填输入框
  const handleRegenerate = useCallback(async (assistantMsgId: string) => {
    const cur = stateRef.current;
    if (cur.isStreaming) return;
    // 中止任何在途流（防御性，避免旧流残留导致状态错乱）
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    const msgIdx = cur.messages.findIndex((m) => m.id === assistantMsgId);
    if (msgIdx === -1) return;
    const assistantMsg = cur.messages[msgIdx];
    if (assistantMsg.role !== 'assistant') return;

    // 找到此助手消息之前的最后一条用户消息
    let userIdx = -1;
    for (let i = msgIdx - 1; i >= 0; i--) {
      if (cur.messages[i].role === 'user') { userIdx = i; break; }
    }
    if (userIdx === -1) return;
    const userMsg = cur.messages[userIdx];

    // 保留用户消息及之前的所有消息，加上新的 assistant 占位
    const preserved = cur.messages.slice(0, userIdx + 1);
    // 池模型：归一旧消息的版本池（旧编码自愈），新版本流式完成后由下方落位逻辑追加到池尾
    const regenPool = normalizeAlternativeVersions(assistantMsg).pool;
    const newAssistantMsg: Message = {
      id: uuidv4(),
      role: 'assistant',
      content: '',
      timestamp: new Date().toISOString(),
      status: 'streaming',
      // T-430：引擎还没起来 ⇒ 首字前显示「正在启动 AI 引擎…」
      engineReady: false,
      alternatives: [...regenPool],
      alternativeIndex: regenPool.length, // 新版本将占据的池尾位置
    };
    messageStartTimeRef.current.set(newAssistantMsg.id, Date.now());
    const chatSessionId = cur.currentSessionId || newChatSessionId(draftSessionRef.current, null, () => uuidv4());
    const abortController = new AbortController();
    abortControllerRef.current = abortController;
    pendingTurnMsgIdsRef.current.add(newAssistantMsg.id);

    const newMessages = [...preserved, newAssistantMsg];
    setState((s) => ({
      ...s,
      ...saveSessionInState(s, newMessages),
      isStreaming: true,
      inputText: '',
      showSlashMenu: false,
      replyDraft: null,
      attachments: [],
      contextAnchors: [],
    }));

    // 构建历史（与重试最新保持一致：注入 System Prompt、剥离旧上下文前缀、末条 user 重建上下文感知）
    const stripContextPrefix = (t: string): string => t.replace(/^【(?:系统感知环境|工作区环境参考|当前工作区感知)[^]*?(?:【用户指令】|根据上述上下文，请回答用户的指令：)\s*/s, '');
    const contextAwareForRegen = buildContextAwarePrompt(userMsg.content.trim());
    const regenHistoryBase = preserved
      .filter((m) => m.role !== 'system' && m.content.trim() !== '')
      .slice(-20);
    await ensureAssistantMethodBlock();
    if (abortController.signal.aborted) return;
    reportAssistantMethodUsage();  // 发出去了才算"用上过一次"
    const historyForApi: Array<{ role: string; content: string }> = [
      { role: 'system', content: buildAssistantSystemPrompt() },
      ...regenHistoryBase.map((m, idx, arr) => {
        if (m.role === 'user' && idx === arr.length - 1) {
          return { role: m.role, content: contextAwareForRegen };
        }
        return { role: m.role, content: stripContextPrefix(m.content) };
      }),
    ];

    let accumulatedContent = '';
    let streamToolDecision: ToolDecisionInfo | null = null;
    let streamSources: ChatSource[] = [];
    let streamUsage: ChatUsage | null = null;
    // Answer Integrity V1：本轮门禁决策（FAIL 时 finalize 不得提交原文）
    let streamQualityGate: QualityGateInfo | null = null;
    let streamUserQuestions: ChatUserQuestion[] | null = null;
    /** 本轮提问的 callId：用于判断这张卡是否已在流式中被作者答过 */
    let streamQuestionCallId = '';
    let streamTtftMs: number | null = null;
    let streamProtocolGuard: ProtocolGuardInfo | null = null;
    // T-395：本轮实测用时（秒），只来自 done 事件；停止/失败保持 null ⇒ 不显示用时
    let streamTurnElapsed: number | null = null;
    // T-390：本轮是否真的调用过工具（决定「未验证」标记）
    let regenHasToolActivity = false;
      // C-12：重新生成那一轮同样带引用回查结论
      let regenCitations: CitationReport | null = null;
      // C-13：重新生成那一轮同样优先读后端字段（null = 后端没给 ⇒ 回落本地判定）
      let regenUnverifiedClaims: boolean | null = null;
      let regenToolCalls: number | null = null;

    try {
      const chatModel = resolveChatModel();
      const inFormalNovelScope =
        !aiContextDetached &&
        (location.pathname.startsWith('/chapters/') || location.pathname.startsWith('/books/'));
      const chatOptions = {
        ...(inFormalNovelScope && currentNovel?.id ? { novelId: Number(currentNovel.id) } : {}),
        // 记忆归属：孵化上下文带 project id，后端按 project:<id> 隔离；
        // 熔炼轮 fusionSessionId 优先（后端判定），此处照带不冲突
        ...((() => {
          const ctx = useAIContextStore.getState();
          return !ctx.detached && ctx.activeContext?.scope === 'incubation' && ctx.activeContext.targetId
            ? { incubationProjectId: ctx.activeContext.targetId }
            : {};
        })()),
        // P1 会话收编：带上当前会话键，后端把本轮对话写入 SQLite（旁路）
        sessionId: chatSessionId,
        signal: abortController.signal,
        ...(chatModel ? { modelId: chatModel.id } : {}),
        webSearch: webSearchPayload(webSearchMode),
        leaderMode,
        authorRules: authorRulesPayload(authorRulesMode),
        // 认知 L4：记忆召回 / 工作台契约走两态开关（默认开；在「本轮上下文」里可关）
        memoryRecall: useSettingsStore.getState().aiMemoryRecallEnabled !== false,
        workbenchContract: useSettingsStore.getState().aiWorkbenchContractEnabled !== false,
      };

      // 多模态路由：从用户消息检测意图
      const retryMode = detectIntentAndRoute(userMsg.content.trim());
      if (retryMode === 'image' || retryMode === 'video') {
        const settingsState = useSettingsStore.getState();
        const cap = retryMode === 'image' ? 'image' : 'video';
        const candidates = settingsState.models.filter(m => m.capabilities?.includes(cap));
        const targetModel = candidates.length > 0 ? candidates[0] : settingsState.getCurrentModel();
        if (!targetModel) {
          const durNoModel = messageStartTimeRef.current.get(newAssistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(newAssistantMsg.id) as number) : undefined;
          if (durNoModel !== undefined) messageStartTimeRef.current.delete(newAssistantMsg.id);
          setState((s) => {
            const updated = s.messages.map((m) => m.id === newAssistantMsg.id ? { ...m, content: '⚠️ 未找到可用的生成模型', status: 'done' as const, ...(durNoModel !== undefined ? { durationMs: durNoModel } : {}) } : m);
            const sess = saveSessionInState(s, updated);
            return { ...s, ...sess, messages: updated, isStreaming: false };
          });
          return;
        }
        try {
          const firstKey = (targetModel.apiKeys || []).find(k => k.enabled !== false);
          const baseParams = {
            prompt: userMsg.content.trim(),
            provider: targetModel.provider,
            modelId: targetModel.model,
            baseUrl: targetModel.baseUrl || '',
            ...(targetModel.apiKey ? { apiKey: targetModel.apiKey } : {}),
            ...(firstKey?.keyId ? { keyId: firstKey.keyId } : {}),
          };
          if (retryMode === 'image') {
            const imgParams = (targetModel as any).imageParams || {};
            const resp = await aiApi.generateImage({ ...baseParams, width: imgParams.width || 1024, height: imgParams.height || 1024, steps: imgParams.steps, guidanceScale: imgParams.guidanceScale, seed: imgParams.seed, negativePrompt: imgParams.negativePrompt });
            const result = (resp as any)?.data ?? resp;
            if (result?.imageBase64) updateAssistantMessage(newAssistantMsg.id, `![生成图片](data:image/png;base64,${result.imageBase64})`);
            else if (result?.imageUrl) updateAssistantMessage(newAssistantMsg.id, `![生成图片](${result.imageUrl})`);
            else updateAssistantMessage(newAssistantMsg.id, '⚠️ 生图未返回结果');
          } else {
            const vidParams = (targetModel as any).videoParams || {};
            const resp = await aiApi.generateVideo({ ...baseParams, fps: vidParams.fps || 16, frames: vidParams.frames || 81, width: vidParams.width || 832, height: vidParams.height || 480 });
            const result = (resp as any)?.data ?? resp;
            if (result?.videoUrl) updateAssistantMessage(newAssistantMsg.id, `![生成视频](${result.videoUrl})`);
            else if (result?.videoBase64) updateAssistantMessage(newAssistantMsg.id, `视频已生成（base64），格式: ${result.format || 'mp4'}`);
            else updateAssistantMessage(newAssistantMsg.id, '⚠️ 视频生成未返回结果');
          }
        } catch (err: any) {
          updateAssistantMessage(newAssistantMsg.id, `⚠️ ${err?.response?.data?.detail || err?.message || '生成失败'}`);
        } finally {
          const durRegenMedia = messageStartTimeRef.current.get(newAssistantMsg.id) ? Date.now() - (messageStartTimeRef.current.get(newAssistantMsg.id) as number) : undefined;
          if (durRegenMedia !== undefined) messageStartTimeRef.current.delete(newAssistantMsg.id);
          setState((s) => {
            const updated = s.messages.map((m) => m.id === newAssistantMsg.id ? { ...m, status: 'done' as const, ...(durRegenMedia !== undefined ? { durationMs: durRegenMedia } : {}) } : m);
            const sess = saveSessionInState(s, updated);
            return { ...s, ...sess, messages: updated, isStreaming: false };
          });
        }
        return;
      }

      let streamAborted = false;
      await new Promise<void>((resolve, reject) => {
        aiChatStream(historyForApi, chatOptions, {
          onChunk: (accumulated: string) => { accumulatedContent = accumulated; updateAssistantMessage(newAssistantMsg.id, accumulatedContent); },
          onThinking: (thinking: string) => { const cleaned = cleanThinkingText(thinking); scheduleStreamPatch(newAssistantMsg.id, { thinking: cleaned }); },
          onTimeline: (tl: MessageTimelineItem[]) => { setState((s) => ({ ...s, messages: s.messages.map((m) => m.id === newAssistantMsg.id ? { ...m, timeline: tl } : m) })); },
          // T-430：引擎起来了 ⇒ 首字前那行从「正在启动 AI 引擎…」换成「引擎已就绪，等待模型…」
          onEngineReady: () => { setState((s) => ({ ...s, messages: s.messages.map((m) => m.id === newAssistantMsg.id ? { ...m, engineReady: true } : m) })); },
          onToolDecision: (td: ToolDecisionInfo) => { streamToolDecision = td; setState((s) => ({ ...s, messages: s.messages.map((m) => m.id === newAssistantMsg.id ? { ...m, toolDecision: td } : m) })); },
          onSources: (src: ChatSource[]) => { streamSources = src; setState((s) => ({ ...s, messages: s.messages.map((m) => m.id === newAssistantMsg.id ? { ...m, sources: src } : m) })); },
          onContextManifest: (manifest: ChatContextManifest) => setLastContextManifest(manifest),
          onPresented: onPresentedArtifacts,
          onToolProgress: (progress: ToolProgressEvent) => {
            if (progress.tool === 'llm') return;
            onToolProgressShared(progress);
            setState((s) => ({
              ...s,
              messages: s.messages.map((m) => {
                if (m.id !== newAssistantMsg.id) return m;
                const updatedTools = mergeToolProgress(m.toolCalls, progress);
                const isRunning = progress.status === 'starting' || progress.status === 'running' || progress.status === 'searching';
                const toolProgress = isRunning
                  ? { tool: progress.tool, status: progress.status, message: progress.message, timestamp: Date.now() }
                  : undefined;
                const newStatus = isRunning ? 'tool-running' as const : 'streaming' as const;
                return { ...m, toolCalls: updatedTools, toolProgress, status: newStatus };
              }),
            }));
          },
          onDone: (usage?: ChatUsage | null, _finalData?: any) => { streamUsage = usage || null; if (_finalData?.aborted) streamAborted = true; if (_finalData?.hasToolActivity) regenHasToolActivity = true; if (_finalData?.qualityGate) streamQualityGate = _finalData.qualityGate; if (_finalData?.userQuestions) streamUserQuestions = _finalData.userQuestions; if (typeof _finalData?.ttftMs === 'number') streamTtftMs = _finalData.ttftMs; if (!_finalData?.aborted && typeof _finalData?.elapsedSeconds === 'number') streamTurnElapsed = _finalData.elapsedSeconds; if (_finalData?.protocolGuard) streamProtocolGuard = _finalData.protocolGuard; if (_finalData?.citations) regenCitations = _finalData.citations; if (typeof _finalData?.unverifiedClaims === 'boolean') regenUnverifiedClaims = _finalData.unverifiedClaims; if (typeof _finalData?.toolCalls === 'number') regenToolCalls = _finalData.toolCalls; resolve(); },
          onError: (err: string) => { reject(new Error(err)); },
        });
      });

      const finalContentRegen = accumulatedContent || (streamAborted ? '⚠️ 生成已取消' : '');
      // Answer Integrity V1：按门禁决策提交，FAIL 阻止原文入库
      const usageWithTtft2 = streamTtftMs != null ? { ...(streamUsage || {} as ChatUsage), ttftMs: streamTtftMs } : streamUsage;
      finalizeMessage(newAssistantMsg.id, finalContentRegen, usageWithTtft2 || undefined, streamSources.length > 0 ? streamSources : undefined, streamToolDecision || undefined, streamQualityGate, (streamQuestionCallId && answeredQuestionCallIdsRef.current.has(streamQuestionCallId) ? null : streamUserQuestions), streamProtocolGuard, regenHasToolActivity, streamTurnElapsed ?? undefined, regenCitations, regenUnverifiedClaims, regenToolCalls, abortController);
      // 新版本落位：把最终内容追加进版本池池尾，保持「池含全部版本」不变式。
      // 失败/取消文案不入池（那不是模型给出的版本，finalizeAsError 路径同理直接跳过）。
      if (finalContentRegen && finalContentRegen !== '⚠️ 生成已取消') {
        setState((s) => {
          const updated = s.messages.map((m) => {
            if (m.id !== newAssistantMsg.id) return m;
            const alts = m.alternatives || [];
            if (alts.includes(m.content)) return m; // 幂等：已在池中
            return { ...m, alternatives: [...alts, m.content], alternativeIndex: alts.length };
          });
          return { ...s, ...saveSessionInState(s, updated) };
        });
      }
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        const abortContent = accumulatedContent || '⚠️ 生成已取消';
        finalizeMessage(newAssistantMsg.id, abortContent, undefined, undefined, undefined, null, null, null, regenHasToolActivity);
      } else {
        finalizeAsError(newAssistantMsg.id, err, abortController, err?.failure);
      }
    }
  }, [state.isStreaming, state.messages, currentNovel, resolveChatModel, aiMode, saveSessionInState, updateAssistantMessage, finalizeMessage]);

  // 切换 alternative 版本。池模型：alternatives 恒含全部版本（含正在显示的 content），
  // 切换只改 content + alternativeIndex，谁都不被挤掉——旧实现算出的 newAlternatives
  // 是死变量，当前显示的版本第一次切换就永久丢失。
  // P1-3: 切换用户提问的多分支版本，联动更新关联的 assistant 回答
  const handleSwitchUserAlternative = useCallback((msgId: string, direction: 'prev' | 'next') => {
    setState((s) => {
      const msgIdx = s.messages.findIndex((m) => m.id === msgId);
      if (msgIdx === -1) return s;
      const userMsg = s.messages[msgIdx];
      const pool = userMsg.alternatives || [userMsg.content];
      if (pool.length < 2) return s;
      const curIdx = userMsg.alternativeIndex ?? (pool.indexOf(userMsg.content) >= 0 ? pool.indexOf(userMsg.content) : 0);
      const newIdx = direction === 'next'
        ? (curIdx + 1) % pool.length
        : (curIdx - 1 + pool.length) % pool.length;

      const updated = s.messages.map((m, i) => {
        if (i === msgIdx) {
          return { ...m, content: pool[newIdx], alternatives: pool, alternativeIndex: newIdx };
        }
        if (i === msgIdx + 1 && m.role === 'assistant' && (m.alternatives?.length || 0) > newIdx) {
          return { ...m, content: m.alternatives![newIdx], alternativeIndex: newIdx };
        }
        return m;
      });
      return { ...s, ...saveSessionInState(s, updated) };
    });
  }, [saveSessionInState]);

  const handleSwitchAlternative = useCallback((msgId: string, direction: 'prev' | 'next') => {
    setState((s) => {
      const msg = s.messages.find((m) => m.id === msgId);
      if (!msg) return s;
      const { pool, idx } = normalizeAlternativeVersions(msg);
      if (pool.length < 2) return s;
      const newIdx = direction === 'next'
        ? (idx + 1) % pool.length
        : (idx - 1 + pool.length) % pool.length;
      const updated = s.messages.map((m) => m.id === msgId
        ? { ...m, content: pool[newIdx], alternatives: pool, alternativeIndex: newIdx }
        : m);
      // 切换结果立即落盘：否则刷新后回到切换前的版本，用户以为切换没生效
      return { ...s, ...saveSessionInState(s, updated) };
    });
  }, []);

  // 重试：仅删除最后一条助手消息，保留用户消息，基于已有上下文重新生成回复
  const handleRetryLastMessage = useCallback(async () => {
    const cur = stateRef.current;
    if (cur.isStreaming) return;
    // 从后往前找到最后一条 user 消息（使用 stateRef 避免闭包 stale）
    const lastUserIdx = [...cur.messages].reverse().findIndex((m) => m.role === 'user');
    if (lastUserIdx === -1) return;
    const realIdx = cur.messages.length - 1 - lastUserIdx;
    const lastUserMsg = cur.messages[realIdx];

    // 保留用户消息及之前的所有消息，仅删除用户消息之后的 assistant/system 消息
    const preserved = cur.messages.filter((m, i) => {
      if (i > realIdx && (m.role === 'assistant' || m.role === 'system')) return false;
      return true;
    });

    // 创建新的 assistant 占位消息
    const assistantMsg: Message = {
      id: uuidv4(),
      role: 'assistant',
      content: '',
      timestamp: new Date().toISOString(),
      status: 'streaming',
      // T-430：引擎还没起来（首字前那十多秒是冷启动），界面据此说「正在启动 AI 引擎…」
      engineReady: false,
    };
    messageStartTimeRef.current.set(assistantMsg.id, Date.now());
    const chatSessionId = cur.currentSessionId || newChatSessionId(draftSessionRef.current, null, () => uuidv4());
    const abortController = new AbortController();
    abortControllerRef.current = abortController;
    pendingTurnMsgIdsRef.current.add(assistantMsg.id);
    const newMessages = [...preserved, assistantMsg];

    setState((s) => ({
      ...s,
      ...saveSessionInState(s, newMessages),
      isStreaming: true,
    }));

    // 构建上下文感知的用户消息（复用 sendMessage 中的逻辑）
    const contextAwareContent = buildContextAwarePrompt(lastUserMsg.content.trim());

    const stripContextPrefix = (text: string): string => {
      return text.replace(/^【(?:系统感知环境|工作区环境参考|当前工作区感知)[^]*?(?:【用户指令】|根据上述上下文，请回答用户的指令：)\s*/s, '');
    };

    const conversationHistory = newMessages
      .filter((m) => m.role !== 'system' && m.content.trim() !== '')
      .slice(-20);

    await ensureAssistantMethodBlock();
    if (abortController.signal.aborted) return;
    reportAssistantMethodUsage();  // 发出去了才算"用上过一次"
    const historyForApi: Array<{ role: string; content: string }> = [
      { role: 'system', content: buildAssistantSystemPrompt() },
      ...conversationHistory.map((m, index, arr) => {
        if (m.role === 'user' && index === arr.length - 1) {
          return { role: m.role, content: contextAwareContent };
        }
        return { role: m.role, content: stripContextPrefix(m.content) };
      }),
    ];

    let accumulatedContent = '';
    let accumulatedThinking = '';
    let streamToolDecision: ToolDecisionInfo | null = null;
    let streamSources: ChatSource[] = [];
    // C-12：本轮引用回查结论（后端 done.citations）。拿不到就是 null ⇒ 不显示那一行
    let streamCitations: CitationReport | null = null;
    // C-13：后端 done 的本轮证据（unverified_claims / tool_calls）。null = 后端没给 ⇒ 回落本地判定
    let streamUnverifiedClaims: boolean | null = null;
    let streamToolCalls: number | null = null;
    let streamUsage: ChatUsage | null = null;
    // Answer Integrity V1：本轮门禁决策（FAIL 时 finalize 不得提交原文）
    let streamQualityGate: QualityGateInfo | null = null;
    let streamUserQuestions: ChatUserQuestion[] | null = null;
    /** 本轮提问的 callId：用于判断这张卡是否已在流式中被作者答过 */
    let streamQuestionCallId = '';
    let streamTtftMs: number | null = null;
    let streamProtocolGuard: ProtocolGuardInfo | null = null;
    // T-395：本轮实测用时（秒），只来自 done 事件；停止/失败保持 null ⇒ 不显示用时
    let streamTurnElapsed: number | null = null;
    // T-117 修正：catch 的收尾分支要用这个标志，必须声明在 try 之外
    let streamHasToolActivity = false;

    try {
      const chatModel = resolveChatModel();
      const inFormalNovelScope =
        !aiContextDetached &&
        (location.pathname.startsWith('/chapters/') || location.pathname.startsWith('/books/'));
      const chatOptions = {
        ...(inFormalNovelScope && currentNovel?.id ? { novelId: Number(currentNovel.id) } : {}),
        // 记忆归属：孵化上下文带 project id，后端按 project:<id> 隔离；
        // 熔炼轮 fusionSessionId 优先（后端判定），此处照带不冲突
        ...((() => {
          const ctx = useAIContextStore.getState();
          return !ctx.detached && ctx.activeContext?.scope === 'incubation' && ctx.activeContext.targetId
            ? { incubationProjectId: ctx.activeContext.targetId }
            : {};
        })()),
        // P1 会话收编：带上当前会话键，后端把本轮对话写入 SQLite（旁路）
        sessionId: chatSessionId,
        signal: abortController.signal,
        ...(chatModel ? { modelId: chatModel.id } : {}),
        webSearch: webSearchPayload(webSearchMode),
        leaderMode,
        authorRules: authorRulesPayload(authorRulesMode),
        // 认知 L4：记忆召回 / 工作台契约走两态开关（默认开；在「本轮上下文」里可关）
        memoryRecall: useSettingsStore.getState().aiMemoryRecallEnabled !== false,
        workbenchContract: useSettingsStore.getState().aiWorkbenchContractEnabled !== false,
      };

      // 使用 aiChatStream 进行真正的流式传输
      let streamAborted = false;
      await new Promise<void>((resolve, reject) => {
        aiChatStream(
          historyForApi,
          chatOptions,
          {
            onChunk: (accumulated: string) => {
              accumulatedContent = stripToolProtocolArtifacts(accumulated);
              updateAssistantMessage(assistantMsg.id, accumulatedContent);
            },
            // P0-3：DSH 阻塞式提问——立刻显示卡片，本轮继续等回答
            onUserQuestion: (questions, callId, chatSessionId?: string) => {
              if (!questions.length) return;
              streamQuestionCallId = String(callId || '');
              setLiveQuestion({ questions, callId, sessionId: chatSessionId });
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, userQuestions: questions } : m
                ),
              }));
            },
            onThinking: (thinking: string) => {
              accumulatedThinking = cleanThinkingText(thinking);
              scheduleStreamPatch(assistantMsg.id, { thinking: accumulatedThinking });
            },
            onTimeline: (tl: MessageTimelineItem[]) => {
              scheduleStreamPatch(assistantMsg.id, { timeline: tl });
            },
            // T-430：引擎起来了（后端 session 帧）⇒ 首字前那行从「正在启动」换成「等待模型」
            onEngineReady: () => {
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, engineReady: true } : m
                ),
              }));
            },
            onToolDecision: (td: ToolDecisionInfo) => {
              streamToolDecision = td;
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, toolDecision: td } : m
                ),
              }));
            },
            onSources: (srcs: ChatSource[]) => {
              streamSources = srcs;
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) =>
                  m.id === assistantMsg.id ? { ...m, sources: srcs } : m
                ),
              }));
            },
            onContextManifest: (manifest: ChatContextManifest) => {
              setLastContextManifest(manifest);
              setContextManifestOwner({ sessionId: chatSessionId, messageId: assistantMsg.id });
            },
            onPresented: onPresentedArtifacts,
            // P0-7：内核 todo/goal/schedule 的真实状态投影（三个流式入口共用）
            onTodo: onTodoEvent,
            onGoal: onGoalEvent,
            onSchedule: onScheduleEvent,
            onSubagentStarted,
            onSubagentFinished,
            onWorkflow: onWorkflowEvent,
            onJob: onJobEvent,
            onToolProgress: (progress: ToolProgressEvent) => {
              if (progress.tool === 'llm') return;
              onToolProgressShared(progress);
              setState((s) => ({
                ...s,
                messages: s.messages.map((m) => {
                  if (m.id !== assistantMsg.id) return m;
                  const updatedTools = mergeToolProgress(m.toolCalls, progress);
                  const isRunning = progress.status === 'starting' || progress.status === 'running' || progress.status === 'searching';
                  const toolProgress = isRunning
                    ? { tool: progress.tool, status: progress.status, message: progress.message, timestamp: Date.now() }
                    : undefined;
                  const newStatus = isRunning ? 'tool-running' as const : 'streaming' as const;
                  return { ...m, toolCalls: updatedTools, toolProgress, status: newStatus };
                }),
              }));
              // 技能被 AI 修改后，自动打开面板让作者确认（面板会避开 AI 侧栏）。
              if ((progress.tool === 'skill_update' || progress.tool === 'skill.update') && (progress.status === 'success' || progress.status === 'done')) {
                const argSid = (progress.arguments as any)?.skill_id;
                let sid = typeof argSid === 'string' ? argSid : '';
                if (!sid && progress.result) {
                  try {
                    const parsed = JSON.parse(progress.result);
                    sid = parsed?.skill_id || parsed?.data?.skill_id || '';
                  } catch { /* result 可能不是 JSON，忽略 */ }
                }
                if (sid) openSkillPanel([sid], sid, 'AI 已修改技能，请确认');
              }
            },
            onDone: (usage, finalData) => {
              // 提问可能在本轮收尾后仍等待回答（headless/超时降级都见过）：
              // 不在 done 清空实时卡片，交给「回答」或「停止生成」清。
              streamUsage = usage;
              if (finalData?.aborted) streamAborted = true;
              if (finalData?.thinking) accumulatedThinking = finalData.thinking;
              if (finalData?.toolDecision) streamToolDecision = finalData.toolDecision;
              if (finalData?.sources) streamSources = finalData.sources;
              if (finalData?.citations) streamCitations = finalData.citations;
              // C-13：后端给了就是唯一真源（false 也算给了）
              if (typeof finalData?.unverifiedClaims === 'boolean') streamUnverifiedClaims = finalData.unverifiedClaims;
              if (typeof finalData?.toolCalls === 'number') streamToolCalls = finalData.toolCalls;
              if (finalData?.hasToolActivity) streamHasToolActivity = true;
              // Answer Integrity V1：记录门禁决策，finalize 时决定是否提交原文
              if (finalData?.qualityGate) streamQualityGate = finalData.qualityGate;
              if (finalData?.userQuestions) streamUserQuestions = finalData.userQuestions;
              if (typeof finalData?.ttftMs === 'number') streamTtftMs = finalData.ttftMs;
              // T-395：轮级用时取后端 done 的实测值；停止（aborted）不给用时
              if (!finalData?.aborted && typeof finalData?.elapsedSeconds === 'number') {
                streamTurnElapsed = finalData.elapsedSeconds;
              }
              if (finalData?.protocolGuard) streamProtocolGuard = finalData.protocolGuard;
              resolve();
            },
            onError: (error: string, failure?: ChatFailureDetails) => {
              const wrapped = new Error(error) as Error & { failure?: ChatFailureDetails };
              wrapped.failure = failure;
              reject(wrapped);
            },
          },
        );
      });

      // 被中止（停止生成/回退/卸载）时跳过 Critic 闭环，直接完成
      // P0-A：搜索/工具调用结果不做 Critic 重写，避免触发非流式 /api/ai/chat 二次请求
      const tdInfo2 = streamToolDecision as ToolDecisionInfo | null;
      const usedTools2 = streamHasToolActivity || (tdInfo2 != null && tdInfo2.mode !== 'NO_TOOL');
      if (!streamAborted && !usedTools2) {
      // Critic 闭环
      let criticResult = ruleBasedCritic(accumulatedContent);
      let retryCount = 0;
      while (!criticResult.passed && retryCount < 2) {
        const critiqueMessages: Array<{ role: string; content: string }> = [
          ...historyForApi,
          { role: 'assistant', content: accumulatedContent },
          { role: 'user', content: `你的上一条回复存在以下问题：\n${criticResult.issues.map((i: string) => `• ${i}`).join('\n')}\n\n请重新回复，确保：\n1. 去除所有夸张修饰词\n2. 保持冷静理性的编辑语气\n3. 用具体分析替代空洞赞美` },
        ];
        const retryRes = await withTimeout(
          aiChatWithUsage(critiqueMessages, chatOptions),
          120_000,
          'AI 对话（Critic 重写）',
        );
        accumulatedContent = retryRes.content;
        if (retryRes.usage) {
          streamUsage = streamUsage ? {
            promptTokens: streamUsage.promptTokens + retryRes.usage.promptTokens,
            completionTokens: streamUsage.completionTokens + retryRes.usage.completionTokens,
            cachedTokens: streamUsage.cachedTokens + retryRes.usage.cachedTokens,
            totalTokens: streamUsage.totalTokens + retryRes.usage.totalTokens,
            llmCalls: (streamUsage.llmCalls || 0) + (retryRes.usage.llmCalls || 0),
          } : retryRes.usage;
        }
        criticResult = ruleBasedCritic(accumulatedContent);
        retryCount++;
      }
      }

      // Answer Integrity V1：按门禁决策提交，FAIL 阻止原文入库
      const usageWithTtft = streamTtftMs != null ? { ...(streamUsage || {} as ChatUsage), ttftMs: streamTtftMs } : streamUsage;
      finalizeMessage(assistantMsg.id, finalizeAssistantText(accumulatedContent, streamHasToolActivity), usageWithTtft || undefined, streamSources, streamToolDecision || undefined, streamQualityGate, (streamQuestionCallId && answeredQuestionCallIdsRef.current.has(streamQuestionCallId) ? null : streamUserQuestions), streamProtocolGuard, streamHasToolActivity, streamTurnElapsed ?? undefined, streamCitations, streamUnverifiedClaims, streamToolCalls, abortController);
      // 批次 D：页面在后台时用系统通知告知本轮完成（无权限/前台一律静默）
      if (!streamAborted) {
        notifyDesktop({
          title: 'AI 回复已完成',
          body: summarizeReplyForNotify(accumulatedContent),
          tag: `lzh-turn-${assistantMsg.id}`,
        });
      }
    } catch (error: any) {
      if (error.name === 'AbortError') {
        // 同 sendMessage 的中止收尾：读流式累积值，不读旧闭包（会查不到、置空）
        finalizeMessage(assistantMsg.id, finalizeAssistantText(accumulatedContent, streamHasToolActivity) || '', undefined, undefined, undefined, null, null, null, streamHasToolActivity);
      } else {
        // 截图里那条「Failed to fetch」就是从这里来的：异常原文被当成回答内容
        // 交给 finalizeMessage，而它一律写 status:'done'，于是失败被存成"AI 答的"。
        finalizeAsError(assistantMsg.id, error, abortController, error?.failure);
      }
    }
  }, [state.messages, state.isStreaming, buildContextAwarePrompt, currentNovel, saveSessionInState, updateAssistantMessage, finalizeMessage, state.currentSessionId]);

  /* ---------- 群聊：多模型串行接力讨论（SSE 流式） ---------- */
  const sendGroupMessage = useCallback(async (content: string) => {
    if (!content.trim() || state.isStreaming) return;
    if (state.selectedGroupModels.length < 2) {
      antdMessage.warning('群聊模式至少需要选择 2 个模型');
      return;
    }
    // 逐个检查群聊所选模型的配置状态（群聊不要求默认模型，但每个模型本身要配好）
    {
      const badOnes: string[] = [];
      const suggestions: string[] = [];
      state.selectedGroupModels.forEach((opt: GroupModelOption) => {
        const fullModel = models.find((m) => m.id === opt.id) || opt;
        const r = checkOneModelReady(fullModel);
        if (!r.ok) {
          badOnes.push(opt.name || opt.modelId || '未命名模型');
          if (r.suggestion && !suggestions.includes(r.suggestion)) suggestions.push(r.suggestion);
        }
      });
      if (badOnes.length > 0) {
        const title = `无法启动群聊：以下模型未就绪 — ${badOnes.join('、')}`;
        const content = suggestions.length > 0 ? suggestions.join('\n') : '请检查所选模型的配置';
        Modal.warning({ title, content, okText: '我知道了', centered: true, maskClosable: true });
        antdMessage.warning({ content: title, duration: 4 });
        return;
      }
    }

    // V10 群聊也附加上下文锚定和粘贴附件
    let groupContent = content.trim();
    if (state.contextAnchors.length > 0) {
      const anchorText = state.contextAnchors
        .map(a => `【上下文引用 - ${a.label}】\n${a.content}`)
        .join('\n\n');
      groupContent = `${anchorText}\n\n${groupContent}`;
    }
    if (state.attachments.length > 0) {
      const attachText = state.attachments
        .map(a => `【文本附件 - ${a.name} (${a.size})】\n${a.content}`)
        .join('\n\n');
      groupContent = `${attachText}\n\n${groupContent}`;
    }

    const userMsg: Message = {
      id: uuidv4(),
      role: 'user',
      content: groupContent,
      timestamp: new Date().toISOString(),
      status: 'done',
    };

    const groupMsg: Message = {
      id: uuidv4(),
      role: 'assistant',
      content: '',
      timestamp: new Date().toISOString(),
      status: 'streaming',
      isGroup: true,
      groupResponses: [],
      groupModels: state.selectedGroupModels,
    };
    messageStartTimeRef.current.set(groupMsg.id, Date.now());

    const newMessages = [...state.messages, userMsg, groupMsg];
    setState((s) => ({
      ...s,
      ...saveSessionInState(s, newMessages),
      inputText: '',
      attachments: [], // V10 清空附件
      contextAnchors: [], // V10 清空上下文锚定
      isStreaming: true,
      showSlashMenu: false,
      groupProgress: { visible: true, phase: 'start', message: '群聊开始...', completed: 0, total: 0 },
    }));

    try {
      const abortController = new AbortController();
      abortControllerRef.current = abortController;
      const contextAwareContent = buildContextAwarePrompt(groupContent);
      // 剥离历史消息中可能残留的旧上下文前缀
      const stripContextPrefix = (text: string): string => {
        return text.replace(/^【(?:系统感知环境|工作区环境参考|当前工作区感知)[^]*?(?:【用户指令】|根据上述上下文，请回答用户的指令：)\s*/s, '');
      };
      const historyForApi = newMessages
        .filter((m) => m.role !== 'system' && !m.isGroup)
        .slice(-20)
        .map((m) => ({
          role: m.role,
          content: m.role === 'user' && m.id === userMsg.id ? contextAwareContent : stripContextPrefix(m.content),
        }));

      // 收集 SSE 事件的回复
      const responses: GroupConversationEntry[] = [];

      // 群聊多模型多轮次，最长 600s 超时兜底，避免前端一直卡 loading
      const result = await withTimeout(
        groupChatStream(
          state.selectedGroupModels,
          historyForApi,
          state.groupRounds,
          {
            signal: abortController.signal,
            // 批次 F：协作模式（auto 由后端按任务结构动态选择；含本地模型会自动回退串行）
            mode: 'auto', // 批4A：协作方式自动决定，不再让用户手动选模式
            reviewerModelId: state.groupReviewerModelId || undefined,
            onEvent: (data: GroupSSEStatus) => {
              // 更新进度条
              if (data.event === 'status') {
                const colorMap: Record<string, string> = {
                  start: 'var(--ds-info)', loading: 'var(--ds-info)', thinking: 'var(--ds-success)',
                  unloading: 'var(--ds-text-tertiary)', error: 'var(--ds-error)', vram_insufficient: 'var(--ds-error)',
                  quota_insufficient: 'var(--ds-error)', timeout: 'var(--ds-warning)', abort: 'var(--ds-error)',
                  topic_initiation: 'var(--ds-accent)', memory_saving: 'var(--ds-info)',
                  parallel: 'var(--ds-success)', parallel_fallback: 'var(--ds-warning)',
                  collaboration_mode: 'var(--ds-success)', aggregator: 'var(--ds-accent)',
                  aggregator_error: 'var(--ds-error)', aggregator_skipped: 'var(--ds-warning)',
                };
                setState((s) => ({
                  ...s,
                  groupProgress: {
                    visible: true,
                    phase: data.phase || '',
                    message: data.message || '',
                    completed: data.completed || 0,
                    total: data.total_calls || 0,
                    modelName: data.model_name,
                    color: colorMap[data.phase || ''] || 'var(--ds-info)',
                  },
                }));
              }

              // 收到回复：逐条添加
              if (data.event === 'response' && data.content) {
                const entry: GroupConversationEntry = {
                  role: 'assistant',
                  content: data.content,
                  model_id: data.model_id,
                  model_name: data.model_name,
                  role_label: data.role_label,
                  role_color: data.role_color,
                  round: data.round,
                  status: 'success',
                  latency_ms: data.latency_ms,
                  fragments: data.fragments,
                  truncated: data.truncated,
                  duplicate_warning: data.duplicate_warning,
                  is_agent_initiated: data.is_agent_initiated,
                  is_aggregator: data.is_aggregator,
                };
                responses.push(entry);
                setState((s) => ({
                  ...s,
                  messages: s.messages.map((m) =>
                    m.id === groupMsg.id ? { ...m, groupResponses: [...responses] } : m
                  ),
                }));
              }

              // 收到错误状态：也添加为一条 entry
              if (data.event === 'status' && (data.phase === 'error' || data.phase === 'vram_insufficient' || data.phase === 'quota_insufficient')) {
                const entry: GroupConversationEntry = {
                  role: 'assistant',
                  content: '',
                  model_id: data.model_id,
                  model_name: data.model_name,
                  round: data.round,
                  status: 'error',
                  error_msg: data.message || '调用失败',
                };
                responses.push(entry);
                setState((s) => ({
                  ...s,
                  messages: s.messages.map((m) =>
                    m.id === groupMsg.id ? { ...m, groupResponses: [...responses] } : m
                  ),
                }));
              }
            },
          },
        ),
        600_000,
        'AI 群聊讨论',
      );

      // 完成
      if (result.success && result.conversation.length > 0) {
        // 用后端返回的完整 conversation 替换本地收集的（确保数据一致性）
        const finalResponses = result.conversation.filter((e) => e.role === 'assistant');
        const durGroup = messageStartTimeRef.current.get(groupMsg.id) ? Date.now() - (messageStartTimeRef.current.get(groupMsg.id) as number) : undefined;
        if (durGroup !== undefined) messageStartTimeRef.current.delete(groupMsg.id);
        setState((s) => {
          const updated = s.messages.map((m) =>
            m.id === groupMsg.id ? { ...m, status: 'done' as const, ...(durGroup !== undefined ? { durationMs: durGroup } : {}), groupResponses: finalResponses } : m
          );
          return { ...s, ...saveSessionInState(s, updated), isStreaming: false, groupProgress: null };
        });
        // 跨会话记忆保存提示
        if (result.saved_memory) {
          antdMessage.success(`📚 讨论记忆已保存${result.topic_group ? `：${result.topic_group}` : ''}`);
        }
      } else {
        const durGroupErr = messageStartTimeRef.current.get(groupMsg.id) ? Date.now() - (messageStartTimeRef.current.get(groupMsg.id) as number) : undefined;
        if (durGroupErr !== undefined) messageStartTimeRef.current.delete(groupMsg.id);
        const classifiedGroup = classifyAIError(result.msg || '');
        const groupFailure = buildFailureInfo(result.msg || '群聊没有完成', classifiedGroup.kind, {
          rawReason: String(result.msg || ''),
        });
        setState((s) => {
          const updated = s.messages.map((m) =>
            m.id === groupMsg.id
              ? {
                ...m,
                status: 'error' as const,
                errorKind: classifiedGroup.kind,
                failureReason: groupFailure.reason,
                failureNextStep: groupFailure.nextStep,
                failureDetail: groupFailure.detail,
                failureRaw: groupFailure.raw,
                ...(durGroupErr !== undefined ? { durationMs: durGroupErr } : {}),
              }
              : m
          );
          return { ...s, ...saveSessionInState(s, updated), isStreaming: false, groupProgress: null };
        });
      }
    } catch (error: any) {
      const durGroupCatch = messageStartTimeRef.current.get(groupMsg.id) ? Date.now() - (messageStartTimeRef.current.get(groupMsg.id) as number) : undefined;
      if (durGroupCatch !== undefined) messageStartTimeRef.current.delete(groupMsg.id);
      const classifiedGroup = classifyAIError(error);
      const groupFailure = buildFailureInfo(classifiedGroup.short, classifiedGroup.kind, {
        rawReason: rawAIErrorText(error),
      });
      setState((s) => {
        const updated = s.messages.map((m) =>
          m.id === groupMsg.id
            ? {
              ...m,
              status: 'error' as const,
              errorKind: classifiedGroup.kind,
              failureReason: groupFailure.reason,
              failureNextStep: groupFailure.nextStep,
              failureDetail: groupFailure.detail,
              failureRaw: groupFailure.raw,
              ...(durGroupCatch !== undefined ? { durationMs: durGroupCatch } : {}),
            }
            : m
        );
        return { ...s, ...saveSessionInState(s, updated), isStreaming: false, groupProgress: null };
      });
    }
  // attachments/contextAnchors 同 sendMessage：函数体直接读，缺依赖 = 群聊第一条丢附件
  }, [state.messages, state.isStreaming, state.attachments, state.contextAnchors, state.selectedGroupModels, state.groupRounds, state.groupMode, state.groupReviewerModelId, state.currentSessionId, models, buildContextAwarePrompt, saveSessionInState]);

  // 群聊中单模型重试
  const handleGroupSingleRetry = useCallback(async (groupMsgId: string, entry: GroupConversationEntry) => {
    if (state.isStreaming) return;
    const groupMsg = state.messages.find((m) => m.id === groupMsgId);
    if (!groupMsg?.groupModels) return;

    const targetModel = groupMsg.groupModels.find(
      (m) => (entry.model_id && m.id === entry.model_id) || (entry.model_name && m.name === entry.model_name),
    );
    if (!targetModel) return;

    // 构建消息上下文（用户问题 + 该条发言之前的所有发言）
    const historyForApi: Array<{ role: string; content: string }> = [];
    const groupMsgIdx = state.messages.findIndex((m) => m.id === groupMsgId);
    if (groupMsgIdx > 0) {
      const userMsg = state.messages[groupMsgIdx - 1];
      historyForApi.push({ role: 'user', content: userMsg.content });
    }
    // 添加该条发言之前的其他模型发言
    if (groupMsg.groupResponses) {
      const entryIdx = groupMsg.groupResponses.findIndex((r) => r.model_id === entry.model_id && r.round === entry.round);
      for (let i = 0; i < entryIdx; i++) {
        const r = groupMsg.groupResponses[i];
        historyForApi.push({ role: 'assistant', content: `【${r.model_name}（${r.role_label}）说】：${r.content}` });
      }
    }

    // 标记该条为重试中
    setState((s) => ({
      ...s,
      messages: s.messages.map((m) =>
        m.id === groupMsgId
          ? {
              ...m,
              groupResponses: m.groupResponses?.map((r) =>
                r.model_id === entry.model_id && r.round === entry.round
                  ? { ...r, status: 'error' as const, content: '重试中...' }
                  : r
              ),
            }
          : m
      ),
    }));

    try {
      const result = await groupChatSingleRetry(targetModel, historyForApi);
      if (result.success) {
        setState((s) => {
          const updated = s.messages.map((m) =>
            m.id === groupMsgId
              ? {
                  ...m,
                  groupResponses: m.groupResponses?.map((r) =>
                    r.model_id === entry.model_id && r.round === entry.round
                      ? { ...r, content: result.content, status: 'success' as const }
                      : r
                  ),
                }
              : m
          );
          return { ...s, ...saveSessionInState(s, updated) };
        });
        antdMessage.success('重试成功');
      } else {
        antdMessage.error(`重试失败：${result.msg}`);
      }
    } catch (e: any) {
      antdMessage.error(`重试失败：${e?.message || '未知错误'}`);
    }
  }, [state.messages, state.isStreaming, saveSessionInState]);

  /* ---------- 引用机制 ---------- */
  const handleQuoteMessage = useCallback((msg: Message) => {
    const snippet = msg.content.slice(0, 50) + (msg.content.length > 50 ? '...' : '');
    const author = msg.role === 'user' ? '用户' : (msg.isGroup ? '群聊' : 'AI');
    setState((s) => ({
      ...s,
      replyDraft: { msgId: msg.id, snippet, author },
    }));
    // 聚焦输入框
    inputRef.current?.focus();
  }, []);

  const handleCancelReply = useCallback(() => {
    setState((s) => ({ ...s, replyDraft: null }));
  }, []);

  /* ---------- 记忆胶囊 ---------- */
  const handleOpenMemory = useCallback(async () => {
    setState((s) => ({ ...s, showMemoryDrawer: !s.showMemoryDrawer }));
    try {
      const [groupResult, epResult] = await Promise.allSettled([
        listMemories(),
        memoryApi.list(30),
      ]);
      if (groupResult.status === 'fulfilled' && groupResult.value.success) {
        setState((s) => ({ ...s, memories: groupResult.value.memories }));
      }
      if (epResult.status === 'fulfilled') {
        const epData = (epResult.value as any)?.data;
        if (Array.isArray(epData)) {
          setEpisodicMemories(epData);
        }
      }
    } catch {
      antdMessage.warning('加载记忆失败');
    }
  }, []);

  const handleSearchEpisodic = useCallback(async (query: string) => {
    setEpisodicSearch(query);
    if (!query.trim()) {
      try {
        const res = await memoryApi.list(30);
        const list = (res as any)?.data;
        if (Array.isArray(list)) setEpisodicMemories(list);
      } catch (err) {
        console.warn('[Memory] 加载情节记忆列表失败:', err);
      }
      return;
    }
    try {
      const res = await memoryApi.search(query.trim(), 30);
      const list = (res as any)?.data;
      if (Array.isArray(list)) setEpisodicMemories(list);
    } catch {
      antdMessage.warning('搜索记忆失败');
    }
  }, []);

  const handleDeleteEpisodic = useCallback(async (id: string) => {
    try {
      await memoryApi.remove(id);
      setEpisodicMemories((prev) => prev.filter((m) => m.id !== id));
      antdMessage.success('情节记忆已删除');
    } catch {
      antdMessage.warning('删除情节记忆失败');
    }
  }, []);

  const handleClearAllEpisodic = useCallback(async () => {
    Modal.confirm({
      title: '确认清空所有跨会话情节记忆？',
      content: '此操作将彻底删除所有历史对话沉淀的情节记忆，不可恢复。',
      okText: '确认清空',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await memoryApi.clear();
          setEpisodicMemories([]);
          antdMessage.success('已清空全部情节记忆');
        } catch {
          antdMessage.warning('清空失败');
        }
      },
    });
  }, []);

  const handleDeleteMemory = useCallback(async (topicGroup: string) => {
    try {
      await deleteMemory(topicGroup);
      setState((s) => ({ ...s, memories: s.memories.filter(m => m.topic_group !== topicGroup) }));
      antdMessage.success('记忆已删除');
    } catch (e) {
      antdMessage.warning('删除失败');
    }
  }, []);

  /* ---------- 多选引用 ---------- */
  const handleMsgCtrlClick = useCallback((msgId: string, e: React.MouseEvent) => {
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    setState((s) => {
      const next = new Set(s.selectedMsgIds);
      if (next.has(msgId)) {
        next.delete(msgId);
      } else {
        next.add(msgId);
      }
      return { ...s, selectedMsgIds: next };
    });
  }, []);

  const handleQuoteSelected = useCallback(() => {
    setState((s) => {
      const selectedMsgs = s.messages.filter(m => s.selectedMsgIds.has(m.id));
      if (selectedMsgs.length === 0) return s;
      const snippets = selectedMsgs.map(m => {
        const author = m.role === 'user' ? '用户' : (m.isGroup ? '群聊' : 'AI');
        return `${author}: ${m.content.slice(0, 30)}...`;
      });
      return {
        ...s,
        replyDraft: {
          msgId: selectedMsgs[0].id,
          snippet: `引用了 ${selectedMsgs.length} 条消息：${snippets.join(' | ')}`,
          author: `${selectedMsgs.length} 条消息`,
        },
        selectedMsgIds: new Set(),
      };
    });
  }, []);

  const handleClearSelection = useCallback(() => {
    setState((s) => ({ ...s, selectedMsgIds: new Set() }));
  }, []);

  /* ---------- 右键 AI 指令菜单 ---------- */
  const handleContextMenu = useCallback((e: React.MouseEvent, msgId: string) => {
    e.preventDefault();
    e.stopPropagation();
    setState((s) => ({
      ...s,
      contextMenu: { visible: true, x: e.clientX, y: e.clientY, msgId },
    }));
  }, []);

  const handleCloseContextMenu = useCallback(() => {
    setState((s) => ({ ...s, contextMenu: null }));
  }, []);

  const handleContextMenuAction = useCallback(async (action: string, msgId: string) => {
    handleCloseContextMenu();
    const msg = state.messages.find(m => m.id === msgId);
    if (!msg) return;

    if (action === 'copy') {
      handleCopyMessage(msg);
    } else if (action === 'quote') {
      handleQuoteMessage(msg);
    } else if (action === 'refute') {
      // 用当前模型反驳这段话
      const refuteContent = `请反驳以下观点，提出有力的反面论据：\n\n${msg.content}`;
      setState((s) => ({ ...s, inputText: refuteContent }));
      inputRef.current?.focus();
    } else if (action === 'continue') {
      // 基于这段话续写
      const continueContent = `请基于以下内容继续展开：\n\n${msg.content}`;
      setState((s) => ({ ...s, inputText: continueContent }));
      inputRef.current?.focus();
    }
  }, [state.messages, handleCloseContextMenu, handleCopyMessage, handleQuoteMessage]);

  /* ---------- 模型配置展开状态 ---------- */
  const [modelConfigOpen] = useState(false);
  const [modelManagerOpen, setModelManagerOpen] = useState(false);
  /* ---------- 模型 / 推理强度选择菜单 ---------- */

  /* ---------- V16: 主动对话操作按钮处理 ---------- */
  const handleProactiveAction = useCallback(async (action: ProactiveAction, messageId: string) => {
    if (action.action === 'ignore') {
      // 忽略操作：移除按钮
      setState((s) => ({
        ...s,
        messages: s.messages.map((m) =>
          m.id === messageId ? { ...m, actions: [] } : m
        ),
      }));
      return;
    }

    if (action.action === 'execute' && action.endpoint) {
      try {
        // 同源相对路径 + 判 ok：原来拼的是 http://127.0.0.1:8001 绝对地址，
        // 跨源失败时浏览器只会给 `Failed to fetch`，看不出是后端没起还是 CORS 挡了。
        const result = await apiJson<{ message?: string }>(action.endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(action.params || {}),
        });

        // 更新消息显示结果
        setState((s) => ({
          ...s,
          messages: s.messages.map((m) =>
            m.id === messageId
              ? {
                  ...m,
                  actions: [],
                  content: m.content + `\n\n✅ 已执行：${result.message || '操作成功'}`,
                }
              : m
          ),
        }));
      } catch (error) {
        // 操作失败：保留原回答正文，失败原因走独立卡片，不再把错误拼进模型正文。
        const classified = classifyAIError(error);
        const info = buildFailureInfo(classified.short, classified.kind, {
          rawReason: rawAIErrorText(error),
        });
        setState((s) => ({
          ...s,
          messages: s.messages.map((m) =>
            m.id === messageId
              ? {
                  ...m,
                  actions: [],
                  status: 'error' as const,
                  errorKind: classified.kind,
                  failureReason: info.reason,
                  failureNextStep: info.nextStep,
                  failureDetail: info.detail,
                  failureRaw: info.raw,
                }
              : m
          ),
        }));
      }
    }
  }, []);

  /* ---------- 输入处理 (Item 6 & 8: / 指令，# 上下文引用，@ 角色提及) ---------- */
  const updateInputValue = useCallback((value: string) => {
    setState((s) => {
      // 1. 斜杠命令: /xxx
      const showSlash = value.startsWith('/') && !value.includes(' ');
      const slashFilter = showSlash ? value.slice(1).toLowerCase() : '';

      // 2. 上下文选择器: #xxx (当前光标或结尾处 # 后的过滤词)
      const hashMatch = value.match(/#([^#\s]*)$/);
      const showContextPicker = !showSlash && !!hashMatch;
      const contextPickerFilter = hashMatch ? hashMatch[1].toLowerCase() : '';

      // 3. 专家提及: @xxx
      const atMatch = value.match(/@([^@\s]*)$/);
      const showMentionMenu = !showSlash && !showContextPicker && !!atMatch;
      const mentionFilter = atMatch ? atMatch[1].toLowerCase() : '';

      return {
        ...s,
        inputText: value,
        showSlashMenu: showSlash,
        slashFilter,
        slashSelectedIdx: 0,
        showContextPicker,
        contextPickerFilter,
        contextPickerIdx: 0,
        showMentionMenu,
        mentionFilter,
        mentionIdx: 0,
      };
    });

    // 高度由输入卡的 autoSize（minRows/maxRows）自己算，这里不再手写 style.height：
    // 两套算法同时改 height，长文本会被旧的「144px 死线」压住（T-383）。
  }, []);

  // 外部快捷操作（如大纲讨论、网页划词扩写）自动填入提示词并聚焦输入框
  useEffect(() => {
    if (pendingPrompt) {
      updateInputValue(pendingPrompt);
      clearPendingPrompt();
      setTimeout(() => {
        const composerInput = document.querySelector<HTMLTextAreaElement>('[data-testid="global-input"] textarea')
          || document.querySelector<HTMLTextAreaElement>('[data-testid="global-input"]');
        composerInput?.focus();
      }, 100);
    }
  }, [pendingPrompt, updateInputValue, clearPendingPrompt]);

  const {
    inputContextMenu,
    handleInputContextMenu,
    closeInputContextMenu,
    handleInputContextMenuAction,
  } = useAssistantInputContextMenu({
    inputRef,
    updateInputValue,
  });

  /* ---------- V10 移除附件 ---------- */
  const removeAttachment = useCallback((id: string) => {
    setState((s) => ({ ...s, attachments: s.attachments.filter(a => a.id !== id) }));
  }, []);

  /* ---------- V16: 文件上传处理 ---------- */
  const handleFileSelect = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;

    Array.from(files).forEach(file => {
      if (file.type.startsWith('image/')) {
        if (file.size > 12 * 1024 * 1024) {
          antdMessage.warning('单张图片不能超过 12MB');
          return;
        }
        const imageReader = new FileReader();
        imageReader.onload = (event) => {
          const content = String(event.target?.result || '');
          setState((s) => ({ ...s, attachments: [...s.attachments, {
            id: uuidv4(), name: file.name, size: `${(file.size / 1024).toFixed(1)}KB`,
            content, mimeType: file.type, isImage: true,
          }] }));
        };
        imageReader.readAsDataURL(file);
        return;
      }

      const reader = new FileReader();
      reader.onload = (event) => {
        const content = event.target?.result as string;
        const attachment = {
          id: uuidv4(),
          name: file.name,
          size: file.size < 1024 ? `${file.size}B` : file.size < 1024 * 1024 ? `${(file.size / 1024).toFixed(1)}KB` : `${(file.size / (1024 * 1024)).toFixed(1)}MB`,
          content: content,
          mimeType: file.type,
          isImage: false,
        };
        setState((s) => ({ ...s, attachments: [...s.attachments, attachment] }));
      };
      reader.readAsText(file);
    });

    // 清空 input 以便重复选择同一文件
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  }, []);

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);
  }, []);

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);

    const files = e.dataTransfer.files;
    if (!files || files.length === 0) return;

    Array.from(files).forEach(file => {
      if (file.type.startsWith('image/')) {
        if (file.size > 12 * 1024 * 1024) {
          antdMessage.warning('单张图片不能超过 12MB');
          return;
        }
        const imageReader = new FileReader();
        imageReader.onload = (event) => {
          const content = String(event.target?.result || '');
          setState((s) => ({ ...s, attachments: [...s.attachments, {
            id: uuidv4(), name: file.name, size: `${(file.size / 1024).toFixed(1)}KB`,
            content, mimeType: file.type, isImage: true,
          }] }));
        };
        imageReader.readAsDataURL(file);
        return;
      }

      const reader = new FileReader();
      reader.onload = (event) => {
        const content = event.target?.result as string;
        const attachment = {
          id: uuidv4(),
          name: file.name,
          size: file.size < 1024 ? `${file.size}B` : file.size < 1024 * 1024 ? `${(file.size / 1024).toFixed(1)}KB` : `${(file.size / (1024 * 1024)).toFixed(1)}MB`,
          content: content,
          mimeType: file.type,
          isImage: false,
        };
        setState((s) => ({ ...s, attachments: [...s.attachments, attachment] }));
      };
      reader.readAsText(file);
    });
  }, []);

  const toggleInlineText = useCallback((id: string) => {
    setShowInlineText(prev => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }, []);

  /* ---------- V10 上下文引用锚定 ---------- */
  const addContextAnchor = useCallback(async (type: 'chapter' | 'characters' | 'world' | 'page' | 'incubation') => {
    let content = '';
    let label = '';
    // A8：引用菜单按上下文 scope——孵化/通用/解绑不许挂残留作品的章节/角色/世界观
    const ctxState = useAIContextStore.getState();
    const ctx = ctxState.activeContext;
    const bound = ctx && !ctxState.detached ? ctx : null;
    if ((type === 'chapter' || type === 'characters' || type === 'world') && bound?.scope !== 'editor') {
      antdMessage.warning('当前不是创作上下文，未绑定作品，无法引用章节/角色/世界观');
      return;
    }
    if (type === 'incubation' && bound?.scope !== 'incubation') {
      antdMessage.warning('当前不是孵化上下文，无法引用孵化阶段内容');
      return;
    }
    if (type === 'incubation') {
      const extra = bound?.buildExtraContext?.() as { extraPromptBlock?: string } | undefined;
      content = (extra?.extraPromptBlock || '').slice(0, 3000);
      label = `孵化项目《${bound?.targetTitle || '未命名'}》${bound?.subLabel ? ` · ${bound.subLabel}` : ''}`;
      if (!content) { antdMessage.warning('当前孵化阶段暂无可引用的草稿或蓝图'); return; }
    } else if (type === 'chapter') {
      if (bound?.chapterId && currentChapter?.id && String(bound.chapterId) !== String(currentChapter.id)) {
        antdMessage.warning('当前章节与绑定上下文不一致，未引用，避免挂错章节');
        return;
      }
      const rawText = currentChapter?.content?.replace(/<[^>]+>/g, '') || '';
      content = rawText.slice(0, 2000);
      label = `当前章节《${currentChapter?.title || '未命名'}》`;
    } else if (type === 'characters') {
      try {
        const novelId = bound?.targetId;
        if (!novelId) { antdMessage.warning('当前无活动作品'); return; }
        const res = await charactersApi.list(novelId);
        const list = Array.isArray(res?.data) ? res.data : [];
        content = list.slice(0, 10)
          .map((c: any) => `【${c.name}】${c.description || c.personality || ''}`)
          .join('\n');
        label = `活跃角色设定 (${list.length}个)`;
      } catch { antdMessage.warning('获取角色设定失败'); return; }
    } else if (type === 'world') {
      try {
        const novelId = bound?.targetId;
        if (!novelId) { antdMessage.warning('当前无活动作品'); return; }
        const res = await worldApi.list(novelId);
        const list = Array.isArray(res?.data) ? res.data : [];
        content = list.slice(0, 10)
          .map((w: any) => `【${w.name}】${w.description || ''}`)
          .join('\n');
        label = `世界观词条 (${list.length}个)`;
      } catch { antdMessage.warning('获取世界观设定失败'); return; }
    } else if (type === 'page') {
      // 只引用用户显式选中的文本；没有选中就只给页面标题（绝不静默抓整章正文）
      const selected = window.getSelection()?.toString().trim() || '';
      const pageTitle = getPageTitle(location.pathname);
      if (selected) {
        content = selected.slice(0, 3000);
        label = `当前选中文本（${pageTitle}）`;
      } else {
        content = `[当前页面：${pageTitle}]`;
        label = `当前页面标题（${pageTitle}）`;
      }
    }
    if (content) {
      setState((s) => ({ ...s, contextAnchors: [...s.contextAnchors, { type, label, content }] }));
    } else {
      antdMessage.warning(type === 'chapter' ? '当前无章节内容可引用' : type === 'characters' ? '当前无角色设定可引用' : type === 'world' ? '当前无世界观设定可引用' : '当前页面无可引用内容');
    }
  }, [currentChapter, location.pathname]);

  /* ---------- V10 移除上下文锚定 ---------- */
  const removeContextAnchor = useCallback((idx: number) => {
    setState((s) => ({ ...s, contextAnchors: s.contextAnchors.filter((_, i) => i !== idx) }));
  }, []);

  /* ---------- Item 6: # 上下文选项定义与选择 ---------- */
  const contextPickerOptions = useMemo(() => {
    // A8：# 引用菜单与按钮菜单同口径按 scope 出项
    const bound = activeAIContext && !aiContextDetached ? activeAIContext : null;
    const list = [
      {
        id: 'page',
        type: 'page' as const,
        title: '当前页面 / 编辑器选区',
        desc: '引用当前正在阅读/编辑的页面或光标选中的文本',
        icon: '📄',
      },
      ...(bound?.scope === 'editor'
        ? [
            {
              id: 'chapter',
              type: 'chapter' as const,
              title: currentChapter ? `当前章节《${currentChapter.title || '未命名'}》` : '当前章节正文',
              desc: currentChapter ? `字数: ${currentChapter.wordCount || currentChapter.content?.length || 0} 字` : '暂未打开章节',
              icon: '📖',
            },
            {
              id: 'characters',
              type: 'characters' as const,
              title: '作品角色设定集',
              desc: '提取全书核心主角、配角与反派卡片设定',
              icon: '👥',
            },
            {
              id: 'world',
              type: 'world' as const,
              title: '世界观与法则体系',
              desc: '提取力量等级、阵营地理与法则设定词条',
              icon: '🌐',
            },
          ]
        : bound?.scope === 'incubation'
          ? [
              {
                id: 'incubation',
                type: 'incubation' as const,
                title: `当前孵化阶段${bound.subLabel ? `「${bound.subLabel}」` : ''}草稿与蓝图`,
                desc: '引用本项目当前阶段草稿、蓝图与已填格子',
                icon: '🥚',
              },
            ]
          : []),
      {
        id: 'memory',
        type: 'memory' as const,
        title: '跨会话记忆库',
        desc: '提取跨会话沉淀的设定约束、避坑点与创作偏好',
        icon: '🧠',
      },
    ];
    if (!state.contextPickerFilter) return list;
    return list.filter(item =>
      item.title.toLowerCase().includes(state.contextPickerFilter) ||
      item.desc.toLowerCase().includes(state.contextPickerFilter)
    );
  }, [currentChapter, state.contextPickerFilter, activeAIContext, aiContextDetached]);

  const selectContextPickerItem = useCallback(async (option: { id: string; type: 'page' | 'chapter' | 'characters' | 'world' | 'memory' | 'incubation'; title: string }) => {
    setState(s => ({
      ...s,
      inputText: s.inputText.replace(/#([^#\s]*)$/, '').trimEnd() + ' ',
      showContextPicker: false,
    }));
    if (option.type === 'page') {
      setShareCurrentTab(true); // 与引用菜单同一动作，不再重复建锚点
    } else if (option.type === 'chapter' || option.type === 'characters' || option.type === 'world' || option.type === 'incubation') {
      await addContextAnchor(option.type);
    } else if (option.type === 'memory') {
      try {
        const memRes = await memoryApi.list(10);
        const memList: any[] = Array.isArray(memRes?.data) ? memRes.data : [];
        const content = memList.map(m => `[${m.role === 'user' ? '作者' : 'AI'}]: ${m.content}`).join('\n');
        if (content) {
          setState(s => ({
            ...s,
            contextAnchors: [...s.contextAnchors, { type: 'memory', label: '跨会话沉淀记忆', content: content.slice(0, 1500) }],
          }));
          antdMessage.success('已附加跨会话记忆锚点');
        } else {
          antdMessage.info('暂无跨会话记忆');
        }
      } catch (err) {
        console.warn('[ContextPicker] 读取记忆失败:', err);
      }
    }
  }, [addContextAnchor]);

  /* ---------- Item 8: @ 打开的标签页 + 专家角色提及定义与选择 ---------- */
  const mentionOptions = useMemo(() => {
    const tabItems = openEditorTabs.map((tab) => {
      const isCurrent = tab.key === activeEditorTab?.key;
      const alreadyShared = (isCurrent && shareCurrentTab) || extraSharedTabKeys.includes(tab.key);
      return {
        id: `tab:${tab.key}`,
        kind: 'tab' as const,
        tabKey: tab.key,
        name: tab.title || getPageTitle(tab.path) || '未命名标签页',
        title: tab.title || getPageTitle(tab.path) || '未命名标签页',
        desc: `${getTabKindLabel(tab)}${isCurrent ? ' · 当前标签页' : ''}`,
        icon: getTabKindIcon(tab),
        isCurrent,
        alreadyShared,
      };
    });
    const expertList = [
      { id: 'leader', kind: 'expert' as const, name: '总控Agent', title: '全局总控 Agent', desc: '长任务任务拆解、多步骤工具调度与最终验收', icon: '👑' },
      { id: 'writer', kind: 'expert' as const, name: '主笔', title: '金牌小说主笔', desc: '专注网文正文续写、动作场景与情绪张力', icon: '✍️' },
      { id: 'critic', kind: 'expert' as const, name: '审读质检', title: '小说质量守卫', desc: '核查错别字、毒点、语病与战力吃书', icon: '🔍' },
      { id: 'architect', kind: 'expert' as const, name: '世界观架构师', title: '世界观架构师', desc: '负责力量体系、地理阵营与宗门规则设计', icon: '🏛️' },
      { id: 'actor', kind: 'expert' as const, name: '角色塑造师', title: '角色塑造师', desc: '打磨对白口吻、微表情与角色弧光转变', icon: '🎭' },
      { id: 'hook', kind: 'expert' as const, name: '黄金三章推演', title: '黄金三章推演师', desc: '推演开篇前三章爽点、核心冲突与抓人钩子', icon: '⚡' },
    ];
    const combined = [...tabItems, ...expertList];
    if (!state.mentionFilter) return combined;
    const kw = state.mentionFilter.toLowerCase();
    return combined.filter(item =>
      item.name.toLowerCase().includes(kw) ||
      item.title.toLowerCase().includes(kw) ||
      item.desc.toLowerCase().includes(kw)
    );
  }, [state.mentionFilter, openEditorTabs, activeEditorTab?.key, shareCurrentTab, extraSharedTabKeys]);

  const selectMentionItem = useCallback((item: { name: string; title: string; kind?: 'tab' | 'expert'; tabKey?: string; isCurrent?: boolean }) => {
    if (item.kind === 'tab' && item.tabKey) {
      if (item.isCurrent) {
        setShareCurrentTab(true);
      } else {
        setExtraSharedTabKeys((prev) => (prev.includes(item.tabKey!) ? prev : [...prev, item.tabKey!]));
      }
      setState(s => ({
        ...s,
        inputText: s.inputText.replace(/@([^@\s]*)$/, ''),
        showMentionMenu: false,
      }));
      return;
    }
    setState(s => ({
      ...s,
      inputText: s.inputText.replace(/@([^@\s]*)$/, `@${item.name} `),
      showMentionMenu: false,
    }));
  }, []);

  /* ---------- 执行斜杠命令 ---------- */
  const executeSlashCommand = useCallback((commandName: string) => {
    setState((s) => ({ ...s, inputText: '', showSlashMenu: false }));

    switch (commandName) {
      case 'help': {
        const helpText = SLASH_COMMANDS.map((c) => `• /${c.name} — ${c.description}`).join('\n');
        Modal.info({
          title: '可用控制指令',
          width: 420,
          okText: '知道了',
          content: (
            <div style={{ fontSize: 12.5, lineHeight: 1.9, whiteSpace: 'pre-line', marginTop: 8 }}>
              {helpText}
              {'\n\n日常写作、润色、查设定等需求直接自然语言告诉 AI 即可。'}
            </div>
          ),
        });
        break;
      }
      case 'new':
      case 'clear': {
        clearMessages();
        break;
      }
      case 'stop': {
        if (state.isStreaming) {
          handleStopClick();
          antdMessage.info('已停止当前生成');
        } else {
          antdMessage.info('当前没有正在进行的回复');
        }
        break;
      }
      case 'compact': {
        if (state.messages.length <= 4) {
          antdMessage.info('当前对话较短，暂无需清理历史上下文');
          break;
        }
        const recent = state.messages.slice(-4);
        const archivedCount = state.messages.length - recent.length;
        const summaryNote: Message = {
          id: uuidv4(),
          role: 'assistant',
          content: `（已清理前 ${archivedCount} 条较早历史，保留最近 4 条上下文继续对话）`,
          timestamp: new Date().toISOString(),
          status: 'done',
        };
        setState((s) => ({ ...s, messages: [summaryNote, ...recent] }));
        antdMessage.success(`已清理前 ${archivedCount} 条较早历史`);
        break;
      }
      case 'export': {
        const exportBtn = document.querySelector<HTMLButtonElement>('[data-testid="conversation-export-trigger"], button[aria-label*="导出"]');
        if (exportBtn) {
          exportBtn.click();
        } else {
          antdMessage.info('请点击顶部「导出对话」按钮导出当前记录');
        }
        break;
      }
      case 'copy': {
        void handleCopyConversation();
        break;
      }
      case 'canvas': {
        setArtifactCanvasOpen((v) => !v);
        break;
      }
      case 'search': {
        setShowSearchBar(true);
        setTimeout(() => searchInputRef.current?.focus(), 50);
        break;
      }
      case 'plan': {
        setIsPlanMode((v) => {
          const next = !v;
          antdMessage.info(next ? '已开启任务规划模式' : '已关闭任务规划模式');
          return next;
        });
        break;
      }
      case 'memory': {
        handleOpenMemory();
        break;
      }
      // === V16.0 新增：创作 CRUD 全覆盖命令 ===
      default: {
        sendMessage(`/${commandName}`);
      }
    }
  }, [location.pathname, sendMessage, clearMessages]);

  /* 过滤 + 排序一律交给 rankByName（utils/commandRanking），与命令面板同一套打分：
     前缀命中 > 有序子序列对齐分 > 常量序兜底。这里不再有 startsWith / 常量序的第二套。
     空查询 ⇒ 原序（SLASH_COMMANDS 常量序 / 设置里存下来的顺序）——只有「有查询时」的排序被统一。 */
  const filteredCommands = rankSlashCommands(SLASH_COMMANDS, state.slashFilter);
  const filteredCustomCmds = rankCustomSlashCommands(
    customSlashCommands || DEFAULT_CUSTOM_SLASH_COMMANDS,
    state.slashFilter,
  );

  /* ---------- 页面感知与实时上下文构建 ---------- */
  const buildLiveContext = useCallback((): LivePageContext => {
    const novelState = useNovelStore.getState();
    const incubationState = useIncubationStore.getState();
    const rankingState = useRankingStore.getState();
    const browserPage = getActiveBrowserPage();

    const activeNovel = novelState.currentNovel;
    const activeChapter = novelState.currentChapter;
    // 只带章节元数据；正文不进入页面感知/推荐上下文（需要正文时由用户显式选中）
    const chapterWordCount = typeof activeChapter?.wordCount === 'number' ? activeChapter.wordCount : undefined;

    const currentIncProject = incubationState.projects[0];
    const incubationCtx = incubationState.incubationContext;

    return {
      pathname: location.pathname,
      activeTabKind,
      browser: browserPage?.url ? {
        title: browserPage.title,
        url: browserPage.url,
      } : undefined,
      chapter: (activeChapter || activeNovel || (activeAIContext?.scope === 'editor' && activeAIContext.targetTitle)) ? {
        novelTitle: activeNovel?.title || (activeAIContext?.scope === 'editor' ? activeAIContext.targetTitle : undefined),
        chapterTitle: activeChapter?.title || (activeAIContext?.scope === 'editor' ? activeAIContext.subLabel : undefined),
        wordCount: chapterWordCount,
      } : undefined,
      incubation: (currentIncProject || incubationCtx) ? {
        projectId: currentIncProject?.project_id,
        projectName: currentIncProject ? projectDisplayName(currentIncProject) : undefined,
        blueprintTitle: currentIncProject?.blueprint?.title,
        stage: incubationCtx?.stage || currentIncProject?.current_stage,
        genre: currentIncProject?.blueprint?.genre,
      } : undefined,
      ranking: (rankingState.selectedPlatform || rankingState.selectedSubCategory || rankingState.selectedChannel) ? {
        platform: rankingState.selectedPlatform,
        channel: rankingState.selectedChannel,
        category: rankingState.selectedSubCategory,
        topBookNames: rankingState.rankedBooks.slice(0, 5).map((b) => b.name),
      } : undefined,
    };
  }, [
    location.pathname,
    activeTabKind,
    activeTabShareLabel,
    rankingPlatform,
    rankingChannel,
    rankingCategory,
    rankingTopBookTitle,
    currentNovel?.title,
    currentChapter?.title,
    activeAIContext?.scope,
    activeAIContext?.targetTitle,
    activeAIContext?.subLabel,
  ]);

  /* ---------- 页面感知推荐（支持换一换 + AI 实时深度定制） ---------- */
  const [pageRecommendations, setPageRecommendations] = useState<PageRecommendation[]>(() =>
    shufflePick(getPageRecommendationPool(buildLiveContext()), RECOMMENDATION_DISPLAY_COUNT),
  );
  const [isGeneratingAIRecommendations, setIsGeneratingAIRecommendations] = useState(false);
  const [isAiCustomized, setIsAiCustomized] = useState(false);

  // 页面或活动标签切换时重新洗牌
  useEffect(() => {
    setIsAiCustomized(false);
    const pool = getPageRecommendationPool(buildLiveContext());
    setPageRecommendations(shufflePick(pool, RECOMMENDATION_DISPLAY_COUNT));
  }, [location.pathname, activeTabKind, buildLiveContext]);

  const handleShuffleRecommendations = useCallback(() => {
    setIsAiCustomized(false);
    const pool = getPageRecommendationPool(buildLiveContext());
    setPageRecommendations(shufflePick(pool, RECOMMENDATION_DISPLAY_COUNT));
  }, [buildLiveContext]);

  const handleGenerateAIRecommendations = useCallback(async () => {
    if (isGeneratingAIRecommendations) return;
    setIsGeneratingAIRecommendations(true);
    const controller = new AbortController();
    let isTimedOut = false;

    // 3秒硬性超时控制器：严格保证在 3 秒内必须给用户反馈，绝不卡死等待
    const timer = setTimeout(() => {
      isTimedOut = true;
      controller.abort();
    }, 7000);

    try {
      const ctx = buildLiveContext();
      // 精简聚焦的提示词结构，确保大模型零废话直接输出纯 JSON，极大压缩推理与传输时延
      const prompt = `你是小说创作AI助手。基于当前用户屏幕，定制4条高价值灵感指令。
当前页面: ${getPageTitle(ctx.pathname)} (${ctx.pathname})
${ctx.browser ? `正在浏览网页: 《${ctx.browser.title}》 (${ctx.browser.url})` : ''}${ctx.chapter ? `正在写小说《${ctx.chapter.novelTitle || '当前小说'}》，当前章节《${ctx.chapter.chapterTitle || '当前章节'}》` : ''}${ctx.incubation ? `故事孵化器: 作品《${ctx.incubation.blueprintTitle || ctx.incubation.projectName || '新项目'}》，阶段: ${ctx.incubation.stage}` : ''}${ctx.ranking ? `全网榜单: ${ctx.ranking.platform || ''} - ${ctx.ranking.category || ''}` : ''}

要求：必须紧扣上述具体实体！直接输出纯JSON数组，严禁任何思考分析或markdown标记：
[{"icon":"emoji","label":"10字内标题","prompt":"详细创作指令"}]`;

      const resPromise = aiChat([
        { role: 'system', content: '你是专业小说创作AI助手。全流程必须100%使用简体中文，只输出合法的标准JSON原生数组，严禁包含任何思考过程、Markdown标记或前缀后缀说明。' },
        { role: 'user', content: prompt }
      ], {
        maxTokens: 260,
        temperature: 0.2,
        signal: controller.signal,
      });

      const res = await resPromise;
      clearTimeout(timer);

      let text = (typeof res === 'string' ? res : (res as any)?.content || '').trim();
      // 快速提取 JSON 数组
      const jsonMatch = text.match(/\[[\s\S]*\]/);
      if (jsonMatch) {
        text = jsonMatch[0];
      }
      const parsed = JSON.parse(text);
      if (Array.isArray(parsed) && parsed.length > 0) {
        const customRecs: PageRecommendation[] = parsed.slice(0, 4).map((item: any) => ({
          icon: item.icon || '✨',
          label: item.label || '深度定制指令',
          payload: item.prompt || item.label || '请根据当前内容展开分析',
          type: 'send' as const,
        }));
        setPageRecommendations(customRecs);
        setIsAiCustomized(true);
        antdMessage.success('已根据当前屏幕内容为您实时定制灵感指令！');
      } else {
        throw new Error('返回格式不符合预期');
      }
    } catch (err: any) {
      clearTimeout(timer);
      console.warn('AI 推荐生成失败或超时，回退至智能自适应推荐', err);
      if (isTimedOut) {
        antdMessage.info('已结合屏幕实体为您快速切换至深度自适应推荐');
      } else {
        antdMessage.info('已结合屏幕实体为您切换至深度自适应推荐');
      }
      handleShuffleRecommendations();
    } finally {
      setIsGeneratingAIRecommendations(false);
    }
  }, [buildLiveContext, isGeneratingAIRecommendations, handleShuffleRecommendations]);

  const handleRecommendationClick = useCallback((rec: PageRecommendation) => {
    if (rec.type === 'command') {
      executeSlashCommand(rec.payload);
    } else {
      sendMessage(rec.payload);
    }
  }, [executeSlashCommand, sendMessage]);

  /* ---------- 键盘事件 ----------
     T-375：Enter 的提交语义与 IME 守卫已搬进 ComposerBar（孵化/创作用的同一份组件），
     本函数只剩「本面板私有的键盘动作」：/ 指令、# 上下文、@ 提及三个弹层的上下选择 /
     回车确认 / Esc 关闭。返回 true = 这次按键已被弹层消费，输入卡不再按 Enter 语义处理。 */
  const handleComposerKeyDown = useCallback((e: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
    if (state.showSlashMenu) {
      const allFiltered = [
        ...filteredCommands.map(c => ({ type: 'builtin' as const, name: c.item.name })),
        ...filteredCustomCmds.map(c => ({ type: 'custom' as const, key: c.item.key })),
      ];
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setState((s) => ({ ...s, slashSelectedIdx: (s.slashSelectedIdx + 1) % Math.max(allFiltered.length, 1) }));
        return true;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setState((s) => ({ ...s, slashSelectedIdx: (s.slashSelectedIdx - 1 + allFiltered.length) % Math.max(allFiltered.length, 1) }));
        return true;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setState((s) => ({ ...s, showSlashMenu: false }));
        return true;
      }
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        const selected = allFiltered[state.slashSelectedIdx] || allFiltered[0];
        if (selected) {
          if (selected.type === 'custom') {
            const cmd = filteredCustomCmds.find(c => c.item.key === selected.key);
            if (cmd) {
              setState((s) => ({ ...s, inputText: cmd.item.prompt, showSlashMenu: false }));
            }
          } else {
            executeSlashCommand(selected.name);
          }
        }
        return true;
      }
    }
    // # 上下文引用选择器快捷键
    if (state.showContextPicker) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setState((s) => ({ ...s, contextPickerIdx: (s.contextPickerIdx + 1) % Math.max(contextPickerOptions.length, 1) }));
        return true;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setState((s) => ({ ...s, contextPickerIdx: (s.contextPickerIdx - 1 + contextPickerOptions.length) % Math.max(contextPickerOptions.length, 1) }));
        return true;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setState((s) => ({ ...s, showContextPicker: false }));
        return true;
      }
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        const selected = contextPickerOptions[state.contextPickerIdx] || contextPickerOptions[0];
        if (selected) {
          void selectContextPickerItem(selected as any);
        }
        return true;
      }
    }
    // @ 专家角色提及快捷键
    if (state.showMentionMenu) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setState((s) => ({ ...s, mentionIdx: (s.mentionIdx + 1) % Math.max(mentionOptions.length, 1) }));
        return true;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setState((s) => ({ ...s, mentionIdx: (s.mentionIdx - 1 + mentionOptions.length) % Math.max(mentionOptions.length, 1) }));
        return true;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setState((s) => ({ ...s, showMentionMenu: false }));
        return true;
      }
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        const selected = mentionOptions[state.mentionIdx] || mentionOptions[0];
        if (selected) {
          selectMentionItem(selected);
        }
        return true;
      }
    }
    return false;
  }, [state.showSlashMenu, state.slashSelectedIdx, state.showContextPicker, state.contextPickerIdx, contextPickerOptions, selectContextPickerItem, state.showMentionMenu, state.mentionIdx, mentionOptions, selectMentionItem, executeSlashCommand, filteredCommands, filteredCustomCmds]);

  /* ---------- 输入卡提交（T-375）----------
     ComposerBar 只负责「按了什么键 = 什么语义」，发往哪里仍由本面板决定：
       · 空闲 Enter / 点发送 = 直接发（sendFromComposer）
       · 生成中 Enter = 入队 —— 排队只有一份实现（useMessageQueue），
         sendMessage 的 streaming 分支负责「入队 + 清空草稿 + 提示」，这里不重复实现；
       · Ctrl/Cmd + Enter = T-441 之后**只入队、不打断**（内核没有 steer 通道）。
     本面板**不**保留「生成中直接再发」：要插话有 Ctrl+Enter，再给 Enter 开第二条语义
     只会和孵化/创作漂开。 */
  const sendFromComposer = useCallback((text: string) => {
    if (stateRef.current.isGroupMode) {
      // 群聊没有排队通道（sendGroupMessage 生成中直接返回）——保持原样，不假装排上了
      void sendGroupMessage(text);
      return;
    }
    void sendMessage(text);
  }, [sendGroupMessage, sendMessage]);

  const enqueueFromComposer = useCallback((text: string) => {
    sendFromComposer(text);
  }, [sendFromComposer]);

  useEffect(() => {
    const onStartFusionSmelt = async (e: Event) => {
      const detail = (e as CustomEvent<{
        sessionId?: string;
        mode?: 'smelt' | 'open' | 'discuss';
        books?: Array<{ title: string; author?: string; category?: string }>;
        classification?: {
          channel?: string;
          category?: string;
          genre?: string;
          coreGenres?: string[];
          keyTags?: string[];
        };
        skillId?: string;
        skillTitle?: string;
        skillContent?: string;
        prompt?: string;
        chapterAttachments?: Array<{
          bookId: string;
          title: string;
          start: number;
          end: number;
          text: string;
          missing?: number[];
          truncated?: number[];
        }>;
        digestMode?: boolean;
        sourceDigests?: Array<{
          book_title: string;
          source_ref?: string;
          total_chars: number;
          chapter_count: number;
          chapters_toc?: string[];
          digest: string;
          opening_sample: string;
        }>;
        totalSourceChars?: number;
        marketCognition?: {
          markdown?: string;
          market_reference?: {
            themes?: string[];
            brainholes?: string[];
            idea_directions?: string[];
          };
        } | null;
      }>).detail;
      setMainViewTab('chat');
      setOpen(true);
      if (detail?.mode === 'open') {
        return;
      }
      // 兜底：事件未携带正文/骨架（例如工作台旧按钮、原创检查入口）时，从已落库的融合会话资产重建上下文；
      // 否则 AI 只能看到书名，会误判“本地无源书数据”。超过预算走分批提炼骨架 + 按需翻书工具。
      let effectiveAttachments = detail?.chapterAttachments;
      let effectiveDigestMode = Boolean(detail?.digestMode);
      let effectiveDigests = detail?.sourceDigests;
      let effectiveTotalSourceChars = detail?.totalSourceChars;
      let effectiveSkillId = detail?.skillId;
      let effectiveSkillTitle = detail?.skillTitle;
      let effectiveSkillContent = detail?.skillContent;
      if (
        detail?.sessionId
        && !(Array.isArray(effectiveAttachments) && effectiveAttachments.length > 0)
        && !(effectiveDigestMode && Array.isArray(effectiveDigests) && effectiveDigests.length > 0)
      ) {
        try {
          const sess = await getFusionSession(detail.sessionId);
          const sourceAssets = (sess?.assets ?? []).filter(
            (a) => a.selected !== false && String(a.content || '').trim().length > 0,
          );
          const totalChars = sourceAssets.reduce((s, a) => s + String(a.content || '').trim().length, 0);
          if (sourceAssets.length > 0) {
            effectiveTotalSourceChars = totalChars;
            if (totalChars > FUSION_TEXT_BUDGET) {
              const digestRes = await digestFusionSources(detail.sessionId);
              if (digestRes.digests.length > 0) {
                effectiveDigestMode = true;
                effectiveDigests = digestRes.digests;
                effectiveTotalSourceChars = digestRes.total_source_chars || totalChars;
              }
            } else {
              effectiveAttachments = sourceAssets.map((a) => {
                const refMatch = String(a.source_ref || '').match(/chapters?:(\d+)\s*-\s*(\d+)/i);
                const titleMatch = String(a.title || '').match(/第\s*(\d+)\s*[-~至]\s*(\d+)\s*章/);
                const start = Number(refMatch?.[1] || titleMatch?.[1] || 1);
                const end = Number(refMatch?.[2] || titleMatch?.[2] || start);
                return {
                  bookId: a.source_work_id || a.id,
                  title: a.source_work_title || a.title || '未命名作品',
                  start,
                  end,
                  text: String(a.content || ''),
                };
              });
            }
          }
        } catch (err) {
          console.warn('[GlobalAIAssistant] 重建融合源书上下文失败:', err);
        }
      }
      // 兜底：事件未携带挂载 Skill 正文时，按会话持久化的 skill_id 重新读取，
      // 避免从工作台复用入口/原创检查进入时把熔炼时选的 Skill 丢掉。
      if (!effectiveSkillContent && detail?.sessionId) {
        try {
          const sessSkill = await getFusionSession(detail.sessionId);
          const sessionSkillId = String(sessSkill?.skill_id || '').trim();
          if (sessionSkillId) {
            const sres = await skillApi.builtinDetail(sessionSkillId);
            const sc = String(sres?.data?.content || '');
            if (sc.trim()) {
              effectiveSkillId = sessionSkillId;
              effectiveSkillTitle = sessSkill?.skill_title
                || String((sres?.data?.meta as Record<string, unknown> | undefined)?.name || '')
                || sessionSkillId;
              effectiveSkillContent = sc;
            } else {
              console.warn('[GlobalAIAssistant] 会话挂载的 Skill 正文为空:', sessionSkillId);
            }
          }
        } catch (err) {
          console.warn('[GlobalAIAssistant] 重建融合挂载 Skill 失败:', err);
        }
      }
      // 若当前活跃会话不属于当前分区（例如残留了通用/他书会话），先切出干净会话再发熔炼指令
      const curState = stateRef.current;
      const curSess = curState.currentSessionId
        ? curState.sessions.find((s) => s.id === curState.currentSessionId) ?? null
        : null;
      if (curSess && !sessionBelongsToPartition(curSess)) {
        draftSessionRef.current = null;
        setState((prev) => ({ ...prev, currentSessionId: null, messages: [] }));
      }
      const bookList = Array.isArray(detail?.books) ? detail.books : [];
      const bookLines = bookList.map(
        (b, idx) => `${idx + 1}. 《${b.title}》${b.category ? ` · ${b.category}` : ''}${b.author ? `（${b.author}）` : ''}`,
      );
      const cls = detail?.classification;
      const clsParts: string[] = [];
      if (cls?.channel) clsParts.push(`频道：${cls.channel === 'female' ? '女频' : '男频'}`);
      if (cls?.category || cls?.genre) clsParts.push(`分类：${cls.genre || cls.category}`);
      if (Array.isArray(cls?.coreGenres) && cls.coreGenres.length > 0) {
        clsParts.push(`核心流派：${cls.coreGenres.join('、')}`);
      }
      if (Array.isArray(cls?.keyTags) && cls.keyTags.length > 0) {
        clsParts.push(`关键标签：${cls.keyTags.join('、')}`);
      }
      const clsBlock = clsParts.length > 0
        ? `【目标赛道与标签定位（请严格按此赛道与读者预期进行融书）】\n${clsParts.join('\n')}`
        : '';
      // 挂载 Skill 按需加载（渐进式披露）：正文不再整篇内联进提示词，只给索引入口，
      // 由 AI 在开工前调用技能工具（skill_load / skill_lookup）读取正文再执行。
      const skillBlock = effectiveSkillContent
        ? `【挂载梨白 Skill：${effectiveSkillTitle || effectiveSkillId || '未命名技能'}】技能 ID：${effectiveSkillId || '（未知）'}（正文约 ${String(effectiveSkillContent).length} 字，未随消息发送）。开工前必须先调用 skill_load(name="${effectiveSkillId}") 读取正文（失败改用 skill_lookup(skill_id="${effectiveSkillId}")；工具带命名空间时用 skill.load 或 lzh_tools_call(tool="skill_load", arguments={"name":"${effectiveSkillId}"})），并以其工作流/输出格式/字段契约为准；未读正文不得声称遵循。`
        : '';
      const isDigestMode = Boolean(effectiveDigestMode && Array.isArray(effectiveDigests) && effectiveDigests.length > 0);
      const sourceToolGuide = detail?.sessionId
        ? `\n\n【原书按需查证工具已就绪（session_id="${detail.sessionId}"）】本会话只落库了作者在选书面板中明确选定的章节范围（每本范围见下方各书标注）；任何讨论、拆解与引用都严禁超出该范围，禁止声称读过范围外章节。\n- read_fusion_source_chapter(session_id="${detail.sessionId}", book_title, chapter_number, end_chapter)：按书名+章号读原文（book_title 带不带《》都能匹配；不传章号默认读取该书选定范围）。单次返回有字数上限，若结果 has_more=true 必须按 next_chapter、end_chapter=next_end_chapter、start_char=next_start_char 继续调用（不可只传 next_chapter，否则会漏读后续章节），直到 has_more=false 才算读完该书。\n- search_fusion_source(session_id="${detail.sessionId}", query, book_title)：在选定范围原文内按关键词检索。\n硬性规则：若本轮未内联正文或仅附拆书骨架，开始分析前必须先用上述工具读完各本源书的选定章节；禁止未读原文就声称“本地无源书数据”，也禁止只读前几章就宣称读完全部选定章节。`
        : '';
      const digestBlocks = isDigestMode
        ? (effectiveDigests || []).map((d) => {
            const rangeMatch = String(d.source_ref || '').match(/chapters?:(\d+)\s*-\s*(\d+)/i);
            const rangeLabel = rangeMatch ? `第 ${rangeMatch[1]}-${rangeMatch[2]} 章` : `共 ${d.chapter_count} 章`;
            const tocLine = Array.isArray(d.chapters_toc) && d.chapters_toc.length > 0
              ? `【已选章节目录】${d.chapters_toc.slice(0, 40).join(' / ')}\n`
              : '';
            return `【超长源书全貌提炼：《${d.book_title}》（作者选定章节范围：${rangeLabel}；已落库 ${d.total_chars} 字 / ${d.chapter_count} 章）】\n${tocLine}【分批结构拆书骨架（仅覆盖选定章节）】\n${d.digest}\n\n【开篇原文样本（取自选定范围首章，仅供感受文风；不代表已读完全部选定章节）】\n${d.opening_sample}`;
          })
        : [];
      const chapterBlocks = !isDigestMode
        ? (Array.isArray(effectiveAttachments) ? effectiveAttachments : [])
            .map((item) => {
              const missing = Array.isArray(item.missing) && item.missing.length ? `\n未获取章节：${item.missing.join(',')}` : '';
              const truncated = Array.isArray(item.truncated) && item.truncated.length ? `\n残章/仅摘要章节：${item.truncated.join(',')}，禁止当作完整正文` : '';
              return `【本段为用户明确选择的小说正文：《${item.title}》第 ${item.start}-${item.end} 章】${missing}${truncated}\n${item.text}`;
            })
        : [];
      const digestRangeList = isDigestMode
        ? (effectiveDigests || []).map((d) => {
            const rm = String(d.source_ref || '').match(/chapters?:(\d+)\s*-\s*(\d+)/i);
            return `《${d.book_title}》${rm ? `第 ${rm[1]}-${rm[2]} 章` : `共 ${d.chapter_count} 章`}`;
          }).join('；')
        : '';
      const chapterContext = isDigestMode
        ? `本次选定源书总计约 ${((effectiveTotalSourceChars || 0) / 10000).toFixed(1)} 万字，已按作者选定章节范围落库并完成分批结构提炼。各本选定范围：${digestRangeList}。
【阅读纪律（必须遵守）】
1. 每本书只允许阅读/引用作者选定的章节范围；范围外章节不得阅读、不得引用、不得臆造。
2. 下方“拆书骨架”不是原文全文：正式拆解前，必须调用 read_fusion_source_chapter 逐本读完选定范围原文（单次有字数上限；返回 has_more=true 时按 next_chapter、end_chapter=next_end_chapter、start_char=next_start_char 继续，直到 has_more=false），不得只读前几章就下结论，也不得声称读完了未返回的章节。
3. search_fusion_source 仅用于在选定范围内定位关键词，不能替代通读。
${sourceToolGuide}\n\n${digestBlocks.join('\n\n')}`
        : chapterBlocks.length > 0
          ? `以下是用户为本轮熔炼明确选择的章节正文（仅这些章节可用）。只能依据这些正文与上方书籍信息分析，禁止声称读过未选择的章节或全书：${sourceToolGuide}\n\n${chapterBlocks.join('\n\n')}`
          : '';
      const marketCognition = detail?.marketCognition || null;
      const marketCognitionMarkdown = String(marketCognition?.markdown || '').slice(0, 22000);
      const marketCognitionBlock = marketCognitionMarkdown
        ? `【市场认知数据包（自动检索：榜单 + 昨日首秀 + 对标书选定章节正文；统计口径以其中标注日期为准）】\n${marketCognitionMarkdown}\n\n（以上为数据侧统计，禁止编造数据外内容；市场分析参考必须区分「数据侧参考」与你的判断）`
        : '';
      const marketRef = marketCognition?.market_reference;
      // 市场参考按行合并：把「同一模板 × N 个标签」压成一行，避免提示词里重复堆叠
      let marketCognitionPrompt = '';
      if (marketRef) {
        const hitTags: string[] = [];
        const otherBrainholes: string[] = [];
        for (const raw of marketRef.brainholes || []) {
          const line = String(raw || '').trim();
          if (!line) continue;
          const tagHit = line.match(/^「([^」]+)」标签在昨日首秀中高频出现/);
          if (tagHit) hitTags.push(`「${tagHit[1]}」`);
          else otherBrainholes.push(line);
        }
        const brainholeLines = [
          ...(hitTags.length ? [`高频标签：${hitTags.join('、')}（昨日首秀高频，可检查各自绑定的核心情绪与金手指形态）`] : []),
          ...otherBrainholes,
        ];
        marketCognitionPrompt = `【市场分析参考（数据侧兜底，可补充判断）】\n题材：${(marketRef.themes || []).join('、') || '无'}\n脑洞：${brainholeLines.join('；') || '无'}\n点子方向：${(marketRef.idea_directions || []).join('；') || '无'}`;
      }
      const smeltContract = [
        '【本轮市场认知与脑洞输出契约（必须遵守）】',
        effectiveSkillContent
          ? '以已挂载 Skill 的工作流/输出格式/字段契约为准；以下节奏仅在 Skill 未规定处作补充。'
          : '',
        marketCognitionMarkdown
          ? '1. 按八大维度（题材风口/书名包装/简介卖点/开篇黄金三章/金手指机制/主角人设/世界观规则/剧情循环与爽点节奏）拆解数据包里的真实榜单书，每维引真实书名或数字；另列 6~10 个候选脑洞（含淘汰+理由）并说明最终选中方向；每次输出末尾附「市场分析参考」（题材/脑洞/点子方向各 2~4 条）。'
          : '1. 本轮未附带榜单数据包：严禁编造任何榜单书名、排名或统计数字；直接依据选定源书原文拆解（题材/卖点/开篇/金手指/人设/世界观/爽点节奏），另列 6~10 个候选脑洞（含淘汰+理由）并说明最终选中方向。',
        '2. 阶段一（本轮）按「方向 → 方案 → 拍板」分步进行，禁止一次写完方案再问：',
        '① 读完原文先给 ≤15 行方向判断（源书可迁移基因+关键分歧点），立即用 ask_user_question 问 2-3 个方向选择题（金手指形态/世界规则基调/爽点重心/主角底色，每题 2-4 选项），结束本轮等我回答；',
        '② 收到回答后出 3-5 套差异化方案（换「故事发动机」不换皮）：每套含推荐标记、核心脑洞、一句话梗概、综合评分，2 个「1+1>2 交叉点」（证明单机制不够），3 个漏洞（规则冲突/收益套利/画风节奏）+ A/B 修复与采纳建议，以及「番茄一书两吃与短剧改编商业评估」（真人剧或 AI 漫剧/AI 剧、中老年银发或青年反差受众、同题材拥挤与完播风险；不以特效贵否定高概念，严禁编造数据）；末尾给 6 行并排拍板对比卡，随即用 ask_user_question 让我拍板（≥3 选项：选方案A/B/C，或 按推荐进入阶段二/换备选/需要微调），结束本轮等我回答；',
        '③ 确认方案后只展开选中那一套，输出可直接写入孵化项目的 20 项完整蓝图（1书名 2一句话高概念 3频道与分类标签 4目标读者与情绪代偿 5核心卖点 6 200字简介 7世界观 8金手指[触发条件/限制/代价] 9主角[欲望/恐惧/缺陷] 10核心反差 11核心对手 12关键配角关系 13开篇危机 14黄金前三章节奏 15剧情循环框架 16爽点机制与频率 17长线期待 18成长体系 19中后期高潮与地图 20商业评估[含短剧/漫剧改编适配]）+「短剧改编实操与风控方案」（前 3 集分集钩子、视觉外化、后段完播防扑街）；不重复前三套。',
        '3. 拍板/确认方向一律用 ask_user_question 提真选项（≥3 个），禁止正文末尾问一句；阶段一缺项当场补全，不用「轻量版/一条主线」代替，不提前展开 20 项，不贴源书角色类型标签或写伪精确数值；只依据数据包与选定章节，不引用/臆造范围外内容。',
      ].filter(Boolean).join('\n');
      const chapterSummary = isDigestMode
        ? `\n\n【本次已落库 ${digestBlocks.length} 本书共约 ${((effectiveTotalSourceChars || 0) / 10000).toFixed(1)} 万字（范围见上），已完成选定章节的分批提炼并开启按需翻书工具。】`
        : chapterBlocks.length > 0
          ? `\n\n【本次已附带 ${chapterBlocks.length} 本书的选定章节正文；AI 只能依据这些章节分析，未选章节不在本轮阅读范围。】`
          : '';
      const chapterSummaryWithMarket = marketCognitionBlock
        ? `${chapterSummary}\n\n【已附带市场认知数据包（榜单 + 昨日首秀 + 对标书正文，按所选章节范围抓取）。】`
        : chapterSummary;
      const smeltPrompt = [
        detail?.mode === 'discuss'
          ? '请继续围绕当前百书熔炉源作品与我讨论并优化融合方案：'
          : '请作为百书熔炉主控智能体，基于以下选定源作品启动分阶段融合创作：',
        clsBlock,
        bookLines.length > 0 ? `【选定源作品】\n${bookLines.join('\n')}` : '',
        isDigestMode ? `【作者选定章节范围（唯一可读范围）】\n${digestRangeList}` : '',
        skillBlock,
        marketCognitionPrompt,
        detail?.prompt ? `【作者补充要求】\n${detail.prompt}` : '',
        smeltContract,
      ]
        .filter(Boolean)
        .join('\n\n');
      window.setTimeout(() => {
        if (detail?.sessionId) {
          // 服务端组装上下文：对话框只显示一句短指令，长内容不进气泡/历史
          const shortText = detail?.mode === 'discuss'
            ? `继续讨论百书熔炼方案（${bookList.length} 本源书）`
            : `开始百书熔炼：${bookList.map((b) => `《${b.title}》`).join('、')}`;
          void sendMessage(shortText, undefined, {
            displayContent: shortText,
            fusionSessionId: detail.sessionId,
            fusionMeta: {
              classification: detail?.classification || {},
              prompt: detail?.prompt || '',
              skillId: effectiveSkillId || '',
            },
          });
          return;
        }
        void sendMessage(smeltPrompt, undefined, {
          ephemeralContext: [chapterContext, marketCognitionBlock].filter(Boolean).join('\n\n'),
          displayContent: smeltPrompt + chapterSummaryWithMarket,
        });
      }, 80);
    };
    window.addEventListener('global-ai:start-fusion-smelt', onStartFusionSmelt);
    return () => window.removeEventListener('global-ai:start-fusion-smelt', onStartFusionSmelt);
  }, [sendMessage, setOpen]);

  /* T-385：群聊里 Ctrl/Cmd+Enter 与 Enter 同义（T-354 那句 !state.isGroupMode 守卫）。
     T-375 把键位搬进 ComposerBar 后，共享件只知道 busy、不知道群聊 —— 直接把手势接到
     interruptAndSend 的话，插话走的是 sendMessage（单模型那条），句子会落进错的会话。
     分流放在 runComposerInterrupt（纯函数，真跑单测）里，这里只交出两条通道。 */
  const interruptFromComposer = useCallback((text: string) => {
    runComposerInterrupt(
      {
        isGroupMode: stateRef.current.isGroupMode,
        sendGroup: (t: string) => {
          void sendGroupMessage(t);
        },
        interruptAndSend,
      },
      text,
    );
  }, [sendGroupMessage, interruptAndSend]);

  /** 斜杠 / 上下文 / 提及三个弹层要按输入框位置定位，故把真实 textarea 交回去 */
  const handleComposerInputElement = useCallback((el: HTMLTextAreaElement | null) => {
    inputRef.current = el;
  }, []);

  /* ---------- 划词操作 ---------- */
  const handleSelectionAction = useCallback((action: SelectionAction) => {
    if (!state.selectionPopup) return;
    const text = state.selectionPopup.text;
    if (action.action === 'lock') {
      // 两次 getState() 不是同一个对象，三元里的收窄不跨调用 —— 先取出一次再判空。
      const storeNovel = useNovelStore.getState().currentNovel;
      const activeNovelId = currentNovel?.id ? String(currentNovel.id) : (storeNovel?.id ? String(storeNovel.id) : '');
      const res = addLockedSpanToPolicy(activeNovelId, text);
      if (res.ok) {
        antdMessage.success(res.message);
      } else {
        antdMessage.warning(res.message);
      }
      setState((s) => ({ ...s, selectionPopup: null }));
      return;
    }
    setOpen(true);
    setState((s) => ({ ...s, selectionPopup: null }));
    // 延迟发送，等面板打开
    setTimeout(() => {
      sendMessage(action.prompt + text);
    }, 350);
  }, [state.selectionPopup, sendMessage, currentNovel]);

  /* Aris 文字承接（P0-4）：归属 scope_key 与后端记忆隔离同口径，
     换项目/作品只显示本归属胶囊计数，不串台；无数据隐藏/如实显示。 */
  const arisScopeKey =
    !activeAIContext || aiContextDetached || !activeAIContext.targetId
      ? 'global'
      : activeAIContext.scope === 'editor'
        ? `novel:${activeAIContext.targetId}`
        : `project:${activeAIContext.targetId}`;
  const arisScopeLabel =
    activeAIContext && !aiContextDetached ? activeAIContext.targetTitle : null;
  const arisCarry = useArisCarry(arisScopeKey, state.currentSessionId || undefined);
  const arisCarrySummary = arisCarryLabel(arisCarry, arisScopeLabel);
  const arisMainWidth = Math.max(0, effectivePanelWidth - chatListWidth);
  const liveQuestionVisible =
    !!liveQuestion &&
    (!liveQuestion.sessionId ||
      liveQuestion.sessionId === state.currentSessionId ||
      liveQuestion.foreign === true);
  const liveQuestionCardRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (liveQuestionVisible) {
      liveQuestionCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [liveQuestionVisible, liveQuestion?.callId]);
  const arisStatus = liveQuestionVisible
    ? '等你拍板'
    : state.isStreaming
      ? state.messages.some((m) => m.status === 'tool-running')
        ? '正在调用工具'
        : '思考中'
      : '待机中';
  const arisStatusLine = arisScopeLabel
    ? `${arisStatus} · 《${arisScopeLabel}》`
    : `${arisStatus} · 通用对话`;
  const memoizedCSS = useMemo(() => getCSS(isDark), [isDark]);
  /* 批3 悬浮容器几何：面板不再常驻右栏挤压内容，改为浮层卡片 / 居中窗。
     消息流/提问卡/承接胶囊/确认卡全部保留，只换外层容器，后端零改。
     浮卡锚定悬浮球所在侧（球在左半屏则面板靠左），窄屏钳制不溢出。 */
  const viewportHeight = typeof window !== 'undefined' ? window.innerHeight : 1000;
  const floatCentered = floatMode === 'centered';
  const floatWidth = floatCentered
    ? Math.min(1080, Math.max(360, viewportWidth - 48))
    : Math.min(effectivePanelWidth, 880, Math.max(360, viewportWidth - 24));
  const floatHeight = floatCentered
    ? Math.min(880, Math.max(420, viewportHeight - 64))
    : Math.min(760, Math.max(420, viewportHeight - 110));
  const ballOnLeft = ballPos ? ballPos.x + 26 < viewportWidth / 2 : false;
  /* 面板拖动（2026-12-18 用户反馈「ai对话窗口无法移动」）：拖头部移动，
     位置持久化 panelPos，视口钳制（至少留头部可抓），双击头部回右下角默认位。
     居中窗模式不拖（展开/恢复按钮切换）；按钮/输入区不触发拖动。 */
  const clampPanelPos = (pos: { x: number; y: number }) => ({
    x: Math.max(-floatWidth + 120, Math.min(viewportWidth - 120, Math.round(pos.x))),
    y: Math.max(0, Math.min(viewportHeight - 48, Math.round(pos.y))),
  });
  const effectivePanelPos = !floatCentered
    ? (panelPos ? clampPanelPos(panelPos) : null)
    : null;
  /* 面板拖拽走命令式 transform + rAF 合并（2026-12-18 性能修复，沙箱实测
     修前 33.8fps / 98 长任务）：旧实现每个 pointermove 都 setPanelDragPos，
     本组件整树（消息流/列表/输入区）每事件重渲染一遍再改 left/top 布局。
     现拖拽中零 setState：rAF 节流只写 transform（合成层），松手才
     setPanelPos 提交一次。ai-panel-dragging 类同时关掉子树 backdrop-filter/
     动画/大阴影（见 GlobalAIAssistant.css.ts）。 */
  const handlePanelHeaderPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (floatCentered || e.button !== 0) return;
    if ((e.target as HTMLElement).closest('button, a, input, [role="tab"], [role="menuitem"]')) return;
    const el = panelRef.current;
    if (!el) return;
    const startX = e.clientX; const startY = e.clientY;
    const origin = effectivePanelPos ?? {
      x: ballOnLeft ? 18 : viewportWidth - floatWidth - 18,
      y: viewportHeight - floatHeight - 18,
    };
    const prevCssText = el.style.cssText;
    let moved = false;
    let raf: number | null = null;
    let lastX = startX; let lastY = startY;
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* 老 WebView 无 capture 也能靠 window 监听 */ }
    const applyTransform = () => {
      raf = null;
      const clamped = clampPanelPos({ x: origin.x + (lastX - startX), y: origin.y + (lastY - startY) });
      el.style.transform = `translate3d(${clamped.x - origin.x}px, ${clamped.y - origin.y}px, 0)`;
    };
    const onMove = (ev: PointerEvent) => {
      lastX = ev.clientX; lastY = ev.clientY;
      if (!moved) {
        if (Math.hypot(lastX - startX, lastY - startY) < 4) return;
        moved = true;
        el.classList.add('ai-panel-dragging');
        el.style.left = `${origin.x}px`; el.style.top = `${origin.y}px`;
        el.style.right = 'auto'; el.style.bottom = 'auto';
        el.style.willChange = 'transform';
        document.body.style.userSelect = 'none';
        document.body.style.cursor = 'grabbing';
      }
      if (raf === null) raf = requestAnimationFrame(applyTransform);
    };
    const cleanup = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      if (raf !== null) cancelAnimationFrame(raf);
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
    };
    const onUp = (ev: PointerEvent) => {
      cleanup();
      if (!moved) return;
      const finalPos = clampPanelPos({ x: origin.x + (ev.clientX - startX), y: origin.y + (ev.clientY - startY) });
      // left/top 先落终点再清 transform，React 重渲染前不跳回原位
      el.style.left = `${finalPos.x}px`; el.style.top = `${finalPos.y}px`;
      el.style.transform = ''; el.style.willChange = '';
      el.classList.remove('ai-panel-dragging');
      setPanelPos(finalPos);
    };
    const onCancel = () => {
      cleanup();
      if (moved) { el.style.cssText = prevCssText; el.classList.remove('ai-panel-dragging'); }
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
  };
  const floatShellStyle: React.CSSProperties = floatCentered
    ? {
        top: '50%', bottom: 'auto', left: '50%', right: 'auto',
        transform: 'translate(-50%, -50%)',
        height: floatHeight, maxHeight: 'calc(100vh - 48px)',
        borderRadius: 'var(--ds-radius-floating)',
        border: '1px solid var(--ds-border)',
        boxShadow: 'var(--ds-shadow-floating)',
      }
    : effectivePanelPos
    ? {
        top: effectivePanelPos.y, bottom: 'auto',
        left: effectivePanelPos.x, right: 'auto',
        height: floatHeight, maxHeight: 'calc(100vh - 96px)',
        borderRadius: 'var(--ds-radius-floating)',
        border: '1px solid var(--ds-border)',
        boxShadow: 'var(--ds-shadow-floating)',
      }
    : {
        top: 'auto', bottom: 18,
        left: ballOnLeft ? 18 : 'auto',
        right: ballOnLeft ? 'auto' : 18,
        height: floatHeight, maxHeight: 'calc(100vh - 96px)',
        borderRadius: 'var(--ds-radius-floating)',
        border: '1px solid var(--ds-border)',
        boxShadow: 'var(--ds-shadow-floating)',
      };
  const hasAnyModalOrPopup = Boolean(
    state.selectionPopup ||
    cmdManageVisible ||
    cmdEditVisible ||
    actionModalOpen ||
    artifactCanvasOpen ||
    modelManagerOpen,
  );

  // 未展开时只渲染悬浮球（批3）：聊天壳与 40KB <style> 仍零挂载，
  // 球是唯一常驻入口；嵌入式面板（孵化/创作）打开时球让位，不双入口叠压。
  if (!isOpen && !hasAnyModalOrPopup) {
    // A1：审批宿主常驻挂载——面板收起时通知弹窗分支必须活着，
    // 不能只在展开树里（旧实现收起期间工单整块不可见、TTL 内过期无人知）。
    if (embeddedOpen) return <ApprovalHost />;
    return (
      <>
        <ApprovalHost />
        <FloatingAssistantBall
          waiting={liveQuestionVisible || pendingApprovalCount > 0}
          pendingApprovalCount={pendingApprovalCount}
          onOpen={() => { setFloatMode('panel'); setOpen(true); }}
        />
      </>
    );
  }

  return createPortal(
    <>
      <style>{memoizedCSS}</style>

      {/* ===== 同屏面板（壳）：仅展开时挂载，关闭时零节点开销 ===== */}
      {isOpen && (
      <AssistantShell
        shellRef={panelRef}
        className={`ai-panel ai-panel-floating ${isOpen ? 'ai-panel-open' : ''} ${isResizingPanel ? 'ai-panel-dragging' : ''}`}
        width={floatWidth}
        style={floatShellStyle}
        open={isOpen}
        onResize={shellResizeEnabled ? handlePanelResizeStart : undefined}
        resizing={isResizingPanel}
        onClose={() => { setOpen(false); setState((s) => ({ ...s, showSlashMenu: false })); }}
        closeTitle="收起为悬浮球 (Esc)"
        closeIcon={
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        }
        ariaLabel="Aris · 梨白助手"
        onHeaderPointerDown={floatCentered ? undefined : handlePanelHeaderPointerDown}
        onHeaderDoubleClick={floatCentered ? undefined : (e) => {
          if ((e.target as HTMLElement).closest('button, a, input, [role="tab"]')) return;
          setPanelPos(null);
        }}
        /* 面板名三处同一句（T-329 ①）；页面名退为紧跟其后的上下文，不再顶替面板名 */
        title={
          <AiPanelTitle
            name="Aris · 梨白助手"
            status={arisStatusLine}
            statusTone={liveQuestionVisible ? 'waiting' : state.isStreaming ? 'busy' : 'idle'}
          />
        }
        /* T-343：模型选择搬进输入框底行（附件右边），顶栏不再有模型控件。
           用户原话：「把模型选择放在对话框中」。顶栏只留：标题 / 对话·轨迹 /
           搜索 / 导出 / 清空 / 用量 / 新对话 / 关闭。 */
        tabs={[
          { key: 'chat', label: '对话' },
          {
            key: 'trace',
            label: (
              <TrajectoryTabLabel
                count={traceEventsCount}
                active={mainViewTab === 'trace'}
                streaming={state.isStreaming}
              />
            ),
          },
        ]}
        tabsPlacement="inline"
        activeTab={mainViewTab}
        onTabChange={(key) => setMainViewTab(key as 'chat' | 'trace')}
        sidebarWidth={chatListWidth}
        sidebarClassName="ai-panel-sidebar"
        sidebar={
          <>
          {/* 折叠/展开按钮 — 贴合侧边栏右边缘（VS Code 式边栏切换图标）。
              视口放不下「列表 260 + 聊天列下限」时整项消失：
              留一个点开只会把聊天列压成一条缝的按钮，比没有按钮更糟 */}
          {chatListFits(viewportWidth) && (
          <button
            className="ai-sidebar-toggle-btn"
            onClick={toggleSidebarCollapsed}
            title={sidebarCollapsedEff ? '展开对话列表' : '收起对话列表'}
            aria-label={sidebarCollapsedEff ? '展开对话列表' : '收起对话列表'}
          >
            <PanelSidebarToggleIcon panelSide="left" hidden={sidebarCollapsedEff} size={12} />
          </button>
          )}
          {!sidebarCollapsedEff && (
          <>
          <GlobalChatListColumn
            draft={draftSession}
            draftPending={draftPending}
            sessions={(() => {
              const isEditorSess = (sess: ChatSession) =>
                sess.scope === 'editor' || (!sess.scope && Boolean(sess.novelId));
              const isFusionSess = (sess: ChatSession) =>
                (sess.title || '').includes('百书熔炉主控') ||
                (sess.messages || []).some((m) => typeof m.content === 'string' && m.content.includes('百书熔炉主控智能体'));
              // scope 优先：已改挂 editor 的熔炼会话不再靠启发式双显于孵化列表
              const isIncubationSess = (sess: ChatSession) =>
                sess.scope ? sess.scope === 'incubation'
                  : (isFusionSess(sess) || Boolean(sess.projectId));
              const isGlobalSess = (sess: ChatSession) =>
                sess.scope ? sess.scope === 'global'
                  : (!isFusionSess(sess) && !sess.projectId && !sess.novelId);

              const effectiveFilter =
                aiSessionFilter === 'context' && (!activeAIContext || aiContextDetached)
                  ? 'global'
                  : aiSessionFilter;

              if (effectiveFilter === 'editor') {
                return state.sessions.filter(isEditorSess);
              }
              if (effectiveFilter === 'incubation') {
                return state.sessions.filter(isIncubationSess);
              }
              if (effectiveFilter === 'global') {
                return state.sessions.filter(isGlobalSess);
              }
              if (effectiveFilter === 'all') {
                return state.sessions;
              }
              // effectiveFilter === 'context'（当前作品 / 当前项目）
              if (!activeAIContext || aiContextDetached) {
                return state.sessions.filter(isGlobalSess);
              }
              const targetScope = activeAIContext.scope;
              const targetTitle = activeAIContext.targetTitle?.trim();
              const targetId = activeAIContext.targetId?.trim();
              return state.sessions.filter((sess) => {
                const scopeOk = targetScope === 'incubation' ? isIncubationSess(sess) : isEditorSess(sess);
                if (!scopeOk) return false;
                const idHit = targetId
                  ? (targetScope === 'incubation'
                      ? String(sess.projectId || '') === targetId
                      : String(sess.novelId || '') === targetId)
                  : false;
                const titleHit = targetTitle
                  ? (sess.targetTitle === targetTitle || (sess.title || '').includes(targetTitle))
                  : false;
                // 熔炼会话没有 projectId（融合工作台触发时未绑项目），
                // 归属已是孵化就应出现在当前项目里，不能因缺 id 被过滤掉。
                const unboundIncubation = targetScope === 'incubation' && !sess.projectId;
                return idHit || titleHit || unboundIncubation;
              });
            })()}
            currentSessionId={state.currentSessionId}
            hasMessages={state.messages.length > 0}
            searchText={state.sessionSearchText}
            onSearchTextChange={(v) => setState((s2) => ({ ...s2, sessionSearchText: v }))}
            isDark={isDark}
            onNewChat={clearMessages}
            onSelect={switchToSession}
            onDelete={deleteSessionById}
            onRename={renameSession}
            onRegenerateTitle={regenerateSessionTitle}
            onPin={pinSession}
            onArchive={archiveSession}
            minWidthReached={atChatListMinWidth}
            contextFilterLabel={
              activeAIContext && !aiContextDetached
                ? (activeAIContext.scope === 'editor' ? '当前作品' : '当前项目')
                : undefined
            }
            sessionFilter={aiSessionFilter}
            onSessionFilterChange={setAISessionFilter}
          />
          {/* T-229：列表宽度的唯一把手，就在列表左外沿（= 面板左边界）。
              拖动时列表与面板同加同减 ⇒ 对话区宽度不变；面板级把手此时不渲染，
              避免同一位置出现两个做不同事的把手。 */}
          <ChatListResizeHandle
            listWidth={chatListWidth}
            panelWidth={panelWidth}
            viewportWidth={viewportWidth}
            onChange={(next) => setChatListAndPanelWidth(next.chatListWidth, next.panelWidth)}
            onReset={handleChatListReset}
            onCollapse={toggleSidebarCollapsed}
            isDark={isDark}
          />
          </>
          )}
          </>
        }
        /* ===== 头部一行（P0-3）：Aris 身份+状态 / 对话·轨迹 / ⋯ 更多（记忆/搜索/导出等低频）/ + 新对话 / 关闭 ===== */
        headerActions={
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <Dropdown
              trigger={['click']}
              placement="bottomRight"
              menu={{
                items: [
                  {
                    key: 'memory',
                    label: <span data-testid="memory-capsule-trigger">记忆胶囊</span>,
                    onClick: () => handleOpenMemory(),
                  },
                  {
                    key: 'search',
                    label: <span data-testid="message-search-trigger">搜索消息</span>,
                    onClick: () => { setShowSearchBar(true); setTimeout(() => searchInputRef.current?.focus(), 50); },
                  },
                  {
                    key: 'export',
                    label: (
                      <ExportConversationButton
                        variant="menu"
                        messages={state.messages}
                        title="AI 写作助手对话记录"
                        filenamePrefix="AI对话记录"
                        onExported={(filename) => antdMessage.success(exportDone(filename))}
                        onFailed={(reason) => {
                          if (reason === 'empty') antdMessage.warning('当前对话为空，暂无可导出的内容');
                          else antdMessage.error('导出失败，请稍后再试');
                        }}
                      />
                    ),
                  },
                  { type: 'divider' as const },
                  {
                    key: 'group',
                    label: (
                      <span data-testid="global-open-group">
                        {state.isGroupMode ? AI_PANEL_GROUP + ' · ' + state.selectedGroupModels.length : AI_PANEL_GROUP}
                      </span>
                    ),
                    onClick: () => setState((s) => ({ ...s, showGroupSelector: true })),
                  },
                  {
                    key: 'schedule',
                    label: (
                      <span data-testid="global-open-schedule">
                        定时提醒{agentSchedule.length > 0 ? ` ${agentSchedule.length}` : ''}
                      </span>
                    ),
                    onClick: () => setShowScheduleDrawer(true),
                  },
                  {
                    key: 'plan',
                    label: isPlanMode ? '关闭任务规划模式' : '开启任务规划模式',
                    onClick: () => setIsPlanMode((v) => !v),
                  },
                  {
                    key: 'artifacts',
                    label: artifactCanvasOpen ? '收起成果画布' : '打开成果画布',
                    onClick: () => setArtifactCanvasOpen((v) => !v),
                  },
                  { type: 'divider' as const },
                  {
                    key: 'copyAll',
                    label: '复制对话全文',
                    onClick: () => { void handleCopyConversation(); },
                  },
                  {
                    key: 'refresh',
                    label: '刷新当前会话',
                    disabled: state.isStreaming,
                    onClick: () => { void handleRefreshSession(); },
                  },
                ],
              }}
            >
              <button
                type="button"
                ref={setMemoryAnchorEl}
                data-testid="global-header-more"
                aria-label="更多操作"
                title="更多操作"
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  width: 26,
                  height: 26,
                  borderRadius: 6,
                  border: 'none',
                  background: 'transparent',
                  color: 'var(--ds-text-secondary)',
                  cursor: 'pointer',
                  fontSize: 15,
                  lineHeight: 1,
                }}
              >
                ⋯
              </button>
            </Dropdown>
            <button
              type="button"
              data-testid="assistant-float-expand"
              aria-label={floatCentered ? '恢复为悬浮面板' : '展开为居中对话窗'}
              title={floatCentered ? '恢复为悬浮面板' : '展开为居中对话窗'}
              onClick={() => setFloatMode(floatCentered ? 'panel' : 'centered')}
              style={{
                display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                width: 26, height: 26, borderRadius: 6, border: 'none',
                background: 'transparent', color: 'var(--ds-text-secondary)', cursor: 'pointer',
              }}
            >
              <Icon name={floatCentered ? 'minimize' : 'maximize'} size={14} />
            </button>
            {/* C-13：「−」与头部「×」同为收起为悬浮球，删其一，只留 × */}
            <AssistantHeaderTools
              testId="global-header-tools"
              tools={['newChat']}
              handlers={{
                newChat: clearMessages,
              }}
              state={{
                newChat: { disabled: state.isStreaming },
              }}
            />
          </div>
        }

        /* P0-3：原工具行取消——「引用上下文 / 直接干」移入输入区工具行，头部只剩一行 */
        composer={
          <>
            {/* P0-1 待回答跳转条：提问卡内嵌消息流，这里只留一条可跳回的小条，不遮正文 */}
            {liveQuestionVisible && (
              <button
                type="button"
                className="ai-pending-answer-bar"
                data-testid="global-pending-answer-bar"
                onClick={() =>
                  liveQuestionCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                }
              >
                <span aria-hidden="true">●</span>
                <span>待回答：Aris 在等你拍板，点这里跳到提问卡</span>
                <span aria-hidden="true" style={{ marginLeft: 'auto' }}>↑</span>
              </button>
            )}
            {/* T-348 审批卡片固定在输入区上方 */}
            {pendingActionMsgs.length > 0 && (
              <div
                data-testid="agent-action-dock-stack"
                data-placement="above-input"
                style={{ display: 'flex', flexDirection: 'column', gap: 6 }}
              >
                {pendingActionMsgs.slice(0, MAX_VISIBLE_ACTION_DOCKS).map((msg) => (
                  <AgentActionBottomDock
                    key={msg.id}
                    card={msg.actionCard!}
                    isDark={isDark}
                    onOpenModal={() => setActionModalOpen(true)}
                    onConfirmQuick={(selectedIds) =>
                      handleConfirmActionCard(msg.id, msg.actionCard!, selectedIds)
                    }
                    onCancelQuick={() =>
                      handleCancelActionCard(msg.id, msg.actionCard!)
                    }
                  />
                ))}
                {pendingActionMsgs.length > MAX_VISIBLE_ACTION_DOCKS && (
                  <button
                    type="button"
                    data-testid="agent-action-dock-more"
                    onClick={() => setActionModalOpen(true)}
                    style={{
                      alignSelf: 'flex-start',
                      background: 'none',
                      border: 'none',
                      padding: '2px 4px',
                      cursor: 'pointer',
                      fontSize: 11.5,
                      color: accent,
                    }}
                  >
                    {pendingActionMore(pendingActionMsgs.length - MAX_VISIBLE_ACTION_DOCKS)}
                  </button>
                )}
              </div>
            )}

            {/* A5：场景快捷指令空态也出现（新会话直接展开芯片；有对话后默认收成一行防重复） */}
            {activeAIContext && !aiContextDetached && !state.isStreaming && activeAIContext.quickPrompts && activeAIContext.quickPrompts.length > 0 && (
              !quickPromptsExpanded && state.messages.length > 0 ? (
                <div
                  data-testid="ai-context-quick-prompts"
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    padding: '0 2px 2px',
                  }}
                >
                  <button
                    type="button"
                    onClick={() => setQuickPromptsExpanded(true)}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      padding: '1px 6px',
                      borderRadius: 6,
                      border: 'none',
                      background: 'transparent',
                      color: 'var(--ds-text-tertiary)',
                      fontSize: 11,
                      lineHeight: '18px',
                      cursor: 'pointer',
                    }}
                  >
                    <span>快捷指令</span>
                    <span style={{ fontSize: 10 }}>▾</span>
                  </button>
                </div>
              ) : (
                <div
                  data-testid="ai-context-quick-prompts"
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    flexWrap: 'nowrap',
                    overflowX: 'auto',
                    scrollbarWidth: 'none',
                    gap: 5,
                    padding: '0 2px 4px',
                  }}
                >
                  {activeAIContext.quickPrompts.map((qp) => (
                    <button
                      key={qp.id}
                      type="button"
                      onClick={() => {
                        setQuickPromptsExpanded(false);
                        const hasSelection = Boolean(window.getSelection()?.toString().trim());
                        if (!qp.requiresSelection || hasSelection) {
                          void sendMessage(qp.prompt);
                          return;
                        }
                        Modal.confirm({
                          title: '没有选中正文',
                          content: '要以本章最后一段为处理对象吗？也可以先选中正文，再点这个指令。',
                          okText: '引用最后一段',
                          cancelText: '去选中',
                          onOk: () => {
                            const editorEl = document.querySelector('.tiptap [contenteditable]') as HTMLElement | null;
                            const paragraphs = editorEl?.querySelectorAll('p');
                            const last = paragraphs && paragraphs.length ? paragraphs[paragraphs.length - 1] : null;
                            if (last) {
                              const range = document.createRange();
                              range.selectNodeContents(last);
                              const selection = window.getSelection();
                              selection?.removeAllRanges();
                              selection?.addRange(range);
                            }
                            // 等 DOM 选区同步一拍再发送，确保适配器读到选区
                            window.setTimeout(() => { void sendMessage(qp.prompt); }, 0);
                          },
                        });
                      }}
                      style={{
                        flexShrink: 0,
                        whiteSpace: 'nowrap',
                        padding: '2px 8px',
                        borderRadius: 999,
                        border: '1px solid var(--ds-border)',
                        background: 'var(--ds-surface)',
                        color: 'var(--ds-text-secondary)',
                        fontSize: 11,
                        lineHeight: '18px',
                        cursor: 'pointer',
                      }}
                    >
                      {qp.label}
                    </button>
                  ))}
                  {state.messages.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setQuickPromptsExpanded(false)}
                      style={{
                        flexShrink: 0,
                        whiteSpace: 'nowrap',
                        padding: '2px 6px',
                        borderRadius: 6,
                        border: 'none',
                        background: 'transparent',
                        color: 'var(--ds-text-tertiary)',
                        fontSize: 11,
                        lineHeight: '18px',
                        cursor: 'pointer',
                      }}
                    >
                      收起 ▴
                    </button>
                  )}
                </div>
              )
            )}

            {/* T-354 排队区在输入框正上方 */}
            <MessageQueuePanel
              items={messageQueue}
              paused={messageQueuePaused}
              onEdit={updateQueuedMessage}
              onSendNow={handleSendQueuedNow}
              onDelete={removeFromQueue}
            />

            {/* 拖拽上传落点 */}
            <div
              data-testid="global-composer-dropzone"
              className={`ai-input-dropzone${isDragOver ? ' ai-drag-over' : ''}`}
              onDragOver={handleDragOver}
              onDragLeave={handleDragLeave}
              onDrop={handleDrop}
            >
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept=".txt,.md,.json,.csv,.js,.ts,.tsx,.jsx,.py,.java,.c,.cpp,.h,.css,.html,.xml,.yaml,.yml,.log,.png,.jpg,.jpeg,.webp,.gif"
                style={{ display: 'none' }}
                onChange={handleFileSelect}
              />

              {/* P0-7 任务 / 目标 / 定时提醒 */}
              <AgentTaskStrip
                todo={agentTodo}
                goal={agentGoal}
                goalPending={agentGoalPending}
                scheduleCount={agentSchedule.length}
                onOpenSchedule={() => setShowScheduleDrawer(true)}
                onGoalAction={handleGoalAction}
                hideSchedule
              />

              {/* P1-1 子代理 / 工作流 / 后台作业 */}
              <AgentRuntimePanel state={agentRuntime} onControl={(prompt) => { void sendMessage(prompt); }} />

              <AgentScheduleDrawer
                open={showScheduleDrawer}
                items={agentSchedule}
                onClose={() => setShowScheduleDrawer(false)}
                onDelete={handleScheduleDelete}
                onCreate={handleScheduleCreate}
                onRefresh={handleScheduleRefresh}
              />

              {/* P0-3 等待回答卡片（已浮到输入区上方） */}

              <ComposerBar
                testId="global-composer"
                inputTestId="global-input"
                sendTestId="global-send"
                attachTestId="global-attach"
                value={state.inputText}
                onChange={(next) => updateInputValue(next)}
                onSend={sendFromComposer}
                onEnqueue={enqueueFromComposer}
                onInterrupt={interruptFromComposer}
                onStop={handleStopClick}
                busy={state.isStreaming}
                placeholder="直接说出你的需求，输入 @ 添加标签页或提及专家..."
                isDark={isDark}
                modelId={currentModelId || undefined}
                onModelChange={handleChatModelChange}
                showCount
                enableVoice
                compact
                capsuleSlot={
                  <>
            {/* V10 上下文锚定标签区 */}
            {state.contextAnchors.length > 0 && (
              <div className="ai-context-anchors">
                {state.contextAnchors.map((anchor, idx) => (
                  <span key={idx} className="ai-context-anchor-tag">
                    <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
                    <span className="ai-context-anchor-label">{anchor.label}</span>
                    <button className="ai-context-anchor-close" onClick={() => removeContextAnchor(idx)} title="移除引用">✕</button>
                  </span>
                ))}
              </div>
            )}

            {/* V10/V16 附件标签网格 */}
            {state.attachments.length > 0 && (
              <div className="ai-attachments-grid">
                {state.attachments.map((file) => (
                  <div key={file.id} className="ai-attachment-tag" title={`文件附件 (${file.size})，发送时将附加到消息中`}>
                    <div className="ai-attachment-header">
                      <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
                      <span className="ai-attachment-name">{file.name}</span>
                      <span className="ai-attachment-size">{file.size}</span>
                      <button
                        className="ai-attachment-inline-btn"
                        onClick={() => toggleInlineText(file.id)}
                        title={showInlineText.has(file.id) ? '折叠为附件' : '在文本字段中显示'}
                      >
                        {showInlineText.has(file.id) ? '折叠' : '显示'}
                      </button>
                      <button className="ai-attachment-close" onClick={() => removeAttachment(file.id)} title="移除附件">✕</button>
                    </div>
                    {showInlineText.has(file.id) && (
                      <div className="ai-attachment-inline-text">
                        {file.isImage ? (
                          <img src={file.content} alt={file.name} style={{ maxWidth: '100%', maxHeight: '200px', borderRadius: '4px' }} />
                        ) : (
                          <pre>{file.content.slice(0, 10000)}{file.content.length > 10000 ? '...' : ''}</pre>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {/* 引用预览条 */}
            {state.replyDraft && (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '4px 10px',
                  marginBottom: 4,
                  background: 'var(--ds-surface-hover)',
                  borderRadius: 6,
                  borderLeft: `2px solid ${accent}`,
                  fontSize: 11,
                }}
              >
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="9 17 4 12 9 7"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/></svg>
                <span style={{ color: textSecondary, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  引用 <strong style={{ color: accent }}>{state.replyDraft.author}</strong>：{state.replyDraft.snippet}
                </span>
                <button
                  onClick={handleCancelReply}
                  style={{ background: 'none', border: 'none', cursor: 'pointer', color: textSecondary, fontSize: 14, padding: 0, lineHeight: 1 }}
                  title="取消引用"
                >✕</button>
              </div>
            )}

              {/* 当前标签页自动分享栏 + @ 额外挂载的标签页（对标 Chrome Gemini 侧边栏） */}
              <div
                data-testid="global-tab-share-bar"
                style={{
                  display: 'flex',
                  flexWrap: 'nowrap',
                  alignItems: 'center',
                  gap: 6,
                  overflowX: 'auto',
                  scrollbarWidth: 'none',
                  flex: '1 1 auto',
                  minWidth: 0,
                  marginBottom: 0,
                }}
              >
                {!shareCurrentTab && (
                  <button
                    type="button"
                    data-testid="global-tab-share-off"
                    onClick={() => setShareCurrentTab(true)}
                    title="当前页引用默认关（正文/页面环境不自动进模型）；点此显式引用当前页"
                    style={{
                      display: 'inline-flex', alignItems: 'center', gap: 4,
                      padding: '3px 8px', borderRadius: 999,
                      background: 'transparent', border: '1px dashed var(--ds-border)',
                      fontSize: 11, color: 'var(--ds-text-tertiary)', cursor: 'pointer', flexShrink: 0,
                    }}
                  >
                    + 引用当前页（默认关）
                  </button>
                )}
                {shareCurrentTab ? (
                  <div
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 6,
                      maxWidth: '100%',
                      padding: '4px 10px',
                      borderRadius: 999,
                      background: 'var(--ds-surface-hover)',
                      border: '1px solid var(--ds-border)',
                      fontSize: 12,
                      color: 'var(--ds-text-primary)',
                    }}
                    title="本次提问将带上当前页面的环境信息（不含章节正文）；点击右侧 × 可暂停引用"
                  >
                    <span style={{ flexShrink: 0 }}>{activeTabShareIcon}</span>
                    <span
                      style={{
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      已引用当前页“{activeTabShareLabel}”
                    </span>
                    <button
                      type="button"
                      onClick={() => setShareCurrentTab(false)}
                      title="暂停引用当前页"
                      style={{
                        background: 'none',
                        border: 'none',
                        cursor: 'pointer',
                        color: 'var(--ds-text-tertiary)',
                        padding: '0 2px',
                        fontSize: 12,
                        lineHeight: 1,
                        flexShrink: 0,
                      }}
                    >
                      ✕
                    </button>
                  </div>
                ) : null}

                {extraSharedTabs.map((tab) => (
                  <div
                    key={tab.key}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 5,
                      maxWidth: 190,
                      padding: '3px 9px',
                      borderRadius: 999,
                      background: 'var(--ds-surface-selected)',
                      border: '1px solid var(--ds-accent)',
                      fontSize: 11,
                      color: 'var(--ds-accent)',
                    }}
                    title={`已通过 @ 添加标签页：${tab.title}`}
                  >
                    <span style={{ flexShrink: 0 }}>{getTabKindIcon(tab)}</span>
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {tab.title}
                    </span>
                    <button
                      type="button"
                      onClick={() => setExtraSharedTabKeys((prev) => prev.filter((k) => k !== tab.key))}
                      title="移除此标签页"
                      style={{
                        background: 'none',
                        border: 'none',
                        cursor: 'pointer',
                        color: 'var(--ds-accent)',
                        padding: '0 1px',
                        fontSize: 11,
                        lineHeight: 1,
                        flexShrink: 0,
                      }}
                    >
                      ✕
                    </button>
                  </div>
                ))}

                {openEditorTabs.length > 1 && (
                  <button
                    type="button"
                    onClick={() => {
                      const nextVal = state.inputText.endsWith('@') ? state.inputText : `${state.inputText}@`;
                      updateInputValue(nextVal);
                      inputRef.current?.focus();
                    }}
                    title="输入 @ 即可添加其他打开的标签页到本次对话"
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 3,
                      padding: '3px 8px',
                      borderRadius: 999,
                      background: 'transparent',
                      border: '1px solid var(--ds-border)',
                      fontSize: 11,
                      color: 'var(--ds-text-secondary)',
                      cursor: 'pointer',
                    }}
                  >
                    <span>+</span>
                    <span>@标签页</span>
                  </button>
                )}

                {contextManifestOwner?.sessionId === state.currentSessionId
                  && (lastFrontendContextItems.length + (lastContextManifest?.items.length || 0)) > 0 && (
                  <button
                    type="button"
                    data-testid="global-context-manifest-trigger"
                    onClick={() => setContextManifestOpen(true)}
                    title="查看本轮 AI 实际收到的上下文清单"
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      padding: '3px 8px',
                      borderRadius: 999,
                      background: 'transparent',
                      border: '1px solid var(--ds-border)',
                      fontSize: 11,
                      color: 'var(--ds-text-secondary)',
                      cursor: 'pointer',
                    }}
                  >
                    <span>本轮上下文</span>
                    <span>{lastFrontendContextItems.length + (lastContextManifest?.items.length || 0)} 项</span>
                  </button>
                )}
              </div>

                  </>
                }
                onAttach={() => fileInputRef.current?.click()}
                attachDisabled={state.isStreaming}
                afterAttach={
                  <>
                    <ComposerWebSearchToggle
                      mode={webSearchMode}
                      onChange={setWebSearchMode}
                      disabled={state.isStreaming}
                    />
                    <ComposerLeaderModeToggle enabled={leaderMode} onChange={setLeaderMode} disabled={state.isStreaming} />
                    <ComposerAuthorRulesToggle
                      mode={authorRulesMode}
                      onChange={setAuthorRulesMode}
                      disabled={state.isStreaming}
                      novelId={authorRulesNovelId}
                      unavailableReason={authorRulesUnavailableReason}
                    />
                    {/* P0-3：引用上下文 + 放手程度从原工具行移入输入工具行（同一行） */}
              <div style={{ position: 'relative', flexShrink: 0 }}>
                <button
                  type="button"
                  data-testid="global-context-anchor"
                  data-tooltip={AI_PANEL_CONTEXT_HINT}
                  aria-label={AI_PANEL_CONTEXT + '：' + AI_PANEL_CONTEXT_HINT}
                  aria-expanded={showContextAnchorMenu}
                  onClick={() => setShowContextAnchorMenu(v => !v)}
                  style={aiPanelToolButtonStyle(showContextAnchorMenu, false)}
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
                    <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
                  </svg>
                  <span>{AI_PANEL_CONTEXT}</span>
                </button>
                {showContextAnchorMenu && (
                  <>
                    <div style={{ position: 'fixed', top: 0, left: 0, right: 0, bottom: 0, zIndex: DS_Z.antdPopupBase }} onClick={() => setShowContextAnchorMenu(false)} />
                    <div className="ai-context-anchor-dropdown">
                      <div className="ai-context-anchor-dropdown-header">{AI_PANEL_CONTEXT_MENU_TITLE}</div>
                      {/* 「上传文件素材」这一条删掉了：它与输入区的「附件」同一件事，
                          同一屏两个入口正是用户说的「面板信息混乱」。 */}
                      <button className="ai-context-anchor-dropdown-item" onClick={() => { setShareCurrentTab(true); setShowContextAnchorMenu(false); }}>
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="9" y1="21" x2="9" y2="9"/></svg>
                        <span>引用当前页面</span>
                      </button>
                      {/* A8：菜单按 scope——创作才给章节/角色/世界观，孵化给阶段草稿，通用/解绑明示 */}
                      {activeAIContext?.scope === 'editor' && !aiContextDetached ? (
                        <>
                      <button className="ai-context-anchor-dropdown-item" disabled={!currentChapter?.content} title={!currentChapter?.content ? '当前无章节正文可引用' : undefined} style={!currentChapter?.content ? { opacity: 0.45, cursor: 'not-allowed' } : undefined} onClick={() => { addContextAnchor('chapter'); setShowContextAnchorMenu(false); }}>
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
                        <span>引用当前章节正文</span>
                      </button>
                      <button className="ai-context-anchor-dropdown-item" onClick={() => { addContextAnchor('characters'); setShowContextAnchorMenu(false); }}>
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
                        <span>关联活跃角色设定</span>
                      </button>
                      <button className="ai-context-anchor-dropdown-item" onClick={() => { addContextAnchor('world'); setShowContextAnchorMenu(false); }}>
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
                        <span>附带世界观知识点</span>
                      </button>
                        </>
                      ) : activeAIContext?.scope === 'incubation' && !aiContextDetached ? (
                        <button className="ai-context-anchor-dropdown-item" data-testid="context-anchor-incubation" onClick={() => { addContextAnchor('incubation'); setShowContextAnchorMenu(false); }}>
                          <span>引用当前阶段草稿与蓝图{activeAIContext.subLabel ? `（${activeAIContext.subLabel}）` : ''}</span>
                        </button>
                      ) : (
                        <div data-testid="context-anchor-unbound-note" style={{ padding: '6px 10px', fontSize: 11.5, lineHeight: 1.5, color: 'var(--ds-text-tertiary)', maxWidth: 240 }}>
                          {aiContextDetached && activeAIContext
                            ? '已解绑上下文：章节/角色/世界观引用已关，点上下文胶囊恢复绑定。'
                            : missingAIContext
                              ? missingAIContext.reason
                              : '通用对话未绑定作品/项目：章节、角色、世界观引用到创作或孵化页绑定后出现。'}
                        </div>
                      )}
                    </div>
                  </>
                )}
              </div>
                    <AgentPermissionPicker isDark={isDark} />
                  </>
                }
                onKeyDownIntercept={handleComposerKeyDown}
                onInputContextMenu={handleInputContextMenu}
                onInputElement={handleComposerInputElement}
                footerRight={
                  <>
                    {state.contextAnchors.length > 0 && (
                      <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', opacity: 0.8 }}>
                        已挂载 {state.contextAnchors.length} 个锚点
                      </span>
                    )}
                    <ContextMeter
                      novelId={authorRulesNovelId}
                      chapterId={activeAIContext?.scope === 'editor' && !aiContextDetached ? activeAIContext.chapterId : undefined}
                      modelId={currentModelId || undefined}
                      messages={state.messages}
                      draft={state.inputText}
                      sessionStats={sessionStats}
                      actualProviderUsage={latestAssistantUsage}
                    />
                  </>
                }
              />

              <InputContextMenu
                menu={inputContextMenu}
                isDark={isDark}
                onClose={closeInputContextMenu}
                onAction={handleInputContextMenuAction}
              />
            </div>
          </>
        }
      >

        {/* 模型配置展开面板 */}
        <AssistantModelConfigPanel
          open={modelConfigOpen}
          currentModelId={currentModelId}
          models={models}
          textSecondary={textSecondary}
          textTertiary={textTertiary}
          accent={accent}
          onNavigate={navigate}
        />

        {/* ===== J.A.R.V.I.S 执行状态栏 ===== */}
        {activeIntention && (
          <JarvisCognitiveBar
            activeIntention={activeIntention}
            isStreaming={state.isStreaming}
          />
        )}

        {/* ===== Phase 3: 消息搜索栏 ===== */}
        {showSearchBar && (
          <MessageSearchBar
            query={searchQuery}
            onQueryChange={(q) => { setSearchQuery(q); setSearchMatchIdx(0); }}
            matchCount={searchScope === 'all' ? crossSessionMatches.length : searchMatchIds.length}
            matchIndex={searchScope === 'all' ? 0 : searchMatchIdx}
            placeholder={searchScope === 'all' ? '跨所有历史会话搜索...' : '搜索当前会话消息...'}
            scopeLabel={searchScope === 'all' ? '跨会话' : '本会话'}
            scopeActive={searchScope === 'all'}
            onToggleScope={() => { setSearchScope((v) => (v === 'current' ? 'all' : 'current')); setSearchMatchIdx(0); }}
            onPrev={searchScope === 'current' ? () => {
              if (searchMatchIds.length === 0) return;
              const next = (searchMatchIdx - 1 + searchMatchIds.length) % searchMatchIds.length;
              setSearchMatchIdx(next);
              document.getElementById(`msg-${searchMatchIds[next]}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
            } : undefined}
            onNext={searchScope === 'current' ? () => {
              if (searchMatchIds.length === 0) return;
              const next = (searchMatchIdx + 1) % searchMatchIds.length;
              setSearchMatchIdx(next);
              document.getElementById(`msg-${searchMatchIds[next]}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
            } : undefined}
            onClose={() => { setShowSearchBar(false); setSearchQuery(''); setSearchMatchIdx(0); }}
            inputRef={searchInputRef}
            onKeyDown={handleSearchKeyDown}
            testId="global-message-search"
          />
        )}

        {/* 跨会话搜索匹配结果浮层 (Qoder 范式) */}
        {showSearchBar && searchScope === 'all' && searchQuery.trim().length > 0 && (
          <CrossSessionSearchDropdown
            isDark={isDark}
            matches={crossSessionMatches}
            onSelectMatch={(sessionId, messageId) => {
              switchToSession(sessionId);
              setShowSearchBar(false);
              setTimeout(() => {
                document.getElementById(`msg-${messageId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
              }, 300);
            }}
          />
        )}

        {/* Aris 承接条：胶囊计数真实、点开五段记忆卡；上下文绑定控件同行右侧 */}
        <ArisCarryBar
          carry={arisCarry}
          scopeLabel={arisScopeLabel}
          narrow={arisMainWidth < 520}
          trailing={!activeAIContext && missingAIContext ? (
            <span
              data-testid="ai-context-missing-pill"
              title={missingAIContext.reason}
              style={{
                display: 'inline-flex', alignItems: 'center', gap: 4, maxWidth: 190,
                padding: '1px 7px', borderRadius: 999, fontSize: 11, lineHeight: '18px',
                border: '1px solid var(--ds-warning, var(--ds-border))',
                color: 'var(--ds-text-secondary)', whiteSpace: 'nowrap',
                overflow: 'hidden', textOverflow: 'ellipsis',
              }}
            >
              {missingAIContext.scope === 'editor' ? '未绑定作品' : '未绑定孵化项目'}
            </span>
          ) : activeAIContext ? (
            <span
              data-testid="ai-context-pill"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                maxWidth: 155,
                padding: '1px 7px',
                borderRadius: 999,
                fontSize: 11,
                lineHeight: '18px',
                border: '1px solid ' + (aiContextDetached ? 'var(--ds-border)' : 'var(--ds-accent)'),
                color: aiContextDetached ? 'var(--ds-text-tertiary)' : 'var(--ds-accent)',
                background: aiContextDetached ? 'transparent' : 'var(--ds-accent-soft, transparent)',
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
              title={
                aiContextDetached
                  ? `已临时切换为通用对话，点击恢复绑定《${activeAIContext.targetTitle}》`
                  : `${activeAIContext.scope === 'editor' ? '创作' : '孵化'} · 《${activeAIContext.targetTitle}》${activeAIContext.subLabel ? ` · ${activeAIContext.subLabel}` : ''}`
              }
            >
              {aiContextDetached ? (
                <button
                  type="button"
                  onClick={() => setAIContextDetached(false)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: 'inherit',
                    fontSize: 11,
                    padding: 0,
                    cursor: 'pointer',
                  }}
                >
                  通用 · 恢复
                </button>
              ) : (
                <>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {activeAIContext.targetTitle}
                    {activeAIContext.subLabel ? ` · ${activeAIContext.subLabel}` : ''}
                  </span>
                  <button
                    type="button"
                    aria-label="临时切为通用对话"
                    onClick={() => setAIContextDetached(true)}
                    style={{
                      border: 'none',
                      background: 'transparent',
                      color: 'inherit',
                      fontSize: 12,
                      lineHeight: 1,
                      padding: '0 0 0 2px',
                      cursor: 'pointer',
                      flexShrink: 0,
                    }}
                  >
                    ×
                  </button>
                </>
              )}
            </span>
          ) : undefined}
        />

        {/* DeepSeek Harness 风格：对话 / 轨迹 / Agent 任务规划模式 (Plan Mode) 切换 */}
        {mainViewTab === 'trace' ? (
          <AssistantTrajectoryView
            /* C-21：不传 onClose——头部「对话」页签就是回路，轨迹页内不再重复「回到对话」 */
            model={currentModelId || undefined}
            prompts={state.messages.filter((m) => m.role === 'user').map((m) => m.content)}
            chatSessionId={state.currentSessionId || undefined}
          />
        ) : isPlanMode ? (
          <div style={{ flex: 1, height: '100%', overflowY: 'auto', padding: 12 }}>
            <AgentPlanModePanel
              goal={planGoal}
              steps={planSteps}
              taskId={planTaskId}
              isExecuting={isPlanExecuting}
              isGenerating={isPlanGenerating}
              onExecuteStep={handleExecutePlanStep}
              onApproveStep={handleApprovePlanStep}
              onRejectStep={handleRejectPlanStep}
              onExecuteAll={handleExecuteAllPlanSteps}
              onRegeneratePlan={handleRegeneratePlan}
              onRefreshStatus={handleRefreshPlanStatus}
              onOpenArtifact={() => setArtifactCanvasOpen(true)}
              onClose={() => setIsPlanMode(false)}
              isDark={isDark}
            />
          </div>
        ) : (
          <div style={{ display: 'flex', flex: 1, minHeight: 0, position: 'relative', overflow: 'hidden' }}>
            <div className="ai-panel-messages" ref={messagesContainerRef} onScroll={handleMessagesScroll} style={{ position: 'relative', flex: 1 }}>
          {/* ===== 骨架屏加载 ===== */}
          {sessionLoading ? (
            <div className="ai-skeleton-list">
              {[1, 2, 3].map((i) => (
                <div key={i} className="ai-skeleton-msg">
                  <div className="ai-skeleton-avatar" />
                  <div style={{ flex: 1 }}>
                    <div className="ai-skeleton-line" style={{ width: '60%' }} />
                    <div className="ai-skeleton-line" style={{ width: '90%' }} />
                    <div className="ai-skeleton-line" style={{ width: '40%' }} />
                  </div>
                </div>
              ))}
            </div>
          ) : state.messages.length === 0 ? (
            <AssistantEmptyState
              currentModelId={currentModelId}
              models={models}
              isAiCustomized={isAiCustomized}
              locationPathname={location.pathname}
              activeTabTitle={activeTabShareLabel}
              pageRecommendations={pageRecommendations}
              isGeneratingAIRecommendations={isGeneratingAIRecommendations}
              onRecommendationClick={handleRecommendationClick}
              onGenerateAIRecommendations={handleGenerateAIRecommendations}
              onShuffleRecommendations={handleShuffleRecommendations}
              carrySummary={arisCarrySummary}
              onCarryAction={(kind) => {
                if (kind === 'memory') {
                  handleOpenMemory();
                } else if (kind === 'continue') {
                  updateInputValue('继续上次的进度：');
                  inputRef.current?.focus();
                } else {
                  updateInputValue('新开一个选题：');
                  inputRef.current?.focus();
                }
              }}
            />
          ) : (
            <>
            {/* 多选引用工具栏 */}
            {state.selectedMsgIds.size > 0 && (
              <div style={{
                margin: '4px 0 8px', padding: '6px 12px', borderRadius: 8,
                background: 'var(--ds-surface-hover)',
                border: `1px solid ${accent}`,
                display: 'flex', alignItems: 'center', gap: 8,
              }}>
                <span style={{ fontSize: 12, color: accent, fontWeight: 600 }}>
                  已选 {state.selectedMsgIds.size} 条消息
                </span>
                <button
                  style={{ fontSize: 11, padding: '2px 8px', borderRadius: 4, border: 'none', background: accent, color: 'var(--ds-text-inverse)', cursor: 'pointer' }}
                  onClick={handleQuoteSelected}
                >
                  引用选中
                </button>
                <button
                  style={{ fontSize: 11, padding: '2px 8px', borderRadius: 4, border: 'none', background: 'transparent', color: textSecondary, cursor: 'pointer' }}
                  onClick={handleClearSelection}
                >
                  取消
                </button>
              </div>
            )}
            {/* 群聊实时进度条 V1 取消支持 */}
            {state.groupProgress?.visible && (
              <div style={{
                margin: '4px 0 8px', padding: '8px 12px', borderRadius: 8,
                background: 'var(--ds-surface-hover)',
                border: `1px solid ${state.groupProgress.color || 'var(--ds-info)'}`,
                display: 'flex', flexDirection: 'column', gap: 6,
              }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <div style={{
                    width: 14, height: 14, borderRadius: '50%',
                    border: `2px solid ${state.groupProgress.color || 'var(--ds-info)'}`,
                    borderTopColor: state.groupProgress.color || 'var(--ds-info)',
                    animation: state.groupProgress.phase === 'cancelled' ? 'none' : 'aiSpin 0.8s linear infinite',
                  }} />
                  <span style={{ fontSize: 12, fontWeight: 600, color: state.groupProgress.color || 'var(--ds-info)', flex: 1 }}>
                    {state.groupProgress.message}
                  </span>
                  {state.groupProgress.total > 0 && (
                    <span style={{ fontSize: 11, color: textSecondary, fontWeight: 600 }}>
                      {state.groupProgress.completed}/{state.groupProgress.total}
                    </span>
                  )}
                  {state.isStreaming && (
                    <button
                      onClick={() => {
                        if (abortControllerRef.current) {
                          abortControllerRef.current.abort();
                          // groupChatStream 的 AbortSignal 已绑定，取消后核心会产出 cancelled 事件
                        } else {
                          stopGeneration();
                        }
                      }}
                      style={{ fontSize: 11, padding: '2px 8px', borderRadius: 4, border: `1px solid ${textTertiary}`, background: 'transparent', color: textTertiary, cursor: 'pointer' }}
                    >
                      取消
                    </button>
                  )}
                </div>
                {/* 进度条 */}
                {state.groupProgress.total > 0 && (
                  <div style={{
                    height: 3, borderRadius: 2, background: 'var(--ds-border)',
                    overflow: 'hidden',
                  }}>
                    <div style={{
                      width: `${(state.groupProgress.completed / state.groupProgress.total) * 100}%`,
                      height: '100%',
                      background: state.groupProgress.phase === 'cancelled' ? 'var(--ds-error)' : state.groupProgress.color || 'var(--ds-info)',
                      borderRadius: 2,
                      transition: 'width 0.3s ease',
                    }} />
                  </div>
                )}
              </div>
            )}
            {state.messages.map((msg, msgIdx) => {
              // 判断是否是最后一条非 system 消息
              const lastNonSystemMsg = [...state.messages].reverse().find((m) => m.role !== 'system');
              const manifestForThisMessage = contextManifestOwner?.sessionId === state.currentSessionId
                && contextManifestOwner.messageId === msg.id;
              const contextItemsForMessage = manifestForThisMessage ? lastFrontendContextItems : [];
              const contextManifestForMessage = manifestForThisMessage ? lastContextManifest : null;
              const contextItemCountForMessage = contextItemsForMessage.length
                + (contextManifestForMessage?.items.length || 0);
              const isLastNonSystem = lastNonSystemMsg?.id === msg.id;
              const isStreaming = msg.status === 'streaming';
              // 重试按钮：仅最新助手消息，非流式，非全局流式
              const canRetry = isLastNonSystem && !isStreaming && !state.isStreaming && msg.role === 'assistant';
              // 编辑按钮：只有用户消息能编辑（T-353：AI 消息没有回退，它只有「重新生成」）。
              // 最新一条不出现：那一轮还没产生回复，改它没有意义。
              // T-357：流式期间整颗按钮都不出现（防并发），点了也不会就地编辑。
              const canEditMessage = msg.role === 'user' && !isLastNonSystem && !state.isStreaming;
              // 这条正在就地编辑：气泡里换成输入框，其它操作按钮同时收起
              const isEditingThisMessage = editingMsgId === msg.id;

              // Phase 3: 搜索高亮
              const isSearchMatch = searchQuery && searchMatchIds.includes(msg.id);
              const isCurrentMatch = isSearchMatch && searchMatchIds[searchMatchIdx] === msg.id;

              // Phase 3: 消息分组 — 与前一条同角色消息紧凑排列
              const prevMsg = msgIdx > 0 ? state.messages[msgIdx - 1] : null;
              const isGrouped = prevMsg && prevMsg.role === msg.role && !msg.isGroup && !prevMsg.isGroup;

              return (
              <div
                key={msg.id}
                id={`msg-${msg.id}`}
                className={`ai-message ai-message-${msg.role} ai-message-with-actions${isEditingThisMessage ? ' ai-message-editing' : ''}${isGrouped ? ' ai-message-grouped' : ''}${isLastNonSystem && msg.role === 'assistant' ? ' ai-message-latest' : ''}${isCurrentMatch ? ' ai-msg-search-current' : isSearchMatch ? ' ai-msg-search-match' : ''}`}
                style={{
                  // CSS 虚拟滚动：消息数 > 50 时启用 content-visibility，跳过不可见区域的渲染
                  ...(state.messages.length > 50 ? {
                    contentVisibility: 'auto' as const,
                    containIntrinsicSize: 'auto 200px',
                  } : {}),
                  ...(state.selectedMsgIds.has(msg.id) ? {
                    background: 'var(--ds-surface-hover)',
                    outline: `2px solid ${accent}80`,
                    borderRadius: 8,
                  } : {}),
                }}
                onContextMenu={(e) => handleContextMenu(e, msg.id)}
                onClick={(e) => handleMsgCtrlClick(msg.id, e)}
              >
                {/* 头像位只表达一个事实：这条是哪家的模型答的。
                    原先没有模型时兜底显示的那个「梨」形象徽标已删
                    （2026-10-02 用户指出"AI 助手形象"漏删）——没模型就没身份，
                    宁可没有头像，也不摆一个装饰性形象占位。 */}
                {msg.role === 'assistant' && !msg.isGroup && !isGrouped
                  && currentModelId && models.find((m) => m.id === currentModelId) && (
                  <div className="ai-message-avatar">
                    <ProviderAvatar
                      provider={models.find((m) => m.id === currentModelId)!.provider}
                      size={20}
                      withBorder
                    />
                  </div>
                )}
                {/* ===== 群聊消息：多模型时间线 ===== */}
                {msg.isGroup ? (
                  <AssistantMessageGroupView
                    msg={msg}
                    isStreaming={state.isStreaming}
                    groupRounds={state.groupRounds}
                    isDark={isDark}
                    textSecondary={textSecondary}
                    onGroupSingleRetry={handleGroupSingleRetry}
                    onDeleteMessage={handleDeleteMessage}
                    onAdoptProposal={(prop) => {
                      const artId = `art-${Date.now()}`;
                      antdMessage.success(`已把【${prop.modelName}·${prop.roleTitle}】方案放入画布（未写入作品设定）`);
                      setArtifacts((prev) => [
                        {
                          id: artId,
                          title: `群聊方案·${prop.roleTitle}`,
                          type: 'chapter_text',
                          content: prop.fullContent || prop.proposalSummary,
                          createdAt: new Date().toISOString(),
                          versions: [
                            {
                              versionIndex: 1,
                              content: prop.fullContent || prop.proposalSummary,
                              createdAt: new Date().toISOString(),
                              summary: `采纳多模型圆桌【${prop.roleTitle}】首发方案`,
                            },
                          ],
                        },
                        ...prev,
                      ]);
                      setActiveArtifactId(artId);
                      setArtifactCanvasOpen(true);
                    }}
                  />
                ) : (
                <>
                {/* ===== 普通消息 ===== */}
                {msg.interrupted && (
                  <div style={{
                    fontSize: 12, color: 'var(--ds-warning)',
                    margin: '4px 0', padding: '4px 8px',
                    border: '1px solid var(--ds-border)', borderRadius: 6,
                  }}>
                    生成中断（刷新或关闭窗口），已保留中断前的内容与步骤，可继续追问。
                  </div>
                )}
                <AssistantMessageItem
                  msg={msg}
                  isEditingThisMessage={isEditingThisMessage}
                  editTextareaRef={editTextareaRef}
                  editingMessage={editingMessage}
                  onEditDraftChange={handleEditDraftChange}
                  onEditKeyDown={handleEditKeyDown}
                  onCancelEditMessage={handleCancelEditMessage}
                  onSaveEditMessage={handleSaveEditMessage}
                  accent={accent}
                  textSecondary={textSecondary}
                  isDark={isDark}
                  onProactiveAction={(action, mId) => { void handleProactiveAction(action, mId); }}
                  onOpenActionModal={() => setActionModalOpen(true)}
                  onConfirmActionCard={(msgId, card, selectedNovelIds) =>
                    handleConfirmActionCard(msgId, card, selectedNovelIds)
                  }
                  onCancelActionCard={(msgId, card) => handleCancelActionCard(msgId, card)}
                  navigate={navigate}
                  onQuoteMessage={handleQuoteMessage}
                  onForkFromMessage={(msgId) => { void forkFromMessage(msgId); }}
                  currentSessionId={state.currentSessionId}
                  onCopyMessage={handleCopyMessage}
                  onSendToCanvas={(targetMsg) => {
                    const text = (targetMsg.content || targetMsg.partialContent || '').trim();
                    if (!text) return;
                    const firstLine = text.split('\n').find((l) => l.trim())?.replace(/^#+\s*/, '').trim() || 'AI 创作成果';
                    const title = firstLine.length > 24 ? `${firstLine.slice(0, 24)}…` : firstLine;
                    const artId = `art-msg-${targetMsg.id}`;
                    setArtifacts((prev) => {
                      if (prev.some((a) => a.id === artId)) return prev;
                      return [
                        {
                          id: artId,
                          title,
                          type: 'chapter_text',
                          content: text,
                          createdAt: new Date().toISOString(),
                          wordCount: text.length,
                          versions: [
                            {
                              versionIndex: 1,
                              content: text,
                              createdAt: new Date().toISOString(),
                              summary: '来自对话回复',
                            },
                          ],
                        },
                        ...prev,
                      ];
                    });
                    setActiveArtifactId(artId);
                    setArtifactCanvasOpen(true);
                  }}
                  onDeleteMessage={handleDeleteMessage}
                  onStartEditMessage={(msgId) => handleStartEditMessage(msgId)}
                  canEditMessage={canEditMessage}
                  canRetry={canRetry}
                  onRetryLastMessage={handleRetryLastMessage}
                  onRegenerate={(msgId) => handleRegenerate(msgId)}
                  onSwitchUserAlternative={handleSwitchUserAlternative}
                  onSwitchAlternative={handleSwitchAlternative}
                  onAnswerQuestion={(text) => {
                    // 答完即收起消息里的历史提问卡，避免卡片一直留在页面上
                    setState((s) => ({
                      ...s,
                      messages: s.messages.map((m) =>
                        m.userQuestions && m.userQuestions.length > 0 ? { ...m, userQuestions: undefined } : m
                      ),
                    }));
                    void sendMessage(text);
                  }}
                  contextItemCount={msg.role === 'assistant' && msg.id === lastNonSystemMsg?.id
                    ? contextItemCountForMessage
                    : 0}
                  onOpenContext={msg.role === 'assistant' && msg.id === lastNonSystemMsg?.id && contextItemCountForMessage > 0
                    ? () => setContextManifestOpen(true)
                    : undefined}
                  onOpenSkills={msg.role === 'assistant' && msg.id === lastNonSystemMsg?.id
                    ? (skillIds) => openSkillPanel(
                      skillIds.length > 0 ? skillIds : undefined,
                      skillIds.length === 1 ? skillIds[0] : undefined,
                      '本轮调用的技能',
                    )
                    : undefined}
                  isStreaming={isStreaming}
                  isLatestAssistantMsg={msg.role === 'assistant' && msg.id === lastNonSystemMsg?.id}
                  hideUserQuestions={!!liveQuestion}
                  followUpSuggestions={
                    !state.isStreaming &&
                    msg.role === 'assistant' &&
                    msg.status === 'done' &&
                    msg.id === state.messages[state.messages.length - 1]?.id
                      ? deriveFollowUpSuggestions(msg.content || '', {
                          pathname: location.pathname,
                          tabTitle: activeTabShareLabel,
                          lastUserMessage: [...state.messages.slice(0, msgIdx)]
                            .reverse()
                            .find((m) => m.role === 'user')?.content || '',
                        })
                      : undefined
                  }
                  onFollowUpClick={(prompt) => { void sendMessage(prompt); }}
                  contextMessageActions={
                    msg.role === 'assistant' &&
                    msg.status === 'done' &&
                    Boolean(msg.content?.trim()) &&
                    activeAIContext &&
                    activeAIContext.messageActions &&
                    activeAIContext.messageActions.length > 0 ? (
                      <div
                        data-testid="ai-context-message-actions"
                        style={{
                          display: 'flex',
                          flexWrap: 'wrap',
                          alignItems: 'center',
                          gap: 6,
                          marginTop: 8,
                        }}
                      >
                        {activeAIContext.messageActions.map((act) => (
                          <button
                            key={act.id}
                            type="button"
                            disabled={aiContextDetached}
                            data-detached={aiContextDetached || undefined}
                            title={aiContextDetached ? '已解绑上下文，写回已关；点上方上下文胶囊恢复绑定' : act.title || act.label}
                            onClick={() => { if (!aiContextDetached) void act.onClick(msg.content, msg.id); }}
                            style={{
                              padding: '3px 10px',
                              borderRadius: 6,
                              border: '1px solid ' + (aiContextDetached ? 'var(--ds-border)' : 'var(--ds-accent)'),
                              background: aiContextDetached ? 'transparent' : 'var(--ds-accent-soft, transparent)',
                              color: aiContextDetached ? 'var(--ds-text-tertiary)' : 'var(--ds-accent)',
                              fontSize: 11.5,
                              fontWeight: 500,
                              lineHeight: 1.4,
                              cursor: aiContextDetached ? 'not-allowed' : 'pointer',
                              opacity: aiContextDetached ? 0.6 : 1,
                              whiteSpace: 'nowrap',
                            }}
                          >
                            {act.label}
                          </button>
                        ))}
                        {aiContextDetached && (
                          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                            已解绑，写回已关
                          </span>
                        )}
                      </div>
                    ) : null
                  }
                />
                </>
                )}
              </div>
              );
            })
            }
            </>
          )}

          {/* ===== 思考中指示器：AI 正在处理但尚未开始流式输出 ===== */}
          {state.isStreaming && !state.messages.some(m => m.status === 'streaming' || m.status === 'tool-running') && (
            <div className="ai-message ai-message-assistant" style={{ padding: '4px 0' }}>
              {/* 与消息列表同一口径：只有"哪家模型在答"这个事实值得占头像位，
                  「梨」形象徽标已删（2026-10-02 用户指出漏删） */}
              {currentModelId && models.find((m) => m.id === currentModelId) && (
                <div className="ai-message-avatar">
                  <ProviderAvatar
                    provider={models.find((m) => m.id === currentModelId)!.provider}
                    size={20}
                    withBorder
                  />
                </div>
              )}
              <div className="ai-message-body">
                <div className="ai-message-content">
                  <div className="ai-breath" role="status" aria-live="polite">
                    <span className="ai-breath-dot" />
                    <span className="ai-breath-text">正在思考</span>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* P0-5：卡片协议内嵌区（choice/question/confirm/progress/result，
              状态以服务端 agent_cards 表为准，刷新可恢复） */}
          <AgentCardRenderer sessionId={String(state.currentSessionId || '')} />

            {/* P0-1 提问卡内嵌消息流尾部：不浮层遮挡正文；只在提问所属会话显示，跨会话不飘移 */}
            {liveQuestionVisible && liveQuestion && (
              <div
                data-testid="global-live-question"
                data-placement="inline"
                className="ai-live-question-inline"
                ref={liveQuestionCardRef}
              >
                <QuestionCard
                  key={liveQuestion.callId || 'live-question'}
                  questions={liveQuestion.questions}
                  onAnswer={() => {}}
                  onSubmit={handleLiveAnswer}
                  onCancel={() => {
                    if (liveQuestion.callId) {
                      markQuestionAnswered(String(liveQuestion.callId));
                      const _sid = String(liveQuestion.sessionId || stateRef.current.currentSessionId || '').trim();
                      if (_sid) void answerChatQuestion(_sid, liveQuestion.callId, []).catch(() => {});
                    }
                    setLiveQuestion(null);
                  }}
                />
              </div>
            )}


          <div ref={messagesEndRef} />

          {/* 右键 AI 指令菜单 */}
          <AIContextMenu
            contextMenu={state.contextMenu}
            isDark={isDark}
            onClose={handleCloseContextMenu}
            onAction={handleContextMenuAction}
          />

          {/* T-348：记忆胶囊 = 锚在头部按钮下方的弹层（portal + fixed 定位）。
              原来这里是挂在这个滚动容器里的 position:absolute 抽屉（width 固定 320、
              zIndex 100），于是被消息容器裁掉一半、压住正文、窗口一窄就偏出可视区。
              弹层自己算对齐 / 越界 / 高度上限（见 MemoryCapsule.computeMemoryPopoverRect）。 */}
          <AssistantMemoryDrawer
            open={state.showMemoryDrawer}
            anchor={memoryAnchorEl}
            onClose={() => setState((s) => ({ ...s, showMemoryDrawer: false }))}
            memoryTab={memoryTab}
            setMemoryTab={setMemoryTab}
            episodicMemories={episodicMemories}
            episodicSearch={episodicSearch}
            onSearchEpisodic={handleSearchEpisodic}
            onDeleteEpisodic={handleDeleteEpisodic}
            onClearAllEpisodic={handleClearAllEpisodic}
            memories={state.memories}
            onDeleteMemory={handleDeleteMemory}
            isDark={isDark}
            accent={accent}
            textSecondary={textSecondary}
            textTertiary={textTertiary}
          />
            </div>
            {/* T-348：「滚动到最新消息」挪到对话区底部居中（输入框上方），
                不再浮在消息区右上角压住正文、也不再和顶栏图标混在一起。
                它挂在对话容器内部（对话区 row 的绝对定位子元素），不参与消息滚动。 */}
            {state.messages.length > 0 && (
              <ScrollToLatestButton visible={showScrollBtn} onClick={scrollToBottom} />
            )}
            {/* 对话记录轮次节点导航轨：固定在面板右侧，避免遮挡左侧对话列表展开按钮 */}
            {conversationTurns.length >= 1 && (
              <ConversationTurnTimeline
                turns={conversationTurns}
                activeTurnId={activeTurnId || conversationTurns[conversationTurns.length - 1]?.id}
                hoveredTurnId={hoveredTurnId}
                onHoverTurn={setHoveredTurnId}
                onSelectTurn={jumpToTurn}
                isDark={isDark}
              />
            )}
          </div>
        )}

        {/* 斜杠命令、# 上下文选择器、@ 专家提及菜单 */}
        <SlashAndContextMenus
          slashMenuPos={slashMenuPos}
          showSlashMenu={state.showSlashMenu}
          slashSelectedIdx={state.slashSelectedIdx}
          filteredCommands={filteredCommands}
          filteredCustomCmds={filteredCustomCmds}
          onOpenManageCommands={() => {
            setState((s) => ({ ...s, showSlashMenu: false }));
            setCmdManageVisible(true);
          }}
          onSelectSlashIdx={(idx) => setState((s) => ({ ...s, slashSelectedIdx: idx }))}
          onExecuteSlashCommand={executeSlashCommand}
          onSelectCustomCommand={(prompt) => setState((s) => ({ ...s, inputText: prompt, showSlashMenu: false }))}
          showContextPicker={state.showContextPicker}
          contextPickerIdx={state.contextPickerIdx}
          contextPickerOptions={contextPickerOptions}
          onSelectContextPickerIdx={(idx) => setState((s) => ({ ...s, contextPickerIdx: idx }))}
          onSelectContextPickerItem={selectContextPickerItem}
          showMentionMenu={state.showMentionMenu}
          mentionIdx={state.mentionIdx}
          mentionOptions={mentionOptions}
          onSelectMentionIdx={(idx) => setState((s) => ({ ...s, mentionIdx: idx }))}
          onSelectMentionItem={selectMentionItem}
        />

        {/* 群聊模型选择器 Modal */}
        <GroupModelSelectorModal
          open={state.showGroupSelector}
          isGroupMode={state.isGroupMode}
          models={models}
          selectedGroupModels={state.selectedGroupModels}
          groupRounds={state.groupRounds}
          groupMode={state.groupMode || 'auto'}
          groupReviewerModelId={state.groupReviewerModelId || ''}
          accent={accent}
          textSecondary={textSecondary}
          onClose={() => setState((s) => ({ ...s, showGroupSelector: false }))}
          onExitGroupChat={() => {
            setState((s) => ({ ...s, showGroupSelector: false, isGroupMode: false, selectedGroupModels: [], groupReviewerModelId: '' }));
            antdMessage.info('已退出多模型群聊');
          }}
          onSelectGroupRounds={(r) => setState((s) => ({ ...s, groupRounds: r }))}
          onSelectGroupMode={(m) => setState((s) => ({ ...s, groupMode: m }))}
          onSelectReviewerModel={(id) => setState((s) => ({ ...s, groupReviewerModelId: id }))}
          onToggleModel={(m) => {
            const isSelected = state.selectedGroupModels.some((sm) => sm.id === m.id);
            setState((s) => {
              if (isSelected) {
                return {
                  ...s,
                  selectedGroupModels: s.selectedGroupModels.filter((sm) => sm.id !== m.id),
                  // 评审模型被移出群聊 ⇒ 回到默认（第一个模型），避免留一个失效 id
                  groupReviewerModelId: s.groupReviewerModelId === m.id ? '' : s.groupReviewerModelId,
                };
              }
              if (s.selectedGroupModels.length >= 5) {
                antdMessage.warning('最多选择 5 个模型');
                return s;
              }
              return {
                ...s,
                selectedGroupModels: [...s.selectedGroupModels, {
                  id: m.id, provider: m.provider || 'default', name: m.name || m.model || m.id, modelId: m.model,
                }],
              };
            });
          }}
          onConfirmGroupChat={() => {
            if (state.selectedGroupModels.length < 2) {
              antdMessage.warning('至少选择 2 个模型');
              return;
            }
            setState((s) => ({ ...s, showGroupSelector: false, isGroupMode: true }));
            antdMessage.success(`群聊已开启：${state.selectedGroupModels.length} 个模型，${state.groupRounds} 轮讨论`);
          }}
        />

        {/* T-354：原「消息队列 (N)」小块删除 —— 排队区现在在输入框上方（composer 内）。 */}
      </AssistantShell>
      )}

      {/* A1：审批宿主常驻（展开态卡片插输入区上方；与收起态同一宿主、独占槽防双挂） */}
      <ApprovalHost />
      {/* 统一外围模态弹窗与抽屉宿主 */}
      <AssistantModalsHost
        cmdManageVisible={cmdManageVisible}
        setCmdManageVisible={setCmdManageVisible}
        cmdEditVisible={cmdEditVisible}
        setCmdEditVisible={setCmdEditVisible}
        editingCmd={editingCmd}
        setEditingCmd={setEditingCmd}
        editForm={editForm}
        setEditForm={setEditForm}
        customSlashCommands={customSlashCommands}
        setCustomSlashCommands={setCustomSlashCommands}
        selectionPopup={state.selectionPopup}
        onSelectAction={handleSelectionAction}
        actionModalOpen={actionModalOpen}
        setActionModalOpen={setActionModalOpen}
        latestPendingMsg={latestPendingMsg}
        onConfirmActionCard={(msgId, card, selectedIds) =>
          handleConfirmActionCard(msgId, card, selectedIds)
        }
        onCancelActionCard={(msgId, card) =>
          handleCancelActionCard(msgId, card)
        }
        isDark={isDark}
        artifactCanvasOpen={artifactCanvasOpen}
        setArtifactCanvasOpen={setArtifactCanvasOpen}
        artifacts={artifacts}
        setArtifacts={setArtifacts}
        activeArtifactId={activeArtifactId}
        currentNovel={currentNovel}
        onSendToAssistant={(content, title) => {
          const prompt = title
            ? `请基于成果物《${title}》继续深化和润色：\n\n${content}`
            : `请基于这份成果物继续深化和润色：\n\n${content}`;
          updateInputValue(prompt);
          setArtifactCanvasOpen(false);
          antdMessage.info('已将成果物送入对话输入框，可直接发给 AI 助手');
        }}
        modelManagerOpen={modelManagerOpen}
        setModelManagerOpen={setModelManagerOpen}
      />

      {/* 认知 L4：本轮上下文清单（后端 context_manifest 如实上报，正文不会静默出现） */}
      <Modal
        open={contextManifestOpen}
        onCancel={() => setContextManifestOpen(false)}
        footer={null}
        title="本轮上下文（AI 实际收到的内容）"
        width={520}
      >
        {(() => {
          const items = contextManifestOwner?.sessionId === state.currentSessionId
            ? [...lastFrontendContextItems, ...(lastContextManifest?.items || [])]
            : [];
          if (!items.length) {
            return <div style={{ fontSize: 13, color: 'var(--ds-text-tertiary)' }}>本轮还没有上下文清单。</div>;
          }
          return (
            <div data-testid="global-context-manifest">
              <div style={{ marginBottom: 10, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                引擎：{lastContextManifest?.engine || '未知'} · 共 {items.length} 项
              </div>
              {items.map((it) => {
                const expanded = expandedContextItemId === it.id;
                return (
                  <div key={it.id} style={{ padding: '7px 0', borderBottom: '1px solid var(--ds-border)', fontSize: 13 }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                      <button
                        type="button"
                        onClick={() => { if (it.preview || it.detail) setExpandedContextItemId(expanded ? null : it.id); }}
                        title={it.preview || it.detail ? (expanded ? '收起明细' : '展开查看明细') : undefined}
                        style={{
                          background: 'none',
                          border: 'none',
                          padding: 0,
                          textAlign: 'left',
                          color: 'var(--ds-text-primary)',
                          fontSize: 13,
                          cursor: it.preview || it.detail ? 'pointer' : 'default',
                        }}
                      >
                        {it.label}{(it.preview || it.detail) ? (expanded ? ' ▾' : ' ▸') : ''}
                      </button>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, color: 'var(--ds-text-tertiary)', fontSize: 12 }}>
                        <span>
                          {typeof it.chars === 'number' && it.chars > 0
                            ? `${it.chars} 字`
                            : it.chars === 0 ? '不注入'
                            : it.kind === 'always' ? '每轮固定' : '自动'}
                        </span>
                        {it.id === 'evolution' && (
                          <Switch
                            size="small"
                            checked={aiContextEvolutionEnabled}
                            onChange={setAiContextEvolutionEnabled}
                            aria-label="四维创作经验注入开关"
                          />
                        )}
                        {['memory', 'memory_evidence', 'global_capsule', 'scope_capsule', 'task_state'].includes(it.id) && (
                          <Switch
                            size="small"
                            checked={aiMemoryRecallEnabled}
                            onChange={setAiMemoryRecallEnabled}
                            aria-label="跨会话记忆注入开关（整组）"
                          />
                        )}
                        {it.id === 'workbench_contract' && (
                          <Switch
                            size="small"
                            checked={aiWorkbenchContractEnabled}
                            onChange={setAiWorkbenchContractEnabled}
                            aria-label="工作台契约注入开关"
                          />
                        )}
                      </span>
                    </div>
                    {expanded && (it.preview || it.detail) && (
                      <div style={{
                        marginTop: 6,
                        padding: '8px 10px',
                        borderRadius: 8,
                        background: 'var(--ds-surface-hover)',
                        color: 'var(--ds-text-secondary)',
                        fontSize: 12,
                        lineHeight: 1.6,
                        whiteSpace: 'pre-wrap',
                      }}>
                        {it.detail && (
                          <div style={{ color: 'var(--ds-text-tertiary)', marginBottom: it.preview ? 6 : 0 }}>
                            {it.detail}
                          </div>
                        )}
                        {it.preview ? `${it.preview}…` : null}
                      </div>
                    )}
                  </div>
                );
              })}
              {items.some((it) => it.removable) && (
                <div style={{ marginTop: 10, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                  开关对下一轮生效；正文与你的输入不受影响。
                </div>
              )}
              <div style={{ marginTop: 12, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                正文不会自动出现在这里；需要时请在左侧正文中选中，或用 # 引用章节/设定。
              </div>
            </div>
          );
        })()}
      </Modal>
    </>,
    document.body,
  );
};
const MemoizedAIAssistant = React.memo(AIAssistant);
export { MemoizedAIAssistant as GlobalAIAssistant };
export default MemoizedAIAssistant;
