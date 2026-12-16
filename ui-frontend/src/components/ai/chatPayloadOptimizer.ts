/**
 * 对话请求与上下文瘦身策略（纯函数，便于单测）。
 *
 * 1. 大文本附件自动托管阈值：单文件 >3 万字或合计 >5 万字时不再硬截断丢弃，
 *    改为落库到后端会话附件库，并注入「结构目录 + 首尾摘录 + 按需翻阅工具指引」。
 * 2. 历史消息瘦身：最近 4 条（2 轮对话）保持 100% 原文；更早的历史轮次若单条超过
 *    2,400 字（例如之前贴过的长正文/长资料），自动折叠中间部分，只留开头 1,400 字
 *    与结尾 600 字，防止每次续聊重复序列化巨型请求体并挤占模型上下文。
 */

export const ATTACHMENT_INLINE_MAX_CHARS = 30_000;
export const ATTACHMENT_INLINE_TOTAL_MAX_CHARS = 50_000;

export const HISTORY_RECENT_FULL_MESSAGES = 4;
export const HISTORY_OLD_MESSAGE_MAX_CHARS = 2_400;
export const HISTORY_OLD_MESSAGE_HEAD_CHARS = 1_400;
export const HISTORY_OLD_MESSAGE_TAIL_CHARS = 600;

/** 判断单条文本附件是否应走后端无损托管（而不是硬塞/硬截断） */
export function shouldOffloadAttachment(rawLength: number, inlineRemaining: number): boolean {
  return rawLength > ATTACHMENT_INLINE_MAX_CHARS || rawLength > inlineRemaining;
}

/** 折叠单条早期超长历史消息，避免续聊时重复传输巨型旧文本 */
export function slimHistoryMessageContent(text: string): string {
  const s = String(text || '');
  if (s.length <= HISTORY_OLD_MESSAGE_MAX_CHARS) return s;
  const head = s.slice(0, HISTORY_OLD_MESSAGE_HEAD_CHARS).trimEnd();
  const tail = s.slice(-HISTORY_OLD_MESSAGE_TAIL_CHARS).trimStart();
  const omitted = s.length - HISTORY_OLD_MESSAGE_HEAD_CHARS - HISTORY_OLD_MESSAGE_TAIL_CHARS;
  return `${head}\n\n…（历史长文已自动折叠约 ${omitted.toLocaleString()} 字，原长 ${s.length.toLocaleString()} 字；如需核对请说明）…\n\n${tail}`;
}

/** 对发送给后端的历史消息数组做瘦身：保留最近 2 轮完整，折叠更早的巨型文本 */
export function slimHistoryEntry(
  content: string,
  indexFromStart: number,
  totalMessages: number,
): string {
  const distanceFromEnd = totalMessages - 1 - indexFromStart;
  if (distanceFromEnd < HISTORY_RECENT_FULL_MESSAGES) {
    return content;
  }
  return slimHistoryMessageContent(content);
}
