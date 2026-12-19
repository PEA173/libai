/**
 * useDownloadStore.ts
 * 全局模型下载状态管理（zustand）
 * 解决切页后下载进度丢失的问题：状态和轮询定时器均在 store 中，不随组件卸载销毁
 */
import { create } from 'zustand';
import { message } from 'antd';
import client from '../api/client';

export interface DownloadState {
  status: 'idle' | 'downloading' | 'paused' | 'success' | 'failed' | 'cancelled' | 'interrupted';
  progress: number;
  bytes: number;
  total: number;
  speed: number;
  lastBytes: number;
  lastTime: number;
  download_url: string;
  /** 落点文件路径（后端 dest_path），供下载中心打开文件/文件夹 */
  destPath?: string;
  error?: string;
  startedAt?: number;
}

/** 登记模型任务到下载中心后端表（跨客户端同历史；失败静默不影响下载） */
function recordModelTask(modelName: string, ds: Partial<DownloadState>) {
  void import('@/api/downloader')
    .then(({ recordDownloadTask }) =>
      recordDownloadTask({
        kind: 'model',
        ref_id: modelName,
        title: modelName,
        status: ds.status === 'success' ? 'completed' : (ds.status ?? 'downloading'),
        percent: ds.progress ?? 0,
        current: ds.bytes ?? 0,
        total: ds.total ?? 0,
        message: ds.error ? `下载失败：${ds.error}` : '',
        dest_path: ds.destPath ?? '',
        file_size: ds.status === 'success' ? (ds.total || ds.bytes || 0) : 0,
      }),
    )
    .catch(() => {});
}

interface DownloadStore {
  downloads: Record<string, DownloadState>;
  timers: Record<string, ReturnType<typeof setInterval>>;

  startDownload: (modelName: string, downloadUrl: string) => Promise<void>;
  pauseDownload: (modelName: string) => Promise<void>;
  resumeDownload: (modelName: string, downloadUrl: string) => Promise<void>;
  cancelDownload: (modelName: string) => Promise<void>;
  syncFromBackend: () => Promise<void>;
  /** 清除历史：只清已结束（成功/失败/取消/中断），进行中/暂停保留 */
  clearFinished: () => void;
  /** 移除单条已结束记录 */
  removeDownload: (modelName: string) => void;
  _startPolling: (modelName: string) => void;
  _stopPolling: (modelName: string) => void;
}

