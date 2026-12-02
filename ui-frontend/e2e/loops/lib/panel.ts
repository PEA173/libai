/**
 * 全局面板（GlobalAIAssistant）的驱动件。
 *
 * 为什么统一用全局面板：它是唯一不依赖「先有项目/章节」就能打开的对话入口，
 * 而且它的会话真的落 app.db 的 chat_threads / chat_messages（T-217），
 * 闭环的第三段（数据落库）才有真东西可查。选择器全部来自产品自身的 DOM 标记：
 *   · 悬浮球      layouts/MainLayout.tsx:370  .ds-ai-avatar
 *   · 输入框      components/GlobalAIAssistant.tsx:5843  [data-testid=global-input]
 *   · 发送        components/GlobalAIAssistant.tsx:5844  [data-testid=global-send]
 *   · 消息行      GlobalAIAssistant.tsx:6384  .ai-message.ai-message-{role}
 */
import { expect, type Page } from '@playwright/test';

export const PANEL_TIMEOUT = 60_000;

/**
 * 输入框就是那颗 textarea（antd TextArea 把 data-testid 透传到内层 textarea 上）。
 * 必须限定 :visible —— 面板收起时 DOM 还在，只是被挪到视口外，
 * 取第一个会点到"看得见却不在视口里"的那一个（实测 Playwright 会一直重试直到超时）。
 */
export const composerInput = (page: Page) => page.locator('textarea[data-testid="global-input"]:visible').first();
export const sendButton = (page: Page) => page.locator('[data-testid="global-send"]:visible').first();
export const assistantMessages = (page: Page) => page.locator('.ai-message-assistant');
export const userMessages = (page: Page) => page.locator('.ai-message-user');

/** 打开首页并展开全局面板（已展开就不重复点） */
export async function openGlobalPanel(page: Page): Promise<void> {
  await page.goto('/');
  const avatar = page.locator('.ds-ai-avatar').first();
  await expect(avatar, '首页没有渲染 AI 悬浮球（.ds-ai-avatar）').toBeVisible({ timeout: PANEL_TIMEOUT });
  // 「DOM 里有」不等于「打开了」：面板收起时输入卡仍在 DOM，只是被挪到视口外。
  // 所以判据是 toBeInViewport，不是 isVisible —— 上一版就是在这里假通过、然后点不到发送。
  // 一次只做一件事：判「在不在视口内」→ 不在就点一次 → 再看。
  // 连点两下会把面板又关掉（悬浮球是开关），上一版就是这么把自己点没的。
  for (let attempt = 0; attempt < 4; attempt++) {
    if (await inViewport(composerInput(page))) return;
    await avatar.click();
    await page.waitForTimeout(800);
  }
  expect(await inViewport(composerInput(page)), '点了 4 次悬浮球，输入框始终在视口外（面板没展开）').toBe(true);
}

/** 元素是否真的落在视口内（必须完全在视口内，中心点在视口内才能被点击） */
async function inViewport(locator: ReturnType<Page['locator']>): Promise<boolean> {
  try {
    return await locator.evaluate((el) => {
      const r = el.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      return (
        r.width > 0 &&
        r.height > 0 &&
        r.left >= 0 &&
        r.right <= vw &&
        r.top >= 0 &&
        r.bottom <= vh
      );
    });
  } catch {
    return false;
  }
}

/**
 * 发一句话（真的填进输入框 + 真的点发送按钮），并**核对这句话真的发出去了**。
 *
 * 为什么要核对：面板在模型连通性探测期间会重挂载输入卡，敲到一半的字会被清掉，
 * 于是「点发送」什么都没发、也没有任何报错——上一版就是这么红成「助手正文是空的」的
 * （实测：真实链路下 10 条用例无一条发出 /api/ai/chat/stream）。
 * 这里不再假设"敲了就一定在"：敲完读回 DOM 值，不等就重敲；点完发送确认用户气泡出现。
 */
