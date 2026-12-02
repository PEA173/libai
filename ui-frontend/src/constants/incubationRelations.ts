/**
 * 七大核心信息关联关系模型（确认版契约，2026-08-19 定义文档 24 节）
 *
 * 七大核心信息不是七个孤立模块，而是有方向、有依赖、有反向校验的
 * 作品创作知识网络。本文件固化该网络的静态数据层：
 * - 权威层级（第二十二节）：故事真相层 → 市场表达层 → 商业包装层，分类与标签为市场语境层；
 * - 联动重检表（第十九节）：修改任一模块后必须重检的模块清单（非自动重写，标记后由 AI 提示、用户决定）；
 * - 关系网络（第三节/第二十三节）：有向边 + 关系类型（生成/约束/派生/反向验证）；
 * - 影响等级（第二十节）：P0 基础事实 / P1 核心逻辑 / P2 核心卖点 / P3 表达层。
 *
 * 边界（冻结清单）：作品核心真相（Core Thesis）提炼、跨模块一致性检查引擎、
 * 自动重写/自动诊断均属 AI 智能能力，不在本文件范围内，等待后续实施授权。
 */
import type { IncubationStageKey } from '@/types/incubation';

/** 关系类型：核心生成关系 / 约束关系 / 派生关系 / 反向验证关系 */
export type RelationType = 'generate' | 'constrain' | 'derive' | 'reverse_verify';

/** 权威层级（第二十二节）：下层必须为上层服务，上层是最高权威 */
export const AUTHORITY_LAYERS = [
  {
    key: 'story_truth',
    name: '故事真相层',
    desc: '世界观 / 金手指 / 核心人设 / 主线大纲 —— 故事的真实来源与最高权威，商业包装必须向它收敛',
    modules: ['world', 'gold_finger', 'characters', 'outline'] as IncubationStageKey[],
  },
  {
    key: 'market_expression',
    name: '市场表达层',
    desc: '核心卖点 —— 派生中间层：由故事真相层提炼而来，不成为第八个模块，但存在于数据关系层',
    modules: [] as IncubationStageKey[],
  },
  {
    key: 'commercial',
    name: '商业包装层',
    desc: '书名 / 作品简介 —— 面向读者的商业承诺，不是故事真相源',
    modules: ['title', 'intro'] as IncubationStageKey[],
  },
  {
    key: 'market_context',
    name: '市场语境层',
    desc: '分类与标签 —— 市场语境与索引层，方向约束而非硬决定，不是最高权威',
    modules: ['category'] as IncubationStageKey[],
  },
];

/** 模块 → 权威层级（渲染用） */
export function moduleLayerName(stage: IncubationStageKey): string {
  const layer = AUTHORITY_LAYERS.find((l) => l.modules.includes(stage));
  return layer?.name ?? '未分层';
}

/** 影响等级（第二十节）：每次修改应判断改动落在哪一层 */
export const IMPACT_LEVELS = [
  { level: 'P0', name: '基础事实改变', desc: '世界的铁则、核心差异变量等事实性内容改变' },
  { level: 'P1', name: '核心逻辑改变', desc: '世界运行逻辑、金手指机制、人物行为逻辑等核心逻辑改变' },
  { level: 'P2', name: '核心卖点改变', desc: '影响读者购买决策的核心卖点改变' },
  { level: 'P3', name: '表达层改变', desc: '书名、简介等商业包装层的表达改变' },
];

export interface LinkageCheckTarget {
  /** 受影响模块（渲染为模块名） */
  affected: IncubationStageKey[];
  /** 非模块化的检查项（一致性 / 故事真实性等反向验证） */
  notes: string[];
}

/**
 * 联动重检表（第十九节）：修改 → 影响分析 → 标记受影响模块 → AI 提示 → 用户决定。
 * 注意：不是每次修改都自动重写其他模块，本表只标记「需要重检」的模块。
 */
