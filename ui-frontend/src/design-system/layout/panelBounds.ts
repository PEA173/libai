/* ========================================
 * 面板边界（T-388）—— 全站浮层尺寸 / 滚动的唯一真源
 *
 * 用户要求：「所有的面板都不允许比软件的页面窗口大，无论软件窗口大小」。
 *
 * 在此之前，弹窗尺寸是**每个文件各写一套**：多数 Modal 直接 `width={760}` / `width={900}`，
 * 只在 2026-10-20 那轮给 `.ant-modal` 加过一条全局 max-width，Drawer / Popover /
 * 自绘 fixed 面板各留各的口子，于是窗口一缩到 800/640 就有面板顶出可视区。
 *
 * 这里的规则只有三条，且全部是**纯值**（无 DOM 依赖，便于断言）：
 *   1. 宽度上限 = min(设计宽, calc(100vw - 32px))；窄窗口（<640）= min(设计宽, calc(100vw - 16px))
 *      由共享 CSS（panelBounds.css）里的 --ds-panel-gutter 统一改档，组件不用自己判断窗口。
 *   2. 高度上限 = min(设计高, calc(100vh - 顶部偏移 - 32px))，超出部分**在内容区内部滚动**，
 *      header/footer 固定（见 panelBounds.css）。顶部偏移必须一起扣（T-419）：
 *      antd Modal 是 position:relative + top:100px，只扣 32px 会让底部按钮掉到窗口外。
 *   3. 图片 / PDF / 画布类内容受外层约束，按比例缩放（max-width:100% + object-fit:contain）。
 *
 * 用法：
 *   <Modal width={panelWidth(720)} ...>            // 取代 width={720}
 *   <Drawer width={panelWidth(480)} ...>           // 取代 width={480}
 *   <div style={panelBounds(420, 520)}>            // 自绘面板：尺寸约束
 *   <div className={PANEL_BOUNDS_CLASS} ...>       // 自绘 position:fixed 浮层：直接挂类
 *   <Modal {...panelModalProps(720)} ...>          // 需要连 max-height / 内部滚动一起给
 *
 * 禁止再写 `width={760}` 这类超过 PANEL_WIDTH_CAP 的字面量——`tests/panelBounds.test.ts`
 * 与 `src/design-system/__tests__/panelBoundsSource.test.ts` 会把它当回归拦下来。
 * ======================================== */

import type React from 'react';

/** 常规窗口档：面板与窗口边缘合计留 32px（左右各 16px） */
export const PANEL_GUTTER = 32;
/** 窄窗口档（< 640）：合计留 16px（左右各 8px） */
export const PANEL_GUTTER_NARROW = 16;
/** 窄窗口断点；必须与 panelBounds.css 的 @media (max-width: 639.98px) 同步 */
export const PANEL_NARROW_BREAKPOINT = 640;
/** 设计宽超过这个值就不算「天然装得下」，必须走 panelWidth() 走约束 */
export const PANEL_WIDTH_CAP = 640;
/** 自绘 position:fixed 浮层挂这个类，即获得统一边界（见 panelBounds.css） */
export const PANEL_BOUNDS_CLASS = 'ds-panel-bounds';

/* ---------- 弹窗的「顶部偏移」（T-419）----------
 * T-388 只算了 max-height: calc(100vh - 32px)，漏掉了 antd Modal 自带的 position:relative + top。
 * 于是「高度 ≤ 视口」为真、而 top 100px + 高度 = 视口 + 68px，弹窗底部（含按钮）被推出窗口：
 * 「提供商与模型」弹窗就是这么回落的。高度预算必须把顶部偏移一起扣掉。 */
/** >1023：antd v6 默认 .ant-modal { top: 100px } */
export const PANEL_MODAL_TOP = 100;
/** ≤1023：mobile.css 用 top: max(8px, var(--ds-safe-top)) !important 覆盖成 8px */
export const PANEL_MODAL_TOP_NARROW = 8;
/** 窄窗口断点；必须与 mobile.css 的 @media screen and (max-width: 1023px) 同步 */
export const PANEL_MODAL_NARROW_BREAKPOINT = 1023;

/** 该视口宽度档位下弹窗的顶部偏移（CSS 用 media query 算，这里给测试与自绘 JS 用） */
export function panelModalTopFor(viewportWidth: number): number {
  return viewportWidth <= PANEL_MODAL_NARROW_BREAKPOINT ? PANEL_MODAL_TOP_NARROW : PANEL_MODAL_TOP;
}

/** 该视口宽度档位下的单侧留白合计（CSS 用媒体查询算，这里给测试与自绘 JS 用） */
export function panelGutterFor(viewportWidth: number): number {
  return viewportWidth < PANEL_NARROW_BREAKPOINT ? PANEL_GUTTER_NARROW : PANEL_GUTTER;
}

const vwExpr = () => `calc(100vw - ${PANEL_GUTTER}px)`;
const vhExpr = () => `calc(100vh - ${PANEL_GUTTER}px)`;

/**
 * 宽度上限。给 antd 的 `width` prop 用（它接受字符串，直接落成 inline width），
 * 也给自绘面板的 maxWidth 用。
 */
