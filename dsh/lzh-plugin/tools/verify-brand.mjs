#!/usr/bin/env node
/**
 * T-125 品牌与外来词扫描器（闸门的一半）：对着一张已经起来的**产品界面**穷举可达表面，
 * 分 A/B/C 三类找内核原版残留，并与基线比对 —— 只拦"新增"，不要求一次清完存量。
 *
 * 为什么是"扫表面"而不是"grep 源码"：
 *   源码里出现 DSH 通常是对的（包名、注释、profile 名）。用户看得见的是**渲染出来的字**：
 *   文本节点、aria-label、title、placeholder、img alt、meta、document.title、浮层/弹窗、
 *   空态/错误态、以及 favicon/manifest 这类非 DOM 资产。本脚本只采这些。
 *
 * 穷举顺序（每一面都先采完再动，失败不中断后续面）：
 *   1. 首屏（document.title / meta / 全量文本 / 属性面）
 *   2. 侧栏每个入口（[data-panel-id] 逐个点开，采中栏 + 浮层）
 *   3. 侧栏其它按钮（更多 / 工作区 / 视图选项 / 搜索会话 / 折叠 …，按 aria-label 逐个点开）
 *   4. 设置弹窗：每个 tab（通用设置 / 内置插件 / Agent 预设 …，按导航格逐个点开）
 *   5. 悬停 tooltip（逐个悬停侧栏按钮）
 *   6. 右键菜单（作品行）+ 行内菜单
 *   7. 错误态（拦掉 /api/novel/list 后重载，看错误文案露不露内部字样）
 *   8. 非 DOM 资产：manifest.webmanifest（PWA 名字）/ favicon（内核自带图标）
 *
 * 用法：node tools/verify-brand.mjs <repoRoot> <url> <outDir> [apiBase] [--update-baseline]
 * 退出码：0 = 无新增泄漏**且**没有采集异常；1 = 有新增泄漏或有采集异常；2 = 参数/取值错误。
 *
 * 采集异常为什么算失败：一次点击超时 = 那块界面从没被扫过，"没扫到"不等于"干净"。
 * T-125 就是拿"不影响判定"放过了三条超时（侧栏「更多」/「新建项目」/「新建会话」），
 * 等于三个面没验。现在异常一律计入失败，数字对不上就是红的。
 */
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { createRequire } from "node:module";

const args = process.argv.slice(2);
const updateBaseline = args.includes("--update-baseline");
const positional = args.filter((a) => a !== "--update-baseline");
const [repo, url, outDir, apiArg] = positional;
if (!repo || !url || !outDir) {
  console.error("用法: node tools/verify-brand.mjs <repoRoot> <url> <outDir> [apiBase] [--update-baseline]");
  process.exit(2);
}
const API = (apiArg || "").replace(/\/+$/, "");
const BASELINE_PATH = path.join(repo, "dsh", "lzh-plugin", "verify-brand-baseline.json");
const requireFrontend = createRequire(path.join(repo, "ui-frontend", "package.json"));
const { chromium } = requireFrontend("playwright");
fs.mkdirSync(outDir, { recursive: true });

