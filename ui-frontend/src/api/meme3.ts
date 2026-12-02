/**
 * 梗库系统 V3 API 客户端
 * 后端：/api/meme3/*
 * 链路：市场内容上传 → 证据(SourceBundle/Node) → 形成集群 → 机制假设 → 构确认
 *      → 作品四维匹配 → 读者认知迁移 → 原创应用方案(含反向验证)
 */
import client, { aiClient } from './client';

// ─── 类型定义 ────────────────────────────────────────────────────────────────

export interface SourceNodeView {
  seq: number;
  content: string;
  content_type: string;
  user_anon_id: string;
  parent_seq: number | null;
  visibility: Record<string, any>;
  image_url?: string;
}

export interface CandidateView {
  candidate: {
    id: string;
    name: string;
    status: string;
    mechanism_category: string;
    confidence: number;
    surface_carrier?: string;
    [key: string]: any;
  };
  cluster: Record<string, any>;
  nodes: SourceNodeView[];
  hypotheses: any[];
  validated_hypothesis_id?: string;
  evidence: any[];
  knowledge_state: Record<string, any>;
}

export interface MemeV3 {
  id: string;
  name: string;
  description?: string;
  mechanism_category?: string;
  lifecycle_v3?: string;
  core_mechanism?: string;
  surface_carrier?: string;
  [key: string]: any;
}

export interface WorkContextInput {
  work_id: string;
  work_title?: string;
  positioning?: string;
  worldview?: string;
  core_setting?: string;
  characters?: Array<Record<string, any>>;
  relations?: Array<Record<string, any>>;
  reader_positioning?: string;
  outline?: string;
  storylines?: string[];
  plot_nodes?: Array<Record<string, any>>;
  scenes?: Array<Record<string, any>>;
  current_chapter?: string;
  current_text?: string;
}

export interface ApplyPlan {
  plan_id: string;
  meme_id: string;
  work_id: string;
  original_mechanism: string;
  target_conditions: string[];
  recommended_node: Record<string, any>;
  replacement_slots: string[];
  original_plan: string;
  why_effect_preserved: string;
  adoption_method: string;
  outcome: string;
  validation: {
    verdict: string;
    checks: any[];
    final_note?: string;
  };
}

/** M8 落地追踪：把应用方案落到大纲节点/章节/正文的目标 */
export interface LandTargetInput {
  work_id?: string;
  chapter_id?: string;
  plot_node_id?: string;
  scene_id?: string;
  character_id?: string;
  text_segment?: string;
  adopted_by?: string;
}

export interface UsageTraceView {
  id: string;
  meme_id?: string;
  variant_id?: string;
  work_id?: string;
  plot_node_id?: string | null;
  scene_id?: string | null;
  character_id?: string | null;
  chapter_id?: string | null;
  text_segment?: string;
  adopted_by?: string;
  notes?: string;
  [key: string]: any;
}

// ─── API 方法 ────────────────────────────────────────────────────────────────

export const meme3Api = {
  /** 上传市场内容 → 候选识别（统一入口：文本/多节点/图片引用） */
  analyze: (data: {
    input_type?: string;
    title?: string;
    platform?: string;
    raw_items: Array<{
      content: string;
      content_type?: string;
      user?: string;
      parent_seq?: number | null;
    }>;
    media_refs?: string[];
    source_note?: string;
  }) =>
    aiClient.post('/meme3/analyze', {
      input_type: data.input_type ?? 'text_paste',
      title: data.title ?? '',
      platform: data.platform ?? '',
      raw_items: data.raw_items,
      media_refs: data.media_refs ?? [],
      source_note: data.source_note ?? '',
    }) as Promise<{ count: number; candidates: CandidateView[]; note?: string }>,

  /** 正式梗库（已确认可应用的梗），id 为正式 meme id，用于 work-match/apply */
  listMemes: (params?: { limit?: number; offset?: number }) =>
    client.get('/meme3/memes', { params }) as Promise<{
      items: Array<{ id: string; name: string; mechanism_category?: string; surface_carrier?: string; lifecycle_v3?: string }>;
      total: number;
    }>,

  /** 候选梗列表 */
  listCandidates: (params?: { status?: string; limit?: number; offset?: number }) =>
    client.get('/meme3/candidates', { params }) as Promise<{ items: any[]; total: number }>,

  /** 候选梗详情 */
  getCandidate: (candId: string) =>
    client.get(`/meme3/candidates/${candId}`) as Promise<CandidateView>,

  /** 确认候选 → 正式梗 */
  confirmCandidate: (
    candId: string,
    data?: { name?: string; description?: string },
  ) =>
    client.post(`/meme3/candidates/${candId}/confirm`, {
      name: data?.name ?? '',
      description: data?.description ?? '',
    }) as Promise<{ meme: MemeV3 }>,

  /** 作品四维匹配（适配/机会/融合/创作价值） */
  workMatch: (memeId: string, ctx: WorkContextInput) =>
    client.post(`/meme3/work-match?meme_id=${encodeURIComponent(memeId)}`, ctx) as Promise<any>,

  /** 读者认知迁移分析 */
  readerMigration: (memeId: string, ctx: WorkContextInput) =>
    client.post(`/meme3/reader-migration?meme_id=${encodeURIComponent(memeId)}`, ctx) as Promise<{
      migration_class: string;
      migration_class_cn: string;
      target_equivalent_object?: string;
      reason: string;
    }>,

  /** 应用生成（原创方案 + 反向验证） */
  apply: (data: WorkContextInput & { meme_id: string; adoption_method?: string }) =>
    client.post('/meme3/apply', {
      ...data,
      adoption_method: data.adoption_method ?? 'inspiration_only',
    }) as Promise<ApplyPlan>,

  /** 作品→梗 反向检索：按创作需要找机制 */
  needs: (need: string) =>
    client.post('/meme3/needs', { need }) as Promise<{ need: string; count: number; items: any[] }>,

  /** M8 落地追踪：作者确认采纳方案 → 落地到大纲节点/章节/正文并记录使用痕迹 */
  landPlan: (planId: string, data?: LandTargetInput) =>
    client.post(`/meme3/plans/${encodeURIComponent(planId)}/land`, {
      work_id: data?.work_id ?? '',
      chapter_id: data?.chapter_id ?? '',
      plot_node_id: data?.plot_node_id ?? '',
      scene_id: data?.scene_id ?? '',
      character_id: data?.character_id ?? '',
      text_segment: data?.text_segment ?? '',
      adopted_by: data?.adopted_by ?? '',
    }) as Promise<{ plan_id: string; meme_id: string; work_id: string; trace: UsageTraceView }>,

  /** M8 落地追踪：回读某应用方案的全部落地正文片段（正文可读取） */
  planLandings: (planId: string, workId?: string) =>
    client.get(`/meme3/plans/${encodeURIComponent(planId)}/landings`, {
      params: { work_id: workId ?? '' },
    }) as Promise<{ plan_id: string; meme_id?: string; work_id: string; landings: UsageTraceView[] }>,

  /** 审计旧梗库迁移（LegacyPending） */
  auditLegacy: () => aiClient.post('/meme3/audit-legacy') as Promise<any>,

  /** 遗留待确认梗列表 */
  legacyPending: (limit?: number) =>
    client.get('/meme3/legacy-pending', { params: { limit: limit ?? 100 } }) as Promise<{
      items: any[];
      total: number;
    }>,

  /** 健康检查 */
  health: () => client.get('/meme3/health') as Promise<{ status: string; service: string }>,
};