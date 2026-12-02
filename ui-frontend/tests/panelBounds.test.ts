/**
 * T-388 · 面板边界（panelBounds）纯函数用例
 *
 * 为什么这里不量像素：本套件跑在 node 环境（无布局引擎），jsdom 同样不做布局——
 * 它不会解析 calc()、也不会给元素算宽高，getBoundingClientRect 恒返回 0。
 * 所以「五档都装得下」这件事必须拆成两半验证：
 *   1. 样式表达式正确（本文件 + src/design-system/__tests__/panelBounds.render.test.tsx）
 *   2. 真机像素（e2e/t388-panel-bounds.spec.ts，Playwright + 本机 Chrome 量 rect）
 * 这里用 panelFits() 把 CSS min() 的算式镜像成数值，才可能在无布局环境里断言五个档位。
 */
import { describe, expect, it } from 'vitest';
import {
  PANEL_BOUNDS_CLASS,
  PANEL_GUTTER,
  PANEL_GUTTER_NARROW,
  PANEL_NARROW_BREAKPOINT,
  PANEL_SCROLL_AREA,
  panelBounds,
  panelDrawerProps,
  panelFits,
  panelFrameStyle,
  panelGutterFor,
  panelHeight,
  panelModalFitsHeight,
  panelModalHeight,
  panelModalProps,
  panelModalTopFor,
  PANEL_MODAL_TOP,
  PANEL_MODAL_TOP_NARROW,
  panelWidth,
} from '@/design-system/layout/panelBounds';

const VIEWPORTS = [
  { name: '1440', w: 1440, h: 900 },
  { name: '1024', w: 1024, h: 768 },
  { name: '800', w: 800, h: 600 },
  { name: '640', w: 640, h: 480 },
  { name: '480', w: 480, h: 800 },
];

/** 仓库里真实出现过的设计宽（含改造前的 980/900/860/800/780/760/720/680） */
const DESIGN_WIDTHS = [980, 900, 860, 800, 780, 760, 720, 680, 640, 620, 560, 520, 480, 420, 340];

describe('panelWidth / panelFits —— 五档视口，任何设计宽都装得下', () => {
  for (const vp of VIEWPORTS) {
    const gutter = vp.w < PANEL_NARROW_BREAKPOINT ? PANEL_GUTTER_NARROW : PANEL_GUTTER;
    const limit = vp.w - gutter;
    for (const design of DESIGN_WIDTHS) {
      it(`设计宽 ${design}px · 视口 ${vp.name} ⇒ 实际 ≤ ${limit}px`, () => {
        expect(panelFits(design, vp.w)).toBe(Math.min(design, limit));
        expect(panelFits(design, vp.w)).toBeLessThanOrEqual(vp.w);
        const css = panelWidth(design);
        expect(css).toBe(`min(${design}px, calc(100vw - 32px))`);
        expect(css).toContain('calc(100vw');
      });
    }
  }

  it('窄窗口（<640）留白收成 16px，常规档 32px', () => {
    expect(panelGutterFor(639)).toBe(PANEL_GUTTER_NARROW);
    expect(panelGutterFor(640)).toBe(PANEL_GUTTER);
    expect(panelGutterFor(1440)).toBe(PANEL_GUTTER);
    // 480 档：设计宽再大，实际也只能到 464px（两侧各 8px）
    expect(panelFits(980, 480)).toBe(464);
    expect(panelFits(420, 480)).toBe(420);
  });

  it('不给设计宽时退化成纯视口算式（自绘面板用得上）', () => {
    expect(panelWidth()).toBe('calc(100vw - 32px)');
    expect(panelHeight()).toBe('calc(100vh - 32px)');
  });
});

describe('panelHeight —— 高度也收在视口内', () => {
  for (const vp of VIEWPORTS) {
    for (const design of [900, 720, 520, 320]) {
      it(`设计高 ${design}px · 视口 ${vp.name} ⇒ 实际 ≤ ${vp.h}px`, () => {
        const limit = vp.h - PANEL_GUTTER;
        expect(Math.min(design, limit)).toBeLessThanOrEqual(vp.h);
        expect(panelHeight(design)).toBe(`min(${design}px, calc(100vh - 32px))`);
      });
    }
  }
});