/** 扫描清单：三类词表（用户定性：界面上只许有梨最好食）。 */
const RULES = [
  // A 品牌泄漏
  { id: "A1", klass: "A", label: "DSH", re: /DSH/g },
  { id: "A2", klass: "A", label: "dsh", re: /\bdsh\b/g },
  { id: "A3", klass: "A", label: "DeepSeek Harness", re: /DeepSeek\s*Harness/g },
  { id: "A4", klass: "A", label: "DeepSeek", re: /DeepSeek/g },
  { id: "A5", klass: "A", label: "本地构建", re: /本地构建/g },
  { id: "A6", klass: "A", label: "deepseek-harness", re: /deepseek-harness/gi },
  { id: "A7", klass: "A", label: "版本号 0.2.1-rc.3", re: /0\.2\.1-rc\.3/g },
  { id: "A8", klass: "A", label: "其它内核版本号", re: /\b\d+\.\d+\.\d+-(?:rc|beta|alpha)\.\d+\b/g },
  // B 内部术语
  { id: "B1", klass: "B", label: "profile", re: /\bprofiles?\b/gi },
  { id: "B2", klass: "B", label: "bundle", re: /\bbundles?\b/gi },
  { id: "B3", klass: "B", label: "cordis", re: /cordis/gi },
  { id: "B4", klass: "B", label: "座位", re: /座位/g },
  { id: "B5", klass: "B", label: "tool-face", re: /tool-face/gi },
  { id: "B6", klass: "B", label: "gate", re: /\bgates?\b/gi },
  { id: "B7", klass: "B", label: "LZH_* 变量名", re: /\bLZH_[A-Z0-9_]+/g },
  // C 商业模式 / 账号残留
  { id: "C1", klass: "C", label: "订阅/套餐/余额/充值/配额/账号/登录", re: /订阅|套餐|余额|充值|配额|账号|登录/g },
  { id: "C2", klass: "C", label: "API Key 购买", re: /API\s*Key\s*(?:购买|充值)|购买\s*API\s*Key/gi },
];

/** 采集到的每一条"表面"。 */
const surfaces = [];
const errors = [];
// 设计性跳过（弹层/分组里的行）：跳过要写进输出，不许静默 —— 见第 3 步。
const skippedRows = [];

function addSurface(where, kind, text) {
  const value = String(text === null || text === undefined ? "" : text).replace(/\s+/g, " ").trim();
  if (value.length > 0) surfaces.push({ where, kind, text: value });
}

function addAttrSurfaces(where, list) {
  for (const item of list) addSurface(where, item.kind, item.value);
}

/* ------------------------------------------------------------------ *
 * 一个尽量"不挑食"的采样函数：把当前 DOM 里所有用户可读的字都抓一遍。
 * ------------------------------------------------------------------ */
const SAMPLER = () => {
  const taken = (attr) => Array.from(document.querySelectorAll("[" + attr + "]"))
    .map((el) => ({ kind: attr + "(" + el.tagName.toLowerCase() + ")", value: el.getAttribute(attr) }));
  const floats = Array.from(document.querySelectorAll(
    '[role="tooltip"], [role="menu"], [role="dialog"], [role="presentation"], [role="listbox"], [class*="tooltip"], [class*="dropdown"], [class*="popover"], [class*="modal"]',
  )).map((el) => ({ kind: "float(" + (el.getAttribute("role") || "class") + ")", value: (el.innerText || "").replace(/\s+/g, " ").trim() }));
  return {
    title: document.title,
    body: document.body ? document.body.innerText || "" : "",
    aria: taken("aria-label"),
    titles: taken("title"),
    placeholders: taken("placeholder"),
    alts: taken("alt"),
    metas: Array.from(document.querySelectorAll("meta[name], meta[property], meta[content]"))
      .map((m) => ({ kind: "meta(" + (m.getAttribute("name") || m.getAttribute("property") || "?") + ")", value: m.getAttribute("content") })),
    floats,
  };
};

async function sample(where) {
  try {
    const snap = await page.evaluate(SAMPLER);
    addSurface(where, "document.title", snap.title);
    addSurface(where, "body", snap.body);
    for (const item of snap.metas) addSurface(where, item.kind, item.value);
    addAttrSurfaces(where, snap.aria);
    addAttrSurfaces(where, snap.titles);
    addAttrSurfaces(where, snap.placeholders);
    addAttrSurfaces(where, snap.alts);
    for (const item of snap.floats) addSurface(where, item.kind, item.value);
  } catch (err) {
    errors.push(where + ": 采样失败 " + String((err && err.message) || err).slice(0, 160));
  }
}

const shot = async (name) => {
  try { await page.screenshot({ path: path.join(outDir, name), fullPage: false }); } catch (err) { errors.push(name + ": 截图失败"); }
};

