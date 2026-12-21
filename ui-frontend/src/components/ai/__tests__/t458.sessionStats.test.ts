// @vitest-environment jsdom
/**
 * T-458 顶部「统计」：口径是"没有数据就不显示数字"。
 * 用户原话：「面板上面的功能按钮也不可用」——统计按钮要给出真数，不能编。
 */
import { describe, it, expect } from 'vitest';
import { sessionUsageStats } from '../sessionUsageStats';

const done = (extra: Record<string, unknown> = {}) => ({
  role: 'assistant', status: 'done', ...extra,
});

describe('本会话用量：只用采到的真数', () => {
  it('一条用量都没采到 ⇒ hasUsage=false，tokens 全是 undefined（界面不显示数字）', () => {
    const s = sessionUsageStats([{ role: 'user' }, done(), done()]);
    expect(s.rounds).toBe(2);
    expect(s.userTurns).toBe(1);
    expect(s.hasUsage).toBe(false);
    expect(s.promptTokens).toBeUndefined();
    expect(s.completionTokens).toBeUndefined();
    expect(s.totalTokens).toBeUndefined();
    expect(s.avgTtftMs).toBeNull();
    expect(s.avgTurnSecs).toBeNull();
  });

  it('采到 usage ⇒ 求和；采到 ttftMs / turnElapsedSecs ⇒ 求平均（四舍五入）', () => {
    const s = sessionUsageStats([
      { role: 'user' },
      done({
        usage: { promptTokens: 100, completionTokens: 50, totalTokens: 150, cachedTokens: 0, ttftMs: 400 },
        turnElapsedSecs: 3,
      }),
      done({
        usage: { promptTokens: 300, completionTokens: 150, totalTokens: 450, cachedTokens: 0, ttftMs: 600 },
        turnElapsedSecs: 5,
      }),
    ]);
    expect(s.totalTokens).toBe(600);
    expect(s.promptTokens).toBe(400);
    expect(s.completionTokens).toBe(200);
    expect(s.avgTtftMs).toBe(500);
    expect(s.avgTurnSecs).toBe(4);
  });

  it('只用 done 的轮次计轮数；streaming/error 不算（不虚增）', () => {
    const s = sessionUsageStats([
      done(),
      { role: 'assistant', status: 'streaming' },
      { role: 'assistant', status: 'error' },
    ]);
    expect(s.rounds).toBe(1);
  });

  it('没有 usage 但采到首字延迟 ⇒ hasUsage=false、延迟照采（不显示 tokens 行的口径在界面层）', () => {
    const s = sessionUsageStats([done({ usage: { promptTokens: 0, completionTokens: 0, totalTokens: 0, cachedTokens: 0, ttftMs: 800 } })]);
    expect(s.hasUsage).toBe(false);
    expect(s.totalTokens).toBeUndefined();
    expect(s.avgTtftMs).toBe(800);
  });
});
