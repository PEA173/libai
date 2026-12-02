/**
 * T-405：从轨迹事件的 usage 对象里读 token 数（纯函数，无副作用）。
 *
 * 内核 status 帧把 usage 原样带过来，字段名随内核/适配器不同（input_tokens /
 * prompt_tokens / inputTokens…，还可能嵌一层），所以这里只做一件事：
 * 认这些别名，认得就返回数字，认不得就返回 null —— **不补 0、不猜**。
 */

export interface TokenUsageNumbers {
  /** 输入（提示）tokens；没给就是 null */
  input: number | null;
  /** 输出（生成）tokens；没给就是 null */
  output: number | null;
  /** 命中缓存的输入 tokens；没给就是 null */
  cached: number | null;
}

export const INPUT_TOKEN_KEYS: ReadonlyArray<string> = [
  'input_tokens', 'prompt_tokens', 'inputTokens', 'promptTokens', 'inputTokensCount',
];
export const OUTPUT_TOKEN_KEYS: ReadonlyArray<string> = [
  'output_tokens', 'completion_tokens', 'outputTokens', 'completionTokens',
];
export const CACHED_TOKEN_KEYS: ReadonlyArray<string> = [
  'cached_tokens', 'cache_read_input_tokens', 'cachedTokens', 'cacheReadInputTokens', 'cache_hit_tokens',
];

function pick(obj: Record<string, unknown>, keys: ReadonlyArray<string>): number | null {
  for (const key of keys) {
    const value = obj[key];
    if (typeof value === 'number' && Number.isFinite(value)) return value;
  }
  return null;
}

/**
 * usage ⇒ { input, output, cached }。
 * 顶层没有的字段再去一层嵌套对象里找（内核有时把明细包在 usage.details / usage.prompt_tokens_details 里，
 * 例如 cached_tokens 常出现在 prompt_tokens_details 内）。
 */
export function readTokenUsage(usage: unknown): TokenUsageNumbers {
  if (!usage || typeof usage !== 'object') return { input: null, output: null, cached: null };
  const top = usage as Record<string, unknown>;
  let input = pick(top, INPUT_TOKEN_KEYS);
  let output = pick(top, OUTPUT_TOKEN_KEYS);
  let cached = pick(top, CACHED_TOKEN_KEYS);
  for (const value of Object.values(top)) {
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      const nested = value as Record<string, unknown>;
      if (input == null) input = pick(nested, INPUT_TOKEN_KEYS);
      if (output == null) output = pick(nested, OUTPUT_TOKEN_KEYS);
      if (cached == null) cached = pick(nested, CACHED_TOKEN_KEYS);
    }
  }
  return { input, output, cached };
}
