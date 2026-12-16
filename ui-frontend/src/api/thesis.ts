/**
 * thesis - AI 选题探索 + 商业诊断 API（作品孵化中心「分类与标签/书名/简介」联动）
 *
 * - market-heat：市场特征关联库（ranking_books 榜单统计 → 前端随机引擎注入权重）
 * - explain：AI 解释随机组合（AI 推理端点 → aiClient 300s 超时）
 * - diagnose：书名/简介商业诊断 + 书名—简介联动诊断（评级 + 检查项 + 优化候选）
 */
import client, { aiClient, unwrapData } from './client';

export interface MarketHeatData {
  updated_at: string;
  books_count: number;
  sample_count: number;
  /** { male: { 东方仙侠: { book_count, avg_heat } } } */
  heat_by_category: Record<string, Record<string, { book_count: number; avg_heat: number }>>;
  /** 高频标签：{ name, count, heat(0-100) } */
  hot_tags: Array<{ name: string; count: number; heat: number }>;
}

export interface ExplainPayload {
  channel: string;
  category: string;
  genres: string[];
  tags: string[];
  market_affinity: number;
  novelty: number;
  conflict_risk: string;
  related_score: number;
  sample_count: number;
  mode: string;
}

export interface ExplainResult {
  explanation: string;
  market_affinity: number;
  novelty: number;
  conflict_risk: string;
  related_score: number;
  sample_count: number;
  degraded: boolean;
}

/** 获取市场特征关联库（按当前频道/分类精准聚合排行榜 → 选题联动数据） */
export async function fetchMarketHeat(params?: {
  channel?: string;
  category?: string;
}): Promise<MarketHeatData> {
  const query: Record<string, string> = {};
  if (params?.channel) query.channel = params.channel;
  if (params?.category) query.category = params.category;
  const resp = await client.get('/creative/thesis/market-heat', { params: query });
  const data = unwrapData(resp);
  if (!data || typeof data !== 'object') {
    return { updated_at: '', books_count: 0, sample_count: 0, heat_by_category: {}, hot_tags: [] };
  }
  return data as MarketHeatData;
}

/** AI 解释随机组合（aiClient：300s 超时） */
export async function explainThesis(payload: ExplainPayload): Promise<ExplainResult | null> {
  try {
    const resp = await aiClient.post('/creative/thesis/explain', payload);
    const data = unwrapData<ExplainResult>(resp);
    if (!data) return null;
    return data;
  } catch (err) {
    console.error('AI 选题解释失败:', err);
    return null;
  }
}

/** 商业诊断作用域：title 书名 / intro 简介 / linkage 书名—简介联动 */
export type DiagnoseScope = 'title' | 'intro' | 'linkage';

export interface DiagnosePayload {
  scope: DiagnoseScope;
  title: string;
  intro: string;
  channel: string;
  category: string;
  genres: string[];
  tags: string[];
  story_length?: 'long' | 'short';
}

export interface DiagnoseCheck {
  name: string;
  /** pass 通过 / warn 提示 / fail 不通过 */
  status: 'pass' | 'warn' | 'fail';
  detail: string;
}

export interface DiagnoseResult {
  scope: DiagnoseScope;
  /** 不合格 / 合格 / 优秀 */
  rating: string;
  checks: DiagnoseCheck[];
  /** 优化候选（书名 ≤15 字 / 简介 ≤500 字，后端已兜底校验） */
  candidates: string[];
  advice: string;
  /** LLM 不可用时是否降级为规则模板 */
  degraded: boolean;
}

/**
 * 书名/简介商业诊断 + 书名—简介联动诊断（aiClient：300s 超时）。
 *
 * 失败必须抛错让调用方把原因显示出来：静默 return null 会让界面停在「正在诊断…」
 * 然后什么都不剩，用户以为功能没反应（实测该 bug 让诊断结果从未渲染过）。
 */
export async function diagnoseThesis(payload: DiagnosePayload): Promise<DiagnoseResult> {
  const resp = await aiClient.post('/creative/thesis/diagnose', payload);
  const data = unwrapData<DiagnoseResult>(resp);
  if (!data || !data.rating) throw new Error('诊断接口没有返回评级结果');
  return data;
}
