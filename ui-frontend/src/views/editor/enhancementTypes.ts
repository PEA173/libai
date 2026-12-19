/**
 * P0-4 AI 增强策略系统（V2）：前端类型定义
 *
 * 与后端 app/core/enhancement_strategy.py / app/api/enhancement.py 的
 * 请求 / SSE 帧协议对齐（唯一链路：ChapterEditor → useEnhancement →
 * /api/ai/enhance/run → … → 用户 Accept → TipTap）。
 * V2：目标枚举对齐（pacing/foreshadowing/web_novel_readability/custom）、
 * 强度 adaptive（professional 为后端兼容别名）、边界 +2、段落节奏档、
 * 上下文源 15 项按需加载。
 */

/** 增强目标（V2：12 个，含 de_ai 去除AI味，与后端 ENHANCEMENT_GOALS 对齐） */
export type EnhancementGoal =
  | 'polish'
  | 'de_ai'
  | 'description'
  | 'emotion'
  | 'pacing'
  | 'conflict'
  | 'foreshadowing'
  | 'character'
  | 'immersion'
  | 'web_novel_readability'
  | 'dialogue'
  | 'custom';

/** 增强强度（V2：4 档，adaptive 为动态定档；professional 为后端兼容别名） */
export type EnhancementIntensity = 'light' | 'standard' | 'deep' | 'adaptive';

/** 段落节奏策略（V2 §8 P0：Paragraph Intelligence 档位） */
export type ParagraphPolicy = 'smart' | 'conservative' | 'compact' | 'relaxed';

/** 创作边界（V2：9 条） */
export type EnhancementBoundary =
  | 'plot_facts'
  | 'no_new_settings'
  | 'character_core'
  | 'pov'
  | 'timeline'
  | 'preserve_foreshadow'
  | 'keep_goal'
  | 'preserve_author_intent'
  | 'preserve_narrative_voice';

/** 上下文源（V2：15 个，locked_text 恒注入不可关闭） */
export type ContextSource =
  | 'current_chapter'
  | 'prev_chapters'
  | 'characters'
  | 'relationships'
  | 'current_character_state'
  | 'world'
  | 'locations'
  | 'factions'
  | 'items'
  | 'rules'
  | 'storyline'
  | 'outline_goal'
  | 'author_style'
  | 'locked_text'
  | 'chapter_goal';

export interface LockedSpan {
  index: number;
  text: string;
}

/** 编辑器点选的增强策略（后端 EnhancementStrategy.to_dict 镜像，V2 含段落节奏/custom） */
export interface EditorEnhancementStrategy {
  goals: EnhancementGoal[];
  intensity: EnhancementIntensity;
  boundaries: EnhancementBoundary[];
  context_sources: ContextSource[];
  locked_spans: LockedSpan[];
  paragraph_policy: ParagraphPolicy;
  custom_prompt: string;
  goldfinger_secrecy?: GoldfingerSecrecyLevel;
  only_scene_characters?: boolean;
}

/** 增强模式 */
export type EnhanceMode = 'selection' | 'paragraph' | 'chapter';

/** 程序化「为什么这样改」问题项 */
export interface EnhancementIssue {
  code: string;
  severity: 'high' | 'medium' | 'low';
  message: string;
  fix_hint: string;
}

/** 策略解析结果（后端 ResolvedStrategy.to_dict 镜像，V2 含段落节奏/custom 指令） */
export interface ResolvedStrategyInfo {
  goals: string[];
  effective_intensity: string;
  intensity_directive: string;
  boundaries: string[];
  boundary_rules: string[];
  context_sources: string[];
  locked_spans: LockedSpan[];
  notes: string[];
  goal_directives: string[];
  change_limit: number;
  paragraph_policy: ParagraphPolicy;
  paragraph_policy_directive: string;
  custom_directive: string;
}

/**
 * Validator 报告（后端 validate_output 输出）
 * gates 键：locked / prompt_leak / format / completeness / pov / entities / paragraph / change_ratio
 */
export interface ValidatorReport {
  verdict: 'pass' | 'warn' | 'fail';
  gates: Record<string, any>;
  issues: string[];
  paragraph_policy?: ParagraphPolicy;
}

/** SSE 帧协议（见后端 enhancement.py _stream） */
export type EnhanceFrame =
  | { type: 'plan'; issues: EnhancementIssue[]; resolved: ResolvedStrategyInfo }
  | { type: 'content'; content: string }
  | { type: 'revise'; content: string }
  | { type: 'validator'; report: ValidatorReport; round: number }
  | { type: 'error'; content: string }
  | { type: 'done'; original?: string; revised?: string; report?: ValidatorReport; usage?: Record<string, number> };

/** 增强请求载荷 */
export interface EnhanceRunPayload {
  novel_id: string;
  chapter_id: string;
  chapter_number: number;
  mode: EnhanceMode;
  target_text: string;
  strategy: EditorEnhancementStrategy;
}

/** 差异展示段（Segment Diff 采用层的段落级操作） */
export type DiffOpType = 'equal' | 'added' | 'removed';