export const LINKAGE_CHECK_MAP: Partial<Record<IncubationStageKey, LinkageCheckTarget>> = {
  category: {
    affected: ['world', 'gold_finger', 'characters', 'outline', 'title', 'intro'],
    notes: ['方向约束：分类与标签框定读者预期，不硬决定故事内容'],
  },
  world: {
    affected: ['gold_finger', 'characters', 'outline', 'intro'],
    notes: ['必要时书名（仅当世界规则是最大钩子）'],
  },
  gold_finger: {
    affected: ['world', 'characters', 'outline', 'intro', 'title'],
    notes: ['双向约束：强力金手指可改写世界规则'],
  },
  characters: {
    affected: ['gold_finger', 'outline', 'intro', 'title'],
    notes: ['换主角测试：主角更换后金手指与主线是否仍然成立'],
  },
  outline: {
    affected: ['world', 'gold_finger', 'characters', 'intro', 'title'],
    notes: ['违反世界铁则的剧情必须被阻断或补设定'],
  },
  intro: {
    affected: [],
    notes: ['书名一致性（反向验证：简介承诺必须被书名兑现）', '故事真实性（反向验证故事真相层）'],
  },
  title: {
    // 书名与简介已合并为一个 UI 阶段：联动说明合并展示（数据 key 仍分 title/intro）
    affected: [],
    notes: [
      '核心卖点一致性（反向验证）',
      '书名 ↔ 简介双向一致性（书名承诺简介、简介兑现书名）',
      '故事真实性（反向验证故事真相层）',
    ],
  },
};

export interface ModuleRelationEdge {
  from: IncubationStageKey;
  to: IncubationStageKey;
  type: RelationType;
  /** 双向约束（↔） */
  bidirectional?: boolean;
  /** 弱关联（仅在特定条件下成立） */
  weak?: boolean;
  note: string;
}

/**
 * 关系网络有向边（第三节/第二十三节最终模型）。
 * 核心生成关系与约束关系构成主线，派生关系通往市场表达层，反向验证自下而上。
 */
export const RELATION_GRAPH: ModuleRelationEdge[] = [
  // ── 分类与标签：市场语境与索引层，方向约束其他六项 ──
  { from: 'category', to: 'world', type: 'constrain', note: '分类标签框定题材语境与读者预期' },
  { from: 'category', to: 'gold_finger', type: 'constrain', note: '不同频道的爽点预期不同' },
  { from: 'category', to: 'characters', type: 'constrain', note: '读者对人物类型的预期由分类决定' },
  { from: 'category', to: 'outline', type: 'constrain', note: '主线形态需符合频道阅读节奏' },
  { from: 'category', to: 'title', type: 'constrain', note: '书名需让目标读者一眼识别题材' },
  { from: 'category', to: 'intro', type: 'constrain', note: '简介用词需贴合频道语境' },

  // ── 世界观 ↔ 金手指 / 核心人设 / 主线大纲：双向约束 ──
  { from: 'world', to: 'gold_finger', type: 'constrain', bidirectional: true, note: '金手指必须受世界规则约束；强力金手指可改写世界规则' },
  { from: 'world', to: 'characters', type: 'constrain', bidirectional: true, note: '人设必须适配世界；世界铁则压制角色行为边界' },
  { from: 'world', to: 'outline', type: 'constrain', bidirectional: true, note: '装饰性设定标记防矛盾；违反铁则的剧情被阻断' },
  // 世界观 → 市场表达层
  { from: 'world', to: 'intro', type: 'derive', note: '世界差异变量 → 核心卖点 → 简介提炼' },
  { from: 'world', to: 'title', type: 'derive', weak: true, note: '弱关联：仅当世界规则是最大钩子时影响书名' },

  // ── 金手指 → 核心人设 / 主线大纲 ──
  { from: 'gold_finger', to: 'characters', type: 'constrain', note: '金手指提供可能性，人设决定如何使用（换主角测试）' },
  { from: 'gold_finger', to: 'outline', type: 'generate', note: '关键剧情因金手指才可能发生；删掉金手指故事照常 = 绑定不足' },

  // ── 核心人设 → 主线大纲 / 市场表达层 ──
  { from: 'characters', to: 'outline', type: 'generate', note: '选择 → 事件 → 主线：主线由人物的选择推动' },
  { from: 'characters', to: 'intro', type: 'derive', note: '人物钩子 → 简介' },
  { from: 'characters', to: 'title', type: 'derive', weak: true, note: '弱关联：身份反差是核心卖点时影响书名' },

  // ── 主线大纲 → 书名 / 简介：商业压缩 ──
  { from: 'outline', to: 'title', type: 'derive', note: '强关系：核心冲突 → 卖点 → 书名' },
  { from: 'outline', to: 'intro', type: 'derive', note: '最强关系之一：商业化压缩后的主线承诺' },

  // ── 书名 ↔ 简介：双向商业承诺（反向验证） ──
  { from: 'title', to: 'intro', type: 'constrain', bidirectional: true, note: '双向商业承诺：书名承诺简介、简介兑现书名' },
];

/** 修改某模块后的重检目标（含模块与非模块检查项，供联动提示渲染） */
export function linkageTargets(stage: IncubationStageKey): LinkageCheckTarget | undefined {
  return LINKAGE_CHECK_MAP[stage];
}
