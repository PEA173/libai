/**
 * 作品孵化项目类型定义（第一阶段·第二步数据模型）
 *
 * 第一阶段：书架「＋新建作品」→ 创建孵化项目容器 → 选择创作来源。
 * 第二步（作品孵化中心）：在来源处理完成后进入持续自动保存的工作区。
 * 长篇 6 步（来源与书名→世界观→金手指→核心人设→主线大纲→孵化完成），
 * 短篇 4 步（来源与标题→核心人设与冲突→节拍与反转大纲→完整短篇成稿）。
 *
 * 七大核心信息类（确认版基线）：分类与标签 / 书名 / 作品简介 / 世界观 / 金手指 / 核心人设 / 主线大纲。
 * AI 不是独立阶段：分析/检查/生成/优化能力贯穿整个孵化中心。
 * 本阶段只锁定结构/交互/状态/保存机制，各模块具体字段在后续阶段逐项确认，
 * 因此阶段内容使用通用 draft + fields 结构，蓝图字段先行定义。
 */

/** 孵化项目状态：未开始 / 进行中 / 已完成·待创建作品 / 已完成·已关联正式作品 */
export type IncubationStatus =
  | 'not_started'
  | 'in_progress'
  | 'completed_pending'
  | 'completed_linked';

/** 创作来源标识（与 SourceCard 注册表对应；'fusion' = 融合工作台 Blueprint 来源，V22.24）
 * V23: 灵感构思合并 my-innovation + ai_ideation 为 inspiration_ideation，扫榜复用现有 Ranking 页面。 */
export type CreationSourceKey = 'inspiration_ideation' | 'ranking' | 'book_analysis' | 'inspiration' | 'ai_ideation' | 'fusion';

/** 来源选择状态：未选择 / 已确认 */
export type SourceSelectionStatus = 'pending' | 'confirmed';

/** 单一来源处理进度：排队 / 处理中 / 已完成 */
export type SourceProcessState = 'pending' | 'processing' | 'completed';

/** 孵化进度导航阶段（确认版基线：七大核心信息类 + 创作来源 + 孵化完成） */
export type IncubationStageKey =
  | 'source' // 创作来源
  | 'category' // 1. 分类与标签
  | 'title' // 2. 书名
  | 'intro' // 3. 作品简介
  | 'world' // 4. 世界观（模块入口/容器，字段后续提供）
  | 'gold_finger' // 5. 金手指
  | 'characters' // 6. 核心人设
  | 'outline' // 7. 主线大纲
  | 'complete'; // 孵化完成

/** 阶段进度状态：未开始 / 进行中 / 已完成 */
export type StageProgressState = 'not_started' | 'in_progress' | 'completed';

/** 阶段内容（draft 草稿 + fields 分区字段） */
export interface StageContent {
  /** 通用草稿文本 */
  draft?: string;
  /** 具体字段（后续阶段定义后使用） */
  fields?: Record<string, string>;
}

/** 篇幅定位：长篇（默认） / 短篇（含中短篇） */
export type StoryLength = 'long' | 'short';

/** 短篇目标字数档位 */
export type ShortWordTier = 'under_1w' | '1w_3w' | '3w_8w';

