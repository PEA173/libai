/**
 * T-452 回归护卫：① 助手消息落库（含失败轮次）  ② 流式按帧进 DOM
 *
 * 为什么这条用 chatMode=stub 边界（与 L2 同一个理由）：
 *   L1/L3 走的是 real 边界（浏览器 → 我们的后端 → DSH 内核 → 模型）。实测那条链上
 *   内核那一轮直接 nonzero_exit（见 .artifacts/backend.log），后端**一个 content 帧都没发**
 *   —— 于是 real 边界测不到「前端按帧渲染」与「助手消息落库」这两件事本身。
 *   本 spec 把模型边界挪到桩（跳过后端），**界面、落库、回读仍然全真实**：
 *   桩的 12 个 content 帧是真实 TCP 分片（lib/llmStub.ts，180ms 间隔），
 *   /api/chat/threads/* 打到真后端写真 app.db。这样"帧数 vs DOM 增长次数"才有可比数字。
 *
 * 失败轮次（T-452 第 ③ 条）用一帧 error 事件桩出来：一轮以失败收尾时，
 * 库里必须仍然有一条带原因的行 —— 否则用户刷新后以为那句话压根没发过。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth } from './lib/panel';
import { APP_DB } from './lib/paths';
import { query } from './lib/db';
import type { Suspect } from './lib/evidence';

/**
 * 模型边界：real（默认，浏览器 → 我们的后端 → 内核 → 模型桩）。
 *
 * 上一版这条用 chatMode='stub'（浏览器侧把请求改道到桩、跳过我们的后端），实测那条
 * 改道在浏览器里**根本没吐帧**（桩侧 contentChunks=0），于是 auto 通道 3s 后自动切到
 * WS /api/ai/chat/ws（这条没被改道），测出来的其实是真内核那条链 ——
 * "帧数 0 而 DOM 长了 8 次"就是这么来的：仪器读错了地方，不是产品合并了分片。
 *
 * 现在改成 real：只在模型上游这一段是桩，后端、内核、落库、界面全真。
 * 帧数不再问桩要，而是**数本轮 SSE 响应体里的 content 帧**（见 api 段）。
 */

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/components/GlobalAIAssistant.tsx', line: 1940, why: 'saveSessionInState 的落库过滤（done/error 是否都写进线程表）' },
  { file: 'ui-frontend/src/components/ai/useChatThread.ts', line: 108, why: 'persist：msg_key 幂等 + 失败重试' },
  { file: 'ui-frontend/src/api/chatThreads.ts', line: 140, why: 'appendMessage 落库客户端' },
  { file: 'ui-frontend/src/api/ai.ts', line: 1201, why: 'SSE content 帧解析 → onChunk（是否逐帧回调）' },
];

/** 轮询等某条消息出现（客户端落库是异步的） */
async function waitForRow(where: string, params: any[], timeoutMs = 20_000) {
  const started = Date.now();
  let last = 0;
  while (Date.now() - started < timeoutMs) {
    const rows = query(APP_DB, 'SELECT id, role, content FROM chat_messages WHERE ' + where + ' ORDER BY id DESC LIMIT 5', params);
    if (rows.length > 0) return rows;
    last = (query(APP_DB, 'SELECT COUNT(*) AS c FROM chat_messages')[0]?.c as number) || 0;
  }
  throw new Error('等了 ' + timeoutMs + 'ms 仍未命中「' + where + '」（表内现共 ' + last + ' 行）');
}

