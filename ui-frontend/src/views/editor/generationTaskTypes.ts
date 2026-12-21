/**
 * GenerationTask 统一类型系统
 *
 * SINGLE / CARD 模式共享同一 GenerationTask 基类，
 * 通过 generation_mode 字段区分：
 *   - SINGLE：生成 1 个 Candidate（传统续写）
 *   - CARD：生成 N 个 Candidate（抽卡模式）
 *
 * 两者共享：
 *   RevisionSet / DependencySnapshot / ContextManifest
 *   ContinuityValidation / CompatibilityCheck / CommitGate
 */

export type GenerationMode = 'SINGLE' | 'CARD' | 'MULTI_MODEL';

export type CardStatus =
  | 'CREATED'
  | 'GENERATING'
  | 'READY'
  | 'LOCKED'
  | 'SELECTED'
  | 'STALE'
  | 'INVALID'
  | 'ADAPT_REQUIRED'
  | 'ARCHIVED'
  | 'CANCELLED'
  | 'COMMITTED'
  | 'FAILED';

export type RiskLevel = 'LOW_RISK' | 'SEMANTIC' | 'CANON_CRITICAL' | 'WORLD_RULE_CRITICAL';

export type CompatibilityResult = 'DIRECT_REUSE' | 'ADAPT_REQUIRED' | 'INVALID';

export interface CardContinuity {
  status: 'PASS' | 'WARN' | 'FAIL';
  issues: string[];
}

export interface StateTransition {
  entity_type: string;
  entity_name: string;
  from_state: string;
  to_state: string;
  trigger_event: string;
  evidence_span: string;
  story_time: string;
  validity: string;
  confidence: number;
  risk_level: RiskLevel;
}

/** 单张候选卡 */
export interface GenerationCard {
  card_id: string;           // "task_id-LETTER"
  task_id: string;
  card_letter: string;       // "A" / "B" / "C" ...
  direction: string;         // 剧情方向摘要
  content: string;           // 完整正文
  preview: string;           // 前 400 字
  word_count: number;
  continuity: CardContinuity;
  risk_level: RiskLevel;
  model: string;
  provider?: string;
  model_label?: string;
  elapsed_ms?: number;
  temperature: number;
  status: CardStatus;
  error?: string;
  transitions?: StateTransition[];
  user_edited?: boolean;
  selected_at?: string;
  committed_at?: string;
}

/** GenerationTask：SINGLE/CARD 统一基类 */
export interface GenerationTask {
  task_id: string;
  novel_id: string;
  chapter_id: string;
  chapter_number: number;
  chapter_title: string;
  generation_mode: GenerationMode;
  card_count: number;
  base_content_hash: string;
  base_character_snapshot: string;
  base_world_snapshot: string;
  base_event_seq: number;
  model: string;
  temperature: number;
  instruction: string;
  target_word_count: number;
  status: 'RUNNING' | 'COMPLETED' | 'SUPERSEDED' | 'CANCELLED';
  cards: GenerationCard[];
  context_manifest?: ContextManifest;
  created_at: string;
  completed_at?: string;
}

/** ContextManifest：每次生成的完整上下文审计 */
export interface ContextManifest {
  manifest_id: string;
  task_id: string;
  revision_set: Record<string, string>;
  dependency_snapshot: Record<string, any>;
  context_items: string[];
  retrieval_policy: Record<string, any>;
  ranking_policy: Record<string, any>;
  conflict_result: any;
  freshness_state: 'FRESH' | 'PENDING' | 'STALE' | 'UNKNOWN';
  created_at: string;
}

/** Commit 结果 */
export interface CommitResult {
  commit_id: string;
  compatibility: CompatibilityResult;
  atomic_commit: boolean;
  body_revision_id: string;
  chapter_id: string;
  word_count: number;
  transitions_confirmed: number;
  transitions: StateTransition[];
  warnings: string[];
  updated_at?: string;
}

/** Workbench 当前工作状态 */
export type WorkbenchViewMode = 'IDLE' | 'SINGLE' | 'CARD' | 'COMPARE' | 'HISTORY';

export interface WorkbenchState {
  currentTask: GenerationTask | null;
  selectedCardId: string | null;
  lockedCardIds: Set<string>;
  viewMode: WorkbenchViewMode;
  isGenerating: boolean;
  lastCommitResult: CommitResult | null;
}
