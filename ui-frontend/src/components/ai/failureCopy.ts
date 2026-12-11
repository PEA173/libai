/**
 * 一轮失败时界面到底说什么（T-459）。
 *
 * 病（用户反复报的头号问题）：工具调完之后这一轮失败，正文里只有一句
 * 「请求失败，未产生回复」——没有原因、没有下一步，用户只能反复重问。
 *
 * 为什么会这样：后端每一轮失败都会给一句中性人话（/api/ai/chat/stream 的
 * error 帧 content / suggestion，见 backend/app/api/ai.py 的 _FAILURE_USER_MESSAGES），
 * 但面板拿到后一律交给 classifyAIError 重新归因 —— 后端那句被丢掉，
 * 只剩一句英文/状态码推出来的罐头文案，再叠上硬编码的红框。
 *
 * 这里只做一件事：**优先用后端自己给的那句原因**，其次才用本地归因；
 * 并且一律补一句「下一步做什么」。界面永不只剩「未产生回复」。
 */

import type { AIErrorKind } from '@/utils/aiErrorHandler';

/** 失败正文的固定开头（验收与测试都认这一句）。 */
export const FAILURE_HEADLINE_PREFIX = '这一轮失败了';

/**
 * 从后端给的错误文本里取"原因那一句"。
 *
 * 后端给的是中文人话（"这个模型服务已经不能用了" / "这一步没能执行：工具调用没有通过检查"…）；
 * 传输层失败给的是英文（Failed to fetch / HTTP 500）。两种都要留下痕迹，但只需一句。
 */
export function pickFailureReason(rawText: string | undefined | null): string {
  const text = String(rawText ?? '').trim();
  if (!text) return '';
  // 只取第一段：后端偶尔带整段建议，接在下面会重复
  const first = text.split(/\r?\n/).find((line) => line.trim().length > 0) ?? '';
  return first.trim().slice(0, 160);
}

/** 按失败类型给一句"下一步"（都是用户能动手的事，不提内部名字与状态码）。 */
const NEXT_STEP: Record<string, string> = {
  backendDown: '确认后端已经启动，再发一次',
  rateLimited: '等一两分钟再发；若仍提示额度用尽，就换一个有额度的模型',
  unavailable: '稍等一两分钟再发一次；连续出现就换一个模型',
  timeout: '再发一次；连续超时就换一个模型',
  auth: '去「AI 工具箱 → 模型配置」换一个连接信息正确的模型',
  billing: '换一个还有额度的模型',
  badEndpoint: '换一个模型再试',
  serverError: '稍后再试；连续出现就换一个模型',
  dns: '检查网络或代理后再试',
  connect: '检查网络或代理后再试',
  oom: '关掉占显存的程序，或换一个更小的模型',
  unknown: '再发一次；反复出现就换一个模型',
};

/** 后端 reason_kind → 下一步（认不出来就用本地归因那一句）。 */
const NEXT_STEP_BY_KIND: Record<string, string> = {
  tool_denied: '把要改的文件放进当前工作区，或去权限设置里放开这一档',
  resident_error: '再发一次；反复出现就换一个模型',
  all_models_failed: '去「AI 工具箱 → 模型配置」检查这几条模型',
  empty_reply: '再发一次；反复出现就换一个模型',
  rate_limited: '等一两分钟再发；若提示当日额度用尽，就换一个有额度的模型',
  quota_exceeded: '换一个有额度的模型，或给对应账户充值',
  invalid_key: '去模型设置重新填写密钥，或换一个可用模型',
  config_error: '去模型设置检查接口地址、模型 ID 与密钥',
  model_unavailable: '换一个当前可用的模型',
  selected_model_unavailable: '在模型切换器里选一个可用模型',
  invalid_model: '去模型设置改选一个该账号可用的模型',
  upstream_server: '稍后再试；连续出现就换一个模型',
  network: '检查网络、后端与代理后再试',
  timeout: '再发一次；连续超时就换一个模型',
  empty_prompt: '补充一点内容再发',
  capability_gap: '换一个支持当前任务能力的模型',
};

export function nextStepFor(kind?: string | AIErrorKind | null): string {
  const key = String(kind ?? '');
  return NEXT_STEP_BY_KIND[key] || NEXT_STEP[key] || NEXT_STEP.unknown;
}

