/**
 * MessageQueue —— 三处 AI 面板**共用的消息排队**（T-363）。
 *
 * 实现只有一份，在 ../GlobalAIAssistant.queue.tsx（T-354 写的：稳定 id、严格 FIFO、
 * 单飞行、按会话隔离、暂停语义）。本文件只是它在 components/ai 下的正式入口，
 * 让三个面板从同一个地方 import ——「同一个功能两份实现」正是 T-363 要消灭的东西。
 *
 * 键盘语义由 ComposerBar 提供（Enter = 入队 / Ctrl+Enter = 插话），
 * 这里只负责队列本身（编辑 / 立即发送 / 删除 / 暂停 → 恢复）。
 */
export {
  useMessageQueue,
  MessageQueuePanel,
  createQueueId,
  runInterruptSend,
} from '../GlobalAIAssistant.queue';
export type {
  MessageQueueItem,
  MessageQueueApi,
  MessageQueuePanelProps,
  UseMessageQueueOptions,
} from '../GlobalAIAssistant.queue';
