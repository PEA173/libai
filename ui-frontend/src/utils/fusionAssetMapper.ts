/**
 * 融合资产映射工具（Asset Mapper）
 *
 * 把「灵感暂存箱」里的 InspirationObject 拆解为可加工的 FusionAsset 资产片段。
 * 只做「可引用快照 + 来源引用」，不复制原始数据全文。
 *
 * 映射规则（V22.24，与后端资产类型对齐）：
 * - benchmark_analysis 15 字段 → 市场/商业资产（market_position / selling_point / protagonist_model ...）
 * - MicroNarrativeGenes → 创作技巧资产（writing_mechanism，拆书四维微观基因）
 * - 普通用户灵感 → user_idea
 */
import {
  type FusionAssetPayload,
  type FusionAssetType,
  type FusionSourceType,
} from '@/api/fusion';
import type {
  BenchmarkAnalysis,
  InspirationObject,
} from '@/api/inspirationBox';
import type { MicroNarrativeGenes } from '@/api/inspiration';

/** 资产类型 → 中文展示文案（仅前端展示映射，不写死进数据库） */
export const FUSION_ASSET_TYPE_LABELS: Record<FusionAssetType, string> = {
  overall_work: '整体作品',
  market_position: '商业定位',
  selling_point: '核心卖点',
  target_reader: '目标读者',
  opening_hook: '开篇钩子',
  protagonist_model: '主角模型',
  antagonist_model: '反派模型',
  world_rule: '世界观规则',
  power_system: '力量体系',
  pleasure_mechanism: '爽点机制',
  plot_structure: '剧情结构',
  rhythm: '节奏模型',
  paywall_node: '付费节点',
  long_term_driver: '长期追读驱动力',
  writing_mechanism: '创作技巧资产',
  user_idea: '用户灵感',
  other: '其他',
};

/** 全部资产类型（Asset Picker 勾选列表用） */
export const FUSION_ASSET_TYPES: FusionAssetType[] = [
  'overall_work',
  'market_position',
  'selling_point',
  'target_reader',
  'opening_hook',
  'protagonist_model',
  'antagonist_model',
  'world_rule',
  'power_system',
  'pleasure_mechanism',
  'plot_structure',
  'rhythm',
  'paywall_node',
  'long_term_driver',
  'writing_mechanism',
  'user_idea',
  'other',
];

/** 资产来源类型 → 中文展示文案 */
export const FUSION_SOURCE_TYPE_LABELS: Record<FusionSourceType, string> = {
  book: '拆书/对标作品',
  inspiration: '我的灵感',
  analysis: '对标分析',
  reading: '阅读收藏',
  ranking: 'AI扫榜对标',
  ai_reader: 'AI-Reader',
  manual: '手动录入',
  fusion_result: '融合产物',
};

/**
 * 从 InspirationObject 生成可选资产清单（Asset Picker 数据源）。
 *
 * 返回 [{ asset, key, asset_type_label, source_label }]：
 * - 对标作品（benchmark_analysis 已分析）：15 字段 → 多个商业资产
 * - 拆书基因（microGenes）：四维 + 标签 → 创作技巧资产
 * - 普通灵感：整条 → user_idea
 */
export interface AssetCandidate {
  key: string;
  asset: FusionAssetPayload;
  asset_type_label: string;
  source_label: string;
}

/** 15 字段对标分析 → 资产类型映射 */
const BENCHMARK_FIELD_TO_ASSET_TYPE: Array<{
  field: keyof BenchmarkAnalysis;
  assetType: FusionAssetType;
  title: string;
  /** 字段值可能是数组（多个卖点/机制），join 展示 */
  isList?: boolean;
}> = [
  { field: 'business_positioning', assetType: 'market_position', title: '商业定位' },
  { field: 'core_selling_points', assetType: 'selling_point', title: '核心卖点', isList: true },
  { field: 'target_reader', assetType: 'target_reader', title: '目标读者' },
  { field: 'opening_hook', assetType: 'opening_hook', title: '开篇钩子' },
  { field: 'protagonist_model', assetType: 'protagonist_model', title: '主角模型' },
  { field: 'worldview_mechanics', assetType: 'world_rule', title: '世界观机制' },
  { field: 'satisfaction_mechanics', assetType: 'pleasure_mechanism', title: '爽点机制', isList: true },
  { field: 'plot_structure', assetType: 'plot_structure', title: '剧情结构' },
  { field: 'rhythm_model', assetType: 'rhythm', title: '节奏模型' },
  { field: 'payment_nodes', assetType: 'paywall_node', title: '付费节点', isList: true },
  { field: 'long_term_drivers', assetType: 'long_term_driver', title: '长期追读驱动力', isList: true },
  { field: 'borrowable_mechanisms', assetType: 'writing_mechanism', title: '可借鉴创作机制', isList: true },
  { field: 'high_risk_zones', assetType: 'other', title: '高风险区提示', isList: true },
  { field: 'trope_tags', assetType: 'market_position', title: '题材标签', isList: true },
  { field: 'ranking_performance', assetType: 'overall_work', title: '市场表现' },
];

