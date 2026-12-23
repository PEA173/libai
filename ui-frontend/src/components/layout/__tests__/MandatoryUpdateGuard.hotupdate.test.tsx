// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App as AntdApp } from 'antd';
import MandatoryUpdateGuard from '../MandatoryUpdateGuard';

type UpdaterHandler = (payload: Record<string, unknown>) => void;

describe('MandatoryUpdateGuard P0/P1/P2 hot-update fixes', () => {
  let statusHandler: UpdaterHandler | null = null;
  let updaterCheckMock: ReturnType<typeof vi.fn>;
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    window.sessionStorage.clear();
    statusHandler = null;
    updaterCheckMock = vi.fn().mockResolvedValue({ ok: true, version: '1.0.76' });
    fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/settings/update/hot-status')) {
        return {
          ok: true,
          json: async () => ({
            success: true,
            data: {
              stage: 'idle',
              current_version: '1.0.76',
              effective_version: '1.0.76',
              needs_restart: false,
            },
          }),
        } as unknown as Response;
      }
      if (url.includes('/api/settings/update/hot-check')) {
        return {
          ok: true,
          json: async () => ({
            success: true,
            data: {
              stage: 'up-to-date',
              current_version: '1.0.76',
              effective_version: '1.0.76',
              needs_restart: false,
              message: '已是最新',
            },
          }),
        } as unknown as Response;
      }
      return { ok: false, json: async () => ({}) } as unknown as Response;
    });
    vi.stubGlobal('fetch', fetchMock);
    (window as unknown as Record<string, unknown>).__LIZUI_SHELL__ = {
      kind: 'electron',
      getAppInfo: vi.fn().mockResolvedValue({ name: '梨白', version: '1.0.76', isPackaged: true }),
      updaterCheck: updaterCheckMock,
      updaterDownload: vi.fn().mockResolvedValue({ ok: true }),
      updaterInstall: vi.fn().mockResolvedValue({ ok: true }),
      appRestart: vi.fn().mockResolvedValue({ ok: true }),
      onUpdaterStatus: (handler: UpdaterHandler) => {
        statusHandler = handler;
        return () => {
          statusHandler = null;
        };
      },
    };
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete (window as unknown as Record<string, unknown>).__LIZUI_SHELL__;
  });

  it('P1-2: 整包检查失败时降级继续查热补丁，不被整包通道连带堵死', async () => {
    updaterCheckMock.mockResolvedValue({ ok: false, error: '整包节点超时' });
    render(
      <AntdApp>
        <MandatoryUpdateGuard />
      </AntdApp>,
    );
    await waitFor(() => {
      const hotCheckCalls = fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/settings/update/hot-check'));
      expect(hotCheckCalls.length).toBeGreaterThanOrEqual(1);
    });
  });

  it('P0-3: 待重启胶囊 Popover 内保留「重新检查更新」手动入口', async () => {
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/settings/update/hot-status')) {
        return {
          ok: true,
          json: async () => ({
            success: true,
            data: {
              stage: 'applied',
              version: '1.0.76.1',
              applied_patch_version: '1.0.76.1',
              current_version: '1.0.76',
              effective_version: '1.0.76.1',
              needs_restart: true,
              release_notes: '测试补丁',
            },
          }),
        } as unknown as Response;
      }
      return {
        ok: true,
        json: async () => ({
          success: true,
          data: { stage: 'up-to-date', current_version: '1.0.76', effective_version: '1.0.76.1' },
        }),
      } as unknown as Response;
    });

    render(
      <AntdApp>
        <MandatoryUpdateGuard />
      </AntdApp>,
    );

    const capsule = await screen.findByText('补丁已应用 · 立即重启');
    fireEvent.click(capsule);

    const recheckBtn = await screen.findByText('重新检查更新');
    expect(recheckBtn).toBeTruthy();
    const beforeCalls = updaterCheckMock.mock.calls.length;
    fireEvent.click(recheckBtn);
    await waitFor(() => {
      expect(updaterCheckMock.mock.calls.length).toBeGreaterThan(beforeCalls);
    });
  });

  it('P1-1: 自动查补丁失败不弹窗但写入 sessionStorage 最近失败记录，供设置页与悬停明示', async () => {
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/settings/update/hot-status')) {
        return {
          ok: true,
          json: async () => ({
            success: true,
            data: { stage: 'idle', current_version: '1.0.76', effective_version: '1.0.76', needs_restart: false },
          }),
        } as unknown as Response;
      }
      return {
        ok: true,
        json: async () => ({
          success: false,
          data: {
            stage: 'error',
            message: '查补丁超时：网络慢，已自动尝试备用节点仍未连上，稍后会自动再试',
            retryable: true,
          },
        }),
      } as unknown as Response;
    });

    render(
      <AntdApp>
        <MandatoryUpdateGuard />
      </AntdApp>,
    );

    await waitFor(() => expect(statusHandler).not.toBeNull());
    statusHandler?.({ stage: 'up-to-date', version: '1.0.76' });

    await waitFor(() => {
      const raw = window.sessionStorage.getItem('lizui:update-last-check');
      expect(raw).toBeTruthy();
      const parsed = JSON.parse(raw || '{}');
      expect(parsed.ok).toBe(false);
      expect(parsed.phase).toBe('patch');
      expect(parsed.failCount).toBeGreaterThanOrEqual(1);
    });
  });
});
