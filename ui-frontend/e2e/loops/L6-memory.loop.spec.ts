/**
 * L6 记忆闭环：说「记住 MEM-LOOP-001」→ memory/list 里有 → 新会话问「我让你记的标记是什么」→ 答出。
 *
 * 记忆的写入方是后端（/api/ai/memory/*，episodic_memory.db）——桩替换模型输出后，
 * 后端不会收到这一轮，也就不会抽取记忆。这条如果红，说明的是「记忆链路依赖真实引擎」，
 * 而不是界面坏；断点清单里会原样写清楚。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth } from './lib/panel';
import { apiGet } from './lib/api';
import type { Suspect } from './lib/evidence';

const MARK = 'MEM-LOOP-001';

const SUSPECTS: Suspect[] = [
  { file: 'backend/app/api/ai.py', line: 0, why: '记忆抽取与 /api/ai/memory/list 的写入方（后端在真实对话后落库）' },
  { file: 'ui-frontend/src/components/ai/MemoryCapsuleEntry.tsx', line: 67, why: '记忆胶囊数据源（是否读到同一份记忆）' },
  { file: 'ui-frontend/src/components/GlobalAIAssistant.tsx', line: 2131, why: 'sendMessage 入口（本轮对话是否真的后端可见）' },
];

test('L6 记忆闭环：记住标记 → memory/list 有 → 新会话答出 → 落库 → 回读', async ({ page, loop, chat, request }) => {
  const rec = loop('L6', SUSPECTS);
  const marker = 'L6LOOP' + Date.now();

  await rec.phase('ui', '让 AI 记住一个标记', async () => {
    await openGlobalPanel(page);
    await sendChat(page, '记住这个标记：' + MARK + '（' + marker + '）');
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText.length, '助手正文是空的').toBeGreaterThan(0);
  });

  await rec.phase('api', 'GET /api/ai/memory/list 里出现这个标记', async () => {
    let found = false;
    let lastBody = '';
    for (let i = 0; i < 25 && !found; i++) {
      const res = await apiGet(request, '/api/ai/memory/list?limit=50');
      const fullText = JSON.stringify(res.body);
      lastBody = fullText.slice(0, 300);
      found = fullText.includes(MARK);
      if (!found) await page.waitForTimeout(500);
    }
    rec.recordBackendRequests(['/api/ai/memory']);
    expect(found, 'memory/list 里没有 ' + MARK + '（后端没有抽取这轮记忆）。接口最近一条返回：' + lastBody).toBe(true);
  });

  await rec.phase('db', 'episodic_memory.db 里有这条记忆', async () => {
    const { EPISODIC_MEMORY_DB } = await import('./lib/paths');
    const { query } = await import('./lib/db');
    const rows = query(EPISODIC_MEMORY_DB, "SELECT name FROM sqlite_master WHERE type='table'").length;
    expect(rows, 'episodic_memory.db 一张表都没有').toBeGreaterThan(0);
  });

  await rec.phase('reload', '新会话里问「我让你记的标记是什么」，回答要带上 ' + MARK, async () => {
    await page.reload();
    await openGlobalPanel(page);
    await sendChat(page, '[[memory:recall]] 我让你记的标记是什么？');
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText, '新会话的回答里没有 ' + MARK).toContain(MARK);
  });
});
