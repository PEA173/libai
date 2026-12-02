/**
 * T-405：回合用量胶囊（纯函数，可单测）。
 *
 * 三枚胶囊、三个公式（数据全部来自轨迹投影，缺数据就不出这一枚 —— 不编数字）：
 *  1. 速度   = 输出 tokens ÷ 生成耗时（秒）          单位 tok/s
 *  2. 首字   = 首字时延（秒）                        TTFT，从发出请求到第一个字
 *  3. 缓存   = 命中缓存的输入 tokens ÷ 输入 tokens   百分比
 *
 * 数字来源两档，优先用后端实测、其次用轨迹里的真实到达时间（都是真数据，不估算）：
 *  · 后端实测：status 帧 step_end.usage 里的 token 数；若事件 metadata 带 timings
 *    （内核 t_gen_s / t_first_token_s），生成耗时与首字时延直接取它；
 *  · 轨迹实测：没有 timings 时，用「第一个正文/思考事件」与「最后一个」的真实到达
 *    时间差算生成耗时，用「第一个正文/思考事件」到本轮起点的差算首字时延
 *    —— 与内核 t_gen_s / t_first_token_s 的定义一致（first_visible → last_visible）。
 */
import type { TraceEvent } from '../../../stores/useTraceStore';
import { TRACE_EVENT } from './traceProjection';
import { readTokenUsage } from './tokenUsage';
import { traceEventEndMs, traceEventStartMs } from './traceTable';
import {
  TRACE_CAPSULE_CACHE_HINT,
  TRACE_CAPSULE_CACHE_LEAD,
  TRACE_CAPSULE_SPEED_HINT,
  TRACE_CAPSULE_TTFT_HINT,
  TRACE_CAPSULE_TTFT_LEAD,
} from '../../../design-system/copy/plainCopy';

export interface TurnUsageSample {
  /** 输出（生成）tokens 合计；没有就是 null */
  outputTokens: number | null;
  /** 输入（提示）tokens 合计；没有就是 null */
  promptTokens: number | null;
  /** 命中缓存的输入 tokens 合计；没有就是 null */
  cachedTokens: number | null;
  /** 生成耗时（秒）：第一个字 → 最后一个字 */
  genSeconds: number | null;
  /** 首字时延（秒）：本轮起点 → 第一个字 */
  ttftSeconds: number | null;
}

export type UsageCapsuleKey = 'speed' | 'ttft' | 'cache';

export interface UsageCapsule {
  key: UsageCapsuleKey;
  /** 胶囊正面文字（如 12.3 tok/s / 首字 1.4s / 缓存 0%） */
  value: string;
  /** 悬停一句解释（中性文案，来自 plainCopy） */
  hint: string;
}

const VISIBLE_TYPES: ReadonlySet<string> = new Set([TRACE_EVENT.CONTENT, TRACE_EVENT.THINKING]);

function eventType(event: TraceEvent): string {
  return String(event.event_type || '').toUpperCase();
}

/** 事件上有没有内核 timings（T-392 的 t_gen_s / t_first_token_s 等） */
function readTimings(events: TraceEvent[]): Record<string, unknown> | null {
  for (const event of events) {
    const timings = (event.metadata || {}).timings;
    if (timings && typeof timings === 'object' && !Array.isArray(timings)) {
      return timings as Record<string, unknown>;
    }
  }
  return null;
}

function secondsOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

function sumOf(current: number | null, value: number | null): number | null {
  if (value == null) return current;
  return (current ?? 0) + value;
}

/**
 * 轨迹事件 ⇒ 一次回合的用量样本。只累加 step_end 上真有的 usage 字段，
 * 任何一项缺失都留 null（对应胶囊就不显示）。
 */
export function turnUsageSample(events: TraceEvent[]): TurnUsageSample {
  let outputTokens: number | null = null;
  let promptTokens: number | null = null;
  let cachedTokens: number | null = null;

  events.forEach((event) => {
    if (eventType(event) !== TRACE_EVENT.STEP_END) return;
    const usage = readTokenUsage((event.metadata || {}).usage);
    outputTokens = sumOf(outputTokens, usage.output);
    promptTokens = sumOf(promptTokens, usage.input);
    cachedTokens = sumOf(cachedTokens, usage.cached);
  });

  const visible = events.filter((event) => VISIBLE_TYPES.has(eventType(event)));
  const timings = readTimings(events);

  let ttftSeconds = secondsOf(timings?.t_first_token_s);
  if (ttftSeconds == null && visible.length > 0) {
    const runStart = Math.min(...events.map(traceEventStartMs));
    const firstVisible = Math.min(...visible.map(traceEventStartMs));
    const span = firstVisible - runStart;
    ttftSeconds = Number.isFinite(span) && span >= 0 ? span / 1000 : null;
  }

  let genSeconds = secondsOf(timings?.t_gen_s);
  if (genSeconds == null && visible.length > 0) {
    const firstVisible = Math.min(...visible.map(traceEventStartMs));
    const lastVisible = Math.max(...visible.map(traceEventEndMs));
    const span = lastVisible - firstVisible;
    genSeconds = Number.isFinite(span) && span > 0 ? span / 1000 : null;
  }

  return { outputTokens, promptTokens, cachedTokens, genSeconds, ttftSeconds };
}

/** 速度：12.3 tok/s（一位小数，单位固定 tok/s） */
export function formatTokenSpeed(tokensPerSecond: number): string {
  return tokensPerSecond.toFixed(1) + ' tok/s';
}

/** 首字：首字 1.4s */
export function formatTtftValue(seconds: number): string {
  return TRACE_CAPSULE_TTFT_LEAD + ' ' + seconds.toFixed(1) + 's';
}

/** 缓存命中率：缓存 0%（0–100 整数百分比） */
export function formatCacheHit(ratio: number): string {
  const percent = Math.max(0, Math.min(100, Math.round(ratio * 100)));
  return TRACE_CAPSULE_CACHE_LEAD + ' ' + percent + '%';
}

/**
 * 样本 ⇒ 胶囊数组。有数据才 push：算不出来的一律不出现，
 * 界面上宁可少一枚，也不给「0 tok/s」这种假读数。
 */
export function usageCapsules(sample: TurnUsageSample): UsageCapsule[] {
  const capsules: UsageCapsule[] = [];
  if (sample.outputTokens != null && sample.genSeconds != null && sample.genSeconds > 0) {
    capsules.push({
      key: 'speed',
      value: formatTokenSpeed(sample.outputTokens / sample.genSeconds),
      hint: TRACE_CAPSULE_SPEED_HINT,
    });
  }
  if (sample.ttftSeconds != null) {
    capsules.push({ key: 'ttft', value: formatTtftValue(sample.ttftSeconds), hint: TRACE_CAPSULE_TTFT_HINT });
  }
  if (sample.cachedTokens != null && sample.promptTokens != null && sample.promptTokens > 0) {
    capsules.push({
      key: 'cache',
      value: formatCacheHit(sample.cachedTokens / sample.promptTokens),
      hint: TRACE_CAPSULE_CACHE_HINT,
    });
  }
  return capsules;
}

/** 轨迹事件 ⇒ 胶囊（面板直接用这一个） */
export function traceUsageCapsules(events: TraceEvent[]): UsageCapsule[] {
  return usageCapsules(turnUsageSample(events));
}
