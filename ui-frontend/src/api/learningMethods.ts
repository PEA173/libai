/**
 * 方法卡 API — 「学习来源（原文）→ 方法卡 → 技能」这一段。
 *
 * 后端前缀 /api/learning/methods，信封 {code, message, data}，解包口径与来源库共用
 * `unwrapEnvelope`（负载在 r.data，不是 r.data.data——那是学习来源最初的断链之一）。
 * 只有 distill 真调 LLM，因此它单独走 aiClient（规则 D：AI 端点禁用默认 60s client）。
 */

import client, { aiClient } from './client';
import { unwrapEnvelope } from './learning';

export type CardStatus = 'pending' | 'confirmed' | 'rejected';

export interface MethodCard {
  id: number;
  source_id: number;
  source_title: string;
  title: string;
  origin_theme: string;
  novel_translation: string;
  apply_scope: string;
  check_prompt: string;
  training_question: string;
  creation_action: string;
  evidence_quote: string;
  evidence_verified: number;
  chunk_index: number;
  chunk_chars: number;
  status: CardStatus;
  fingerprint: string;
  skill_name: string;
  reject_reason: string;
  /** 真的随对话发进模型过几次（不是"打开过面板"） */
  usage_count: number;
  last_used_at: string;
  created_at: string;
  updated_at: string;
  resolved_at: string;
}

/** 预演（0 token）：点开始之前先看这一眼 */
export interface DistillEstimate {
  source_id: number;
  source_title: string;
  total_chars: number;
  chunks_total: number;
  chunks_planned: number;
  chunks_already_done: number;
  chunks_to_call: number;
  fed_chars: number;
  chunks_dropped: number;
  dropped_chars: number;
  max_chunks: number;
  cards_per_chunk_cap: number;
  prompt_version: string;
  /** 作者驳回过几条（0 表示没有反馈在生效） */
  author_rejections: number;
  /** 因为驳回，本轮会把已烧过的块重新学一遍 */
  reburn_due_to_feedback: boolean;
}

export interface DistillStats {
  chunks_planned: number;
  chunks_used: number;
  chunks_skipped_cost: number;
  chunks_dropped: number;
  chunks_failed: number;
  /** 模型回了合法 JSON 但一张可用卡都没有——不算成功 */
  chunks_empty: number;
  cards_new: number;
  cards_unverified: number;
  cards_deduped: number;
  fed_chars: number;
}

export interface DistillResult {
  source_id: number;
  source_title: string;
  stats: DistillStats;
  failed_chunks: number[];
  /** 坏掉那几块的原因原文（429 / 超时 / 解析失败），供应商稳定性就靠它取数 */
  failed_reasons: string[];
  /** 空手而归那几块的返回形状（顶层键），排查时不必再猜 */
  empty_shapes: string[];
  card_ids: number[];
  cards: Array<Pick<MethodCard,
    'title' | 'origin_theme' | 'novel_translation' | 'apply_scope'
    | 'check_prompt' | 'training_question' | 'creation_action' | 'evidence_quote'
    | 'evidence_verified'>>;
  dropped_chars: number;
  chunks_total: number;
  next_can_run: boolean;
  persisted: boolean;
}

export interface CardSummary {
  pending: number;
  confirmed: number;
  rejected: number;
  evidence_unverified: number;
  promoted_to_skill: number;
  /** 作者认了、却一次都没被带进模型的卡 */
  never_used: number;
  /** 累计真的发出去过多少次 */
  total_uses: number;
  author_rejections: number;
  total: number;
}

const asArray = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);

export const methodCardsApi = {
  async estimate(sourceId: number, maxChunks = 4): Promise<DistillEstimate> {
    const r = await client.get('/learning/methods/estimate', {
      params: { source_id: sourceId, max_chunks: maxChunks },
    });
    return unwrapEnvelope<DistillEstimate>(r);
  },

  /** 真烧 token：一次最多 max_chunks 块，剩下的下一轮接着烧（成本幂等，不重复付费） */
  async distill(sourceId: number, opts: { focus?: string; maxChunks?: number } = {}) {
    const r = await aiClient.post('/learning/methods/distill', {
      source_id: sourceId,
      focus: opts.focus ?? '',
      max_chunks: opts.maxChunks ?? 4,
      persist: true,
    });
    return unwrapEnvelope<DistillResult>(r);
  },

  async list(params: { sourceId?: number; status?: CardStatus | ''; limit?: number } = {}) {
    const r = await client.get('/learning/methods/list', {
      params: {
        source_id: params.sourceId,
        status: params.status || undefined,
        limit: params.limit ?? 100,
      },
    });
    const d = unwrapEnvelope<{ items?: unknown; total?: number }>(r);
    const items = asArray<MethodCard>(d.items);
    return { items, total: Number(d.total) || items.length };
  },

  async summary(sourceId?: number): Promise<CardSummary> {
    const r = await client.get('/learning/methods/summary', { params: { source_id: sourceId } });
    return unwrapEnvelope<CardSummary>(r);
  },

  async resolve(cardId: number, decision: 'confirmed' | 'rejected', reason = '') {
    const r = await client.post('/learning/methods/resolve', {
      card_id: cardId, decision, reason,
    });
    return unwrapEnvelope<MethodCard>(r);
  },

  /** 只有作者确认过的卡才登记得成技能（后端也会挡，这里不替它兜） */
  async promote(cardId: number) {
    const r = await client.post('/learning/methods/promote', { card_id: cardId });
    return unwrapEnvelope<{ card_id: number; skill_name: string; path: string; description: string }>(r);
  },

  /**
   * 助手用的现成注入块（后端拼好，前端只贴）。
   * /api/ai/chat 是透传接口，方法卡只能由前端带进去，所以口径必须留在服务端，
   * 否则前后端会各自长出一份"已确认卡怎么用"。
   */
  async promptBlock() {
    const r = await client.get('/learning/methods/prompt-block');
    return unwrapEnvelope<{ block: string; card_ids: number[]; cards_used: number; cards_dropped: number }>(r);
  },

  /**
   * 「这批卡随这条对话真的发出去了」——发送点上报，不在取块点上报。
   * 取到块但没发就计数，会把"打开过"数成"用上过"。
   */
  async markUsed(cardIds: number[]) {
    const r = await client.post('/learning/methods/used', { card_ids: cardIds });
    return unwrapEnvelope<{ requested: number; marked: number }>(r);
  },
};

export default methodCardsApi;
