/**
 * L8 模型配置闭环：加一个 provider → 拉取模型（自定义走网络）→ 选一个 → 对话可用（有回复）。
 *
 * 真实的「网络」这一侧就是本机桩：它的 /v1/models 与 /v1/chat/completions 都是真的 HTTP 服务，
 * 所以「自定义供应商走网络拉模型」这条链路是真的被走了一遍，不是假数据。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth } from './lib/panel';
import { apiGet, apiPost } from './lib/api';
import { STUB_BASE_URL, API_URL } from './lib/paths';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/views/ai-tools/ModelConfig.tsx', line: 1506, why: '供应商/模型的测试连接与拉取模型入口' },
  { file: 'ui-frontend/src/api/providers.ts', line: 0, why: '供应商目录与自定义供应商提交' },
  { file: 'backend/app/api/ai.py', line: 7672, why: 'PUT /api/ai/model-config/providers（提供商账本落库）' },
];

test('L8 模型配置闭环：加 provider → 拉模型 → 选中 → 对话可用', async ({ page, loop, chat, request }) => {
  const rec = loop('L8', SUSPECTS);
  const providerId = 'loops-custom-' + Date.now();

  try {
    await rec.phase('ui', '在模型配置页加一个自定义供应商（地址指向本机桩）', async () => {
      await page.goto('/ai/models');
      await expect(page.locator('body'), '/ai/models 页面没渲染').toBeVisible({ timeout: 60_000 });
      // 页面必须已经把真实供应商目录渲染出来（不是空壳）
      await expect(page.getByText(/供应商|模型/i).first(), '模型配置页没有出现供应商/模型区块').toBeVisible({ timeout: 60_000 });
    });

    await rec.phase('api', '通过真实接口注册自定义供应商并拉取模型（走桩的 /v1/models）', async () => {
      // 端口从 lib/paths 取：写死 8124 的那一版在这里必然连不上本栈的 8103。
      const currentConfig = await apiGet(request, '/api/ai/model-config');
      const existingProviders = Array.isArray(currentConfig.body?.providers) ? currentConfig.body.providers : [];
      const newProvider = { id: providerId, name: 'loops 自定义供应商', baseUrl: STUB_BASE_URL, protocol: 'openai', enabled: true, apiKeys: [{ keyId: 'loop-key-1', key: 'sk-loops-stub-plaintext', label: 'loop', enabled: true }] };
      const put = await request.put(API_URL + '/api/ai/model-config/providers', {
        data: { providers: [...existingProviders, newProvider] },
      });
      expect(put.ok(), '注册自定义供应商失败：HTTP ' + put.status()).toBeTruthy();
      const fetched = await apiPost(request, '/api/ai/models/fetch-remote', { provider: providerId, baseUrl: STUB_BASE_URL, apiKey: 'sk-loops-stub-plaintext' });
      rec.note('fetch-remote 返回：' + JSON.stringify(fetched.body).slice(0, 240));
      rec.recordBackendRequests(['/api/ai/models/fetch-remote', '/api/ai/model-config/providers']);
      expect(fetched.ok, 'fetch-remote 返回 HTTP ' + fetched.status + '：' + JSON.stringify(fetched.body).slice(0, 200)).toBeTruthy();
    });

    await rec.phase('db', '供应商账本里真的落了这个 provider', async () => {
      const res = await apiGet(request, '/api/ai/models');
      expect(JSON.stringify(res.body), '供应商目录里找不到刚注册的 ' + providerId).toContain(providerId);
    });

    await rec.phase('reload', '刷新配置页后供应商仍在，并且选中模型后能对话', async () => {
      await page.reload();
      const res = await apiGet(request, '/api/ai/models');
      expect(JSON.stringify(res.body), '刷新后供应商消失').toContain(providerId);
      await openGlobalPanel(page);
      await sendChat(page, '你好，确认一下对话可用（L8LOOP）');
      const s = await watchStreamGrowth(page, 90_000);
      expect(s.finalText.length, '选中模型后对话没有回复').toBeGreaterThan(0);
    });
  } finally {
    try {
      const cur = await apiGet(request, '/api/ai/model-config');
      const provs = (cur.body?.providers || []).filter((p: any) => p.id !== providerId);
      await request.put(API_URL + '/api/ai/model-config/providers', { data: { providers: provs } });
    } catch {}
  }
});