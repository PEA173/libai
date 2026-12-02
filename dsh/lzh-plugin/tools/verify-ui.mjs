#!/usr/bin/env node
/**
 * 界面切片验证器（T-108）：对着一张已经起来的页面跑断言 + 截图。
 *
 * 断言口径（每条都要 DOM / 计算样式 / 计数变化的硬证据）：
 *   S0 座位自检（8 个子座位 + main 里注册了我们的 key）
 *   A1 第三方面板图标在我们的侧栏里
 *   A3 第三方插件的侧栏区块在我们的侧栏里
 *   A7 首屏 0 层遮罩（不再出现内核账号引导）
 *   A8 中栏默认渲染我们的页面（不是内核的"探索未至之境"）
 *   A2 点三方图标 → 中栏渲染它的主面板（T-102 语义不变）
 *   A9 再点我们的图标 → 中栏回到我们的页面（往返都通）
 *   A4 我们的 React 19 岛屿可交互（展开/收起最近作品）
 *   A10 我们页面的数据来自后端（条数/首条 id 与实时接口一致）
 *   A11 侧栏不再出现 # 开头的色值读数
 *   A5 主题变量跟随
 *   A6 panel glyph 的 size 随列宽切换（16 宽栏 / 18 窄轨）
 *   S3 全程遮罩清干净；S1 控制台无座位声明/激活失败/降级告警
 *
 * 三条纪律（T-102 复验后加的）：
 *  1. **首屏遮罩是"它本来就不该出现"**：A7 只观察不关闭 —— 一旦有层出现就 FAIL，
 *     靠 closeOverlays() 关掉再宣称干净是不许的。
 *  2. **断言允许重试，但不放水**：重试只重复同一个严格谓词。
 *  3. **不许 force 穿透**：所有点击都是真实鼠标（page.click）或键盘（Escape）。
 *
 * 用法：node tools/verify-ui.mjs <repoRoot> <url> <outDir> [apiBase]
 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const [repo, url, outDir, apiArg] = process.argv.slice(2);
if (!repo || !url || !outDir) {
  console.error("用法: node tools/verify-ui.mjs <repoRoot> <url> <outDir> [apiBase]");
  process.exit(2);
}
const API = (apiArg || "http://127.0.0.1:8000").replace(/\/+$/, "");
const requireFrontend = createRequire(path.join(repo, "ui-frontend", "package.json"));
const { chromium } = requireFrontend("playwright");
fs.mkdirSync(outDir, { recursive: true });

const results = [];
const consoleLog = [];
const overlayLog = [];

/**
 * 失败自证目录：T-108F 的教训是"验证器只说超时、不说在等什么/页面长什么样"。
 * 统一落在 .dsh-probe/t108f/（outDir 的上层是 .dsh-probe）。
 */
const PROBE_DIR = path.resolve(outDir, "..", "t108f");
fs.mkdirSync(PROBE_DIR, { recursive: true });

/**
 * 抓一组"失败当时"的现场：截图 + page.content() 前 2000 字符 + 可见文本前 500 字 + console 尾巴。
 * 任何断言/等待失败都调它，并把结果打进 [DIAG] 行，下次失败能自己说话。
 * @param label - 现场名（进文件名）。
 * @param extra - { selector, error } 之类的上下文。
 */
async function captureDiagnostics(label, extra = {}) {
  const safe = String(label).replace(/[^a-zA-Z0-9_-]/g, "-");
  const png = path.join(PROBE_DIR, "diag-" + safe + ".png");
  const htmlFile = path.join(PROBE_DIR, "diag-" + safe + ".html.txt");
  const textFile = path.join(PROBE_DIR, "diag-" + safe + ".text.txt");
  const info = {
    label: safe,
    when: new Date().toISOString(),
    url: page.url(),
    selector: extra.selector || null,
    error: extra.error || null,
    layers: null,
    overlayText: null,
    visibleText: "",
    screenshot: png,
    htmlFile,
    textFile,
    console: consoleLog.slice(-15),
  };
  try { await page.screenshot({ path: png, fullPage: false }); } catch (e) { info.screenshot = null; }
  try {
    const html = await page.content();
    fs.writeFileSync(htmlFile, html.slice(0, 2000), "utf8");
  } catch (e) { void e; }
  try {
    const probe = await page.evaluate(() => {
      const layers = Array.from(document.querySelectorAll('[role="presentation"]'));
      return {
        layers: layers.length,
        overlayText: layers.length ? (layers[layers.length - 1].innerText || "").replace(/\s+/g, " ").trim().slice(0, 160) : null,
        text: document.body ? (document.body.innerText || "").replace(/\s+/g, " ").trim() : "",
        bootError: document.body ? document.body.getAttribute("data-boot-error") : null,
      };
    });
    info.layers = probe.layers;
    info.overlayText = probe.overlayText;
    info.visibleText = probe.text;
    fs.writeFileSync(textFile, probe.text.slice(0, 2000), "utf8");
  } catch (e) {
    info.visibleText = "";
    consoleLog.push("diag-eval-failed: " + String((e && e.message) || e).slice(0, 120));
  }
  fs.writeFileSync(path.join(PROBE_DIR, "diag-" + safe + ".json"), JSON.stringify(info, null, 2), "utf8");
  console.log("  [DIAG] 现场: " + safe);
  console.log("  [DIAG] 等待的选择器: " + String(info.selector) + " / 异常: " + String(info.error || "无").slice(0, 200));
  console.log("  [DIAG] 遮罩层数: " + info.layers + (info.overlayText ? " 最上层文本: " + JSON.stringify(info.overlayText) : ""));
  console.log("  [DIAG] 页面文本前 500 字: " + JSON.stringify((info.visibleText || "<空>").slice(0, 500)));
  console.log("  [DIAG] 截图: " + String(info.screenshot) + " / DOM: " + htmlFile + " / 文本: " + textFile);
  console.log("  [DIAG] console 尾巴: " + JSON.stringify(info.console.slice(-5)));
  return info;
}

