import { create } from 'zustand';
import {
  startHeartbeat as apiStartHeartbeat,
  stopHeartbeat as apiStopHeartbeat,
  startLocalHeartbeat as apiStartLocalHeartbeat,
  stopLocalHeartbeat as apiStopLocalHeartbeat,
  isOfflineMode as apiIsOfflineMode,
  resetOfflineMode as apiResetOfflineMode,
  getLocalStatus as apiGetLocalStatus,
  getCloudStatus as apiGetCloudStatus,
  forceBackendRecheck as apiForceBackendRecheck,
  type BackendStatus,
} from '../api/client';
import { useNovelStore } from './useNovelStore';

// ========== 双轨制连接状态 ==========
// 本地 Ollama 状态（独立通道，不受云端检测结果影响）
type LocalStatus = 'offline' | 'loading' | 'online';
// 后端服务状态（独立通道，不受本地检测结果影响）
// 取值集合与判据由 client.ts 的 BackendStatus 单一来源提供，这里不再抄一份

interface ConnectionState {
  // ===== 向后兼容：原有单一状态 =====
  isOnline: boolean;
  lastHeartbeat: number;

  // ===== 双轨制：本地 Ollama 状态 =====
  localStatus: LocalStatus;
  localVram: string;

  // ===== 双轨制：后端服务状态 =====
  cloudStatus: BackendStatus;

  // ===== Actions =====
  startHeartbeat: () => void;
  stopHeartbeat: () => void;
  syncConnectionStatus: () => void;
  /** 真的发一次探测再同步（syncConnectionStatus 只抄缓存，不发包） */
  recheckBackend: () => Promise<void>;
  /** 真重连：先探测，探不通且是开发环境时请 dev server 拉起后端再探；返回是否已连上 */
  retryConnection: () => Promise<boolean>;
  setLocalStatus: (status: LocalStatus, vram?: string) => void;
  setCloudStatus: (status: BackendStatus) => void;

}

export const useConnectionStore = create<ConnectionState>()((set, get) => ({
  // 向后兼容
  isOnline: true,
  lastHeartbeat: Date.now(),

  // 双轨制初始值：还没有任何探测结果，所以后端状态是「检测中」而不是「连接异常」
  localStatus: 'offline' as LocalStatus,
  localVram: '',
  cloudStatus: 'testing' as BackendStatus,

  startHeartbeat: () => {
    const existingPoll = (get() as any)._pollInterval;
    if (existingPoll) {
      clearInterval(existingPoll);
      (get() as any)._pollInterval = null;
    }
    // 启动云端心跳（原有逻辑）
    apiStartHeartbeat();
    // 启动本地心跳（新增：独立计时器，互不阻塞）
    apiStartLocalHeartbeat();

    const pollInterval = setInterval(() => {
      get().syncConnectionStatus();
    }, 2000);
    (get() as any)._pollInterval = pollInterval;
  },

  stopHeartbeat: () => {
    apiStopHeartbeat();
    apiStopLocalHeartbeat();
    const pollInterval = (get() as any)._pollInterval;
    if (pollInterval) {
      clearInterval(pollInterval);
      (get() as any)._pollInterval = null;
    }
  },

  syncConnectionStatus: () => {
    // 同步云端状态（向后兼容）
    const offline = apiIsOfflineMode();
    const prevOnline = get().isOnline;
    const nowOnline = !offline;
    if (prevOnline !== nowOnline) {
      set({ isOnline: nowOnline });
      if (nowOnline) {
        set({ lastHeartbeat: Date.now() });
        useNovelStore.getState().syncOfflineChanges();
      }
    }

    // 同步双轨制状态（从 client 层读取最新值）
    const localInfo = apiGetLocalStatus();
    if (localInfo.status !== get().localStatus || localInfo.vram !== get().localVram) {
      set({ localStatus: localInfo.status, localVram: localInfo.vram });
    }

    const cloudInfo = apiGetCloudStatus();
    if (cloudInfo.status !== get().cloudStatus) {
      set({ cloudStatus: cloudInfo.status });
    }
  },

  recheckBackend: async () => {
    // 先让 client 层真发一次探测，再把结果抄进 store：
    // 只调 syncConnectionStatus 的话状态不会变（它读的是缓存），
    // 那正是 apiFetch 里"注释说立刻重探、实际什么都没探"的错处。
    await apiForceBackendRecheck();
    get().syncConnectionStatus();
  },

  retryConnection: async () => {
    apiResetOfflineMode();
    set({ isOnline: true, lastHeartbeat: Date.now(), cloudStatus: 'testing' as BackendStatus });
    get().startHeartbeat();
    // 先真探测一次：后端只是被误判离线时到这里就恢复了
    await get().recheckBackend();
    if (get().cloudStatus !== 'connected' && import.meta.env.DEV) {
      // 开发版后端进程死了的话探测永远探不活（正式版有看门狗重启）：
      // 请 dev server 的回环端点把后端拉起，等它 health 就绪后再探一次。
      // 生产构建没有这个端点，import.meta.env.DEV 为假时整段不执行。
      try {
        const r = await fetch('/__dev/backend/reconnect', { method: 'POST' });
        if (r.ok) await get().recheckBackend();
      } catch {
        // 拉起失败不抛错：最终状态以 cloudStatus 为准，由调用方如实提示
      }
    }
    const ok = get().cloudStatus === 'connected';
    if (ok) useNovelStore.getState().syncOfflineChanges();
    return ok;
  },

  setLocalStatus: (status, vram) => {
    set({ localStatus: status, ...(vram !== undefined ? { localVram: vram } : {}) });
  },

  setCloudStatus: (status) => {
    set({ cloudStatus: status });
  },

}));
