import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';
import { buildOverlay } from './overlays.mjs';

const HERE = import.meta.dirname;
const OUT = path.resolve(HERE, '../../../docs/audit/layout-options');
const BASE = path.join(OUT, '_base');
const CAP = 56;
const CSS = fs.readFileSync(path.join(HERE, 'mockup.css'), 'utf8');
const metrics = JSON.parse(fs.readFileSync(path.join(BASE, 'metrics.json'), 'utf8'));

const SPECS = [
  { out: 'A-jia-1.png', base: 'shelf-1440-closed', w: 1440, h: 900, kind: 'A-jia-1',
    title: 'A-甲-1 · AI 面板关闭时，审批卡浮在任意页面（居右下）' },
  { out: 'A-jia-1-1024.png', base: 'shelf-1024-open', w: 1024, h: 700, kind: 'A-jia-1',
    title: 'A-甲-1（窄窗口 1024×700）· 面板开着 + 审批卡同时在场' },
  { out: 'A-jia-2.png', base: 'shelf-1440-closed', w: 1440, h: 900, kind: 'A-jia-2',
    title: 'A-甲-2 · 点了「允许」之后：卡片消失 + 一句回执' },
  { out: 'A-jia-2-1024.png', base: 'shelf-1024-open', w: 1024, h: 700, kind: 'A-jia-2',
    title: 'A-甲-2（窄窗口 1024×700）· 卡片消失 + 一句回执' },
  { out: 'A-yi-1.png', base: 'shelf-1440-closed', w: 1440, h: 900, kind: 'A-yi-1',
    title: 'A-乙-1 · 不动布局：状态栏「待确认 2」入口 + 点开的清单' },
  { out: 'A-yi-1-1024.png', base: 'shelf-1024-closed', w: 1024, h: 700, kind: 'A-yi-1',
    title: 'A-乙-1（窄窗口）· 入口与清单都在窗口内' },
  { out: 'B-1.png', base: 'shelf-1440-closed', w: 1440, h: 900, kind: 'B-1',
    title: 'B-1 · 侧栏「更多」菜单：两个被 unpin 的入口收在里面' },
  { out: 'B-1-1024.png', base: 'shelf-1024-closed', w: 1024, h: 700, kind: 'B-1',
    title: 'B-1（窄窗口 1024×700）· 侧栏 + 「更多」飞出菜单' },
  { out: 'B-2.png', base: 'settings-1440', w: 1440, h: 900, kind: 'B-2',
    title: 'B-2 · 设置 › 通用 › 面板入口：勾选显示/隐藏' },
  { out: 'B-2-1024.png', base: 'settings-1024', w: 1024, h: 700, kind: 'B-2',
    title: 'B-2（窄窗口 1024×700）· 新增设置组单列装得下' },
];

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
const report = [];

for (const s of SPECS) {
  const m = Object.assign({ w: s.w, h: s.h }, metrics[s.base]);
  const b64 = fs.readFileSync(path.join(BASE, s.base + '.png')).toString('base64');
  const body = buildOverlay(s, m);
  const html = '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>' + CSS + '</style></head><body>' +
    '<div class="cap"><div class="t"><span>T-470</span>' + s.title + '</div>' +
    '<div class="v" id="capv">窗口 ' + s.w + '×' + s.h + ' · 底图＝真实界面截图（vite :5200 实拍）</div></div>' +
    '<div class="stage" style="width:' + s.w + 'px;height:' + s.h + 'px">' +
    '<img class="base" src="data:image/png;base64,' + b64 + '">' + body + '</div></body></html>';
  const ctx = await browser.newContext({ viewport: { width: s.w, height: s.h + CAP }, deviceScaleFactor: 1 });
  const p = await ctx.newPage();
  await p.setContent(html, { waitUntil: 'load' });
  await p.waitForTimeout(350);
  const res = await p.evaluate((capH) => {
    const els = [...document.querySelectorAll('[data-check]')].map((e) => {
      const r = e.getBoundingClientRect();
      return { n: e.getAttribute('data-check'), left: Math.round(r.left), top: Math.round(r.top - capH), right: Math.round(r.right), bottom: Math.round(r.bottom - capH) };
    });
    return { els, scrollW: document.documentElement.scrollWidth, scrollH: document.documentElement.scrollHeight, vw: innerWidth, vh: innerHeight };
  }, CAP);
  const bad = res.els.filter((e) => e.left < -0.5 || e.top < -0.5 || e.right > s.w + 0.5 || e.bottom > s.h + 0.5);
  const maxR = Math.max.apply(null, res.els.map((e) => e.right).concat([0]));
  const maxB = Math.max.apply(null, res.els.map((e) => e.bottom).concat([0]));
  const maxL = Math.min.apply(null, res.els.map((e) => e.left).concat([s.w]));
  const maxT = Math.min.apply(null, res.els.map((e) => e.top).concat([s.h]));
  const KEY = ['卡片外框', '更多飞出菜单', '待确认清单', '设置组外框', '回执'];
  const key = res.els.find((e) => KEY.indexOf(e.n) >= 0) || null;
  const head = key ? ('窗口 ' + s.w + '×' + s.h + ' ｜ ' + key.n + '：右 ' + key.right + ' ≤ ' + s.w + '、下 ' + key.bottom + ' ≤ ' + s.h) : ('窗口 ' + s.w + '×' + s.h + ' ｜ 右 ≤ ' + maxR + '、下 ≤ ' + maxB);
  const stamp = head + (bad.length ? ' ✗ 越界 ' + bad.map((b) => b.n).join(',') : ' ✓（' + res.els.length + ' 个叠加元素全部在窗口内）');
  await p.evaluate((t) => { document.getElementById('capv').textContent = t; }, stamp);
  await p.waitForTimeout(120);
  await p.screenshot({ path: path.join(OUT, s.out) });
  await ctx.close();
  report.push({ img: s.out, base: s.base, window: s.w + 'x' + s.h, checks: res.els.length, maxRight: maxR, maxBottom: maxB, minLeft: maxL, minTop: maxT, violations: bad.map((b) => b.n) });
  console.error('rendered', s.out);
}

await browser.close();
fs.writeFileSync(path.join(OUT, '_base', 'render-report.json'), JSON.stringify(report, null, 1));
console.log(JSON.stringify(report, null, 1));