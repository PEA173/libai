/**
 * 灵感暂存箱 API（冻结工程链 MVP）
 * 4 层数据模型：对象 → 证据（AI 不可写）→ AI 理解（独立 JSON）→ 变换/反馈
 * 端点并入 /api/v1/inspiration/*（规则 A 消融，非独立前缀）
 */
import { clientV1, aiClient } from './client';

/* ========== 类型定义 ========== */

export type InspirationStatus = 'active' | 'dormant' | 'converted' | 'suppressed';
/** 业务场景来源（统一灵感资产层）：manual=手动 / imported_work=来自作品 / reading=阅读页收藏 /
 *  ai_reader=AI-Reader分析 / ranking=AI扫榜+对标 / book_analysis=拆书分析 / fusion_result=融合工作台产物 */
export type InspirationSourceType =
  | 'manual'
  | 'imported_work'
  | 'ai_generated'
  | 'analysis_result'
  | 'mixed'
  | 'reading'
  | 'ai_reader'
  | 'ranking'
  | 'book_analysis'
  | 'fusion_result';

/** 创作资产用途：incubate=已进入孵化 / fusion=进入融合工作台 / outline=已转大纲 / ''=待处理 */
export type InspirationUsage = 'incubate' | 'fusion' | 'outline' | '';

/** 一条原始证据（AI 永不改写，content_hash 防篡改） */
export interface InspirationEvidence {
  id: number;
  inspiration_id: string;
  source_work_id: string;
  chapter_id: string;
  start_offset: number;
  end_offset: number;
  raw_text: string;
  context_before: string;
  context_after: string;
  content_hash: string;
  created_at: string;
}

/** AI 理解层（独立 JSON 字段，AI 挂掉为 null，不影响收藏） */
export interface InspirationInterpretation {
  entities: string[];
  scene: string;
  mechanisms: string[];
  narrative_functions: string[];
  relationship_patterns: string[];
  development_pattern: string;
  possible_value: string;
  confidence: number;
}

/** 对标分析资产（15 字段市场对标分析，''/null=未分析；「开始对标分析」生成） */
export interface BenchmarkAnalysis {
  business_positioning: string;
  trope_tags: string[];
  target_reader: string;
  ranking_performance: string;
  core_selling_points: string[];
  opening_hook: string;
  protagonist_model: string;
  worldview_mechanics: string;
  satisfaction_mechanics: string[];
  plot_structure: string;
  rhythm_model: string;
  payment_nodes: string[];
  long_term_drivers: string[];
  borrowable_mechanisms: string[];
  high_risk_zones: string[];
  _analyzed_at?: string;
}

/** 魔改变体（永不覆盖原灵感） */
export interface InspirationTransformation {
  id: number;
  inspiration_id: string;
  target_work_id: string;
  target_node_id: string | null;
  source_version: string;
  transformed_content: string;
  status: string;
  created_at: string;
  updated_at: string;
}

/** 行为反馈（带上下文） */
export interface InspirationFeedback {
  action: string;
  context: string;
  created_at: string;
}

/** 灵感对象（列表项 / 详情基座） */
export interface InspirationObject {
  id: string;
  owner_id: string;
  title: string;
  source_type: InspirationSourceType;
  user_note: string;
  status: InspirationStatus;
  ai_interpretation: InspirationInterpretation | null;
  feedback_weight: number;
  created_at: string;
  updated_at: string;
  last_retrieved_at: string | null;
  /** 创作资产用途（统一灵感资产层）：''=待处理 */
  usage?: InspirationUsage;
  /** 关联作品/书名（资产溯源，如对标书名） */
  source_work?: string;
  /** 对标分析资产（15 字段市场对标分析；null/undefined=未分析） */
  benchmark_analysis?: BenchmarkAnalysis | null;
  /** 已使用次数（feedback action='use' 统计，参与「已使用」筛选） */
  used_count?: number;
  /** 详情专属 */
  evidence?: InspirationEvidence[];
  transformations?: InspirationTransformation[];
  feedback?: InspirationFeedback[];
}

/** 创建灵感请求（evidence 可单个 dict 或多个） */
export interface CreateInspirationPayload {
  title: string;
  source_type?: InspirationSourceType;
  user_note?: string;
  /** 创作资产用途（incubate/fusion/outline/material，空=待处理） */
  usage?: InspirationUsage;
  /** 关联作品/书名（资产溯源） */
  source_work?: string;
  evidence?: Array<{
    source_work_id?: string;
    chapter_id?: string;
    start_offset?: number;
    end_offset?: number;
    raw_text: string;
    context_before?: string;
    context_after?: string;
  }>;
}

/** 搜索结果项 */
export interface InspirationSearchItem {
  id: string;
  title: string;
  user_note: string;
  reason: string;
  evidence_excerpt: string;
  source_work_id: string;
  chapter_id: string;
}

/** 召回候补项（编辑器右侧静默区） */
export interface InspirationRecommendItem {
  id: string;
  title: string;
  reason: string;
  evidence_excerpt: string;
  source_work_id: string;
  chapter_id: string;
}

export interface InspirationListResponse {
  items: InspirationObject[];
  total: number;
}