test('T452-A 流式按帧进 DOM + 一轮结束助手消息落库 + 刷新可读回', async ({ page, loop }) => {
  const rec = loop('T452-A', SUSPECTS);
  const marker = 'T452A' + Date.now();
  const prompt = '请回一句话（' + marker + '）';

  // 固定走 SSE：auto 在首帧 3s 内没东西时会切到 WS，切换后响应体就拿不到了，
  // 而这里要的正是"后端这一轮发了多少 content 帧"这个可数的数。
  await page.addInitScript(() => {
    try {
      localStorage.setItem('ai_panel_chat_transport', 'sse');
    } catch {
      /* 隐私模式：写不进去就让断言红在具体数字上 */
    }
  });

  /** 本轮 /api/ai/chat/stream 的响应体：数 "type":"content" 的出现次数 = 后端发出的正文帧数 */
  const sseBodies: string[] = [];
  page.on('response', (res) => {
    if (!res.url().includes('/api/ai/chat/stream')) return;
    res
      .text()
      .then((body) => sseBodies.push(body))
      .catch(() => {
        /* 流被中止：留下空证据，断言会说出"没数到" */
      });
  });

  const sample = await rec.phase('ui', '发一句话，统计助手正文的生长次数与间隔', async () => {
    await openGlobalPanel(page);
    await page.evaluate(() => {
      try {
        localStorage.setItem('ai_panel_chat_transport', 'sse');
      } catch {}
    });
    await sendChat(page, prompt);
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText.length, '助手正文是空的').toBeGreaterThan(0);
    const growthSteps = s.lengths.filter((len, i) => i > 0 && len > s.lengths[i - 1]).length;
    rec.note('DOM 长度序列=' + JSON.stringify(s.lengths) + '；生长间隔=' + s.growthGapsMs.join('/') + 'ms');
    return s;
  });

  // 帧数与增长次数的对比放在 ui 段之后单独一段：两个数字都要真的数出来，
  // 数不出来（帧数 0）就是取证失败，不许当成"产品合并了"。
  const frames = await rec.phase('api', '后端发出的 content 帧数 vs 前端 DOM 增长次数', async () => {
    for (let i = 0; i < 25; i++) {
      if (sseBodies.length > 0 && sseBodies.some((b) => b.includes('"type":"content"') || b.includes('"type": "content"'))) {
        break;
      }
      await page.waitForTimeout(200);
    }
    const bodies = sseBodies.filter((b) => b.includes('"type":"content"') || b.includes('"type": "content"'));
    expect(sseBodies.length, '没采到本轮 /api/ai/chat/stream 的响应体').toBeGreaterThan(0);
    const body = bodies[bodies.length - 1] || sseBodies[sseBodies.length - 1];
    const n = (body.match(/"type"\s*:\s*"content"/g) || []).length;
    const growthSteps = sample.lengths.filter((len, i) => i > 0 && len > sample.lengths[i - 1]).length;
    rec.note('后端 content 帧数=' + n + '；前端 DOM 增长次数=' + growthSteps);
    expect(n, '后端这一轮一个 content 帧都没发（内核没出字，先查内核日志）').toBeGreaterThan(0);
    return { frames: n, growthSteps };
  });

  await rec.phase('ratio', '增长次数与帧数同量级（1:1 ~ 1:3），且 ≥8 次', async () => {
    const { frames: n, growthSteps } = frames;
    expect(growthSteps, '助手正文只长了 ' + growthSteps + ' 次（长度序列 ' + JSON.stringify(sample.lengths) + '）').toBeGreaterThanOrEqual(8);
    // 允许节流把 2~3 帧并成一次渲染（1:1 ~ 1:3），但不允许"整段一次性到位"
    expect(growthSteps, '帧数 ' + n + ' 而 DOM 只长了 ' + growthSteps + ' 次：前端把多帧合并了').toBeGreaterThanOrEqual(Math.ceil(n / 3));
  });

  await rec.phase('db', '直接查 app.db.chat_messages：用户那句与助手那句各一行', async () => {
    const mine = await waitForRow('role = ? AND content LIKE ?', ['user', '%' + marker + '%']);
    const head = sample.finalText.slice(0, 6);
    const assistant = await waitForRow('role = ? AND content LIKE ?', ['assistant', '%' + head + '%']);
    rec.note('用户行 id=' + mine.map((r: any) => r.id).join(',') + '；助手行 id=' + assistant.map((r: any) => r.id).join(','));
    return { mine, assistant };
  });

  await rec.phase('reload', '刷新后本次问答仍在', async () => {
    await page.reload();
    await openGlobalPanel(page);
    await expect(page.locator('.ai-message-user').filter({ hasText: marker }).first(), '刷新后本次输入消失了').toBeVisible({ timeout: 60_000 });
    await expect(page.locator('.ai-message-assistant').filter({ hasText: sample.finalText.slice(0, 6) }).first(), '刷新后助手回答消失了').toBeVisible({ timeout: 60_000 });
  });
});

