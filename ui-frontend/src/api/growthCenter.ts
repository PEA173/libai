import client from './client';

/** Aris P5 · 成长中心数据面（后端 /api/ai/growth-center/*）。
 * 字段保持后端 snake_case 原样（client 不做 camel 转换）。
 * 注意：router 尚未注册进 main.py（集成由协调者做），未注册时接口 404，
 * 页面需如实显示加载失败，不假装有数据。 */

export interface ConsolidationCounts {
  scanned: number;
  merged: number;
  conflicts: number;
  conflicts_new: number;
  expired: number;
  topics_created: number;
  topics_refreshed: number;
  skipped_sensitive: number;
}

export interface ConsolidationReport {
  id: string;
  run_at: number;
  trigger: string;
  counts: ConsolidationCounts;
  details: {
    merged: Array<Record<string, unknown>>;
    conflicts: Array<{
      scope_key: string;
      topic_key: string;
      newer_id: string;
      older_id: string;
      reason: string;
      is_new: boolean;
    }>;
    expired: Array<Record<string, unknown>>;
    topics: Array<{
      topic_id: string;
      scope_key: string;
      topic_key: string;
      source_ids: string[];
      created: boolean;
    }>;
  };
}

export interface MemoryGap {
  id: string;
  type: string;
  scope_key: string;
  subject: string;
  detail: string;
  value: number;
  sensitive: boolean;
}

export interface GapQuestion {
  gap_id: string;
  type: string;
  scope_key: string;
  value: number;
  question: string;
}

export interface Hypothesis {
  id: string;
  gap_type: string;
  scope_key: string;
  topic_key: string;
  statement: string;
  basis: string[];
  confidence: number;
  status: 'pending' | 'accepted' | 'rejected';
  is_fact: boolean;
  recallable_as_fact: boolean;
}

export interface GrowthMetric {
  value: number | null;
  numerator: number;
  denominator: number;
  note: string;
}

export interface GrowthMetrics {
  recall_correction_rate: GrowthMetric;
  candidate_acceptance_rate: GrowthMetric;
  hypothesis_acceptance_rate: GrowthMetric;
  conflict_ratio: GrowthMetric;
  expired_ratio: GrowthMetric;
  persona_rollback_rate: GrowthMetric;
  registry_total: number;
}

export interface ReplayCase {
  id: string;
  category: string;
  title: string;
  setup: string;
  prompt: string;
  assertions: Array<{ type: string; value: string; description: string }>;
}

export interface ReplayReport {
  total: number;
  passed: number;
  failed: number;
  results: Array<{
    case_id: string;
    category: string;
    title: string;
    passed: boolean;
    failures: string[];
  }>;
}

export const growthCenterApi = {
  runConsolidation: () =>
    client.post('/ai/growth-center/consolidation/run', { trigger: 'manual' }) as Promise<{
      report: ConsolidationReport;
    }>,
  consolidationReports: () =>
    client.get('/ai/growth-center/consolidation/reports') as Promise<{
      reports: ConsolidationReport[];
    }>,
  gaps: () =>
    client.get('/ai/growth-center/gaps') as Promise<{
      gaps: MemoryGap[];
      counts: Record<string, number>;
      skipped: string[];
      questions: GapQuestion[];
    }>,
  generateHypotheses: () =>
    client.post('/ai/growth-center/hypotheses/generate') as Promise<{
      hypotheses: Hypothesis[];
    }>,
  hypotheses: (status = '') =>
    client.get('/ai/growth-center/hypotheses', { params: { status } }) as Promise<{
      hypotheses: Hypothesis[];
    }>,
  acceptHypothesis: (id: string, statement = '') =>
    client.post(`/ai/growth-center/hypotheses/${id}/accept`, { statement }) as Promise<{
      hypothesis: Hypothesis | null;
    }>,
  rejectHypothesis: (id: string) =>
    client.post(`/ai/growth-center/hypotheses/${id}/reject`) as Promise<{
      hypothesis: Hypothesis | null;
    }>,
  metrics: () =>
    client.get('/ai/growth-center/metrics') as Promise<{ metrics: GrowthMetrics }>,
  replayCases: () =>
    client.get('/ai/growth-center/replay/cases') as Promise<{ cases: ReplayCase[] }>,
  runReplay: (responses: Record<string, string>) =>
    client.post('/ai/growth-center/replay/run', { responses }) as Promise<{
      replay: ReplayReport | null;
      note?: string;
      cases?: ReplayCase[];
    }>,
  generateReport: (periodLabel = '') =>
    client.post('/ai/growth-center/report/generate', {
      period_label: periodLabel,
    }) as Promise<{ report: { id: string; markdown: string } }>,
  reports: () =>
    client.get('/ai/growth-center/reports') as Promise<{
      reports: Array<{ id: string; created_at: number; period_label: string; markdown: string }>;
    }>,
};
