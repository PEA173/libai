/**
 * T-390：答复里出现了「本轮根本没有任何工具调用」却声称做过事的字样。
 *
 * 实测证据（用户复核）：内核这一轮 /api/agent/audit/stats total=0（零工具调用），
 * 回答里却写 `[来源](https://web.search.results)`、
 * 「打开 http://127.0.0.1:5200 标题：梨最好食小说创作软件主界面」（标题是编的）。
 *
 * 判据只认两件事：**本轮工具调用数为 0**，且正文里出现链接或
 * 「已打开/已检索/已读取」这类动作声明。判据与后端
 * `dsh_bridge.detect_unverified_claims` 逐条一致（两边同一份规则，
 * 改一处必须改另一处，各自都有单测钉住）。
 *
 * 这里只**标记事实**，不拦截、不改写回答。
 */
export const UNVERIFIED_MIN_CHARS = 8;

const CLAIM_RE = /https?:\/\/|已打开|已检索|已读取|已搜索|已抓取|已访问|已浏览|已查询/;

/**
 * @param content 本条答复的最终正文（已落库的文本）
 * @param hasToolActivity 本轮是否真的调用过工具（后端 hasToolActivity / 消息里的 toolCalls）
 */
export function isUnverifiedClaim(content: string, hasToolActivity: boolean): boolean {
  if (hasToolActivity) return false;
  const text = (content || '').trim();
  // 太短的答复没有「声明」可查（"好"/"收到"这类不该被标记）
  if (text.length < UNVERIFIED_MIN_CHARS) return false;
  return CLAIM_RE.test(text);
}

export interface UnverifiedClaimInput {
  /** 后端 `done.unverified_claims`：给了就是唯一真源（后端与本地同一份规则，但只认后端那份，避免两处结论分叉） */
  backendFlag?: boolean | null;
  /** 后端 `done.tool_calls`：本轮真实工具调用数（后端没给判据时用它当「有没有调工具」） */
  backendToolCalls?: number | null;
  /** 本条答复的最终正文 */
  content: string;
  /** 前端流内统计：本轮是否出现过工具动静（工具进度 / 时间线 / 已落库的工具调用） */
  hasToolActivity: boolean;
}

/**
 * C-13（T-406）：**优先读后端字段，后端没给才回落本地判定**。
 *
 * 为什么要有这个函数：T-390 起后端 `done` 已经带 `unverified_claims` / `tool_calls`，
 * 而前端当时拿不到（api/ai.ts 的 onDone 白名单没透传），组件只好按同一份规则再判一次 ——
 * 两处逻辑必然分叉（后端改了阈值/词表，前端还按老规则报）。
 *
 * 优先级：
 *   ① 后端给了布尔值 ⇒ 原样用它（true 显示提示，false 不显示，前端不再重算）；
 *   ② 后端没给（旧后端 / 非内核链路）⇒ 回落本地规则；此时若后端给了 `tool_calls`，
 *      用这个计数当「有没有调工具」的真源，比前端自己猜更准；
 *   ③ 两者都没有 ⇒ 才用前端流内的 hasToolActivity。
 */
export function resolveUnverifiedClaims(input: UnverifiedClaimInput): boolean {
  if (typeof input.backendFlag === 'boolean') return input.backendFlag;
  const called = typeof input.backendToolCalls === 'number'
    ? input.backendToolCalls > 0
    : input.hasToolActivity;
  return isUnverifiedClaim(input.content, called);
}
