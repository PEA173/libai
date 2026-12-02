/**
 * GlobalAIAssistant 的 UI 组件已上收到共享渲染包 components/ai/chat-renderer.tsx
 * （P1 统一对话基座：三个对话面板共用同一份 Markdown/工具卡/思考块渲染）。
 * 本文件只保留转发导出，全局面板既有 import 不用动。
 *
 * 「AI 助手形象」WisdomPearIcon 已整体删除（2026-10-02）。
 */
export {
  TOOL_ICONS,
  PERMISSION_COLORS,
  ExecutionProcessBlock,
  ToolCallCard,
  ToolProgressIndicator,
  ThinkingBlock,
  WebSearchResultsBlock,
  MessageTimelineBlock,
  CodeExecutionBlock,
  StructuredCrudBlock,
  ArtifactDeliverableBlock,
  AdaptiveStepDetail,
  renderMessageContent,
  renderInlineMarkdown,
} from './ai/chat-renderer';
export type { ChatToolCallEntry, ExecutionProcessBlockProps, WebSearchResultItem, MessageTimelineBlockProps } from './ai/chat-renderer';
