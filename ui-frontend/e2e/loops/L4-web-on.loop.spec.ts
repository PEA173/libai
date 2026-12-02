/**
 * L4 联网开闭环：设「强制」→ 同问题 → 有来源链接（至少 1 条 http(s)）。
 * 同时断言请求体 web_search=true（与 L3 是同一处契约的另一半）。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth, setWebSearchMode } from './lib/panel';
import { APP_DB } from './lib/paths';
import { query } from './lib/db';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/components/ai/ComposerWebSearchToggle.tsx', line: 43, why: '常开态映射成 web_search=true' },
  { file: 'ui-frontend/src/api/ai.ts', line: 610, why: '流式请求体是否真的带上 web_search=true' },
  { file: 'backend/app/api/ai.py', line: 2199, why: '后端 web_flag=True 应强制先检索并标注来源' },
];

test('L4 联网开闭环：强制联网 → 有来源链接 → 落库 → 回读', async ({ page, loop, chat }) => {
  const rec = loop('L4', SUSPECTS);
  const marker = 'L4LOOP' + Date.now();
  const payloads: any[] = [];
  page.on('request', (r) => { if (r.url().includes('/chat/stream')) { try { payloads.push(r.postDataJSON()); } catch { payloads.push(null); } } });

  const answer = await rec.phase('ui', '把联网开关切到「常开」并发问', async () => {
    await openGlobalPanel(page);
    // 文案真源 plainCopy.ts:1266 是「强制」；上一版写「常开」，匹配不上。
    await setWebSearchMode(page, 'on', '强制');
    await sendChat(page, '[[web:on]] 查一下这个项目的官方文档（' + marker + '）');
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText.length, '助手正文是空的').toBeGreaterThan(0);
    return s.finalText;
  });

  await rec.phase('api', '请求体里真的带着 web_search=true', async () => {
    expect(payloads.length, '没有观察到对话流请求').toBeGreaterThan(0);
    const last = payloads[payloads.length - 1];
    expect(last.web_search, '请求体里 web_search=' + JSON.stringify(last.web_search) + '（期望 true）').toBe(true);
    rec.recordBackendRequests(['/api/ai/chat/stream']);
  });

  await rec.phase('db', '含来源链接的回答落进 app.db.chat_messages', async () => {
    const started = Date.now();
    let rows: any[] = [];
    while (Date.now() - started < 20_000) {
      rows = query(APP_DB, 'SELECT id, role, content FROM chat_messages WHERE role = ? AND content LIKE ? ORDER BY id DESC LIMIT 3', ['assistant', '%example.com%']);
      if (rows.length > 0) break;
      await page.waitForTimeout(400);
    }
    expect(rows.length, 'chat_messages 里没有含来源链接的助手消息').toBeGreaterThan(0);
  });

  await rec.phase('reload', '刷新后来源链接仍在', async () => {
    await page.reload();
    await openGlobalPanel(page);
    await expect(page.locator('.ai-message-assistant').filter({ hasText: 'example.com' }).first(), '刷新后来源链接消失').toBeVisible({ timeout: 60_000 });
  });

  expect(/https?:\/\//i.test(answer), '强制联网却没有给出任何来源链接').toBe(true);
});