/** 等一个选择器；超时就把现场（选择器 + 页面文本 + 截图路径）说清楚再抛。 */
async function waitForSelectorOrDiagnose(selector, timeout) {
  try {
    await page.waitForSelector(selector, { timeout });
    return true;
  } catch (err) {
    const diag = await captureDiagnostics("waitForSelector", { selector, error: String((err && err.message) || err) });
    throw new Error(
      "等待选择器 " + selector + " 超时（" + timeout + "ms）。页面文本前 500 字: "
        + JSON.stringify((diag.visibleText || "<空>").slice(0, 500)) + "；截图: " + String(diag.screenshot),
    );
  }
}

function record(id, title, pass, detail) {
  results.push({ id, title, pass, detail });
  console.log("  [" + (pass ? "PASS" : "FAIL") + "] " + id + " " + title + " — " + detail);
}

const browser = await chromium.launch({ headless: true, channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: "light" });
const page = await context.newPage();
page.on("console", (m) => consoleLog.push(m.type() + ": " + m.text().slice(0, 240)));
page.on("pageerror", (e) => consoleLog.push("pageerror: " + String(e).slice(0, 300)));

/* ------------------------------------------------------------------ *
 * 遮罩：观察（A7）与关闭（后续交互用）
 * ------------------------------------------------------------------ */

/** 读当前模态层：层数 + 最上层文本 + 按钮清单。 */
const readOverlays = () => page.evaluate(() => {
  const layers = Array.from(document.querySelectorAll('[role="presentation"]'));
  const layer = layers.length > 0 ? layers[layers.length - 1] : null;
  return {
    count: layers.length,
    text: layer ? (layer.innerText || "").replace(/\s+/g, " ").trim().slice(0, 160) : null,
    buttons: layer
      ? Array.from(layer.querySelectorAll("button")).map((el, index) => ({
        index,
        text: (el.textContent || "").trim().slice(0, 24),
        aria: (el.getAttribute("aria-label") || "").slice(0, 24),
      }))
      : [],
  };
});

/**
 * 观察一段窗口内的模态层，**不做任何关闭动作**（用来证"关掉之后不反弹"）。
 * @param budgetMs - 观察窗长度。
 * @returns {ok, maxLayers, seen}
 */
async function observeOverlays(budgetMs) {
  const started = Date.now();
  const seen = [];
  let maxLayers = 0;
  while (Date.now() - started < budgetMs) {
    const info = await readOverlays();
    maxLayers = Math.max(maxLayers, info.count);
    if (info.count > 0 && info.text !== null) {
      seen.push(info.text);
      if (!overlayLog.includes(info.text)) overlayLog.push(info.text);
    }
    await page.waitForTimeout(120);
  }
  return { ok: maxLayers === 0, maxLayers, seen };
}

/** 把当前所有模态层关掉（后续交互需要）。 */
async function closeOverlays(options = {}) {
  const budgetMs = options.budgetMs ?? 20000;
  const quietMs = options.quietMs ?? 700;
  const started = Date.now();
  let quietSince = null;
  let actions = 0;
  while (Date.now() - started < budgetMs) {
    const info = await readOverlays();
    if (info.count === 0) {
      if (quietSince === null) quietSince = Date.now();
      if (Date.now() - quietSince >= quietMs) return { ok: true, remaining: 0, actions };
      await page.waitForTimeout(120);
      continue;
    }
    quietSince = null;
    if (info.text !== null && !overlayLog.includes(info.text)) overlayLog.push(info.text);
    const proceed = info.buttons.find((b) => /继续|知道了|跳过|稍后再说/.test(b.text + b.aria));
    const close = info.buttons.find((b) => /关闭|close/i.test(b.aria));
    const target = proceed || close;
    let acted = false;
    if (target) {
      try {
        await page.locator('[role="presentation"] button').nth(target.index).click({ timeout: 5000 });
        acted = true;
      } catch (err) {
        consoleLog.push("dismiss-click-failed: " + String((err && err.message) || err).slice(0, 120));
      }
    }
    if (!acted) await page.keyboard.press("Escape").catch(() => {});
    actions += 1;
    await page.waitForTimeout(250);
  }
  const info = await readOverlays();
  return { ok: info.count === 0, remaining: info.count, actions };
}

