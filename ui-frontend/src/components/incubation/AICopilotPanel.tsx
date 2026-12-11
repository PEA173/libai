/**

 * AICopilotPanel - AI 助手（对话式）

 *

 * 面板即对话：消息流 + 输入框 + 快捷指令行，不再区分「快捷/对话」两个模式。

 * - 对话真实调用模型，自动携带当前阶段内容 + 全项目孵化上下文（跨阶段诊断、反盲从）；

 * - 快捷指令（分析/问题/建议/完善/重写/起草）走结构化端点，结果作为「助手消息」进入对话流，

 *   候选可单条「采纳」→ 直接写入当前阶段草稿（用户确认，user_versions 留痕）；

 * - 对话按阶段持久化，且**按会话分层**：ai_content[stage].chat_sessions（每阶段最多

 *   MAX_STAGE_CHAT_SESSIONS 条，单条最多 40 消息），chat_history 是当前会话的镜像；

 *   旧项目只有 chat_history → 读取时视作「对话 1」，不迁移回写；刷新不丢；

 * - AI 永不直接覆盖用户内容：写入草稿只发生在用户点「采纳」时。

 */

import React, { useRef, useState, useEffect, useMemo, useCallback } from 'react';
import { useFusionStore } from '@/stores/useFusionStore';

import { App as AntdApp, Alert, Popconfirm, Popover } from 'antd';

import {

  ThunderboltOutlined,

  SearchOutlined,

  WarningOutlined,

  BulbOutlined,

  EditOutlined,

  ReloadOutlined,

} from '@ant-design/icons';

import { zhErr } from '@/api/client';
import {
  CopilotSlashMenu,
  CopilotMentionMenu,
  CopilotMessageList,
} from './copilot';
import { ComposerBar } from '@/components/ai/ComposerBar';
import { InputContextMenu } from '@/components/ai/InputContextMenu';
import { useAssistantInputContextMenu } from '@/components/ai/assistant/useAssistantInputContextMenu';
import { MessageQueuePanel } from '@/components/ai/MessageQueue';
import { ComposerWebSearchToggle } from '@/components/ai/ComposerWebSearchToggle';
import { ComposerAuthorRulesToggle } from '@/components/ai/ComposerAuthorRulesToggle';
import { MessageSteps } from '@/components/ai/MessageSteps';
import { buildFailureInfo } from '@/components/ai/failureCopy';

export function renderCopilotMessageSteps(timeline: any[], isDark = false) {
  return <MessageSteps timeline={timeline} isDark={isDark} />;
}

import { runAssistantChatStream } from '@/api/incubate';

import { channelName } from '@/constants/creationLexicon';

import { STAGE_TASKS } from '@/constants/incubationStageTasks';

import { MAX_STAGE_CHAT_SESSIONS, type AICopilotContent, type IncubationProject, type IncubationStageKey, type StageChatMessage } from '@/types/incubation';

import { INCUBATION_STAGE_MAP } from '@/constants/incubationStages';

import { stageContentText } from './CurrentStageWorkspace';

import { buildStageDiagnosisText } from '@/utils/incubationContext';

import {

  readStageChatSessions,

  stageChatMessagesPatch,

  useIncubationStore,

} from '@/stores/useIncubationStore';

import { ChatSessionList, toChatSessionRows } from '@/components/ai/ChatSessionList';

// T-217 统一对话落库（孵化入口 scope=incubation，与全局/创作面板同一套表）

import { useChatThread } from '@/components/ai/useChatThread';

import { useSettingsStore } from '@/stores/useSettingsStore';

import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

import { useViewportWidth } from '@/hooks/useViewportWidth';

import { useGlobalAIAssistantStore, computeEffectivePanelWidth } from '@/stores/useGlobalAIAssistantStore';

import { AssistantShell } from '@/components/ai/AssistantShell';

import { AiPanelTitle, AiPanelToolGroup } from '@/components/ai/AiPanelAnatomy';

import {
  useWebSearchMode,
  webSearchPayload,
} from '@/components/ai/ComposerWebSearchToggle';

// P1-7：「规则」开关与联网同一颗家族（三面板共用一份 store）
import { useAuthorRulesMode, authorRulesPayload } from '@/components/ai/ComposerAuthorRulesToggle';

import { useMessageQueue } from '@/components/ai/MessageQueue';

import { ApprovalHost } from '@/components/ai/ApprovalHost';

import { nudgeApprovalPull } from '@/components/ai/AIWriteApprovalHost';

import { TracePanel, TrajectoryTabLabel, useAssistantTraceEventCount } from '@/components/ai/TracePanel';

import { MemoryCapsuleDrawer } from '@/components/ai/MemoryCapsule';

// T-409：记忆是全局同一份（后端同一张表），读法/列表/删除与创作面板同一份实现

import { MemoryCapsuleBody, useMemoryCapsule } from '@/components/ai/MemoryCapsuleEntry';

import { CONTEXT_READ_HINT, MEMORY_CAPSULE_HINT } from '@/design-system/copy/plainCopy';

import { MessageSearchBar, useMessageSearch } from '@/components/ai/MessageSearch';

import {

  buildConversationMarkdown,

  conversationExportFilename,

  saveMarkdownFile,

} from '@/components/ai/ConversationExport';

import { AssistantHeaderTools } from '@/components/ai/AssistantHeaderTools';

import { CollapsibleBlock, CollapsibleText } from '@/components/ai/PanelSections';

import { ContextMeter } from '@/components/ai/ContextMeter';

import { projectStageFlowSummary } from '@/utils/stageFlow';

import { IncubationBlueprintDock } from './IncubationBlueprintDock';



type AiAction = 'analyze' | 'problems' | 'suggest' | 'improve' | 'regenerate' | 'draft';



/** short：工具条 chip 短文案（完整语义放 title 提示） */

const ACTIONS: Array<{ key: AiAction; label: string; short: string; icon: React.ReactNode }> = [

  { key: 'analyze', label: '分析当前内容', short: '分析', icon: <SearchOutlined /> },

  { key: 'problems', label: '发现问题', short: '找问题', icon: <WarningOutlined /> },

  { key: 'suggest', label: '提出建议', short: '建议', icon: <BulbOutlined /> },

  { key: 'improve', label: '帮我完善', short: '完善', icon: <EditOutlined /> },

  { key: 'regenerate', label: '换个角度重写', short: '重写', icon: <ReloadOutlined /> },

  { key: 'draft', label: 'AI 起草本阶段', short: '起草', icon: <ThunderboltOutlined /> },

];



