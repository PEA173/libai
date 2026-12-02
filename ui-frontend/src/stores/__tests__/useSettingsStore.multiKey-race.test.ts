/**
 * 竞态回归测试：修复前 handleSave 里 updateModel 是 fire-and-forget，
 * 随后 fetchModels() 的 GET 可能先于 PUT 完成 → 拉到旧配置，覆盖 store，新密钥丢失。
 *
 * 修复：updateModel/addModel 返回 PUT 的 promise，handleSave 先 await 保存完成，
 * 再 fetchModels——保证 GET 发生在 PUT 落盘之后。
 */
// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from 'vitest';

const fetchMock = vi.fn();
(globalThis as any).fetch = fetchMock;

// 记录后端已保存的密钥状态（模拟持久层，随 PUT 更新、GET 读取最新）
let backendKeys: string[] = ['k1'];

describe('多密钥保存后 fetchModels 竞态（已修复）', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    localStorage.clear();
  });

  it('await 保存完成后再 fetchModels → 新密钥 k2 不丢', async () => {
    fetchMock.mockImplementation((url: string, init?: any) => {
      void url;
      if (init?.method === 'PUT') {
        // PUT：把 store 提交的 apiKeys.keyId 持久化到后端
        const body = JSON.parse(init.body as string);
        const submittedModel = body.models[0];
        backendKeys = (submittedModel.apiKeys || []).map((k: any) => k.keyId);
        // PUT 有真实网络延迟，用微任务让 GET 先排队但被 await 挡住
        return new Promise((res) => setTimeout(() => res({ ok: true, json: () => Promise.resolve({}) }), 5));
      }
      // GET 返回后端最新已保存的密钥
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          data: {
            models: [{ id: 'm1', apiKeys: backendKeys.map((keyId) => ({ keyId })), baseUrl: '', model: 'x' }],
            defaultModelId: 'm1',
          },
        }),
      });
    });

    const store = await import('../useSettingsStore');
    const s = store.useSettingsStore;
    // 每条都带明文 key：P0-A 之后 syncSettingsToBackend 只提交含 key 的 apiKeys
    // （防止空池覆盖后端已加密的密钥），fixture 若只给 keyId 会被整条过滤掉，
    // 测出来的是"密钥保护生效"，不是竞态。
    s.setState({
      models: [{
        id: 'm1', name: 'm1', provider: 'deepseek', model: 'x',
        baseUrl: '', maxTokens: 8192, temperature: 0.7,
        apiKeys: [
          { keyId: 'k1', label: 'A', enabled: true, key: 'sk-111' },
          { keyId: 'k2', label: 'B', enabled: true, key: 'sk-222' },   // 刚新增
        ],
      }],
      currentModelId: 'm1',
    });

    // 修复后的 handleSave 顺序：先 await updateModel（PUT 完成）→ 再 fetchModels
    await s.getState().updateModel('m1', {
      apiKeys: [
        { keyId: 'k1', label: 'A', enabled: true, key: 'sk-111' },
        { keyId: 'k2', label: 'B', enabled: true, key: 'sk-222' },
      ],
    });
    await s.getState().fetchModels();

    const keyIds = (s.getState().models[0].apiKeys || []).map((k: any) => k.keyId);
    console.log('[修复] fetchModels 后 keyIds =', keyIds);
    expect(keyIds).toContain('k1');
    expect(keyIds).toContain('k2');   // 修复后不丢
  });
});