/** 认不出来的失败至少要说的那一句（不许沉默）。 */
const UNKNOWN_REASON = '没有拿到模型的回答';

/** 这条失败的正文是不是已经由本模块生成过（避免重复叠红框里的同一句话）。 */
export function hasFailureHeadline(content: string | undefined | null): boolean {
  return String(content ?? '').trimStart().startsWith(FAILURE_HEADLINE_PREFIX);
}

/* ---------- 具体原因 / 尝试记录（用户要知道“到底卡在哪”，不是只有“不可用”） ---------- */

export interface FailureAttemptLike {
  provider?: string;
  model_id?: string;
  model?: string;
  kind?: string;
  status?: string;
  reason?: string;
}

export interface FailureInfo {
  /** 一句人话原因，如「模型服务暂时不可用」 */
  reason: string;
  /** 一句可执行的下一步 */
  nextStep: string;
  /** 完整失败文案（落库 / 复制 / 旧入口兼容） */
  text: string;
  /** 比 reason 更具体的解释；没有额外信息时为空 */
  detail?: string;
  /** 脱敏后的服务方原始原因，仅放在「查看原始错误信息」里 */
  raw?: string;
  reasonKind?: string;
  attempts?: FailureAttemptLike[];
}

const KIND_CN: Record<string, string> = {
  rate_limited: '请求被限流或当日额度已用尽',
  rateLimited: '请求被限流或当日额度已用尽',
  quota_exceeded: '账户额度/配额不足',
  billing: '账户余额或配额不足',
  invalid_key: '密钥无效或没有访问权限',
  auth: '密钥无效或没有访问权限',
  config_error: '模型连接信息不正确',
  model_unavailable: '所选模型当前不可用',
  selected_model_unavailable: '所选模型当前不可用',
  upstream_server: '模型服务端异常',
  unavailable: '模型服务暂时不可用',
  invalid_model: '模型名不存在或当前账号无权使用',
  badEndpoint: '模型接口地址或模型 ID 有误',
  timeout: '模型响应超时',
  network: '网络连接异常',
  connect: '无法连接模型服务',
  dns: '域名解析异常',
  backendDown: '本地后端未启动或连接中断',
  empty_reply: '模型没有返回正文',
  resident_error: '模型执行中途异常',
  tool_denied: '工具操作没有通过权限检查',
  all_models_failed: '候选模型都没有调用成功',
  context_length: '本轮上下文超过模型上限',
};

/** 把服务方常见英文错误翻译成“具体是什么问题”，不直接把英文栈贴给用户。 */
export function specificFailureExplanation(rawText: string): string {
  const raw = String(rawText || '');
  const m = raw.toLowerCase();
  if (!m.trim()) return '';
  if (/daily usage limit|group_daily_usage_limit|daily quota|今日额度|当天额度|当日.*(?:用尽|上限)/.test(m)) {
    return '当前模型今天的调用额度已用尽，服务方拒绝继续生成；额度恢复或换一个有额度的模型即可。';
  }
  if (/insufficient_quota|quota exceeded|insufficient balance|payment required|欠费|余额不足|额度不足/.test(m)) {
    return '模型账户余额或可用配额不足，需要充值、换密钥对应的账户，或换一个模型。';
  }
  if (/context length|maximum context|context window|too many tokens|prompt is too long/.test(m)) {
    return '本轮送给模型的内容超过了它支持的上下文长度，需要缩短引用内容或换一个上下文更大的模型。';
  }
  if (/invalid api key|incorrect api key|unauthorized|invalid token|authentication failed|\b401\b|\b403\b/.test(m)) {
    return '模型服务拒绝了这次访问：密钥无效、已过期，或该账号没有这个模型的权限。';
  }
  if (/model not found|does not exist|invalid model|no such model|\b404\b/.test(m)) {
    return '所选模型名不存在、已下线，或当前账号无权使用；需要在模型配置里改选一个可用模型。';
  }
  if (/rate limit|too many requests|\b429\b|限频|请求过于频繁/.test(m)) {
    return '模型服务正在限流：可能是短时间请求太多，也可能是账户额度已经用完。';
  }
  if (/content_filter|safety policy|moderation|refused by the safety/.test(m)) {
    return '模型服务方的安全策略拒绝了这次请求；可以调整表达或换一个模型再试。';
  }
  if (/timed out|timeout|deadline exceeded|超时/.test(m)) {
    return '模型在限定时间内没有返回结果；长任务也可能是中途断线，而不是模型没有能力回答。';
  }
  if (/failed to fetch|network error|connection refused|econnrefused|getaddrinfo|dns|connection reset|连接失败|网络/.test(m)) {
    return '请求没有稳定到达模型服务：请检查本地后端、网络或代理是否正常。';
  }
  if (/spawn|nonzero exit|process exited|exit code|内核.*(?:退出|异常)/.test(m)) {
    return '模型执行进程中途退出，通常与本机运行环境或上游连接有关；可以重试，连续出现时换模型。';
  }
  if (/empty reply|empty response|no content|没有返回内容/.test(m)) {
    return '模型这一轮没有产出正文（可能只执行了工具或被中途截断）。';
  }
  return '';
}