interface AICopilotPanelProps {

  project: IncubationProject;

  isDark: boolean;

  autoSave: ReturnType<typeof useAutoSaveIncubation>;

}



/**

 * 面板内使用的消息形态 = 落库形态，只把 action 收窄成本面板认识的几个指令。

 * （原来这里独立声明了一份，字段靠"看起来一样"对齐——加字段时必然漂移。）

 */

type ChatMsg = Omit<StageChatMessage, 'action'> & { action?: AiAction };



function genVersionId(): string {

  return `uv_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;

}



export const AICopilotPanel: React.FC<AICopilotPanelProps> = ({ project, isDark, autoSave }) => {

  const stage: IncubationStageKey = project.current_stage;

  const stageMeta = INCUBATION_STAGE_MAP[stage];



  // 面板宽度可拖拽；与全局 AI 面板同源（useGlobalAIAssistantStore.panelWidth，

  // [380,1200]，视口约束），三处面板（全局/孵化/创作）拖任意一处宽度全局一致。

  const { panelWidth, setPanelWidth } = useGlobalAIAssistantStore();

  // 与壳的 marginRight 同源同时机（都走 useViewportWidth），否则拖窗口时两者会算出不同的值

  const viewportWidth = useViewportWidth();

  // 第二参数是对话列表那一列占的宽度：孵化面板的会话列表走 Popover，不常驻占位 → 0

  const panelW = computeEffectivePanelWidth(panelWidth, 0, viewportWidth);

  /* 展开态唯一真相 = store.embeddedOpen：由标题栏悬浮 AI 机器人按钮开关（与全局

     AI 面板同一交互），收起时整个面板不渲染，壳体 margin 同步归零。 */

  const embeddedOpen = useGlobalAIAssistantStore((s) => s.embeddedOpen);

  const setEmbeddedOpen = useGlobalAIAssistantStore((s) => s.setEmbeddedOpen);

  const dragRef = useRef<{ startX: number; startW: number } | null>(null);

  const dragRafRef = useRef<number | null>(null);

  const dragPendingX = useRef(0);

  const handleDragStart = (e: React.MouseEvent) => {

    e.preventDefault();

    dragRef.current = { startX: e.clientX, startW: panelWidth };

    dragPendingX.current = e.clientX;

    // 拖拽期间全站动画抑制 + rAF 节流：每帧最多一次 store 写（无卡顿专项）

    document.documentElement.classList.add('ds-resizing');

    const onMove = (ev: MouseEvent) => {

      if (!dragRef.current) return;

      dragPendingX.current = ev.clientX;

      if (dragRafRef.current != null) return;

      dragRafRef.current = requestAnimationFrame(() => {

        dragRafRef.current = null;

        if (!dragRef.current) return;

        // 右侧栏：向左拖 = 变宽（store 内夹取 [380,1200]）

        const next = dragRef.current.startW + (dragRef.current.startX - dragPendingX.current);

        setPanelWidth(next);

      });

    };

    const onUp = () => {

      dragRef.current = null;

      if (dragRafRef.current != null) {

        cancelAnimationFrame(dragRafRef.current);

        dragRafRef.current = null;

      }

      document.documentElement.classList.remove('ds-resizing');

      document.removeEventListener('mousemove', onMove);

      document.removeEventListener('mouseup', onUp);

    };

    document.addEventListener('mousemove', onMove);

    document.addEventListener('mouseup', onUp);

  };

  // V29: 快捷指令从「折叠 grid」改为头部下方常驻单行工具条（OpenWrite 形态）：

  // 预置任务一眼可见、一键注入对话流；单行 ~26px 仅比折叠态多 4px，省一次展开交互。

  const [error, setError] = useState<string | null>(null);

  const { message: messageApi } = AntdApp.useApp();

  const [sending, setSending] = useState(false);

  const [acting, setActing] = useState<AiAction | null>(null);



  // 阶段内容与上下文

  const draft = stageContentText(project, stage);

  const bp = project.blueprint;

  const anchors = useMemo(

    () => ({

      channel: bp.channel ? channelName(bp.channel as 'male' | 'female') : '',

      category: bp.category,

      genres: bp.core_genres,

      tags: bp.key_tags,

      title: bp.title,

      one_liner: bp.one_liner,

    }),

    [bp]

  );

  const fusionSession = useFusionStore((s) => s.session);

  const fusionBlueprint = useFusionStore((s) => s.blueprint);

  const contextText = useMemo(() => {
    const base = buildStageDiagnosisText(project, stage);
    if (stage !== 'source' || !fusionSession) return base;
    const selectedAssets = (fusionSession.assets ?? []).filter((a) => a.selected).slice(0, 12);
    const assetLines = selectedAssets.map((a, idx) => {
      const src = a.source_work_title ? `[${a.source_work_title}] ` : '';
      const snippet = String(a.modified_content || a.content || '').trim().slice(0, 180);
      return `${idx + 1}. ${src}${a.title || a.asset_type}：${snippet}`;
    });
    const bpLines: string[] = [];
    if (fusionBlueprint) {
      const f = fusionBlueprint;
      if (f.positioning) bpLines.push(`商业定位：${String(f.positioning).slice(0, 180)}`);
      if (f.story_core) bpLines.push(`故事核心：${String(f.story_core).slice(0, 240)}`);
      if (f.main_conflict) bpLines.push(`核心冲突：${String(f.main_conflict).slice(0, 240)}`);
      if (f.opening_hook) bpLines.push(`开篇钩子：${String(f.opening_hook).slice(0, 240)}`);
    }
    const furnaceSection = [
      `\n\n【当前百书熔炉工作台状态】`,
      `会话名称：${fusionSession.name}（已选资产 ${selectedAssets.length}/${(fusionSession.assets ?? []).length} 项）`,
      assetLines.length > 0 ? `已选原料：\n${assetLines.join('\n')}` : '已选原料：暂无（正在讨论构思中）',
      bpLines.length > 0 ? `当前熔炼方案：\n${bpLines.join('\n')}` : '',
    ]
      .filter(Boolean)
      .join('\n');
    return `${base}${furnaceSection}`;
  }, [project, stage, fusionSession, fusionBlueprint]);

  // 折叠态只露一行「孵化蓝图 N%」：数字必须和展开后的卡片一致，所以共用同一个公式

  const blueprintPercent = useMemo(() => projectStageFlowSummary(project).percent, [project]);



  // ===== 同步自全局 AI 助手的能力：模型选择 + 联网搜索 =====

  // 模型选择与全局助手共用同一设置（useSettingsStore.currentModelId），改这里全局一致；

  // 联网三态（自判 / 强制 / 关）是三面板共用的输入卡底行控件：状态存在共享件的

  // 单一存储键里（T-364），不再各面板各存一份。

  const currentModelId = useSettingsStore((s) => s.currentModelId);

  const setCurrentModel = useSettingsStore((s) => s.setCurrentModel);

  const [webSearchMode, setWebSearchMode] = useWebSearchMode();

  // P1-7：作者规则两态 —— 与全局/创作面板共用同一份存储真值

  const [authorRulesMode, setAuthorRulesMode] = useAuthorRulesMode();



  // ===== 对话消息（乐观本地态；真值在 ai_content[stage].chat_sessions 的当前会话） =====

  // chat_history 只是「当前会话」的镜像：store 之外还有直接读 chat_history 的一方

  // （阶段生成的注入消息、旧构建的远端副本），保留镜像它们才不会看到空历史。

  // 旧项目没有 chat_sessions → readStageChatSessions 在读取时把 chat_history 当成「对话 1」，

  // 刻意不在加载时回写：整项目 PUT + last-write-wins，回写会盖掉别处刚存的内容。

  const chatView = useMemo(

    () => readStageChatSessions(((project.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent),

    [project.ai_content, stage],

  );

  const [chatLocal, setChatLocal] = useState<ChatMsg[]>(

    () => (chatView.sessions.find((s) => s.id === chatView.activeId)?.messages ?? []) as ChatMsg[]

  );

  const [chatDraft, setChatDraft] = useState('');

  /* ===== T-037 第二阶段：对话 / 轨迹 tab + 记忆胶囊 + 消息搜索 + 导出 + 上下文计量 =====

     数据源只用本面板真实持有的东西：对话消息是落库的 chatLocal，轨迹读 useTraceStore 的

     真实 SSE 事件（本面板并不发射轨迹，没有事件时 TracePanel 显示「暂无轨迹数据」）。

     T-409：记忆不再是「本面板没有」—— 记忆是全局同一份（/api/ai/memory/*），

     这里用与创作面板同一个 useMemoryCapsule / MemoryCapsuleBody 读出同一批条目。 */

  const [mainViewTab, setMainViewTab] = useState<'chat' | 'trace'>('chat');

  const memory = useMemoryCapsule();

  const traceCount = useAssistantTraceEventCount();

  const msgSearch = useMessageSearch(chatLocal);

  /** 搜索激活且有查询词时只渲染命中消息（与创作面板同一口径） */

  const visibleChat = msgSearch.open && msgSearch.query.trim() ? msgSearch.matches : chatLocal;

  const chatEndRef = useRef<HTMLDivElement | null>(null);

  /** 消息滚动容器本体（贴顶/贴底都作用于它） */

  const chatScrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {

    setChatLocal((chatView.sessions.find((s) => s.id === chatView.activeId)?.messages ?? []) as ChatMsg[]);

  }, [chatView]);

  // 对话身份（阶段 / 会话）切换后的 800ms 保护窗：历史渲染可能分多次到达，

  // 这段时间内一律不跟随到底部，保证读者看到的是首条 AI 消息而不是末尾。

  const historyTopGuardRef = useRef<number>(0);

  useEffect(() => {

    historyTopGuardRef.current = Date.now();

    if (chatScrollRef.current) chatScrollRef.current.scrollTop = 0;

  }, [stage, chatView.activeId]);

  useEffect(() => {

    if (Date.now() - historyTopGuardRef.current < 800) return;

    const el = chatEndRef.current;

    if (el && typeof el.scrollIntoView === 'function') {

      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

    }

  }, [chatLocal.length, sending, acting]);



  const persistChat = (msgs: ChatMsg[]) => {

    // 基准取 store 里的最新项目而不是渲染快照：ai_content 一层浅合并，

    // 快照里的旧 chat_sessions 会把并发写入（另一标签页/阶段生成）盖掉。

    const latest =

      useIncubationStore.getState().projects.find((p) => p.project_id === project.project_id) ?? project;

    const base = ((latest.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent;

    autoSave.schedule(

      {

        ai_content: {

          ...(latest.ai_content as any),

          [stage]: stageChatMessagesPatch(base, msgs),

        } as any,

      },

      { flush: true }

    );

  };





  /* ---------- T-217：孵化入口的对话也进统一线程表（scope=incubation，按项目 + 阶段分层） ---------- */

  const incubationChatTarget = useMemo(

    () => ({

      scope: 'incubation' as const,

      projectId: String(project.project_id || ''),

      stage: String(stage || ''),

    }),

    [project.project_id, stage],

  );

  const { persist: persistIncubationTurn } = useChatThread(incubationChatTarget, {

    onRestore: (restored) => {

      if (!Array.isArray(restored) || restored.length === 0) return;

      setChatLocal((prev) => {

        // 项目 payload 里已有对话就以它为准（本地优先），库里那份是持久镜像

        if (Array.isArray(prev) && prev.length > 0) return prev;

        return restored

          .filter((m) => m && (m.role === 'user' || m.role === 'assistant'))

          .map((m): ChatMsg => ({

            role: m.role === 'user' ? 'user' : 'assistant',

            content: m.content,

            kind: 'chat',

            ts: m.createdAt || undefined,

          }));

      });

    },

  });



  /* ===== T-363 / T-468：生成代次与流式中断器 ===== */

  const genRef = useRef(0);

  const abortRef = useRef<AbortController | null>(null);



  /** 停止当前这一轮（真流式终止 + 发送按钮的「停止生成」与 Ctrl+Enter 插话共用） */

  const stopCurrent = () => {

    genRef.current += 1;

    if (abortRef.current) {

      abortRef.current.abort();

      abortRef.current = null;

    }

    setSending(false);

    setActing(null);

  };



  /** 普通对话发送：真流式打字机调用（多轮 + 孵化上下文），主编式反馈。

   *  display：预置任务时气泡里显示短文案（完整 prompt 仍存 content 供后续轮次上下文）

   *  opts.interrupt：插话通道进来的那一条 —— 跳过「正在忙」的早退，并作废上一轮 */

  const sendText = async (text: string, display?: string, opts?: { interrupt?: boolean }) => {

    const trimmed = text.trim();

    if (!trimmed) return;

    if (!opts?.interrupt && (sending || acting)) return;

    nudgeApprovalPull();

    if (abortRef.current) {

      abortRef.current.abort();

      abortRef.current = null;

    }

    const myGen = ++genRef.current;

    setSending(true);

    setChatDraft('');

    setError(null);

    let accumulatedThinking = '';
    let accumulated = '';

    // 失败占位（kind:'error'）不进后续请求的历史——模型不该看见"自己说过这句话"

    const history = chatLocal.slice(-12).filter((m) => m.kind !== 'error').map((m) => ({ role: m.role, content: m.content }));

    const next: ChatMsg[] = [...chatLocal, { role: 'user', content: trimmed, display, kind: 'chat' }];

    // 先追加空的 assistant 消息气泡供打字机实时出流

    setChatLocal([...next, { role: 'assistant', content: '', kind: 'chat' }]);

    // T-217：用户轮次立刻落库（key 按位置派生，重复渲染不会重复写）

    void persistIncubationTurn({ role: 'user', content: trimmed, key: 'u' + chatLocal.length });



    abortRef.current = runAssistantChatStream(

      stage,

      trimmed,

      history,

      anchors,

      contextText,

      project.linked_novel_id ? String(project.linked_novel_id) : '',

      { modelId: currentModelId || undefined, webSearch: webSearchPayload(webSearchMode), authorRules: authorRulesPayload(authorRulesMode), chatSessionId: project?.project_id ? `incubation-${project.project_id}` : undefined },

      {

        onChunk: (text: string) => {

          if (genRef.current !== myGen) return;

          accumulated = text;

          setChatLocal((prev) => {

            const copy = [...prev];

            const last = copy[copy.length - 1];

            if (last && last.role === 'assistant' && last.kind === 'chat') {

              copy[copy.length - 1] = {

                ...last,

                content: accumulated,

                thinking: accumulatedThinking || last.thinking,

              };

            }

            return copy;

          });

        },

        onThinking: (thinking: string) => {

          if (genRef.current !== myGen) return;

          accumulatedThinking = thinking;

          setChatLocal((prev) => {

            const copy = [...prev];

            const last = copy[copy.length - 1];

            if (last && last.role === 'assistant' && last.kind === 'chat') {

              copy[copy.length - 1] = { ...last, thinking };

            }

            return copy;

          });

        },

        onDone: (reply: string) => {

          if (genRef.current !== myGen) return;

          abortRef.current = null;

          setSending(false);

          const final: ChatMsg[] = [

            ...next,

            { role: 'assistant', content: reply, thinking: accumulatedThinking || undefined, kind: 'chat' },

          ];

          setChatLocal(final);

          persistChat(final);

          void persistIncubationTurn({ role: 'assistant', content: reply, key: 'a' + next.length });

        },

        onError: (err: string, failure) => {

          if (genRef.current !== myGen) return;

          abortRef.current = null;

          setSending(false);

          // 已经流出的正文必须保留：错误提示是独立卡片，不能覆盖用户刚看到的内容。
          const partial = accumulated;
          const info = buildFailureInfo(zhErr(err), failure?.reasonKind, {
            suggestion: failure?.suggestion,
            rawReason: failure?.rawReason,
            attempts: failure?.attempts as any,
          });
          const failed: ChatMsg[] = [...next, {
            role: 'assistant',
            content: partial,
            partialContent: partial || undefined,
            kind: 'error',
            errorKind: failure?.reasonKind || 'unknown',
            failureReason: info.reason,
            failureNextStep: info.nextStep,
            failureDetail: info.detail,
            failureRaw: info.raw,
            thinking: accumulatedThinking || undefined,
          }];

          setChatLocal(failed);

          persistChat(failed);

        },

      }

    );

  };



  /** 快捷指令：统一全流式响应（DSH 思考过程 + 逐字出流 + 自动落库） */

  const runAction = async (action: AiAction) => {

    if (acting || sending) return;

    if (action !== 'draft' && !draft.trim()) {

      messageApi.warning('当前阶段还没有内容。先填写内容，或点「AI 起草本阶段」让 AI 先写一份');

      return;

    }

    const myGen = ++genRef.current;

    setActing(action);

    setSending(true);

    setError(null);

    let accumulatedThinking = '';
    let accumulated = '';



    const actionLabels: Record<string, string> = {

      analyze: 'AI分析当前内容',

      problems: '发现问题与风险',

      suggest: '提出改进建议',

      improve: '帮我完善内容',

      regenerate: '重新生成建议',

      draft: '起草本阶段内容',

    };

    const actionLabel = actionLabels[action] || action;

    const promptDisplay = `【${actionLabel}】`;



    // 历史消息（过滤错误消息）

    const history = chatLocal

      .slice(-12)

      .filter((m) => m.kind !== 'error')

      .map((m) => ({ role: m.role, content: m.content }));

    const next: ChatMsg[] = [

      ...chatLocal,

      { role: 'user', content: promptDisplay, kind: 'action', action },

    ];

    // 先追加空的 assistant 消息气泡供打字机实时出流

    setChatLocal([...next, { role: 'assistant', content: '', kind: 'action', action }]);

    void persistIncubationTurn({ role: 'user', content: promptDisplay, key: 'u' + chatLocal.length });



    abortRef.current = runAssistantChatStream(

      stage,

      draft,

      history,

      anchors,

      contextText,

      project.linked_novel_id ? String(project.linked_novel_id) : '',

      {

        modelId: currentModelId || undefined,

        webSearch: webSearchPayload(webSearchMode),

        authorRules: authorRulesPayload(authorRulesMode),
        chatSessionId: project?.project_id ? `incubation-${project.project_id}` : undefined,

        action,

      },

      {

        onChunk: (text: string) => {

          if (genRef.current !== myGen) return;

          accumulated = text;

          setChatLocal((prev) => {

            const copy = [...prev];

            const last = copy[copy.length - 1];

            if (last && last.role === 'assistant') {

              copy[copy.length - 1] = {

                ...last,

                content: accumulated,

                thinking: accumulatedThinking || last.thinking,

              };

            }

            return copy;

          });

        },

        onThinking: (thinking: string) => {

          if (genRef.current !== myGen) return;

          accumulatedThinking = thinking;

          setChatLocal((prev) => {

            const copy = [...prev];

            const last = copy[copy.length - 1];

            if (last && last.role === 'assistant') {

              copy[copy.length - 1] = { ...last, thinking };

            }

            return copy;

          });

        },

        onDone: (reply: string) => {

          if (genRef.current !== myGen) return;

          abortRef.current = null;

          setSending(false);

          setActing(null);

          const finalMsg: ChatMsg = {

            role: 'assistant',

            content: reply,

            thinking: accumulatedThinking || undefined,

            kind: 'action',

            action,

          };

          const final: ChatMsg[] = [...next, finalMsg];

          setChatLocal(final);

          persistChat(final);

          void persistIncubationTurn({ role: 'assistant', content: reply, key: 'a' + next.length });



          const latest =

            useIncubationStore.getState().projects.find((p) => p.project_id === project.project_id) ?? project;

          const chatPatch = stageChatMessagesPatch(

            ((latest.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent,

            final,

          );

          autoSave.schedule(

            {

              ai_content: {

                ...(latest.ai_content as any),

                [stage]: { ...chatPatch, generated: reply },

              } as any,

              ai_versions: {

                ...latest.ai_versions,

                [stage]: [

                  ...(latest.ai_versions?.[stage] ?? []),

                  { id: genVersionId(), action, content: reply, created_at: new Date().toISOString() },

                ],

              },

            },

            { flush: true }

          );

        },

        onError: (err: string, failure) => {

          if (genRef.current !== myGen) return;

          abortRef.current = null;

          setSending(false);

          setActing(null);

          const partial = accumulated;
          const info = buildFailureInfo(zhErr(err), failure?.reasonKind, {
            suggestion: failure?.suggestion,
            rawReason: failure?.rawReason,
            attempts: failure?.attempts as any,
          });
          const failed: ChatMsg[] = [...next, {
            role: 'assistant',
            content: partial,
            partialContent: partial || undefined,
            kind: 'error',
            action,
            errorKind: failure?.reasonKind || 'unknown',
            failureReason: info.reason,
            failureNextStep: info.nextStep,
            failureDetail: info.detail,
            failureRaw: info.raw,
          }];

          setChatLocal(failed);

          persistChat(failed);

        },

      }

    );

  };



  /** 采纳单条候选：写入阶段草稿 + accepted + user_versions（用户确认，可追溯）。

   *  基准与 persistChat 同一规则：store 最新项目，不用渲染快照（会盖掉并发写入）。 */

  const handleAcceptCandidate = (candidate: string) => {

    const latest =

      useIncubationStore.getState().projects.find((p) => p.project_id === project.project_id) ?? project;

    autoSave.schedule(

      {

        stage_contents: {

          ...latest.stage_contents,

          [stage]: { ...latest.stage_contents[stage], draft: candidate },

        },

        ai_content: {

          ...(latest.ai_content as any),

          [stage]: { ...((latest.ai_content as Record<string, any>)?.[stage] ?? {}), accepted: candidate },

        } as any,

        user_versions: {

          ...latest.user_versions,

          [stage]: [

            ...(latest.user_versions?.[stage] ?? []),

            { id: genVersionId(), source: 'adopt_ai', content: candidate, created_at: new Date().toISOString() },

          ],

        },

      },

      { flush: true }

    );

    if (stage === 'source' && fusionSession) {
      void useFusionStore.getState().addAsset({
        source_type: 'inspiration',
        source_work_title: 'AI 助手讨论',
        asset_type: 'opening_hook',
        title: 'AI 共创采纳片段',
        content: candidate,
        selected: true,
      });
      messageApi.success('已采纳该候选，已写入草稿并同步加入百书熔炉素材池');
      return;
    }

    messageApi.success('已采纳该候选，已写入当前阶段草稿（可直接修改）');

  };



  const handleClearChat = () => {

    setChatLocal([]);

    persistChat([]);

  };



  /** 新建一条对话。到上限时给黄牌而不是自动淘汰最早的——那是悄悄丢用户的对话 */

  const handleNewChat = async () => {

    const id = await useIncubationStore.getState().newStageChat(project.project_id, stage);

    if (!id) {

      messageApi.warning(`本阶段已有 ${MAX_STAGE_CHAT_SESSIONS} 条对话，请在对话列表里先删一条再新建`);

      return;

    }

    setChatLocal([]);

    setChatDraft('');

  };



  /** 把这条对话存成文件（头部工具条的「导出」）：空对话直接说清楚，不生成空文件 */

  const handleExportConversation = () => {

    if (chatLocal.length === 0) {

      messageApi.warning('这条对话还没有内容，先聊两句再存');

      return;

    }

    const markdown = buildConversationMarkdown(chatLocal, {

      title: '孵化 AI 助手对话记录',

      subtitleLines: [`阶段：${stageMeta.label}`, `项目：${bp.title || project.project_id}`],

    });

    const filename = conversationExportFilename('孵化AI对话记录');
    void saveMarkdownFile(filename, markdown).then((res) => {
      if (res.canceled) return;
      if (res.ok) {
        messageApi.success(`已导出：${res.savedPath || filename}`);
      } else {
        messageApi.error('没能存成文件，请稍后再试');
      }
    });

  };



  const busy = sending || acting !== null;



  /* ===== T-363：消息排队（与全局面板 / 创作面板同一份实现）=====

     Enter 空闲=直接发、生成中=入队；Ctrl+Enter=插话（先作废当前这轮再立刻发）。

     队列按「项目 + 阶段」隔离：切阶段看到的是那个阶段自己的队列。 */

  const queue = useMessageQueue({

    sessionKey: 'incubation:' + String(project.project_id || '') + ':' + String(stage || ''),

    isStreaming: busy,

    send: (content) => {

      void sendText(content);

    },

  });



  /** 排队项的「立即发送」：生成中只插到队首、不打断当前这一轮（2026-12-11 用户改口径） */

  const handleSendQueuedNow = (id: string) => {

    if (busy) {

      queue.promoteToFront(id);

      return;

    }

    const item = queue.takeForSendNow(id);

    if (!item) return;

    void sendText(item.content, undefined, { interrupt: true });

  };



  // V28: 思考耗时计时——上游免费档偶发 60-90s 级延迟，让用户知道还活着

  const [thinkSecs, setThinkSecs] = useState(0);

  useEffect(() => {

    if (!busy) {

      setThinkSecs(0);

      return;

    }

    const timer = setInterval(() => setThinkSecs((s) => s + 1), 1000);

    return () => clearInterval(timer);

  }, [busy]);

  // ===== 增强：Slash 快捷指令 (/) 与项目实体引用 (@) 菜单 =====

  const composerInputEl = useRef<HTMLTextAreaElement | null>(null);

  const handleComposerInputElement = useCallback((el: HTMLTextAreaElement | null) => {

    composerInputEl.current = el;

  }, []);



  const [slashMenuPos, setSlashMenuPos] = useState<{ top: number; left: number; width: number } | null>(null);

  const [showSlashMenu, setShowSlashMenu] = useState(false);

  const [slashFilter, setSlashFilter] = useState('');

  const [slashSelectedIdx, setSlashSelectedIdx] = useState(0);



  const [showMentionMenu, setShowMentionMenu] = useState(false);

  const [mentionFilter, setMentionFilter] = useState('');

  const [mentionSelectedIdx, setMentionSelectedIdx] = useState(0);



  const updateMenuPosition = useCallback(() => {

    const el = composerInputEl.current;

    if (el) {

      const rect = el.getBoundingClientRect();

      setSlashMenuPos({

        top: rect.top,

        left: rect.left,

        width: rect.width,

      });

    }

  }, []);



  const handleDraftChange = useCallback((val: string) => {

    setChatDraft(val);

    const isSlash = val.startsWith('/') && !val.includes(' ');

    setShowSlashMenu(isSlash);

    if (isSlash) {

      setSlashFilter(val.slice(1).toLowerCase());

      setSlashSelectedIdx(0);

      updateMenuPosition();

    }



    const atMatch = val.match(/@([^@\s]*)$/);

    const isAt = !isSlash && Boolean(atMatch);

    setShowMentionMenu(isAt);

    if (isAt && atMatch) {

      setMentionFilter(atMatch[1].toLowerCase());

      setMentionSelectedIdx(0);

      updateMenuPosition();

    }

  }, [updateMenuPosition]);

  // 孵化 AI 输入框右键菜单（与全局 / 创作面板同源）
  const {
    inputContextMenu,
    handleInputContextMenu,
    closeInputContextMenu,
    handleInputContextMenuAction,
  } = useAssistantInputContextMenu({
    inputRef: composerInputEl,
    updateInputValue: handleDraftChange,
  });

  // 接管全局右键菜单派发的 ai-assistant-prefill（孵化页未挂载 GlobalAIAssistant，由孵化 AI 面板承接）
  useEffect(() => {
    const onPrefill = (e: Event) => {
      const text = String((e as CustomEvent<{ text?: string }>).detail?.text || '').trim();
      if (!text) return;
      setChatDraft(text);
      setMainViewTab('chat');
      setEmbeddedOpen(true);
      window.setTimeout(() => {
        const el = composerInputEl.current;
        if (!el) return;
        el.focus();
        const end = el.value.length;
        el.setSelectionRange(end, end);
      }, 80);
    };
    window.addEventListener('ai-assistant-prefill', onPrefill);
    return () => window.removeEventListener('ai-assistant-prefill', onPrefill);
  }, [setEmbeddedOpen]);



  const customSlashCmds = useSettingsStore((s) => s.customSlashCommands);

  const slashOptions = useMemo(() => {

    const stageTasks = (STAGE_TASKS[stage] ?? []).map((t) => ({

      key: 'task-' + t.short,

      icon: '🎯',

      label: '/' + t.short,

      desc: t.label,

      action: () => {

        setShowSlashMenu(false);

        setChatDraft('');

        void sendText(t.prompt, '【阶段任务】' + t.short);

      },

    }));

    const actions = ACTIONS.map((a) => ({

      key: 'action-' + a.key,

      icon: '⚡',

      label: '/' + a.short,

      desc: a.label,

      action: () => {

        setShowSlashMenu(false);

        setChatDraft('');

        void runAction(a.key);

      },

    }));

    const customs = (customSlashCmds || []).map((c) => ({

      key: 'custom-' + c.key,

      icon: '💡',

      label: '/' + c.label,

      desc: c.desc,

      action: () => {

        setShowSlashMenu(false);

        setChatDraft(c.prompt);

      },

    }));

    const all = [...stageTasks, ...actions, ...customs];

    if (!slashFilter) return all;

    return all.filter(

      (item) => item.label.toLowerCase().includes(slashFilter) || item.desc.toLowerCase().includes(slashFilter)

    );

  }, [stage, customSlashCmds, slashFilter]);



  const mentionOptions = useMemo(() => {

    const list: Array<{ key: string; icon: string; label: string; desc: string; value: string }> = [];

    if (bp.title) list.push({ key: 'title', icon: '📖', label: '@作品名', desc: bp.title, value: bp.title });

    if (bp.one_liner) list.push({ key: 'one_liner', icon: '✨', label: '@一句话看点', desc: bp.one_liner, value: bp.one_liner });

    if (bp.channel) {

      const ch = channelName(bp.channel as 'male' | 'female');

      list.push({ key: 'channel', icon: '🏷️', label: '@频道与品类', desc: ch + ' · ' + (bp.category || ''), value: ch + ' ' + (bp.category || '') });

    }

    const genresStr = Array.isArray(bp.core_genres) ? bp.core_genres.join(', ') : (bp.core_genres || '');

    if (genresStr) list.push({ key: 'genres', icon: '🎭', label: '@核心题材', desc: genresStr, value: genresStr });

    const tagsStr = Array.isArray(bp.key_tags) ? bp.key_tags.join(', ') : (bp.key_tags || '');

    if (tagsStr) list.push({ key: 'tags', icon: '🔖', label: '@核心标签', desc: tagsStr, value: tagsStr });

    if (draft.trim()) list.push({ key: 'draft', icon: '📝', label: '@当前草稿', desc: draft.slice(0, 60) + '…', value: draft.slice(0, 500) });

    list.push({ key: 'stage', icon: '📌', label: '@当前阶段', desc: stageMeta.label, value: stageMeta.label });



    if (!mentionFilter) return list;

    return list.filter(

      (m) => m.label.toLowerCase().includes(mentionFilter) || m.desc.toLowerCase().includes(mentionFilter)

    );

  }, [bp, draft, stageMeta.label, mentionFilter]);



  const handleComposerKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
    if (e.nativeEvent.isComposing || (e as any).isComposing) return false;

    if (showSlashMenu && slashOptions.length > 0) {

      if (e.key === 'ArrowDown') {

        e.preventDefault();

        setSlashSelectedIdx((idx) => (idx + 1) % slashOptions.length);

        return true;

      }

      if (e.key === 'ArrowUp') {

        e.preventDefault();

        setSlashSelectedIdx((idx) => (idx - 1 + slashOptions.length) % slashOptions.length);

        return true;

      }

      if (e.key === 'Enter') {

        e.preventDefault();

        const sel = slashOptions[slashSelectedIdx];

        if (sel) sel.action();

        return true;

      }

      if (e.key === 'Escape') {

        e.preventDefault();

        setShowSlashMenu(false);

        return true;

      }

    }



    if (showMentionMenu && mentionOptions.length > 0) {

      if (e.key === 'ArrowDown') {

        e.preventDefault();

        setMentionSelectedIdx((idx) => (idx + 1) % mentionOptions.length);

        return true;

      }

      if (e.key === 'ArrowUp') {

        e.preventDefault();

        setMentionSelectedIdx((idx) => (idx - 1 + mentionOptions.length) % mentionOptions.length);

        return true;

      }

      if (e.key === 'Enter') {

        e.preventDefault();

        const sel = mentionOptions[mentionSelectedIdx];

        if (sel) {

          setShowMentionMenu(false);

          setChatDraft((prev) => prev.replace(/@([^@\s]*)$/, '【' + sel.label + ': ' + sel.value + '】 '));

        }

        return true;

      }

      if (e.key === 'Escape') {

        e.preventDefault();

        setShowMentionMenu(false);

        return true;

      }

    }



    return false;

  };



  // 输入区内容交给壳的 composer 槽：壳只给底部容器与左右布局，输入框/发送按钮仍归本面板
  const composerNode = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--ds-space-1)', flexShrink: 0 }}>
      {/* 排队区在输入卡正上方，走布局流（与全局面板同一层级顺序：输入 → 排队 → 审批） */}
      <MessageQueuePanel
        items={queue.items}
        paused={queue.paused}
        onEdit={queue.update}
        onSendNow={handleSendQueuedNow}
        onDelete={queue.remove}
      />
      <ComposerBar
        testId="incubation-composer"
        inputTestId="incubation-input"
        sendTestId="incubation-send"
        placeholder="直接说出你的需求，输入 @ 引用上下文..."
        isDark={isDark}
        value={chatDraft}
        onChange={handleDraftChange}
        onSend={(text) => {
          setChatDraft('');
          void sendText(text);
        }}
        onEnqueue={(text) => {
          setChatDraft('');
          queue.enqueue(text);
        }}
        onInterrupt={(text) => {
          void sendText(text, undefined, { interrupt: true });
        }}
        onStop={stopCurrent}
        busy={busy}
        enableVoice
        modelId={currentModelId}
        onModelChange={(id) => setCurrentModel(id)}
        afterAttach={
          <>
            <ComposerWebSearchToggle mode={webSearchMode} onChange={setWebSearchMode} />
            <ComposerAuthorRulesToggle mode={authorRulesMode} onChange={setAuthorRulesMode} />
          </>
        }
        onKeyDownIntercept={handleComposerKeyDown}
        onInputElement={handleComposerInputElement}
        onInputContextMenu={handleInputContextMenu}
        footerRight={
          <ContextMeter
            modelId={currentModelId || undefined}
            messages={chatLocal}
            draft={chatDraft}
          />
        }
      />
      <InputContextMenu
        menu={inputContextMenu}
        isDark={isDark}
        onClose={closeInputContextMenu}
        onAction={handleInputContextMenuAction}
      />
    </div>
  );

  // 收起时整个面板不渲染：开关在标题栏悬浮 AI 机器人按钮（与全局 AI 面板一致）
  if (!embeddedOpen) return null;

  return (

    <>


      {/* 壳（T-037 第一阶段）：最外层容器 + 头部工具条 + 底部输入区容器由 AssistantShell 提供；

          本文件只保留消息渲染、快捷指令行与全部业务 handler。

          头部的「新建/列表/清空/收起」仍在本文件，经 headerActions 塞进壳。 */}

      <AssistantShell

        width={panelW}

        onClose={() => setEmbeddedOpen(false)}

        onResize={handleDragStart}

        resizing={dragRef.current != null}

        ariaLabel="AI 助手"

        closeTitle="收起 AI 助手"

        /* 标题只留文字（原来的闪电图标没有任何动作，用户把它读成了「电池」）；

           T-329 ① 起三处面板同一句，当前阶段跟在后面当上下文，不顶替面板名 */

        title={<AiPanelTitle context={stageMeta.label} />}

        /* 模型选择 + 状态点固定在头部右侧：原来它单独占对话区顶部一整行，

           与全局面板把它放在输入条右下正好相反 —— 同一件事两种位置。 */

        /* 工具区（T-329 ②）：本阶段任务（不超过 3 个，带文案）+ 「更多」收通用动作

           + 联网开关。原来是两行 chip（阶段任务 + 六个通用动作）常驻，加上顶部那行

           模型选择，对话区被压成一小条 —— 用户说的「布局不合理」。 */

        toolsSlot={

          <AiPanelToolGroup

            testId="incubation-quick-commands"

            ariaLabel="快捷指令"

            primary={(STAGE_TASKS[stage] ?? []).map((t) => ({

              key: 'task-' + t.short,

              label: t.short,

              hint: t.label,

              disabled: busy,

              onClick: () => void sendText(t.prompt, '【阶段任务】' + t.short),

            }))}

            more={ACTIONS.map((a) => ({

              key: 'action-' + a.key,

              label: a.short,

              hint: a.label,

              icon: a.icon,

              disabled: busy,

              onClick: () => runAction(a.key),

            }))}

          />

        }

        headerActions={

          /* 一排图标全部来自共享目录（components/ai/AssistantHeaderTools.tsx）：

             本文件不再维护任何图标数组，图标/顺序/tooltip 三处面板同一份。

             「清空」原来跟「新建」挤在一起、图标 15px 下像电池，现在换成垃圾桶且带人话提示。 */

          <AssistantHeaderTools

            testId="incubation-header-tools"

            tools={['memory', 'search', 'export', 'newChat', 'sessions', 'clear']}

            handlers={{

              memory: memory.toggle,

              search: msgSearch.openSearch,

              export: handleExportConversation,

              newChat: () => void handleNewChat(),

              clear: handleClearChat,

            }}

            state={{

              memory: { active: memory.open },

              search: { active: msgSearch.open },

              export: { disabled: chatLocal.length === 0 },

              newChat: { disabled: busy },

              clear: { disabled: busy || chatLocal.length === 0 },

            }}

            wrap={{

              sessions: (button) => (

                <Popover

                  trigger="click"

                  placement="bottomRight"

                  content={

                    <ChatSessionList

                      sessions={toChatSessionRows(chatView.sessions)}

                      activeId={chatView.activeId}

                      isDark={isDark}

                      cap={MAX_STAGE_CHAT_SESSIONS}

                      onSelect={(id) => void useIncubationStore.getState().switchStageChat(project.project_id, stage, id)}

                      onDelete={(id) => void useIncubationStore.getState().deleteStageChat(project.project_id, stage, id)}

                      onRename={(id, t) => void useIncubationStore.getState().renameStageChat(project.project_id, stage, id, t)}

                    />

                  }

                >

                  {button}

                </Popover>

              ),

              clear: (button) => (

                <Popconfirm

                  title="清空这条对话？"

                  description="只清空这条对话的消息，其它对话和阶段内容都不受影响"

                  okText="清空"

                  cancelText="取消"

                  onConfirm={handleClearChat}

                >

                  {button}

                </Popconfirm>

              ),

            }}

          />

        }

        tabs={[

          { key: 'chat', label: '对话' },

          {

            key: 'trace',

            label: (

              <TrajectoryTabLabel

                count={traceCount}

                active={mainViewTab === 'trace'}

                streaming={sending || acting != null}

              />

            ),

          },

        ]}

        tabsPlacement="inline"

        activeTab={mainViewTab}

        onTabChange={(key) => setMainViewTab(key === 'trace' ? 'trace' : 'chat')}

        bodyStyle={{ padding: '8px var(--ai-panel-gutter, 12px) 0', gap: 6 }}

        composerStyle={{ padding: '4px var(--ai-panel-gutter, 12px) 6px', borderTop: 'none', background: 'transparent' }}

        composer={composerNode}

      >

        {mainViewTab === 'trace' ? (

          <TracePanel onClose={() => setMainViewTab('chat')} chatSessionId={project?.project_id ? `incubation-${project.project_id}` : undefined} />

        ) : (

        <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0, gap: 'var(--ds-space-2)' }}>

          {msgSearch.open && (

            <MessageSearchBar

              query={msgSearch.query}

              onQueryChange={msgSearch.setQuery}

              matchCount={msgSearch.matches.length}

              matchIndex={msgSearch.matchIndex}

              onNext={msgSearch.next}

              onPrev={msgSearch.prev}

              onClose={msgSearch.closeSearch}

              placeholder="搜索本阶段对话消息…"

              testId="incubation-message-search"

            />

          )}

          {/* 原来这里是一整行说明，默认常驻。现在折叠成一行小字：点一下看全文，再点收起。 */}

          <CollapsibleText

            testId="incubation-context-read-hint"

            storageKey="ds.ai.incubation.contextHintCollapsed"

            text={`已读取「${stageMeta.label}」与全项目内容 · ${CONTEXT_READ_HINT}`}

          />



          {/* 蓝图卡默认折叠成一行「孵化蓝图 N%」：完整卡片（阶段胶囊 + 进度条 + 转正式书架）

              点摘要那行才展开，展开态刷新后保持。 */}

          <CollapsibleBlock

            testId="incubation-blueprint-block"

            storageKey="ds.ai.incubation.blueprintCollapsed"

            summary={`孵化蓝图 ${blueprintPercent}%`}

          >

            <IncubationBlueprintDock

              project={project}

              isDark={isDark}

              onSelectStage={(newStage) => {

                autoSave.schedule({ current_stage: newStage as any }, { flush: true });

              }}

            />

          </CollapsibleBlock>



          {error && (

            <Alert

              type="error"

              showIcon

              description={error}

              closable

              onClose={() => setError(null)}

              style={{ borderRadius: 10 }}

            />

          )}



          {/* 消息流 */}
          <CopilotMessageList
            chatScrollRef={chatScrollRef}
            chatEndRef={chatEndRef}
            chatLocal={chatLocal}
            visibleChat={visibleChat}
            busy={busy}
            sending={sending}
            acting={acting}
            thinkSecs={thinkSecs}
            isDark={isDark}
            stageMeta={stageMeta}
            actions={ACTIONS}
            onSendText={(q) => void sendText(q)}
            onAcceptCandidate={handleAcceptCandidate}
          />

        </div>

        )}

        {/* 审批卡片栈：与全局面板同一个宿主（独占槽位，不会叠两摞） */}

        <ApprovalHost />

        {/* 记忆胶囊抽屉：与创作/全局面板同一份记忆（后端同一张表），同一套列表与删除 */}

        <MemoryCapsuleDrawer

          open={memory.open}

          onClose={memory.close}

          count={memory.items.length}

          hint={MEMORY_CAPSULE_HINT}

        >

          <MemoryCapsuleBody capsule={memory} />

        </MemoryCapsuleDrawer>

        {/* 快捷指令与项目实体引用菜单浮层 */}
        <CopilotSlashMenu
          show={showSlashMenu}
          menuPos={slashMenuPos}
          options={slashOptions}
          selectedIndex={slashSelectedIdx}
          onSelectIndex={setSlashSelectedIdx}
        />
        <CopilotMentionMenu
          show={showMentionMenu}
          menuPos={slashMenuPos}
          options={mentionOptions}
          selectedIndex={mentionSelectedIdx}
          onSelectIndex={setMentionSelectedIdx}
          onInsertMention={(opt) => {
            setShowMentionMenu(false);
            setChatDraft((prev) => prev.replace(/@([^@\s]*)$/, '【' + opt.label + ': ' + opt.value + '】 '));
          }}
        />

      </AssistantShell>

    </>

  );

};



export default AICopilotPanel;