export async function sendChat(page: Page, text: string): Promise<void> {
  const input = composerInput(page);
  const btn = sendButton(page);
  const head = text.slice(0, 12);
  for (let attempt = 0; attempt < 3; attempt++) {
    await input.scrollIntoViewIfNeeded().catch(() => {});
    await input.click();
    // 用真的敲键盘而不是 fill：受控输入框在 fill 下只改了 DOM 值，
    // 面板自己的 state.inputText 可能仍是空的，于是「点了发送但什么都没发」。
    await input.pressSequentially(text, { delay: 8 });
    const value = await input.inputValue().catch(() => '');
    if (value.includes(head)) break;
    await page.waitForTimeout(600);
  }
  const kept = await input.inputValue().catch(() => '');
  expect(kept, '输入框里没有留下要发的那句话（面板重挂载把字吃掉了）：' + JSON.stringify(kept)).toContain(head);
  await expect(btn, '发送按钮不可点（面板没就绪或被禁用）').toBeEnabled({ timeout: PANEL_TIMEOUT });
  await btn.click();
  // 「真的发出去了」的界面证据：用户气泡出现
  await expect(
    userMessages(page).filter({ hasText: head }).first(),
    '点了发送，但界面上没有出现这句话（发送被静默吞掉了）',
  ).toBeVisible({ timeout: 30_000 });
}

export async function lastAssistantText(page: Page): Promise<string> {
  const content = page.locator('.ai-message-assistant .ai-message-content').last();
  if ((await content.count()) > 0) {
    const t = (await content.innerText()).trim();
    if (t) return t;
  }
  const nodes = assistantMessages(page);
  const n = await nodes.count();
  if (n === 0) return '';
  return (await nodes.nth(n - 1).innerText()).trim();
}

export interface StreamSample {
  lengths: number[];
  growthGapsMs: number[];
  finalText: string;
}

/**
 * 盯着助手正文的长度变化，直到它不再生长。
 * 判「流式」用的就是长度变化次数与间隔：一次性塞进 DOM 的回答只有 1 次变化、间隔为 0。
 */
export async function watchStreamGrowth(page: Page, timeoutMs = 90_000, intervalMs = 40): Promise<StreamSample> {
  const started = Date.now();
  const lengths: number[] = [];
  const growthGapsMs: number[] = [];
  let lastGrowAt = Date.now();
  let stable = 0;
  while (Date.now() - started < timeoutMs) {
    const text = await lastAssistantText(page);
    const len = text.length;
    if (lengths.length === 0 || len !== lengths[lengths.length - 1]) {
      lengths.push(len);
      const now = Date.now();
      if (lengths.length > 1) growthGapsMs.push(now - lastGrowAt);
      lastGrowAt = now;
      stable = 0;
    } else {
      stable += intervalMs;
    }
    const isStreaming = (await page.locator('[aria-label="停止生成"]:visible').count()) > 0;
    if (!isStreaming && lengths.length > 1 && stable >= 1000) break;
    await page.waitForTimeout(intervalMs);
  }
  return { lengths, growthGapsMs, finalText: await lastAssistantText(page) };
}

export const webSearchToggle = (page: Page) => page.locator('[data-testid="ai-composer-web-search"]:visible').first();

/**
 * 把「联网」开关点到指定态。
 * 控件是三态循环（自判 → 强制 → 关），aria-label 里写着当前态，
 * 所以按 label 判断而不是按点击次数猜。文案见 design-system/copy/plainCopy.ts:1265-1267。
 */
export async function setWebSearchMode(page: Page, mode: 'auto' | 'on' | 'off', label: string): Promise<void> {
  const toggle = webSearchToggle(page);
  await expect(toggle, '输入卡上没有「联网」开关').toBeVisible({ timeout: PANEL_TIMEOUT });
  for (let i = 0; i < 4; i++) {
    const current = (await toggle.getAttribute('aria-label')) || '';
    if (current.includes(label)) return;
    await toggle.click();
    await page.waitForTimeout(200);
  }
  const final = (await toggle.getAttribute('aria-label')) || '';
  throw new Error('点了 4 次「联网」开关仍是「' + final + '」，没能切到「' + label + '」（期望 ' + mode + '）');
}
