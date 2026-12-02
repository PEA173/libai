#!/usr/bin/env node
/**
 * T-429 · 「A+C-full」主次视觉分级 —— 可执行验收（门禁 + 真机断言 + 截图）
 *
 * 用法（在 ui-frontend 下）：
 *   node scripts/t429-visual-hierarchy-check.mjs                # 全量（改后验收）
 *   node scripts/t429-visual-hierarchy-check.mjs --tag=after    # 截图名前缀
 *   node scripts/t429-visual-hierarchy-check.mjs --only=icons   # 只跑图标门禁
 *
 * 它自己起一个 vite dev server（端口 5229，跑完杀掉），用真机 Chrome 打开真应用，
 * 所以「量的东西」就是上线的东西 —— 不是另写一份 harness 的拷贝。
 *
 * 七段：
 *   a. 图标可辨性门禁：把 7 个一级图标**生产 DOM 里的 svg** 光栅化成 16×16（dpr1）
 *      与 96×96（矢量参考），统计包围盒内负空间占比与内部孔洞数；
 *   b. 一级入口 font-weight 600 / 左侧 3px 主色竖条；子功能 400 且无竖条；
 *   c. 选中行竖条满色，与未选中竖条色值不同；
 *   d. 几何与改前基线逐项相同（行高/内边距/图标/字号/间距/item 宽）；
 *   e. 200/240/320 三档侧栏宽下 7 个标签都不出省略号（scrollWidth <= clientWidth）；
 *   f. 截图（同宽同页）+ 图标 16px 4× 最近邻放大对照。
 *
 * 退出码：0 = 全绿；1 = 任一断言红（反向验证就靠这一条：把调色板色点改回 1.3，
 *        本脚本必须红）。
 */
import { chromium } from 'playwright';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const UI = path.resolve(HERE, '..');
const OUT = path.resolve(UI, '..', 'docs', 'audit', 't429');
const BASELINE = path.join(OUT, 'baseline-before.json');
const args = process.argv.slice(2);
const argOf = (name, dflt) => {
  const hit = args.find((a) => a.startsWith('--' + name + '='));
  return hit ? hit.slice(name.length + 3) : dflt;
};
const TAG = argOf('tag', 'after');
const ONLY = argOf('only', 'all');
const STORE_KEY = 'lizuihaoshi-layout-v1';
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PORT = 5229;

/* T-428 定的口径：负空间保留率 < 55%，或孔洞数掉一半（参考 ≥2 时）⇒ 16px 糊 */
const NEG_KEEP_MIN = 0.55;
/* 任务里点名的两个硬断言（分母是 96px 矢量参考的孔洞数） */
const HARD_FLOOR = { palette: 3, clapperboard: 1 };

const fails = [];
const lines = [];
const say = (s = '') => { lines.push(s); console.log(s); };
const assert = (cond, msg) => { if (!cond) fails.push(msg); say((cond ? '  PASS ' : '  FAIL ') + msg); };

fs.mkdirSync(OUT, { recursive: true });

/* ---------- 1. 起 dev server ---------- */
const vite = spawn(process.execPath, [path.join(UI, 'node_modules/vite/bin/vite.js')], {
  cwd: UI,
  env: { ...process.env, VITE_PORT: String(PORT), VITE_USE_POLLING: '0' },
  stdio: ['ignore', 'pipe', 'pipe'],
});
let viteLog = '';
vite.stdout.on('data', (d) => { viteLog += String(d); });
vite.stderr.on('data', (d) => { viteLog += String(d); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitServer() {
  const t0 = Date.now();
  while (Date.now() - t0 < 180000) {
    try {
      const res = await fetch('http://127.0.0.1:' + PORT + '/');
      if (res.ok) return;
    } catch { /* 还没起 */ }
    await sleep(500);
  }
  throw new Error('dev server 超时\n' + viteLog.slice(-2000));
}
await waitServer();
const killVite = () => { try { vite.kill(); } catch { /* 已退出 */ } };

const browser = await chromium.launch({
  headless: true,
  ...(fs.existsSync(CHROME) ? { executablePath: CHROME } : {}),
});

const wants = (section) => ONLY === 'all' || ONLY === section;

/** 打开应用并等 7 行面板行就位 */
async function openApp(width, route = '/market') {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 }, deviceScaleFactor: 2 });
  await ctx.addInitScript(([k, w]) => {
    localStorage.setItem(k, JSON.stringify({ state: { sideBarWidth: w, sideBarCollapsed: false, collapsedSections: {} }, version: 0 }));
  }, [STORE_KEY, width]);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => console.log('page-exception:', e.message));
  await page.goto('http://127.0.0.1:' + PORT + route, { waitUntil: 'load', timeout: 120000 });
  await page.waitForSelector('.ds-side-panel-list .ds-side-panel-item', { timeout: 60000 });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(400);
  return { ctx, page };
}

