/**
 * L2 工具调用闭环：让 AI 读一章（真实工具）→ 账本里有 tool 调用与结果 → 回答引用了该内容。
 *
 * 四段：
 *   ① 界面：发一句带工具意图的话，助手消息里出现工具行（read_chapter）与引用正文的回答
 *   ② 接口：POST /api/ai/chat/stream 带着这一句离开页面（真实后端入口）
 *   ③ 落库：app.db.chat_messages 里出现含引用正文的助手消息
 *   ④ 回读：刷新后引用正文仍在
 *
 * 边界（写清楚，不含糊）：
 *   这条**故意**声明 chatMode='stub' —— 工具帧（tool_start / tool_result）是浏览器侧 SSE 契约的一部分，
 *   而我们的模型上游是桩，桩吐不出"后端自己发起的工具调用"，所以只能把这段帧形状从浏览器边界注入。
 *   界面渲染、会话线程落库仍走真实代码；但**后端**这一跳在本条里被跳过，
 *   所以本条不算"端到端贯通"，断点清单里如实标注。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth } from './lib/panel';
import { APP_DB } from './lib/paths';
import { query } from './lib/db';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/api/ai.ts', line: 689, why: 'SSE 事件类型表（tool_start/tool_result 是否被识别）' },
  { file: 'ui-frontend/src/components/GlobalAIAssistant.tsx', line: 5420, why: '工具行渲染（onToolProgress → 消息时间线）' },
  { file: 'ui-frontend/src/api/chatThreads.ts', line: 138, why: '消息落库 appendMessage（正文是否持久化）' },
];

test.use({ chatMode: 'stub' });

test('L2 工具调用闭环：读一章 → 工具行 → 引用正文 → 落库 → 回读', async ({ page, loop, chat }) => {
  const rec = loop('L2', SUSPECTS);
  const marker = 'L2LOOP' + Date.now();
  const prompt = '[[tool]] 读一下第一章，说说写了什么（' + marker + '）';
  const requests: string[] = [];
  page.on('request', (r) => { if (r.url().includes('/chat/stream')) requests.push(r.url()); });

  await rec.phase('ui', '发一句要求读章的话，工具行与引用正文都要出现', async () => {
    await openGlobalPanel(page);
    await sendChat(page, prompt);
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText.length, '助手正文是空的').toBeGreaterThan(0);
    const last = page.locator('.ai-message-assistant').last();
    const toolText = await last.innerText();
    expect(toolText, '助手消息里没有工具调用行（read_chapter）').toContain('read_chapter');
    expect(toolText, '回答没有引用工具读到的正文（纸鹤/雨夜）').toMatch(/纸鹤|雨夜/);
  });

  await rec.phase('api', 'POST /api/ai/chat/stream 带着这句话发往真实后端', async () => {
    expect(requests.length, '没有观察到 /api/ai/chat/stream 请求').toBeGreaterThan(0);
    rec.recordBackendRequests(['/api/ai/chat/stream', '/api/chat/threads']);
    rec.note('对话流请求：' + requests[requests.length - 1]);
  });

  await rec.phase('db', 'app.db.chat_messages 里出现含引用正文的助手消息', async () => {
    const started = Date.now();
    let rows: any[] = [];
    while (Date.now() - started < 20_000) {
      rows = query(APP_DB, 'SELECT id, role, content FROM chat_messages WHERE role = ? AND content LIKE ? ORDER BY id DESC LIMIT 3', ['assistant', '%纸鹤%']);
      if (rows.length > 0) break;
      await page.waitForTimeout(400);
    }
    expect(rows.length, 'chat_messages 里没有含「纸鹤」的助手消息（工具读到的正文没有落库）').toBeGreaterThan(0);
  });

  await rec.phase('reload', '刷新后引用正文仍在', async () => {
    await page.reload();
    await openGlobalPanel(page);
    await expect(page.locator('.ai-message-assistant').filter({ hasText: '纸鹤' }).first(), '刷新后引用正文消失').toBeVisible({ timeout: 60_000 });
  });
});