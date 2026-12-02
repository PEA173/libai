// L1 全路由扫描：逐条直达，记录渲染/空态/报错/接口错误；旧地址重定向与 404 兜底
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, summarize, pageHealth, shot, writeResult, EVIDENCE, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l1-routes.jsonl');
const STATIC_ROUTES = [
  '/', '/incubate',
  '/ai/models', '/ai/skills', '/learning',
  '/cover', '/market',
  '/creative/drama',
  '/meme3', '/meme3/workshop', '/meme3/space', '/meme3/apply', '/meme3/incubation',
  '/inspirations', '/melt', '/fusion', '/ranking',
  '/settings', '/mobile', '/mobile/memo', '/m/memo',
  '/settings/local-engine', '/plugins', '/history',
  '/404', '/500',
];
const SETTINGS_TABS = ['general', 'assistant_mode', 'mobile', 'agent_security', 'mcp', 'plugins', 'fonts', 'shortcuts', 'health', 'obsidian'];
const REDIRECTS = {
  '/ai-tools/model-config': '/ai/models',
  '/ai-tools/models': '/ai/models',
  '/ai-tools': '/ai/models',
  '/ai/model-config': '/ai/models',
  '/model-config': '/ai/models',
  '/settings/model-config': '/ai/models',
  '/ai-tools/skills': '/ai/skills',
  '/ai-tools/learning': '/learning',
  '/agent': '/settings?tab=agent_security',
  '/settings/agent': '/settings?tab=agent_security',
  '/settings/ai-assistant': '/settings?tab=agent_security',
  '/deconstruct': '/',
  '/outline': '/',
  '/narrative/foreshadow': '/',
  '/narrative/causality': '/',
  '/v13-features': '/',
  '/chat': '/history',
  '/group-chat': '/history',
  '/ai/learning': '/learning',
  '/settings/mobile': '/settings?tab=mobile',
  '/mobile-sync': '/settings?tab=mobile',
  '/settings/health': '/settings?tab=health',
  '/settings/obsidian': '/settings?tab=obsidian',
  '/settings/mcp': '/settings?tab=mcp',
  '/mcp': '/settings?tab=mcp',
  '/settings/plugins': '/settings?tab=plugins',
  '/trope-library': '/meme3',
  '/meme2': '/meme3',
  '/meme2/work-fit': '/meme3/apply',
  '/meme2/incubation': '/meme3/incubation',
};

fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp();
// 先加载首页，让 Vite 把壳层编译完
await goto(page, '/', { wait: 4000 });

async function record(id, route) {
  resetLogs(logs);
  const t0 = Date.now();
  let navError = null;
  try {
    await goto(page, route, { wait: 2500 });
  } catch (e) {
    navError = String(e).slice(0, 300);
  }
  const health = await pageHealth(page, logs);
  const text = await page.evaluate(() => (document.body.innerText || '').trim());
  const row = {
    id,
    route,
    finalUrl: page.url(),
    ms: Date.now() - t0,
    heading: text.slice(0, 160).replace(/\s+/g, ' '),
    blank: health.blank,
    navError,
    ...summarize(logs),
  };
  if (health.blank || row.pageErrors.length || row.apiErrors.length || navError) {
    await shot(page, `L1-${id.replace(/[^\w-]/g, '_')}`);
  }
  fs.appendFileSync(OUT, JSON.stringify(row) + '\n', 'utf-8');
  return row;
}

const rows = [];
for (const route of STATIC_ROUTES) {
  const id = route === '/' ? 'ROOT' : route.replace(/^\//, '').replace(/[/?=]/g, '-') || 'ROOT';
  rows.push(await record(id, route));
}
for (const tab of SETTINGS_TABS) {
  rows.push(await record(`SETTINGS-${tab}`, `/settings?tab=${tab}`));
}
for (const [from, to] of Object.entries(REDIRECTS)) {
  const row = await record(`REDIR-${from.replace(/^\//, '').replace(/[/?=]/g, '-')}`, from);
  row.expect = to;
  row.redirectOk = page.url().includes(to.split('?')[0]);
  fs.appendFileSync(OUT, JSON.stringify({ ...row, redirectCheck: true }) + '\n', 'utf-8');
  rows.push(row);
}
// 兜底 404
const nf = await record('NOTFOUND-unknown', '/this-route-does-not-exist-xyz');
nf.expect = '/404';
rows.push(nf);

writeResult('l1-summary', {
  total: rows.length,
  blank: rows.filter((r) => r.blank).length,
  withPageErrors: rows.filter((r) => r.pageErrors.length).length,
  withApiErrors: rows.filter((r) => r.apiErrors.length).length,
  redirectFailures: rows.filter((r) => r.redirectCheck && !r.redirectOk).map((r) => ({ route: r.route, finalUrl: r.finalUrl, expect: r.expect })),
  blanks: rows.filter((r) => r.blank).map((r) => r.route),
  apiErrorRoutes: rows.filter((r) => r.apiErrors.length).map((r) => ({ route: r.route, errors: r.apiErrors })),
});
console.log(`L1 done: ${rows.length} routes`);
await browser.close();
