// 实机：编辑器内创作 AI 面板 → 上下文问答（本章主角是谁）
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-creative-ai.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 800));
};

resetLogs(logs);
await goto(page, '/chapters/1794659231374', { wait: 10000 });
const editorText = await page.evaluate(() => (document.querySelector('.ProseMirror')?.innerText || '').trim());
rec('CAI-editor', { len: editorText.length, head: editorText.slice(0, 120) });

// 打开嵌入式创作 AI
await page.locator('button[aria-label="创作 AI 助手（点击展开/收起）"]').first().click();
await page.waitForTimeout(2500);
const panel = page.locator('[data-testid="embedded-ai-panel"]').first();
const panelVisible = await panel.isVisible().catch(() => false);
await shot(page, 'FLOW-creative-ai-open');
rec('CAI-panel', { visible: panelVisible, count: await panel.count(), text: panelVisible ? (await panel.innerText()).slice(0, 800) : '' });

if (panelVisible) {
  const input = page.locator('[data-testid="embedded-ai-panel"] textarea').first();
  const placeholders = await page.evaluate(() =>
    [...document.querySelectorAll('[data-testid="embedded-ai-panel"] textarea, [data-testid="embedded-ai-panel"] input')].map((e) => e.getAttribute('placeholder')),
  );
  rec('CAI-input', { count: await input.count(), placeholders });
  if (await input.count()) {
    resetLogs(logs);
    await input.click();
    await input.fill('本章主角叫什么？只回答名字，不要解释。');
    await page.keyboard.press('Enter');
    const t0 = Date.now();
    let text = '';
    let last = '';
    let stable = 0;
    while (Date.now() - t0 < 120000) {
      await page.waitForTimeout(3000);
      text = await page.locator('[data-testid="embedded-ai-panel"]').innerText().catch(() => '');
      if (text === last) stable += 1;
      else stable = 0;
      last = text;
      if (/林舟/.test(text) && !/正在回复|正在思考/.test(text)) break;
      if (stable >= 5 && text.length > 100) break;
    }
    const after = await page.evaluate(() => (document.querySelector('.ProseMirror')?.innerText || ''));
    await shot(page, 'FLOW-creative-ai-answer');
    rec('CAI-answer', {
      waitedMs: Date.now() - t0,
      hasLinZhou: /林舟/.test(text),
      tail: text.slice(-1200),
      editorUnchanged: after.includes('林舟第一次听见潮汐信标'),
      api: logs.api.filter((a) => a.method !== 'GET'),
      errors: summarize(logs),
    });
  }
}
await browser.close();
