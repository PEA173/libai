/**
 * T-395 · 失败步骤摆到面上：退出码解析 + 中性摘要（纯函数，渲染层只调用）
 *
 * 依据 docs/audit/ai-panel-parity.md Step 4（本体 ToolRow.tsx:112,185-240）：
 * 本体把失败**摆在面上** —— 状态词 + 错误首行 + 退出码胶囊，错误全文才在展开区。
 * 我们是反的：卡片头只给一句「这一步没有完成」，错误原文塞进默认收起的详情
 * （chat-renderer 的 TimelineToolRow），于是用户根本不知道哪一步炸了。
 *
 * 两条纪律（界面文案纪律优先于「如实告知」）：
 * 1. **摘要中性**：堆栈行、文件路径、内部代号不进卡片头，也不进展开区标题；
 * 2. **有就显示，没有不编**：退出码 / 错误码只从真实文本里解析，解析不到就不渲染胶囊。
 *
 * 为什么从文本里解析而不是读字段：后端的 tool_result 事件目前只透传
 * tool/status/result/duration_ms（backend/app/api/ai.py:3148-3157），
 * 没有独立的退出码字段（该字段在 dsh_bridge 的**整轮** done 里，不在单步事件里）。
 * 后端归后端，前端不许自己造字段，所以这里只认文本里真实出现的码。
 */
import { ASSISTANT_STEP_FAILED } from '../../design-system/copy/plainCopy';

/** 一步失败时可用的原始字段（与 MessageTimelineItem 的 tool.call 同形） */
export interface StepFailureSource {
  status?: string;
  error?: string;
  message?: string;
  result?: string;
}

export interface StepFailureInfo {
  /** 卡片头的一句话摘要（中性：没有堆栈、没有文件路径、没有内部代号） */
  headline: string;
  /** 进程退出码；没解析到（或为 0）时为 null —— 0 与「失败」自相矛盾，不显示 */
  exitCode: number | null;
  /** 错误码（HTTP 状态码这类）；没解析到为 null */
  errorCode: string | null;
  /** 展开区里的失败原文（已滤掉堆栈行）；没有可用原文时为空串 */
  detail: string;
}

/** 一眼就能认出是堆栈的行，整行丢掉（含首行「Traceback…」，它本身没有信息量） */
const STACK_LINES: RegExp[] = [
  /^\s*Traceback\b/i,
  /^\s*File\s+".*"/,
  /^\s*at\s+\S+/,
  /^\s*raise\s+/,
  /^\s*Caused by\b/i,
  /^\s*During handling of the above exception/i,
  /^\s*\.{3}\s*$/,
  /^\s*[\^~\-]{3,}\s*$/,
];

/** 文件路径片段（Windows 盘符路径、POSIX 多级路径、a/b/c 形态的相对路径） */
const PATH_TOKENS = /(?:[A-Za-z]:)?(?:[\\/][\w .\-]+){2,}[\\/]?|\b[\w.\-]+(?:[\\/][\w.\-]+){1,}\b/g;

/** 内部代号：SCREAMING_SNAKE（STATUS_SPAWN_ERROR 这类）与任务号（T-395） */
const INTERNAL_CODES = /\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/g;
const TASK_IDS = /\bT-\d{3,}\b/gi;

/** 行内堆栈片段：「… failed at Object.<anonymous>」这种从 at 起一律砍掉 */
const INLINE_STACK = /\s+at\s+\S+.*$/i;

/**
 * 把一行原文洗成中性摘要：去掉路径 / 内部代号 / 行内堆栈，压成一行并截断。
 * @param line - 原始一行
 * @param maxLen - 摘要上限（默认 60 字，超出加省略号）
 */