/* ---------- 页面内：量一行面板行 / 一行子功能行 ---------- */
const MEASURE = () => {
  const rows = [...document.querySelectorAll('.ds-side-panel-list .ds-side-panel-item')];
  const css = (el, pseudo) => getComputedStyle(el, pseudo || null);
  const items = rows.map((r) => {
    const cs = css(r);
    const before = css(r, '::before');
    const label = r.querySelector('.ds-side-panel-label');
    const svg = r.querySelector('svg');
    const box = r.getBoundingClientRect();
    const range = document.createRange();
    if (label) range.selectNodeContents(label);
    return {
      id: r.dataset.activityId,
      title: label ? label.textContent.trim() : null,
      active: r.classList.contains('ds-side-panel-item-active'),
      rectW: Math.round(box.width * 10) / 10,
      rectH: Math.round(box.height * 10) / 10,
      minHeight: cs.minHeight,
      padding: cs.padding,
      gap: cs.gap,
      margin: cs.margin,
      fontSize: cs.fontSize,
      fontWeight: cs.fontWeight,
      borderRadius: cs.borderRadius,
      color: cs.color,
      iconName: svg ? svg.getAttribute('data-filled-icon') : null,
      iconW: svg ? svg.getBoundingClientRect().width : null,
      iconH: svg ? svg.getBoundingClientRect().height : null,
      bar: before.content === 'none' ? null : {
        width: before.width,
        background: before.backgroundColor,
        left: before.left,
        top: before.top,
        bottom: before.bottom,
      },
      labelAvail: label ? Math.round(label.clientWidth * 10) / 10 : null,
      labelScroll: label ? label.scrollWidth : null,
      labelTextW: label ? Math.round(range.getBoundingClientRect().width * 10) / 10 : null,
      truncated: label ? label.scrollWidth > label.clientWidth + 0.5 : null,
    };
  });
  const subRows = [...document.querySelectorAll('.ds-side-nav-row')].map((r) => ({
    title: r.querySelector('.ds-side-row-title') ? r.querySelector('.ds-side-row-title').textContent.trim() : '',
    fontWeight: css(r).fontWeight,
    barBefore: css(r, '::before').content,
    nested: r.classList.contains('ds-side-nav-row-nested'),
    minHeight: css(r).minHeight,
    padding: css(r).padding,
    paddingTop: css(r).paddingTop,
    paddingRight: css(r).paddingRight,
    paddingBottom: css(r).paddingBottom,
    paddingLeft: css(r).paddingLeft,
  }));
  const sectionTitles = [...document.querySelectorAll('.ds-side-section-title')].map((n) => ({
    title: n.textContent.trim(), fontWeight: css(n).fontWeight,
  }));
  const groupLabels = [...document.querySelectorAll('[data-side-group-label]')].map((n) => ({
    title: n.getAttribute('data-side-group-label') || n.textContent.trim(),
    fontWeight: css(n).fontWeight,
    barBefore: css(n, '::before').content,
    fontSize: css(n).fontSize,
  }));
  const sideEl = document.querySelector('.ds-side-bar');
  const root = getComputedStyle(document.documentElement);
  return {
    items,
    subRows,
    sectionTitles,
    groupLabels,
    sideWidth: Math.round(sideEl.getBoundingClientRect().width * 10) / 10,
    sideBg: css(sideEl).backgroundColor,
    tokens: {
      accent: root.getPropertyValue('--ds-accent').trim(),
      weightSemibold: root.getPropertyValue('--ds-weight-semibold').trim(),
      textSmall: root.getPropertyValue('--ds-text-small').trim(),
    },
  };
};

