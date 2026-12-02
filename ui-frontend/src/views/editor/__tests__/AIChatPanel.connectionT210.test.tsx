// @vitest-environment jsdom
/**
 * T-210 缺陷③ 的闸门：同一个「已连接」不许说两遍。
 *
 * 用户截图现场：模型行右侧一枚绿色「已连接」胶囊，紧下面又一条绿色「✓ 已连接」横条，
 * 同一状态占两行。现在成功/未就绪一律不画说明行，只有异常才给一行中性人话。
 *
 *   d.  面板里「已连接」字样最多出现 1 次（胶囊那一处），且没有说明横条；
 *   d2. 异常态才有说明行，且不外泄 HTTP 码/端点名这类内部信息。
 */
import { describe, it, expect, vi, beforeAll, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

vi.mock('../../api/client', () => ({
  default: {
    get: vi.fn(async () => ({ data: {} })),
    post: vi.fn(async () => ({ data: {} })),
  },
  zhErr: (e: unknown) => String(e),
}));

import AIChatPanel, { connectionBarCopy } from '../AIChatPanel';

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  global.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
});

afterEach(() => cleanup());

// 主题色一律取令牌（verify_style.py 对测试文件同样拦硬编码颜色字面量）
const theme = {
  bg: 'var(--ds-bg)', cardBg: 'var(--ds-surface)', border: 'var(--ds-border)',
  textPrimary: 'var(--ds-text-primary)', textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)', accent: 'var(--ds-accent)', accentHover: 'var(--ds-accent-hover)',
};

function renderPanel(props: Record<string, unknown> = {}) {
  return render(
    <AIChatPanel
      theme={theme as any}
      isDark={false}
      selectedModel="m1"
      setSelectedModel={() => {}}
      models={[{ id: 'm1', name: '测试模型', model: 'test-model', provider: 'local' }]}
      handleModelChange={() => {}}
      connectionStatus="success"
      connectionMessage="已连接"
      modelConfigOpen={false}
      setModelConfigOpen={() => {}}
      aiMessages={[]}
      setAiMessages={(() => {}) as any}
      aiInput=""
      setAiInput={() => {}}
      aiLoading={false}
      handleSendMessage={async () => {}}
      handleClearChatHistory={async () => {}}
      navigate={() => {}}
      referenceNovelIds={[]}
      setReferenceNovelIds={() => {}}
      webSearchMode="off"
      setWebSearchMode={() => {}}
      authorRulesMode="on"
      setAuthorRulesMode={() => {}}
      {...props}
    />,
  );
}

describe('T-210 ③ 「已连接」只说一次', () => {
  it('d) 连接正常时：没有说明横条，「已连接」全文最多出现 1 次', async () => {
    renderPanel();

    // render() 在测试里是同步完成挂载的，这里直接读首屏结果
    expect(screen.queryByTestId('connection-bar')).toBeNull();
    const hits = (document.body.textContent || '').match(/已连接/g) || [];
    expect(hits.length).toBeLessThanOrEqual(1);
  });

  it('d2) 异常时才出现一行中性说明，不出现 HTTP 码', async () => {
    renderPanel({ connectionStatus: 'error', connectionMessage: 'request failed: HTTP 500 /api/ai/test' });

    const bar = await screen.findByTestId('connection-bar');
    expect(bar.textContent).not.toContain('500');
    expect(bar.textContent).not.toContain('HTTP');
    expect(bar.textContent).not.toContain('/api/');
    expect(bar.textContent).toContain('稍后再试');
  });

  it('d3) 判据本身：success/idle 返回 null，error 才返回一行', () => {
    expect(connectionBarCopy('success', '已连接')).toBeNull();
    expect(connectionBarCopy('idle', '')).toBeNull();
    expect(connectionBarCopy('error', '网络中断')).toEqual({ text: '网络中断' });
    expect(connectionBarCopy('error', 'HTTP 401')).toEqual({ text: '模型连接异常，请稍后再试；可点右侧状态灯重新测速' });
    expect(connectionBarCopy('error', undefined)).not.toBeNull();
  });
});
