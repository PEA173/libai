/**
 * T-420：诊断面板的「说人话」层。
 *
 * 后端只回答两件事实：`reason`（哪一步失败）与真值字段。
 * 这个文件负责把它们变成用户能行动的三样东西：
 *   1. 一步结论 + 一句下一步（中性文案，见 design-system/copy/plainCopy.ts）；
 *   2. **只有真值的字段才成为一行** —— 拿不到的整行不渲染，绝不显示 "-"，绝不编数字；
 *   3. 一段脱敏后可粘贴给他人排查的纯文本（不含密钥）。
 *
 * 纯函数：不依赖 React，也不发请求。
 */

import {
  DIAG_ADVICE_BY_REASON,
  DIAG_MODEL_MISMATCH,
  DIAG_PROVIDER_VOICE,
  DIAG_ROW_ACTUAL,
  DIAG_ROW_COMPLETION_TOKENS,
  DIAG_ROW_HTTP,
  DIAG_ROW_LATENCY,
  DIAG_ROW_PROMPT_TOKENS,
  DIAG_ROW_PROVIDER,
  DIAG_ROW_REQUESTED,
  DIAG_ROW_REQUEST_ID,
  DIAG_ROW_TOTAL_TOKENS,
  DIAG_STEP_BY_REASON,
  DIAG_UNKNOWN_ADVICE,
  DIAG_UNKNOWN_STEP,
} from '@/design-system/copy/plainCopy';

export interface DiagnosisUsage {
  promptTokens?: number | null;
  completionTokens?: number | null;
  totalTokens?: number | null;
}

/** 后端 /model-config/diagnose 返回的 data 结构（字段缺失即「没有真值」） */
export interface DiagnosisResult {
  status?: string;
  message?: string;
  reason?: string | null;
  reasonLabel?: string | null;
  advice?: string | null;
  provider?: string;
  requestedModel?: string | null;
  actualModel?: string | null;
  requestId?: string | null;
  latencyMs?: number | null;
  httpStatus?: number | null;
  usage?: DiagnosisUsage | null;
  reasoningContent?: string | null;
  responseContent?: string | null;
  errorDetail?: string | null;
  providerMessage?: string | null;
  rawResponse?: string | null;
  diagnostics?: unknown;
}

export interface DiagnosisRow {
  key: string;
  label: string;
  value: string;
  /** 只在「实际模型与请求不一致」这一行出现 */
  note?: string;
}

/** 真值判定：0 与 false 算有值，null/undefined/空串/NaN 算没有 */
function hasValue(value: unknown): boolean {
  if (value === null || value === undefined) return false;
  if (typeof value === 'number') return Number.isFinite(value);
  if (typeof value === 'string') return value.trim() !== '';
  return true;
}

/** 哪一步失败（中性一句）。reason 是唯一判据，后端附带文案只用来兜底。 */
export function diagnosisStep(result: DiagnosisResult | null | undefined): string {
  if (!result) return DIAG_UNKNOWN_STEP;
  if (result.status === 'connected') return DIAG_STEP_BY_REASON.ok;
  const reason = result.reason || '';
  return DIAG_STEP_BY_REASON[reason] || result.reasonLabel || DIAG_UNKNOWN_STEP;
}

/** 下一步怎么办（一句可执行）。同理：先按 reason 查本地文案，未知才用后端那句。 */
export function diagnosisAdvice(result: DiagnosisResult | null | undefined): string {
  if (!result) return DIAG_UNKNOWN_ADVICE;
  if (result.status === 'connected') return DIAG_ADVICE_BY_REASON.ok;
  const reason = result.reason || '';
  return DIAG_ADVICE_BY_REASON[reason] || result.advice || DIAG_UNKNOWN_ADVICE;
}

/** 延迟显示：一律给毫秒（小于 1 秒也给 ms，便于和请求日志对齐）。 */
export function formatLatency(ms: number | null | undefined): string {
  if (!hasValue(ms)) return '';
  const value = Math.round(Number(ms));
  return value >= 10000 ? `${(value / 1000).toFixed(1)} s（${value} ms）` : `${value} ms`;
}

/**
 * 真值行：拿不到的一律不产出（调用方因此「整行不渲染」）。
 * providerLabel 由界面传入显示名；没有就退回 provider 代号，再没有就省略整行。
 */
