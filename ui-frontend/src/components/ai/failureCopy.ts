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
  rateLimited: '等一分钟再发一次',
  unavailable: '稍等一两分钟再发一次',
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
};

export function nextStepFor(kind?: string | AIErrorKind | null): string {
  const key = String(kind ?? '');
  return NEXT_STEP_BY_KIND[key] || NEXT_STEP[key] || NEXT_STEP.unknown;
}

/** 认不出来的失败至少要说的那一句（不许沉默）。 */
const UNKNOWN_REASON = '没有拿到模型的回答';

/**
 * 失败正文：一句"这一轮失败了：<原因>" + 一句"下一步：<做什么>"。
 *
 * @param reason 后端原话（优先）或本地归因的短句
 * @param kind   reason_kind（后端）或 AIErrorKind（本地）
 */
export function buildFailureText(reason: string, kind?: string | null): string {
  const why = pickFailureReason(reason) || UNKNOWN_REASON;
  return `${FAILURE_HEADLINE_PREFIX}：${why}\n\n下一步：${nextStepFor(kind)}`;
}

/** 这条失败的正文是不是已经由本模块生成过（避免重复叠红框里的同一句话）。 */
export function hasFailureHeadline(content: string | undefined | null): boolean {
  return String(content ?? '').trimStart().startsWith(FAILURE_HEADLINE_PREFIX);
}
