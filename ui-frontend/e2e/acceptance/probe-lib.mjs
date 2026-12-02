// 全站实机验收：Playwright 探针公共库（只读，不修改业务代码）
// 位置：ui-frontend/e2e/acceptance（与既有 e2e 同处，便于解析 playwright 依赖）
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const BASE = process.env.ACCEPT_BASE || 'http://127.0.0.1:5300';
export const EVIDENCE = path.resolve(HERE, '..', '..', '..', 'docs', '全站实机验收-20261114', 'evidence');

export function ensureEvidence() {
  fs.mkdirSync(EVIDENCE, { recursive: true });
}

export async function openApp({ viewport = { width: 1280, height: 800 }, storage = null, contextOptions = {} } = {}) {
  ensureEvidence();
  // 默认有头：实机验收必须让用户看到真实浏览器窗口与操作过程
  const headless = process.env.ACCEPT_HEADLESS === '1';
  const browser = await chromium.launch({ channel: 'chrome', headless, slowMo: Number(process.env.ACCEPT_SLOWMO || 120) });
  const context = await browser.newContext({
    viewport,
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    storageState: storage || undefined,
    ...contextOptions,
  });
  const page = await context.newPage();
  const logs = { console: [], pageErrors: [], failed: [], api: [] };
  page.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning') {
      logs.console.push({ type: m.type(), text: m.text().slice(0, 500) });
    }
  });
  page.on('pageerror', (e) => logs.pageErrors.push(String(e).slice(0, 800)));
  page.on('requestfailed', (r) => logs.failed.push({ url: r.url().slice(0, 300), err: r.failure()?.errorText }));
  page.on('response', (r) => {
    const u = r.url();
    const pathname = (() => {
      try {
        return new URL(u).pathname;
      } catch {
        return '';
      }
    })();
    // 只记后端 API（排除 /src/api/*.ts 这类前端模块请求）
    if (pathname.startsWith('/api/') || pathname.startsWith('/ws/')) {
      logs.api.push({ method: r.request().method(), url: `${pathname}${new URL(u).search}`, status: r.status() });
    }
  });
  return { browser, context, page, logs };
}

export function resetLogs(logs) {
  logs.console.length = 0;
  logs.pageErrors.length = 0;
  logs.failed.length = 0;
  logs.api.length = 0;
}

export async function shot(page, name) {
  ensureEvidence();
  const file = path.join(EVIDENCE, `${name}.png`);
  await page.screenshot({ path: file, fullPage: false });
  return file;
}

export async function goto(page, route, { wait = 1200 } = {}) {
  await page.goto(`${BASE}${route}`, { waitUntil: 'domcontentloaded', timeout: 120000 });
  await page.waitForTimeout(wait);
}

export async function visibleText(page) {
  return (await page.evaluate(() => document.body.innerText || '')).slice(0, 20000);
}

export function summarize(logs) {
  const apiErrors = logs.api.filter((a) => a.status >= 400);
  return {
    consoleErrors: logs.console.filter((c) => c.type === 'error').slice(0, 20),
    consoleWarnings: logs.console.filter((c) => c.type === 'warning').slice(0, 10),
    pageErrors: logs.pageErrors.slice(0, 10),
    failedRequests: logs.failed.slice(0, 10),
    apiErrors: apiErrors.slice(0, 30),
    apiCount: logs.api.length,
    apiCalls: logs.api.slice(0, 60),
  };
}

export function writeResult(name, data) {
  ensureEvidence();
  const file = path.join(EVIDENCE, `${name}.json`);
  fs.writeFileSync(file, JSON.stringify(data, null, 2), 'utf-8');
  return file;
}

/** 点击第一个包含指定文字且可见的元素（按钮/链接/menuitem/标签） */
export async function clickText(
  page,
  text,
  { selector = 'button, a, [role="menuitem"], [role="tab"], .ant-tabs-tab, li', timeout = 8000 } = {},
) {
  const candidates = page.locator(selector).filter({ hasText: text });
  const n = await candidates.count();
  for (let i = 0; i < n; i++) {
    const el = candidates.nth(i);
    if (await el.isVisible().catch(() => false)) {
      await el.click({ timeout });
      return true;
    }
  }
  return false;
}

/**
 * 快速读取某选择器的文本：元素不存在时立即返回空串。
 * 注意：locator.innerText() 在元素缺失时会等到默认超时（30s），逐按钮探针里
 * 连续用它判断 toast/弹窗会把一次点击拖成分钟级；这里先 count() 再读。
 */
export async function textIfPresent(page, selector) {
  const loc = page.locator(selector);
  const n = await loc.count().catch(() => 0);
  if (!n) return '';
  return (await loc.first().innerText().catch(() => '')).replace(/\s+/g, ' ').trim();
}

/** 页面健康快照：白屏/未捕获异常/接口错误 */
export async function pageHealth(page, logs) {
  const bodyLen = (await page.evaluate(() => document.body.innerText || '')).trim().length;
  return {
    bodyTextLen: bodyLen,
    blank: bodyLen < 10,
    ...summarize(logs),
  };
}
