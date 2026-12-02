/**
 * 手机访问与实时同屏状态管理 Store (useMobileSyncStore)
 *
 * 管理 WebSocket 连接、局域网与公网同屏信令、页面路由随动、屏幕流与反向遥控
 */
import { create } from 'zustand';
import type { ConnectedDeviceInfo } from '@/api/mobileSync';

export interface MobileSyncState {
  // 连接状态
  connected: boolean;
  connecting: boolean;
  deviceId: string;
  deviceType: 'pc' | 'mobile';
  deviceName: string;
  roomId: string;
  latencyMs: number;
  connectedDevices: ConnectedDeviceInfo[];

  // 实时同屏业务状态
  currentPath: string;
  novelId: string | null;
  chapterId: string | null;
  chapterTitle: string;
  contentSnippet: string;
  scrollRatio: number;
  wordCount: number;

  // 屏幕镜像推流状态
  isScreenSharing: boolean;
  latestScreenFrame: string | null; // Base64 JPEG/PNG 画面流

  /**
   * connectedDevices 是否来自信令中枢的实时推送（DEVICE_JOINED / DEVICE_LEFT）。
   * false 表示这份名单只是后端快照（上次拉取时），界面必须如实标注，不能当作实时。
   */
  deviceListLive: boolean;

  // 操作与回调
  ws: WebSocket | null;
  connect: (role?: 'pc' | 'mobile', name?: string, wsUrlOverride?: string) => void;
  disconnect: () => void;
  broadcastState: (partial: Partial<{
    currentPath: string;
    novelId: string | null;
    chapterId: string | null;
    chapterTitle: string;
    contentSnippet: string;
    scrollRatio: number;
    wordCount: number;
  }>) => void;
  sendRemoteAction: (action: string, payload?: any) => void;
  /** 返回是否真的送进了信令通道；false 表示这一帧被丢弃（手机端不可能收到） */
  sendScreenFrame: (frameBase64: string) => boolean;
  /** 用后端快照初始化设备名单（不发实时标记） */
  seedDevices: (devices: ConnectedDeviceInfo[]) => void;
  setIsScreenSharing: (val: boolean) => void;
  actionListeners: Array<(action: string, payload: any) => void>;
  addActionListener: (fn: (action: string, payload: any) => void) => () => void;
}

