/**
 * ChapterEditor 共享类型定义与常量
 * 从 ChapterEditor.tsx 拆分而出
 */
import React from 'react';
import type { ChatToolCallEntry } from '../../components/ai/chat-renderer';
import type { ChatContextManifest, MessageTimelineItem } from '../../api/ai';

/* ========== 接口类型 ========== */

export interface ChapterItem {
  key: string;
  title: string;
  wordCount: number;
  status: 'completed' | 'draft' | 'editing';
}

export interface ContextLink {
  id: string;
  type: 'character' | 'scene' | 'setting' | 'foreshadow' | 'chapter';
  label: string;
  title: string;
  detail: string;
  chapter: string;
  color: string;
}

export interface LearningItem {
  id: string;
  category: 'style' | 'vocabulary' | 'rhythm' | 'reference';
  label: string;
  title: string;
  content: string;
  source: string;
  applied: boolean;
}

export interface MemoItem {
  id: string;
  content: string;
  chapterKey: string;
  tag: '灵感' | '待办' | '笔记' | '修正';
  createdAt: string;
  pinned: boolean;
}

/** AI 回答的结构化来源审计（与后端 /ai/chat 返回的 sources 对齐） */
export interface ChatSource {
  type: 'novel' | 'web';
  novel_id?: number | string;
  novel_title?: string;
  chapters?: Array<{ chapter: number; title?: string; snippet?: string }>;
  url?: string;
  title?: string;
  snippet?: string;
  source?: string;
  published_at?: string;
}

export interface AIMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  /** 本条 AI 回答引用的知识来源（novel=作品/章节，web=联网链接），供气泡下渲染来源标签 */
  sources?: ChatSource[];
  /** 本次回答的工具决策审计（统一底座 ToolDecision 层返回，用于向作者透明展示是否联网/项目检索） */
  toolDecision?: {
    mode: 'NO_TOOL' | 'PROJECT_SEARCH' | 'WEB_SEARCH' | 'PROJECT_SEARCH_AND_WEB_SEARCH' | 'AGENT_TOOL';
    reason_code?: string;
    confidence?: number;
  };
  /** 本条回答的错误分类（RATE_LIMIT/USAGE_LIMIT/AUTH_ERROR/PROVIDER_ERROR/NETWORK_ERROR 等），供气泡差异化提示 */
  errorType?: string;
  /** 失败前已生成的正文；错误提示独立展示，不再覆盖这段内容 */
  partialContent?: string;
  failureReason?: string;
  failureNextStep?: string;
  failureDetail?: string;
  failureRaw?: string;
  /** done=正常回复；error=请求失败占位。失败轮次不进历史、不回灌给模型（与全局面板口径一致） */
  status?: 'done' | 'error';
  /** 是否正在流式输出中 */
  isStreaming?: boolean;
  /** 思考过程（SSE thinking 事件累积），气泡内以共享 ThinkingBlock 折叠展示 */
  thinking?: string;
  /** 工具调用卡片（SSE tool_start/tool_result 事件累积），以共享 ToolCallCard 渲染 */
  toolCalls?: ChatToolCallEntry[];
  /** 消息时间线（SSE 到达序）：存在时思考块/工具行/正文按真实顺序穿插渲染，旧消息回退顶部堆叠 */
  timeline?: MessageTimelineItem[];
  /** 本轮上下文清单（后端 context_manifest 事件）：带了什么、多少字，气泡下展示 */
  contextManifest?: ChatContextManifest;
}

/** P3：创作面板 @上下文锚定——作者显式钉住的作品上下文，
 *  发送时注入 system（每轮重建，不进历史，避免锚点内容永久膨胀历史窗口） */
export interface ChatAnchor {
  type: 'characters' | 'world' | 'foreshadowing' | 'outline' | 'selection' | 'causality';
  label: string;
  content: string;
}

export interface InlineAIPopupState {
  visible: boolean;
  x: number;
  y: number;
  text: string;
  /** 选区贴近视口顶部时浮层翻到选区下方，避免被工具栏/滚动容器裁掉（铁律严查B） */
  below?: boolean;
}

