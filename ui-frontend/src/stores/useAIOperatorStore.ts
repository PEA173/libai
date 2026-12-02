/**
 * 全局「可视化 AI 自动操作」状态库
 *
 * 职责：
 * - 让用户一眼看到当前是否处于 AI 自动操作态；
 * - 记录 AI 自主制定的动态多步流程（goal + steps），不局限单一固定流程；
 * - 实时维护当前操作的目标元素位置（targetRect）、虚拟光标坐标（cursorPos）与中文动作描述；
 * - 提供一键「停止并接管」中断信号，通知前端执行器与右侧 AI 助手立即停手。
 */
import { create } from 'zustand';

export interface AIOperatorStep {
  title: string;
  status: 'pending' | 'running' | 'done' | 'failed';
}

export interface AIOperatorRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

interface AIOperatorState {
  active: boolean;
  aborted: boolean;
  goal: string;
  steps: AIOperatorStep[];
  currentStepIndex: number;
  currentAction: string;
  targetRect: AIOperatorRect | null;
  cursorPos: { x: number; y: number } | null;
  lastUpdatedAt: number;

  startPlan: (goal: string, steps: string[], currentStepIndex?: number) => void;
  setAction: (actionLabel: string, rect?: AIOperatorRect | null) => void;
  advanceStep: (stepIndex: number, actionLabel?: string) => void;
  clearSpotlight: () => void;
  finish: () => void;
  abortAndTakeover: () => void;
  resetAbort: () => void;
}

export const useAIOperatorStore = create<AIOperatorState>((set) => ({
  active: false,
  aborted: false,
  goal: '',
  steps: [],
  currentStepIndex: 0,
  currentAction: '',
  targetRect: null,
  cursorPos: null,
  lastUpdatedAt: 0,

  startPlan: (goal, stepTitles, currentStepIndex = 0) => {
    const safeIndex = Math.max(0, Math.min(currentStepIndex, Math.max(0, stepTitles.length - 1)));
    const steps: AIOperatorStep[] = stepTitles.map((title, idx) => ({
      title,
      status: idx < safeIndex ? 'done' : idx === safeIndex ? 'running' : 'pending',
    }));
    set({
      active: true,
      aborted: false,
      goal: goal.trim() || 'AI 自动操作中',
      steps,
      currentStepIndex: safeIndex,
      currentAction: steps[safeIndex]?.title || goal.trim() || 'AI 正在准备操作…',
      lastUpdatedAt: Date.now(),
    });
  },

  setAction: (actionLabel, rect = null) =>
    set((state) => {
      const nextCursor = rect
        ? {
            x: Math.max(24, Math.min(window.innerWidth - 40, rect.left + Math.min(rect.width * 0.65, rect.width - 12))),
            y: Math.max(24, Math.min(window.innerHeight - 80, rect.top + rect.height * 0.5)),
          }
        : state.cursorPos ?? {
            x: Math.round(window.innerWidth * 0.45),
            y: Math.round(window.innerHeight * 0.35),
          };
      return {
        active: true,
        aborted: false,
        currentAction: actionLabel || state.currentAction,
        targetRect: rect,
        cursorPos: nextCursor,
        lastUpdatedAt: Date.now(),
      };
    }),

  advanceStep: (stepIndex, actionLabel) =>
    set((state) => {
      const steps = state.steps.map((s, idx) => ({
        ...s,
        status:
          idx < stepIndex
            ? ('done' as const)
            : idx === stepIndex
              ? ('running' as const)
              : ('pending' as const),
      }));
      return {
        active: true,
        steps,
        currentStepIndex: stepIndex,
        currentAction: actionLabel || steps[stepIndex]?.title || state.currentAction,
        lastUpdatedAt: Date.now(),
      };
    }),

  clearSpotlight: () =>
    set({
      targetRect: null,
      lastUpdatedAt: Date.now(),
    }),

  finish: () =>
    set({
      active: false,
      aborted: false,
      goal: '',
      steps: [],
      currentStepIndex: 0,
      currentAction: '',
      targetRect: null,
      cursorPos: null,
      lastUpdatedAt: Date.now(),
    }),

  abortAndTakeover: () => {
    set({
      active: false,
      aborted: true,
      currentAction: '',
      targetRect: null,
      cursorPos: null,
      lastUpdatedAt: Date.now(),
    });
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('global-ai:abort-stream', { detail: { reason: 'user_takeover' } }));
    }
  },

  resetAbort: () => set({ aborted: false }),
}));