const escape = async () => { await page.keyboard.press("Escape").catch(() => {}); await page.waitForTimeout(300); };

const clickSel = async (selector, label) => {
  try {
    await page.click(selector, { timeout: 8000 });
    return true;
  } catch (err) {
    errors.push(label + ": 点击失败 " + String((err && err.message) || err).slice(0, 120));
    return false;
  }
};

/**
 * 侧栏按钮的身份签名：aria-label + title + 文本。
 * 点击时按签名**重新查找**再点，不把属性值拼进 CSS 选择器 —— 属性值里的全角引号、
 * NBSP、前后空白都会让 [aria-label="…"] 静默落空（T-125 的三条漏扫就是这么来的）。
 */
const buttonSignature = (el) => [el.aria || "", el.title || "", el.text || ""].join("\u0001");

const findSidebarButton = async (key) => page.evaluate((want) => {
  const sig = (el) => [el.getAttribute("aria-label") || "", el.getAttribute("title") || "", (el.textContent || "").replace(/\s+/g, " ").trim()].join("\u0001");
  return Array.from(document.querySelectorAll("[data-lzh-sidebar] button")).findIndex((el) => sig(el) === want);
}, key);

const clickSidebarButton = async (key, label, attempt = 0) => {
  let index = await findSidebarButton(key);
  // 一次重试：上一击可能刚好把这块子界面换掉了（面板重挂 / 弹层关合），
  // 等一拍再找一次；两次都找不到才算采集异常（= 有面没扫到）。
  if (index < 0 && attempt === 0) {
    await page.waitForTimeout(900);
    return clickSidebarButton(key, label, 1);
  }
  if (index < 0) {
    errors.push(label + ": 点击失败 按钮已不在 DOM（身份签名两次未匹配）");
    return false;
  }
  try {
    await page.locator("[data-lzh-sidebar] button").nth(index).click({ timeout: 8000 });
    return true;
  } catch (err) {
    errors.push(label + ": 点击失败 " + String((err && err.message) || err).slice(0, 120));
    return false;
  }
};

/* ------------------------------------------------------------------ */
const browser = await chromium.launch({ headless: true, channel: "msedge" });
const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, colorScheme: "light" });
if (API.length > 0) await context.addInitScript((base) => { window.__LZH_API_BASE__ = base; }, API);
const page = await context.newPage();
page.on("pageerror", (err) => errors.push("pageerror: " + String(err).slice(0, 160)));

