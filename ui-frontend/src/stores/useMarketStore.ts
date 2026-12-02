// ui-frontend/src/stores/useMarketStore.ts
/**
 * P2-B: 市场兼容度前端状态管理
 */
import { create } from 'zustand';
import { apiJson, describeFetchFailure } from '@/lib/apiFetch';

export interface MarketCompatData {
  score: number;
  outline_keywords: string[];
  market_keywords: string[];
  missing_tags: string[];
  is_safe: boolean;
}

interface MarketState {
  compatData: MarketCompatData | null;
  isLoading: boolean;
  error: string | null;
  setCompatData: (data: MarketCompatData | null) => void;
  setLoading: (loading: boolean) => void;
  setError: (error: string | null) => void;
  fetchCompatibility: (novelId: number) => Promise<void>;
}

export const useMarketStore = create<MarketState>((set) => ({
  compatData: null,
  isLoading: false,
  error: null,
  setCompatData: (data) => set({ compatData: data }),
  setLoading: (loading) => set({ isLoading: loading }),
  setError: (error) => set({ error }),
  fetchCompatibility: async (novelId: number) => {
    set({ isLoading: true, error: null });
    try {
      // 同源相对路径（原来拼 http://127.0.0.1:8001 绝对地址，跨源 + 绕代理）
      const json = await apiJson<{ success?: boolean; data?: Partial<MarketCompatData> | null; message?: string }>(
        `/api/market/compatibility/${novelId}`,
      );
      if (json.success && json.data) {
        const d = json.data;
        // P2-B: 运行时类型校验，防止脏数据写入 store
        if (
          d &&
          typeof d.score === 'number' &&
          typeof d.is_safe === 'boolean' &&
          Array.isArray(d.missing_tags) &&
          Array.isArray(d.outline_keywords) &&
          Array.isArray(d.market_keywords)
        ) {
          set({ compatData: d as MarketCompatData, isLoading: false });
        } else {
          set({ compatData: null, isLoading: false, error: '返回数据格式异常' });
        }
      } else {
        set({ compatData: null, isLoading: false, error: json.message || '获取失败' });
      }
    } catch (e) {
      // 原来 error: String(e) 会把 `TypeError: Failed to fetch` 原样摊到界面上
      set({ compatData: null, isLoading: false, error: describeFetchFailure(e) });
    }
  },
}));
