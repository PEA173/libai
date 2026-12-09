// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  executeJavaScript: vi.fn(),
  sendInputEvent: vi.fn(async () => undefined),
  openTab: vi.fn(),
  status: vi.fn(),
}));

vi.mock('@/stores/useEditorTabsStore', () => ({
  useEditorTabsStore: {
    getState: () => ({
      tabs: [{ key: 'browser:tab-a', kind: 'browser', id: 'tab-a', path: '/browser/tab-a', title: 'A' }],
      openTab: h.openTab,
    }),
  },
}));

vi.mock('../webviewPool', () => ({
  getWebviewPool: () => ({
    entries: new Map([
      ['tab-a', {
        webview: { capturePage: vi.fn() },
        controller: {
          getURL: () => 'https://example.com/',
          getTitle: () => '示例页',
          executeJavaScript: h.executeJavaScript,
          sendInputEvent: h.sendInputEvent,
        },
      }],
    ]),
  }),
}));

import { webviewAgentBridge } from '../webviewAgentBridge';
import { agentCommandDispatcher } from '@/services/agentCommandDispatcher';

beforeEach(() => {
  delete (window as unknown as { __LIZUI_SHELL__?: unknown }).__LIZUI_SHELL__;
  h.executeJavaScript.mockReset();
  h.sendInputEvent.mockClear();
  h.openTab.mockClear();
  window.history.replaceState({}, '', '/browser/tab-a');
});

describe('webviewAgentBridge', () => {
  it('非 Electron 端静默忽略 webview 命令，不抢回失败结果', async () => {
    const wsSend = vi.fn();
    agentCommandDispatcher.initialize({ wsSend, confirmHandler: vi.fn(async () => true) });
    await agentCommandDispatcher.dispatch({ action: 'webview_snapshot', commandId: 'web-1' } as any);
    expect(wsSend).not.toHaveBeenCalled();
  });

  it('snapshot 从真实控制器取元素并返回同源 session', async () => {
    h.executeJavaScript.mockResolvedValue([{ ref: 'e1', tag: 'button', text: '保存' }]);
    const result = await webviewAgentBridge.snapshot({ session_id: 'tab-a' });
    expect(result.success).toBe(true);
    expect(result.data?.session_id).toBe('tab-a');
    expect(result.data?.transport).toBe('electron_webview');
    expect(result.data?.elements).toHaveLength(1);
    expect(String(h.executeJavaScript.mock.calls[0][0])).toContain('data-ai-ref');
  });

  it('click 使用 snapshot 的 data-ai-ref，不执行任意模型脚本', async () => {
    h.executeJavaScript
      .mockResolvedValueOnce({ url: 'https://example.com/', text_length: 10 })
      .mockResolvedValueOnce(true)
      .mockResolvedValueOnce({ url: 'https://example.com/saved', text_length: 20 });

    const result = await webviewAgentBridge.interact({
      session_id: 'tab-a', action: 'click', ref: 'e1',
    });
    expect(result.success).toBe(true);
    const clickExpression = String(h.executeJavaScript.mock.calls[1][0]);
    expect(clickExpression).toContain('data-ai-ref');
    expect(clickExpression).toContain('e1');
    expect(clickExpression).toContain('el.click()');
  });

  it('Enter 走真实 Chromium 输入事件，而非合成 KeyboardEvent', async () => {
    h.executeJavaScript
      .mockResolvedValueOnce({ url: 'https://example.com/', text_length: 10 })
      .mockResolvedValueOnce({ url: 'https://example.com/', text_length: 10 });
    const result = await webviewAgentBridge.interact({
      session_id: 'tab-a', action: 'press', value: 'Enter',
    });
    expect(result.success).toBe(true);
    expect(h.sendInputEvent).toHaveBeenCalledWith({ type: 'keyDown', keyCode: 'Enter' });
    expect(h.sendInputEvent).toHaveBeenCalledWith({ type: 'keyUp', keyCode: 'Enter' });
  });

  it('dispatcher 将 webview_snapshot 结果通过 action_result 回传', async () => {
    (window as unknown as { __LIZUI_SHELL__?: unknown }).__LIZUI_SHELL__ = { kind: 'electron' };
    const wsSend = vi.fn();
    agentCommandDispatcher.initialize({ wsSend, confirmHandler: vi.fn(async () => true) });
    h.executeJavaScript.mockResolvedValue([{ ref: 'e2', tag: 'input' }]);

    await agentCommandDispatcher.dispatch({
      action: 'webview_snapshot', commandId: 'cmd-1', session_id: 'tab-a',
    } as any);

    const lastCall = wsSend.mock.calls.at(-1) as unknown[] | undefined;
    expect(lastCall).toBeDefined();
    const event = JSON.parse(String(lastCall?.[0] ?? '{}'));
    expect(event.event).toBe('action_result');
    expect(event.commandId).toBe('cmd-1');
    expect(event.success).toBe(true);
    expect(event.data.elements[0].ref).toBe('e2');
  });
});
