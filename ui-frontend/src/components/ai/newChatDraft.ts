/**
 * newChatDraft —— 「新建对话」的占位态规则（T-229）
 *
 * 用户原话：「我点击新对话后为什么对话列表记录面板中没有？」
 *
 * 事实：老逻辑点「新建对话」只是把**当前**会话归档，然后开一个空会话；
 * 空会话在发出第一条消息前不落库、也不进列表 ⇒ 列表里一条新记录都没有，
 * 用户只能认为"点了没反应"。
 *
 * 所以占位必须满足四件事，本文件只装这四件事的规则（不含渲染、不含存储）：
 *  1. 点一下就有一条占位（id + 时间），列表立刻看得见；
 *  2. 连点复用同一条 —— 空会话堆在列表里是垃圾数据，不是"更多对话"；
 *  3. 首条消息来时用占位的 id 当会话 id：列表那一条**原地**转正，
 *     标题照旧由 chatSessionModel.deriveChatTitle 从首条消息派生；
 *  4. 占位**只活在前端内存**里：不写 saveSessions、不写线程表。
 *     于是刷新后未开始的占位自然消失，而已开始的会话一条不少（它们本来就在库里）。
 */
import { deriveChatTitle } from './chatSessionModel';

/** 占位 id 前缀：列表/测试/日志能一眼认出"这条还没落库" */
export const NEW_CHAT_DRAFT_PREFIX = 'draft_';

export interface NewChatDraft {
  id: string;
  /** 占位出现在列表里的时间（列表要显示时间，否则看起来像坏行） */
  createdAt: string;
}

export function createNewChatDraft(makeId: () => string, now: string): NewChatDraft {
  return { id: `${NEW_CHAT_DRAFT_PREFIX}${makeId()}`, createdAt: now };
}

export function isNewChatDraftId(id: string | null | undefined): boolean {
  return typeof id === 'string' && id.startsWith(NEW_CHAT_DRAFT_PREFIX);
}

export interface NextNewChatDraftInput {
  /** 当前占位（没有就是 null） */
  current: NewChatDraft | null;
  /** 点按钮这一刻，窗口里是否已经有消息 */
  hasMessages: boolean;
  /** 点按钮这一刻，当前会话 id（null = 还没有落库会话） */
  currentSessionId: string | null;
  now: string;
  makeId: () => string;
}

/**
 * 点「新建对话」后应该用哪个占位。
 *
 * 复用条件必须三条同时成立：已经有占位、窗口里还没消息、也还没有落库会话。
 * 缺一条就会出错：
 *  - 不看「还没消息」→ 用户说完一轮再点新建，会顶掉刚归档的那条；
 *  - 不看 currentSessionId → 首条消息已经把占位转正了，再点会拿到一个
 *    早已落库的 id，等于把新对话写进旧会话里。
 */
export function nextNewChatDraft({
  current,
  hasMessages,
  currentSessionId,
  now,
  makeId,
}: NextNewChatDraftInput): NewChatDraft {
  const reusable = current != null && !hasMessages && currentSessionId == null;
  if (reusable) return current;
  return createNewChatDraft(makeId, now);
}

/**
 * 占位行此刻该不该画在列表里。
 * 一旦有消息（说明首条消息已经落库为真实会话）就不再画替身，
 * 否则列表里会出现"占位 + 真身"两条描述同一段对话。
 */
export function isDraftPending(
  draft: NewChatDraft | null,
  state: { hasMessages: boolean; currentSessionId: string | null },
): draft is NewChatDraft {
  if (!draft) return false;
  if (state.hasMessages) return false;
  return state.currentSessionId == null;
}

/** 首条消息落库时用哪个会话 id：有占位就用它的 id，让列表那一条原地转正 */
export function newChatSessionId(
  draft: NewChatDraft | null,
  currentSessionId: string | null,
  makeId: () => string,
): string {
  return currentSessionId || draft?.id || makeId();
}

/** 转正后的标题：与三个面板共用同一条规则（chatSessionModel.deriveChatTitle） */
export function draftSessionTitle(messages: Array<{ role?: string; content?: string; display?: string }>): string {
  return deriveChatTitle(messages);
}
