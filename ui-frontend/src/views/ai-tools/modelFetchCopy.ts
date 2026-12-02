/**
 * T-371：「获取可用模型」失败原因 → 界面文案（唯一映射点）。
 *
 * 后端 POST /api/ai/models/fetch-remote 失败时回 data.reason ∈
 * auth / unsupported / network / empty / other；界面只认这五个词，
 * 不解析 message、不回显上游原文 / URL / 状态码（那些进后端日志）。
 */
import {
  MODEL_FETCH_EMPTY,
  MODEL_FETCH_FAILED,
  MODEL_FETCH_KEY_INVALID,
  MODEL_FETCH_NETWORK,
  MODEL_FETCH_UNSUPPORTED,
} from '@/design-system/copy/plainCopy';

export type ModelFetchReason = 'auth' | 'unsupported' | 'network' | 'empty' | 'other';

export const MODEL_FETCH_REASON_COPY: Record<ModelFetchReason, string> = {
  auth: MODEL_FETCH_KEY_INVALID,
  unsupported: MODEL_FETCH_UNSUPPORTED,
  network: MODEL_FETCH_NETWORK,
  empty: MODEL_FETCH_EMPTY,
  other: MODEL_FETCH_FAILED,
};

/** reason（任意来源，可能是 undefined / 脏值）→ 一句中性人话；认不出就兜底。 */
export function modelFetchFailureCopy(reason?: unknown): string {
  const key = typeof reason === 'string' ? reason.trim().toLowerCase() : '';
  return MODEL_FETCH_REASON_COPY[key as ModelFetchReason] ?? MODEL_FETCH_FAILED;
}
