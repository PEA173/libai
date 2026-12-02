/**
 * ③ 硬约束① 防陈旧覆盖（market/ranking dirty 标记）：
 *
 * 1. 未编辑（非脏）时，任意 settings 同步的 PUT body **不含** market/ranking 字段
 *    → 后端 reason=not_sent，Registry 已发布内容不会被 store 陈旧值静默覆盖；
 * 2. 用户编辑后置脏，该字段才随 PUT 携带；
 * 3. 后端 registry_sync 确认落版（synced/unchanged）后清脏——后续同步回归不携带；
 * 4. 后端同步失败（error）保留脏标记 → 下次同步自动重试，编辑不丢；
 * 5. hydration（GET 回读）不回滚脏字段。
 */
// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from 'vitest';

const STORAGE_KEY = 'settings-storage-v9.3';

type PutBody = Record<string, any>;
let putBodies: PutBody[] = [];
let nextPutResponse: { ok: boolean; json: any };

function mockFetch() {
  putBodies = [];
  vi.stubGlobal('fetch', vi.fn(async (input: any, init?: any) => {
    const url = String(input);
    if (init?.method === 'PUT' && url.includes('/api/ai/model-config')) {
      putBodies.push(JSON.parse(init.body));
      return {
        ok: nextPutResponse.ok,
        json: async () => nextPutResponse.json,
      } as Response;
    }
    if (url.includes('/api/ai/model-config')) {
      return {
        ok: true,
        json: async () => ({ marketAnalysisPrompt: 'REGISTRY_FROM_SERVER', rankingAnalysisPrompt: '' }),
      } as Response;
    }
    return { ok: true, json: async () => ({}) } as Response;
  }));
}

async function loadStore() {
  window.localStorage.removeItem(STORAGE_KEY);
  const mod = await import('../useSettingsStore');
  return mod.useSettingsStore;
}

describe('③ market/ranking dirty 标记（防陈旧值覆盖 Registry）', () => {
  beforeEach(() => {
    nextPutResponse = {
      ok: true,
      json: {
        code: 0,
        message: '配置已保存',
        registry_sync: {
          market_analysis_prompt: { synced: true, version: 2, reason: 'draft_created_and_published' },
          ranking_analysis_prompt: { synced: true, version: 2, reason: 'draft_created_and_published' },
        },
      },
    };
    mockFetch();
  });

  it('非脏字段不随 PUT 携带（任一其它设置变更的全量同步也不带）', async () => {
    const store = await loadStore();
    // 用户只改了扫榜提示词（非 Registry 管理字段）→ 触发一次全量同步
    store.getState().setRankingScanPrompt('扫榜新值');
    await new Promise((r) => setTimeout(r, 0));

    expect(putBodies.length).toBeGreaterThan(0);
    const body = putBodies[putBodies.length - 1];
    expect(body.marketAnalysisPrompt).toBeUndefined();
    expect(body.rankingAnalysisPrompt).toBeUndefined();
    expect(body.rankingScanPrompt).toBe('扫榜新值');
    expect(store.getState()._dirtyPrompts).toEqual([]);
  });

  it('编辑 ranking 后置脏、字段随 PUT 携带；registry_sync 确认后清脏', async () => {
    const store = await loadStore();
    store.getState().setRankingAnalysisPrompt('排行榜分析-用户编辑版');
    // setter 是同步的：POST 前脏标记必须已置位（此时尚未 await 响应）
    expect(store.getState()._dirtyPrompts).toContain('rankingAnalysisPrompt');
    await new Promise((r) => setTimeout(r, 0));

    const body = putBodies[putBodies.length - 1];
    expect(body.rankingAnalysisPrompt).toBe('排行榜分析-用户编辑版');
    // market 未编辑 → 仍不携带（不会把 market 的陈旧 store 值一起带上）
    expect(body.marketAnalysisPrompt).toBeUndefined();
    // 后端确认 synced → 清脏
    expect(store.getState()._dirtyPrompts).not.toContain('rankingAnalysisPrompt');
  });

  it('后端 Registry 同步失败 → 保留脏标记（下次同步重试，编辑不丢）', async () => {
    nextPutResponse.json.registry_sync.ranking_analysis_prompt = {
      synced: false, reason: 'error: db locked',
    };
    const store = await loadStore();
    store.getState().setRankingAnalysisPrompt('失败重试版');
    await new Promise((r) => setTimeout(r, 0));

    expect(store.getState()._dirtyPrompts).toContain('rankingAnalysisPrompt');
    // 重试：再触发任意同步，字段仍携带
    store.getState().setRankingScanPrompt('扫榜二次');
    await new Promise((r) => setTimeout(r, 0));
    const body = putBodies[putBodies.length - 1];
    expect(body.rankingAnalysisPrompt).toBe('失败重试版');
  });

  it('unchanged（内容已在 Registry）也算确认，清脏', async () => {
    nextPutResponse.json.registry_sync.market_analysis_prompt = {
      synced: false, reason: 'unchanged',
    };
    const store = await loadStore();
    store.getState().setMarketAnalysisPrompt('市场分析-用户编辑版');
    await new Promise((r) => setTimeout(r, 0));

    const body = putBodies[putBodies.length - 1];
    expect(body.marketAnalysisPrompt).toBe('市场分析-用户编辑版');
    expect(store.getState()._dirtyPrompts).not.toContain('marketAnalysisPrompt');
  });

  it('脏字段不被 GET hydration 回滚（防编辑中被服务器旧值冲掉）', async () => {
    nextPutResponse.json.registry_sync.ranking_analysis_prompt = {
      synced: false, reason: 'error: timeout',
    };
    const store = await loadStore();
    store.getState().setRankingAnalysisPrompt('编辑中-未确认');
    await new Promise((r) => setTimeout(r, 0));
    expect(store.getState()._dirtyPrompts).toContain('rankingAnalysisPrompt');

    // 模拟 fetchModels hydration：服务器仍返回旧值
    await store.getState().fetchModels();
    expect(store.getState().rankingAnalysisPrompt).toBe('编辑中-未确认');
  });

  it('dirty 标记不持久化（跨会话无编辑语义，重启归零）', async () => {
    const store = await loadStore();
    store.getState().setRankingAnalysisPrompt('会话内编辑');
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      expect(parsed.state._dirtyPrompts).toBeUndefined();
    }
  });
});
