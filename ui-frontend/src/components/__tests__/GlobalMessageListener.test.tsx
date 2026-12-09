// @vitest-environment jsdom
import { render, act } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { BrowserRouter } from 'react-router-dom';
import { App as AntdApp } from 'antd';
import GlobalMessageListener from '../GlobalMessageListener';
import { BROWSER_NAVIGATE_EVENT, type BrowserNavigateDetail } from '../browser/browserEvents';

// Mock useNavigate
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

describe('GlobalMessageListener A2UI 随动与自然语言驱动路由', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('当收到有效的 A2UI navigate 事件时，调用 navigate 跳转到目标路径', () => {
    render(
      <BrowserRouter>
        <AntdApp>
          <GlobalMessageListener />
        </AntdApp>
      </BrowserRouter>
    );

    act(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: { type: 'navigate', path: '/chapters' },
        })
      );
    });

    expect(mockNavigate).toHaveBeenCalledTimes(1);
    expect(mockNavigate).toHaveBeenCalledWith('/chapters');
  });

  it('当收到非法或缺少斜杠的路径时，执行防御拦截，不调用 navigate 且不崩溃', () => {
    render(
      <BrowserRouter>
        <AntdApp>
          <GlobalMessageListener />
        </AntdApp>
      </BrowserRouter>
    );

    act(() => {
      // 畸形数据 1：path 不是以 / 开头
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: { type: 'navigate', path: 'invalid_path_no_slash' },
        })
      );
      // 畸形数据 2：detail 为 null
      window.dispatchEvent(new CustomEvent('agent-a2ui', { detail: null }));
      // 畸形数据 3：path 为空字符串
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: { type: 'navigate', path: '' },
        })
      );
    });

    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('AI 浏览器导航携带真实 URL 时，向同 ID 标签发送可见导航事件', () => {
    render(
      <BrowserRouter>
        <AntdApp>
          <GlobalMessageListener />
        </AntdApp>
      </BrowserRouter>
    );
    const onNavigate = vi.fn();
    window.addEventListener(BROWSER_NAVIGATE_EVENT, onNavigate);
    try {
      act(() => {
        window.dispatchEvent(new CustomEvent('agent-a2ui', {
          detail: {
            a2ui_type: 'navigate_view',
            view_path: '/browser/ai_tab_1?url=https%3A%2F%2Fexample.com%2F',
            target_url: 'https://example.com/',
          },
        }));
      });
      expect(mockNavigate).toHaveBeenCalledWith('/browser/ai_tab_1?url=https%3A%2F%2Fexample.com%2F');
      expect(onNavigate).toHaveBeenCalledTimes(1);
      expect((onNavigate.mock.calls[0][0] as CustomEvent<BrowserNavigateDetail>).detail).toEqual({
        sessionId: 'ai_tab_1',
        url: 'https://example.com/',
      });
    } finally {
      window.removeEventListener(BROWSER_NAVIGATE_EVENT, onNavigate);
    }
  });

  it('组件卸载后，事件监听器被妥善清理，不再响应后续导航事件', () => {
    const { unmount } = render(
      <BrowserRouter>
        <AntdApp>
          <GlobalMessageListener />
        </AntdApp>
      </BrowserRouter>
    );

    unmount();

    act(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: { type: 'navigate', path: '/characters' },
        })
      );
    });

    expect(mockNavigate).not.toHaveBeenCalled();
  });
});
