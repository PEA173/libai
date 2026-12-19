/**
 * 回落与功能域模型（残留第 7 项前端部分）：
 * - readFallbackChain 只留 provider/modelId/enabled，绝不把 apiKey 带进界面状态；
 * - FEATURE_DOMAINS 键集合与 useSettingsStore.setFeatureModelMapping 的 VALID_DOMAINS 一致；
 * - 英伟达预设默认模型与后端收敛口径一致，不再是旧 meta/llama-3-70b-instruct。
 */
import { describe, it, expect } from 'vitest';
import {
  FEATURE_DOMAINS,
  FEATURE_DOMAIN_CAPABILITY,
  PRESET_MODEL_DEFAULTS,
  readFallbackChain,
} from '../modelConfigHelpers';

describe('readFallbackChain', () => {
  it('读 data.fallbackChain 且剥掉 apiKey/baseUrl', () => {
    const out = readFallbackChain({
      code: 0,
      data: {
        fallbackChain: [
          { provider: 'nvidia', modelId: 'nvidia/nemotron-3.5-lightning-30b-a3b', baseUrl: 'https://x', apiKey: 'secret' },
          { provider: 'agnes', modelId: 'agnes-2.5-flash', enabled: false, apiKey: 'secret2' },
          { provider: '', modelId: 'broken' },
          'junk',
        ],
      },
    });
    expect(out).toEqual([
      { provider: 'nvidia', modelId: 'nvidia/nemotron-3.5-lightning-30b-a3b', enabled: true },
      { provider: 'agnes', modelId: 'agnes-2.5-flash', enabled: false },
    ]);
    expect(JSON.stringify(out)).not.toContain('secret');
  });

  it('后端没给该段返回 null，明确为空返回 []', () => {
    expect(readFallbackChain({ code: 0, data: {} })).toBeNull();
    expect(readFallbackChain(null)).toBeNull();
    expect(readFallbackChain({ data: { fallbackChain: [] } })).toEqual([]);
  });
});

describe('FEATURE_DOMAINS', () => {
  it('键集合与 store VALID_DOMAINS 一致且每个域有能力口径', () => {
    expect(FEATURE_DOMAINS.map((d) => d.key).sort()).toEqual(
      ['cover_design', 'lightweight_inspiration', 'main_creation', 'super_brain', 'video_gen'],
    );
    for (const d of FEATURE_DOMAINS) {
      expect(FEATURE_DOMAIN_CAPABILITY[d.key]).toBeTruthy();
    }
    expect(FEATURE_DOMAIN_CAPABILITY.cover_design).toBe('image');
    expect(FEATURE_DOMAIN_CAPABILITY.video_gen).toBe('video');
  });
});

describe('英伟达预设默认模型', () => {
  it('与后端收敛值一致（nemotron-3.5-lightning），不是旧 llama-3-70b', () => {
    expect(PRESET_MODEL_DEFAULTS.nvidia.modelId).toBe('nvidia/nemotron-3.5-lightning-30b-a3b');
  });
});