export function panelWidth(designWidth?: number): string {
  return designWidth && designWidth > 0
    ? `min(${designWidth}px, ${vwExpr()})`
    : vwExpr();
}

/** 高度上限（同理，给 maxHeight / max-height 用） */
export function panelHeight(designHeight?: number): string {
  return designHeight && designHeight > 0
    ? `min(${designHeight}px, ${vhExpr()})`
    : vhExpr();
}

/**
 * 弹窗高度预算（antd Modal 专用）：视口高 − 顶部偏移 − 留白。
 * 表达式里引用 panelBounds.css 的同名 var，窄窗口档（top 8 / 留白 16）自动跟着收，
 * 组件不用自己判断窗口宽度；var 自带兜底值，CSS 未加载时仍等于 calc(100vh - 132px)。
 */
export function panelModalHeight(designHeight?: number): string {
  const budget = 'calc(100vh - var(--ds-panel-modal-top, ' + PANEL_MODAL_TOP + 'px) - var(--ds-panel-gutter, ' + PANEL_GUTTER + 'px))';
  return designHeight && designHeight > 0 ? `min(${designHeight}px, ${budget})` : budget;
}

/** 尺寸约束（自绘面板：<div style={panelBounds(420, 520)} />） */
export function panelBounds(designWidth?: number, designHeight?: number): React.CSSProperties {
  return {
    maxWidth: panelWidth(designWidth),
    maxHeight: panelHeight(designHeight),
    boxSizing: 'border-box',
  };
}

/** 自绘 position:fixed 浮层的完整约束（含内部滚动与最大尺寸） */
export function panelFrameStyle(designWidth?: number, designHeight?: number): React.CSSProperties {
  return {
    ...panelBounds(designWidth, designHeight),
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
  };
}

/** 内容区（受约束容器内可滚动的部分）：填充剩余空间并内部滚动 */
export const PANEL_SCROLL_AREA: React.CSSProperties = {
  flex: '1 1 auto',
  minHeight: 0,
  overflow: 'auto',
};

/**
 * antd Modal 的统一尺寸 props：`<Modal {...panelModalProps(720)} />`。
 * 调用方仍可覆盖 `styles.body` 的配色/圆角——这里只给尺寸与滚动。
 */
export function panelModalProps(
  designWidth?: number,
  designHeight?: number,
): {
  centered: true;
  width: string;
  style: React.CSSProperties;
  styles: { container: React.CSSProperties; body: React.CSSProperties };
} {
  /* maxHeight 必须落在 .ant-modal-container（antd v6 的视觉框），不能落在 .ant-modal：
     .ant-modal 是定位盒，限它但容器没有 overflow 时，容器会照旧溢出、footer 被顶到视口外。
     另外高度预算里**要扣顶部偏移**（panelModalHeight）：.ant-modal 是 top:100px 的相对定位，
     只扣留白的话 top+height 会超出视口（真机实测 1440 档 footer bottom=948 > 900）。 */
  return {
    centered: true,
    width: panelWidth(designWidth),
    style: { maxWidth: vwExpr() },
    styles: {
      container: {
        maxHeight: panelModalHeight(designHeight),
        display: 'flex',
        flexDirection: 'column',
      },
      body: { overflow: 'auto', minHeight: 0 },
    },
  };
}

/**
 * antd Drawer 的统一尺寸 props：`<Drawer {...panelDrawerProps(480)} />`。
 * 只给 width（`min(设计宽, calc(100vw - 32px))`）——水平方向由此收口；
 * 抽屉的高度方向本来就是视口高，内容滚动由 panelBounds.css 的 .ant-drawer-section/body 负责。
 */
export function panelDrawerProps(designWidth?: number) {
  /* 用 size 而不是 width：antd v6 里 Drawer 的 width 已废弃（AGENTS.md 同款规定）
   * 默认加上 destroyOnClose: true，彻底杜绝后台常驻大量 DOM 节点导致的渲染掉帧 */
  return {
    size: panelWidth(designWidth) as string | number,
    destroyOnClose: true,
  };
}

/**
 * 纯数学镜像：CSS `min(design, viewport - gutter)` 的实际结果。
 * 用来在**没有布局引擎**的环境（node / jsdom）里断言「五档都装得下」，
 * 真机像素则由 e2e/t388-panel-bounds.spec.ts 用 getBoundingClientRect 复核。
 */
export function panelFits(design: number, viewport: number): number {
  const limit = Math.max(0, viewport - panelGutterFor(viewport));
  return Math.min(design, limit);
}

/**
 * 同一条算式的竖直版（含顶部偏移）：弹窗在给定视口里真正能有多高。
 * 真机断言「top + height ≤ innerHeight」用的就是这三个数之和。
 */
export function panelModalFitsHeight(designHeight: number, viewportWidth: number, viewportHeight: number): number {
  const limit = Math.max(0, viewportHeight - panelModalTopFor(viewportWidth) - panelGutterFor(viewportWidth));
  return Math.min(designHeight, limit);
}
