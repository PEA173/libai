// @vitest-environment jsdom
/**
 * T-405 · 用量胶囊的纯函数（a/f/g 的口径来源）。
 *
 * 三个公式在这里被钉死：速度 = 输出 tokens ÷ 生成耗时；首字 = TTFT；
 * 缓存 = 命中缓存的输入 ÷ 输入。缺任何一半的输入，那一枚胶囊就不出现。
 */
import { describe, it, expect } from 'vitest';
import {
  formatCacheHit,
  formatTokenSpeed,
  formatTtftValue,
  turnUsageSample,
  usageCapsules,
  type TurnUsageSample,
} from '../trace/usageCapsules';
import type { TraceEvent } from '../../../stores/useTraceStore';

const T0 = 1_700_000_000_000;

const evt = (over: Partial<TraceEvent>): TraceEvent => ({
  trace_id: 'trace-1',
  request_id: 'req-1',
  generation_id: 'gen-1::t1',
  event_id: 'e-' + Math.random().toString(36).slice(2, 8),
  seq: 1,
  timestamp: Math.round(T0 / 1000),
  event_type: 'REQUEST_RECEIVED',
  stage: '',
  status: 'COMPLETED',
  summary: '',
  metadata: {},
  started_at: T0 / 1000,
  completed_at: T0 / 1000,
  attempt: 0,
  ...over,
});

/** 一条 step_end：真 usage（内核 status 帧原样带过来的那种） */
const stepEnd = (usage: Record<string, unknown>, at: number): TraceEvent => evt({
  event_type: 'STEP_END',
  seq: 4,
  status: 'COMPLETED',
  metadata: { usage },
  started_at: at / 1000,
  completed_at: at / 1000,
});

describe('T-405 · f 三枚胶囊：给定 usage + timings ⇒ 数值正确', () => {
  it('f-1 速度 = 输出 tokens ÷ 生成耗时（12.3 tok/s）', () => {
    const sample: TurnUsageSample = {
      outputTokens: 123, promptTokens: 1000, cachedTokens: 0, genSeconds: 10, ttftSeconds: 1.4,
    };
    const byKey = Object.fromEntries(usageCapsules(sample).map((c) => [c.key, c.value]));
    expect(byKey.speed).toBe('12.3 tok/s');
    expect(byKey.ttft).toBe('首字 1.4s');
    expect(byKey.cache).toBe('缓存 0%');
  });

  it('f-2 三个格式化函数各自的写法', () => {
    expect(formatTokenSpeed(12.34)).toBe('12.3 tok/s');
    expect(formatTtftValue(1.44)).toBe('首字 1.4s');
    expect(formatCacheHit(0)).toBe('缓存 0%');
    expect(formatCacheHit(0.837)).toBe('缓存 84%');
  });

  it('f-3 轨迹事件 ⇒ 样本：usage 取自 step_end，timings 优先于到达时间推算', () => {
    const events = [
      evt({ event_type: 'REQUEST_RECEIVED', seq: 1, started_at: T0 / 1000 }),
      stepEnd({ input_tokens: 1000, output_tokens: 123, cached_tokens: 0 }, T0 + 9_000),
      evt({
        event_type: 'RUN_COMPLETED',
        seq: 6,
        started_at: (T0 + 9_000) / 1000,
        completed_at: (T0 + 9_000) / 1000,
        metadata: { timings: { t_gen_s: 10, t_first_token_s: 1.4 } },
      }),
    ];
    const sample = turnUsageSample(events);
    expect(sample.outputTokens).toBe(123);
    expect(sample.promptTokens).toBe(1000);
    expect(sample.cachedTokens).toBe(0);
    // timings 说了算：10s / 1.4s，而不是按 0s 的到达间距推算
    expect(sample.genSeconds).toBe(10);
    expect(sample.ttftSeconds).toBe(1.4);
  });

  it('f-4 没有 timings 时按真实到达时间算：首字 = 首个正文 − 本轮起点；生成 = 末字 − 首字', () => {
    const events = [
      evt({ event_type: 'REQUEST_RECEIVED', seq: 1, started_at: T0 / 1000 }),
      stepEnd({ output_tokens: 60 }, T0 + 6_000),
      evt({
        event_type: 'CONTENT', seq: 2, started_at: (T0 + 2_000) / 1000, completed_at: (T0 + 6_000) / 1000,
      }),
    ];
    const sample = turnUsageSample(events);
    expect(sample.ttftSeconds).toBe(2);
    expect(sample.genSeconds).toBe(4);
    expect(usageCapsules(sample).find((c) => c.key === 'speed')?.value).toBe('15.0 tok/s');
  });
});

describe('T-405 · g 缺数据：对应胶囊不显示（参数化）', () => {
  const cases: Array<{ name: string; sample: TurnUsageSample; missing: string; present: string[] }> = [
    {
      name: 'g-1 无 usage（只有 timings）⇒ 没有速度、没有缓存，首字还在',
      sample: { outputTokens: null, promptTokens: null, cachedTokens: null, genSeconds: 10, ttftSeconds: 1.4 },
      missing: 'speed', present: ['ttft'],
    },
    {
      name: 'g-2 无 timings 且无正文事件 ⇒ 没有首字、没有速度',
      sample: { outputTokens: 123, promptTokens: 1000, cachedTokens: 0, genSeconds: null, ttftSeconds: null },
      missing: 'ttft', present: ['cache'],
    },
    {
      name: 'g-3 无缓存字段 ⇒ 没有缓存胶囊',
      sample: { outputTokens: 123, promptTokens: 1000, cachedTokens: null, genSeconds: 10, ttftSeconds: 1.4 },
      missing: 'cache', present: ['speed', 'ttft'],
    },
    {
      name: 'g-4 什么都没有 ⇒ 一枚胶囊都不出',
      sample: { outputTokens: null, promptTokens: null, cachedTokens: null, genSeconds: null, ttftSeconds: null },
      missing: 'speed', present: [],
    },
  ];

  cases.forEach(({ name, sample, missing, present }) => {
    it(name, () => {
      const keys = usageCapsules(sample).map((c) => c.key);
      expect(keys).not.toContain(missing);
      expect(keys).toEqual(present);
    });
  });

  it('g-5 生成耗时算出来是 0 ⇒ 不显示速度（不出现 0 tok/s 或 Infinity）', () => {
    const keys = usageCapsules({
      outputTokens: 123, promptTokens: 1000, cachedTokens: 0, genSeconds: 0, ttftSeconds: 0,
    }).map((c) => c.key);
    expect(keys).toEqual(['ttft', 'cache']);
  });

  it('g-6 输入为 0 ⇒ 缓存比例无意义，不显示缓存胶囊', () => {
    const keys = usageCapsules({
      outputTokens: 10, promptTokens: 0, cachedTokens: 0, genSeconds: 1, ttftSeconds: 0.5,
    }).map((c) => c.key);
    expect(keys).toEqual(['speed', 'ttft']);
  });
});
