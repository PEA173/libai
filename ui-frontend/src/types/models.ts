/**
 * 前端统一类型定义
 * 梨最好食小说创作软件 - 前端数据模型
 * 
 * 注意：前端使用 camelCase，后端使用 snake_case
 * 转换逻辑在各自的 store/api 中处理
 */

/* ==================== 小说相关类型 ==================== */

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

/** 小说基本信息（前端格式） */
export interface Novel {
  id: string;
  title: string;
  author: string;
  genre: string[];
  tags: string[];
  status: string;
  wordCount: number;
  chapterCount: number;
  createdAt: string;
  updatedAt: string;
  cover?: string;
  /** 与 cover 同值别名：书架卡片/封面工作室读此名（书架严查1 字段对齐） */
  coverUrl?: string;
  description?: string;
  targetWordCount?: number;
  synopsis?: string;
}

/** 章节状态 */
export type ChapterStatus = 'draft' | 'in_progress' | 'completed' | 'revised';

/** 章节信息（前端格式） */
export interface Chapter {
  id: string;
  novelId: string;
  volumeId: string;
  title: string;
  content: string;
  wordCount: number;
  status: string;
  order: number;
  createdAt: string;
  updatedAt: string;
  summary?: string;
  notes?: string;
}

/** 小说详情（聚合接口：元数据 + 章节列表 + 封面） */
export interface NovelDetail extends Novel {
  chapters: Chapter[];
  coverUrl?: string;
}

/* ==================== 聊天相关类型 ==================== */

/** 消息角色 */
export type MessageRole = 'system' | 'user' | 'assistant';

/** 消息状态 */
export type MessageStatus = 'sending' | 'sent' | 'error' | 'cancelled' | 'pending' | 'streaming' | 'done';

/** 聊天消息（前端格式） */
export interface ChatMessage {
  id: string;
  role: MessageRole;
  content: string;
  timestamp: string;
  status?: MessageStatus;
  sessionId?: string;
  novelId?: string;
  chapterId?: string;
  characterIds?: string[];
  tokenCount?: number;
}

/** 会话状态 */
export type SessionStatus = 'active' | 'archived' | 'deleted';

/** 聊天会话（前端格式） */
export interface ChatSession {
  id: string;
  title: string;
  messages: ChatMessage[];
  createdAt: string;
  updatedAt: string;
  novelId?: string;
  chapterId?: string;
  status?: SessionStatus;
  messageCount?: number;
  lastMessagePreview?: string;
  lastActiveAt?: string;
}

/* ==================== 角色相关类型 ==================== */

/** 角色类型 */
export type CharacterType = 'protagonist' | 'antagonist' | 'supporting' | 'minor';

/** 角色关系 */
export interface CharacterRelationship {
  characterId: string;
  characterName: string;
  relationshipType: string;
  description?: string;
}

/** 角色信息（前端格式） */
export interface Character {
  id: string;
  novelId: string;
  name: string;
  aliases: string[];
  type: CharacterType;
  description: string;
  appearance?: string;
  personality: string[];
  background?: string;
  abilities?: string[];
  motivations?: string[];
  relationships: CharacterRelationship[];
  avatar?: string;
  firstAppearanceChapterId?: string;
  chapterIds: string[];
  createdAt: string;
  updatedAt: string;
}

/* ==================== 伏笔相关类型 ==================== */

/** 伏笔状态 */
export type ForeshadowStatus = 'planted' | 'developing' | 'resolved' | 'abandoned';

/** 伏笔分类 */
export type ForeshadowCategory = 'mainline' | 'character' | 'worldview' | 'emotion' | 'detail';

/** 伏笔回收等级 */
export type RecoveryLevel = 'S' | 'A' | 'B' | 'C';

/** 伏笔信息（前端格式） */
export interface Foreshadow {
  id: string;
  novelId: string;
  title: string;
  description: string;
  category: ForeshadowCategory;
  recoveryLevel: RecoveryLevel;
  plantedChapterId: string;
  plantedChapterTitle?: string;
  developingChapterIds: string[];
  resolvedChapterId?: string;
  resolvedChapterTitle?: string;
  status: ForeshadowStatus;
  importance: number;
  notes?: string;
  createdAt: string;
  updatedAt: string;
}

/* ==================== 世界观相关类型 ==================== */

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

/** 世界观设定（前端格式） */
export interface WorldSetting {
  id: string;
  novelId: string;
  category: WorldSettingCategory;
  name: string;
  content: string;
  rules?: string[];
  characterIds: string[];
  chapterIds: string[];
  sortOrder: number;
  createdAt: string;
  updatedAt: string;
}

/* ==================== 因果链相关类型 ==================== */

/** 因果节点类型 */
export type CausalityNodeType = 'event' | 'decision' | 'consequence' | 'turning_point';

/** 因果关系类型 */
export type CausalityEdgeType = 'cause' | 'enable' | 'prevent' | 'accelerate' | 'conflict';

/** 因果节点 */
export interface CausalityNode {
  id: string;
  label: string;
  description?: string;
  type: CausalityNodeType;
  chapterId?: string;
  characterIds?: string[];
  position?: { x: number; y: number };
}

/** 因果连线 */
export interface CausalityEdge {
  id: string;
  source: string;
  target: string;
  label?: string;
  type: CausalityEdgeType;
}

/** 因果链（前端格式） */
export interface CausalityChain {
  id: string;
  novelId: string;
  title: string;
  description: string;
  nodes: CausalityNode[];
  edges: CausalityEdge[];
  characterIds: string[];
  chapterIds: string[];
  createdAt: string;
  updatedAt: string;
}

/* ==================== 统计相关类型 ==================== */

/** 每日字数统计 */
export interface DailyWordCount {
  date: string;
  wordCount: number;
}

/** 小说统计信息 */
export interface NovelStats {
  totalWordCount: number;
  totalChapters: number;
  completedChapters: number;
  characterCount: number;
  foreshadowCount: number;
  resolvedForeshadowCount: number;
  todayWordCount: number;
  writingStreak: number;
  weeklyWordCounts: DailyWordCount[];
}

/* ==================== 请求类型 ==================== */

/** 创建小说请求 */
export interface CreateNovelRequest {
  title: string;
  author?: string;
  synopsis?: string;
  genre?: string[];
  tags?: string[];
  targetWordCount?: number;
  cover?: string;
  description?: string;
}

/** 更新小说请求 */
export interface UpdateNovelRequest {
  title?: string;
  author?: string;
  synopsis?: string;
  genre?: string[];
  tags?: string[];
  status?: NovelStatus;
  targetWordCount?: number;
  cover?: string;
  description?: string;
}

/** 创建章节请求 */
export interface CreateChapterRequest {
  novelId: string;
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
  characterIds?: string[];
  foreshadowIds?: string[];
  causalityChainIds?: string[];
}

/** 创建会话请求 */
export interface CreateSessionRequest {
  title?: string;
  novelId?: string;
  chapterId?: string;
  systemPrompt?: string;
}

/** 发送消息请求 */
export interface SendMessageRequest {
  sessionId: string;
  content: string;
  context?: any;
  stream?: boolean;
  model?: string;
  temperature?: number;
}
