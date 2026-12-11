import { chromium } from 'playwright';
const OUT = 'G:/梨最好食/.verify-probe/panels/';
const out = { pageErrors: [] };
const browser = await chromium.launch({ channel: 'chrome' });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('pageerror', e => out.pageErrors.push(String(e && e.message || e).slice(0, 300)));
const openPanel = async () => {
  const btn = page.locator('button[aria-label*="创作内阁"]').first();
  await btn.waitFor({ state: 'visible', timeout: 60000 });
  out.entryLabel = await btn.getAttribute('aria-label');
  out.entryTooltip = await btn.evaluate(el => el.getAttribute('title') || el.closest('[title]')?.getAttribute('title') || null);
  await btn.click();
  await page.waitForSelector('.ant-drawer-section', { timeout: 20000 });
  await page.waitForTimeout(900);
};
const geom = () => page.evaluate(() => {
  const s = document.querySelector('.ant-drawer-section');
  const r = s?.getBoundingClientRect();
  return r ? { left: Math.round(r.left), width: Math.round(r.width), z: getComputedStyle(s.closest('.ant-drawer-content-wrapper')).zIndex } : null;
});
try {
  await page.goto('http://127.0.0.1:5200/', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(6000);
  await page.locator('aside .ds-side-row-title', { hasText: '融合验收测试' }).first().click();
  await page.waitForSelector('text=开始写作', { timeout: 45000 }).catch(() => {});
  await page.waitForTimeout(2500);
  out.editorUrl = page.url();
  out.inputAreaDebateUi = await page.evaluate(() => ({ ariaBtn: document.querySelectorAll('button[aria-label="内阁辩论"]').length, textBtn: Array.from(document.querySelectorAll('button')).filter(b => (b.textContent||'').includes('内阁辩论')).length, titled: document.querySelectorAll('[title*="内阁辩论"]').length }));
  await openPanel();
  out.dialog = await page.evaluate(() => {
    const d = document.querySelector('[role="dialog"]');
    const id = d?.getAttribute('aria-labelledby');
    return { count: document.querySelectorAll('[role="dialog"]').length, cls: d?.className, ariaModal: d?.getAttribute('aria-modal'), accessibleName: id ? (document.getElementById(id)?.textContent || '').replace(/\s+/g,' ').trim() : null, maskNodes: document.querySelectorAll('.ant-drawer-mask').length, text: (d?.textContent || '').replace(/\s+/g,' ').trim() };
  });
  out.scoreLike = out.dialog.text.match(/\d+\s*分/g) || [];
  out.legacyRadarTitle = out.dialog.text.includes('内阁多维质量指标');
  out.dialogText = out.dialog.text.slice(0, 700);
  out.panel = await geom();
  // 主操作是否可点：命中测试必须落在抽屉里（右下角被宿主鲸鱼 9999 覆盖是已知环境事实）
  out.primaryHit = await page.evaluate(() => {
    const btn = Array.from(document.querySelectorAll('.ant-drawer-section button')).find(b => (b.textContent||'').includes('召开并推进首轮'));
    if (!btn) return null;
    const r = btn.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width/2, r.top + r.height/2);
    return { rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width) }, hitTag: hit?.tagName, hitInsideDrawer: !!hit?.closest('.ant-drawer') };
  });
  out.dragger = await page.locator('.ant-drawer-resizable-dragger').count();
  await page.screenshot({ path: OUT + 'warroom-after-01-overview.png' });
  const toggle = page.locator('.ant-drawer-section button[aria-expanded]').first();
  out.expandedBefore = await toggle.getAttribute('aria-expanded');
  await toggle.click(); await page.waitForTimeout(500);
  out.expandedAfter = await toggle.getAttribute('aria-expanded');
  await page.screenshot({ path: OUT + 'warroom-after-02-collapsed.png' });
  await toggle.click(); await page.waitForTimeout(400);
  out.buttons = await page.evaluate(() => Array.from(document.querySelectorAll('.ant-drawer-section button')).map(b => (b.textContent||'').trim() + (b.disabled ? ' [disabled]' : '')).filter(t => t));
  out.widthBefore = (await geom()).width;
  const box = await page.locator('.ant-drawer-resizable-dragger').first().boundingBox();
  if (box) {
    await page.mouse.move(box.x + box.width/2, box.y + box.height/2);
    await page.mouse.down();
    await page.mouse.move(box.x - 160, box.y + box.height/2, { steps: 10 });
    await page.mouse.up();
    await page.waitForTimeout(700);
  }
  out.widthAfterDrag = (await geom()).width;
  out.storedWidth = await page.evaluate(() => window.localStorage.getItem('warroom.drawerWidth'));
  await page.screenshot({ path: OUT + 'warroom-after-03-dragged.png' });
  await page.keyboard.press('Escape');
  await page.waitForTimeout(900);
  out.visibleAfterEsc = await page.locator('.ant-drawer-section').isVisible().catch(() => false);
  out.hiddenWrapperAfterEsc = await page.locator('.ant-drawer-content-wrapper-hidden').count();
  await openPanel();
  out.widthAfterReopen = (await geom()).width;
  await page.screenshot({ path: OUT + 'warroom-after-04-reopen.png' });
} catch (e) { out.error = String(e && e.message || e).slice(0, 300); }
finally { console.log(JSON.stringify(out, null, 1).slice(0, 7000)); await browser.close(); }