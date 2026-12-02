import { describe, expect, it } from 'vitest';
import { pickSessionModel } from '../sessionModel';

const model = (id: string, provider: string) => ({ id, provider, model: id });

describe('P1-4 会话级模型', () => {
  it('按 (id, provider) 精确匹配，同 id 跨供应商不串台', () => {
    const models = [model('gemini-3.8-flash', 'google'), model('gemini-3.8-flash', 'custom')];
    expect(pickSessionModel({ model: 'gemini-3.8-flash', modelProvider: 'custom' }, models)?.provider)
      .toBe('custom');
    expect(pickSessionModel({ model: 'gemini-3.8-flash', modelProvider: 'google' }, models)?.provider)
      .toBe('google');
  });

  it('provider 没记录时退回同 id', () => {
    const models = [model('x-deepseek-v4.1-flash', 'custom')];
    expect(pickSessionModel({ model: 'x-deepseek-v4.1-flash' }, models)?.provider).toBe('custom');
  });

  it('会话没有模型 / 模型已被删除 → 返回 null（由调用方回落全局）', () => {
    expect(pickSessionModel({}, [model('a', 'p')])).toBeNull();
    expect(pickSessionModel({ model: 'gone', modelProvider: 'p' }, [model('a', 'p')])).toBeNull();
    expect(pickSessionModel(null, [model('a', 'p')])).toBeNull();
  });
});
