/**
 * useAIContextStore — 统一 AI 助手的全局上下文注册表（合三为一底座）
 *
 * 职责：
 * - 页面（章节编辑器 / 孵化工作区）挂载时向此 store 注册当前上下文适配器（ActiveAIContext），
 *   离开页面时自动注销并回落为通用模式（global）。
 * - 统一 AI 助手外壳（GlobalAIAssistant）订阅此 store，在顶栏渲染上下文胶囊，
 *   并在左侧会话栏默认筛选「当前作品 / 当前项目会话」（可一键切到「全部会话」）。
 */
import { create } from 'zustand';
import type { ChatScope } from '@/api/chatThreads';

export interface AIQuickPrompt {
  id: string;
  label: string;
  prompt: string;
  /** true = 该指令需要正文选区；无选区时先弹「引用本章最后一段 / 去选中」确认 */
  requiresSelection?: boolean;
}

export interface AIMessageAction {
  id: string;
  label: string;
  title?: string;
  onClick: (content: string, messageId: string) => void | Promise<void>;
}

export interface ActiveAIContext {
  scope: Exclude<ChatScope, 'global'>;
  /** 作品 ID（editor）或孵化项目 ID（incubation） */
  targetId: string;
  /** 作品名或孵化项目名 */
  targetTitle: string;
  /** 次级定位标签，如「第 1 章」或「角色设定」 */
  subLabel?: string;
  chapterId?: string;
  stage?: string;
  /** 当前场景注入的快捷提问芯片 */
  quickPrompts?: AIQuickPrompt[];
  /** 当前场景注入的消息级动作（如「插入正文」「写回当前阶段」） */
  messageActions?: AIMessageAction[];
  /** 可选：发送消息时由场景适配器接管自定义流式端点或上下文拼装 */
  buildExtraContext?: () => Record<string, unknown>;
}

export type SessionFilterMode = 'context' | 'editor' | 'incubation' | 'global' | 'all';

interface AIContextStoreState {
  activeContext: ActiveAIContext | null;
  /** 用户手动点击上下文胶囊的 × 时临时解绑为通用模式 */
  detached: boolean;
  /** 会话列表筛选模式：默认只看当前作品/项目会话，点 tab 可看全部 */
  sessionFilter: SessionFilterMode;

  registerContext: (ctx: ActiveAIContext) => void;
  clearContext: (scope?: Exclude<ChatScope, 'global'>) => void;
  setDetached: (detached: boolean) => void;
  setSessionFilter: (mode: SessionFilterMode) => void;
}

export const useAIContextStore = create<AIContextStoreState>((set) => ({
  activeContext: null,
  detached: false,
  sessionFilter: 'context',

  registerContext: (ctx) =>
    set((prev) => {
      const targetChanged =
        prev.activeContext?.scope !== ctx.scope ||
        prev.activeContext?.targetId !== ctx.targetId;
      return {
        activeContext: ctx,
        // 切换到新作品或新孵化项目时自动恢复绑定并切回「当前场景会话」
        detached: targetChanged ? false : prev.detached,
        sessionFilter: targetChanged ? 'context' : prev.sessionFilter,
      };
    }),

  clearContext: (scope) =>
    set((prev) => {
      if (scope && prev.activeContext?.scope !== scope) return prev;
      return {
        activeContext: null,
        detached: false,
        sessionFilter: prev.sessionFilter === 'context' ? 'global' : prev.sessionFilter,
      };
    }),

  setDetached: (detached) => set({ detached }),
  setSessionFilter: (sessionFilter) => set({ sessionFilter }),
}));
