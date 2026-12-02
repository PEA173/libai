// @vitest-environment jsdom
/**
 * T-390：「未验证」标记的判定（前端一侧）。
 *
 * 实测证据：内核这一轮 /api/agent/audit/stats total=0（零工具调用），
 * 回答里却写 `[来源](https://web.search.results)` 与
 * 「打开 http://127.0.0.1:5200 标题：梨最好食小说创作软件主界面」——标题是编的。
 *
 * 这里钉两件事：
 *  a 纯判定：零工具调用 + 链接/动作字样 ⇒ true；有工具调用、短寒暄、无声明 ⇒ false；
 *  b 与后端同一份规则：同一条正文喂给 dsh_bridge.detect_unverified_claims 结论一致
 *    （两边各自实现，靠测试保证不漂移；后端那条在 backend/tests/test_t390_unverified_and_memory.py）。
 */
import { describe, it, expect } from 'vitest';
import { isUnverifiedClaim, UNVERIFIED_MIN_CHARS } from '../unverifiedClaimBadge';
import { UNVERIFIED_ANSWER_HINT } from '@/design-system/copy/plainCopy';

describe('T-390 未验证声明判定', () => {
  it('零工具调用 + 编的网址 ⇒ 标记', () => {
    const answer = '第 6 项「联网检索」：[来源](https://web.search.results)';
    expect(isUnverifiedClaim(answer, false)).toBe(true);
  });

  it('零工具调用 + 编的标题 ⇒ 标记', () => {
    const answer = '第 7 项「打开 http://127.0.0.1:5200 标题：梨最好食小说创作软件主界面」';
    expect(isUnverifiedClaim(answer, false)).toBe(true);
  });

  it('零工具调用 + 只有动作声明（无链接）⇒ 标记', () => {
    expect(isUnverifiedClaim('已检索完成，页面标题如上。', false)).toBe(true);
  });

  it('真调了工具 ⇒ 一律不标记', () => {
    expect(isUnverifiedClaim('来源：https://example.com/a', true)).toBe(false);
  });

  it('零工具调用的寒暄不算声明 ⇒ 不标记', () => {
    expect(isUnverifiedClaim('好', false)).toBe(false);
    expect(isUnverifiedClaim('收到，我来处理。', false)).toBe(false);
  });

  it('零工具调用、正文没提任何事 ⇒ 不标记', () => {
    expect(isUnverifiedClaim('这个设定可以再收一收，先把动机讲清楚。', false)).toBe(false);
  });

  it('短于阈值的文本不判（阈值确实被用上）', () => {
    // 7 个字符的链接也算"太短"：没有可核实的"声明"，不该被标记
    const tiny = 'http://';   // 7 个字符
    expect(tiny.length).toBeLessThan(UNVERIFIED_MIN_CHARS);
    expect(isUnverifiedClaim(tiny, false)).toBe(false);
  });

  it('提示文案是中性的：只说未验证，不说撒谎', () => {
    expect(UNVERIFIED_ANSWER_HINT).toBe('这条回答未经过工具验证');
    expect(UNVERIFIED_ANSWER_HINT.includes('撒谎')).toBe(false);
  });
});
