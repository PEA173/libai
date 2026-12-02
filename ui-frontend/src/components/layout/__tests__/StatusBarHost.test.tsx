// @vitest-environment jsdom
/**
 * StatusBarHost — 编辑器状态项桥进壳状态栏
 *
 * 钉住两件事：
 * 1. 有宿主时内容真的落在壳的宿主洞里（不是又渲染一份）；
 * 2. 没宿主时退回原地渲染——字数信息静默消失比位置不对严重得多。
 */
/// <reference types="vitest/globals" />
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import {
  StatusBarHostOutlet,
  StatusBarHostProvider,
  StatusBarSlot,
} from '../StatusBarHost';

afterEach(cleanup);

/** 壳一侧：provider 同时罩住 Footer（宿主）与页面（slot） */
function Shell() {
  return (
    <StatusBarHostProvider>
      <footer>
        <StatusBarHostOutlet />
      </footer>
      <div data-testid="page">
        <StatusBarSlot>
          <span>本章字数：1,234</span>
        </StatusBarSlot>
      </div>
    </StatusBarHostProvider>
  );
}

describe('编辑器状态项的宿主桥', () => {
  it('有宿主时内容落在壳的宿主洞里，而不是留在页面里', () => {
    render(<Shell />);
    const metrics = screen.getByText('本章字数：1,234');
    expect(metrics.closest('footer')).not.toBeNull();
    expect(metrics.closest('[data-status-id="status.editor.metrics"]')).not.toBeNull();
    // 只有一份：portal 不是复制
    expect(screen.getAllByText('本章字数：1,234')).toHaveLength(1);
  });

  it('没有壳时退回原地渲染，字数不消失', () => {
    render(
      <div data-testid="page">
        <StatusBarSlot>
          <span>本章字数：1,234</span>
        </StatusBarSlot>
      </div>,
    );
    const metrics = screen.getByText('本章字数：1,234');
    expect(metrics.closest('footer')).toBeNull();
    expect(metrics.closest('.ds-status-editor-fallback')).not.toBeNull();
  });

  it('宿主洞本身不带文案：没打开章节时状态栏右组不该多出空条目', () => {
    render(
      <StatusBarHostProvider>
        <footer>
          <StatusBarHostOutlet />
        </footer>
      </StatusBarHostProvider>,
    );
    const host = document.querySelector('[data-status-id="status.editor.metrics"]');
    expect(host).not.toBeNull();
    expect(host?.textContent).toBe('');
  });
});
