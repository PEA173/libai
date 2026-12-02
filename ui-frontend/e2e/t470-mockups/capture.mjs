import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const APP = 'http://127.0.0.1:5200';
const HERE = import.meta.dirname;
const OUT = path.resolve(HERE, '../../../docs/audit/layout-options');
const BASE = path.join(OUT, '_base');
fs.mkdirSync(BASE, { recursive: true });

const LABELS = ['作品','孵化项目','封面创作','AI 扫榜/排行榜','漫剧工坊','素材与灵感','模型与设置'];

const HIDE = '.ant-alert,.ant-notification,.ant-message,.ant-modal-mask{display:none!important}';

async function capture(browser, spec) {
  const ctx = await browser.newContext({ viewport: { width: spec.w, height: spec.h }, deviceScaleFactor: 1 });
  const p = await ctx.newPage();
  await p.goto(APP + spec.route, { waitUntil: 'domcontentloaded' });
  await p.waitForTimeout(6500);
  if (spec.open) {
    await p.locator('button[aria-label="全局 AI 助手"]').click({ timeout: 8000 }).catch(() => {});
    await p.waitForTimeout(2200);
  }
  await p.addStyleTag({ content: HIDE });
  await p.evaluate(() => {
    for (const el of document.querySelectorAll('div,span')) {
      const t = (el.textContent || '').trim();
      if (!t.startsWith('当前处于离线模式')) continue;
      let node = el;
      for (let i = 0; i < 4 && node; i++) {
        const r = node.getBoundingClientRect();
        if (r.width > 600 && r.height < 70) { node.style.display = 'none'; break; }
        node = node.parentElement;
      }
    }
  });
  await p.waitForTimeout(300);
  await p.evaluate((o) => { window.__T470_PANEL_OPEN__ = o; }, !!spec.open);
  const m = await p.evaluate((labels) => {
    const box = (r) => ({ x: r.x, y: r.y, w: r.width, h: r.height, right: r.right, bottom: r.bottom });
    const pick = (txt, maxH, minW, xMax) => {
      let best = null;
      for (const el of document.querySelectorAll('div,a,li,span,button,section,label')) {
        if ((el.textContent || '').trim() !== txt) continue;
        const r = el.getBoundingClientRect();
        if (r.width < minW || r.height > maxH || r.height < 14) continue;
        if (xMax !== undefined && r.x > xMax) continue;
        if (!best || r.width * r.height < best.w * best.h) best = box(r);
      }
      return best;
    };
    const rows = {};
    labels.forEach((k) => { rows[k] = pick(k, 46, 90, 280); });
    let panel = null;
    if (window.__T470_PANEL_OPEN__) for (const ta of document.querySelectorAll('textarea,[contenteditable="true"]')) {
      let el = ta;
      for (let i = 0; i < 14 && el; i++) {
        const r = el.getBoundingClientRect();
        if (r.width >= 260 && r.width <= 640 && r.x >= 300 && r.right >= innerWidth - 2 && r.height > innerHeight * 0.55) { panel = box(r); break; }
        el = el.parentElement;
      }
      if (panel) break;
    }
    const av = document.querySelector('button[aria-label="全局 AI 助手"]');
    const avatar = av ? box(av.getBoundingClientRect()) : null;
    let statusbar = null;
    for (const el of document.querySelectorAll('footer,div')) {
      const r = el.getBoundingClientRect();
      if (Math.abs(r.bottom - innerHeight) <= 2 && r.height >= 20 && r.height <= 42 && r.width > innerWidth * 0.6) { statusbar = box(r); break; }
    }
    const themeRow = pick('界面主题', 60, 60);
    return { rows, panel, avatar, statusbar, themeRow, vw: innerWidth, vh: innerHeight, scrollW: document.documentElement.scrollWidth };
  }, LABELS);
  await p.screenshot({ path: path.join(BASE, spec.name + '.png') });
  await ctx.close();
  return m;
}

const specs = [
  { name: 'shelf-1440-closed', w: 1440, h: 900, route: '/', open: false },
  { name: 'shelf-1440-open', w: 1440, h: 900, route: '/', open: true },
  { name: 'shelf-1024-closed', w: 1024, h: 700, route: '/', open: false },
  { name: 'shelf-1024-open', w: 1024, h: 700, route: '/', open: true },
  { name: 'settings-1440', w: 1440, h: 900, route: '/settings', open: false },
  { name: 'settings-1024', w: 1024, h: 700, route: '/settings', open: false },
];

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
const all = {};
for (const s of specs) {
  all[s.name] = await capture(browser, s);
  console.error('captured', s.name);
}
await browser.close();
fs.writeFileSync(path.join(BASE, 'metrics.json'), JSON.stringify(all, null, 1));
console.log(JSON.stringify(all, null, 1));