/** 脱敏后保留一小段原始原因，供“查看原始错误信息 / 复制诊断”使用。 */
export function sanitizeFailureRaw(rawText: string): string {
  return String(rawText || '')
    .replace(/sk-[A-Za-z0-9_-]{6,}/g, 'sk-***')
    .replace(/((?:api[_-]?key|authorization|bearer|token)\s*[:=]\s*)\S+/gi, '$1***')
    .replace(/([?&](?:api[_-]?key|apikey|key|token|access_token)=)[^&\s]+/gi, '$1***')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 800);
}

function attemptModelName(a: FailureAttemptLike): string {
  return String(a.model_id || a.model || a.provider || '').trim();
}

function attemptKindCn(a: FailureAttemptLike): string {
  const key = String(a.kind || '');
  if (KIND_CN[key]) return KIND_CN[key];
  const specific = specificFailureExplanation(String(a.reason || ''));
  if (specific) return specific.split('；')[0].replace(/。$/, '');
  return KIND_CN[String(a.status || '')] || '调用失败';
}

/** 候选链摘要：让用户知道是不是“所有模型都试过”，以及各自卡在哪。 */
export function summarizeFailureAttempts(attempts: FailureAttemptLike[] | undefined): string {
  const list = Array.isArray(attempts) ? attempts.filter((a) => a && typeof a === 'object') : [];
  if (list.length <= 1) return '';
  const parts = list.slice(0, 4).map((a) => {
    const name = attemptModelName(a) || '未命名模型';
    return `${name}（${attemptKindCn(a)}）`;
  });
  const more = list.length > 4 ? ` 等 ${list.length} 个` : '';
  return `本轮已尝试 ${list.length} 个模型：${parts.join('、')}${more}。`;
}

function normalizeAdvice(text: string): string {
  return text.replace(/[\s，,。；;：:！!？?]/g, '');
}

/**
 * 去掉原因里与“下一步”重复的建议尾巴。
 * 例：原因「服务不可用，请稍后再试」+ 下一步「稍后再试」
 *     → 原因只留「服务不可用」，界面不再出现两次“稍后再试”。
 */
function stripDuplicatedAdvice(reason: string, nextStep: string): string {
  let out = reason.trim();
  const next = normalizeAdvice(nextStep);
  if (!next) return out;
  const clauses = out.split(/(?=[，,])/).map((s) => s.trim()).filter(Boolean);
  while (clauses.length > 1) {
    const last = clauses[clauses.length - 1].replace(/^[，,\s]+/, '');
    const normLast = normalizeAdvice(last);
    const adviceLike = /(?:稍后|等一|明天|额度恢复|换一个|换个|重试|再试|检查|去模型)/.test(last);
    if (!adviceLike) break;
    // nextStep 由后端 suggestion / 本地映射单独展示，原因句尾的建议无论措辞是否完全相同
    // 都不再重复（“请稍后再试” vs “稍等一两分钟再发一次”）。
    const genericRetryAdvice = /^(?:请|建议)?(?:稍后|稍等|过一会儿|明天|换一个|换个|重试|再试|检查|去模型)/.test(last)
      || next.includes(normLast)
      || normLast.includes(next)
      || (normLast.length <= 6 && next.includes(normLast));
    if (genericRetryAdvice) {
      clauses.pop();
      continue;
    }
    break;
  }
  out = clauses.join('').replace(/[，,]\s*$/, '');
  // 连续重复的同一句建议（“稍后再试，稍后再试”）只保留一次。
  out = out.replace(/([^，,。]{2,20})[，,]\s*\1(?=[，,。]|$)/g, '$1');
  return out;
}

