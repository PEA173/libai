/**
 * T-451 · 封面生成失败「卡在哪一步」的读法（只读标记，不猜业务）。
 *
 * 后端 cover.py 在失败响应头里给 X-Cover-Failure-Kind（机器可判），正文始终只有
 * 一句中性人话。本模块只做两件事：把标记取出来 / 拿不到时按状态码给最保守的归类。
 * 拿到标记之后翻译成人话的事归 plainCopy.coverFailureCopy —— 一处口径，不许分叉。
 */

/** 响应头里那个标记（大小写都认：代理/中间层可能改写） */
export const COVER_FAILURE_KIND_HEADER = 'x-cover-failure-kind';

/**
 * 从一次失败的请求里读出「哪一步不行」。
 * 读不到标记就只按状态码归类（400 参数 / 404 模型不在 / 其余当服务侧失败），
 * **绝不猜具体步骤** —— 猜错就是把用户引到错误的下一步。
 */
export function coverFailureKindFromError(err: unknown): string {
  const resp = (err as { response?: { headers?: Record<string, unknown>; status?: number } } | null)?.response;
  const headers = resp?.headers || {};
  const raw = headers[COVER_FAILURE_KIND_HEADER] ?? headers['X-Cover-Failure-Kind'] ?? '';
  const kind = String(raw || '').trim();
  if (kind) return kind;
  const status = Number(resp?.status);
  if (status === 404) return 'image_model_missing';
  if (status === 400) return 'request_invalid';
  return 'upstream_failed';
}
