/**
 * T-458：本会话用量统计（纯函数，喂给头部「统计」按钮的弹层）。
 *
 * 口径纪律（与 TokenUsagePanel / 轨迹用量一致）：
 *   · 只用**已经采集到的真数**：usage（后端 API usage）与 turnElapsedSecs（done 事件的 elapsed_s）、
 *     usage.ttftMs（后端 metrics 实测首 token 延迟）；
 *   · 没采到就**不编**：对应字段返回 undefined / null，界面整行不渲染，
 *     绝不用字符数估 token（那是另一套估算，不能冒充实耗）。
 */

export interface UsageLikeMessage {
  role?: string;
  status?: string;
  usage?: {
    promptTokens?: number;
    completionTokens?: number;
    cachedTokens?: number;
    totalTokens?: number;
    llmCalls?: number;
    ttftMs?: number;
  };
  turnElapsedSecs?: number;
}

export interface SessionUsageStats {
  /** 已完成的助手轮次（status==='done' 的 assistant 消息） */
  rounds: number;
  /** 用户发言条数 */
  userTurns: number;
  /** 是否采集到真实 token 用量 */
  hasUsage: boolean;
  promptTokens?: number;
  completionTokens?: number;
  totalTokens?: number;
  /** 平均首字延迟（ms）：没有一条采到 ttftMs 就是 null */
  avgTtftMs?: number | null;
  /** 平均单轮用时（秒）：没有一条带 turnElapsedSecs 就是 null */
  avgTurnSecs?: number | null;
  /** 采到首字延迟的轮次数（决定要不要显示这一行） */
  ttftSamples: number;
}

const num = (v: unknown): number | undefined =>
  typeof v === 'number' && Number.isFinite(v) ? v : undefined;

function average(values: number[]): number | null {
  if (values.length === 0) return null;
  const sum = values.reduce((a, b) => a + b, 0);
  return Math.round(sum / values.length);
}

export function sessionUsageStats(messages: readonly UsageLikeMessage[] | null | undefined): SessionUsageStats {
  const list = Array.isArray(messages) ? messages : [];
  const assistants = list.filter((m) => m && m.role === 'assistant');
  const rounds = assistants.filter((m) => m.status === 'done').length;
  const userTurns = list.filter((m) => m && m.role === 'user').length;

  let promptTokens = 0;
  let completionTokens = 0;
  let totalTokens = 0;
  let usageSamples = 0;
  const ttftSamples: number[] = [];
  const turnSecs: number[] = [];

  for (const m of assistants) {
    const u = m?.usage;
    const total = num(u?.totalTokens);
    if (total !== undefined && total > 0) {
      usageSamples += 1;
      promptTokens += num(u?.promptTokens) ?? 0;
      completionTokens += num(u?.completionTokens) ?? 0;
      totalTokens += total;
    }
    const ttft = num(u?.ttftMs);
    if (ttft !== undefined && ttft > 0) ttftSamples.push(ttft);
    const secs = num(m?.turnElapsedSecs);
    if (secs !== undefined && secs > 0) turnSecs.push(secs);
  }

  return {
    rounds,
    userTurns,
    hasUsage: usageSamples > 0,
    promptTokens: usageSamples > 0 ? promptTokens : undefined,
    completionTokens: usageSamples > 0 ? completionTokens : undefined,
    totalTokens: usageSamples > 0 ? totalTokens : undefined,
    avgTtftMs: average(ttftSamples),
    avgTurnSecs: average(turnSecs),
    ttftSamples: ttftSamples.length,
  };
}