test('T452-B 失败轮次也落库：一轮以 error 收尾，库里仍有一条带原因的行', async ({ page, loop }) => {
  const rec = loop('T452-B', SUSPECTS);
  const marker = 'T452B' + Date.now();
  const FAIL_TEXT = '模型服务这一轮没跑完';

  // 固定走 SSE：避免切到 WS 导致 mock 拦截失效
  await page.addInitScript(() => {
    try {
      localStorage.setItem('ai_panel_chat_transport', 'sse');
    } catch {
      /* 隐私模式 */
    }
  });

  // 桩一帧 error：与后端内核失败时发的形状一致（ai.py:3438 emit("error", {content, suggestion})）
  await page.route('**/api/ai/chat/stream', async (route) => {
    await route.fulfill({
      status: 200,
      headers: { 'content-type': 'text/event-stream; charset=utf-8', 'cache-control': 'no-cache' },
      body:
        'data: ' + JSON.stringify({ type: 'error', content: FAIL_TEXT, suggestion: '请稍后再试', reason_kind: 'resident_error' }) + '\n\n',
    });
  });

  const beforeId = Number((query(APP_DB, 'SELECT COALESCE(MAX(id),0) AS m FROM chat_messages')[0] as any)?.m || 0);

  const shown = await rec.phase('ui', '发一句话，后端回一帧 error，界面出现失败气泡', async () => {
    await page.evaluate(() => {
      try {
        localStorage.setItem('ai_panel_chat_transport', 'sse');
      } catch {}
    });
    await openGlobalPanel(page);
    await sendChat(page, '这会失败的一句话（' + marker + '）');
    // 「失败落地」的判据是那条错误提示，等后端给出的原因正文上屏（不被「正在思考」蒙混）：
    const bubble = page.locator('.ai-message-assistant').last();
    await expect(
      bubble,
      '失败轮次界面上没有出现失败提示',
    ).toContainText(FAIL_TEXT, { timeout: 60_000 });
    const text = (await bubble.innerText()).trim();
    // 现场取证：会话里的这条消息到底存了什么（内容为空就说明失败原因没写进消息本身）
    const state = await page.evaluate(() => {
      try {
        const raw = localStorage.getItem('global_chat_sessions') || '[]';
        const sessions = JSON.parse(raw) as Array<{ messages?: Array<any> }>;
        const msgs = sessions.flatMap((s) => s.messages || []);
        const last = msgs.filter((m) => m && m.role === 'assistant').slice(-1)[0];
        return last ? { status: last.status, content: String(last.content || ''), errorKind: last.errorKind } : null;
      } catch {
        return null;
      }
    });
    rec.note('失败气泡正文：' + JSON.stringify(text));
    rec.note('会话里的失败消息：' + JSON.stringify(state));
    return text;
  });

  await rec.phase('db', '失败轮次仍写进 chat_messages（带失败原因）', async () => {
    const mine = await waitForRow('role = ? AND content LIKE ?', ['user', '%' + marker + '%']);
    // 只认本轮新增的助手行（id > 发送前的最大 id）：上一轮留下的行不算数。
    const assistant = await waitForRow(
      "role = ? AND content <> '' AND id > ?",
      ['assistant', String(beforeId)],
    );
    // 轮次事实也要落库（T-452 ①：内容 / 模型 / 耗时 / 失败原因）
    const meta = query(APP_DB, 'SELECT meta FROM chat_messages WHERE id = ?', [assistant[0].id])[0] as any;
    rec.note('失败行 meta：' + JSON.stringify(String(meta?.meta || '')));
    rec.note('用户行 id=' + mine.map((r: any) => r.id).join(',') + '；失败行 id=' + assistant.map((r: any) => r.id).join(','));
    rec.note('失败行正文前 80 字：' + JSON.stringify(String(assistant[0]?.content || '').slice(0, 80)));
    // 判据落在"库里那条带不带失败原因"：这正是工单 ③ 要的（刷新后不会以为没发过）
    expect(
      String(assistant[0]?.content || '').includes(FAIL_TEXT),
      '库里那条失败行没有带后端给出的原因：「' + String(assistant[0]?.content || '').slice(0, 80) + '」',
    ).toBe(true);
    expect(shown.length, '界面上那条失败气泡是空的').toBeGreaterThan(0);
  });

  await rec.phase('reload', '刷新后失败那条仍在（用户不会以为没发过）', async () => {
    await page.reload();
    await openGlobalPanel(page);
    await expect(page.locator('.ai-message-user').filter({ hasText: marker }).first(), '刷新后本次输入消失了').toBeVisible({ timeout: 60_000 });
    await expect(page.locator('.ai-message-assistant').filter({ hasText: shown.slice(0, 4) }).first(), '刷新后失败轮次消失了').toBeVisible({ timeout: 60_000 });
  });
});
