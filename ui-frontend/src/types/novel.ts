/**
 * 小说相关类型定义
 * 梨最好食小说创作软件 - 小说核心数据模型
 */

/** 小说状态 */
export type NovelStatus = 'draft' | 'in_progress' | 'completed' | 'paused' | 'archived';

/** 小说体裁 */
export type NovelGenre =
  | 'fantasy'
  | 'romance'
  | 'mystery'
  | 'scifi'
  | 'thriller'
  | 'historical'
  | 'wuxia'
  | 'xianxia'
  | 'urban'
  | 'horror'
  | 'comedy'
  | 'drama'
  | 'other';

/** 小说基本信息 */
export interface Novel {
  /** 小说 ID */
  id: string;
  /** 标题 */
  title: string;
  /** 副标题 */
  subtitle?: string;
  /** 简介/概要 */
  synopsis: string;
  /** 封面图片 URL */
  cover_image?: string;
  /** 体裁 */
  genre: NovelGenre;
  /** 标签 */
  tags: string[];
  /** 状态 */
  status: NovelStatus;
  /** 总字数 */
  word_count: number;
  /** 章节数量 */
  chapter_count: number;
  /** 目标字数 */
  target_word_count?: number;
  /** 创作时间线 */
  timeline?: string;
  /** 世界观设定 */
  world_settings: WorldSetting[];
  /** 角色列表 */
  characters: Character[];
  /** 伏笔列表 */
  foreshadows: Foreshadow[];
  /** 因果链列表 */
  causality_chains: CausalityChain[];
  /** 创建时间 */
  created_at: string;
  /** 更新时间 */
  updated_at: string;
  /** 作者 ID */
  author_id: string;
}

/** 创建小说请求 */
export interface CreateNovelRequest {
  title: string;
  subtitle?: string;
  synopsis: string;
  genre: NovelGenre;
  tags?: string[];
  target_word_count?: number;
  cover_image?: string;
}

/** 更新小说请求 */
export interface UpdateNovelRequest {
  title?: string;
  subtitle?: string;
  synopsis?: string;
  genre?: NovelGenre;
  tags?: string[];
  status?: NovelStatus;
  target_word_count?: number;
  cover_image?: string;
}

/** 章节状态 */
export type ChapterStatus = 'draft' | 'in_progress' | 'completed' | 'revised';

/** 章节信息 */
export interface Chapter {
  /** 章节 ID */
  id: string;
  /** 所属小说 ID */
  novel_id: string;
  /** 章节序号 */
  chapter_number: number;
  /** 章节标题 */
  title: string;
  /** 章节内容 */
  content: string;
  /** 章节摘要 */
  summary?: string;
  /** 状态 */
  status: ChapterStatus;
  /** 字数 */
  word_count: number;
  /** 备注 */
  notes?: string;
  /** 关联角色 ID 列表 */
  character_ids: string[];
  /** 关联伏笔 ID 列表 */
  foreshadow_ids: string[];
  /** 关联因果链 ID 列表 */
  causality_chain_ids: string[];
  /** 前一章 ID */
  prev_chapter_id?: string;
  /** 后一章 ID */
  next_chapter_id?: string;
  /** 创建时间 */
  created_at: string;
  /** 更新时间 */
  updated_at: string;
}

/** 创建章节请求 */
export interface CreateChapterRequest {
  novel_id: string;
  title: string;
  content?: string;
  summary?: string;
  notes?: string;
}

/** 更新章节请求 */
export interface UpdateChapterRequest {
  title?: string;
  content?: string;
  summary?: string;
  status?: ChapterStatus;
  notes?: string;
  character_ids?: string[];
  foreshadow_ids?: string[];
  causality_chain_ids?: string[];
}

/** 角色类型 */
export type CharacterType = 'protagonist' | 'antagonist' | 'supporting' | 'minor';

