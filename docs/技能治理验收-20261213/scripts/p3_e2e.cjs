/* P3 实机验收：有头 Chrome 打开技能管理页，逐步点击并逐张截图。 */
const { chromium } = require('../../../ui-frontend/node_modules/playwright');
const fs = require('fs');
const path = require('path');

const BASE = 'http://127.0.0.1:5300';
const OUT = path.resolve(__dirname, '..', 'evidence');
fs.mkdirSync(OUT, { recursive: true });

const consoleLog = [];
const netLog = [];

(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: false });
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 }, locale: 'zh-CN' });
  const page = await ctx.newPage();
  page.on('console', (m) => {
    if (['error', 'warning'].includes(m.type())) consoleLog.push({ type: m.type(), text: m.text().slice(0, 400) });
  });
  page.on('pageerror', (e) => consoleLog.push({ type: 'pageerror', text: String(e).slice(0, 400) }));
  page.on('requestfailed', (r) => netLog.push({ url: r.url(), failure: r.failure()?.errorText }));
  page.on('response', (r) => {
    if (r.status() >= 400) netLog.push({ url: r.url(), status: r.status() });
  });

  const started = new Date().toISOString();
  await page.goto(`${BASE}/ai/skills`, { waitUntil: 'domcontentloaded', timeout: 60000 });
  // 必须等技能行真的落地，否则截到的是加载中的 0 项空态（上一轮证据已作废）
  await page.getByText('character_advisor', { exact: true }).first().waitFor({ timeout: 30000 });
  await page.waitForTimeout(900);
  await page.screenshot({ path: path.join(OUT, 'p3-default.png'), fullPage: true });

  const defaultText = await page.locator('body').innerText();
  // 断言只看「名称元素」是否精确出现；用途说明里出现同样的词不算半截名/系统行（假阳性）
  const systemNameHits = await page.getByText('去 AI 味改写系统提示词', { exact: true }).count()
    + await page.getByText('去AI味与毒点质检', { exact: true }).count();
  const truncatedNameHits = await page.getByText('按指定维度', { exact: true }).count()
    + await page.getByText('你是网文市场对标分析引擎', { exact: true }).count();
  const openBtn = page.getByRole('button', { name: '系统提示词' });
  await openBtn.click();
  const drawer = page.locator('.ant-drawer').last();
  await drawer.waitFor({ state: 'visible', timeout: 15000 });
  await drawer.getByText('何时用：', { exact: false }).first().waitFor({ timeout: 15000 });
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(OUT, 'p3-drawer.png'), fullPage: true });
  // 再截一张滚动到有代码证据的调用场景处，便于逐张复核「何时用/读什么/记什么/不可改」
  await drawer.locator('.ant-drawer-body').evaluate((el) => {
    const hit = [...el.querySelectorAll('div')].find((d) => (d.textContent || '').startsWith('何时用：'));
    if (hit) el.scrollTop = hit.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 100;
  });
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, 'p3-drawer-usage.png') });
  const drawerText = await drawer.innerText();
  const switches = await drawer.locator('button[role="switch"]').evaluateAll(
    (els) => els.map((e) => e.getAttribute('aria-disabled') === 'true' || e.disabled),
  );

  await page.locator('.ant-drawer-close').last().click();
  await page.waitForTimeout(700);
  const drawerCountAfterClose = await page.locator('.ant-drawer').count();
  await page.screenshot({ path: path.join(OUT, 'p3-closed.png'), fullPage: true });

  const result = {
    started,
    finished: new Date().toISOString(),
    url: `${BASE}/ai/skills`,
    checks: {
      defaultHasVolumeSplit: defaultText.includes('创作技能占用') && defaultText.includes('系统提示词'),
      defaultHasNoSystemRows: systemNameHits === 0,
      noTruncatedNames: truncatedNameHits === 0,
      drawerHasUsage: ['何时用：', '开始前读：', '完成后记：', '不可改：'].every((t) => drawerText.includes(t)),
      drawerNo施工词: !['只读保护', '底层规则', '内部模板', '施工'].some((t) => drawerText.includes(t)),
      drawerSwitchesDisabled: switches.length > 0 && switches.every(Boolean),
      drawerUnmountedAfterClose: drawerCountAfterClose === 0,
    },
    counts: { switches: switches.length, drawerAfterClose: drawerCountAfterClose, systemNameHits, truncatedNameHits },
    console: consoleLog,
    networkFailures: netLog,
  };
  fs.writeFileSync(path.join(OUT, 'p3-e2e-result.json'), JSON.stringify(result, null, 2), 'utf8');
  console.log(JSON.stringify(result.checks, null, 2));
  await browser.close();
})().catch((e) => {
  console.error('E2E FAILED', e);
  process.exit(1);
});