try {
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForSelector("[data-lzh-sidebar]", { timeout: 60000 });
  await page.waitForTimeout(4000);

  /* ---- 1. 首屏 ---- */
  await sample("首屏");
  await shot("01-first-screen.png");

  /* ---- 2. 侧栏每个入口 ---- */
  const panelIds = await page.evaluate(() => Array.from(document.querySelectorAll("[data-lzh-sidebar] [data-panel-id]"))
    .map((el) => el.getAttribute("data-panel-id")));
  for (const id of panelIds) {
    const ok = await clickSel('[data-lzh-sidebar] [data-panel-id="' + id + '"]', "侧栏入口 " + id);
    if (!ok) continue;
    await page.waitForTimeout(2200);
    await sample("侧栏入口-" + id);
    await shot("10-panel-" + String(id).replace(/[^\w-]/g, "_") + ".png");
  }
  // 回到我们的作品页，后续交互以它为基准
  if (panelIds.includes("lzh-works")) {
    await clickSel('[data-lzh-sidebar] [data-panel-id="lzh-works"]', "回到我的作品");
    await page.waitForTimeout(1500);
  }

  /* ---- 3. 侧栏其它按钮（更多 / 项目 / 新建项目 / 新建会话 / 搜索 / 视图选项 / 折叠 …） ---- */
  //
  // T-125 的三个漏扫面在这里修掉，根因是**顺序**不是选择器：
  //   旧代码按 DOM 顺序点，第一个就是「收起侧栏」→ 宽栏内容（更多 / 工作区 / 岛屿）整块
  //   卸掉 → 后面三个选择器全部超时。另外还有两个从未被点过的按钮（「项目」组的
  //   「新建一个项目」、「最近作品」）因为它们没有 aria-label，旧代码只认 aria 或
  //   "更多"两个字，直接静默跳过。第三种是「在“未分组”中新建会话」：它只在悬停
  //   分组时才有尺寸，静态 enumerate 得到 visible=false。
  //
  // 现在分三段驱动，每段都先把 DOM 清点落到 dom-inventory.json（这份文件就是
  // "选择器从哪来"的证据），点击一律按身份签名重查，不把属性值拼进 CSS：
  //   3a 宽栏：逐个点（不含折叠）
  //   3b 悬停揭示：把分组逐个 hover 一遍，再点新出现的那批
  //   3c 窄轨：最后才点「收起侧栏」，采完窄轨再展开复位
  // 采集异常（点不到 / 采样失败 / 打不开）现在计入失败，不再"不影响判定"。
  const SIDEBAR_BUTTONS = "[data-lzh-sidebar] button";
  const inventory = [];
  const clickedKeys = new Set();
  // 设计性跳过：这些按钮是**弹层/分组里的行**，它们的字已经被父面（更多弹层 / 项目组展开）
  // 的 body 采样收进去了；单独点它们只会把界面导航到别处（插件市场、建插件向导），
  // 反而丢掉后续要扫的面。清单由模块级的 skippedRows 收集（见文件头）。

  const describeSidebar = () => page.evaluate((sel) => {
    const describe = (el) => ({
      aria: el.getAttribute("aria-label"),
      title: el.getAttribute("title"),
      text: (el.textContent || "").replace(/\s+/g, " ").trim(),
      panelId: el.getAttribute("data-panel-id"),
      data: Array.from(el.attributes).filter((a) => a.name.indexOf("data-") === 0).map((a) => a.name + "=" + a.value).join(" "),
      visible: el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0,
      html: el.outerHTML.replace(/\s+/g, " ").slice(0, 240),
    });
    return Array.from(document.querySelectorAll(sel)).map((el, index) => Object.assign({ index }, describe(el)));
  }, SIDEBAR_BUTTONS);

  const sidebarWide = () => page.evaluate(() => {
    const root = document.querySelector("[data-lzh-sidebar]");
    return root === null ? false : root.getAttribute("data-wide") === "true";
  });

  // 复位到宽栏：任何一段点完（或某个按钮把侧栏收了）都回到能扫宽栏内容的状态，
  // 否则后面的面会集体消失 —— 那正是 T-125 漏扫的成因。
  const ensureWide = async () => {
    if (await sidebarWide()) return true;
    const key = await page.evaluate((sel) => {
      const el = Array.from(document.querySelectorAll(sel))
        .find((node) => (node.getAttribute("aria-label") || "").indexOf("展开侧栏") >= 0);
      return el ? [el.getAttribute("aria-label") || "", el.getAttribute("title") || "", (el.textContent || "").replace(/\s+/g, " ").trim()].join("\u0001") : null;
    }, SIDEBAR_BUTTONS);
    if (key === null) {
      errors.push("侧栏复位失败：窄轨下找不到「展开侧栏」");
      return false;
    }
    await clickSidebarButton(key, "展开侧栏（复位）");
    await page.waitForTimeout(900);
    return sidebarWide();
  };

  // 弹层兜底：上一步可能留下了对话框/搜索框（Settings、新建项目…）。它们会盖住侧栏，
  // 让后面的点击变成"被遮挡"超时 —— 那不是泄漏，是我们自己没收拾干净。
  const closeOverlays = async () => {
    await escape();
    await escape();
    try {
      const open = await page.evaluate(() => document.querySelectorAll('[role="dialog"]').length);
      if (open > 0) await page.keyboard.press("Escape").catch(() => {});
      await page.waitForTimeout(400);
    } catch (err) { void err; }
  };

  /** 点一个按钮并采一遍它开出来的面。 */
  const openAndSample = async (key, label) => {
    clickedKeys.add(key);
    const ok = await clickSidebarButton(key, "侧栏按钮 " + label);
    if (!ok) return;
    await page.waitForTimeout(1600);
    await sample("侧栏按钮-" + label);
    await shot("20-" + String(label).replace(/[^\w-]/g, "_") + ".png");
    await escape();
    await ensureWide();
  };

  /** 收集"当前可见、不是面板入口、还没点过"的按钮。 */
  const pendingButtons = async () => {
    const now = await describeSidebar();
    inventory.push(...now);
    const out = [];
    for (const el of now) {
      if (el.panelId !== null || !el.visible) continue;
      const key = buttonSignature(el);
      if (clickedKeys.has(key)) continue;
      if (out.some((item) => item.key === key)) continue;
      const label = el.aria || el.title || el.text || el.data || ("button#" + el.index);
      const inPopover = el.html.indexOf('role="menuitem"') >= 0 || el.html.indexOf("dsht-side-more") >= 0;
      if (inPopover) {
        if (!skippedRows.some((item) => item.label === label)) {
          skippedRows.push({ label, why: "弹层/分组内的行，其文案已随父面 body 采样覆盖；点击会导航离开" });
        }
        clickedKeys.add(key);
        continue;
      }
      out.push({ key, label });
    }
    return out;
  };

  // 3a. 宽栏：折叠按钮（收起侧栏 / 展开侧栏）留到最后一段，先点其余全部。
  for (const item of await pendingButtons()) {
    if (/收起侧栏|展开侧栏/.test(item.label)) continue;
    await openAndSample(item.key, item.label);
  }
  await closeOverlays();

  // 3b. 悬停揭示：分组里的行内动作（在“未分组”中新建会话）只有 hover 才有尺寸。
  const groupCount = await page.locator("[data-lzh-workspaces] > *").count().catch(() => 0);
  for (let i = 0; i < groupCount; i += 1) {
    try {
      await page.locator("[data-lzh-workspaces] > *").nth(i).hover({ timeout: 4000 });
    } catch (err) {
      errors.push("悬停分组 " + i + " 失败 " + String((err && err.message) || err).slice(0, 100));
      continue;
    }
    await page.waitForTimeout(500);
    for (const item of await pendingButtons()) {
      if (/收起侧栏|展开侧栏/.test(item.label)) continue;
      await openAndSample(item.key, item.label);
      // 点完一个弹层会被 Escape 关掉，鼠标位置也变了：重新悬停同一分组再继续。
      try { await page.locator("[data-lzh-workspaces] > *").nth(i).hover({ timeout: 4000 }); } catch (err) { void err; }
      await page.waitForTimeout(300);
    }
  }

  // 3c. 窄轨：最后才点折叠，采完再把侧栏展开回去（后续设置弹窗要在宽栏下开）。
  await closeOverlays();
  const collapseKey = await page.evaluate((sel) => {
    const el = Array.from(document.querySelectorAll(sel))
      .find((node) => /收起侧栏|展开侧栏/.test(node.getAttribute("aria-label") || ""));
    return el ? [el.getAttribute("aria-label") || "", el.getAttribute("title") || "", (el.textContent || "").replace(/\s+/g, " ").trim()].join("\u0001") : null;
  }, SIDEBAR_BUTTONS);
  if (collapseKey === null) {
    errors.push("侧栏折叠按钮找不到（收起侧栏）");
  } else {
    const ok = await clickSidebarButton(collapseKey, "侧栏按钮 收起侧栏");
    if (ok) {
      await page.waitForTimeout(1600);
      await sample("侧栏按钮-收起侧栏");
      await shot("21-sidebar-collapsed.png");
      await escape();
    }
    await ensureWide();
  }

  fs.writeFileSync(path.join(outDir, "dom-inventory.json"),
    JSON.stringify({ when: new Date().toISOString(), url: url.replace(/token=[^&]*/, "token=***"), passes: inventory }, null, 2), "utf8");

  /* ---- 4. 设置弹窗：每个 tab ---- */
  let settingsOpened = false;
  const settingsKey = await page.evaluate(() => {
    const sig = (el) => [el.getAttribute("aria-label") || "", el.getAttribute("title") || "", (el.textContent || "").replace(/\s+/g, " ").trim()].join("\u0001");
    const el = Array.from(document.querySelectorAll("[data-lzh-sidebar] button"))
      .find((node) => (node.getAttribute("aria-label") || "").indexOf("设置") >= 0 || (node.textContent || "").trim() === "设置");
    return el ? sig(el) : null;
  });
  if (settingsKey !== null) settingsOpened = await clickSidebarButton(settingsKey, "设置");
  if (!settingsOpened) settingsOpened = await clickSel('[data-lzh-sidebar] [data-slot="sidebar.settings"] button', "设置（座位回退）");
  if (settingsOpened) {
    await page.waitForTimeout(2200);
    await sample("设置-打开");
    await shot("30-settings-open.png");
    const tabs = await page.evaluate(() => Array.from(document.querySelectorAll('[role="dialog"] button, [role="dialog"] [role="tab"]'))
      .map((el, index) => ({ index, text: (el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 24), nav: /navCell|nav-cell/.test(el.className.toString()) }))
      .filter((item) => item.text.length > 0 && item.nav));
    for (const tab of tabs) {
      const selector = '[role="dialog"] button >> nth=' + tab.index;
      const ok = await clickSel(selector, "设置 tab " + tab.text);
      if (!ok) continue;
      await page.waitForTimeout(1800);
      await sample("设置-" + tab.text);
      await shot("31-settings-" + String(tab.text).replace(/[^\w-]/g, "_") + ".png");
      // 「通用设置」最底部那行内核版本号是三档阻断项（只能改内核源码）—— 滚到底截一张，
      // 让"它现在长什么样"有图可查，而不是只有一句"基线里放行"。
      if (/通用设置/.test(tab.text)) {
        try {
          await page.evaluate(() => {
            const dialog = document.querySelector('[role="dialog"]');
            if (dialog === null) return;
            const scroller = Array.from(dialog.querySelectorAll("*"))
              .find((el) => el.scrollHeight > el.clientHeight + 20 && el.clientHeight > 200);
            (scroller === undefined ? dialog : scroller).scrollTop = 100000;
          });
          await page.waitForTimeout(700);
          await shot("31-settings-general-bottom.png");
        } catch (err) {
          errors.push("通用设置底部截图失败 " + String((err && err.message) || err).slice(0, 100));
        }
      }
    }
    await sample("设置-末态");
    await escape();
  } else {
    errors.push("设置弹窗打不开（没有 sidebar 里的设置入口）");
  }

  /* ---- 5. 悬停 tooltip ---- */
  const hoverTargets = await page.evaluate(() => Array.from(document.querySelectorAll("[data-lzh-sidebar] button"))
    .map((el, index) => ({ index, label: el.getAttribute("aria-label") || (el.textContent || "").trim().slice(0, 12) }))
    .slice(0, 12));
  for (const target of hoverTargets) {
    try {
      await page.locator("[data-lzh-sidebar] button").nth(target.index).hover({ timeout: 5000 });
      await page.waitForTimeout(900);
      await sample("悬停-" + target.label);
    } catch (err) {
      errors.push("悬停失败 " + target.label);
    }
  }
  await page.mouse.move(5, 5);

  /* ---- 6. 右键菜单 + 行内菜单 ---- */
  const row = page.locator("[data-lzh-works] [data-lzh-work-id]").first();
  if (await row.count() > 0) {
    try {
      await row.click({ button: "right", timeout: 6000 });
      await page.waitForTimeout(1200);
      await sample("右键菜单-作品行");
      await shot("40-context-menu.png");
      await escape();
    } catch (err) {
      errors.push("右键菜单触发失败 " + String((err && err.message) || err).slice(0, 120));
    }
  }

  /* ---- 7. 错误态 ---- */
  try {
    await page.route("**/api/novel/list*", (route) => route.abort("connectionrefused"));
    await page.reload({ waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForSelector("[data-lzh-sidebar]", { timeout: 60000 });
    await page.waitForTimeout(6000);
    await sample("错误态-取数失败");
    await shot("50-error-state.png");
    await page.unroute("**/api/novel/list*");
  } catch (err) {
    errors.push("错误态采样失败 " + String((err && err.message) || err).slice(0, 160));
  }

  /* ---- 8. 非 DOM 资产：manifest / favicon ---- */
  try {
    const origin = new URL(url).origin;
    const manifest = await context.request.get(origin + "/manifest.webmanifest");
    if (manifest.ok()) {
      const text = await manifest.text();
      addSurface("资产-manifest.webmanifest", "asset(webmanifest)", text);
      try {
        const json = JSON.parse(text);
        addSurface("资产-manifest.webmanifest", "asset(name)", json.name);
        addSurface("资产-manifest.webmanifest", "asset(short_name)", json.short_name);
      } catch (err) { void err; }
    } else {
      errors.push("manifest 取不到 HTTP " + manifest.status());
    }
    for (const icon of ["/favicon.svg", "/favicon-dark.svg"]) {
      const res = await context.request.get(origin + icon);
      if (res.ok()) addSurface("资产" + icon, "asset(svg 文本)", await res.text());
      else errors.push("favicon 取不到 " + icon + " HTTP " + res.status());
    }
  } catch (err) {
    errors.push("资产采样失败 " + String((err && err.message) || err).slice(0, 160));
  }
} finally {
  await browser.close().catch(() => {});
}

/* ------------------------------------------------------------------ *
 * 分类 + 与基线比对
 * ------------------------------------------------------------------ */
function signature(hit) {
  const digest = crypto.createHash("sha1").update([hit.klass, hit.rule, hit.where, hit.kind, hit.snippet].join("\u0001")).digest("hex").slice(0, 12);
  return digest;
}

const hits = [];
const seen = new Set();
for (const surface of surfaces) {
  for (const rule of RULES) {
    rule.re.lastIndex = 0;
    let match;
    while ((match = rule.re.exec(surface.text)) !== null) {
      const start = Math.max(0, match.index - 40);
      const end = Math.min(surface.text.length, match.index + match[0].length + 40);
      const snippet = surface.text.slice(start, end);
      // 同一 (面, 规则, 片段) 只记一次：body 与 float 会重复吐同一段字。
      const key = [rule.id, surface.where, surface.kind, snippet].join("|");
      if (seen.has(key)) continue;
      seen.add(key);
      const hit = {
        klass: rule.klass,
        rule: rule.id + " " + rule.label,
        where: surface.where,
        kind: surface.kind,
        match: match[0],
        snippet,
      };
      hit.id = signature(hit);
      hits.push(hit);
      rule.re.lastIndex = match.index + Math.max(1, match[0].length);
    }
  }
}

const previous = fs.existsSync(BASELINE_PATH)
  ? JSON.parse(fs.readFileSync(BASELINE_PATH, "utf8"))
  : { items: [] };
const baselineIds = new Set((previous.items || []).map((item) => item.id));
const currentIds = new Set(hits.map((hit) => hit.id));
const added = hits.filter((hit) => !baselineIds.has(hit.id));
const known = hits.filter((hit) => baselineIds.has(hit.id));
const stale = (previous.items || []).filter((item) => !currentIds.has(item.id));

const order = { A: 0, B: 1, C: 2 };
const sorted = (list) => list.slice().sort((a, b) => (order[a.klass] - order[b.klass]) || a.where.localeCompare(b.where) || a.rule.localeCompare(b.rule));
const fmt = (hit, tag) => "  [" + tag + "] " + hit.klass + " · " + hit.rule + " @ " + hit.where + "｜" + hit.kind + "\n        原文片断：" + JSON.stringify(hit.snippet.slice(0, 160));

console.log("");
console.log("== 扫描面 ==");
const whereList = [];
for (const surface of surfaces) if (!whereList.includes(surface.where)) whereList.push(surface.where);
for (const where of whereList) console.log("  · " + where + "（" + surfaces.filter((s) => s.where === where).length + " 条表面）");
console.log("  合计 " + surfaces.length + " 条表面 / " + whereList.length + " 个面");

for (const klass of ["A", "B", "C"]) {
  const label = klass === "A" ? "A 品牌泄漏" : klass === "B" ? "B 内部术语" : "C 商业模式/账号残留";
  const list = sorted(hits.filter((hit) => hit.klass === klass));
  console.log("");
  console.log("== " + label + "（" + list.length + " 条）==");
  if (list.length === 0) console.log("  （无）");
  for (const hit of list) console.log(fmt(hit, baselineIds.has(hit.id) ? "基线内" : "新增"));
}

const passCount = known.length;
const warnCount = stale.length;
const failCount = added.length;

console.log("");
console.log("== 汇总 ==");
console.log("  通过（基线内已知残留，放行）: " + passCount);
console.log("  警告（基线里已不存在，可用 --update-baseline 收紧）: " + warnCount);
console.log("  失败（本次新增泄漏）: " + failCount);
console.log("  采集异常（计入失败：有面没扫到就等于没验）: " + errors.length + " 条");
if (stale.length > 0) {
  for (const item of stale.slice(0, 20)) console.log("    - 基线陈旧：[" + item.rule + "] @ " + item.where + "｜" + item.kind + " " + JSON.stringify(String(item.snippet || "").slice(0, 80)));
}
for (const item of errors.slice(0, 12)) console.log("    ! " + item);
if (skippedRows.length > 0) {
  console.log("  设计性跳过（不是漏扫：这些行在父面采样里已经扫过）: " + skippedRows.length + " 条");
  for (const item of skippedRows) console.log("    · " + item.label + " —— " + item.why);
}

const payload = {
  when: new Date().toISOString(),
  url: url.replace(/token=[^&]*/, "token=***"),
  api: API || "(默认)",
  surfaces: surfaces.length,
  where: whereList,
  hits,
  added,
  known,
  stale,
  numbers: { pass: passCount, warn: warnCount, fail: failCount, errors: errors.length },
  errors,
  skippedRows,
  domInventory: path.join(outDir, "dom-inventory.json"),
};
fs.writeFileSync(path.join(outDir, "brand-scan.json"), JSON.stringify(payload, null, 2), "utf8");

if (updateBaseline) {
  const items = sorted(hits).map((hit) => ({
    id: hit.id, klass: hit.klass, rule: hit.rule, where: hit.where, kind: hit.kind, snippet: hit.snippet.slice(0, 160),
  }));
  const sortedItems = items.sort((a, b) => a.id.localeCompare(b.id));
  fs.writeFileSync(BASELINE_PATH, JSON.stringify({
    note: "T-125 品牌扫描基线：这里记的是**已知存量**（含阻断点：只能靠改内核源码才能去掉的那些）。闸门只拦新增：命中不在本文件里 = 退出码 1。清掉存量后用 --update-baseline 收紧。",
    updatedAt: new Date().toISOString(),
    count: sortedItems.length,
    items: sortedItems,
  }, null, 2) + "\n", "utf8");
  console.log("  基线已更新: " + BASELINE_PATH + "（" + sortedItems.length + " 条）");
}

console.log("  证据: " + path.join(outDir, "brand-scan.json") + " / " + path.join(outDir, "dom-inventory.json"));
// 采集异常一律算失败：漏扫的面等于没验，不许用"不影响判定"遮过去。
process.exit(failCount === 0 && errors.length === 0 ? 0 : 1);
