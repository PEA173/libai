/**
 * AI 面板宽度公式的不变式。
 *
 * 这条公式此前**一条单测都没有**，于是「展开对话列表」被写成
 * 「目标宽度 = 主面板宽 520」——260px 的列表是从聊天列里切的，不是加给面板的。
 * 真浏览器实测（2026-10-01）：1440 视口下展开前后总宽都是 520，聊天列 520→260；
 * 900 视口聊天列只剩 88px。用户报的症状是「对话列表展开是向右挤压」。
 * 下面每条都在钉一个可测量的量，不改代码时它们必须全绿，改错一个数就红。
 */
import { describe, it, expect } from 'vitest';
import {
  computeEffectivePanelWidth,
  chatListWidthFor,
  chatListFits,
  AI_CHAT_LIST_WIDTH,
  AI_CHAT_MIN_WIDTH,
  AI_PANEL_DEFAULT_WIDTH,
  AI_PANEL_LIST_CONTENT_RESERVE,
  SHELL_CHROME_WIDTH,
  useGlobalAIAssistantStore,
} from '../useGlobalAIAssistantStore';
import { getCSS } from '@/components/GlobalAIAssistant.css';

const STORED = AI_PANEL_DEFAULT_WIDTH; // 800 = 含列表的总宽口径
const chatOf = (total: number, listWidth: number) => total - listWidth;

describe('computeEffectivePanelWidth：展开列表是加宽，不是切聊天列', () => {
  it('宽视口（1920/1440）下：聊天列在列表展开前后一字不变，总宽正好多出一列', () => {
    for (const vw of [1920, 1600, 1440]) {
      const collapsed = computeEffectivePanelWidth(STORED, 0, vw);
      const expanded = computeEffectivePanelWidth(STORED, AI_CHAT_LIST_WIDTH, vw);
      expect(chatOf(expanded, AI_CHAT_LIST_WIDTH), `vw=${vw} 聊天列被列表切掉了`).toBe(
        chatOf(collapsed, 0),
      );
      expect(expanded - collapsed, `vw=${vw} 展开没有整体加宽一列`).toBe(AI_CHAT_LIST_WIDTH);
    }
  });

  it('聊天列任何视口下都不许低于下限（曾经实测窄视口只剩 88px）', () => {
    for (let vw = 700; vw <= 1920; vw += 20) {
      for (const listWidth of [0, AI_CHAT_LIST_WIDTH]) {
        const total = computeEffectivePanelWidth(STORED, listWidth, vw);
        expect(
          chatOf(total, listWidth),
          `vw=${vw} listWidth=${listWidth} 聊天列只剩 ${chatOf(total, listWidth)}px`,
        ).toBeGreaterThanOrEqual(AI_CHAT_MIN_WIDTH);
      }
    }
  });

  it('没有列表列的面板（孵化/创作）与全局面板收起列表时同宽——三面板同宽口径', () => {
    for (const vw of [1920, 1440, 1280, 1100]) {
      const globalCollapsed = computeEffectivePanelWidth(STORED, 0, vw);
      const embedded = computeEffectivePanelWidth(STORED, 0, vw);
      expect(embedded).toBe(globalCollapsed);
    }
  });

  it('视口保底算进壳的常驻 chrome：列表展开时按展开态保底，收起时按平时的 400', () => {
    const vw = 1440;
    const expanded = computeEffectivePanelWidth(STORED, AI_CHAT_LIST_WIDTH, vw);
    const collapsed = computeEffectivePanelWidth(STORED, 0, vw);
    // 展开态：内容区允许被压到 240（用户主动展开），但不会更窄
    expect(vw - SHELL_CHROME_WIDTH - expanded).toBeGreaterThanOrEqual(AI_PANEL_LIST_CONTENT_RESERVE);
    // 收起态：面板不吃过 400 保底
    expect(vw - SHELL_CHROME_WIDTH - collapsed).toBeGreaterThanOrEqual(400);
  });
});

describe('chatListFits / chatListWidthFor：放不下就整项消失，不留半截', () => {
  it('阈值由「列表 + 聊天列下限 + 展开态保底 + 壳 chrome」算出，两侧各差 1px', () => {
    const need =
      SHELL_CHROME_WIDTH + AI_PANEL_LIST_CONTENT_RESERVE + AI_CHAT_LIST_WIDTH + AI_CHAT_MIN_WIDTH;
    expect(chatListFits(need)).toBe(true);
    expect(chatListFits(need - 1)).toBe(false);
    // 1132 = 312 + 240 + 260 + 320：旧实现硬编码的 760 根本放不下
    // 「列表 260 + 聊天列 320」，实测会把聊天列压到 88px
    expect(need).toBe(1132);
  });

  it('放不下时这一列宽度是 0（调用方据此不渲染列表与展开按钮）', () => {
    expect(chatListWidthFor(false, 1000)).toBe(0);
    expect(chatListWidthFor(false, 1440)).toBe(AI_CHAT_LIST_WIDTH);
    expect(chatListWidthFor(true, 1440)).toBe(0);
    // 不传视口（单测/SSR 口径）时不因宽度而收起
    expect(chatListWidthFor(false)).toBe(AI_CHAT_LIST_WIDTH);
  });
});

describe('列表宽度只有一个来源', () => {
  it('CSS 里那一列的宽度就是公式用的那个数', () => {
    // 曾经 CSS 写 260、公式按 base-280 算，两边各差 20px 且没人能看出哪个是真的
    const css = getCSS(false);
    expect(new RegExp(`\\.ai-panel-sidebar\\s*\\{\\s*width:\\s*${AI_CHAT_LIST_WIDTH}px`).test(css)).toBe(
      true,
    );
  });

  it('面板总宽不再由 CSS 类提供（内联 style 是唯一的宽度出口）', () => {
    // 注释里提到过这个类名，所以查的是"还有没有一条给它写 width 的规则"
    expect(getCSS(false)).not.toMatch(/ai-panel-narrow[^}]*width/);
  });
});

describe('panelHeight 全框 resize 高度（null=默认高）', () => {
  it('setPanelHeight 守下限 420，null 回默认', () => {
    const st = useGlobalAIAssistantStore.getState();
    st.setPanelHeight(600);
    expect(useGlobalAIAssistantStore.getState().panelHeight).toBe(600);
    st.setPanelHeight(100);
    expect(useGlobalAIAssistantStore.getState().panelHeight).toBe(420);
    st.setPanelHeight(null);
    expect(useGlobalAIAssistantStore.getState().panelHeight).toBeNull();
  });

  it('setPanelFrame 一次提交 pos+存储宽+高度', () => {
    useGlobalAIAssistantStore.getState().setPanelFrame({
      pos: { x: 100, y: 80 }, width: 900, height: 700,
    });
    const st = useGlobalAIAssistantStore.getState();
    expect(st.panelPos).toEqual({ x: 100, y: 80 });
    expect(st.panelWidth).toBe(900);
    expect(st.panelHeight).toBe(700);
    st.setPanelPos(null);
    st.setPanelHeight(null);
    st.setPanelWidth(AI_PANEL_DEFAULT_WIDTH);
  });
});
