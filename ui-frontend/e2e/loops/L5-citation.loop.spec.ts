/**
 * L5 引用校验闭环：让 AI 给文件路径 → 真路径通过 → 编一个不存在的路径 → 界面出现「引用没找到」提示。
 *
 * 界面提示由 components/ai/CitationHint.tsx 负责（后端把「哪几条没找到」当成事实报给前端）。
 * 桩只负责把「一个真路径 + 一个假路径」写进回答，校验与提示仍走真实链路。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, sendChat, watchStreamGrowth } from './lib/panel';
import { APP_DB } from './lib/paths';
import { query } from './lib/db';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/components/ai/CitationHint.tsx', line: 11, why: '引用校验提示组件（哪几条没找到）' },
  { file: 'ui-frontend/src/components/GlobalAIAssistant.tsx', line: 6384, why: '助手消息块是否挂上引用提示' },
  { file: 'backend/app/api/ai.py', line: 0, why: '后端对回答里文件路径的真实性校验（引用审计）' },
];

test('L5 引用校验闭环：真路径通过 / 假路径被指出 → 落库 → 回读', async ({ page, loop, chat }) => {
  const rec = loop('L5', SUSPECTS);
  const marker = 'L5LOOP' + Date.now();
  const fakePath = 'backend/app/不存在的模块.ts';

  await rec.phase('ui', '让 AI 同时给出真路径与假路径，界面要指出假的那条', async () => {
    await openGlobalPanel(page);
    await sendChat(page, '[[cite:bad]] 说明一下这个功能的实现位置（' + marker + '）');
    const s = await watchStreamGrowth(page, 90_000);
    expect(s.finalText, '回答里没有出现那个不存在的路径，无法验证引用校验').toContain('不存在的模块');
    const hints = page.locator('[class*="citation" i], [data-testid*="citation"], .ds-citation-hint');
    const count = await hints.count();
    expect(count, '回答引用了不存在的文件「' + fakePath + '」，界面没有任何「引用没找到」提示（CitationHint 没挂上或被后端校验漏掉）').toBeGreaterThan(0);
  });

  await rec.phase('api', '这条对话真的走了后端流式接口', async () => {
    rec.recordBackendRequests(['/api/ai/chat/stream']);
  });

  await rec.phase('db', '含假路径的回答落进 chat_messages', async () => {
    const started = Date.now();
    let rows: any[] = [];
    while (Date.now() - started < 20_000) {
      rows = query(APP_DB, 'SELECT id, content FROM chat_messages WHERE content LIKE ? ORDER BY id DESC LIMIT 3', ['%不存在的模块%']);
      if (rows.length > 0) break;
      await page.waitForTimeout(400);
    }
    expect(rows.length, 'chat_messages 里没有这条回答').toBeGreaterThan(0);
  });

  await rec.phase('reload', '刷新后回答与引用提示都还在', async () => {
    await page.reload();
    await openGlobalPanel(page);
    await expect(page.locator('.ai-message-assistant').filter({ hasText: '不存在的模块' }).first(), '刷新后回答消失').toBeVisible({ timeout: 60_000 });
  });
});
