/**
 * L1 对话闭环：发一句 → 流式到达（≥5 个 content 分片，间隔可辨）→ 步骤/账本有记录
 *              → 会话列表出现 → 刷新后消息还在。
 *
 * 四段断言（本单的统一口径）：
 *   ① 界面操作：真的往全局面板的输入框里打字 + 真的点发送，助手正文逐片长出来（不是一次到位）
 *   ② 后端接口：这条 POST /api/ai/chat/stream 真的发出去了，载荷形状符合契约；
 *              后续的线程落库接口 /api/chat/threads/* 返回 2xx
 *   ③ 数据落库：直接读 app.db 的 chat_messages，用户那句与助手那句都在
 *   ④ 回读界面：刷新页面再打开面板，那句话还在
 *
 * LLM 边界：模型输出由桩提供（本轮 LOOPS_LLM=stub）；界面、后端、数据库全真实。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth, lastAssistantText } from './lib/panel';
import { APP_DB } from './lib/paths';
import { query } from './lib/db';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/api/ai.ts', line: 1159, why: 'aiChatStream 的 fetch 端点与 SSE 解析（分片是否真的一片片进 UI）' },
  { file: 'ui-frontend/src/components/GlobalAIAssistant.tsx', line: 6384, why: '助手消息行渲染（正文是否逐片更新）' },
  { file: 'ui-frontend/src/api/chatThreads.ts', line: 1, why: '对话线程落库客户端（消息是否写进 chat_messages）' },
  { file: 'backend/app/api/chat_threads.py', line: 0, why: '线程与消息的后端落库实现（chat_threads / chat_messages）' },
];

/** 轮询等库里出现某条消息（客户端落库是异步的，给 20s） */
async function waitForMessage(text: string, timeoutMs = 20_000) {
  const started = Date.now();
  let lastCount = 0;
  while (Date.now() - started < timeoutMs) {
    const rows = query(APP_DB, 'SELECT id, role, content FROM chat_messages WHERE content LIKE ? ORDER BY id DESC LIMIT 5', ['%' + text + '%']);
    if (rows.length > 0) return rows;
    lastCount = query(APP_DB, 'SELECT COUNT(*) AS c FROM chat_messages')[0]?.c as number;
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error('等了 ' + timeoutMs + 'ms，chat_messages 里没有含「' + text + '」的行（当前表内共 ' + lastCount + ' 行）');
}

test('L1 对话闭环：流式到达 → 接口 → 落库 → 刷新回读', async ({ page, loop, chat }) => {
  const rec = loop('L1', SUSPECTS);
  const stamp = String(Date.now());
  const marker = 'L1LOOP' + stamp;
  const prompt = '请回一句话（' + marker + '）';

  const sentRequests: Array<{ url: string; payload: any }> = [];
  const persistResponses: Array<{ url: string; status: number }> = [];
  page.on('request', (req) => {
    const url = req.url();
    if (url.includes('/api/ai/chat/stream') || url.includes('/api/agent/chat/stream')) {
      let payload: any = null;
      try { payload = req.postDataJSON(); } catch { payload = null; }
      sentRequests.push({ url, payload });
    }
  });
  page.on('response', (res) => {
    const url = res.url();
    if (url.includes('/api/chat/threads')) persistResponses.push({ url: url.replace(/^https?:\/\/[^/]+/, ''), status: res.status() });
  });

  // ① 界面操作
  const sample = await rec.phase('ui', '全局面板输入并发送，统计助手正文的生长次数与间隔', async () => {
    await openGlobalPanel(page);
    await sendChat(page, prompt);
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText.length, '助手正文是空的：界面上没有出现任何回答').toBeGreaterThan(0);
    const growthSteps = s.lengths.filter((len, i) => i > 0 && len > s.lengths[i - 1]).length;
    expect(growthSteps, '助手正文只长了 ' + growthSteps + ' 次（长度序列 ' + JSON.stringify(s.lengths) + '）：不是流式，是一次性塞进来的').toBeGreaterThanOrEqual(5);
    const discernible = s.growthGapsMs.filter((g) => g >= 40).length;
    expect(discernible, '生长间隔不可辨：' + JSON.stringify(s.growthGapsMs) + 'ms').toBeGreaterThanOrEqual(3);
    rec.note('正文生长 ' + growthSteps + ' 次，间隔 ' + s.growthGapsMs.join('/') + 'ms');
    return s;
  });

  // ② 后端接口
  await rec.phase('api', '确认 POST /api/ai/chat/stream 真的发出且载荷合规，线程落库接口返回 2xx', async () => {
    expect(sentRequests.length, '界面上发了消息，但没有一条 /api/ai/chat/stream 请求离开页面').toBeGreaterThan(0);
    const req = sentRequests[sentRequests.length - 1];
    expect(req.url, '对话流请求打到了非预期端点：' + req.url).toContain('/api/ai/chat/stream');
    const msgs = req.payload?.messages;
    expect(Array.isArray(msgs), '对话流载荷里没有 messages 数组：' + JSON.stringify(req.payload).slice(0, 200)).toBeTruthy();
    expect(JSON.stringify(msgs), '对话流载荷里没有本次输入的那句话').toContain(marker);
    await expect
      .poll(() => persistResponses.length, { timeout: 20_000, message: '没有观察到任何 /api/chat/threads* 落库请求' })
      .toBeGreaterThan(0);
    const bad = persistResponses.filter((r) => r.status >= 400);
    expect(bad.length, '线程落库接口报错：' + JSON.stringify(bad)).toBe(0);
    rec.recordBackendRequests(['/api/ai/chat/stream', '/api/chat/threads']);
    rec.note('界面发出的对话请求：' + req.url);
    rec.note('落库接口调用：' + persistResponses.map((r) => r.url + ' → ' + r.status).join('，'));
  });

  // ③ 数据落库
  const rows = await rec.phase('db', '直接查 app.db.chat_messages：用户那句与助手那句都在', async () => {
    const mine = await waitForMessage(marker);
    expect(mine.length, 'chat_messages 里查不到本次输入').toBeGreaterThan(0);
    // 助手消息是在 done 之后由前端 appendMessage 落库的：只查一次必然撞上竞态（实测红过），要轮询。
    const head = sample.finalText.slice(0, 6);
    const started = Date.now();
    let assistant: any[] = [];
    while (Date.now() - started < 20_000) {
      assistant = query(APP_DB, 'SELECT id, content FROM chat_messages WHERE role = ? AND content LIKE ? ORDER BY id DESC LIMIT 3', ['assistant', '%' + head + '%']);
      if (assistant.length > 0) break;
      await page.waitForTimeout(400);
    }
    expect(assistant.length, '助手的回答没有落库（按正文开头「' + head + '」查不到）').toBeGreaterThan(0);
    rec.note('助手消息落库：id=' + assistant.map((r) => r.id).join(','));
    return { mine, assistant };
  });

  // ④ 回读界面
  await rec.phase('reload', '刷新页面后重新打开面板，本次那句话仍可见', async () => {
    await page.reload();
    await openGlobalPanel(page);
    await expect(page.locator('.ai-message-user').filter({ hasText: marker }).first(), '刷新后回到面板，本次输入消失了').toBeVisible({ timeout: 60_000 });
    rec.recordBackendRequests(['/api/chat/threads/resume', '/api/chat/threads']);
  });

  expect(rows.mine.length).toBeGreaterThan(0);
});