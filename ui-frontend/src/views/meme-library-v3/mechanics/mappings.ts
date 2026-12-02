/**
 * 梗库 V3 — 机制分类与表现映射（规格 I.4）
 *
 * 硬约束（单向）：
 *  - 「用什么组件画」与「是否判定为梗」是两个维度，严格分离。
 *  - MechanismExplainer 只读取后端 MechanismCategory 结果决定视觉组件；
 *    严禁 UI 反向决定机制分类，严禁为了让某组件有内容而强行归类。
 *  - 以下 MechanismCategory 列表为后端 meme3_entity 真枚举（已逐项核对），
 *    已剔除 behavior_contagion / emotional_echo / identity_mistake 等死分支。
 */

/** 后端 MechanismCategory 真枚举 */
export type MechanismCategory =
  | 'public_knowledge_gap'
  | 'role_knowledge_asymmetry'
  | 'reader_preview_asym'
  | 'knowledge_state_contrast'
  | 'expectation_violation'
  | 'reversal'
  | 'context_absurdity'
  | 'self_own_goal'
  | 'power_imbalance'
  | 'parapraxis'
  | 'chunking_error'
  | 'semantic_ambiguity'
  | 'other';

/** 视觉表现组件种类（仅对成立为梗的机制生效） */
export type MechanismVisual =
  | 'knowledge'    // KnowledgeStateGraph
  | 'expectation'  // ExpectationStructure
  | 'event'        // EventStructure
  | 'dialog'       // DialogRelation
  | 'none';        // semantic_ambiguity / other / 未验证 → 不强制画图

/** 机制 → 表现 映射（严格按规格 I.4，逐条对应后端真枚举） */
export const MECHANISM_TO_VISUAL: Record<MechanismCategory, MechanismVisual> = {
  public_knowledge_gap: 'knowledge',
  role_knowledge_asymmetry: 'knowledge',
  reader_preview_asym: 'knowledge',
  knowledge_state_contrast: 'knowledge',
  expectation_violation: 'expectation',
  reversal: 'expectation',
  context_absurdity: 'event',
  self_own_goal: 'event',
  power_imbalance: 'event',
  parapraxis: 'dialog',
  chunking_error: 'dialog',
  // 普通歧义 / 非梗：不渲染梗图、不计入可复用
  semantic_ambiguity: 'none',
  other: 'none',
};

/** 机制中文标签（仅含后端真枚举；清除死分支标签） */
export const MECHANISM_LABELS: Record<MechanismCategory, string> = {
  public_knowledge_gap: '公共知识落差（韦一敏型认知反差）',
  role_knowledge_asymmetry: '角色知识不对称',
  reader_preview_asym: '读者预知不对称',
  knowledge_state_contrast: '认知状态对比',
  expectation_violation: '预期违背',
  reversal: '反转',
  context_absurdity: '情境荒诞',
  self_own_goal: '自食其果',
  power_imbalance: '权力失衡',
  parapraxis: '口误/失言',
  chunking_error: '切分错误',
  semantic_ambiguity: '语义歧义（普通歧义，非梗）',
  other: '其他',
};

/** 是否应被当作可复用梗（semantic_ambiguity / other 除外） */
export function isReusableMeme(category?: string | null): boolean {
  if (!category) return false;
  const cat = category as MechanismCategory;
  const visual = MECHANISM_TO_VISUAL[cat];
  return visual === 'knowledge' || visual === 'expectation' || visual === 'event' || visual === 'dialog';
}

/** 将任意后端字符串归一化为已知机制（未知 → 'other'） */
export function normalizeCategory(category?: string | null): MechanismCategory {
  if (category && category in MECHANISM_TO_VISUAL) return category as MechanismCategory;
  return 'other';
}

/** 获取机制的中文标签（未知机制回退原始串） */
export function mechanismLabel(category?: string | null): string {
  const cat = normalizeCategory(category);
  return MECHANISM_LABELS[cat];
}

/** 语义歧义/非梗判定（规格 H.4 与 I.4：明示"更接近普通歧义"） */
export function isSemanticAmbiguity(category?: string | null): boolean {
  return normalizeCategory(category) === 'semantic_ambiguity';
}