export interface InspirationSearchResponse {
  items: InspirationSearchItem[];
  message?: string;
}

export interface InspirationRecommendResponse {
  items: InspirationRecommendItem[];
  message?: string;
}

/* ========== API 函数 ========== */

/** 创建灵感对象（收藏立即成功，AI 理解后台异步） */
export async function createInspiration(payload: CreateInspirationPayload): Promise<{ id: string; status: string; evidence_id: number | null }> {
  const res = await clientV1.post('/inspiration/objects', payload);
  return res.data;
}

/** 灵感列表（默认排除 suppressed） */
export async function listInspirations(params: {
  status?: InspirationStatus;
  source_type?: InspirationSourceType;
  keyword?: string;
  limit?: number;
  offset?: number;
}): Promise<InspirationListResponse> {
  const res = await clientV1.get('/inspiration/objects', { params });
  return res.data;
}

/** 灵感详情（对象 + 证据 + AI 理解 + 魔改 + 反馈） */
export async function getInspirationDetail(objectId: string): Promise<InspirationObject> {
  const res = await clientV1.get(`/inspiration/objects/${objectId}`);
  return res.data;
}

/** 删除单个灵感对象（物理删除，级联清理证据/魔改/反馈/FTS，不可恢复） */
export async function deleteInspiration(objectId: string): Promise<{ id: string; deleted: boolean }> {
  const res = await clientV1.delete(`/inspiration/objects/${objectId}`);
  return res.data;
}

/** 批量删除灵感对象 */
export async function deleteInspirationsBatch(objectIds: string[]): Promise<{ deleted: number; not_found: string[] }> {
  const res = await clientV1.post('/inspiration/objects/batch-delete', { object_ids: objectIds });
  return res.data;
}

/** 对标分析（AI 推理端点：5 分钟超时，走 aiClient——规则 D） */
export async function benchmarkAnalyze(objectId: string): Promise<{ id: string; analysis: BenchmarkAnalysis }> {
  const res = await aiClient.post(`/v1/inspiration/objects/${objectId}/benchmark-analyze`);
  return res.data;
}

/** 追加证据（跨章节收藏同一个东西） */
export async function appendInspirationEvidence(
  objectId: string,
  evidence: {
    source_work_id?: string;
    chapter_id?: string;
    start_offset?: number;
    end_offset?: number;
    raw_text: string;
    context_before?: string;
    context_after?: string;
  },
): Promise<{ id: string; evidence_id: number }> {
  const res = await clientV1.post(`/inspiration/objects/${objectId}/evidence`, evidence);
  return res.data;
}

/** 行为反馈（ignore=当前不用 / not_relevant=不相关 / suppress=不再推荐 / use=已用 / discard=删除） */
export async function sendInspirationFeedback(
  objectId: string,
  action: 'view' | 'retrieve' | 'ignore' | 'not_relevant' | 'suppress' | 'transform' | 'use' | 'discard',
  context?: Record<string, unknown>,
): Promise<{ id: string; action: string }> {
  const res = await clientV1.post(`/inspiration/objects/${objectId}/feedback`, { action, context });
  return res.data;
}

/** 魔改成我的（生成独立变体，不覆盖原灵感）。AI 失败抛 502，由调用方降级提示 */
export async function transformInspiration(
  objectId: string,
  payload: { target_work_id?: string; instruction?: string },
): Promise<{ id: number; status: string }> {
  const res = await clientV1.post(`/inspiration/objects/${objectId}/transform`, payload, {
    timeout: 300000, // 规则 D：AI 推理端点 5 分钟超时
  });
  return res.data;
}

/** 魔改结果加入大纲（T7 溯源） */
export async function convertInspirationToOutline(
  objectId: string,
  payload: { target_work_id: string; transformation_id?: number },
): Promise<{ outline_id: number; inspiration_id: string }> {
  const res = await clientV1.post(`/inspiration/objects/${objectId}/convert`, payload);
  return res.data;
}

/** 手动触发 AI 重新理解（只替换理解层，证据层不动） */
export async function reinterpretInspiration(objectId: string): Promise<{ id: string; ai_interpretation: InspirationInterpretation }> {
  const res = await clientV1.post(`/inspiration/objects/${objectId}/reinterpret`);
  return res.data;
}

/** 主动搜索（硬过滤 → FTS/语义 → Rerank → 少量高价值候补） */
export async function searchInspirations(payload: {
  query: string;
  source_work_id?: string;
  limit?: number;
}): Promise<InspirationSearchResponse> {
  const res = await clientV1.post('/inspiration/search', payload, {
    timeout: 300000, // 规则 D：含 LLM Rerank，5 分钟超时
  });
  return res.data;
}

/** 编辑器右侧静默候补（宁缺毋滥） */
export async function recommendInspirations(payload: {
  work_id?: string;
  chapter_id?: string;
  context?: string;
  limit?: number;
}): Promise<InspirationRecommendResponse> {
  const res = await clientV1.post('/inspiration/recommend', payload, {
    timeout: 300000, // 规则 D：含 LLM Rerank，5 分钟超时
  });
  return res.data;
}