/** 角色信息 */
export interface Character {
  /** 角色 ID */
  id: string;
  /** 所属小说 ID */
  novel_id: string;
  /** 角色名称 */
  name: string;
  /** 角色别名/昵称 */
  aliases: string[];
  /** 角色类型 */
  type: CharacterType;
  /** 角色描述 */
  description: string;
  /** 外貌描述 */
  appearance?: string;
  /** 性格特征 */
  personality: string[];
  /** 背景故事 */
  background?: string;
  /** 能力/技能 */
  abilities?: string[];
  /** 目标/动机 */
  motivations?: string[];
  /** 角色关系 */
  relationships: CharacterRelationship[];
  /** 角色头像 URL */
  avatar?: string;
  /** 首次出场章节 ID */
  first_appearance_chapter_id?: string;
  /** 出场章节 ID 列表 */
  chapter_ids: string[];
  /** 创建时间 */
  created_at: string;
  /** 更新时间 */
  updated_at: string;
}

/** 角色关系 */
export interface CharacterRelationship {
  /** 关联角色 ID */
  character_id: string;
  /** 关联角色名称 */
  character_name: string;
  /** 关系类型 */
  relationship_type: string;
  /** 关系描述 */
  description?: string;
}

/** 创建角色请求 */
export interface CreateCharacterRequest {
  novel_id: string;
  name: string;
  aliases?: string[];
  type: CharacterType;
  description: string;
  appearance?: string;
  personality?: string[];
  background?: string;
  abilities?: string[];
  motivations?: string[];
  avatar?: string;
}

/** 更新角色请求 */
export interface UpdateCharacterRequest {
  name?: string;
  aliases?: string[];
  type?: CharacterType;
  description?: string;
  appearance?: string;
  personality?: string[];
  background?: string;
  abilities?: string[];
  motivations?: string[];
  avatar?: string;
}

/** 世界观设定 */
export interface WorldSetting {
  /** 设定 ID */
  id: string;
  /** 所属小说 ID */
  novel_id: string;
  /** 设定分类 */
  category: WorldSettingCategory;
  /** 设定名称 */
  name: string;
  /** 设定内容 */
  content: string;
  /** 关键规则 */
  rules?: string[];
  /** 关联角色 ID 列表 */
  character_ids: string[];
  /** 关联章节 ID 列表 */
  chapter_ids: string[];
  /** 排序权重 */
  sort_order: number;
  /** 创建时间 */
  created_at: string;
  /** 更新时间 */
  updated_at: string;
}

/** 世界观设定分类 */
export type WorldSettingCategory =
  | 'geography'
  | 'history'
  | 'culture'
  | 'magic_system'
  | 'technology'
  | 'politics'
  | 'economy'
  | 'religion'
  | 'species'
  | 'other';

/** 创建世界观设定请求 */
export interface CreateWorldSettingRequest {
  novel_id: string;
  category: WorldSettingCategory;
  name: string;
  content: string;
  rules?: string[];
}

/** 更新世界观设定请求 */
export interface UpdateWorldSettingRequest {
  category?: WorldSettingCategory;
  name?: string;
  content?: string;
  rules?: string[];
  character_ids?: string[];
  chapter_ids?: string[];
  sort_order?: number;
}

/** 伏笔状态 */
export type ForeshadowStatus = 'planted' | 'developing' | 'resolved' | 'abandoned';

/** 伏笔分类 */
export type ForeshadowCategory = 'mainline' | 'character' | 'worldview' | 'emotion' | 'detail';

/** 伏笔回收等级 */
export type RecoveryLevel = 'S' | 'A' | 'B' | 'C';

