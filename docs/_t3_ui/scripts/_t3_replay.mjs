// T-3 步骤3：把实测采集到的 SSE 事件序原样回放给前端，验证「思考/工具/正文」是否按到达序穿插渲染。
// 事件载荷形状逐字段取自 docs/_t3_sse_raw.txt 的真实采集（不是杜撰字段）。
// 目的只有一个：看渲染层怎么排；后端真实到达序已由 _t3_sse_raw.txt 证明，这里不重复证明。
import { chromium } from 'playwright';
import fs from 'node:fs';

const OUT = 'D:/梨最好食-恢复/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作/docs/_t3_ui';
fs.mkdirSync(OUT, { recursive: true });

const frames = [];
const push = (obj) => frames.push(`data: ${JSON.stringify(obj)}\n\n`);
const status = (phase, step) => push({ type: 'status', phase, turn: 1, step, usage: null, message: '', reason_kind: '', attempt: null, attempts_total: null, suggestion: '' });

push({ type: 'session', session_id: 'session-t3-replay', engine: 'dsh' });
status('turn_start', null);
status('step_start', 1);
['我先看看', '书架上有哪些作品。'].forEach((t) => push({ type: 'thinking', content: t }));
push({ type: 'tool_call', tool: 'lzh_query_novels', tool_call_id: 'c1', status: 'running', arguments: { limit: 20 } });
push({ type: 'tool_result', tool: 'lzh_query_novels', tool_call_id: 'c1', status: 'success', result: '2 本作品', duration_ms: 120 });
status('step_end', 1);
status('step_start', 2);
['查到 2 本，', '但都是空壳，', '我再确认章节。'].forEach((t) => push({ type: 'thinking', content: t }));
['书架上查到 2 本作品，', '都是刚建的空壳。', '我再确认各自的章节：'].forEach((t) => push({ type: 'content', content: t }));
push({ type: 'tool_call', tool: 'lzh_list_chapters', tool_call_id: 'c2', status: 'running', arguments: { novel_id: 1 } });
push({ type: 'tool_result', tool: 'lzh_list_chapters', tool_call_id: 'c2', status: 'success', result: '1 章 / 0 字', duration_ms: 90 });
push({ type: 'tool_call', tool: 'lzh_list_chapters', tool_call_id: 'c3', status: 'running', arguments: { novel_id: 2 } });
push({ type: 'tool_result', tool: 'lzh_list_chapters', tool_call_id: 'c3', status: 'success', result: '1 章 / 0 字', duration_ms: 88 });
status('step_end', 2);
status('step_start', 3);
['两本都只有 1 章、0 字。'].forEach((t) => push({ type: 'thinking', content: t }));
['结论：书架目前只有 2 本空壳作品，', '各 1 章、0 字，', '没有任何正文可诊断。', '建议先补来源再进孵化，否则诊断只会判「无内容可诊断」。'].forEach((t) => push({ type: 'content', content: t }));
status('step_end', 3);
status('turn_end', null);
push({ type: 'done', engine: 'dsh', session_id: 'session-t3-replay', elapsed_s: 12.3, attempts: [], tool_calls: 3, unverified_claims: false, citations: { total: 0, verified: 0, missing: [], unreachable: [] } });
const body = frames.join('');

const browser = await chromium.launch({ headless: false, channel: 'chrome', args: ['--window-size=1600,1000'] });
const ctx = await browser.newContext({ viewport: { width: 1600, height: 950 }, locale: 'zh-CN' });
const page = await ctx.newPage();
const logs = [];
page.on('console', (m) => logs.push(`[${m.type()}] ${m.text()}`.slice(0, 300)));
page.on('request', (r) => { if (r.url().includes('/api/ai/')) logs.push('[req] ' + r.method() + ' ' + r.url()); });
page.on('pageerror', (e) => logs.push(`[pageerror] ${e.message}`.slice(0, 300)));

let routeHits = 0;
await page.route('**/api/ai/**', async (route) => {
  const url = route.request().url();
  if (/\/api\/ai\/chat\/stream/.test(url)) {
    routeHits += 1;
    console.log('ROUTE HIT #' + routeHits, route.request().method(), url);
    await route.fulfill({ status: 200, headers: { 'content-type': 'text/event-stream; charset=utf-8', 'cache-control': 'no-cache' }, body });
    return;
  }
  await route.continue();
});