describe('弹窗高度预算 —— 顶部偏移要一起扣（T-419）', () => {
  it('顶部偏移：宽屏用 antd 默认 100px，≤1023 与 mobile.css 同步收到 8px', () => {
    expect(PANEL_MODAL_TOP).toBe(100);
    expect(PANEL_MODAL_TOP_NARROW).toBe(8);
    expect(panelModalTopFor(1440)).toBe(100);
    expect(panelModalTopFor(1024)).toBe(100);
    expect(panelModalTopFor(1023)).toBe(8);
    expect(panelModalTopFor(800)).toBe(8);
    expect(panelModalTopFor(480)).toBe(8);
  });

  for (const vp of VIEWPORTS) {
    it('设计高再大，top + 实际高度也 ≤ 视口高 · ' + vp.name, () => {
      const h = panelModalFitsHeight(4000, vp.w, vp.h);
      expect(h).toBe(vp.h - panelModalTopFor(vp.w) - panelGutterFor(vp.w));
      expect(panelModalTopFor(vp.w) + h).toBeLessThanOrEqual(vp.h);
      // 设计高本身小于预算时按设计高走，不多占
      expect(panelModalFitsHeight(200, vp.w, vp.h)).toBe(200);
    });
  }

  it('四档实测数字（与 e2e/t419 的真机 rect 对齐）', () => {
    expect([1440, 1024, 800, 480].map(w => panelModalFitsHeight(4000, w, w === 1440 ? 900 : w === 1024 ? 768 : w === 800 ? 600 : 800)))
      .toEqual([768, 636, 560, 776]);
  });
});

describe('对外三件套：Modal props / Drawer props / 自绘面板 style', () => {
  it('panelModalProps：width 带 min()+100vw，且内容区内部滚动', () => {
    const p = panelModalProps(720, 520);
    expect(p.width).toBe('min(720px, calc(100vw - 32px))');
    expect(p.style.maxWidth).toBe('calc(100vw - 32px)');
    // 给了设计高就取 min(设计高, 高度预算)；只给宽度时就是高度预算本身
    expect(p.styles.container.maxHeight).toBe(panelModalHeight(520));
    expect(panelModalProps(720).styles.container.maxHeight).toBe(panelModalHeight());
    // 高度预算必须扣掉 Modal 的顶部偏移（T-419 的根因），只扣留白就会把底部按钮推出窗口
    expect(p.styles.container.maxHeight).toContain('calc(100vh - var(--ds-panel-modal-top');
    expect(p.styles.container.maxHeight).toContain('var(--ds-panel-gutter');
    expect(p.styles.container.display).toBe('flex');
    expect(p.styles.body.overflow).toBe('auto');
    expect(p.styles.body.minHeight).toBe(0);
  });

  it('panelDrawerProps：size 带 min()+100vw（antd v6 的 Drawer 用 size，width 已废弃）', () => {
    expect(panelDrawerProps(480).size).toBe('min(480px, calc(100vw - 32px))');
    expect(panelDrawerProps(980).size).toBe('min(980px, calc(100vw - 32px))');
  });

  it('panelBounds / panelFrameStyle：自绘 position:fixed 面板同样受约束且可内部滚动', () => {
    const b = panelBounds(420, 520);
    expect(b.maxWidth).toBe('min(420px, calc(100vw - 32px))');
    expect(b.maxHeight).toBe('min(520px, calc(100vh - 32px))');
    expect(b.boxSizing).toBe('border-box');
    const f = panelFrameStyle(420, 520);
    expect(f.overflow).toBe('hidden');
    expect(f.display).toBe('flex');
    expect(PANEL_SCROLL_AREA.overflow).toBe('auto');
    expect(PANEL_SCROLL_AREA.minHeight).toBe(0);
  });

  it('自绘浮层的公共 class 名固定（CSS 兜底按它匹配）', () => {
    expect(PANEL_BOUNDS_CLASS).toBe('ds-panel-bounds');
  });
});
