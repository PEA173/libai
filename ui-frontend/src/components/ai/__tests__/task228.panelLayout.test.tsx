// @vitest-environment jsdom
/**
 * T-228 · AI 助手面板的布局与页边距（用户截图 645×924 窄面板）
 *
 * 用户原话：「你看看这个布局和页边距」——输入区上方一块空档、底栏堆三行、
 * 内容区/输入区/底栏三种左右内边距混用（0 16px / 0 12px / 0 2px）。
 *
 * 本文件钉住壳的契约：
 *   a. 输入区上方没有「附件/引用」占位空块：空就一个像素都不占；
 *   b. 底栏只有一行：左提示 / 右用量，同一个 flex row；
 *   c/d. 头部 / 输入区 / 底栏的左右内边距引用同一个变量（不再各写一套）；
 *   e. 首行与末行到边框的距离相等（头部内容居中 10px = 底栏下内边距 10px）；
 *   f. 窄面板不横向溢出：提示可省略号截断、用量不压缩；
 *   g. 只有内容区可滚：输入区与底栏是 flexShrink:0 的固定行；
 *   h. 窄面板（≤700px）用量降级成短文案，全文放 title 悬浮；
 *   反. 壳里不许再出现写死的横向内边距（这正是本次修的病根）。
 *
 * 真实像素（computedStyle 的实际数值）由 ui-frontend/_t228_panel_measure.mjs
 * 在真浏览器里量，见 docs/T-228-ai-panel-layout.md；jsdom 不做布局，
 * 这里断言的是「同一份声明」，两侧合起来才是完整证据。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

let respond: (cfg?: unknown) => unknown = () => unknownBudget();
const getMock = vi.fn(async (_url: string, cfg?: unknown) => ({ data: respond(cfg) }));

vi.mock('@/api/client', () => ({
  default: { get: (...args: unknown[]) => getMock(...(args as [string, never])) },
}));

import {
  AssistantShell,
  AI_PANEL_GUTTER,
  AI_PANEL_HEADER_HEIGHT,
  AI_PANEL_NARROW_MAX_WIDTH,
} from '../AssistantShell';
import { ContextMeter, summarizeContextUsage } from '../ContextMeter';

// antd 的 Tooltip/Progress 依赖 ResizeObserver；jsdom 没有，打个空桩（与仓库其它用例同一手法）
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ROStub;

/** 模型没声明窗口：面板底栏读作「未知（未识别到模型窗口）」（用户截图里那句） */
const unknownBudget = () => ({
  context_limit: null,
  window: null,
  window_known: false,
  limit_source: 'unknown',
  reserved: 8_000,
  used: 1,
  remaining: null,
  usage_pct: null,
  compression_status: 'unknown',
  auto_clear: true,
  details: {},
});

/** 已知窗口：宽面板上的完整读数（12.8 万 − 预留 8 千） */
const knownBudget = () => ({
  context_limit: 120_000,
  window: 128_000,
  window_known: true,
  limit_source: 'model:m-test',
  reserved: 8_000,
  used: 2_000,
  remaining: 118_000,
  usage_pct: 2,
  compression_status: 'normal',
  auto_clear: true,
  details: {},
});

beforeEach(() => {
  cleanup();
  getMock.mockReset();
  respond = () => unknownBudget();
});

const shellProps = { title: 'AI 助手', onClose: () => {}, testId: 'shell' };

const readSrc = (seg: string[]) => readFileSync(resolve(__dirname, ...seg), 'utf-8');