export interface ParagraphDiffOp {
  type: DiffOpType;
  /** 在修订文本段序中的位置（用于局部采纳索引） */
  revIndex: number;
  /** 原段文本（removed/equal 有值） */
  origText?: string;
  /** 修订段文本（added/equal 有值） */
  revText?: string;
  /** 该段是否包含作者锁定内容（🔒，不可修改，强制不采纳） */
  locked?: boolean;
  /** 段内字符级差异（仅 equal 时用于展示） */
  charOps?: Array<{ added?: boolean; removed?: boolean; value: string }>;
}

/** 差异合成结果 */
export interface DiffResult {
  ops: ParagraphDiffOp[];
  /** 完全一致（无任何差异） */
  unchanged: boolean;
}

export const POLICY_STORAGE_KEY_PREFIX = 'enhancement_policy_v2_';
export const LOCKED_SPANS_UPDATED_EVENT = 'enhancement:locked-spans-updated';

export type GoldfingerSecrecyLevel = '' | 'strict' | 'confidant' | 'gradual';

/** 生成链路（直写/抽卡）可用的策略子集：localStorage 原文 → 后端 strategy 字段。 */
export interface StoredGenerationStrategy {
  goals: string[];
  boundaries: string[];
  locked_spans: LockedSpan[];
  custom_prompt?: string;
  pacing?: number;
  intensity?: string;
  context_sources?: string[];
  paragraph_policy?: string;
  goldfinger_secrecy?: GoldfingerSecrecyLevel;
  only_scene_characters?: boolean;
}

/**
 * 读取本作品的创作策略（作者锁定内容 / 9 条边界 / 去 AI 味 / 治理补充要求）。
 *
 * 兼容历史数据：PolicySettingsPanel 写的是 camelCase（lockedSpans），
 * 生成链路需要 snake_case（locked_spans）——在这里统一归一，避免两边再各写一套。
 */
export function readStoredGenerationStrategy(novelId: string): StoredGenerationStrategy | undefined {
  if (!novelId) return undefined;
  try {
    const raw = localStorage.getItem(POLICY_STORAGE_KEY_PREFIX + novelId);
    if (!raw) return undefined;
    const p = JSON.parse(raw) || {};
    const spansRaw = Array.isArray(p.locked_spans)
      ? p.locked_spans
      : (Array.isArray(p.lockedSpans) ? p.lockedSpans : []);
    const locked: LockedSpan[] = spansRaw
      .filter((s: any) => s && String(s.text || '').trim())
      .map((s: any, i: number) => ({ index: i, text: String(s.text).trim() }));
    const goals: string[] = Array.isArray(p.goals) ? p.goals.filter((g: any) => typeof g === 'string') : [];
    const boundaries: string[] = Array.isArray(p.boundaries)
      ? p.boundaries.filter((b: any) => typeof b === 'string')
      : [];
    const custom = String(p.customPrompt || p.custom_prompt || '').trim();
    const rawGf = String(p.goldfingerSecrecy || p.goldfinger_secrecy || '').trim();
    const goldfingerSecrecy: GoldfingerSecrecyLevel =
      rawGf === 'strict' || rawGf === 'confidant' || rawGf === 'gradual' ? rawGf : '';
    const onlySceneCharacters = Boolean(p.onlySceneCharacters ?? p.only_scene_characters);
    if (!locked.length && !boundaries.length && !goals.length && !custom && !goldfingerSecrecy && !onlySceneCharacters) {
      return undefined;
    }
    return {
      goals,
      boundaries,
      locked_spans: locked,
      custom_prompt: custom || undefined,
      pacing: typeof p.pacing === 'number' ? p.pacing : undefined,
      intensity: typeof p.intensity === 'string' ? p.intensity : undefined,
      context_sources: Array.isArray(p.contextSources) ? p.contextSources : p.context_sources,
      paragraph_policy: p.paragraphPolicy || p.paragraph_policy,
      goldfinger_secrecy: goldfingerSecrecy || undefined,
      only_scene_characters: onlySceneCharacters || undefined,
    };
  } catch {
    return undefined;
  }
}

/**
 * 将指定文本添加到作者锁定内容中（不可修改 · 逐字保留）
 * 供划词智能浮层与右键菜单直接调用
 */
export function addLockedSpanToPolicy(novelId: string, text: string): { ok: boolean; message: string } {
  if (!novelId || !text || !text.trim()) {
    return { ok: false, message: '无效的作品或文本内容' };
  }
  const trimmed = text.trim();
  try {
    const key = POLICY_STORAGE_KEY_PREFIX + novelId;
    const raw = localStorage.getItem(key);
    const data = raw ? JSON.parse(raw) : {};
    const list: LockedSpan[] = Array.isArray(data.lockedSpans) ? data.lockedSpans : [];
    if (list.some((s) => s.text === trimmed)) {
      return { ok: false, message: '该段文本已在作者锁定列表中' };
    }
    list.push({ index: list.length, text: trimmed });
    data.lockedSpans = list;
    localStorage.setItem(key, JSON.stringify(data));
    window.dispatchEvent(
      new CustomEvent(LOCKED_SPANS_UPDATED_EVENT, { detail: { novelId, lockedSpans: list } }),
    );
    return { ok: true, message: '已加入作者锁定内容（AI增强将逐字保留、禁止篡改）' };
  } catch (e: any) {
    return { ok: false, message: e?.message || '锁定内容保存失败' };
  }
}
