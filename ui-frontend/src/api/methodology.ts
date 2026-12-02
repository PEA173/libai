/**
 * 创作方法论引擎 API（docs/architecture/创作方法论引擎_落地方案.md）
 *
 * 后端路由前缀 /api/incubate/methodology/*（孵化域，规则 A 消融）；
 * analyze 端点为 LLM 推理（最长 300s），一律走 aiClient（规则 D）。
 * 后端这些端点直接返回 dict（无信封），字段为 snake_case 原样。
 */

import { aiClient } from './client';

// ---------- 类型 ----------

export type MethodKind = 'contradiction' | 'stakeholder' | 'cognition' | 'strata';

export interface ContradictionItem {
  side_a: string;
  side_b: string;
  incompatible_reason: string;
  role: 'primary' | 'secondary' | string;
  relation: string;
}

export interface ContradictionDelta {
  power: boolean;
  relation: boolean;
  cognition: boolean;
  information: boolean;
  conflict_shape: boolean;
}

export interface ContradictionAnalysis {
  conflicts: ContradictionItem[];
  primary_conflict_index: number;
  dominant_side: string;
  dominant_evidence: string;
  transformation_conditions: string[];
  delta: ContradictionDelta;
  verdict: string; // 推进 | 弱推进 | 空转
  minimal_fixes: string[];
}

export interface StakeProfile {
  character: string;
  identity: string;
  resources: string[];
  dependencies: string[];
  core_interest: string;
  fear_losing: string;
  desire: string;
  info_knows: string[];
  info_unknown: string[];
  constraints: { cannot: string; reason: string }[];
  stance: string;
  derivation_chain: string;
  flip_trigger: string;
  conflict_with_protagonist: string;
  anti_patterns: string[];
}

export interface CognitionNode {
  chapter: number | null;
  event: string;
  old_belief: string;
  new_belief: string;
  behavior_change: string;
  level: number;
}

export interface CognitionAnalysis {
  character: string;
  initial_belief: string;
  nodes: CognitionNode[];
  current_belief: string;
  stagnation: { detected: boolean; max_gap_chapters: number; threshold: number };
  pseudo_growth: string[];
}

export interface StrataLayer {
  name: string;
  resources: string[];
  wants: string;
  fears: string;
  constraints: string;
  info: string;
  friction: string;
  behavior: string;
}

export interface StrataAnalysis {
  organization: string;
  layers: StrataLayer[];
  org_meta: {
    operating_logic: string;
    tightest_friction: string;
    failure_condition: string;
    protagonist_ascension_resistance: string[];
  };
  event_impact: { layer: string; changes: string[] }[];
}

export interface ContradictionChainRecord {
  id: number;
  side_a: string;
  side_b: string;
  incompatible_reason: string;
  dominant_side: string;
  dominant_evidence: string;
  transform_conditions: string[];
  chapter_from: number | null;
  chapter_to: number | null;
  superseded_by: number | null;
  created_at: string;
}

export interface ContradictionGraphLink {
  source: string;
  target: string;
  relation_type: string;
  contradiction_role: string;
  incompatible_reason: string;
  dominant_side: string;
  dominant_evidence: string;
  power_balance: number;
  verdict: string;
  transform_conditions: string[];
  record_id: number;
}

// ---------- P6-E 认知事件候选 ----------

export interface CognitionEventCandidate {
  id: number;
  novel_id: string;
  character_name: string;
  chapter: number | null;
  belief_before: string;
  action: string;
  consequence: string;
  belief_change_evidence: string;
  suggested_new_belief: string;
  confidence: string; // low | mid | high
  status: string; // pending | confirmed | rejected
  created_at: string;
}

// ---------- 通用 analyze 入参 ----------

export interface AnalyzeBase {
  context_text: string;
  novel_id?: string;
  project_id?: string;
  persist?: boolean;
  focus?: string;
}

const _err = (e: unknown): string => {
  const anyE = e as { response?: { data?: { detail?: string } }; message?: string };
  return anyE?.response?.data?.detail || anyE?.message || '分析失败';
};

// ---------- API ----------

export const methodologyApi = {
  analyzeContradiction: async (body: AnalyzeBase & {
    scope?: string;
    scope_ref?: string;
    chapter_from?: number | null;
    chapter_to?: number | null;
  }): Promise<{ analysis: ContradictionAnalysis; primary_id: number | null; persisted: boolean }> => {
    try {
      return await aiClient.post('/incubate/methodology/contradiction/analyze', body);
    } catch (e) {
      throw new Error(_err(e));
    }
  },

  analyzeStakeholder: async (body: AnalyzeBase & {
    character_name?: string;
    updated_chapter?: number | null;
  }): Promise<{ profile: StakeProfile; profile_id: number | null; persisted: boolean }> => {
    try {
      return await aiClient.post('/incubate/methodology/stakeholder/analyze', body);
    } catch (e) {
      throw new Error(_err(e));
    }
  },

  analyzeCognition: async (body: AnalyzeBase & {
    character_name?: string;
  }): Promise<{ analysis: CognitionAnalysis; node_ids: number[]; persisted: boolean }> => {
    try {
      return await aiClient.post('/incubate/methodology/cognition/analyze', body);
    } catch (e) {
      throw new Error(_err(e));
    }
  },

  analyzeStrata: async (body: AnalyzeBase & {
    org_name?: string;
  }): Promise<{ analysis: StrataAnalysis; layer_ids: number[]; persisted: boolean }> => {
    try {
      return await aiClient.post('/incubate/methodology/strata/analyze', body);
    } catch (e) {
      throw new Error(_err(e));
    }
  },

  contradictionChain: async (novelId: string): Promise<{
    chain: ContradictionChainRecord[];
    gaps: number[];
    stagnation: { detected: boolean; since_chapter: number | null; gap: number | null };
  }> => {
    try {
      return await aiClient.get('/incubate/methodology/contradiction/chain', {
        params: { novel_id: novelId },
      });
    } catch (e) {
      throw new Error(_err(e));
    }
  },

  contradictionGraph: async (novelId: string): Promise<{
    nodes: { id: string; name: string; type: string; contradiction_count: number }[];
    links: ContradictionGraphLink[];
    count: number;
  }> => {
    try {
      return await aiClient.get(`/incubate/methodology/contradiction/graph/${encodeURIComponent(novelId)}`);
    } catch (e) {
      throw new Error(_err(e));
    }
  },

  /** P6-E：认知事件候选列表（status: pending | confirmed | rejected | all） */
  listCognitionEvents: async (novelId: string, status: 'pending' | 'confirmed' | 'rejected' | 'all' = 'pending'): Promise<{
    items: CognitionEventCandidate[];
    count: number;
  }> => {
    try {
      return await aiClient.get('/incubate/methodology/cognition-events/list', {
        params: { novel_id: novelId, status },
      });
    } catch (e) {
      throw new Error(_err(e));
    }
  },

  /** P6-E：裁决候选——confirmed 写入认知轨迹（0 LLM），rejected 仅标记 */
  resolveCognitionEvent: async (
    candidateId: number,
    decision: 'confirmed' | 'rejected',
    newBelief = '',
  ): Promise<{ ok: boolean; node_id: number | null; status: string }> => {
    try {
      return await aiClient.post('/incubate/methodology/cognition-events/resolve', {
        candidate_id: candidateId,
        decision,
        new_belief: newBelief,
      });
    } catch (e) {
      throw new Error(_err(e));
    }
  },
};
