/**
 * T-358 d/e/f/g：按探针结论渲染档位集合（纯函数层）。
 *
 * 断言的是「用户能看到几档」这件事：
 *   d) binary 只有 3 档（关闭 / 想 / 自动）、multi 5 档（关闭 / 低 / 中 / 高 / 自动）、
 *      unknown 按模型声明渲染（没声明就退回 关闭 / 想 / 自动）；
 *   e) 旧值收敛：判定二值后「高」要收敛到「想」，且留痕（不静默改用户设置）；
 *   f) 「检测该模型」只在未探 / 可重测时出现；
 *   g) 结论文案是人话，不含内部字段名。
 */
import { describe, it, expect, beforeEach } from 'vitest';

import {
  EFFORT_PROBE_RERUN_MS,
  EFFORT_LEVELS,
  convergeEffortForVerdict,
  effortProbeKey,
  effortProbeLine,
  getEffortAdjustments,
  getLastEffortAdjustment,
  noteEffortAdjustment,
  normalizeEffortVerdict,
  resetEffortProbeStates,
  resolveEffortLadder,
  shouldOfferProbe,
} from '@/lib/effortSupport';

const DECLARED = ['low', 'medium', 'high'];

beforeEach(() => {
  resetEffortProbeStates();
});

describe('d) 三种结论 → 三种档位集合', () => {
  it('multi：给 关闭 / 低 / 中 / 高 / 自动 五颗（声明过的按声明）', () => {
    // 未提取标签前的"档位格"：levels 是除「自动」「关闭」以外的档位
    const ladder = resolveEffortLadder({ verdict: 'multi', declared: DECLARED });
    expect(ladder.levels).toEqual(['low', 'medium', 'high']);
    expect(ladder.thinkOnly).toBe(false);
    expect(ladder.source).toBe('probe-multi');

    const undeclared = resolveEffortLadder({ verdict: 'multi' });
    expect(undeclared.levels).toEqual(['low', 'medium', 'high']);
  });

  it('multi 且只声明了 high：不硬塞低/中（声明优先）', () => {
    const ladder = resolveEffortLadder({ verdict: 'multi', declared: ['high'] });
    expect(ladder.levels).toEqual(['high']);
  });

  it('binary：只给一档「想」（用 low 承载），不再承诺低中高差异', () => {
    const ladder = resolveEffortLadder({ verdict: 'binary', declared: DECLARED });
    expect(ladder.levels).toEqual(['low']);
    expect(ladder.thinkOnly).toBe(true);
    expect(ladder.source).toBe('probe-binary');
  });

  it('unknown + 模型声明：照声明渲染（不擅自砍档）', () => {
    const ladder = resolveEffortLadder({ verdict: 'unknown', declared: ['low', 'high'] });
    expect(ladder.levels).toEqual(['low', 'high']);
    expect(ladder.thinkOnly).toBe(false);
    expect(ladder.source).toBe('declared');
  });

  it('unknown + 没声明：只给「想」，且标记为保守渲染', () => {
    const ladder = resolveEffortLadder({ verdict: undefined });
    expect(ladder.levels).toEqual(['low']);
    expect(ladder.thinkOnly).toBe(true);
    expect(ladder.source).toBe('undetermined');
  });

  it('未知 verdict 值一律按 unknown 处理（不信任来路不正的结论）', () => {
    expect(normalizeEffortVerdict('MULTI')).toBe('multi');
    expect(normalizeEffortVerdict('binary')).toBe('binary');
    expect(normalizeEffortVerdict('weird')).toBe('unknown');
    expect(normalizeEffortVerdict(null)).toBe('unknown');
  });
});

