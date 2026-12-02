/**
 * 对话相关类型定义
 * 梨最好食小说创作软件 - AI 对话系统
 */

/** 消息角色 */
export type MessageRole = 'system' | 'user' | 'assistant';

/** 消息状态 */
export type MessageStatus = 'sending' | 'sent' | 'error' | 'cancelled';

/** 聊天消息 */
export interface ChatMessage {
  /** 消息 ID */
  id: string;
  /** 所属会话 ID */
  session_id: string;
  /** 消息角色 */
  role: MessageRole;
  /** 消息内容 */
  content: string;
  /** 消息状态 */
  status: MessageStatus;
  /** 引用的小说 ID */
  novel_id?: string;
  /** 引用的章节 ID */
  chapter_id?: string;
  /** 引用的角色 ID 列表 */
  character_ids?: string[];
  /** 引用的上下文 */
  context?: ChatContext;
  /** AI 使用的 token 数 */
  token_count?: number;
  /** 创建时间 */
  created_at: string;
}

/** 对话上下文 */
export interface ChatContext {
  /** 上下文类型 */
  type: ChatContextType;
  /** 上下文内容摘要 */
  summary: string;
  /** 关联的小说 ID */
  novel_id?: string;
  /** 关联的章节 ID */
  chapter_id?: string;
  /** 关联的角色 ID 列表 */
  character_ids?: string[];
  /** 关联的世界观设定 ID 列表 */
  world_setting_ids?: string[];
  /** 关联的伏笔 ID 列表 */
  foreshadow_ids?: string[];
}

/** 对话上下文类型 */
export type ChatContextType =
  | 'novel_overview'
  | 'chapter_content'
  | 'character_profile'
  | 'world_setting'
  | 'foreshadow'
  | 'causality_chain'
  | 'writing_analysis'
  | 'plot_suggestion'
  | 'general';

/** 会话状态 */
export type SessionStatus = 'active' | 'archived' | 'deleted';

/** 聊天会话 */
export interface ChatSession {
  /** 会话 ID */
  id: string;
  /** 会话标题 */
  title: string;
  /** 会话状态 */
  status: SessionStatus;
  /** 关联的小说 ID */
  novel_id?: string;
  /** 消息数量 */
  message_count: number;
  /** 最后一条消息预览 */
  last_message_preview?: string;
  /** 最后活跃时间 */
  last_active_at: string;
  /** 创建时间 */
  created_at: string;
  /** 更新时间 */
  updated_at: string;
}

/** 创建会话请求 */
export interface CreateSessionRequest {
  /** 会话标题 */
  title?: string;
  /** 关联的小说 ID */
  novel_id?: string;
  /** 初始系统提示词 */
  system_prompt?: string;
}

/** 发送消息请求 */
export interface SendMessageRequest {
  /** 会话 ID */
  session_id: string;
  /** 消息内容 */
  content: string;
  /** 上下文信息 */
  context?: ChatContext;
  /** 是否流式输出 */
  stream?: boolean;
}

/** 流式输出数据块 */
export interface StreamChunk {
  /** 数据块类型 */
  type: StreamChunkType;
  /** 数据内容 */
  data: string;
  /** 是否为最后一个数据块 */
  done: boolean;
}

/** 流式数据块类型 */
export type StreamChunkType =
  | 'content'       // 文本内容
  | 'thinking'      // AI 思考过程
  | 'suggestion'    // 建议/推荐
  | 'error'         // 错误信息
  | 'done';         // 完成标记

/** AI 写作建议 */
export interface WritingSuggestion {
  /** 建议 ID */
  id: string;
  /** 建议类型 */
  type: SuggestionType;
  /** 建议标题 */
  title: string;
  /** 建议内容 */
  content: string;
  /** 建议原因 */
  reason?: string;
  /** 关联的消息 ID */
  message_id: string;
  /** 是否已采纳 */
  adopted: boolean;
  /** 创建时间 */
  created_at: string;
}

/** 建议类型 */
export type SuggestionType =
  | 'plot_development'    // 情节发展
  | 'character_action'    // 角色行为
  | 'dialogue_improvement' // 对话优化
  | 'description_enhancement' // 描写增强
  | 'pacing_adjustment'   // 节奏调整
  | 'foreshadow_plant'    // 埋设伏笔
  | 'foreshadow_resolve'  // 回收伏笔
  | 'conflict_creation'   // 制造冲突
  | 'theme_deepening'     // 主题深化
  | 'continuity_check';   // 连续性检查

/** AI 写作分析 */
export interface WritingAnalysis {
  /** 分析 ID */
  id: string;
  /** 关联章节 ID */
  chapter_id: string;
  /** 整体评分 1-100 */
  overall_score: number;
  /** 各维度评分 */
  dimension_scores: {
    plot: number;
    character: number;
    dialogue: number;
    description: number;
    pacing: number;
    consistency: number;
  };
  /** 优势分析 */
  strengths: string[];
  /** 改进建议 */
  improvements: string[];
  /** 详细报告 */
  detailed_report?: string;
  /** 分析时间 */
  created_at: string;
}

/** 请求写作分析 */
export interface RequestAnalysisRequest {
  /** 章节 ID */
  chapter_id: string;
  /** 分析维度（不传则全部分析） */
  dimensions?: Array<'plot' | 'character' | 'dialogue' | 'description' | 'pacing' | 'consistency'>;
  /** 是否包含详细报告 */
  detailed?: boolean;
}

/** 快捷提示词模板 */
export interface PromptTemplate {
  /** 模板 ID */
  id: string;
  /** 模板名称 */
  name: string;
  /** 模板描述 */
  description: string;
  /** 模板分类 */
  category: PromptTemplateCategory;
  /** 模板内容（支持 {{变量}} 占位符） */
  template: string;
  /** 变量列表 */
  variables: PromptVariable[];
  /** 是否为系统内置 */
  is_builtin: boolean;
}

/** 提示词模板分类 */
export type PromptTemplateCategory =
  | 'plot'           // 情节相关
  | 'character'      // 角色相关
  | 'worldbuilding'  // 世界观
  | 'dialogue'       // 对话
  | 'revision'       // 修改润色
  | 'brainstorm'     // 头脑风暴
  | 'analysis'       // 分析
  | 'general';       // 通用

/** 提示词变量 */
export interface PromptVariable {
  /** 变量名 */
  name: string;
  /** 变量标签 */
  label: string;
  /** 变量类型 */
  type: 'text' | 'select' | 'textarea';
  /** 是否必填 */
  required: boolean;
  /** 默认值 */
  default_value?: string;
  /** 可选值列表（type 为 select 时） */
  options?: string[];
  /** 占位提示 */
  placeholder?: string;
}
