/**
 * 卡池 / 生成记录 / 质量记录 / 反馈记录 类型定义（孵化中心 Phase 3/4/7/9）
 *
 * 分层说明（动态卡池基础架构，V22.19 落地）：
 *   素材池(material) → 候选池(candidate) → 可用池(available) → 用户池(user)
 * 来源：AI 生成 / 扫榜分析 / 拆书分析 / 排行榜分析 / 用户收藏 / 内置种子。
 *
 * 边界（设计方案 v0.1，规则 168）：六层池、S/A/B/C/D 评级、权重公式、淘汰机制、
 * 抽卡概率、每日新增限制、排行榜影响公式 = 未冻结，仅保留 weight 字段与
 * adjustWeight 接口供后续替换升级，不硬编码任何评级/淘汰算法。
 */

/** 九类卡（AI 抽卡引擎基础版本） */
export type CardCategory =
  | 'category' // 分类卡（频道/分类语境）
  | 'genre' // 流派卡
  | 'tag' // 标签卡
  | 'world_variable' // 世界变量卡
  | 'gold_finger' // 金手指卡
  | 'character' // 人物卡
  | 'conflict' // 冲突卡
  | 'plot' // 剧情卡
  | 'satisfaction'; // 爽点卡

/** 动态卡池四层 */
export type CardPoolLayer = 'material' | 'candidate' | 'available' | 'user';

/** 卡片来源 */
export type CardSource =
  | 'seed' // 内置种子
  | 'ai_generated' // AI 生成
  | 'scan_ranking' // 扫榜分析
  | 'deconstruct' // 拆书分析
  | 'ranking' // 排行榜分析
  | 'user_favorite'; // 用户收藏

export interface CardStats {
  /** 被抽中使用次数 */
  used: number;
  /** 被用户采用次数 */
  adopted: number;
  /** 成功反馈次数（采用后标记为「好用」） */
  success: number;
}

/** 卡池卡片（idb CARD_POOL store，keyPath id） */
export interface PoolCard {
  id: string;
  category: CardCategory;
  title: string;
  /** 卡片内容/设计描述 */
  content: string;
  source: CardSource;
  layer: CardPoolLayer;
  /** 基础权重（默认 1.0）。权重算法未冻结：仅保留可调整的数值接口，不硬编码公式 */
  weight: number;
  stats: CardStats;
  created_at: string;
  updated_at: string;
}

/** 生成记录（idb GENERATION_RECORDS，keyPath id）：抽卡/融合/孵化/AI 助手/质量检查全量留痕 */
export interface GenerationRecord {
  id: string;
  kind: 'draw' | 'fuse' | 'auto_incubate' | 'assistant' | 'quality_check' | 'pool_source';
  project_id?: string;
  /** 输入摘要（上下文/参数） */
  input: string;
  /** 输出摘要（结果） */
  output: string;
  model?: string;
  created_at: string;
}

/** 单项检查结果 */
export interface QualityCheckItem {
  name: string;
  passed: boolean;
  detail: string;
}

/** 质量检查记录（idb QUALITY_RECORDS，keyPath id） */
export interface QualityCheckRecord {
  id: string;
  project_id: string;
  kind: 'mechanical' | 'ai';
  checks: QualityCheckItem[];
  passed: boolean;
  /** AI 检查总评（仅 kind='ai' 写入，用于切阶段/刷新后复原结论） */
  summary?: string;
  created_at: string;
}

/** 反馈学习记录（idb FEEDBACK_RECORDS，keyPath id） */
export interface FeedbackRecord {
  id: string;
  project_id: string;
  kind: 'card_adopt' | 'card_reject' | 'candidate_adopt' | 'candidate_reject';
  target_id: string;
  created_at: string;
}