/** 伏笔信息 */
export interface Foreshadow {
  /** 伏笔 ID */
  id: string;
  /** 所属小说 ID */
  novel_id: string;
  /** 伏笔标题 */
  title: string;
  /** 伏笔描述 */
  description: string;
  /** 伏笔分类 */
  category: ForeshadowCategory;
  /** 回收等级 */
  recovery_level: RecoveryLevel;
  /** 埋设章节 ID */
  planted_chapter_id: string;
  /** 埋设章节标题 */
  planted_chapter_title?: string;
  /** 推进章节 ID 列表 */
  developing_chapter_ids: string[];
  /** 揭示/回收章节 ID */
  resolved_chapter_id?: string;
  /** 揭示/回收章节标题 */
  resolved_chapter_title?: string;
  /** 伏笔状态 */
  status: ForeshadowStatus;
  /** 重要程度 1-5 */
  importance: number;
  /** 备注 */
  notes?: string;
  /** 创建时间 */
  created_at: string;
  /** 更新时间 */
  updated_at: string;
}

/** 创建伏笔请求 */
export interface CreateForeshadowRequest {
  novel_id: string;
  title: string;
  description: string;
  planted_chapter_id: string;
  importance?: number;
  notes?: string;
}

/** 更新伏笔请求 */
export interface UpdateForeshadowRequest {
  title?: string;
  description?: string;
  developing_chapter_ids?: string[];
  resolved_chapter_id?: string;
  status?: ForeshadowStatus;
  importance?: number;
  notes?: string;
}

/** 因果链信息 */
export interface CausalityChain {
  /** 因果链 ID */
  id: string;
  /** 所属小说 ID */
  novel_id: string;
  /** 因果链标题 */
  title: string;
  /** 因果链描述 */
  description: string;
  /** 因果节点列表 */
  nodes: CausalityNode[];
  /** 因果连线列表 */
  edges: CausalityEdge[];
  /** 关联角色 ID 列表 */
  character_ids: string[];
  /** 关联章节 ID 列表 */
  chapter_ids: string[];
  /** 创建时间 */
  created_at: string;
  /** 更新时间 */
  updated_at: string;
}

/** 因果节点 */
export interface CausalityNode {
  /** 节点 ID（前端生成） */
  id: string;
  /** 节点标签 */
  label: string;
  /** 节点描述 */
  description?: string;
  /** 节点类型 */
  type: 'event' | 'decision' | 'consequence' | 'turning_point';
  /** 关联章节 ID */
  chapter_id?: string;
  /** 关联角色 ID 列表 */
  character_ids?: string[];
  /** 位置坐标（用于可视化） */
  position?: {
    x: number;
    y: number;
  };
}

/** 因果连线 */
export interface CausalityEdge {
  /** 连线 ID（前端生成） */
  id: string;
  /** 源节点 ID */
  source: string;
  /** 目标节点 ID */
  target: string;
  /** 连线标签 */
  label?: string;
  /** 因果关系类型 */
  type: 'cause' | 'enable' | 'prevent' | 'accelerate' | 'conflict';
}

/** 创建因果链请求 */
export interface CreateCausalityChainRequest {
  novel_id: string;
  title: string;
  description: string;
  nodes?: CausalityNode[];
  edges?: CausalityEdge[];
}

/** 更新因果链请求 */
export interface UpdateCausalityChainRequest {
  title?: string;
  description?: string;
  nodes?: CausalityNode[];
  edges?: CausalityEdge[];
  character_ids?: string[];
  chapter_ids?: string[];
}

/** 小说统计信息 */
export interface NovelStats {
  /** 总字数 */
  total_word_count: number;
  /** 总章节数 */
  total_chapters: number;
  /** 已完成章节数 */
  completed_chapters: number;
  /** 角色数量 */
  character_count: number;
  /** 伏笔数量 */
  foreshadow_count: number;
  /** 已解决伏笔数量 */
  resolved_foreshadow_count: number;
  /** 今日写作字数 */
  today_word_count: number;
  /** 连续写作天数 */
  writing_streak: number;
  /** 最近7天每日字数 */
  weekly_word_counts: DailyWordCount[];
}

/** 每日字数统计 */
export interface DailyWordCount {
  /** 日期 */
  date: string;
  /** 字数 */
  word_count: number;
}