/** 作品当前蓝图（七大核心信息类驱动的实时创作简报） */
export interface ProjectBlueprint {
  /** 作品名（最大 15 字硬限制，书名号《》不计入） */
  title: string;
  /**
   * 作者名（封面制作前置条件之一；跨项目记忆：
   * 新建项目时从 localStorage「lizuihaoshi_author_name」自动带入，可随时修改）
   */
  author?: string;
  /** 篇幅类型：long=长篇（默认，兼容历史项目），short=短篇/中短篇 */
  story_length?: StoryLength;
  /** 短篇目标字数档位（仅 story_length==='short' 时生效） */
  word_count_tier?: ShortWordTier;
  /** 短篇精确目标总字数（6k–30k 10 档或自定义） */
  short_target_words?: number;
  /** 短篇全篇分节数（默认 8 节） */
  short_section_count?: number;
  /** 作品简介（长篇最大 500 字硬限制） */
  intro: string;
  /** 短篇开篇导语（100~300 字第一人称强冲突开篇钩子，仅短篇模式使用） */
  lead?: string;
  /** 一句话概念 */
  one_liner: string;
  /** 类型（频道-分类 组合串，如「男频-东方仙侠」，兼容书架 genre 展示） */
  genre: string;
  /** 频道（单选：男频/女频，'' = 未选择） */
  channel: '' | 'male' | 'female';
  /** 分类（单选，随频道切换：男频 19 类 / 女频 18 类） */
  category: string;
  /** 核心流派（多选，100+ 词库） */
  core_genres: string[];
  /** 关键标签（多选，80+ 词库，推荐 3-5 个） */
  key_tags: string[];
  /** 选题来源依据（用户手动选择 / AI扫榜推荐 / 排行榜数据 / 关联随机 / AI综合推荐） */
  thesis_source: string;
  /** 目标读者 */
  target_reader: string;
  /** 核心卖点（并入书名/简介商业诊断，字段保留兼容旧数据） */
  selling_point: string;
  /** 故事核心（并入简介「故事核心一致性」检查，字段保留兼容旧数据） */
  story_core: string;
  /** 世界观方向（世界观模块入口摘要） */
  world_direction: string;
  /** 人物方向（核心人设模块摘要，字段保留兼容旧数据） */
  character_direction: string;
  /** 剧情方向（主线大纲模块摘要，字段保留兼容旧数据） */
  plot_direction: string;
}

/** 结构化素材卡片（用于卡池、抽卡、融合） */
export interface SourceCardItem {
  type: 'inspiration' | 'ai_ideation' | 'book_analysis' | 'ranking' | 'fusion';
  id: string;
  title: string;
  content: string;
  metadata?: Record<string, any>;
  added_at: string;
}

/**
 * 阶段 AI 对话的一条消息。
 * 唯一定义放在这里（原来 store 的 StageChatMsg 与面板的 ChatMsg 各写一份，
 * 面板那份多一个 display 字段就悄悄漂移了）。
 */
export interface StageChatMessage {
  role: 'user' | 'assistant';
  content: string;
  /** user 消息的显示文案：预置任务发完整 prompt 但只显示短文案（追问仍带完整上下文） */
  display?: string;
  /** action = 快捷指令产出（带候选采纳）；stage_gen = 阶段面板「AI 生成」的注入消息；
   *  error = 请求失败的占位（进对话流落库，但不进后续请求的历史） */
  kind?: 'chat' | 'action' | 'stage_gen' | 'error';
  /** 失败前已经生成的正文；kind=error 时与失败提示分开渲染，不被错误文案覆盖 */
  partialContent?: string;
  errorKind?: string;
  failureReason?: string;
  failureNextStep?: string;
  failureDetail?: string;
  failureRaw?: string;
  action?: string;
  candidates?: string[];
  thinking?: string;
  ts?: string;
}

/** 一条会话（多会话层：同一阶段可并存多条对话，各自独立留痕） */
export interface StageChatSession {
  id: string;
  title: string;
  messages: StageChatMessage[];
  created_at: string;
  updated_at: string;
}

/** 每阶段最多保留的会话条数。整项目 JSON 是**整体 PUT**（last-write-wins），
 *  所以这个数直接决定同步体积：10 条 × 每条 40 消息是上限，不做无限累积。 */
export const MAX_STAGE_CHAT_SESSIONS = 10;

/** 单条会话的消息上限（沿用旧 chat_history 的 cap 40，不放宽） */
export const MAX_STAGE_CHAT_MESSAGES = 40;

