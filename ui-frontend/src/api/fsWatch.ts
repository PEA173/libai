/**
 * T-475：文件变更推送的浏览器侧订阅器（域C D1-6）。
 *
 * 通道不新开：仍然连现有的同源 /ws/notifications（与 useAgentSync 同一条后端通道，
 * 后端 ProactiveConversationSystem.broadcast_raw 会向所有连接广播）。本模块只做三件事：
 *   1) 把 fs_change 帧过滤出来，别的帧一概不管；
 *   2) 分发给订阅者（store / 编辑器提示）；
 *   3) 断线按 1s→10s 退避重连，25s 一次 ping（后端空闲 5 分钟会踢）。
 *
 * 为什么不直接复用 useAgentSync 的 socket：那是 hooks 层的连接，store 与编辑器组件
 * 不能反向依赖它；这里独立订阅，模块边界干净，出问题也只影响自动刷新这一条支路。
 */

export type FsChangeKind = 'created' | 'modified' | 'deleted';

export interface FsChangeFile {
  root: string;
  path: string;
  kind: FsChangeKind;
}

export interface FsChangeDir {
  root: string;
  dir: string;
  count: number;
  kinds: FsChangeKind[];
}

export interface FsChangeBatch {
  total: number;
  truncated: boolean;
  roots: string[];
  dirs: FsChangeDir[];
  files: FsChangeFile[];
}

export interface FsChangeMessage {
  type: 'fs_change';
  v: number;
  ts: number;
  engine?: string;
  batch: FsChangeBatch;
}

export const FS_CHANGE_TYPE = 'fs_change';

const RECONNECT_MIN_MS = 1000;
const RECONNECT_MAX_MS = 10000;
const PING_INTERVAL_MS = 25000;

export type FsWatchListener = (message: FsChangeMessage) => void;

/** 把一帧解析成 FsChangeMessage；不是 fs_change（或字段残缺）返回 null。 */
export function parseFsChange(raw: unknown): FsChangeMessage | null {
  let payload: any = raw;
  if (typeof raw === 'string') {
    try {
      payload = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!payload || typeof payload !== 'object') return null;
  if (payload.type !== FS_CHANGE_TYPE) return null;
  const batch = payload.batch;
  if (!batch || typeof batch !== 'object') return null;
  const dirs: FsChangeDir[] = Array.isArray(batch.dirs)
    ? batch.dirs
        .filter((d: any) => d && typeof d.dir === 'string')
        .map((d: any) => ({
          root: String(d.root ?? ''),
          dir: String(d.dir),
          count: Number(d.count) || 0,
          kinds: Array.isArray(d.kinds) ? (d.kinds as FsChangeKind[]) : [],
        }))
    : [];
  const files: FsChangeFile[] = Array.isArray(batch.files)
    ? batch.files
        .filter((f: any) => f && typeof f.path === 'string')
        .map((f: any) => ({
          root: String(f.root ?? ''),
          path: String(f.path),
          kind: (f.kind as FsChangeKind) ?? 'modified',
        }))
    : [];
  return {
    type: FS_CHANGE_TYPE,
    v: Number(payload.v) || 1,
    ts: Number(payload.ts) || Date.now(),
    engine: typeof payload.engine === 'string' ? payload.engine : undefined,
    batch: {
      total: Number(batch.total) || files.length,
      truncated: Boolean(batch.truncated),
      roots: Array.isArray(batch.roots) ? batch.roots.map(String) : [],
      dirs,
      files,
    },
  };
}

interface SocketLike {
  readyState: number;
  send: (data: string) => void;
  close: () => void;
  onopen: ((ev: any) => void) | null;
  onmessage: ((ev: { data: any }) => void) | null;
  onclose: ((ev: any) => void) | null;
  onerror: ((ev: any) => void) | null;
}

export interface FsWatchClientOptions {
  /** 测试注入口；默认 new WebSocket(url) */
  socketFactory?: (url: string) => SocketLike;
  /** 拼接同源 WS 地址（默认与 useAgentSync 一致） */
  urlFactory?: () => string;
}

export function defaultFsWatchUrl(): string {
  if (typeof window === 'undefined') return '';
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/ws/notifications`;
}

export class FsWatchClient {
  private socket: SocketLike | null = null;
  private listeners = new Set<FsWatchListener>();
  private options: FsWatchClientOptions;
  private running = false;
  private attempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private lastAt: number | null = null;
  private received = 0;

  constructor(options: FsWatchClientOptions = {}) {
    this.options = options;
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    this.connect();
  }

  stop(): void {
    this.running = false;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.clearPing();
    try {
      this.socket?.close();
    } catch {
      /* 关闭失败无所谓：连接已经没用了 */
    }
    this.socket = null;
  }

  subscribe(listener: FsWatchListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  get status() {
    return {
      running: this.running,
      connected: this.socket?.readyState === 1,
      received: this.received,
      lastAt: this.lastAt,
    };
  }

  /** 单帧入口：解析 + 分发（测试直接调这里，不需要真 WS）。 */
  handleFrame(raw: unknown): FsChangeMessage | null {
    const message = parseFsChange(raw);
    if (!message) return null;
    this.received += 1;
    this.lastAt = Date.now();
    this.listeners.forEach((listener) => {
      try {
        listener(message);
      } catch (err) {
        console.warn('[FsWatch] 订阅者处理失败:', err);
      }
    });
    return message;
  }

  private connect(): void {
    const url = this.options.urlFactory ? this.options.urlFactory() : defaultFsWatchUrl();
    if (!url) return;
    const socket = this.options.socketFactory
      ? this.options.socketFactory(url)
      : (new WebSocket(url) as unknown as SocketLike);
    this.socket = socket;
    socket.onopen = () => {
      this.attempt = 0;
      this.clearPing();
      this.pingTimer = setInterval(() => {
        try {
          socket.send('ping');
        } catch {
          /* 心跳发不出去就等 onclose 重连 */
        }
      }, PING_INTERVAL_MS);
    };
    socket.onmessage = (event) => {
      this.handleFrame(event?.data);
    };
    socket.onclose = () => {
      this.clearPing();
      if (this.socket === socket) this.socket = null;
      this.scheduleReconnect();
    };
    socket.onerror = () => {
      /* onclose 会紧跟着来，重连交给它，避免两条路径各连一次 */
    };
  }

  private scheduleReconnect(): void {
    if (!this.running || this.reconnectTimer) return;
    const delay = Math.min(RECONNECT_MIN_MS * Math.pow(2, this.attempt), RECONNECT_MAX_MS);
    this.attempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (this.running) this.connect();
    }, delay);
  }

  private clearPing(): void {
    if (this.pingTimer) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }
}

/** 全应用一份；store 在挂载时 start()，卸载不 stop（切页回来接着用）。 */
export const fsWatch = new FsWatchClient();