/* ------------------------------------------------------------------ *
 * 交互与重试
 * ------------------------------------------------------------------ */

async function waitFor(predicate, options = {}) {
  const timeoutMs = options.timeoutMs ?? 15000;
  const intervalMs = options.intervalMs ?? 250;
  const started = Date.now();
  let last = { ok: false, reason: "no attempt" };
  while (Date.now() - started < timeoutMs) {
    last = await predicate();
    if (last && last.ok) return last;
    await page.waitForTimeout(intervalMs);
  }
  return last;
}

async function clickGuarded(selector, options = {}) {
  const attempts = options.attempts ?? 3;
  const timeout = options.timeout ?? 10000;
  let lastError = null;
  let dismissActions = 0;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const dismissed = await closeOverlays();
    dismissActions += dismissed.actions;
    if (!dismissed.ok) {
      lastError = new Error("遮罩未关闭，剩余 " + dismissed.remaining + " 层");
    } else {
      try {
        await page.click(selector, { timeout });
        return { ok: true, attempts: attempt, dismissActions };
      } catch (err) {
        lastError = err;
        consoleLog.push("click-retry[" + (options.label || selector) + "][" + attempt + "]: " + String((err && err.message) || err).slice(0, 160));
      }
    }
    await page.waitForTimeout(300);
  }
  throw lastError || new Error("click failed: " + selector);
}

const shot = async (name) => {
  const dismissed = await closeOverlays({ quietMs: 500 });
  if (!dismissed.ok) consoleLog.push("shot-blocked: " + name + " 仍有 " + dismissed.remaining + " 层遮罩");
  const file = path.join(outDir, name);
  await page.screenshot({ path: file, fullPage: false });
  return file;
};

/** 往上找 AppFrame 的三列 grid，取"侧栏列的下一个兄弟" = 中栏。 */
const readMainColumn = () => page.evaluate(() => {
  const sidebar = document.querySelector("[data-lzh-sidebar]");
  if (!sidebar) return { text: null, hasWorks: false };
  let node = sidebar;
  let center = null;
  while (node && node.parentElement) {
    const parent = node.parentElement;
    const kids = Array.from(parent.children);
    const index = kids.findIndex((el) => el.contains(sidebar));
    if (kids.length >= 2 && parent.getBoundingClientRect().width > 700 && index >= 0) {
      center = kids[index + 1] || null;
      break;
    }
    node = parent;
  }
  return {
    text: center ? (center.innerText || "").replace(/\s+/g, " ").trim().slice(0, 400) : null,
    hasWorks: center ? center.querySelector("[data-lzh-works]") !== null : false,
    worksState: center && center.querySelector("[data-lzh-works]")
      ? center.querySelector("[data-lzh-works]").getAttribute("data-lzh-works-state")
      : null,
  };
});

const THIRD_PARTY_SELECTOR = '[data-lzh-sidebar] nav[data-lzh-nav] [data-panel-id="dsh-threads-projects"]';
const WORKS_SELECTOR = '[data-lzh-sidebar] nav[data-lzh-nav] [data-panel-id="lzh-works"]';
const PANEL_MARKERS = ["新建项目", "还没有项目", "排序方式"];

/** 实时接口的真实数据（用来证"界面不是写死的假数据"）。 */
async function readApiWorks() {
  const response = await fetch(API + "/api/novel/list", { headers: { accept: "application/json" } });
  if (!response.ok) throw new Error("接口 HTTP " + response.status);
  const body = await response.json();
  const rows = body && body.data && Array.isArray(body.data.novels) ? body.data.novels : [];
  return { total: rows.length, firstId: rows[0] ? String(rows[0].id) : null, firstTitle: rows[0] ? String(rows[0].title) : null };
}

/** 首屏不许出现的账号/引导文案（用户定性：本软件不做任何账号登录）。 */
const BANNED_FIRST_SCREEN = ["DeepSeek", "登录", "开始使用", "探索未至之境"];

