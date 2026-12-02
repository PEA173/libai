// @vitest-environment jsdom
/**
 * T-355 e) 四档映射：thinking true/false + 附加提示文本（请求体里到底发什么）。
 *
 * 口径（docs/T-355-思考强度界限.md 的实测结论同步）：
 * · 真正生效的是 chat_template_kwargs.thinking 这个二值开关；
 * · 高出来的"深度"只可能来自附加提示（提示层面的差别，不是模型原生档位）；
 * · reasoning_effort 继续发，但它不决定思考量。
 */
import { describe, it, expect } from 'vitest';
import {
  THINKING_HINT_HIGH,
  THINKING_HINT_MEDIUM,
  THINKING_LADDER,
  resolveReasoningEffort,
  resolveSendThinking,
} from '../reasoning';
import { resolveAutoThinkEffort } from '../effortSupport';

const DECLARED = { provider: 'nvidia', reasoningEfforts: ['low', 'medium', 'high'] };
const WITHOUT_MEDIUM = { provider: 'nvidia', reasoningEfforts: ['low', 'high'] };
const UNDECLARED = { provider: 'custom' };

describe('e) 四档 → 请求体（thinking + 附加提示）', () => {
  it('关闭：不发档位、thinking=false、不加提示', () => {
    expect(resolveSendThinking(DECLARED, 'off')).toEqual({ effort: 'off', thinking: false, hint: '' });
  });

  it('低：thinking=true、不加提示（差别只在开关）', () => {
    expect(resolveSendThinking(DECLARED, 'low')).toEqual({ effort: 'low', thinking: true, hint: '' });
  });

  it('中：thinking=true + 要求先列要点', () => {
    const plan = resolveSendThinking(DECLARED, 'medium');
    expect(plan.effort).toBe('medium');
    expect(plan.thinking).toBe(true);
    expect(plan.hint).toBe(THINKING_HINT_MEDIUM);
    expect(plan.hint).toContain('要点');
  });

  it('高：thinking=true + 要点 + 自查', () => {
    const plan = resolveSendThinking(DECLARED, 'high');
    expect(plan.thinking).toBe(true);
    expect(plan.hint).toBe(THINKING_HINT_HIGH);
    expect(plan.hint).toContain('要点');
    expect(plan.hint).toContain('自查');
  });

  it('档位表本身：thinking 只有 true/false 两种取值（这台模型是二值开关）', () => {
    const flags = ['off', 'low', 'medium', 'high', 'max'].map(
      (level) => THINKING_LADDER[level as keyof typeof THINKING_LADDER].thinking,
    );
    expect(flags).toEqual([false, true, true, true, true]);
  });

  it('自动·想：按"中"发（thinking=true + 中的附加提示）；自动·不想：按关闭发', () => {
    expect(resolveSendThinking(DECLARED, 'auto', true)).toEqual({
      effort: 'medium',
      thinking: true,
      hint: THINKING_HINT_MEDIUM,
    });
    expect(resolveSendThinking(DECLARED, 'auto', false)).toEqual({
      effort: 'off',
      thinking: false,
      hint: '',
    });
    // 还没判过（undefined）= 按不想发，与规则表兜底同口径
    expect(resolveSendThinking(DECLARED, 'auto', null).thinking).toBe(false);
  });

  it('自动·想 但模型没有"中"档：落到它支持的最高一档，绝不发未声明的值', () => {
    const plan = resolveSendThinking(WITHOUT_MEDIUM, 'auto', true);
    expect(plan.effort).toBe('high');
    expect(WITHOUT_MEDIUM.reasoningEfforts).toContain(plan.effort as string);
    expect(plan.thinking).toBe(true);
  });

  it('自动·想 但模型一档都没声明：档位解析为关闭（不发具体档），thinking 开关照开（开关与档位分属两件事）', () => {
    const plan = resolveSendThinking(UNDECLARED, 'auto', true);
    expect(plan.effort).toBe('off');
    expect(plan.thinking).toBe(true);
    expect(plan.hint).toBe(THINKING_HINT_MEDIUM);
  });

  it('未选择（空串）：不思考、不加提示（历史行为不变）', () => {
    expect(resolveSendThinking(DECLARED, '')).toEqual({ effort: 'off', thinking: false, hint: '' });
  });
});

describe('自动 → 实际发哪一档（绝不发模型未声明的值）', () => {
  it('有中档发中档；没有中档发最高档；一档都没有就不发', () => {
    expect(resolveAutoThinkEffort(['low', 'medium', 'high'])).toBe('medium');
    expect(resolveAutoThinkEffort(['low', 'high'])).toBe('high');
    expect(resolveAutoThinkEffort(['high'])).toBe('high');
    expect(resolveAutoThinkEffort([])).toBe('');
  });

  it('自动 × 声明外档位：resolveReasoningEffort 把 max 收敛成 off（不发未声明值）', () => {
    expect(resolveReasoningEffort(DECLARED, 'max', false)).toBe('off');
    expect(resolveReasoningEffort(DECLARED, 'max', false, true)).toBe('off');
  });
});