/* ---------- 页面内：光栅 + 负空间/孔洞统计（与 T-428 同一套算法） ---------- */
const RASTER_AND_STATS = async ([px16, pxRef]) => {
  const raster = async (inner, viewBox, px) => {
    const markup = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="' + viewBox + '" width="' + px + '" height="' + px + '" fill="black" stroke="black">' + inner + '</svg>';
    const img = new Image();
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(markup);
    await img.decode();
    const c = document.createElement('canvas');
    c.width = px; c.height = px;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    ctx.clearRect(0, 0, px, px);
    ctx.drawImage(img, 0, 0, px, px);
    return c;
  };
  const stats = (canvas) => {
    const W = canvas.width, H = canvas.height;
    const d = canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, W, H).data;
    const on = new Uint8Array(W * H);
    let x0 = W, y0 = H, x1 = -1, y1 = -1;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      if (d[(y * W + x) * 4 + 3] > 40) {
        on[y * W + x] = 1;
        if (x < x0) x0 = x; if (y < y0) y0 = y; if (x > x1) x1 = x; if (y > y1) y1 = y;
      }
    }
    if (x1 < 0) return { negPct: 0, holes: 0, painted: 0 };
    let ink = 0, total = 0;
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) { total++; if (on[y * W + x]) ink++; }
    const seen = new Uint8Array(W * H);
    let holes = 0;
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) {
      const i = y * W + x;
      if (on[i] || seen[i]) continue;
      const stack = [i]; seen[i] = 1;
      let size = 0, touches = false;
      while (stack.length) {
        const j = stack.pop(); size++;
        const jx = j % W, jy = (j - jx) / W;
        if (jx <= x0 || jx >= x1 || jy <= y0 || jy >= y1) touches = true;
        for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
          const nx = jx + dx, ny = jy + dy;
          if (nx < x0 || nx > x1 || ny < y0 || ny > y1) continue;
          const k = ny * W + nx;
          if (on[k] || seen[k]) continue;
          seen[k] = 1; stack.push(k);
        }
      }
      if (!touches && size >= 2) holes++;
    }
    return { negPct: Math.round((1 - ink / total) * 1000) / 10, holes, painted: ink };
  };
  const zoom4 = (src) => {
    const c = document.createElement('canvas');
    c.width = src.width * 4; c.height = src.height * 4;
    const ctx = c.getContext('2d');
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(src, 0, 0, c.width, c.height);
    return c;
  };

  const svgs = [...document.querySelectorAll('.ds-side-panel-list .ds-side-panel-item svg[data-filled-icon]')];
  const out = [];
  const sheet = document.createElement('div');
  sheet.id = 't429-zoom';
  sheet.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483000;background:#202226;color:#e6e6e6;padding:16px;font:12px/1.5 system-ui;display:flex;gap:16px;flex-wrap:wrap;max-width:1200px';
  for (const svg of svgs) {
    const key = svg.getAttribute('data-filled-icon');
    const inner = svg.innerHTML;
    const viewBox = svg.getAttribute('viewBox') || '0 0 24 24';
    const c16 = await raster(inner, viewBox, px16);
    const cRef = await raster(inner, viewBox, pxRef);
    const s16 = stats(c16);
    const sRef = stats(cRef);
    const negKeep = sRef.negPct > 0 ? Math.round((s16.negPct / sRef.negPct) * 100) / 100 : 1;
    const mushy = negKeep < 0.55 || (sRef.holes >= 2 && s16.holes <= Math.floor(sRef.holes / 2));
    out.push({ key, neg16: s16.negPct, negRef: sRef.negPct, negKeep, holes16: s16.holes, holesRef: sRef.holes, mushy });

    const cell = document.createElement('div');
    cell.style.cssText = 'display:flex;flex-direction:column;align-items:center;gap:6px;width:132px';
    const big = zoom4(c16);
    big.style.cssText = 'width:64px;height:64px;image-rendering:pixelated';
    const t = document.createElement('div');
    t.textContent = key + ' · ' + (mushy ? '糊' : '可辨');
    t.style.cssText = 'color:' + (mushy ? '#ff6b6b' : '#7ee787') + ';font-weight:600';
    const meta = document.createElement('div');
    meta.textContent = '负空间 ' + s16.negPct + '% / 参考 ' + sRef.negPct + '%\n孔洞 ' + s16.holes + '/' + sRef.holes;
    meta.style.cssText = 'white-space:pre;text-align:center;opacity:.75;font-size:11px';
    cell.append(big, t, meta);
    sheet.append(cell);
  }
  document.body.append(sheet);
  return { out, sheetId: 't429-zoom' };
};

