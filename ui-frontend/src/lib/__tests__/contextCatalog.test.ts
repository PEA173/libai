/**
 * contextCatalog：models.dev 上下文目录查询逻辑（2026-10-22）
 *
 * 钉住匹配规则：别名 provider → 精确 id → '/' 末段 → 跨商末段兜底 → 未命中如实 null。
 * 目录通过 __setContextCatalogForTest 注入，不触网（ensureContextCatalog 的网络层由
 * 后端代理端点承担，jsdom 不测）。
 */
import { describe, it, expect, afterEach } from 'vitest';
import {
  lookupModelsDevContext,
  __setContextCatalogForTest,
} from '../contextCatalog';

const FAKE = {
  moonshotai: {
    'kimi-k2-thinking': { context: 262144, output: 32768 },
  },
  'deepseek-ai': {
    'deepseek-v4-flash': { context: 163840, output: 8192 },
  },
  anthropic: {
    'claude-3-7-sonnet': { context: 200000, output: 64000 },
  },
};

afterEach(() => {
  __setContextCatalogForTest(null);
});

describe('lookupModelsDevContext 匹配规则', () => {
  it('目录未加载 → 如实返回 null（不冒充）', () => {
    expect(lookupModelsDevContext('kimi', 'kimi-k2-thinking')).toBeNull();
  });

  it('别名 provider（kimi→moonshotai）+ 精确 id 命中', () => {
    __setContextCatalogForTest(FAKE);
    expect(lookupModelsDevContext('kimi', 'kimi-k2-thinking')).toEqual({
      context: 262144, output: 32768,
    });
  });

  it('带命名空间的 id 在候选 provider 内精确命中', () => {
    __setContextCatalogForTest(FAKE);
    expect(lookupModelsDevContext('nvidia', 'nvidia/nemotron-3-super-120b-a12b')).toBeNull(); // 目录里没有 → null
    expect(lookupModelsDevContext('anthropic', 'claude-3-7-sonnet')?.context).toBe(200000);
  });

  it('跨商末段兜底：nvidia 名下的 deepseek-ai/xxx 在 deepseek-ai 名下找到', () => {
    __setContextCatalogForTest(FAKE);
    expect(lookupModelsDevContext('nvidia', 'deepseek-ai/deepseek-v4-flash')?.context).toBe(163840);
  });

  it('查不到 → null，绝不编数', () => {
    __setContextCatalogForTest(FAKE);
    expect(lookupModelsDevContext('agnes', 'agnes-2.5-flash')).toBeNull();
    expect(lookupModelsDevContext('kimi', 'kimi-999')).toBeNull();
  });
});