export const useDownloadStore = create<DownloadStore>()((set, get) => ({
  downloads: {},
  timers: {},

  startDownload: async (modelName, downloadUrl) => {
    set((s) => ({
      downloads: {
        ...s.downloads,
        [modelName]: { status: 'downloading', progress: 0, bytes: 0, total: 0, speed: 0, lastBytes: 0, lastTime: Date.now(), download_url: downloadUrl, startedAt: Date.now() },
      },
    }));
    try {
      const res: any = await client.post('/health/download-model', { model_name: modelName, download_url: downloadUrl });
      const destPath = res?.data?.dest_path || res?.dest_path || '';
      if (destPath) {
        set((s) => ({ downloads: { ...s.downloads, [modelName]: { ...s.downloads[modelName], destPath } } }));
      }
      recordModelTask(modelName, { status: 'downloading', progress: 0, destPath });
      get()._startPolling(modelName);
    } catch (e: any) {
      const errText = e?.message || '请检查后端连接';
      set((s) => ({
        downloads: { ...s.downloads, [modelName]: { status: 'failed', progress: 0, bytes: 0, total: 0, speed: 0, lastBytes: 0, lastTime: Date.now(), download_url: downloadUrl, error: errText } },
      }));
      recordModelTask(modelName, { status: 'failed', progress: 0, error: errText });
      message.error(`启动下载失败: ${errText}`);
    }
  },

  pauseDownload: async (modelName) => {
    try {
      await client.post('/health/download-pause', null, { params: { model_name: modelName } });
      set((s) => ({
        downloads: { ...s.downloads, [modelName]: { ...s.downloads[modelName], status: 'paused' } },
      }));
      recordModelTask(modelName, { ...get().downloads[modelName], status: 'paused' });
      message.info(`${modelName} 已暂停`);
    } catch (e: any) {
      message.warning(`暂停失败，下载仍在进行：${e?.message || '请稍后再试'}`);
    }
  },

  resumeDownload: async (modelName, downloadUrl) => {
    try {
      await client.post('/health/download-resume', { model_name: modelName, download_url: downloadUrl });
      set((s) => ({
        downloads: { ...s.downloads, [modelName]: { ...s.downloads[modelName], status: 'downloading' } },
      }));
      recordModelTask(modelName, { ...get().downloads[modelName], status: 'downloading' });
      get()._startPolling(modelName);
      message.info(`${modelName} 已恢复下载`);
    } catch (e: any) {
      message.warning(`恢复下载失败：${e?.message || '请稍后再试'}`);
    }
  },

  cancelDownload: async (modelName) => {
    try {
      await client.post('/health/download-cancel', null, { params: { model_name: modelName } });
      get()._stopPolling(modelName);
      set((s) => ({
        downloads: {
          ...s.downloads,
          [modelName]: { ...s.downloads[modelName], status: 'cancelled' as const },
        },
      }));
      recordModelTask(modelName, { ...get().downloads[modelName], status: 'cancelled' });
    } catch (e: any) {
      message.warning(`取消下载失败，任务可能仍在进行：${e?.message || '请稍后再试'}`);
    }
  },

  syncFromBackend: async () => {
    try {
      const res: any = await client.get('/health/download-status');
      const allStatus = res.data;
      if (!allStatus || typeof allStatus !== 'object') return;
      const { downloads, timers } = get();
      const updated = { ...downloads };
      let changed = false;
      for (const [name, data] of Object.entries(allStatus) as any[]) {
        if (!data || typeof data !== 'object') continue;
        const ds = data;
        if (ds.status === 'downloading' || ds.status === 'paused') {
          updated[name] = {
            status: ds.status,
            progress: ds.progress || 0,
            bytes: ds.bytes_downloaded || 0,
            total: ds.total_bytes || 0,
            speed: downloads[name]?.speed || 0,
            lastBytes: ds.bytes_downloaded || 0,
            lastTime: Date.now(),
            download_url: downloads[name]?.download_url || '',
            destPath: ds.dest_path || downloads[name]?.destPath || '',
            startedAt: downloads[name]?.startedAt,
          };
          changed = true;
          if (ds.status === 'downloading' && !timers[name]) {
            get()._startPolling(name);
          }
        } else if ((ds.status === 'success' || ds.status === 'failed') && downloads[name]) {
          // 只更新本地已有终态行：health 内存里的旧终态不能把刚清掉的历史复活；
          // 他端完成的历史走后端任务表在下载中心展示
          updated[name] = {
            ...(downloads[name] ?? {
              bytes: 0, total: 0, speed: 0, lastBytes: 0, lastTime: Date.now(), download_url: '',
            }),
            status: ds.status,
            progress: ds.progress || (ds.status === 'success' ? 100 : 0),
            bytes: ds.bytes_downloaded || downloads[name]?.bytes || 0,
            total: ds.total_bytes || downloads[name]?.total || 0,
            destPath: ds.dest_path || downloads[name]?.destPath || '',
            error: ds.error || downloads[name]?.error || '',
          };
          changed = true;
          get()._stopPolling(name);
        }
      }
      if (changed) set({ downloads: updated });
    } catch { /* ignore */ }
  },

  clearFinished: () => {
    set((s) => {
      const next: Record<string, DownloadState> = {};
      for (const [name, ds] of Object.entries(s.downloads)) {
        if (ds.status === 'downloading' || ds.status === 'paused') next[name] = ds;
      }
      return { downloads: next };
    });
  },

  removeDownload: (modelName: string) => {
    const ds = get().downloads[modelName];
    if (ds && (ds.status === 'downloading' || ds.status === 'paused')) return;
    set((s) => {
      const next = { ...s.downloads };
      delete next[modelName];
      return { downloads: next };
    });
    void import('@/api/downloader')
      .then(({ deleteDownloadTaskRecord }) => deleteDownloadTaskRecord('model', modelName))
      .catch(() => {});
  },

  _startPolling: (modelName: string) => {
    const { timers } = get();
    if (timers[modelName]) return; // 已有轮询
    const timer = setInterval(async () => {
      try {
        const res: any = await client.get('/health/download-status', { params: { model_name: modelName } });
        const data = res.data;
        if (!data) return;
        set((s) => {
          const old = s.downloads[modelName] || {} as DownloadState;
          const now = Date.now();
          const elapsed = (now - (old.lastTime || now)) / 1000;
          const bytesDiff = (data.bytes_downloaded || 0) - (old.lastBytes || 0);
          const speed = elapsed > 0 ? bytesDiff / elapsed : old.speed || 0;
          return {
            downloads: {
              ...s.downloads,
              [modelName]: {
                ...old,
                status: data.status,
                progress: data.progress || 0,
                bytes: data.bytes_downloaded || 0,
                total: data.total_bytes || 0,
                speed,
                lastBytes: data.bytes_downloaded || 0,
                lastTime: now,
                destPath: data.dest_path || old.destPath || '',
                error: data.error || old.error || '',
              },
            },
          };
        });
        if (data.status === 'success' || data.status === 'failed' || data.status === 'paused' || data.status === 'cancelled') {
          get()._stopPolling(modelName);
          recordModelTask(modelName, get().downloads[modelName] ?? { status: data.status });
          if (data.status === 'success') message.success(`${modelName} 下载完成！`);
          else if (data.status === 'failed') message.error(`${modelName} 下载失败: ${data.error || '未知错误'}`);
        }
      } catch { /* 网络波动 */ }
    }, 1000);
    set((s) => ({ timers: { ...s.timers, [modelName]: timer } }));
  },

  _stopPolling: (modelName: string) => {
    const { timers } = get();
    if (timers[modelName]) {
      clearInterval(timers[modelName]);
      const next = { ...timers };
      delete next[modelName];
      set({ timers: next });
    }
  },
}));

/** 语义化别名：专用于本地 GGUF / Ollama 模型下载 */
export const useModelDownloadStore = useDownloadStore;
