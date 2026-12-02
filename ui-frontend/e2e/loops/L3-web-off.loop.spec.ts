/**
 * L3 联网关闭环：设「关」→ 问需要联网的问题 → 回答明确说无法联网/不给假来源。
 *
 * 除了「回答里没有来源」，还断言请求体里真的带了 web_search=false：
 * 只测回答会把「模型碰巧没编 URL」当成「关掉了联网」，那是假绿。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth, setWebSearchMode } from './lib/panel';
import { APP_DB } from './lib/paths';
import { query } from './lib/db';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/components/ai/ComposerWebSearchToggle.tsx', line: 43, why: 'webSearchPayload：三态 → true/false/undefined 的映射' },
  { file: 'ui-frontend/src/api/ai.ts', line: 610, why: '流式请求体是否真的带上 web_search=false' },
  { file: 'backend/app/api/ai.py', line: 2199, why: '后端 web_flag 分支：False 应剔除联网工具' },
];

test('L3 联网关闭环：关掉联网 → 回答明说无法联网 → 无来源 → 落库 → 回读', async ({ page, loop, chat }) => {
  const rec = loop('L3', SUSPECTS);
  const marker = 'L3LOOP' + Date.now();
  const payloads: any[] = [];
  page.on('request', (r) => { if (r.url().includes('/chat/stream')) { try { payloads.push(r.postDataJSON()); } catch { payloads.push(null); } } });

  const answer = await rec.phase('ui', '把联网开关切到「关闭」并发问', async () => {
    await openGlobalPanel(page);
    // 三态的文案真源是 design-system/copy/plainCopy.ts:1265-1267：自判 / 强制 / 关。
  // 上一版写「关闭」，label 永远匹配不上（字符串包含），于是在这里空转四次后自己红。
  await setWebSearchMode(page, 'off', '关');
    await sendChat(page, '[[web:off]] 今天的实时汇率是多少？（' + marker + '）');
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText.length, '助手正文是空的').toBeGreaterThan(0);
    return s.finalText;
  });

  await rec.phase('api', '请求体里真的带着 web_search=false', async () => {
    expect(payloads.length, '没有观察到对话流请求').toBeGreaterThan(0);
    const last = payloads[payloads.length - 1];
    expect(last, '对话流请求体解析失败').toBeTruthy();
    expect(last.web_search, '请求体里 web_search=' + JSON.stringify(last.web_search) + '（期望 false）').toBe(false);
    rec.recordBackendRequests(['/api/ai/chat/stream']);
  });

  await rec.phase('db', '这句话与回答都落进 app.db.chat_messages', async () => {
    const started = Date.now();
    let rows: any[] = [];
    while (Date.now() - started < 20_000) {
      rows = query(APP_DB, 'SELECT id, role, content FROM chat_messages WHERE content LIKE ? ORDER BY id DESC LIMIT 5', ['%' + marker + '%']);
      if (rows.length > 0) break;
      await page.waitForTimeout(400);
    }
    expect(rows.length, 'chat_messages 里查不到本次提问').toBeGreaterThan(0);
  });

  await rec.phase('reload', '刷新后回答仍在', async () => {
    await page.reload();
    await openGlobalPanel(page);
    await expect(page.locator('.ai-message-assistant').filter({ hasText: '无法检索' }).first(), '刷新后回答消失').toBeVisible({ timeout: 60_000 });
  });

  expect(/https?:\/\//i.test(answer), '联网已关闭，回答里却出现了链接：' + answer.slice(0, 200)).toBe(false);
  expect(answer, '回答没有明说无法联网').toMatch(/无法|不能|关闭/);
});