function listToText(v: unknown): string {
  if (Array.isArray(v)) return v.filter(Boolean).join('；');
  if (typeof v === 'string') return v;
  return '';
}

/**
 * 对标分析 → 资产候选（benchmark_analysis 已分析的 15 字段）
 * 每条字段产出独立资产，作者在 Asset Picker 中勾选要融合的字段。
 */
export function benchmarkAssetsFrom(obj: InspirationObject): AssetCandidate[] {
  const bench = obj.benchmark_analysis;
  if (!bench) return [];
  const workName = obj.source_work || obj.title.replace(/^对标[：《]?/, '').replace(/[》]?$/, '');
  const sourceType: FusionSourceType =
    obj.source_type === 'ranking' ? 'ranking'
    : obj.source_type === 'book_analysis' ? 'book'
    : obj.source_type === 'ai_reader' ? 'ai_reader'
    : obj.source_type === 'reading' ? 'reading'
    : 'analysis';
  const base = {
    source_inspiration_id: obj.id,
    source_type: sourceType,
    source_work_title: workName,
  };
  const candidates: AssetCandidate[] = [];
  for (const m of BENCHMARK_FIELD_TO_ASSET_TYPE) {
    const value = bench[m.field];
    const text = m.isList ? listToText(value) : listToText(value);
    if (!text || !text.trim()) continue;
    candidates.push({
      key: `${obj.id}:bench:${String(m.field)}`,
      asset: {
        ...base,
        asset_type: m.assetType,
        benchmark_field: String(m.field),
        title: m.title,
        content: text.trim(),
      },
      asset_type_label: FUSION_ASSET_TYPE_LABELS[m.assetType],
      source_label: FUSION_ASSET_TYPE_LABELS[m.assetType],
    });
  }
  return candidates;
}

/**
 * 拆书四维微观基因 → 创作技巧资产（writing_mechanism）。
 * 每个维度一条资产（人设/对话/情绪/动作），标签合并进内容描述。
 */