/** 颜色解析：rgb()/rgba() 与 Chrome 对 color-mix 的计算值 color(srgb r g b / a) 都认 */
function parseColor(css) {
  if (!css) return null;
  let m = /rgba?\(([^)]+)\)/.exec(css);
  if (m) {
    const n = m[1].split(/[,/]/).map((x) => parseFloat(x.trim()));
    return { r: n[0], g: n[1], b: n[2], a: n.length > 3 ? n[3] : 1 };
  }
  m = /color\(srgb\s+([^)]+)\)/.exec(css);
  if (m) {
    const n = m[1].split(/[\/\s]+/).filter((x) => x.length).map(Number);
    return { r: n[0] * 255, g: n[1] * 255, b: n[2] * 255, a: n.length > 3 ? n[3] : 1 };
  }
  return null;
}
/** 把带 alpha 的颜色合成到底色上，得到屏上真实看到的那一色 */
function over(fg, bg) {
  const a = fg.a;
  return {
    r: Math.round(fg.r * a + bg.r * (1 - a)),
    g: Math.round(fg.g * a + bg.g * (1 - a)),
    b: Math.round(fg.b * a + bg.b * (1 - a)),
    a: 1,
  };
}
const rgbText = (c) => 'rgb(' + c.r + ',' + c.g + ',' + c.b + ')';

