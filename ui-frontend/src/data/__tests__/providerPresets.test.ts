/**
 * lookupPresetContextWindow：上下文目录兜底查询（2026-10-22）
 *
 * 背景：悬浮卡曾拿 maxTokens（8,192 输出上限）冒充「上下文」展示，
 * 与 OpenCode（models.dev 目录，Agnes 2.5 Flash = 512,000）对不上。
 * 修复后上下文三级来源：模型声明 contextWindow → 本目录 → 如实「未知」。
 * 这里钉住目录查询的匹配规则与 agnes 的对齐值。
 */
import { describe, it, expect } from 'vitest';
// T-195：供应商表已从本地删除（唯一真源 = 后端 /api/ai/providers），
// 这里只校验本地保留的**模型目录**（MODEL_PRESETS）。
import { lookupPresetContextWindow, MODEL_PRESETS } from '../providerPresets';

describe('lookupPresetContextWindow 上下文目录查询', () => {
  it('agnes-2.5-flash = 512,000（对齐 models.dev/OpenCode 口径）', () => {
    expect(lookupPresetContextWindow('agnes', 'agnes-2.5-flash')).toBe(512000);
  });

  it('精确 id 命中：nvidia 带命名空间的 id 原样匹配', () => {
    expect(lookupPresetContextWindow('nvidia', 'nvidia/nemotron-3-super-120b-a12b')).toBe(131072);
  });

  it('末段兜底：同名不带命名空间的 id 也能命中（fuzzy match on / 末段）', () => {
    expect(lookupPresetContextWindow('nvidia', 'nemotron-3-super-120b-a12b')).toBe(131072);
  });

  it('查不到如实返回 undefined（调用方显示「未知」，不冒充）', () => {
    expect(lookupPresetContextWindow('agnes', 'agnes-999-future')).toBeUndefined();
    expect(lookupPresetContextWindow('unknown_provider', 'whatever')).toBeUndefined();
    expect(lookupPresetContextWindow('agnes', '')).toBeUndefined();
  });

  it('本地保留的模型目录里，声明的 contextWindow 都是正数（防 0/负值混入）', () => {
    for (const [provider, models] of Object.entries(MODEL_PRESETS)) {
      for (const m of models) {
        if (m.contextWindow === undefined) continue;
        expect(
          m.contextWindow,
          `${provider}/${m.id} 的 contextWindow 必须为正数`,
        ).toBeGreaterThan(0);
      }
    }
  });
});
