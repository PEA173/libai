// @vitest-environment jsdom
/**
 * T-219 闸门（声明入口这一半）：模型配置页的「上下文窗口」只能填 1000–10000000 的整数。
 *
 * 口径：留空 = 不声明（按目录推断）；0 / 负数 / 小数 / 字符串 / 越界一律拒绝，
 * 提示是中性人话（不回显字段名、端点名、错误码），绝不把脏值写进 model_config.json。
 */
import { describe, it, expect } from 'vitest';
import {
  MAX_DECLARED_CONTEXT_WINDOW,
  MIN_DECLARED_CONTEXT_WINDOW,
  describeDeclaredWindowSource,
  parseDeclaredContextWindow,
} from '../ModelConfig';

describe('T-219 声明窗口的输入校验', () => {
  it('a) 合法整数通过，并归一成 number', () => {
    expect(parseDeclaredContextWindow('128000')).toEqual({ ok: true, value: 128_000 });
    expect(parseDeclaredContextWindow(512_000)).toEqual({ ok: true, value: 512_000 });
    // 边界值也算合法
    expect(parseDeclaredContextWindow(MIN_DECLARED_CONTEXT_WINDOW)).toEqual({ ok: true, value: 1_000 });
    expect(parseDeclaredContextWindow(MAX_DECLARED_CONTEXT_WINDOW)).toEqual({ ok: true, value: 10_000_000 });
  });

  it('b) 留空 = 不声明（不是 0，也不是未知错误）', () => {
    expect(parseDeclaredContextWindow('')).toEqual({ ok: true, value: undefined });
    expect(parseDeclaredContextWindow(undefined)).toEqual({ ok: true, value: undefined });
    expect(parseDeclaredContextWindow(null)).toEqual({ ok: true, value: undefined });
    expect(parseDeclaredContextWindow('   ')).toEqual({ ok: true, value: undefined });
  });

  it('c) 非法值一律被拒：0 / 负数 / 小数 / 字符串 / 越界', () => {
    for (const bad of [0, -1, -128_000, 12.5, 'abc', '128000a', 999, 10_000_001]) {
      const parsed = parseDeclaredContextWindow(bad);
      expect(parsed.ok, `${String(bad)} 不该被接受`).toBe(false);
      expect(parsed.value).toBeUndefined();
    }
  });

  it('d) 拒绝时的提示是中性人话（不含端点名/错误码/字段名）', () => {
    const parsed = parseDeclaredContextWindow(0);
    expect(parsed.message).toBeTruthy();
    const text = String(parsed.message);
    expect(text).toContain('整数');
    expect(text).not.toContain('/api');
    expect(text).not.toContain('contextWindow');
    expect(text).not.toContain('400');
  });

  it('e) 来源三分法的人话标注', () => {
    expect(describeDeclaredWindowSource('model')).toBe('模型声明');
    expect(describeDeclaredWindowSource('catalog:models.dev')).toBe('目录');
    expect(describeDeclaredWindowSource('catalog:builtin')).toBe('目录');
    expect(describeDeclaredWindowSource('unknown')).toBe('未识别');
  });
});