export function diagnosisRows(
  result: DiagnosisResult | null | undefined,
  options: { providerLabel?: string } = {},
): DiagnosisRow[] {
  if (!result) return [];
  const rows: DiagnosisRow[] = [];

  const provider = options.providerLabel || result.provider;
  if (hasValue(provider)) {
    rows.push({ key: 'provider', label: DIAG_ROW_PROVIDER, value: String(provider) });
  }
  if (hasValue(result.requestedModel)) {
    rows.push({ key: 'requestedModel', label: DIAG_ROW_REQUESTED, value: String(result.requestedModel) });
  }
  if (hasValue(result.actualModel)) {
    const mismatch =
      hasValue(result.requestedModel) && result.actualModel !== result.requestedModel;
    rows.push({
      key: 'actualModel',
      label: DIAG_ROW_ACTUAL,
      value: String(result.actualModel),
      note: mismatch ? DIAG_MODEL_MISMATCH : undefined,
    });
  }
  if (hasValue(result.httpStatus)) {
    rows.push({ key: 'httpStatus', label: DIAG_ROW_HTTP, value: `HTTP ${result.httpStatus}` });
  }
  if (hasValue(result.latencyMs)) {
    rows.push({ key: 'latencyMs', label: DIAG_ROW_LATENCY, value: formatLatency(result.latencyMs) });
  }
  const usage = result.usage || null;
  if (usage && hasValue(usage.promptTokens)) {
    rows.push({ key: 'promptTokens', label: DIAG_ROW_PROMPT_TOKENS, value: String(usage.promptTokens) });
  }
  if (usage && hasValue(usage.completionTokens)) {
    rows.push({ key: 'completionTokens', label: DIAG_ROW_COMPLETION_TOKENS, value: String(usage.completionTokens) });
  }
  if (usage && hasValue(usage.totalTokens)) {
    rows.push({ key: 'totalTokens', label: DIAG_ROW_TOTAL_TOKENS, value: String(usage.totalTokens) });
  }
  if (hasValue(result.requestId)) {
    rows.push({ key: 'requestId', label: DIAG_ROW_REQUEST_ID, value: String(result.requestId) });
  }
  return rows;
}

/** 密钥形状：复制出去之前再兜一层（后端已脱敏，这里防止前端自己拼接时漏了） */
const SECRET_PATTERNS: RegExp[] = [
  /sk-[A-Za-z0-9_-]{6,}/g,
  /nvapi-[A-Za-z0-9_-]{6,}/g,
  /sk-ant-[A-Za-z0-9_-]{6,}/g,
  /Bearer\s+[A-Za-z0-9_.=-]{6,}/gi,
  /(api[_-]?key|token|secret)\s*[=:]\s*[A-Za-z0-9_.=-]{6,}/gi,
  /[?&]key=[A-Za-z0-9_-]{6,}/g,
];

export function redactSecrets(text: string): string {
  let out = text;
  for (const pattern of SECRET_PATTERNS) {
    out = out.replace(pattern, '***');
  }
  return out;
}

/**
 * 「复制诊断信息」的内容：一段能直接粘给他人排查的纯文本。
 * 顺序固定为「结论 → 下一步 → 真值字段 → 服务商原话」，密钥一律隐藏。
 */
export function formatDiagnosisReport(
  result: DiagnosisResult | null | undefined,
  options: { providerLabel?: string; now?: Date } = {},
): string {
  if (!result) return '';
  const at = options.now || new Date();
  const stamp = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}-${String(
    at.getDate(),
  ).padStart(2, '0')} ${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}:${String(
    at.getSeconds(),
  ).padStart(2, '0')}`;

  const lines: string[] = ['AI 连接诊断', `时间：${stamp}`];
  for (const row of diagnosisRows(result, options)) {
    lines.push(`${row.label}：${row.value}${row.note ? `（${row.note}）` : ''}`);
  }
  lines.push(`结论：${diagnosisStep(result)}`);
  lines.push(`下一步：${diagnosisAdvice(result)}`);
  if (hasValue(result.providerMessage)) {
    lines.push(`${DIAG_PROVIDER_VOICE}：${result.providerMessage}`);
  } else if (hasValue(result.message) && result.message !== diagnosisStep(result)) {
    lines.push(`${DIAG_PROVIDER_VOICE}：${result.message}`);
  }
  return redactSecrets(lines.join('\n'));
}

/** 面板顶部是否算「成功」：只认 status，不猜。 */
export function isDiagnosisSuccess(result: DiagnosisResult | null | undefined): boolean {
  return result?.status === 'connected';
}
