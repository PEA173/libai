/**
 * sessionTitle —— 会话标题的「谁说了算」与「什么时候自动生成」
 *
 * 用户原话：「把这个 ai 摘要按钮删掉，但是这个功能改为自动为当前对话生成对话摘要
 * 标题，这样在对话列表中可以直接看到」。
 *
 * 所以标题有三层来源，优先级从高到低，规则只写在本文件：
 *   1. 用户手动重命名（titleManual=true）——**永不被自动覆盖**；
 *   2. AI 自动生成的摘要标题（summaryTitle）——概括"这段对话在干什么"；
 *   3. 首条消息截断（chatSessionModel.deriveChatTitle）——生成失败/超时/还没生成时的兜底，
 *      也就是 T-349 之前的现状行为。兜底不弹窗、不报错、不占位。
 *
 * 为什么不放在组件里：全局面板 7000 行，判定散在 JSX 里就只能靠人眼看；
 * 独立成纯函数后，「第一轮生成一次 / 每 4 条刷新一次 / 手动改名后不再覆盖」
 * 三条都能直接断言（见 __tests__/t349.sessionTitle.test.tsx）。
 */
import { deriveChatTitle } from './chatSessionModel';

/** 摘要标题最多几个字（与后端 SUMMARY_TITLE_MAX_CHARS 同一口径，超了直接截断） */
export const SUMMARY_TITLE_MAX_CHARS = 20;

/** 每新增这么多条消息就刷新一次标题（第一轮之后；常量集中在这里，方便调） */
export const SUMMARY_REFRESH_EVERY = 4;

/** 判定与写入只关心这几个字段，不要求完整 ChatSession（便于单测与跨面板复用） */
export interface SummarizableMessage {
  role?: string;
  content?: string;
  display?: string;
  status?: 'sending' | 'streaming' | 'tool-running' | 'done' | 'error' | 'interrupted';
}

export interface SummarizableSession {
  messages?: SummarizableMessage[];
  /** AI 自动生成的摘要标题 */
  summaryTitle?: string;
  /** 上次生成标题时会话里有多少条"能当素材"的消息（0/undefined = 还没生成过） */
  summaryMessageCount?: number;
  /** 用户手动重命名过：此后不再自动覆盖 */
  titleManual?: boolean;
}

/** 能当素材的消息数：有正文的 user/assistant（失败的助手回复不进素材，也不算进度） */
export function countableMessages(messages: SummarizableMessage[] | undefined): number {
  return (messages || []).filter(
    (m) => (m?.role === 'user' || m?.role === 'assistant') && (m?.content || '').trim() !== '' && m?.status !== 'error',
  ).length;
}

/** 第一轮回答是否已经成功结束：至少一条不是 error 的助手正文 */
export function hasSuccessfulAssistantTurn(messages: SummarizableMessage[] | undefined): boolean {
  return (messages || []).some(
    (m) => m?.role === 'assistant' && m?.status !== 'error' && (m?.content || '').trim() !== '',
  );
}

/**
 * 这一刻要不要（重新）生成摘要标题。
 *
 * - 手动重命名过 ⇒ 不生成（只有用户主动"重新生成标题"才更新，那条走 force）；
 * - 还没有成功的助手回答 ⇒ 不生成（第一轮回答成功结束才生成第一次）；
 * - 还没有摘要标题 ⇒ 生成（第一次）；
 * - 已有摘要标题且距上次生成新增 ≥ SUMMARY_REFRESH_EVERY 条 ⇒ 刷新。
 */
export function shouldGenerateSummaryTitle(session: SummarizableSession | null | undefined): boolean {
  if (!session) return false;
  if (session.titleManual) return false;
  if (!hasSuccessfulAssistantTurn(session.messages)) return false;
  if (!(session.summaryTitle || '').trim()) return true;
  const grown = countableMessages(session.messages) - (session.summaryMessageCount ?? 0);
  return grown >= SUMMARY_REFRESH_EVERY;
}

/**
 * 把模型输出压成一行标题：取第一行、剥掉「标题：」前缀与引号/书名号、去句末标点、
 * 超过 SUMMARY_TITLE_MAX_CHARS 直接截断（不补省略号 —— 列表那边用 CSS 省略）。
 * 返回空串 = 不可用（调用方保持兜底标题，不写入半截垃圾）。
 */
export function normalizeSummaryTitle(raw: string, limit: number = SUMMARY_TITLE_MAX_CHARS): string {
  const first = (raw || '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line.length > 0) || '';
  // 装饰与句末标点会互相挡着（“……”），交替剥两轮就干净了 —— 只剥一轮会留下半个引号
  let stripped = first.replace(/^(?:标题|对话标题|摘要标题)\s*[:：]\s*/, '');
  for (let round = 0; round < 2; round += 1) {
    stripped = stripped
      .replace(/^[\s"'“”‘’《》【】\[\]()（）]+/, '')
      .replace(/[\s"'“”‘’《》【】\[\]()（）]+$/, '')
      .replace(/[。．.！!？?，,、；;：:…]+$/, '');
  }
  stripped = stripped.trim();
  // 按码点截断：中文与 emoji 都算 1 个字，不会切出半个代理对
  const chars = Array.from(stripped);
  return (chars.length > limit ? chars.slice(0, limit).join('') : stripped).trim();
}

/** 列表主行显示什么：手动 > 自动摘要 > 首条消息截断（兜底，也就是 T-349 之前的现状） */
export function sessionDisplayTitle(session: {
  title?: string;
  titleManual?: boolean;
  summaryTitle?: string;
  messages?: SummarizableMessage[];
} | null | undefined): string {
  if (!session) return '新对话';
  const manual = (session.title || '').trim();
  if (session.titleManual && manual) return manual;
  const summary = (session.summaryTitle || '').trim();
  if (summary) return summary;
  return manual || deriveChatTitle(session.messages || []) || '新对话';
}

/** 写入自动标题时打在会话上的字段（title 不动：手动标题优先，靠 titleManual 决定谁显示） */
export interface SummaryPatch {
  summaryTitle: string;
  summaryUpdatedAt: string;
  summaryMessageCount: number;
}

/**
 * 算出一条会话被自动标题"改写"后的样子；返回 null = 不该改（手动重命名过的会话）。
 * 不加 force 时，调用方应先用 shouldGenerateSummaryTitle 判定。
 */
export function withSummaryTitle<T extends SummarizableSession & { titleManual?: boolean }>(
  session: T,
  title: string,
  at: string,
  messageCount: number,
  force = false,
): (T & SummaryPatch) | null {
  const clean = normalizeSummaryTitle(title);
  if (!clean) return null;
  if (session.titleManual && !force) return null;
  return {
    ...session,
    summaryTitle: clean,
    summaryUpdatedAt: at,
    summaryMessageCount: messageCount,
    // 用户主动"重新生成标题"后回到自动模式（否则下一次刷新又被自己锁死）
    titleManual: force ? false : session.titleManual,
  };
}

/** 用户手动重命名：写入 title 并打上 titleManual，此后自动标题不再覆盖它 */
export function withManualTitle<T extends { title?: string }>(
  session: T,
  title: string,
): (T & { title: string; titleManual: boolean }) {
  const clean = (title || '').trim().slice(0, SUMMARY_TITLE_MAX_CHARS * 2);
  return { ...session, title: clean, titleManual: true };
}
