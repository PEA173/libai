/**
 * P2-A: 心流状态 Zustand Store — 全局共享心流追踪数据
 *
 * 替代原 useFlowTracker hook，解决 ChapterEditor 与 useAgentSync 实例断裂问题。
 * ChapterEditor 通过 actions 写入追踪数据，useAgentSync 通过 selectors 读取。
 */
import { create } from 'zustand';
import { useEffect } from 'react';

// 心流指数计算阈值
const FLOW_TYPING_SPEED_THRESHOLD = 3;
const FLOW_DELETE_COUNT_THRESHOLD = 3;
const FLOW_PAUSE_THRESHOLD_MS = 30000;
const BLOCKER_PAUSE_THRESHOLD_MS = 45000;
const BLOCKER_DELETE_COUNT_THRESHOLD = 5;
const BLOCKER_JUMP_COUNT_THRESHOLD = 5;

// 时间窗口
const TYPING_WINDOW_MS = 10000;
const EVENT_WINDOW_MS = 60000;
const COMPUTE_INTERVAL_MS = 2000;

interface KeystrokeTimestamp {
  time: number;
}

interface FlowState {
  flowIndex: number;
  blockerIndex: number;
  typingSpeed: number;
  pauseDuration: number;
  // Internal tracking data (not exposed to consumers)
  _keystrokes: KeystrokeTimestamp[];
  _deletions: number[];
  _cursorJumps: number[];
  _lastKeystrokeTime: number;
  // Actions
  trackKeystroke: () => void;
  trackDeletion: () => void;
  trackCursorJump: () => void;
  _compute: () => void;
}

export const useFlowStore = create<FlowState>((set, get) => ({
  flowIndex: 0.0,
  blockerIndex: 0.0,
  typingSpeed: 0,
  pauseDuration: 0,
  _keystrokes: [],
  _deletions: [],
  _cursorJumps: [],
  _lastKeystrokeTime: Date.now(),

  trackKeystroke: () => {
    const now = Date.now();
    const cutoff = now - TYPING_WINDOW_MS;
    set((state) => ({
      _keystrokes: [...state._keystrokes.filter((k) => k.time > cutoff), { time: now }],
      _lastKeystrokeTime: now,
    }));
  },

  trackDeletion: () => {
    const now = Date.now();
    const cutoff = now - EVENT_WINDOW_MS;
    set((state) => ({
      _deletions: [...state._deletions.filter((t) => t > cutoff), now],
    }));
  },

  trackCursorJump: () => {
    const now = Date.now();
    const cutoff = now - EVENT_WINDOW_MS;
    set((state) => ({
      _cursorJumps: [...state._cursorJumps.filter((t) => t > cutoff), now],
    }));
  },

  _compute: () => {
    const now = Date.now();
    const state = get();

    // 打字速度: 最近 10 秒内按键数 / 10
    const typingCutoff = now - TYPING_WINDOW_MS;
    const recentKeystrokes = state._keystrokes.filter((k) => k.time > typingCutoff);
    const speed = recentKeystrokes.length / (TYPING_WINDOW_MS / 1000);

    // 停顿时长
    const pause = now - state._lastKeystrokeTime;

    // 删除次数和光标跳转次数（60 秒窗口）
    const eventCutoff = now - EVENT_WINDOW_MS;
    const deleteCount = state._deletions.filter((t) => t > eventCutoff).length;
    const jumpCount = state._cursorJumps.filter((t) => t > eventCutoff).length;

    // 心流指数计算
    let fIndex = 0.0;
    if (speed > FLOW_TYPING_SPEED_THRESHOLD && deleteCount < FLOW_DELETE_COUNT_THRESHOLD) {
      fIndex = 0.8;
    } else if (speed > FLOW_TYPING_SPEED_THRESHOLD * 0.5) {
      fIndex = 0.5;
    } else {
      fIndex = 0.2;
    }
    if (pause > FLOW_PAUSE_THRESHOLD_MS) {
      fIndex = Math.min(fIndex, 0.3);
    }

    // 阻碍指数计算
    let bIndex = 0.0;
    if (pause > BLOCKER_PAUSE_THRESHOLD_MS && deleteCount > BLOCKER_DELETE_COUNT_THRESHOLD) {
      bIndex = 0.7;
    } else if (pause > BLOCKER_PAUSE_THRESHOLD_MS * 0.7 || deleteCount > BLOCKER_DELETE_COUNT_THRESHOLD * 2) {
      bIndex = 0.4;
    } else {
      bIndex = 0.1;
    }
    if (speed > FLOW_TYPING_SPEED_THRESHOLD && deleteCount < 2) {
      bIndex = Math.min(bIndex, 0.2);
    }
    // 光标跳转影响阻碍指数
    if (jumpCount > BLOCKER_JUMP_COUNT_THRESHOLD) {
      bIndex = Math.max(bIndex, 0.5);
    }

    set({ flowIndex: fIndex, blockerIndex: bIndex, typingSpeed: speed, pauseDuration: pause });
  },
}));

/**
 * 启动心流计算定时器的 hook（在组件顶层调用一次）
 * 每 2 秒触发 _compute 计算最新的心流/阻碍指数
 */
export function useFlowComputeTimer() {
  const compute = useFlowStore((s) => s._compute);
  useEffect(() => {
    const interval = setInterval(compute, COMPUTE_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [compute]);
}