/** 短篇完整成稿的单节数据 */
export interface ShortDraftSection {
  /** 节号（1 起，正文按纯数字 1 / 2 / 3… 排版） */
  index: number;
  /** 本节节拍要点 */
  beat: string;
  /** 本节正文内容（用户可直接修改或单节重写） */
  content: string;
  /** 本节净字数 */
  words: number;
}

/** 短篇完整成稿数据（直接存于孵化项目 ai_content.short_draft，零 DB 迁移） */
export interface ShortDraftData {
  title: string;
  lead: string;
  word_count_tier: ShortWordTier;
  sections: ShortDraftSection[];
  total_words: number;
  updated_at: string;
  model?: string;
  /** 生成时用的精确目标字数/分节数（与定位卡一致，刷新后仍可核对） */
  target_words?: number;
  section_count?: number;
  /** 单节修改要求（刷新不丢） */
  rewrite_notes?: Record<string, string>;
}

/** AI 助手内容（spec 七：AI生成内容与用户内容必须分离，不能互相覆盖） */
export interface AICopilotContent {
  /** AI 生成的建议内容 */
  generated?: string;
  /** 全自动孵化结构化字段（与 generated 同步落盘，刷新后采纳仍能写进 fields；
   *  此前只存格式化文本，刷新后采纳合并空 fields 却报成功） */
  generated_fields?: Record<string, string>;
  /** 用户接受/确认后的最终内容 */
  accepted?: string;
  /** 结构化素材卡片（V2 新增：替代 sources_text 字符串拼接） */
  source_cards?: SourceCardItem[];
  /** 兼容旧版：素材文本拼接（逐步废弃） */
  sources_text?: string;
  /**
   * 会话列表（真值）。旧项目没有这个字段 → 读取侧由 chat_history 迁移出「对话 1」，
   * 迁移是**纯读**动作，不在加载时写库（写库会和 7 格矩阵的批量回写互相盖）。
   */
  chat_sessions?: StageChatSession[];
  /** 当前会话 id；null = 还没开始（新建后才有） */
  chat_active?: string | null;
  /**
   * 活动会话的消息镜像。保留它是因为 store 之外还有直接读 chat_history 的一方
   * （阶段面板的 AI 生成注入、旧构建的远端副本）；只允许 store 写，页面不得手拼。
   */
  chat_history?: StageChatMessage[];
  source_dim_routing?: Record<string, unknown>;
  source_card_dims?: Record<string, unknown>;
  source_inject_scale?: string;
  source_materials?: unknown[];
  /** 短篇孵化第 4 步完整短篇成稿（支持在线阅读、手动修改、单节重写与导出） */
  short_draft?: ShortDraftData;
}

/** AI 生成版本记录（Phase 9：AI生成版本表，随项目持久化，永久可追溯） */
export interface AiVersionRecord {
  id: string;
  /** 生成动作来源：auto_incubate（全自动孵化）/ assistant（AI助手）/ draw（抽卡）/ commercial（商业化检查） */
  action: string;
  /** AI 生成内容（单阶段视角） */
  content: string;
  created_at: string;
}

/** 用户确认版本记录（Phase 9：用户确认版本表，用户内容永久可追溯） */
export interface UserVersionRecord {
  id: string;
  /** 来源：manual（手动编辑）/ adopt_ai（采纳AI）/ adopt_draw（采纳抽卡方案） */
  source: 'manual' | 'adopt_ai' | 'adopt_draw';
  /** 用户确认后的内容快照 */
  content: string;
  created_at: string;
}

/** 空蓝图工厂（避免 undefined 判断） */
export function createEmptyBlueprint(): ProjectBlueprint {
  return {
    title: '',
    intro: '',
    one_liner: '',
    genre: '',
    channel: '',
    category: '',
    core_genres: [],
    key_tags: [],
    thesis_source: '',
    target_reader: '',
    selling_point: '',
    story_core: '',
    world_direction: '',
    character_direction: '',
    plot_direction: '',
  };
}

