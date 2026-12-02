/**
 * P0-A 验收点①：历史 localStorage 明文清除（真实 store 集成验证）
 *
 * 预置一个"已存在且含 models[].apiKey 明文"的 settings-storage-v9.3，
 * 再引入真实 useSettingsStore 触发 persist rehydrate。
 * 断言：
 *   1. store 运行时 models 不出现明文 apiKey；
 *   2. zustand 因 version 升级以 migrate 清洗后的数据重写存储，随后读到的存储不含 apiKey 明文。
 */
// @vitest-environment jsdom
import { describe, it, expect, beforeAll } from 'vitest';

const STORAGE_KEY = 'settings-storage-v9.3';
const STORAGE_VERSION = 3; // 与 store persist 配置同步

function makeHistoryWithPlaintext(): string {
  return JSON.stringify({
    state: {
      models: [
        {
          id: 'm-plain',
          name: 'm-plain',
          provider: 'deepseek',
          model: 'deepseek-chat',
          apiKey: 'sk-TOP-SECRET-history-plaintext',
          apiKeys: [{ keyId: 'k1', key: 'sk-TOP-SECRET-history-plaintext', label: '主密钥', enabled: true }],
          baseUrl: 'https://api.deepseek.com',
          maxTokens: 8192,
          temperature: 0.7,
          isDefault: true,
        },
        { id: 'm-ollama', name: 'm-ollama', provider: 'ollama', apiKey: '', baseUrl: '', maxTokens: 4096, temperature: 0.7 },
      ],
      currentModelId: 'm-plain',
      theme: 'dark',
    },
    version: STORAGE_VERSION - 1, // 旧 version → 触发 migrate
  });
}

describe('P0-A 历史明文清除（真实 rehydrate）', () => {
  let storeModule: any;

  beforeAll(async () => {
    // 关键：必须在 import store 前把含明文的历史写入 localStorage
    window.localStorage.setItem(STORAGE_KEY, makeHistoryWithPlaintext());
    storeModule = await import('../useSettingsStore');
  });

  it('rehydrate 后运行时 models 不含 apiKey 明文', () => {
    const models = storeModule.useSettingsStore.getState().models;
    const plainModel = models.find((m: any) => m.id === 'm-plain');
    // 运行时 apiKey 应为 undefined（v9.3 迁移删除了明文）；历史遗留的 pool 密钥不应出现在 apiKey 上
    expect(plainModel).toBeDefined();
    expect((plainModel as any).apiKey).toBeUndefined();
  });

  it('rehydrate 后持久化存储被重写，不再含 apiKey 明文', async () => {
    // zustand persist 在 version 变化 + rehydrate 完成后会以 migrate 输出重写。轮询等待写入完成。
    const raw = window.localStorage.getItem(STORAGE_KEY);
    expect(raw).toBeTruthy();
    const parsed = JSON.parse(raw!);
    expect(parsed.version).toBe(STORAGE_VERSION);
    const m = parsed.state.models.find((x: any) => x.id === 'm-plain');
    // 全项目不允许任何 models[].apiKey 明文残留
    expect(m).toBeDefined();
    for (const mod of parsed.state.models) {
      expect(mod.apiKey).toBeUndefined();
      // apiKeys 池同样不允许明文 key 与增量标记残留（仅保留 keyId/maskedKey/label/enabled）
      for (const k of mod.apiKeys || []) {
        expect(k.key).toBeUndefined();
        expect(k.keep).toBeUndefined();
        expect(k.replace).toBeUndefined();
        expect(k.delete).toBeUndefined();
      }
    }
  });
});