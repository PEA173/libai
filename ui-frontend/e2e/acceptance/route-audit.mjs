// 全路由 UI 审计：白屏 / 接口错误 / 控件清单 / 文案异常 / 文本截断与横向溢出
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs } from './probe-lib.mjs';

const NOVEL = '1794659231374';
const PROJECT = 'ip_mwgdnhh0_anbkul';
const ROUTES = [
  '/',
  `/books/${NOVEL}/detail`,
  `/books/${NOVEL}/settings`,
  '/incubate',
  `/incubate/${PROJECT}/workspace`,
  `/chapters/${NOVEL}`,
  `/chapters/${NOVEL}/tools`,
  `/chapters/${NOVEL}/tools/outline`,
  `/chapters/${NOVEL}/tools/world`,
  '/ai/models',
  '/ai/skills',
  '/learning',
  '/ai/learning',
  '/browser/accept-audit-tab',
  '/cover',
  '/market',
  '/creative/drama',
  '/trope-library',
  '/meme2',
  '/meme2/work-fit',
  '/meme2/incubation',
  '/meme3',
  '/meme3/workshop',
  '/meme3/space',
  '/meme3/apply',
  '/meme3/incubation',
  '/inspirations',
  '/melt',
  '/fusion',
  '/ranking',
  '/settings',
  '/settings/mobile',
  '/mobile-sync',
  '/mobile',
  '/mobile/memo',
  '/m/memo',
  '/settings/local-engine',
  '/settings/health',
  '/settings/obsidian',
  '/settings/mcp',
  '/mcp',
  '/plugins',
  '/settings/plugins',
  '/history',
  '/404',
];

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const results = [];

for (const route of ROUTES) {
  resetLogs(logs);
  const rec = { route, url: '', ok: false };
  try {
    await goto(page, route, { wait: 2600 });
    // 重型页面多等一会，避免把首次编译当白屏
    await page.waitForTimeout(1200);
    rec.url = page.url();
    const body = await visibleText(page);
    rec.textLen = body.trim().length;
    rec.blank = rec.textLen < 10;
    rec.head = body.replace(/\s+/g, ' ').slice(0, 160);
    rec.apiErrors = summarize(logs).apiErrors;
    rec.pageErrors = summarize(logs).pageErrors;
    rec.consoleErrors = summarize(logs).consoleErrors.map((c) => c.text).slice(0, 6);

    const audit = await page.evaluate(() => {
      const isVisible = (el) => {
        const cs = getComputedStyle(el);
        if (cs.visibility === 'hidden' || cs.display === 'none') return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < (window.innerHeight + 2000);
      };
      const nodes = Array.from(document.querySelectorAll('button, a, [role="button"], [role="tab"], [role="menuitem"], [role="switch"]'));
      const controls = nodes.filter(isVisible).map((el) => {
        const r = el.getBoundingClientRect();
        return {
          tag: el.tagName.toLowerCase(),
          role: el.getAttribute('role') || '',
          text: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 60),
          aria: (el.getAttribute('aria-label') || '').slice(0, 60),
          title: (el.getAttribute('title') || '').slice(0, 60),
          disabled: el.disabled === true || el.getAttribute('aria-disabled') === 'true',
          w: Math.round(r.width),
          h: Math.round(r.height),
        };
      });
      const silentIcons = controls.filter((c) => !c.text && !c.aria && !c.title);
      const badWords = controls.filter((c) => /undefined|null|NaN|\[object|�|\\uFFFD/i.test(c.text + c.aria + c.title));
      const spacedCjk = controls.filter((c) => /[\u4e00-\u9fa5]\s[\u4e00-\u9fa5]/.test(c.text) && c.text.length <= 8);
      const tiny = controls.filter((c) => c.h > 0 && c.h < 20 && !!c.text);

      // 文本截断：有文本、内容宽度超出、overflow 非 visible、且没有 title/aria 兜底
      const clipped = [];
      const textEls = Array.from(document.querySelectorAll('span, div, p, h1, h2, h3, h4, label, td, th, button, a'));
      for (const el of textEls) {
        if (!isVisible(el)) continue;
        const cs = getComputedStyle(el);
        if (cs.overflowX === 'visible') continue;
        if (el.scrollWidth <= el.clientWidth + 2) continue;
        const txt = (el.innerText || '').replace(/\s+/g, ' ').trim();
        if (!txt) continue;
        if (el.getAttribute('title') || el.getAttribute('aria-label')) continue;
        // 文本被裁切的元素：只收末端自身，避免父链重复
        if (el.querySelector('*') && (el.innerText || '').length > 200) continue;
        clipped.push({ text: txt.slice(0, 60), cls: el.className.toString().slice(0, 80), w: el.clientWidth, sw: el.scrollWidth });
      }

      // 横向溢出
      const docOverflow = {
        scrollW: document.documentElement.scrollWidth,
        clientW: document.documentElement.clientWidth,
      };

      return {
        controlCount: controls.length,
        controls: controls.slice(0, 120),
        silentIconCount: silentIcons.length,
        silentIcons: silentIcons.slice(0, 10),
        badWords: badWords.slice(0, 10),
        spacedCjk: spacedCjk.slice(0, 10),
        tiny: tiny.slice(0, 8),
        clipped: clipped.slice(0, 12),
        docOverflow,
      };
    });
    Object.assign(rec, audit);
    rec.ok = !rec.blank && rec.apiErrors.length === 0 && rec.pageErrors.length === 0;
    // 只给有问题的页面截图，控制证据体积
    if (rec.blank || rec.apiErrors.length || rec.pageErrors.length || audit.docOverflow.scrollW > audit.docOverflow.clientW + 4 || audit.badWords.length) {
      rec.shot = await shot(page, `AUDIT-${route.replace(/[^a-z0-9]+/gi, '_').replace(/^_|_$/g, '') || 'root'}`);
    }
  } catch (e) {
    rec.error = String(e).slice(0, 300);
  }
  results.push(rec);
}

const summary = {
  total: results.length,
  blank: results.filter((r) => r.blank).length,
  apiErrorPages: results.filter((r) => (r.apiErrors || []).length).length,
  pageErrorPages: results.filter((r) => (r.pageErrors || []).length).length,
  horizontalOverflow: results.filter((r) => r.docOverflow && r.docOverflow.scrollW > r.docOverflow.clientW + 4).length,
  badWords: results.filter((r) => (r.badWords || []).length).length,
  clippedText: results.filter((r) => (r.clipped || []).length).length,
  silentIconControls: results.reduce((n, r) => n + (r.silentIconCount || 0), 0),
  routesWithZeroControls: results.filter((r) => (r.controlCount || 0) === 0).map((r) => r.route),
};

writeResult('route-audit', { summary, results });
await browser.close();