try {
  const baseline = fs.existsSync(BASELINE) ? JSON.parse(fs.readFileSync(BASELINE, 'utf8')) : null;
  const byWidth = {};
  let main = null;
  let subPage = null;

  if (wants('dom')) {
    for (const width of [200, 240, 320]) {
      const { ctx, page } = await openApp(width);
      const m = await page.evaluate(MEASURE);
      byWidth[width] = m;
      const shot = path.join(OUT, TAG + '-sidebar-' + width + '.png');
      if (fs.existsSync(shot)) fs.rmSync(shot);
      await page.locator('.ds-side-bar').screenshot({ path: shot });
      await ctx.close();
    }
    main = byWidth[240];

    /* 子功能（分组标题 + 子页行）在素材页最齐：/market 的左栏只有一条子入口 */
    const sub = await openApp(240, '/inspirations');
    subPage = await sub.page.evaluate(MEASURE);
    await sub.ctx.close();

    say('=== b/c/d · 真机侧栏（' + main.sideWidth + 'px 宽，dpr2，页面 /market）===');
    say('  tokens: accent=' + main.tokens.accent + ' weight-semibold=' + main.tokens.weightSemibold + ' text-small=' + main.tokens.textSmall);
    assert(main.items.length === 7, '7 个一级入口都在（实测 ' + main.items.length + '）');

    for (const it of main.items) {
      assert(it.fontWeight === '600', it.title + ' font-weight = 600（实测 ' + it.fontWeight + '）');
      assert(it.iconName !== null, it.title + ' 图标是实心（data-filled-icon=' + it.iconName + '）');
      assert(it.iconW === 16 && it.iconH === 16, it.title + ' 图标位 16×16（实测 ' + it.iconW + '×' + it.iconH + '）');
      assert(it.bar !== null && it.bar.width === '3px',
        it.title + ' 左侧竖条宽 3px（实测 ' + (it.bar ? it.bar.width : '无竖条') + '）');
    }

    const active = main.items.find((i) => i.active);
    const idle = main.items.find((i) => !i.active);
    assert(!!active && !!idle, '面板行里有 1 个选中行（' + (active ? active.title : '无') + '）');
    const sideBg = parseColor(main.sideBg) || { r: 255, g: 255, b: 255, a: 1 };
    const aBar = active && active.bar ? parseColor(active.bar.background) : null;
    const iBar = idle && idle.bar ? parseColor(idle.bar.background) : null;
    const aOn = aBar ? over(aBar, sideBg) : null;
    const iOn = iBar ? over(iBar, sideBg) : null;
    say('  c · 选中竖条 ' + (active && active.bar ? active.bar.background : '-') + ' → 屏上 ' + (aOn ? rgbText(aOn) : '-'));
    say('      未选中竖条 ' + (idle && idle.bar ? idle.bar.background : '-') + ' → 屏上 ' + (iOn ? rgbText(iOn) : '-'));
    assert(!!aBar && aBar.a === 1, '选中行竖条是满色（alpha=' + (aBar ? aBar.a : 'n/a') + '）');
    assert(!!iBar && Math.abs(iBar.a - 0.45) < 0.01, '未选中行竖条是 45% 主色（alpha=' + (iBar ? iBar.a : 'n/a') + '）');
    assert(!!aOn && !!iOn && (aOn.r !== iOn.r || aOn.g !== iOn.g || aOn.b !== iOn.b),
      '选中竖条与未选中竖条合成后色值不同（' + (aOn ? rgbText(aOn) : '-') + ' ≠ ' + (iOn ? rgbText(iOn) : '-') + '）');

    say('=== b · 子功能（线框 + 400 + 无竖条，页面 /inspirations）===');
    say('  子功能行 ' + subPage.subRows.length + ' 条、分组标题 ' + subPage.groupLabels.length + ' 条');
    assert(subPage.subRows.length > 0, '子功能行在素材页取到样本（' + subPage.subRows.length + ' 条）');
    assert(subPage.groupLabels.length > 0, '分组标题取到样本（' + subPage.groupLabels.length + ' 条）');
    for (const s of subPage.subRows) {
      assert(s.fontWeight === '400', '子功能「' + s.title + '」font-weight = 400（实测 ' + s.fontWeight + '）');
      assert(s.barBefore === 'none', '子功能「' + s.title + '」无左侧竖条（::before=' + s.barBefore + '）');
    }
    for (const t of subPage.groupLabels) {
      assert(t.fontWeight === '400', '分组标题「' + t.title + '」font-weight = 400（实测 ' + t.fontWeight + ' · ' + t.fontSize + '）');
      assert(t.barBefore === 'none', '分组标题「' + t.title + '」无左侧竖条（::before=' + t.barBefore + '）');
    }

    say('=== d · 几何与改前基线逐项相同 ===');
    if (!baseline) {
      say('  （基线缺失，跳过）');
    } else {
      const b = baseline.widths['240'];
      assert(main.sideWidth === b.sideBarWidth, '侧栏宽 ' + main.sideWidth + ' = 改前 ' + b.sideBarWidth);
      for (const it of main.items) {
        const was = b.items.find((x) => x.id === it.id);
        if (!was) { assert(false, it.title + ' 在改前基线里找不到'); continue; }
        const pairs = [
          ['行高', it.rectH, was.rect.h],
          ['min-height', it.minHeight, was.minHeight],
          ['内边距', it.padding, was.padding],
          ['图标间距', it.gap, was.gap],
          ['外边距', it.margin, was.margin],
          ['圆角', it.borderRadius, was.borderRadius],
          ['字号', it.fontSize, was.fontSize],
          ['图标宽', it.iconW, was.iconBox.w],
          ['图标高', it.iconH, was.iconBox.h],
          ['行宽', it.rectW, was.rect.w],
        ];
        const bad = pairs.filter(([, now, then]) => now !== then);
        assert(bad.length === 0, it.title + ' 几何不变（' + pairs.map(([n, now]) => n + ' ' + now).join(' / ') + '）' +
          (bad.length ? ' ← 变了：' + bad.map(([n, now, then]) => n + ' ' + then + '→' + now).join('、') : ''));
      }
      /* 子功能行的几何改前没采（本轮只改样式选择器，没碰 .ds-side-nav-row），
         这里按 components.css 的既有契约钉死：行高 36 / 内边距 7×8 / 缩进 24。 */
      for (const s of subPage.subRows) {
        const box = '上' + s.paddingTop + ' 右' + s.paddingRight + ' 下' + s.paddingBottom + ' 左' + s.paddingLeft;
        assert(s.minHeight === '36px' && s.paddingTop === '7px' && s.paddingRight === '8px' && s.paddingBottom === '7px',
          '子功能「' + s.title + '」行高 ' + s.minHeight + ' 内边距 ' + box + '（既有契约 36px / 上下 7 右 8）');
        assert(s.paddingLeft === (s.nested ? '24px' : '8px'),
          '子功能「' + s.title + '」左内边距 ' + s.paddingLeft + '（' + (s.nested ? '缩进一级 24px' : '不缩进 8px') + '）');
      }
    }

    say('  截图：docs/audit/t429/' + TAG + '-sidebar-200/240/320.png');
    say('=== e · 200/240/320 三档：7 个标签都不出省略号 ===');
    for (const width of [200, 240, 320]) {
      const m = byWidth[width];
      for (const it of m.items) {
        assert(it.labelScroll <= it.labelAvail, '[' + width + 'px] ' + it.title + ' scrollWidth ' + it.labelScroll +
          ' <= clientWidth ' + it.labelAvail + '（实际文本 ' + it.labelTextW + '）');
      }
    }
  }

  /* ================= a：图标可辨性门禁 ================= */
  if (wants('icons')) {
    const { ctx, page } = await openApp(240);
    const res = await page.evaluate(RASTER_AND_STATS, [16, 96]);
    const shot = path.join(OUT, 'icons-16px-zoom-' + TAG + '.png');
    if (fs.existsSync(shot)) fs.rmSync(shot);
    await page.locator('#' + res.sheetId).screenshot({ path: shot });
    await ctx.close();

    say('=== a · 图标可辨性门禁（生产 svg → 16px@dpr1 光栅 vs 96px 矢量参考）===');
    say('  判据：负空间保留率 < ' + NEG_KEEP_MIN + ' 或孔洞数掉一半（参考 ≥2 时）⇒ 糊；' +
      '硬门槛 palette ≥ ' + HARD_FLOOR.palette + '/4、clapperboard ≥ ' + HARD_FLOOR.clapperboard + '/2');
    for (const r of res.out) {
      say('  ' + (r.mushy ? 'MUSHY' : ' ok  ') + ' ' + r.key.padEnd(14) +
        ' 负空间 ' + String(r.neg16).padStart(5) + '% / 参考 ' + String(r.negRef).padStart(5) + '%' +
        '  保留 ' + String(r.negKeep).padStart(5) + '  孔洞 ' + r.holes16 + '/' + r.holesRef);
    }
    assert(res.out.length === 7, '7 个图标都参与门禁（实测 ' + res.out.length + '）');
    for (const r of res.out) assert(!r.mushy, r.key + ' 16px 下可辨（负空间保留 ' + r.negKeep + '，孔洞 ' + r.holes16 + '/' + r.holesRef + '）');
    for (const [key, floor] of Object.entries(HARD_FLOOR)) {
      const row = res.out.find((r) => r.key === key);
      assert(!!row && row.holes16 >= floor, key + ' 孔洞 ' + (row ? row.holes16 + '/' + row.holesRef : 'n/a') + ' ≥ ' + floor + '（硬门槛）');
    }
    say('  图标放大对照：docs/audit/t429/' + path.basename(shot));
  }
} catch (e) {
  fails.push('脚本异常：' + (e && e.message ? e.message : String(e)));
  console.log(e);
} finally {
  await browser.close();
  killVite();
}

fs.writeFileSync(path.join(OUT, 'check-' + TAG + '.log'), lines.join('\n') + '\n', 'utf8');
console.log('\n=== 结果：' + (fails.length ? 'RED（' + fails.length + ' 条断言未过）' : 'GREEN（全部断言通过）') + ' ===');
if (fails.length) {
  for (const f of fails) console.log('  ✗ ' + f);
  process.exit(1);
}
process.exit(0);