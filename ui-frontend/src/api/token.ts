/**
 * Token 用量 API 客户端
 */
import client from './client';

export interface TokenLogResponse {
  date_utc: string;
  model_name: string;
  provider_name?: string;
  request_count: number;
  total_tokens: number;
  cached_tokens: number;
  input_cached: number;
  input_uncached: number;
  output_tokens: number;
  /** 最近一次真实调用时间（UTC ISO）；用于「新调用的模型排上方」 */
  last_used_at?: string;
  cache_hit_ratio: string;
}

export interface TokenUsageResponse {
  data: TokenLogResponse[];
  timestamp: string;
  date: string;
}

export interface TokenHistoryItem {
  date: string;
  request_count: number;
  input_cached: number;
  input_uncached: number;
  output_tokens: number;
  total_tokens: number;
}

export const tokenApi = {
  /**
   * 获取今日 Token 用量（北京时间 UTC+8）
   * 后端返回 { code, message, data: [...], timestamp, date }
   * axios 拦截器已解包 response.data，所以 res 就是整个 JSON 体
   */
  getTodayUsage: async (): Promise<TokenUsageResponse> => {
    const res = await client.get<any, any>('/health/token-usage');
    // res 是后端返回的 { code, message, data, timestamp, date }
    // res.data 是模型用量数组
    if (Array.isArray(res?.data)) {
      return {
        data: res.data,
        timestamp: res.timestamp || '',
        date: res.date || '',
      };
    }
    // 兜底：如果 res 本身是数组或 TokenUsageResponse
    if (Array.isArray(res)) {
      return { data: res, timestamp: '', date: '' };
    }
    return { data: [], timestamp: '', date: '' };
  },

  /**
   * 获取近 N 天每日 Token 用量汇总（用于趋势柱状图）
   * 可选 modelName 筛选特定模型
   */
  getHistoryUsage: async (days = 7, modelName?: string): Promise<TokenHistoryItem[]> => {
    const params: any = { days };
    if (modelName) params.model_name = modelName;
    const res = await client.get<any, any>('/health/token-usage/history', { params });
    if (Array.isArray(res?.data)) {
      return res.data;
    }
    if (Array.isArray(res)) {
      return res;
    }
    return [];
  },

  /**
   * 获取指定日期各模型的 Token 用量明细
   */
  getUsageByDate: async (date: string): Promise<TokenLogResponse[]> => {
    const res = await client.get<any, any>('/health/token-usage/date', { params: { date } });
    if (Array.isArray(res?.data)) {
      return res.data;
    }
    if (Array.isArray(res)) {
      return res;
    }
    return [];
  },

  /**
   * 获取近 N 天按日期+模型展开的明细（未选中单日时展示全部模型）
   */
  getHistoryDetails: async (days = 7, modelName?: string): Promise<TokenLogResponse[]> => {
    const params: any = { days };
    if (modelName) params.model_name = modelName;
    const res = await client.get<any, any>('/health/token-usage/history/details', { params });
    if (Array.isArray(res?.data)) {
      return res.data;
    }
    if (Array.isArray(res)) {
      return res;
    }
    return [];
  },
};
