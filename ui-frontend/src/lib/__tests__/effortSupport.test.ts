// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import {
  EFFORT_LEVELS,
  mapTierToEffort,
  normalizeLevels,
  resolveEffortSupport,
  supportsAutoThinking,
  type EffortLevel,
} from '../effortSupport';

/** 本机 model_config.json 里的 7 个模型（provider/名称），只用来喂解析器 */
const LOCAL_MODELS = [
  { provider: 'agnes', modelId: 'agnes-2.0-flash' },
  { provider: 'agnes', modelId: 'agnes-image-2.5-flash' },
  { provider: 'nvidia', modelId: 'nvidia/nemotron-3.5-lightning-30b-a3b' },
  { provider: 'custom', modelId: 'nemotron-3-nano:30b' },
  { provider: 'nvidia', modelId: 'nvidia/deepseek-ai/deepseek-v4-flash-0731', declared: ['low', 'high'] },
  { provider: 'custom', modelId: 'nemotron-3-super' },
  { provider: 'nvidia', modelId: 'nvidia/nemotron-3-super-120b-a12b' },
];

const TIERS = ['low', 'high', 'max'] as const;

describe('思考强度能力解析：一个解析器覆盖所有供应商所有模型', () => {
  it('a. 每个模型的 levels 都合法，且映射结果永远落在 levels 里', () => {
    for (const model of LOCAL_MODELS) {
      const support = resolveEffortSupport({
        provider: model.provider,
        modelId: model.modelId,
        declared: (model as { declared?: string[] }).declared,
      });
      for (const level of support.levels) {
        expect(EFFORT_LEVELS).toContain(level);
      }
      for (const tier of TIERS) {
        const { effort } = mapTierToEffort(tier, support.levels);
        if (effort !== '') expect(support.levels).toContain(effort);
      }
    }
  });

  it('b. 四个代表模型：三档 / 只支持高 / 只一档 / 完全不支持', () => {
    const three = resolveEffortSupport({ provider: 'custom', declared: ['low', 'medium', 'high'] });
    expect(three.source).toBe('model');
    expect(mapTierToEffort('max', three.levels)).toEqual({
      effort: 'high',
      note: '判定的强度超出该模型，已按它支持的最高一档发送',
    });
    expect(mapTierToEffort('low', three.levels)).toEqual({ effort: 'low', note: null });

    const onlyHigh = resolveEffortSupport({ provider: 'custom', declared: ['high'] });
    expect(onlyHigh.levels).toEqual(['high']);
    expect(mapTierToEffort('low', onlyHigh.levels).effort).toBe('high');
    expect(mapTierToEffort('max', onlyHigh.levels).note).toBe('该模型只有一个思考强度');

    const single = resolveEffortSupport({ provider: 'custom', declared: ['medium'] });
    expect(mapTierToEffort('max', single.levels)).toEqual({
      effort: 'medium',
      note: '该模型只有一个思考强度',
    });

    const none = resolveEffortSupport({ provider: 'custom', declared: [] });
    expect(none).toEqual({ levels: [], source: 'none' });
    expect(supportsAutoThinking({ provider: 'custom' })).toBe(false);
    expect(mapTierToEffort('high', none.levels)).toEqual({
      effort: '',
      note: '该模型不支持思考强度调节',
    });
  });

  it('c. 声明缺失走目录；目录也缺失走家族表；两处都没有 = 空集（不许瞎猜）', () => {
    const fromCatalog = resolveEffortSupport({ provider: 'custom', catalog: ['low', 'high'] });
    expect(fromCatalog).toEqual({ levels: ['low', 'high'], source: 'catalog' });

    const fromFamily = resolveEffortSupport({ provider: 'deepseek-account' });
    expect(fromFamily.source).toBe('family');
    expect(fromFamily.levels).toEqual(['low', 'medium', 'high']);

    const unknown = resolveEffortSupport({ provider: 'somebody-new' });
    expect(unknown).toEqual({ levels: [], source: 'none' });
    expect(supportsAutoThinking({ provider: 'somebody-new', declared: [] })).toBe(false);
  });

  it('d. 红线：任何输入组合都不会产出 levels 之外的强度', () => {
    const sets: EffortLevel[][] = [[], ['low'], ['high'], ['max'], ['low', 'high'], ['low', 'medium', 'high'], ['medium', 'max']];
    const tiers = ['low', 'high', 'max', 'trivial', '', 'UNKNOWN'];
    for (const levels of sets) {
      for (const tier of tiers) {
        const { effort } = mapTierToEffort(tier, levels);
        if (effort === '') {
          expect(levels.length).toBe(0);
        } else {
          expect(levels).toContain(effort);
        }
      }
    }
  });

  it('d2. normalizeLevels 丢掉非法值与 off', () => {
    expect(normalizeLevels(['HIGH', 'off', 'bogus', 'low', 'low'])).toEqual(['low', 'high']);
    expect(normalizeLevels('low')).toEqual([]);
  });
});
