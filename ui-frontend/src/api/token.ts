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
  /** 后端明示今日有没有记账行：无行 ≠ 用量 0，底栏显示「—」 */
  hasData: boolean;
  requestCount: number;
  totalTokens: number;
}

/**
 * 严格校验用量接口形状：形状不对就抛错让调用方显示「—」，
 * 绝不回空数组冒充「今日用量 0」（2026-12-20 假 0 根因之一：
 * 旧兜底 return {data: []}，面板把成功拉取的空数组当真 0）。
 */
function expectUsageArray(res: any, what: string): any[] {
  if (res && typeof res === 'object' && !Array.isArray(res)
      && 'code' in res && res.code !== 0) {
    throw new Error(`用量接口返回异常（${what} code=${res.code}）`);
  }
  if (Array.isArray(res?.data)) return res.data;
  if (Array.isArray(res)) return res;
  throw new Error(`用量接口返回形状异常（${what}），不是用量数据`);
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
    // res 是后端返回的 { code, message, data, timestamp, date, has_data, ... }
    const data = expectUsageArray(res, '今日用量') as TokenLogResponse[];
    return {
      data,
      timestamp: res?.timestamp || '',
      date: res?.date || '',
      // 旧后端不带 has_data 时按行数推断；新后端以明示字段为准
      hasData: typeof res?.has_data === 'boolean' ? res.has_data : data.length > 0,
      requestCount: Number(res?.request_count ?? data.reduce((a, d) => a + (d.request_count || 0), 0)),
      totalTokens: Number(res?.total_tokens ?? data.reduce((a, d) => a + (d.total_tokens || 0), 0)),
    };
  },

  /**
   * 获取近 N 天每日 Token 用量汇总（用于趋势柱状图）
   * 可选 modelName 筛选特定模型
   */
  getHistoryUsage: async (days = 7, modelName?: string): Promise<TokenHistoryItem[]> => {
    const params: any = { days };
    if (modelName) params.model_name = modelName;
    const res = await client.get<any, any>('/health/token-usage/history', { params });
    return expectUsageArray(res, '近7天用量');
  },

  /**
   * 获取指定日期各模型的 Token 用量明细
   */
  getUsageByDate: async (date: string): Promise<TokenLogResponse[]> => {
    const res = await client.get<any, any>('/health/token-usage/date', { params: { date } });
    return expectUsageArray(res, '单日用量');
  },

  /**
   * 获取近 N 天按日期+模型展开的明细（未选中单日时展示全部模型）
   */
  getHistoryDetails: async (days = 7, modelName?: string): Promise<TokenLogResponse[]> => {
    const params: any = { days };
    if (modelName) params.model_name = modelName;
    const res = await client.get<any, any>('/health/token-usage/history/details', { params });
    return expectUsageArray(res, '用量明细');
  },
};
