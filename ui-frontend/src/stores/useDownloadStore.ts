/**
 * useDownloadStore.ts
 * 全局模型下载状态管理（zustand）
 * 解决切页后下载进度丢失的问题：状态和轮询定时器均在 store 中，不随组件卸载销毁
 */
import { create } from 'zustand';
import { message } from 'antd';
import client from '../api/client';

export interface DownloadState {
  status: 'idle' | 'downloading' | 'paused' | 'success' | 'failed' | 'cancelled';
  progress: number;
  bytes: number;
  total: number;
  speed: number;
  lastBytes: number;
  lastTime: number;
  download_url: string;
}

interface DownloadStore {
  downloads: Record<string, DownloadState>;
  timers: Record<string, ReturnType<typeof setInterval>>;

  startDownload: (modelName: string, downloadUrl: string) => Promise<void>;
  pauseDownload: (modelName: string) => Promise<void>;
  resumeDownload: (modelName: string, downloadUrl: string) => Promise<void>;
  cancelDownload: (modelName: string) => Promise<void>;
  syncFromBackend: () => Promise<void>;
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
        [modelName]: { status: 'downloading', progress: 0, bytes: 0, total: 0, speed: 0, lastBytes: 0, lastTime: Date.now(), download_url: downloadUrl },
      },
    }));
    try {
      await client.post('/health/download-model', { model_name: modelName, download_url: downloadUrl });
      get()._startPolling(modelName);
    } catch (e: any) {
      set((s) => ({
        downloads: { ...s.downloads, [modelName]: { status: 'failed', progress: 0, bytes: 0, total: 0, speed: 0, lastBytes: 0, lastTime: Date.now(), download_url: downloadUrl } },
      }));
      message.error(`启动下载失败: ${e?.message || '请检查后端连接'}`);
    }
  },

  pauseDownload: async (modelName) => {
    try {
      await client.post('/health/download-pause', null, { params: { model_name: modelName } });
      set((s) => ({
        downloads: { ...s.downloads, [modelName]: { ...s.downloads[modelName], status: 'paused' } },
      }));
      message.info(`${modelName} 已暂停`);
    } catch { /* ignore */ }
  },

  resumeDownload: async (modelName, downloadUrl) => {
    try {
      await client.post('/health/download-resume', { model_name: modelName, download_url: downloadUrl });
      set((s) => ({
        downloads: { ...s.downloads, [modelName]: { ...s.downloads[modelName], status: 'downloading' } },
      }));
      get()._startPolling(modelName);
      message.info(`${modelName} 已恢复下载`);
    } catch { /* ignore */ }
  },

  cancelDownload: async (modelName) => {
    try {
      await client.post('/health/download-cancel', null, { params: { model_name: modelName } });
      get()._stopPolling(modelName);
      set((s) => {
        const next = { ...s.downloads };
        delete next[modelName];
        return { downloads: next };
      });
    } catch { /* ignore */ }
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
          };
          changed = true;
          if (ds.status === 'downloading' && !timers[name]) {
            get()._startPolling(name);
          }
        } else if (ds.status === 'success' || ds.status === 'failed') {
          if (downloads[name]) {
            updated[name] = { ...updated[name], status: ds.status, progress: ds.progress || (ds.status === 'success' ? 100 : 0) };
            changed = true;
            get()._stopPolling(name);
          }
        }
      }
      if (changed) set({ downloads: updated });
    } catch { /* ignore */ }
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
              },
            },
          };
        });
        if (data.status === 'success' || data.status === 'failed' || data.status === 'paused' || data.status === 'cancelled') {
          get()._stopPolling(modelName);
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