export type ProjectAiContent = Partial<Record<IncubationStageKey, AICopilotContent>> & {
  /** AI 质检结论（带内容指纹，内容改后自动失效；刷新恢复） */
  quality_gate?: {
    state: 'passed' | 'failed' | 'unavailable';
    fingerprint: string;
    checked_at: string;
    summary?: string;
    checks?: Array<{ name: string; passed: boolean; detail?: string }>;
  };
  /** 成品质感检查结果（刷新恢复；指纹对不上时标失效） */
  prose_check?: { fingerprint: string; checked_at: string; result: unknown };
  /** 封面概念列表（刷新恢复，不再只活在组件 state） */
  cover_concepts?: Array<Record<string, unknown>>;
  /** 各阶段 AI 生成预览（未采纳也落盘，刷新可恢复预览；采纳/拒绝后清除） */
  generated_previews?: Partial<Record<IncubationStageKey, { text: string; fields?: Record<string, string>; created_at: string }>>;
  source_cards?: SourceCardItem[];
  sources_text?: string;
  source_dim_routing?: Record<string, unknown>;
  source_card_dims?: Record<string, unknown>;
  source_inject_scale?: string;
  source_materials?: unknown[];
  short_draft?: ShortDraftData;
};

export interface IncubationProject {
  /** 项目 ID（生成后不变） */
  project_id: string;
  /** 项目名称（可重命名） */
  project_name: string;
  /** 项目状态（四态，驱动卡片行为） */
  status: IncubationStatus;
  /** 孵化阶段序号（第一步 = 1，后续阶段递增） */
  incubation_step: number;
  /**
   * 当前步骤 key：
   * source_selection / source_processing / workspace（作品孵化中心） / incubation_complete
   */
  current_step: string;
  /** 来源选择状态 */
  source_selection_status: SourceSelectionStatus;
  /** 已选创作来源（多选队列顺序即处理顺序） */
  selected_sources: CreationSourceKey[];
  /** 各来源处理进度（多选来源处理器逐项推进） */
  source_processing_status: Partial<Record<CreationSourceKey, SourceProcessState>>;
  /** 七阶段进度状态（spec 四：未开始/进行中/已完成，已完成可返回修改） */
  stage_progress: Partial<Record<IncubationStageKey, StageProgressState>>;
  /** 当前阶段（恢复机制：上次有效位置） */
  current_stage: IncubationStageKey;
  /** 各阶段内容（spec 六：一次只突出一个阶段；切换自动保存） */
  stage_contents: Partial<Record<IncubationStageKey, StageContent>>;
  /** 作品当前蓝图（spec 八：实时总览区） */
  blueprint: ProjectBlueprint;
  /** AI 助手内容（spec 七：与用户内容分离存储） */
  ai_content: ProjectAiContent;
  /** AI 生成版本历史（每阶段多版本保留，AI 内容永久可追溯，不覆盖旧版本） */
  ai_versions: Partial<Record<IncubationStageKey, AiVersionRecord[]>>;
  /** 用户确认版本历史（用户最终内容快照，永久可追溯） */
  user_versions: Partial<Record<IncubationStageKey, UserVersionRecord[]>>;
  /** 最后保存时间（顶部栏「最后保存：刚刚」展示） */
  last_saved_at: string | null;
  /** 关联的正式作品（status=completed_linked 后非空） */
  linked_novel_id: string | null;
  /** 是否已归档（归档后书架默认隐藏，可筛选查看） */
  archived: boolean;
  created_at: string;
  updated_at: string;
  /** 叶子路径 → 最后修改时间（字段级并发合并依据，见 utils/incubationGate） */
  _field_ts?: Record<string, string>;
  /** 服务端同步修订号（CAS：推送带 base_rev，冲突时服务端字段级合并） */
  _sync_rev?: number;
}
