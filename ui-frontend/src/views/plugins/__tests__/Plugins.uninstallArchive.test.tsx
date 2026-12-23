// @vitest-environment jsdom
/**
 * P1-5 回归：卸载微插件时明示本地存档去留。
 * 默认保留（重装可恢复）；勾「同时清除插件存档」才清
 * localStorage 的 libai_plugin_data:<slug>:*，且不连带相近 slug / 预览存档；
 * 卸载失败时存档不动。非微插件没有这类存档，不出现勾选。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const uninstallMock = vi.fn();
const nativeStatusMock = vi.fn();

vi.mock('../../../api/plugins', async () => {
  const actual = await vi.importActual<any>('../../../api/plugins');
  return {
    ...actual,
    pluginsApi: {
      list: (...a: any[]) => listMock(...a),
      install: vi.fn(), scaffold: vi.fn(), enable: vi.fn(), disable: vi.fn(),
      uninstall: (...a: any[]) => uninstallMock(...a), translate: vi.fn(),
      nativeStatus: (...a: any[]) => nativeStatusMock(...a),
      nativeInstall: vi.fn(), nativeSetEnabled: vi.fn(),
    },
  };
});

import Plugins from '../Plugins';

class ResizeObserverStub {
  observe() { /* noop */ }
  unobserve() { /* noop */ }
  disconnect() { /* noop */ }
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver =
  (globalThis as unknown as { ResizeObserver?: unknown }).ResizeObserver || ResizeObserverStub;

const MICRO_PAYLOAD = {
  code: 0,
  message: 'success',
  data: {
    installed: [{
      id: 'pomodoro', name: 'pomodoro', displayName: '番茄钟', version: '1.0.0',
      description: '专注计时', kind: 'package', sourceType: 'local',
      sourceRef: '', installPath: 'data/plugins/pomodoro',
      enabled: true, experimental: false, status: 'active', lastError: '',
      capabilities: ['micro_app:pomodoro'], createdAt: 0, updatedAt: 0,
      manifest: { microWorkbenchSlug: 'pomodoro', slots: ['nav_page'] },
    }],
    builtins: [],
    stats: { total: 1, enabled: 1, error: 0, byKind: { package: 1 } },
  },
};

const PLAIN_PAYLOAD = {
  code: 0,
  message: 'success',
  data: {
    installed: [{
      id: 'demo-mcp', name: 'demo-mcp', displayName: '演示 MCP 插件', version: '1.2.0',
      description: '提供一个演示用的 MCP 服务器。', kind: 'mcp', sourceType: 'npm',
      sourceRef: 'dsh-plugin-demo-mcp', installPath: 'data/plugins/demo-mcp',
      enabled: true, experimental: false, status: 'active', lastError: '',
      capabilities: ['mcp:plugin:demo-mcp'], createdAt: 0, updatedAt: 0,
      manifest: {},
    }],
    builtins: [],
    stats: { total: 1, enabled: 1, error: 0, byKind: { mcp: 1 } },
  },
};

function seedArchive() {
  localStorage.setItem('libai_plugin_data:pomodoro:pomodoro_state', '{"rounds":3}');
  localStorage.setItem('libai_plugin_data:pomodoro:settings', '{"focus":25}');
  // 相近 slug、预览存档、无关键：清除时都不能连带
  localStorage.setItem('libai_plugin_data:pomodoro-2:state', '"keep"');
  localStorage.setItem('libai_plugin_preview:pomodoro:pomodoro_state', '"preview"');
  localStorage.setItem('unrelated', 'keep');
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AntApp>
        <Plugins />
      </AntApp>
    </MemoryRouter>,
  );
}

async function openUninstallConfirm() {
  fireEvent.click(await screen.findByRole('button', { name: '卸载插件' }));
  // antd 给两字中文按钮自动插空格（「卸 载」），按弹层内的主按钮定位确认键
  const pop = await waitFor(() => {
    const el = document.querySelector('.ant-popconfirm') as HTMLElement | null;
    expect(el).not.toBeNull();
    return el as HTMLElement;
  });
  return pop.querySelector('.ant-popconfirm-buttons .ant-btn-primary') as HTMLElement;
}

beforeEach(() => {
  localStorage.clear();
  listMock.mockReset().mockResolvedValue(MICRO_PAYLOAD);
  uninstallMock.mockReset().mockResolvedValue({ code: 0, message: 'success', data: { success: true } });
  nativeStatusMock.mockReset().mockResolvedValue({ code: 0, message: 'success', data: { enabled: false } });
});

describe('卸载微插件的存档处置（P1-5）', () => {
  it('弹窗明示默认保留、重装可恢复，勾选默认不勾；不勾直接卸载存档保留', async () => {
    seedArchive();
    renderPage();
    const ok = await openUninstallConfirm();

    expect(await screen.findByText(/插件本地存档默认保留在本机，重新安装后可恢复/)).toBeInTheDocument();
    const checkbox = screen.getByRole('checkbox', { name: /同时清除插件存档/ });
    expect(checkbox).not.toBeChecked();

    fireEvent.click(ok);
    await waitFor(() => expect(uninstallMock).toHaveBeenCalledWith('pomodoro'));
    await waitFor(() => expect(screen.getByText(/本地存档已保留，重新安装后可恢复/)).toBeInTheDocument());
    expect(localStorage.getItem('libai_plugin_data:pomodoro:pomodoro_state')).toBe('{"rounds":3}');
    expect(localStorage.getItem('libai_plugin_data:pomodoro:settings')).toBe('{"focus":25}');
  });

  it('勾选同时清除：只清该插件已安装存档键，不连带相近 slug 与预览存档', async () => {
    seedArchive();
    renderPage();
    const ok = await openUninstallConfirm();

    fireEvent.click(screen.getByRole('checkbox', { name: /同时清除插件存档/ }));
    fireEvent.click(ok);

    await waitFor(() => expect(uninstallMock).toHaveBeenCalledWith('pomodoro'));
    await waitFor(() => expect(screen.getByText(/本地存档已清除/)).toBeInTheDocument());
    expect(localStorage.getItem('libai_plugin_data:pomodoro:pomodoro_state')).toBeNull();
    expect(localStorage.getItem('libai_plugin_data:pomodoro:settings')).toBeNull();
    expect(localStorage.getItem('libai_plugin_data:pomodoro-2:state')).toBe('"keep"');
    expect(localStorage.getItem('libai_plugin_preview:pomodoro:pomodoro_state')).toBe('"preview"');
    expect(localStorage.getItem('unrelated')).toBe('keep');
  });

  it('卸载失败时即使勾选了也不清存档', async () => {
    seedArchive();
    uninstallMock.mockResolvedValue({ code: 1, message: '卸载失败', data: null });
    renderPage();
    const ok = await openUninstallConfirm();

    fireEvent.click(screen.getByRole('checkbox', { name: /同时清除插件存档/ }));
    fireEvent.click(ok);

    await waitFor(() => expect(uninstallMock).toHaveBeenCalledWith('pomodoro'));
    expect(localStorage.getItem('libai_plugin_data:pomodoro:pomodoro_state')).toBe('{"rounds":3}');
  });

  it('非微插件卸载弹窗不出现存档勾选（它没有这类存档）', async () => {
    listMock.mockResolvedValue(PLAIN_PAYLOAD);
    renderPage();
    await openUninstallConfirm();

    expect(await screen.findByText(/确定卸载「演示 MCP 插件」/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /同时清除插件存档/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/本地存档默认保留/)).not.toBeInTheDocument();
  });
});