export interface InlineAIResultState {
  visible: boolean;
  x: number;
  y: number;
  title: string;
  content: string;
  /**
   * 失败归因（中文短文案）。有它才分得开"AI 真的这么答"和"请求没打通"：
   * content 保持空串，采纳路径的 `!content` 守卫就会自然拒绝，
   * 不会再出现"后端没连上，把原文截断当润色结果写进正文"。
   */
  error?: string;
  /** P0-2 标注：本轮带了什么（仅选区 / 选区+前文+章首），浮层渲染 */
  contextNote?: string;
  originalText: string;
  loading: boolean;
  thinking?: string;
  sources?: ChatSource[];
  toolDecision?: {
    mode: 'NO_TOOL' | 'PROJECT_SEARCH' | 'WEB_SEARCH' | 'PROJECT_SEARCH_AND_WEB_SEARCH' | 'AGENT_TOOL';
    reason_code?: string;
    confidence?: number;
  };
  usage?: {
    promptTokens: number;
    completionTokens: number;
    cachedTokens: number;
    totalTokens: number;
    llmCalls?: number;
  };
}

export interface ThemeColors {
  bg: string;
  cardBg: string;
  border: string;
  textPrimary: string;
  textSecondary: string;
  textTertiary: string;
  accent: string;
  accentHover: string;
  editorBg: string;
  toolbarBg: string;
  hoverBg: string;
  activeBg: string;
}

/* ========== 常量 ========== */

/** 选区浮条动作表（唯一选区改写入口；续写只留工具栏门禁版，此处不设续写） */
export const INLINE_AI_ACTIONS = [
  { label: '改写', icon: '🔄', prompt: '请用不同的表达方式改写以下内容，保持原意不变：\n\n' },
  { label: '扩写', icon: '📖', prompt: '请将以下内容扩写为更详细的版本，增加细节描写：\n\n' },
  { label: '缩写', icon: '✂️', prompt: '请将以下内容精简缩写，保留核心信息：\n\n' },
  { label: '润色', icon: '✨', prompt: '请润色优化以下文本，使其更加流畅优美：\n\n' },
  { label: '对话', icon: '💬', prompt: '请优化以下对话，使角色语言更加鲜明独特：\n\n' },
  { label: '去AI味', icon: '🧹', prompt: '请深度改写以下段落，彻底去除“空气仿佛凝固”“眼中闪过一丝”“不由自主”等 AI 套话与工整排比，用更接地气的动作细节和参差句长重写，保留原情节与人物关系：\n\n' },
  { label: '加强冲突', icon: '⚡', prompt: '请重写以下段落，拉高戏剧冲突、悬念张力与情绪对抗，压缩平淡过渡，让人物交锋更有压迫感与爽点，保留核心剧情走向：\n\n' },
];

export const mockMemos: MemoItem[] = [];

/* ========== 主题感知样式函数 ========== */

export function getThemedColors(_isDark: boolean): ThemeColors {
  return {
    bg: 'var(--ds-canvas)',
    cardBg: 'var(--ds-surface)',
    border: 'var(--ds-border)',
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
    textTertiary: 'var(--ds-text-tertiary)',
    accent: 'var(--ds-accent)',
    accentHover: 'var(--ds-accent-hover)',
    editorBg: 'var(--ds-surface)',
    toolbarBg: 'var(--ds-surface-elevated)',
    hoverBg: 'var(--ds-surface-hover)',
    activeBg: 'var(--ds-accent-soft)',
  };
}

/* ========== 工具栏按钮通用样式 ========== */

export const toolbarBtnStyle: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  width: 28,
  height: 28,
  border: 'none',
  background: 'transparent',
  borderRadius: 4,
  cursor: 'pointer',
  fontSize: 14,
  color: 'inherit',
  padding: 0,
};

/* ========== 内联AI CSS 动画 ========== */

export const inlineAICSS = `
@keyframes inlineAIFadeIn {
  0% { transform: translate(-50%, -100%) scale(0.9); opacity: 0; }
  100% { transform: translate(-50%, -100%) scale(1); opacity: 1; }
}
`;

// 注入CSS（仅一次）
if (typeof document !== 'undefined' && !document.getElementById('inline-ai-css')) {
  const styleEl = document.createElement('style');
  styleEl.id = 'inline-ai-css';
  styleEl.textContent = inlineAICSS;
  document.head.appendChild(styleEl);
}