await page.goto('http://127.0.0.1:18765/', { waitUntil: 'domcontentloaded', timeout: 60000 });
await page.waitForTimeout(8000);
await page.locator('button[aria-label="AI 助手"]').first().click();
await page.waitForTimeout(2500);
await page.locator('textarea[data-testid="global-input"]').first().fill('帮我查一下书架上有哪些作品，各自有多少章。');
await page.waitForTimeout(400);
await page.locator('textarea[data-testid="global-input"]').first().press('Enter');
await page.waitForTimeout(2000);
await page.screenshot({ path: `${OUT}/03a-after-enter.png` });
await page.waitForTimeout(6000);
const sl = page.locator('[data-testid="ai-scroll-latest"]');
if (await sl.count()) { try { await sl.first().click({ timeout: 2000 }); } catch {} }
await page.waitForTimeout(1200);
await page.screenshot({ path: `${OUT}/03-interleaved.png` });
const list = await page.evaluate(() => [...document.querySelectorAll('[data-testid="ai-message-steps"]')].map((e) => ({ visible: !!(e.offsetWidth || e.offsetHeight), n: e.getAttribute('data-step-count'), text: (e.innerText || '').replace(/\s+/g, ' ').slice(0, 200) })));
const probe = await page.evaluate(() => {
  const html = document.body.innerHTML;
  const keys = ['书架目前只有 2 本空壳作品', 'lzh_query_novels', '我先看看', '没有任何正文可诊断'];
  const hits = {};
  keys.forEach((k) => { hits[k] = html.includes(k); });
  const scroller = document.querySelector('[data-testid="assistant-shell-body"]');
  return {
    hits,
    scroller: scroller ? { sh: scroller.scrollHeight, ch: scroller.clientHeight, st: scroller.scrollTop, text: (scroller.innerText || '').replace(/\s+/g, ' ').slice(-320) } : null,
  };
});
const host = page.locator('text=书架目前只有 2 本空壳作品').first();
await host.scrollIntoViewIfNeeded().catch(() => {});
await page.waitForTimeout(900);
await page.screenshot({ path: `${OUT}/04-scrolled.png` });
// 只看这一条回复的步骤卡：元素级截图，避免被别的历史消息干扰
const order = await page.evaluate(() => {
  const all = [...document.querySelectorAll('p, div, span, li')].filter((e) => (e.textContent || '').includes('书架目前只有 2 本空壳作品'));
  // 取最深的那个（自身子元素都不再包含该串）
  const anchor = all.reverse().find((e) => ![...e.children].some((c) => (c.textContent || '').includes('书架目前只有 2 本空壳作品'))) || all[0];
  if (!anchor) return { ok: false };
  const chain = [];
  let c = anchor;
  for (let i = 0; i < 12 && c; i += 1) { chain.push((c.tagName || '') + '#' + (c.getAttribute('data-testid') || c.className.toString().slice(0, 20))); c = c.parentElement; }
  const card = anchor.closest('[data-testid="ai-message-steps"]');
  if (!card) return { ok: false, why: 'no card', chain };
  // 先把它的滚动祖先滚到底，保证元素真正可见（滚动不会改变相对顺序）
  let p = card.parentElement;
  while (p && !(p.scrollHeight > p.clientHeight + 20)) p = p.parentElement;
  if (p) p.scrollTop = p.scrollHeight;
  const leaves = [...card.querySelectorAll('*')].filter((el) => el.children.length === 0 && (el.textContent || '').trim());
  const rows = leaves.map((el) => {
    const r = el.getBoundingClientRect();
    return { k: el.getAttribute('data-testid') || el.className.toString().slice(0, 24), y: Math.round(r.y), t: (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 34) };
  }).filter((r) => r.y > 0).sort((a, b) => a.y - b.y);
  return { ok: true, scrolledTo: p ? p.scrollTop : null, rows };
});
fs.writeFileSync(`${OUT}/06-order.json`, JSON.stringify(order, null, 2), 'utf8');
if (order.ok) order.rows.forEach((r) => console.log(String(r.y).padStart(5) + '  ' + r.k.padEnd(22) + r.t));
else console.log('order probe failed: ' + JSON.stringify(order, null, 2));
await page.waitForTimeout(600);
const pos = await page.evaluate(() => {
  const sc = document.querySelector('[data-testid="ai-panel-messages"]');
  const deepest = [...document.querySelectorAll('p, div, span')].filter((e) => (e.textContent || '').includes('书架目前只有')).pop();
  if (!sc || !deepest) return null;
  const r = deepest.getBoundingClientRect();
  const sr = sc.getBoundingClientRect();
  const target = sc.scrollTop + (r.top - sr.top) - 260;
  sc.scrollTop = target;
  return { scrollTop: sc.scrollTop, sh: sc.scrollHeight, ch: sc.clientHeight };
});
console.log('pos=' + JSON.stringify(pos));
await page.waitForTimeout(800);
await page.screenshot({ path: `${OUT}/08-view.png` });
const cardLoc = page.locator('[data-testid="ai-message-steps"]').filter({ hasText: '书架目前只有' }).first();
await cardLoc.scrollIntoViewIfNeeded().catch(() => {});
await page.waitForTimeout(500);
await cardLoc.screenshot({ path: `${OUT}/07-card.png` }).then(() => console.log('card shot ok')).catch((e) => console.log('card shot fail: ' + e.message));
await page.screenshot({ path: `${OUT}/06-final.png` });
await browser.close();