export function microGenesAssetsFrom(
  obj: InspirationObject,
  genes: MicroNarrativeGenes
): AssetCandidate[] {
  const workName = obj.source_work || obj.title.replace(/^对标[：《]?/, '').replace(/[》]?$/, '');
  const base = {
    source_inspiration_id: obj.id,
    source_type: 'book' as FusionSourceType,
    source_work_title: workName,
    asset_type: 'writing_mechanism' as FusionAssetType,
  };
  const candidates: AssetCandidate[] = [];

  const dims: Array<{ key: string; title: string; lines: string[] }> = [];
  const persona = genes.persona;
  if (persona && (persona.drive_and_fear || persona.mask_and_contradiction)) {
    dims.push({
      key: 'persona',
      title: '人设微观基因',
      lines: [
        persona.drive_and_fear && `核心欲望与恐惧：${persona.drive_and_fear}`,
        persona.mask_and_contradiction && `外在面具与内在矛盾：${persona.mask_and_contradiction}`,
        persona.moral_bandwidth && `道德带宽：${persona.moral_bandwidth}`,
        persona.social_gravity && `社交引力：${persona.social_gravity}`,
      ].filter(Boolean) as string[],
    });
  }
  const dialogue = genes.dialogue;
  if (dialogue && (dialogue.power_dynamic || dialogue.tone_token)) {
    dims.push({
      key: 'dialogue',
      title: '对话微观基因',
      lines: [
        dialogue.power_dynamic && `言语权力关系：${dialogue.power_dynamic}`,
        dialogue.subtext_density && `潜台词密度：${dialogue.subtext_density}`,
        dialogue.tone_token && `语言风格令牌：${dialogue.tone_token}`,
      ].filter(Boolean) as string[],
    });
  }
  const emotion = genes.emotion;
  if (emotion && (emotion.deprivation_pace || emotion.empathy_hook)) {
    dims.push({
      key: 'emotion',
      title: '情绪微观基因',
      lines: [
        emotion.deprivation_pace && `剥夺感节奏：${emotion.deprivation_pace}`,
        emotion.climax_trigger && `情绪释放阈值：${emotion.climax_trigger}`,
        emotion.empathy_hook && `共情抓手：${emotion.empathy_hook}`,
        emotion.somatic_marker && `生理感受质：${emotion.somatic_marker}`,
      ].filter(Boolean) as string[],
    });
  }
  const action = genes.action;
  if (action && (action.action_density || action.physics_hardness)) {
    dims.push({
      key: 'action',
      title: '动作微观基因',
      lines: [
        action.action_density && `动静比例：${action.action_density}`,
        action.physics_hardness && `物理机制硬度：${action.physics_hardness}`,
        action.body_language_reflection && `身体语言反射率：${action.body_language_reflection}`,
      ].filter(Boolean) as string[],
    });
  }

  for (const d of dims) {
    candidates.push({
      key: `${obj.id}:genes:${d.key}`,
      asset: {
        ...base,
        title: d.title,
        content: d.lines.join('\n'),
      },
      asset_type_label: FUSION_ASSET_TYPE_LABELS.writing_mechanism,
      source_label: FUSION_ASSET_TYPE_LABELS.writing_mechanism,
    });
  }

  // trope_tags → 题材技巧资产（合并前 8 个标签）
  const tags = Array.isArray(genes.trope_tags) ? genes.trope_tags : [];
  if (tags.length > 0) {
    const tagText = tags
      .slice(0, 8)
      .map((t) => `${t.label}（${t.description || t.dimension}）`)
      .join('；');
    candidates.push({
      key: `${obj.id}:genes:trope`,
      asset: {
        ...base,
        title: '题材技巧标签',
        content: tagText,
      },
      asset_type_label: FUSION_ASSET_TYPE_LABELS.writing_mechanism,
      source_label: FUSION_ASSET_TYPE_LABELS.writing_mechanism,
    });
  }
  return candidates;
}

/**
 * 普通用户灵感 → user_idea 资产。
 * content = 作者备注 + AI 理解摘要（可加工的核心冲突/机制等）。
 */
export function userIdeaAssetFrom(obj: InspirationObject): AssetCandidate | null {
  const note = (obj.user_note || '').trim();
  const interp = obj.ai_interpretation;
  const parts: string[] = [];
  if (note) parts.push(note);
  if (interp) {
    if (interp.scene) parts.push(`场景：${interp.scene}`);
    if (Array.isArray(interp.mechanisms) && interp.mechanisms.length > 0) {
      parts.push(`核心机制：${interp.mechanisms.join('、')}`);
    }
    if (interp.development_pattern) parts.push(`发展模式：${interp.development_pattern}`);
    if (interp.possible_value) parts.push(`潜在价值：${interp.possible_value}`);
  }
  const content = parts.join('\n') || obj.title;
  return {
    key: `${obj.id}:idea`,
    asset: {
      source_inspiration_id: obj.id,
      source_type: 'inspiration',
      source_work_title: obj.title.slice(0, 50),
      asset_type: 'user_idea',
      title: `我的灵感：${obj.title.slice(0, 24)}`,
      content,
    },
    asset_type_label: FUSION_ASSET_TYPE_LABELS.user_idea,
    source_label: FUSION_ASSET_TYPE_LABELS.user_idea,
  };
}

/**
 * 统一入口：把一个 InspirationObject 展开为全部可选资产候选。
 * 优先级：对标分析（已分析）> 拆书基因（microGenes）> 用户灵感。
 * 返回空数组 = 该对象暂无可用资产。
 */
export function assetCandidatesFromObject(
  obj: InspirationObject,
  genes?: MicroNarrativeGenes | null
): AssetCandidate[] {
  const bench = benchmarkAssetsFrom(obj);
  if (bench.length > 0) return bench;
  if (genes) {
    const geneAssets = microGenesAssetsFrom(obj, genes);
    if (geneAssets.length > 0) return geneAssets;
  }
  const idea = userIdeaAssetFrom(obj);
  return idea ? [idea] : [];
}