try {
  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
  } catch (err) {
    await captureDiagnostics("goto", { error: String((err && err.message) || err) });
    throw err;
  }

  /* ---------- S2. 预检：任何断言之前，页面必须真的有文本 ---------- */
  // 白屏/引导失败时后面的选择器等不到，60000ms 的空等没有任何信息量；
  // 先钉一条"body 有字"，失败时立刻抓到现场（见 captureDiagnostics）。
  const preflight = await waitFor(() => page.evaluate(() => {
    const text = document.body ? (document.body.innerText || "").replace(/\s+/g, " ").trim() : "";
    return { ok: text.length > 0, len: text.length, text: text.slice(0, 200), children: document.body ? document.body.children.length : 0 };
  }), { timeoutMs: 30000 });
  if (preflight.ok !== true) {
    await captureDiagnostics("preflight-empty-body", { selector: "body", error: "30s 内 body 没有可见文本" });
  }
  record(
    "S2",
    "预检：页面有非空 body 文本（白屏会被这条先抓住）",
    preflight.ok === true,
    "body 文本长度=" + String(preflight.len) + " 首 120 字=" + JSON.stringify(String(preflight.text || "").slice(0, 120)),
  );

  await waitForSelectorOrDiagnose("[data-lzh-sidebar]", 60000);

  /* ---------- A7. 首屏：0 层遮罩，且没有账号/引导文案 ---------- */
  // 语义（用户已确认）：首屏登录层**已删除**，所以这里不是"关得掉"，而是"本来就不许出现"。
  // 只观察、不关闭 —— 先关掉再宣称干净是不许的；截图也在关闭动作之前拍。
  const rawFirstShot = path.join(outDir, "01-first-screen.png");
  await page.screenshot({ path: rawFirstShot, fullPage: false });
  const firstWindow = await observeOverlays(2500);
  const firstScreen = await page.evaluate(() => ({
    text: document.body ? (document.body.innerText || "").replace(/\s+/g, " ").trim() : "",
    layers: document.querySelectorAll('[role="presentation"]').length,
  }));
  const bannedHits = BANNED_FIRST_SCREEN.filter((word) => firstScreen.text.includes(word));
  record(
    "A7",
    "首屏 0 层遮罩，且可见文本不含 DeepSeek/登录/开始使用/探索未至之境",
    firstWindow.maxLayers === 0 && bannedHits.length === 0,
    "观察窗内最多遮罩层=" + firstWindow.maxLayers + " 当前层=" + firstScreen.layers
      + " 命中禁用文案=" + JSON.stringify(bannedHits)
      + " 首屏文本前 160 字=" + JSON.stringify(firstScreen.text.slice(0, 160))
      + " 截图=" + path.basename(rawFirstShot),
  );

  /* ---------- S0. 座位自检 ---------- */
  const selfCheck = await waitFor(() => page.evaluate(() => {
    const slice = window.__LZH_UI_SLICE__ || {};
    const children = slice.children || [];
    const mainKeys = slice.mainKeys || [];
    return {
      ok: slice.sidebar === "lzh-plugin" && slice.error === null && children.length === 8 && mainKeys.includes("lzh-works"),
      sidebar: slice.sidebar || null,
      error: slice.error === undefined ? "missing" : slice.error,
      children,
      mainKeys,
      mainSelection: slice.mainSelection === undefined ? null : slice.mainSelection,
      islandNote: slice.islandNote || null,
    };
  }));
  record(
    "S0",
    "座位自检（8 个子座位 + main 里注册了我们的 key）",
    selfCheck.ok === true,
    "owner=" + String(selfCheck.sidebar) + " error=" + String(selfCheck.error)
      + " children=" + (selfCheck.children || []).length
      + " mainKeys=" + JSON.stringify(selfCheck.mainKeys) + " 首屏选中=" + String(selfCheck.mainSelection),
  );

  /* ---------- A8. 中栏默认渲染我们的页面 ---------- */
  const center = await waitFor(async () => {
    const main = await readMainColumn();
    return {
      ok: main.hasWorks === true && main.worksState === "ready" && (main.text || "").includes("我的作品"),
      main,
    };
  }, { timeoutMs: 25000 });
  record(
    "A8",
    "中栏默认渲染我们的页面（我的作品）",
    center.ok === true,
    "有我们的页面=" + center.main.hasWorks + " 状态=" + String(center.main.worksState) + " 中栏文本=" + JSON.stringify((center.main.text || "").slice(0, 160)),
  );
  await shot("02-our-page.png");

  /* ---------- A3. 第三方的侧栏区块 ---------- */
  const overlaySlots = await waitFor(() => page.evaluate(() => {
    const side = document.querySelector(".dsht-side");
    const col = document.querySelector("[data-lzh-sidebar]");
    const nav = document.querySelector("[data-lzh-nav]");
    return {
      ok: !!(side && col && col.contains(side)),
      present: !!side,
      insideOurColumn: !!(side && col && col.contains(side)),
      afterOurNav: !!(side && nav && (nav.compareDocumentPosition(side) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0),
      text: side ? (side.innerText || "").replace(/\s+/g, " ").trim().slice(0, 160) : null,
    };
  }), { timeoutMs: 20000 });
  record(
    "A3",
    "第三方插件的侧栏区块出现在我们的侧栏里",
    overlaySlots.ok === true,
    "present=" + overlaySlots.present + " insideOurColumn=" + overlaySlots.insideOurColumn + " afterNav=" + overlaySlots.afterOurNav + " text=" + JSON.stringify(overlaySlots.text),
  );

  /* ---------- A1. 第三方面板图标在我们的侧栏里 ---------- */
  const icon = await waitFor(() => page.evaluate(() => {
    const nav = document.querySelector("[data-lzh-sidebar] nav[data-lzh-nav]");
    const button = nav ? nav.querySelector('[data-panel-id="dsh-threads-projects"]') : null;
    const glyph = button ? button.querySelector("[data-glyph-size]") : null;
    return {
      ok: !!button,
      inOurNav: !!button,
      label: button ? button.getAttribute("aria-label") : null,
      glyphSize: glyph ? glyph.getAttribute("data-glyph-size") : null,
      panelIds: Array.from(document.querySelectorAll("[data-lzh-sidebar] [data-panel-id]")).map((el) => el.getAttribute("data-panel-id")),
    };
  }), { timeoutMs: 20000 });
  record(
    "A1",
    "第三方面板图标出现在我们的侧栏里",
    icon.ok === true,
    "aria-label=" + JSON.stringify(icon.label) + " 面板图标=" + JSON.stringify(icon.panelIds) + " glyphSize=" + icon.glyphSize,
  );

  /* ---------- A2. 点它，中栏渲染它的主面板 ---------- */
  let clickResult = null;
  let clickError = null;
  try {
    clickResult = await clickGuarded(THIRD_PARTY_SELECTOR, { label: "third-party-panel" });
  } catch (err) {
    clickError = String((err && err.message) || err).slice(0, 300);
  }
  const panel = clickError === null
    ? await waitFor(async () => {
      const main = await readMainColumn();
      const marker = PANEL_MARKERS.find((text) => (main.text || "").includes(text)) || null;
      // 两种证据同时成立才算过：第三方面板的标志文本出现了，且我们的页面确实退场了。
      return { ok: marker !== null && (main.text || "").length > 10 && main.hasWorks === false, marker, main };
    }, { timeoutMs: 20000 })
    : { ok: false, marker: null, main: { text: null } };
  record(
    "A2",
    "点三方图标 → 中栏渲染它的主面板",
    clickError === null && panel.ok === true,
    clickError === null
      ? "点击=第" + clickResult.attempts + "次成功（关闭动作累计 " + clickResult.dismissActions + "） marker=" + JSON.stringify(panel.marker)
        + " 我们的页面退场=" + (panel.main.hasWorks === false) + " 中栏文本=" + JSON.stringify((panel.main.text || "").slice(0, 160))
      : "点击失败: " + clickError,
  );
  await shot("03-third-party-panel.png");

  /* ---------- A9. 再点我们的图标 → 中栏回到我们的页面 ---------- */
  let backResult = null;
  let backError = null;
  try {
    backResult = await clickGuarded(WORKS_SELECTOR, { label: "our-panel" });
  } catch (err) {
    backError = String((err && err.message) || err).slice(0, 300);
  }
  const back = backError === null
    ? await waitFor(async () => {
      const main = await readMainColumn();
      return { ok: main.hasWorks === true && (main.text || "").includes("我的作品"), main };
    }, { timeoutMs: 20000 })
    : { ok: false, main: { text: null } };
  record(
    "A9",
    "再点我们的图标 → 中栏回到我们的页面（往返都通）",
    backError === null && back.ok === true,
    backError === null
      ? "点击=第" + backResult.attempts + "次成功 中栏文本=" + JSON.stringify((back.main.text || "").slice(0, 160))
      : "点击失败: " + backError,
  );
  await shot("04-our-page-again.png");

  /* ---------- A10. 我们页面的数据来自后端 ---------- */
  let apiWorks = null;
  let apiError = null;
  try {
    apiWorks = await readApiWorks();
  } catch (err) {
    apiError = String((err && err.message) || err).slice(0, 200);
  }
  const domWorks = apiError === null
    ? await waitFor(() => page.evaluate(() => {
      const rows = Array.from(document.querySelectorAll("[data-lzh-works] [data-lzh-work-id]"));
      const first = rows[0] || null;
      return {
        ok: rows.length > 0,
        count: rows.length,
        firstId: first ? first.getAttribute("data-lzh-work-id") : null,
        firstText: first ? (first.innerText || "").replace(/\s+/g, " ").trim().slice(0, 120) : null,
        totalAttr: document.querySelector("[data-lzh-works]")?.getAttribute("data-lzh-works-total") || null,
      };
    }), { timeoutMs: 20000 })
    : { ok: false, count: 0, firstId: null, firstText: null, totalAttr: null };
  const dataMatches = apiError === null
    && domWorks.count === apiWorks.total
    && domWorks.firstId === apiWorks.firstId
    && domWorks.totalAttr === String(apiWorks.total);
  record(
    "A10",
    "我们页面的数据来自后端（条数/首条 id 与实时接口一致，非写死）",
    dataMatches === true,
    apiError === null
      ? "接口 " + API + "/api/novel/list 返回 " + apiWorks.total + " 部，首条 id=" + apiWorks.firstId
        + "；界面渲染 " + domWorks.count + " 行，首条 id=" + domWorks.firstId + "，total 属性=" + domWorks.totalAttr
        + "，首行文本=" + JSON.stringify(domWorks.firstText)
      : "接口不可达: " + apiError,
  );

  /* ---------- A11. 侧栏不再出现色值读数 ---------- */
  const readouts = await page.evaluate(() => {
    const col = document.querySelector("[data-lzh-sidebar]");
    const text = col ? (col.innerText || "") : "";
    const hex = text.match(/#[0-9a-fA-F]{3,8}\b/g);
    return {
      hex: hex || [],
      tokenNodes: document.querySelectorAll("[data-island-token]").length,
      islandText: (document.querySelector("[data-lzh-island]")?.innerText || "").replace(/\s+/g, " ").trim().slice(0, 200),
    };
  });
  record(
    "A11",
    "侧栏不再出现 # 开头的色值读数",
    readouts.hex.length === 0 && readouts.tokenNodes === 0,
    "命中色值=" + JSON.stringify(readouts.hex) + " 调试节点=" + readouts.tokenNodes + " 岛屿文本=" + JSON.stringify(readouts.islandText),
  );

  /* ---------- A4. React 19 岛屿可交互（展开/收起） ---------- */
  const islandReady = await waitFor(() => page.evaluate(() => {
    const island = document.querySelector("[data-lzh-island]");
    const toggle = island ? island.querySelector('[data-island-action="toggle"]') : null;
    return {
      ok: !!island && window.__LZH_ISLAND19_REACT__ !== undefined && !!toggle,
      present: !!island,
      react: window.__LZH_ISLAND19_REACT__ || null,
      versionAttr: island ? island.getAttribute("data-react-version") : null,
      expanded: toggle ? toggle.getAttribute("aria-expanded") : null,
      summary: (island?.querySelector('[data-island-summary]')?.textContent || "").trim(),
    };
  }), { timeoutMs: 25000 });
  let islandClicks = 0;
  let islandError = null;
  const islandStates = [];
  if (islandReady.ok === true) {
    for (const expected of ["true", "false"]) {
      try {
        await clickGuarded('[data-lzh-island] [data-island-action="toggle"]', { label: "island-toggle-" + expected });
        const state = await waitFor(() => page.evaluate(() => {
          const island = document.querySelector("[data-lzh-island]");
          const toggle = island ? island.querySelector('[data-island-action="toggle"]') : null;
          const list = island ? island.querySelector("[data-island-recent]") : null;
          return {
            ok: true,
            expanded: toggle ? toggle.getAttribute("aria-expanded") : null,
            list: list !== null,
            count: list ? list.querySelectorAll("[data-island-recent-id]").length : 0,
          };
        }), { timeoutMs: 8000 });
        islandStates.push(state);
        if (state.expanded === expected) islandClicks += 1;
      } catch (err) {
        islandError = String((err && err.message) || err).slice(0, 240);
        break;
      }
    }
  }
  const expandedState = islandStates[0] || { expanded: null, list: false, count: 0 };
  const collapsedState = islandStates[1] || { expanded: null, list: true, count: 0 };
  record(
    "A4",
    "我们的 React 19 岛屿可交互（展开显示最近作品 → 收起）",
    islandReady.ok === true
      && String(islandReady.react || "").startsWith("19.")
      && islandClicks === 2
      && expandedState.list === true
      && collapsedState.list === false,
    "island=" + islandReady.present + " react19=" + islandReady.react + " 摘要=" + JSON.stringify(islandReady.summary)
      + " 展开=" + JSON.stringify(expandedState) + " 收起=" + JSON.stringify(collapsedState)
      + (islandError === null ? "" : " 点击错误=" + islandError),
  );
  await shot("05-island-interaction.png");

  /* ---------- A5. 主题变量跟随 ---------- */
  const colorsOf = () => page.evaluate(() => {
    const read = (selector, prop) => {
      const el = document.querySelector(selector);
      return el ? getComputedStyle(el)[prop] : null;
    };
    return {
      sidebarBg: read("[data-lzh-sidebar]", "backgroundColor"),
      sidebarColor: read("[data-lzh-sidebar]", "color"),
      islandBg: read("[data-lzh-island]", "backgroundColor"),
      islandColor: read("[data-lzh-island]", "color"),
      worksBg: read("[data-lzh-works]", "backgroundColor"),
      bodyFill: getComputedStyle(document.body).getPropertyValue("--dsw-specific-sidebar-fill").trim(),
      dark: document.body.hasAttribute("data-ds-dark-theme"),
    };
  });
  const light = await colorsOf();
  await page.evaluate(() => document.body.setAttribute("data-ds-dark-theme", ""));
  const themeChanged = await waitFor(async () => {
    const next = await colorsOf();
    return {
      ok: next.sidebarBg !== light.sidebarBg && next.islandBg !== light.islandBg && next.worksBg !== light.worksBg,
      next,
    };
  }, { timeoutMs: 8000 });
  const dark = themeChanged.next || await colorsOf();
  await shot("06-dark-theme.png");
  await page.evaluate(() => document.body.removeAttribute("data-ds-dark-theme"));
  const themeReverted = await waitFor(async () => {
    const next = await colorsOf();
    return { ok: next.sidebarBg === light.sidebarBg, next };
  }, { timeoutMs: 5000 });
  record(
    "A5",
    "主题变量跟随（深浅色切换后侧栏/页面/岛屿都变形）",
    themeChanged.ok === true && themeReverted.ok === true,
    "侧栏 " + light.sidebarBg + " → " + dark.sidebarBg + "；页面 " + light.worksBg + " → " + dark.worksBg
      + "；岛屿 " + light.islandBg + " → " + dark.islandBg + "；切回=" + themeReverted.next.sidebarBg,
  );

  /* ---------- A6. size 16/18 随列宽切换 ---------- */
  const glyphOf = () => page.evaluate(() => {
    const glyph = document.querySelector("[data-lzh-sidebar] [data-glyph-size]");
    return glyph ? glyph.getAttribute("data-glyph-size") : null;
  });
  const wideSize = await waitFor(async () => {
    const value = await glyphOf();
    return { ok: value === "16", value };
  }, { timeoutMs: 8000 });
  let railSize = { ok: false, value: null };
  let sizeError = null;
  try {
    await clickGuarded("[data-lzh-toggle]", { label: "collapse-sidebar" });
    railSize = await waitFor(async () => {
      const value = await glyphOf();
      return { ok: value === "18", value };
    }, { timeoutMs: 10000 });
    await shot("07-rail.png");
    await clickGuarded("[data-lzh-toggle]", { label: "expand-sidebar" });
    await waitFor(async () => {
      const value = await glyphOf();
      return { ok: value === "16", value };
    }, { timeoutMs: 10000 });
  } catch (err) {
    sizeError = String((err && err.message) || err).slice(0, 240);
  }
  record(
    "A6",
    "panel glyph 的 size 随列宽切换（16 宽栏 / 18 窄轨）",
    wideSize.ok === true && railSize.ok === true && sizeError === null,
    "wide=" + wideSize.value + " → rail=" + railSize.value + (sizeError === null ? "" : " 错误=" + sizeError),
  );

  /* ---------- S3. 收尾：全程遮罩清干净 ---------- */
  // 再观察一个窗口：关掉之后不许再冒出来（晚到的引导层在这里被抓住）。
  const lateWindow = await observeOverlays(3000);
  record(
    "S3",
    "关掉引导层之后全程不反弹（含晚到的层）",
    lateWindow.ok === true,
    "收尾观察最多层数=" + lateWindow.maxLayers + " 全程见到的层=" + JSON.stringify(overlayLog),
  );

  /* ---------- S1. 控制台卫生 ---------- */
  const bad = consoleLog.filter((line) => /is not declared|already declared|Failed to load plugins|did not activate|\[lzh-plugin\]/.test(line));
  record("S1", "控制台没有座位声明/激活失败/插件降级告警", bad.length === 0, bad.length === 0 ? "无" : JSON.stringify(bad.slice(0, 3)));

  /* ---------- S4. 设置页可展开，且没有账号/余额/登录入口 ---------- */
  // 截图验收要"展开设置页"这一张；同时也是"账号体系整包下线"在设置页上的证据。
  const SETTINGS_SELECTOR = '[data-lzh-sidebar] [aria-label="设置"], [data-lzh-sidebar] [data-panel-id="settings"], [data-lzh-sidebar] button:has-text("设置")';
  const countLayers = () => page.evaluate(() => document.querySelectorAll('[role="dialog"], [role="presentation"], dialog').length);
  let settingsInfo = { ok: false, error: null, layers: 0, text: null, banned: [], providerNameMentions: [], shot: null };
  try {
    const layersBefore = await countLayers();
    await clickGuarded(SETTINGS_SELECTOR, { label: "settings" });
    const opened = await waitFor(() => page.evaluate(() => {
      const layers = Array.from(document.querySelectorAll('[role="dialog"], [role="presentation"], dialog'));
      const top = layers.length > 0 ? layers[layers.length - 1] : null;
      return {
        ok: layers.length > 0,
        layers: layers.length,
        text: top ? (top.innerText || "").replace(/\s+/g, " ").trim().slice(0, 1500) : null,
      };
    }), { timeoutMs: 20000 });
    const settingsText = opened.text || "";
    settingsInfo = {
      ok: opened.ok === true && layersBefore === 0,
      error: null,
      layers: opened.layers,
      text: settingsText.slice(0, 500),
      banned: ["账号", "余额", "登录", "充值", "开始使用"].filter((word) => settingsText.includes(word)),
      // 只记录、不作为通过条件：模型供应商名字出现在"性能与用量"说明里，
      // 不是登录层，A7 的口径也只管首屏。这里留证据给报告。
      providerNameMentions: ["DeepSeek"].filter((word) => settingsText.includes(word)),
      shot: path.join(outDir, "08-settings.png"),
    };
    await page.screenshot({ path: settingsInfo.shot, fullPage: false });
    await page.keyboard.press("Escape").catch(() => {});
    await waitFor(async () => ({ ok: (await countLayers()) === 0 }), { timeoutMs: 10000 });
  } catch (err) {
    settingsInfo.error = String((err && err.message) || err).slice(0, 240);
    await captureDiagnostics("settings", { selector: SETTINGS_SELECTOR, error: settingsInfo.error });
  }
  record(
    "S4",
    "设置页可展开，且没有账号/余额/登录/充值入口",
    settingsInfo.ok === true && settingsInfo.banned.length === 0,
    "遮罩/对话框层=" + settingsInfo.layers + " 命中账号类文案=" + JSON.stringify(settingsInfo.banned)
      + " 设置页文本前 160 字=" + JSON.stringify(String(settingsInfo.text || "").slice(0, 160))
      + (settingsInfo.providerNameMentions.length ? " 备注: 设置页正文提到 " + JSON.stringify(settingsInfo.providerNameMentions) + "（供应商名，非登录层）" : "")
      + (settingsInfo.error === null ? " 截图=08-settings.png" : " 错误=" + settingsInfo.error),
  );

  const payload = {
    url,
    api: API,
    when: new Date().toISOString(),
    results,
    overlayLog,
    selfCheck,
    overlaySlots,
    icon,
    panel,
    firstScreen: { layers: firstWindow.maxLayers, bannedHits, text: firstScreen.text.slice(0, 400) },
    center,
    back,
    data: { api: apiWorks, dom: domWorks, error: apiError },
    readouts,
    island: { ...islandReady, states: islandStates, clicks: islandClicks },
    theme: { light, dark, reverted: themeReverted.next },
    glyphSize: { wide: wideSize.value, rail: railSize.value },
    settings: settingsInfo,
    console: consoleLog.slice(-40),
  };
  fs.writeFileSync(path.join(outDir, "result.json"), JSON.stringify(payload, null, 2), "utf8");

  const failed = results.filter((r) => !r.pass);
  console.log("");
  console.log("  断言汇总: " + (results.length - failed.length) + "/" + results.length + " 通过");
  console.log("  证据: " + path.join(outDir, "result.json"));
  console.log("  截图: 01-first-screen.png / 02-our-page.png / 03-third-party-panel.png / 04-our-page-again.png / 05-island-interaction.png / 06-dark-theme.png / 07-rail.png / 08-settings.png");
  console.log("  失败自证: 任何等待/异常都会把选择器+页面文本前 500 字+截图路径落在 " + PROBE_DIR);
  await browser.close();
  process.exit(failed.length === 0 ? 0 : 1);
} catch (err) {
  console.error("  [FAIL] 验证器异常: " + String((err && err.stack) || err));
  try {
    await captureDiagnostics("fatal", { error: String((err && err.message) || err) });
  } catch (inner) {
    console.error("  [DIAG] 现场抓取失败: " + String((inner && inner.message) || inner).slice(0, 200));
  }
  try {
    await page.screenshot({ path: path.join(outDir, "99-failure.png") });
    fs.writeFileSync(path.join(outDir, "result.json"), JSON.stringify({ url, results, failure: String((err && err.message) || err), overlayLog, console: consoleLog.slice(-60) }, null, 2), "utf8");
  } catch (inner) {
    console.error("  写证据也失败了: " + String((inner && inner.message) || inner));
  }
  await browser.close().catch(() => {});
  process.exit(1);
}