export const useMobileSyncStore = create<MobileSyncState>((set, get) => {
  let pingInterval: any = null;
  let reconnectTimer: any = null;
  let reconnectAttempts = 0;
  let intentionalDisconnect = false;

  const scheduleReconnect = (role: 'pc' | 'mobile', name?: string, wsUrlOverride?: string) => {
    if (intentionalDisconnect) return;
    if (reconnectTimer) clearTimeout(reconnectTimer);
    // 渐进退避快速重连：第1次 400ms 极速自愈，随后 1200ms、2500ms
    const delay = reconnectAttempts === 0 ? 400 : reconnectAttempts === 1 ? 1200 : 2500;
    reconnectAttempts++;
    reconnectTimer = setTimeout(() => {
      get().connect(role, name, wsUrlOverride);
    }, delay);
  };

  return {
    connected: false,
    connecting: false,
    deviceId: `dev_${Math.random().toString(36).substring(2, 9)}`,
    deviceType: 'pc',
    deviceName: '宿主电脑',
    roomId: 'default_room',
    latencyMs: 0,
    connectedDevices: [],
    deviceListLive: false,

    currentPath: '/',
    novelId: null,
    chapterId: null,
    chapterTitle: '',
    contentSnippet: '',
    scrollRatio: 0,
    wordCount: 0,

    isScreenSharing: false,
    latestScreenFrame: null,

    ws: null,
    actionListeners: [],

    addActionListener: (fn) => {
      set((s) => ({ actionListeners: [...s.actionListeners, fn] }));
      return () => {
        set((s) => ({ actionListeners: s.actionListeners.filter((l) => l !== fn) }));
      };
    },

    connect: (role = 'pc', name, wsUrlOverride) => {
      intentionalDisconnect = false;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      const currentWs = get().ws;
      if (currentWs && (currentWs.readyState === WebSocket.OPEN || currentWs.readyState === WebSocket.CONNECTING)) {
        return;
      }

      const deviceId = get().deviceId;
      const deviceName = name || (role === 'pc' ? '电脑端工作台' : '手机同屏端');
      const roomId = get().roomId;

      // 构造 WebSocket 目标地址
      let wsUrl = wsUrlOverride;
      if (!wsUrl) {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const host = window.location.host;
        const storedToken = (typeof sessionStorage !== 'undefined' ? sessionStorage.getItem('lizuihaoshi_mobile_token') : '') || '';
        const queryToken = typeof window !== 'undefined' ? (new URLSearchParams(window.location.search).get('token') || new URLSearchParams(window.location.search).get('pin') || '') : '';
        if (queryToken && typeof sessionStorage !== 'undefined') {
          try {
            sessionStorage.setItem('lizuihaoshi_mobile_token', queryToken);
          } catch (storageErr) {
            console.warn('[MobileSync] 保存会话 token 失败:', storageErr);
          }
        }
        const effectivePin = queryToken || storedToken;
        const pinParam = effectivePin ? `&pin=${encodeURIComponent(effectivePin)}` : '';
        wsUrl = `${protocol}//${host}/api/settings/mobile/sync/ws?device_id=${encodeURIComponent(deviceId)}&device_type=${encodeURIComponent(role)}&device_name=${encodeURIComponent(deviceName)}&room_id=${encodeURIComponent(roomId)}${pinParam}`;
      }

      set({ connecting: true, deviceType: role, deviceName });

      try {
        const socket = new WebSocket(wsUrl);

        socket.onopen = () => {
          reconnectAttempts = 0;
          set({ connected: true, connecting: false, ws: socket });

          // 握手成功后立即测一次往返延迟
          try {
            socket.send(JSON.stringify({ type: 'PING', ts: Date.now() }));
          } catch (err) {
            console.warn('[MobileSync] Ping send error:', err);
          }

          // 启动周期性心跳 Ping 测速 (4秒间隔，保持灵敏状态检测)
          if (pingInterval) clearInterval(pingInterval);
          pingInterval = setInterval(() => {
            if (socket.readyState === WebSocket.OPEN) {
              socket.send(JSON.stringify({ type: 'PING', ts: Date.now() }));
            }
          }, 4000);

          // 如果是 PC 端且当前有状态，立即广播一次基线状态
          if (role === 'pc') {
            const { currentPath, novelId, chapterId, chapterTitle, scrollRatio, wordCount, contentSnippet } = get();
            socket.send(JSON.stringify({
              type: 'SYNC_STATE',
              payload: { currentPath, novelId, chapterId, chapterTitle, scrollRatio, wordCount, contentSnippet }
            }));
          }
        };

        socket.onmessage = (event) => {
          try {
            const msg = JSON.parse(event.data);
            if (!msg || typeof msg !== 'object') return;

            switch (msg.type) {
              case 'PONG': {
                const now = Date.now();
                if (typeof msg.ts === 'number') {
                  set({ latencyMs: Math.max(1, now - msg.ts) });
                }
                break;
              }
              case 'SYNC_STATE': {
                const payload = msg.payload || {};
                set({
                  currentPath: payload.currentPath ?? get().currentPath,
                  novelId: payload.novelId ?? get().novelId,
                  chapterId: payload.chapterId ?? get().chapterId,
                  chapterTitle: payload.chapterTitle ?? get().chapterTitle,
                  contentSnippet: payload.contentSnippet ?? get().contentSnippet,
                  scrollRatio: typeof payload.scrollRatio === 'number' ? payload.scrollRatio : get().scrollRatio,
                  wordCount: typeof payload.wordCount === 'number' ? payload.wordCount : get().wordCount,
                });
                break;
              }
              case 'REMOTE_ACTION': {
                const { action, payload } = msg;
                get().actionListeners.forEach((listener) => {
                  try {
                    listener(action, payload);
                  } catch (err) {
                    console.error('[MobileSync] Action listener error:', err);
                  }
                });
                break;
              }
              case 'SCREEN_FRAME': {
                if (msg.frame) {
                  set({ latestScreenFrame: msg.frame });
                }
                break;
              }
              case 'DEVICE_JOINED': {
                const dev = msg.device;
                const joinedId = dev && dev.id ? String(dev.id) : '';
                if (!joinedId) {
                  set({ deviceListLive: true });
                  break;
                }
                const joined: ConnectedDeviceInfo = {
                  id: joinedId,
                  type: dev.type === 'mobile' ? 'mobile' : 'pc',
                  name: String(dev.name || (dev.type === 'mobile' ? '手机端' : '电脑端')),
                  connectedAt: String(dev.connected_at || dev.connectedAt || ''),
                };
                set((s) => ({
                  connectedDevices: [...s.connectedDevices.filter((d) => d.id !== joinedId), joined],
                  deviceListLive: true,
                }));
                break;
              }
              case 'DEVICE_LEFT': {
                const leftId = String(msg.device_id || msg.deviceId || '');
                set((s) => ({
                  connectedDevices: leftId ? s.connectedDevices.filter((d) => d.id !== leftId) : s.connectedDevices,
                  deviceListLive: true,
                }));
                break;
              }
            }
          } catch (e) {
            console.error('[MobileSync] 解析 WS 消息失败:', e);
          }
        };

        socket.onclose = (ev) => {
          // 通道断了就再也收不到设备变动：名单退回"上次已知"，界面需如实标注
          set({ connected: false, connecting: false, ws: null, deviceListLive: false });
          if (pingInterval) clearInterval(pingInterval);
          // 4003 表示 PIN 码校验失败，禁止无限重连死锁
          if (ev && ev.code === 4003) {
            console.warn('[MobileSync] PIN 校验未通过 (4003)，已停止自动重连，请重新扫描最新二维码');
            return;
          }
          scheduleReconnect(role, name, wsUrlOverride);
        };

        socket.onerror = (err) => {
          console.error('[MobileSync] WebSocket 错误:', err);
          set({ connected: false, connecting: false });
        };
      } catch (err) {
        console.error('[MobileSync] 无法创建 WebSocket 连接:', err);
        set({ connected: false, connecting: false, ws: null });
        scheduleReconnect(role, name, wsUrlOverride);
      }
    },

    disconnect: () => {
      intentionalDisconnect = true;
      reconnectAttempts = 0;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      const socket = get().ws;
      if (socket) {
        socket.close();
      }
      if (pingInterval) clearInterval(pingInterval);
      set({ connected: false, connecting: false, ws: null });
    },

    broadcastState: (partial) => {
      set(partial);
      const socket = get().ws;
      if (socket && socket.readyState === WebSocket.OPEN) {
        const payload = {
          currentPath: partial.currentPath ?? get().currentPath,
          novelId: partial.novelId ?? get().novelId,
          chapterId: partial.chapterId ?? get().chapterId,
          chapterTitle: partial.chapterTitle ?? get().chapterTitle,
          contentSnippet: partial.contentSnippet ?? get().contentSnippet,
          scrollRatio: partial.scrollRatio ?? get().scrollRatio,
          wordCount: partial.wordCount ?? get().wordCount,
        };
        socket.send(JSON.stringify({ type: 'SYNC_STATE', payload }));
      }
    },

    sendRemoteAction: (action, payload) => {
      const socket = get().ws;
      if (socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'REMOTE_ACTION', action, payload }));
      }
    },

    sendScreenFrame: (frameBase64) => {
      const socket = get().ws;
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        return false;
      }
      // 背压控制：当 WebSocket 发送缓冲区积压超过 128KB 时主动丢帧
      // 防止公网穿透/弱网环境下数据堆积引发高延迟与主线程卡顿
      if (socket.bufferedAmount > 128 * 1024) {
        return false;
      }
      socket.send(JSON.stringify({ type: 'SCREEN_FRAME', frame: frameBase64 }));
      return true;
    },

    seedDevices: (devices) => {
      const list = Array.isArray(devices) ? devices : [];
      set({ connectedDevices: list, deviceListLive: false });
    },

    setIsScreenSharing: (val) => set({ isScreenSharing: val }),
  };
});