/**
 * 失败消息如何处理“已生成正文”的唯一口径：
 * - 模型真实正文（含时间线里的 text 段）原样保留；
 * - 旧版本写进 content 的失败文案不算模型正文，必须剔除；
 * - 传输层完全没输出时返回空串，由失败卡单独说明。
 */
export function preservePartialAssistantText(input: {
  content?: string;
  timeline?: ReadonlyArray<{ kind?: string; text?: string } | null>;
}): string {
  const content = String(input?.content || '');
  if (content.trim() && !hasFailureHeadline(content) && !isLegacyFailureText(content)) {
    return content;
  }
  const fromTimeline = Array.isArray(input?.timeline)
    ? input.timeline
      .filter((it): it is { kind: 'text'; text: string } => Boolean(it) && it?.kind === 'text')
      .map((it) => String(it.text || ''))
      .join('\n\n')
      .trim()
    : '';
  if (fromTimeline && !hasFailureHeadline(fromTimeline)) return fromTimeline;
  return '';
}

function isLegacyFailureText(content: string): boolean {
  const t = content.trim();
  return t === 'AI 服务不可用，请检查模型配置或重试'
    || /^(?:⚠️\s*)?(?:Failed to fetch|Network Error|timeout of \d+ms exceeded|Request failed with status code \d+)\s*$/i.test(t);
}

export function buildFailureInfo(
  reason: string,
  kind?: string | null,
  options?: {
    suggestion?: string;
    rawReason?: string;
    attempts?: FailureAttemptLike[];
  },
): FailureInfo {
  const rawReason = String(options?.rawReason || '').trim();
  const resolvedKind = String(kind || '');
  const suggestion = pickFailureReason(options?.suggestion);
  const nextStep = suggestion || nextStepFor(resolvedKind);
  const rawWhy = pickFailureReason(reason) || KIND_CN[resolvedKind] || UNKNOWN_REASON;
  const why = stripDuplicatedAdvice(rawWhy, nextStep) || UNKNOWN_REASON;
  const specific = specificFailureExplanation(rawReason);
  const attempts = Array.isArray(options?.attempts) ? options?.attempts : undefined;
  const attemptSummary = summarizeFailureAttempts(attempts);
  const detailParts: string[] = [];
  if (specific && normalizeAdvice(specific).slice(0, 24) !== normalizeAdvice(why).slice(0, 24)) {
    detailParts.push(specific);
  }
  if (attemptSummary) detailParts.push(attemptSummary);
  const raw = sanitizeFailureRaw(rawReason);
  // 只保留排查需要的字段：base_url / source / 耗时等不写入本地会话，避免把带 query 密钥的地址落盘。
  const safeAttempts = (attempts || []).map((a) => ({
    provider: String(a.provider || ''),
    model_id: String(a.model_id || a.model || ''),
    kind: String(a.kind || ''),
    status: String(a.status || ''),
    reason: sanitizeFailureRaw(String(a.reason || '')),
  }));
  return {
    reason: why,
    nextStep,
    text: `${FAILURE_HEADLINE_PREFIX}：${why}\n\n下一步：${nextStep}`,
    ...(detailParts.length > 0 ? { detail: detailParts.join('\n') } : {}),
    ...(raw ? { raw } : {}),
    ...(resolvedKind ? { reasonKind: resolvedKind } : {}),
    ...(safeAttempts.length > 0 ? { attempts: safeAttempts } : {}),
  };
}

/**
 * 失败正文：一句"这一轮失败了：<原因>" + 一句"下一步：<做什么>"。
 *
 * @param reason 后端原话（优先）或本地归因的短句
 * @param kind   reason_kind（后端）或 AIErrorKind（本地）
 * @param suggestion 后端单独给出的“下一步”；缺省时按 kind 本地生成
 */
export function buildFailureText(
  reason: string,
  kind?: string | null,
  suggestion?: string,
): string {
  return buildFailureInfo(reason, kind, { suggestion }).text;
}