describe('T-228 AI 面板布局与页边距', () => {
  it('a) 输入区上方没有附件/引用占位空块：composer 里只有调用方给的内容', () => {
    render(
      <AssistantShell
        {...shellProps}
        width={645}
        composer={<div data-testid="input-card">输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<ContextMeter activeTokenCount={2000} />}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const composer = screen.getByTestId('assistant-shell-composer');
    // 空就一个节点都不多：没有 anchors / attachments 的占位盒子
    expect(composer.children).toHaveLength(1);
    expect(composer.firstElementChild).toBe(screen.getByTestId('input-card'));
    expect(composer.querySelector('.ai-context-anchors')).toBeNull();
    expect(composer.querySelector('.ai-attachments-grid')).toBeNull();
    // 并且上内边距为 0：内容区自己的下内边距已经给足，再叠一层就是那块空档
    expect(composer.style.paddingTop).toBe('0px');
  });

  it('b) 底栏只有一行：左提示 / 右用量，两者是同一个 flex row 的兄弟节点', () => {
    render(
      <AssistantShell
        {...shellProps}
        width={645}
        composer={<div>输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<span data-testid="usage">上下文用量</span>}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const row = screen.getByTestId('assistant-shell-footer-meta');
    const hint = screen.getByTestId('assistant-shell-footer-hint');
    const usage = screen.getByTestId('assistant-shell-footer-usage');

    // 一行 = 同一个 flex 容器里的两个兄弟（不是两行 <div> 摞起来）
    expect(row.style.display).toBe('flex');
    expect(row.style.flexDirection).toBe('');
    expect(row.children).toHaveLength(2);
    expect(row.children[0]).toBe(hint);
    expect(row.children[1]).toBe(usage);
    expect(hint.textContent).toContain('Shift + Enter 换行');
    expect(usage).toContainElement(screen.getByTestId('usage'));
    // 用量钉在右侧：左提示吃掉剩余宽度，用量不抢位
    expect(usage.style.marginLeft).toBe('auto');
  });

  it('c) 头部 / 输入区 / 底栏的左右内边距引用同一个变量', () => {
    render(
      <AssistantShell
        {...shellProps}
        width={645}
        tabs={[{ key: 'chat', label: '对话' }]}
        activeTab="chat"
        composer={<div>输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<span>用量</span>}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const header = screen.getByTestId('assistant-shell-header');
    const tabs = screen.getByTestId('assistant-shell-tabs');
    const composer = screen.getByTestId('assistant-shell-composer');
    const footer = screen.getByTestId('assistant-shell-footer-meta');

    expect(AI_PANEL_GUTTER).toBe('var(--ai-panel-gutter, 16px)');
    for (const el of [header, tabs, composer, footer]) {
      // 四处引用同一个变量 ⇒ 数值不可能再分叉
      expect(el.style.paddingLeft).toBe(AI_PANEL_GUTTER);
      expect(el.style.paddingRight).toBe(AI_PANEL_GUTTER);
    }
  });

  it('d) 变量兜底值 16px 与内容区（消息列表 padding 16px）同一数值', () => {
    // 令牌文件里就是这一行 —— 三处引用它，数值不可能再分叉
    const tokens = readSrc(['../../../design-system/tokens/spacing.css']);
    expect(tokens).toContain('--ai-panel-gutter: 16px;');
    // 内容区的 16px 由面板自己的消息列表给出（.ai-panel-messages），与兜底值相同
    expect(readSrc(['../../GlobalAIAssistant.css.ts'])).toContain('.ai-panel-messages {');
    expect(AI_PANEL_GUTTER).toContain('16px');
  });

  it('e) 首行与末行到边框距离相等：头部内容居中 10px = 底栏下内边距 10px', () => {
    render(
      <AssistantShell
        {...shellProps}
        width={645}
        composer={<div>输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<span>用量</span>}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const footer = screen.getByTestId('assistant-shell-footer-meta');
    // 底栏最后一行到面板下边框
    const bottomInset = Number.parseFloat(footer.style.paddingBottom || '0');
    // 头部 48px 高、关闭按钮 28px 高 ⇒ 内容到上边框 (48 − 28) / 2
    const topInset = (AI_PANEL_HEADER_HEIGHT - 28) / 2;
    expect(topInset).toBe(10);
    expect(bottomInset).toBe(topInset);
  });

  it('f) 窄面板不横向溢出：提示可省略号截断，用量不压缩', () => {
    render(
      <AssistantShell
        {...shellProps}
        width={AI_PANEL_NARROW_MAX_WIDTH}
        composer={<div>输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<ContextMeter activeTokenCount={2000} />}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const hint = screen.getByTestId('assistant-shell-footer-hint');
    expect(Number.parseFloat(hint.style.minWidth || '1')).toBe(0);
    expect(hint.style.overflow).toBe('hidden');
    expect(hint.style.textOverflow).toBe('ellipsis');
    expect(hint.style.whiteSpace).toBe('nowrap');

    const usage = screen.getByTestId('assistant-shell-footer-usage');
    expect(usage.style.flexShrink).toBe('0');
    expect(Number.parseFloat(usage.style.minWidth || '1')).toBe(0);
  });

  it('g) 只有内容区可滚：内容区可缩，输入区与底栏是固定行', () => {
    render(
      <AssistantShell
        {...shellProps}
        width={645}
        composer={<div>输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<span>用量</span>}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    expect(screen.getByTestId('shell').style.overflow).toBe('hidden');
    const body = screen.getByTestId('assistant-shell-body');
    expect(body.style.flexGrow).toBe('1');
    expect(Number.parseFloat(body.style.minHeight || '1')).toBe(0);
    expect(screen.getByTestId('assistant-shell-composer').style.flexShrink).toBe('0');
    expect(screen.getByTestId('assistant-shell-footer-meta').style.flexShrink).toBe('0');
  });

  it('h) 窄面板用量降级成短文案，但明细面板仍可悬浮/点击打开', async () => {
    render(
      <AssistantShell
        {...shellProps}
        width={645}
        composer={<div>输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<ContextMeter modelId="m-nowin" />}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const short = await screen.findByTestId('context-meter-short');
    await waitFor(() => expect(short.textContent).toBe('未知'));

    const meter = screen.getByTestId('context-meter');
    expect(meter.getAttribute('data-density')).toBe('narrow');
    // 窄面板不再把计量条 display:none 掉（那样只剩一行死文字，点不出「上下文用量」面板）。
    // 同一份计量条覆盖在短文案上作为热区，悬浮/点击都能打开完整明细。
    const trigger = screen.getByTestId('context-meter-panel-trigger');
    expect(meter).toContainElement(trigger);
    expect(trigger.getAttribute('style') || '').not.toContain('display: none');
    await waitFor(() => expect(trigger.textContent).toContain('未识别到模型窗口'));
  });

  it('h2) 宽面板不降级：完整读数照旧，不出现短文案、不挂 title', async () => {
    respond = () => knownBudget();
    render(
      <AssistantShell
        {...shellProps}
        width={1280}
        composer={<div>输入框</div>}
        composerHint="Shift + Enter 换行"
        footerMeta={<ContextMeter modelId="m-test" activeTokenCount={2000} />}
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const meter = await screen.findByTestId('context-meter');
    await waitFor(() => expect(meter.textContent).toContain('当前模型窗口 12.8 万'));
    expect(screen.queryByTestId('context-meter-short')).toBeNull();
    expect(meter.getAttribute('title')).toBeNull();
    expect(meter.getAttribute('data-density')).toBe('comfortable');
  });

  it('i2) 短文案只压缩读数，不编造数字', () => {
    expect(summarizeContextUsage('上下文用量 0% 已用 2 千 / 当前模型窗口 12.8 万（扣除预留 8 千）')).toBe('上下文用量 0%');
    expect(summarizeContextUsage('上下文用量：未知（未识别到模型窗口）· 已用 1 tok')).toBe('未知');
    expect(summarizeContextUsage('上下文用量：未选择模型')).toBe('未选模型');
    expect(summarizeContextUsage('上下文用量：读取中…')).toBe('用量读取中…');
    expect(summarizeContextUsage('上下文用量：读取失败（可点重试）')).toBe('读取失败');
    expect(summarizeContextUsage('')).toBe('上下文用量');
  });

  it('反）壳里不许再出现写死的横向内边距（0 16px / 0 12px / 0 2px 三种混用）', () => {
    const src = readSrc(['../AssistantShell.tsx']);
    expect(src).not.toContain("padding: '0 16px'");
    expect(src).not.toContain("padding: '0 12px'");
    expect(src).not.toContain("padding: '0 16px 8px'");
    expect(src).not.toContain("padding: '8px 16px 14px'");
    expect(src).not.toContain("padding: inline ? '0 2px' : 0");
    // 四处都走同一个变量
    expect(src.match(/AI_PANEL_GUTTER/g)?.length ?? 0).toBeGreaterThanOrEqual(4);
  });
});
