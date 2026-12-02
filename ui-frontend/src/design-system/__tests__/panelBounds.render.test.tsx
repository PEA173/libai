// @vitest-environment jsdom
/**
 * T-388 · 真实 antd 组件落地后，共享约束是否真的写进了 DOM
 *
 * 为什么这里断言 style 而不是 rect：
 *   jsdom **没有布局引擎**——不解析 calc()/min()，getBoundingClientRect() 恒为 0，
 *   量不出「弹窗是否比窗口大」。像素证据只能来自真机（e2e/t388-panel-bounds.spec.ts）。
 * 另有一条实测得到的 jsdom 细节：cssstyle 只接受它能解析的值——
 *   el.style.maxWidth = 'calc(100vw - 32px)'            → 保留（本文件靠它断言）
 *   el.style.width    = 'min(720px, calc(...))'          → 被丢弃（React 走属性赋值路径）
 * 所以 width 上的 min() 表达式在 jsdom 里读不到，断言改读 maxWidth / maxHeight /
 * 内容区 overflow，并与纯函数用例（tests/panelBounds.test.ts）合起来证明约束成立。
 */
import { describe, expect, it } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { Drawer, Modal } from 'antd';

import { panelDrawerProps, panelModalHeight, panelModalProps, panelWidth } from '@/design-system/layout/panelBounds';

const DESIGN_WIDTHS = [980, 900, 860, 800, 780, 760, 720, 680, 560, 480];

describe('antd Modal —— 五档视口用的都是同一套 maxWidth/maxHeight 表达式', () => {
  for (const design of DESIGN_WIDTHS) {
    it(`设计宽 ${design}：width 走面板约束 + 内容区内部滚动`, async () => {
      const { unmount } = render(
        <Modal
          open
          title="T-388"
          {...panelModalProps(design)}
          footer={<button type="button">确定</button>}
        >
          <div style={{ height: 3200 }}>塞满内容</div>
        </Modal>,
      );
      await waitFor(() => expect(document.querySelector('.ant-modal')).toBeTruthy());
      const modal = document.querySelector('.ant-modal') as HTMLElement;

      // 宽度上限：max-width: calc(100vw - 32px)（窄窗口由 CSS 的媒体查询收到 16px）
      expect(modal.style.maxWidth).toBe('calc(100vw - 32px)');
      expect(modal.style.maxWidth).toContain('calc(100vw');
      // 高度上限：落在 .ant-modal-container（antd v6 的视觉框）上，
      // = 视口高 − 顶部偏移 − 留白（T-419：不扣顶部偏移，top+height 就会超出视口）
      const container = document.querySelector('.ant-modal-container') as HTMLElement;
      expect(container).toBeTruthy();
      // 本用例只给宽度（设计高 undefined）⇒ 高度预算就是「视口高 − 顶部偏移 − 留白」
      expect(container.style.maxHeight).toBe(panelModalHeight());
      expect(container.style.maxHeight).toContain('calc(100vh');
      expect(container.style.maxHeight).toContain('var(--ds-panel-modal-top');
      // 传给 antd 的 width 是 min(设计宽, 100vw-32px)——jsdom 读不回它，但 props 上确实有
      expect(panelWidth(design)).toBe(`min(${design}px, calc(100vw - 32px))`);

      // 内容区内部滚动（footer 不参与滚动）
      const body = document.querySelector('.ant-modal-body') as HTMLElement;
      expect(body).toBeTruthy();
      expect(body.style.overflow).toBe('auto');
      expect(body.style.minHeight).toBe('0px');

      unmount();
    });
  }
});

describe('antd Drawer —— 宽度受 100vw 约束', () => {
  for (const design of DESIGN_WIDTHS) {
    it(`设计宽 ${design}：抽屉宽度表达式 = min(设计宽, calc(100vw - 32px))`, async () => {
      const { unmount } = render(
        <Drawer open title="T-388" {...panelDrawerProps(design)}>
          <div>内容</div>
        </Drawer>,
      );
      await waitFor(() => expect(document.querySelector('.ant-drawer-content-wrapper')).toBeTruthy());
      const wrapper = document.querySelector('.ant-drawer-content-wrapper') as HTMLElement;
      expect(wrapper).toBeTruthy();
      // antd 把抽屉宽度落成 style.width；min() 在 jsdom 里读不回（见文件头说明），
      // 能读到时必须带约束表达式，读不到时由下面的 props 断言 + 真机用例兜住
      const widthAttr = wrapper.getAttribute('style') || '';
      if (widthAttr.includes('width')) expect(widthAttr).toContain('calc(100vw');
      expect(panelDrawerProps(design).size).toBe(`min(${design}px, calc(100vw - 32px))`);
      unmount();
    });
  }
});
