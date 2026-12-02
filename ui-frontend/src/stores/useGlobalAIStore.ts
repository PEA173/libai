/**
 * 全局 AI 助手事件与意图仓储（useGlobalAIStore）
 *
 * 职责分工边界（与 UI 壳仓储 useGlobalAIAssistantStore 彻底解耦）：
 * - 本 Store (useGlobalAIStore): 专职管理后台 Agent 推理事件流与意图状态（activeIntention、notifications、proactiveActions、currentContext 快照）
 * - UI 布局 Store (useGlobalAIAssistantStore): 专职管理右侧 AI 面板展开/折叠、拖拽宽度、与 MainLayout 并排同屏的 marginRight 几何计算
 *
 * P0 净化：移除了 PSI 五需求指标和 3D 情绪梯度（死状态，无消费方）。
 * 保留 activeIntention（Agent 当前执行意图）和通知/主动对话系统。
 *
 * 数据来源：后端 CreativeAgentLoop → WebSocket assist_intention → useAgentSync → 本 Store
 * 消费方：GlobalAIAssistant 组件（意图气泡 + 通知队列）
 */
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

export interface AgentNotificationItem {
  id: number;
  type: 'info' | 'warning' | 'error' | 'success';
  title: string;
  message: string;
  createdAt: number;
}

// V16: 主动对话操作按钮
export interface ProactiveAction {
  label: string;
  action: 'execute' | 'ignore' | 'custom';
  endpoint?: string;
  params?: Record<string, unknown>;
}

// V16: 主动对话消息（带操作按钮）
export interface ProactiveMessageData {
  content: string;
  title?: string;
  actions?: ProactiveAction[];
}

// V28: 当前上下文快照——让 AI 知道当前是什么页面、什么项目、什么章节
export interface CurrentContext {
  page: 'shelf' | 'novel' | 'chapter' | 'incubation' | 'creation' | 'editor' | 'settings' | 'chat';
  novelId?: string;
  chapterId?: string;
  projectId?: string;
  stage?: 'category' | 'title' | 'intro' | 'world' | 'gold_finger' | 'characters' | 'outline';
  selection?: string;
  focus?: string;
}

// V28: 主动建议——AI 根据当前上下文主动提出的建议
export interface AutoSuggestion {
  id: string;
  title: string;
  description: string;
  type: 'idea' | 'action' | 'question' | 'warning';
  action?: string;
  params?: Record<string, unknown>;
  createdAt: number;
  expiresAt: number;
}

// V28: 用户对建议的响应
export interface SuggestionResponse {
  suggestionId: string;
  accepted: boolean;
  actionTaken?: string;
  notes?: string;
}

interface GlobalAIState {
  // === Agent 执行意图 ===
  activeIntention: string;
  showHudPanel: boolean;

  // === 当前上下文 ===
  currentContext: CurrentContext;
  pendingTasks: string[]; // 待办任务列表

  // === 通知与主动对话 ===
  notifications: AgentNotificationItem[];
  proactiveMessage: string | null;
  proactiveMessageData: ProactiveMessageData | null;

  // === 自动建议（V28）===
  autoSuggestions: AutoSuggestion[];
  suggestionResponses: Record<string, SuggestionResponse>;

  // === Actions ===
  setActiveIntention: (intention: string) => void;
  toggleHudPanel: (show?: boolean) => void;
  setCurrentContext: (ctx: CurrentContext) => void;
  addPendingTask: (task: string) => void;
  completePendingTask: (task: string) => void;
  clearPendingTasks: () => void;
  addNotification: (n: Omit<AgentNotificationItem, 'id' | 'createdAt'>) => void;
  dismissNotification: (id: number) => void;
  setProactiveMessage: (msg: string | null) => void;
  setProactiveMessageData: (data: ProactiveMessageData | null) => void;
  // V28: 建议相关操作
  addAutoSuggestion: (suggestion: AutoSuggestion) => void;
  removeAutoSuggestion: (id: string) => void;
  setSuggestionResponse: (response: SuggestionResponse) => void;
}

let notificationIdCounter = 0;

// J.A.R.V.I.S 执行意图自动清除：状态一次最多展示 N 毫秒，避免"关闭仍显示"的顽固气泡
const INTENTION_AUTO_CLEAR_MS = 7000;
let intentionTimer: ReturnType<typeof setTimeout> | null = null;

export const useGlobalAIStore = create<GlobalAIState>()(
  persist(
    (set) => ({
      // 无占位意图：空即隐藏气泡；真实意图由后端 assist_intention 推送覆盖
      activeIntention: '',
      showHudPanel: false,
      currentContext: {
        page: 'shelf',
      },
      pendingTasks: [],
      notifications: [],
      proactiveMessage: null,
      proactiveMessageData: null,
      autoSuggestions: [],
      suggestionResponses: {},

      setActiveIntention: (intention) => {
        if (intentionTimer) {
          clearTimeout(intentionTimer);
          intentionTimer = null;
        }
        set({ activeIntention: intention || '' });
        if (intention) {
          // 每次新意图重置计时：展示到点后自动隐藏，关闭悬浮球/面板后也不会残留
          intentionTimer = setTimeout(() => {
            set({ activeIntention: '' });
          }, INTENTION_AUTO_CLEAR_MS);
        }
      },

      toggleHudPanel: (show) =>
        set((state) => ({
          showHudPanel: show !== undefined ? show : !state.showHudPanel,
        })),

      setCurrentContext: (ctx) =>
        set((state) => ({ currentContext: { ...state.currentContext, ...ctx } })),

      addPendingTask: (task) =>
        set((state) => ({
          pendingTasks: [...state.pendingTasks, task],
        })),

      completePendingTask: (task) =>
        set((state) => ({
          pendingTasks: state.pendingTasks.filter((t) => t !== task),
        })),

      clearPendingTasks: () =>
        set({ pendingTasks: [] }),

      addNotification: (n) =>
        set((state) => ({
          notifications: [
            ...state.notifications,
            {
              ...n,
              id: ++notificationIdCounter,
              createdAt: Date.now(),
            },
          ].slice(-10), // 最多保留 10 条
        })),

      dismissNotification: (id) =>
        set((state) => ({
          notifications: state.notifications.filter((n) => n.id !== id),
        })),

      setProactiveMessage: (msg) => set({ proactiveMessage: msg }),
      setProactiveMessageData: (data) => set({ proactiveMessageData: data }),

      // V28: 建议相关操作
      addAutoSuggestion: (suggestion) =>
        set((state) => ({
          autoSuggestions: [...state.autoSuggestions, suggestion].slice(-10),
        })),

      removeAutoSuggestion: (id) =>
        set((state) => ({
          autoSuggestions: state.autoSuggestions.filter((s) => s.id !== id),
        })),

      setSuggestionResponse: (response) =>
        set((state) => ({
          suggestionResponses: {
            ...state.suggestionResponses,
            [response.suggestionId]: response,
          },
        })),
    }),
    {
      name: 'lizuihaoshi-global-ai-storage',
      partialize: (state) => ({
        showHudPanel: state.showHudPanel,
        currentContext: state.currentContext,
      }),
    }
  )
);
