import { describe, it, expect } from 'vitest';
import {
  GENERIC_REASONING_MENU,
  GENERIC_REASONING_OPTIONS,
  REASONING_UNSET_LABEL,
  getEffectiveReasoningOptions,
  getModelReasoningOptions,
  hasDeclaredReasoningOptions,
  isGenericReasoningUnset,
  resolveReasoningEffort,
  reasoningLevelLabel,
  isReasoningEffort,
} from '../reasoning';

describe('推理强度解析（声明档位的模型：历史口径不变）', () => {
  it('模型声明了档位时，只接受声明内的选择', () => {
    const model = { reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'medium' };
    expect(getModelReasoningOptions(model)).toEqual(['low', 'medium', 'high']);
    expect(resolveReasoningEffort(model, 'high', false)).toBe('high');
    expect(resolveReasoningEffort(model, 'off', false)).toBe('off');
    // 未选择 → 模型默认档位
    expect(resolveReasoningEffort(model, '', false)).toBe('medium');
    // 未声明/非法值 → 回退默认档位，而不是偷偷发起思考
    expect(resolveReasoningEffort(model, 'max', false)).toBe('medium');
  });

  it('模型没有默认档位且用户未选择时默认关闭', () => {
    const model = { reasoningEfforts: ['low', 'high'] };
    expect(resolveReasoningEffort(model, '', true)).toBe('off');
    expect(resolveReasoningEffort(model, 'low', true)).toBe('low');
  });

  it('档位标签与类型守卫保持稳定', () => {
    expect(reasoningLevelLabel('max')).toBe('极高');
    expect(reasoningLevelLabel('off')).toBe('关闭');
    expect(isReasoningEffort('high')).toBe(true);
    expect(isReasoningEffort('ultra')).toBe(false);
  });
});

describe('推理强度解析（未声明档位的模型：通用档位是正式来源，T-018c）', () => {
  it('有效档位 = 通用集 low/medium/high，声明优先且不混入通用档位', () => {
    expect(getEffectiveReasoningOptions({})).toEqual(['low', 'medium', 'high']);
    expect(getEffectiveReasoningOptions(null)).toEqual([]);
    expect(hasDeclaredReasoningOptions({})).toBe(false);
    expect(getEffectiveReasoningOptions({ reasoningEfforts: ['max'] })).toEqual(['max']);
    expect(hasDeclaredReasoningOptions({ reasoningEfforts: ['low'] })).toBe(true);
    expect(getModelReasoningOptions({ reasoningEfforts: ['low', 'ultra'] })).toEqual(['low']);
    expect(getEffectiveReasoningOptions({ reasoningEfforts: ['low', 'ultra'] })).toEqual(['low']);
  });

  it('菜单首项是「默认」，其后才是通用档位', () => {
    expect(REASONING_UNSET_LABEL).toBe('默认');
    expect(GENERIC_REASONING_MENU.map((o) => o.value)).toEqual(['', 'low', 'medium', 'high']);
    expect(GENERIC_REASONING_MENU[0].label).toBe('默认');
  });

  it('默认不选：未选择 = 不发送，绝不自动选 medium/high', () => {
    const custom = {}; // 未声明任何档位的自定义模型
    expect(resolveReasoningEffort(custom, '', false)).toBe('off');
    // 旧版「深度思考」布尔开关不再自动带出档位
    expect(resolveReasoningEffort(custom, '', true)).toBe('off');
    expect(isGenericReasoningUnset('')).toBe(true);
    expect(isGenericReasoningUnset('off')).toBe(true);
    expect(isGenericReasoningUnset('medium')).toBe(false);
  });

  it('显式选择通用档位才生效', () => {
    const custom = {};
    expect(resolveReasoningEffort(custom, 'low', false)).toBe('low');
    expect(resolveReasoningEffort(custom, 'medium', true)).toBe('medium');
    expect(resolveReasoningEffort(custom, 'high', false)).toBe('high');
    expect(resolveReasoningEffort(custom, 'off', true)).toBe('off');
  });

  it('通用集合之外的档位（max / 未知值）不发送', () => {
    expect(resolveReasoningEffort({}, 'max', false)).toBe('off');
    expect(resolveReasoningEffort({}, 'ultra', false)).toBe('off');
  });

  it('无模型时维持旧口径：不凭空发档位', () => {
    expect(resolveReasoningEffort(null, 'max', false)).toBe('off');
    expect(resolveReasoningEffort(null, 'high', false)).toBe('off');
    expect(resolveReasoningEffort(null, '', true)).toBe('high');
  });

  it('通用档位集合保持稳定（不含 off / max）', () => {
    expect(GENERIC_REASONING_OPTIONS).toEqual(['low', 'medium', 'high']);
  });
});
