import { create } from 'zustand';
import {
  startHeartbeat as apiStartHeartbeat,
  stopHeartbeat as apiStopHeartbeat,
  startLocalHeartbeat as apiStartLocalHeartbeat,
  stopLocalHeartbeat as apiStopLocalHeartbeat,
  isOfflineMode as apiIsOfflineMode,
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
  /** 「重试连接」进行中：按钮转圈禁用，防连点 */
  retrying: boolean;
  /** 上次重试失败原因（大白话，明示在离线横幅里）；成功或未重试为空 */
  retryError: string;
  /** 开发版看门狗状态（仅 DEV 有值，安装版恒空）：phase + 明示文案 */
  watchdogPhase: string;
  watchdogMessage: string;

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
  retrying: false,
  retryError: '',
  watchdogPhase: '',
  watchdogMessage: '',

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
      // 开发版看门狗状态同步进横幅（正在自动重启/已恢复/停手原因）；
      // 安装版没有这个端点，也不发这个请求。
      if (import.meta.env.DEV && !(get() as any)._watchdogInFlight) {
        (get() as any)._watchdogInFlight = true;
        fetch('/__dev/backend/watchdog')
          .then((r) => (r.ok && typeof r.json === 'function' ? r.json() : null))
          .then((body) => {
            if (!body) return;
            const phase = String(body.phase || '');
            const message = String(body.message || '');
            if (phase !== get().watchdogPhase || message !== get().watchdogMessage) {
              set({ watchdogPhase: phase, watchdogMessage: message });
            }
            // 看门狗把后端拉活了：立刻真探一次，横幅/离线标志随心跳判据恢复
            if (phase === 'recovered' && get().cloudStatus !== 'connected') {
              void get().recheckBackend();
            }
          })
          .catch(() => {})
          .finally(() => { (get() as any)._watchdogInFlight = false; });
      }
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
    // 单飞：重试进行中再点直接返回当前结果，不叠加探测/拉起
    if (get().retrying) return get().cloudStatus === 'connected';
    // 不先清离线标志：旧写法点下去横幅闪消又回来，失败还被吞掉，
    // 用户看到的就是「点了没反应」（2026-12-22 实测）。横幅留着，
    // 按钮转圈，成败都明示；真连上后由心跳判据统一清横幅。
    set({ retrying: true, retryError: '' });
    let failure = '';
    try {
      get().startHeartbeat();
      // 先真探测一次（force 跳过冷却：用户亲手点的必须真探）：
      // 后端只是被误判离线时到这里就恢复了
      await apiForceBackendRecheck(true);
      get().syncConnectionStatus();
      if (get().cloudStatus !== 'connected' && import.meta.env.DEV) {
        // 开发版后端死了/僵死的话探测永远探不活（正式版有看门狗重启）：
        // 请 dev server 的回环端点核端口、清僵死进程、拉起后端，
        // 等它 health 就绪后再探一次。生产构建没有这个端点。
        try {
          const r = await fetch('/__dev/backend/reconnect', { method: 'POST' });
          const body = typeof r.json === 'function' ? await r.json().catch(() => null) : null;
          if (r.ok) {
            await apiForceBackendRecheck(true);
            get().syncConnectionStatus();
          } else {
            failure = body?.error || `后端拉起失败（HTTP ${r.status}）`;
          }
        } catch {
          failure = '连不上开发服务器的后端拉起端点，请确认前端开发服务还在运行';
        }
      }
    } finally {
      const ok = get().cloudStatus === 'connected';
      set({
        retrying: false,
        retryError: ok
          ? ''
          : failure || '后端仍未响应，自动重连会继续尝试；也可以稍后再点重试',
      });
      if (ok) {
        set({ lastHeartbeat: Date.now() });
        useNovelStore.getState().syncOfflineChanges();
      }
    }
    return get().cloudStatus === 'connected';
  },

  setLocalStatus: (status, vram) => {
    set({ localStatus: status, ...(vram !== undefined ? { localVram: vram } : {}) });
  },

  setCloudStatus: (status) => {
    set({ cloudStatus: status });
  },

}));