describe('e) 旧值收敛（不静默改用户设置）', () => {
  it('判定二值时：中 / 高 / 极高 收敛到「想」；低 / 关闭 / 自动 不动', () => {
    expect(convergeEffortForVerdict('binary', 'high')).toBe('low');
    expect(convergeEffortForVerdict('binary', 'medium')).toBe('low');
    expect(convergeEffortForVerdict('binary', 'max')).toBe('low');
    expect(convergeEffortForVerdict('binary', 'low')).toBe('');
    expect(convergeEffortForVerdict('binary', 'off')).toBe('');
    expect(convergeEffortForVerdict('binary', 'auto')).toBe('');
  });

  it('不是二值就不收敛（multi / unknown 都不是收敛的理由）', () => {
    expect(convergeEffortForVerdict('multi', 'high')).toBe('');
    expect(convergeEffortForVerdict('unknown', 'high')).toBe('');
  });

  it('收敛会留痕：能查到"从哪来、改成什么"', () => {
    noteEffortAdjustment({ modelId: effortProbeKey('m1'), from: 'high', to: 'low', at: 1700000000000 });
    const trace = getLastEffortAdjustment('m1');
    expect(trace).not.toBeNull();
    expect(trace?.from).toBe('high');
    expect(trace?.to).toBe('low');
    expect(getEffortAdjustments().length).toBe(1);
    // 别的模型不串味
    expect(getLastEffortAdjustment('m2')).toBeNull();
  });
});

describe('f) 「检测该模型」的出现条件', () => {
  const now = 1_700_000_000_000;

  it('没探过（unknown）→ 出现', () => {
    expect(shouldOfferProbe({ verdict: 'unknown', probedAt: null, now })).toBe(true);
  });

  it('正在探 → 不出现（界面改用一行进度）', () => {
    expect(shouldOfferProbe({ verdict: 'unknown', running: true, now })).toBe(false);
    expect(shouldOfferProbe({ verdict: 'multi', running: true, probedAt: now / 1000, now })).toBe(false);
  });

  it('刚探过（结论还新）→ 不出现，免得同一个结论付两次成本', () => {
    expect(shouldOfferProbe({ verdict: 'multi', probedAt: now / 1000, now })).toBe(false);
    expect(shouldOfferProbe({ verdict: 'binary', probedAt: now / 1000, now })).toBe(false);
  });

  it('结论过期 → 可重测，出现', () => {
    const staleSeconds = (now - EFFORT_PROBE_RERUN_MS - 1000) / 1000;
    expect(shouldOfferProbe({ verdict: 'multi', probedAt: staleSeconds, now })).toBe(true);
  });
});

describe('g) 结论文案是人话（不含内部字段名）', () => {
  const BANNED = ['reasoning_tokens', 'verdict', 'binary', 'multi', 'unknown', 'probe_timeout', 'token'];

  it('三种结论 + 进度 + 未检测 + 失败都是人话', () => {
    const lines = [
      effortProbeLine({ record: { verdict: 'multi', probedAt: 1 }, running: false, error: null }),
      effortProbeLine({ record: { verdict: 'binary', probedAt: 1 }, running: false, error: null }),
      effortProbeLine({ record: { verdict: 'binary', probedAt: 1, probeTimeout: true }, running: false, error: null }),
      effortProbeLine({ record: null, running: true, error: null }),
      effortProbeLine({ record: null, running: false, error: null }),
      effortProbeLine({ record: null, running: false, error: 'probe_error' }),
    ];
    expect(lines[0]).toContain('低中高确实有差别');
    expect(lines[1]).toContain('「想 / 不想」两档');
    expect(lines[2]).toContain('没能测完');
    expect(lines[3]).toContain('正在检测');
    expect(lines[4]).toContain('尚未检测');
    expect(lines[5]).toContain('请稍后再试');
    for (const line of lines) {
      for (const word of BANNED) expect(line.toLowerCase()).not.toContain(word);
    }
  });
});

describe('档位词表没被改动（回归：只有四档，不新增会被发到上游的取值）', () => {
  it('EFFORT_LEVELS 仍是 low/medium/high/max；「想」用 low 承载', () => {
    expect(EFFORT_LEVELS).toEqual(['low', 'medium', 'high', 'max']);
    expect(resolveEffortLadder({ verdict: 'binary' }).levels).toEqual(['low']);
  });
});