export function neutralizeFailureLine(line: string, maxLen = 60): string {
  const cleaned = String(line || '')
    .replace(INLINE_STACK, ' ')
    .replace(PATH_TOKENS, ' ')
    .replace(INTERNAL_CODES, ' ')
    .replace(TASK_IDS, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  if (!cleaned) return '';
  const withoutPrefix = cleaned.replace(/^(?:error|failed|exception|失败|错误)\s*[:：]?\s*/i, '').trim();
  const text = withoutPrefix || cleaned;
  return text.length > maxLen ? text.slice(0, maxLen) + '…' : text;
}

/** 取原文里第一行「洗得出来」的话（堆栈行跳过）；全是堆栈时返回空串 */
export function firstUsableLine(raw?: string): string {
  const lines = String(raw || '').split(/\r?\n/);
  for (const line of lines) {
    if (!line.trim()) continue;
    if (STACK_LINES.some((re) => re.test(line))) continue;
    const neutral = neutralizeFailureLine(line);
    if (neutral) return neutral;
  }
  return '';
}

/** 失败原文（展开区用）：逐行滤掉堆栈，保留其余全文；过长截断 */
export function failureDetailText(raw?: string, limit = 600): string {
  const kept = String(raw || '')
    .split(/\r?\n/)
    .filter((line) => line.trim() && !STACK_LINES.some((re) => re.test(line)))
    .map((line) => neutralizeFailureLine(line, 240))
    .filter(Boolean);
  return kept.join('\n').slice(0, limit);
}

/**
 * 退出码的常见写法（英文 / 中文 / returncode）。
 * 故意**不**收裸的 code=N：那是 HTTP 状态码的写法，收进来就会把 500 标成「退出码 500」，
 * 比不显示更糟（宁可不显示，也不编一个错的）。
 */
const EXIT_PATTERNS: RegExp[] = [
  /\bexit(?:ed)?\s+(?:code|status)\s*[:=]?\s*(-?\d+)/i,
  /\bexited\s+with\s+(?:code|status)\s*[:=]?\s*(-?\d+)/i,
  /\breturn\s*code\s*[:=]?\s*(-?\d+)/i,
  /退出码\s*[:：=]?\s*(-?\d+)/,
  /进程退出\s*[:：=]?\s*(-?\d+)/,
];

/** 从文本里解析退出码；没有就返回 null（绝不补一个默认值） */
export function parseExitCode(text?: string): number | null {
  const raw = String(text || '');
  if (!raw) return null;
  for (const re of EXIT_PATTERNS) {
    const matched = raw.match(re);
    if (!matched) continue;
    const code = Number(matched[1]);
    if (Number.isFinite(code)) return code;
  }
  return null;
}

/** 错误码的常见写法（HTTP 状态码 / status= / 状态码） */
const ERROR_CODE_PATTERNS: RegExp[] = [
  /\bHTTP\s*(?:status\s*)?(\d{3})\b/i,
  /\bstatus\s*(?:code)?\s*[:=]?\s*(\d{3})\b/i,
  /状态码\s*[:：=]?\s*(\d{3})/,
];

/** 从文本里解析错误码；没有就返回 null */
export function parseErrorCode(text?: string): string | null {
  const raw = String(text || '');
  if (!raw) return null;
  for (const re of ERROR_CODE_PATTERNS) {
    const matched = raw.match(re);
    if (matched) return matched[1];
  }
  return null;
}

/**
 * 一步失败的展示信息；成功/运行中的步骤返回 null（调用方据此决定渲染什么）。
 * @param src - 该步骤的 status / error / message / result
 */
export function stepFailureOf(src: StepFailureSource): StepFailureInfo | null {
  if ((src?.status || '') !== 'error') return null;
  // 摘要取「错误原文 → 后端 message → 结果」里第一行洗得出来的话：
  // 错误原文常常整段是堆栈（实测首行就是 Traceback），此时落到结果里的那句人话
  const allText = [src.error, src.message, src.result]
    .filter((part): part is string => typeof part === 'string' && part.trim().length > 0)
    .join('\n');
  const line =
    firstUsableLine(src.error) || firstUsableLine(src.message) || firstUsableLine(src.result);
  const parsedExit = parseExitCode(allText);
  return {
    headline: line ? ASSISTANT_STEP_FAILED + '：' + line : ASSISTANT_STEP_FAILED,
    exitCode: parsedExit !== null && parsedExit !== 0 ? parsedExit : null,
    errorCode: parseErrorCode(allText),
    detail: failureDetailText(src.error),
  };
}

/** 时间线里失败了几步（轮级状态用；只数真正的失败工具/代码卡） */
export function countFailedSteps(
  items: Array<{ kind: string; call?: { status?: string } }>,
): number {
  let count = 0;
  for (const item of items) {
    if (item.kind !== 'tool') continue;
    if ((item.call?.status || '') === 'error') count += 1;
  }
  return count;
}
