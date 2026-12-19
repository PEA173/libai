// @vitest-environment jsdom
/**
 * 内置 GitHub 连接器插件卡三态：未装 / 已装未连接 / 已连接。
 * 安装 = 启用 + 打开查看弹窗引导连接；令牌输入为密码框、不回显。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const nativeStatusMock = vi.fn();
const ghStatusMock = vi.fn();
const ghInstallMock = vi.fn();
const ghConnectPatMock = vi.fn();

vi.mock('../../../api/plugins', async () => {
  const actual = await vi.importActual<any>('../../../api/plugins');
  return {
    ...actual,
    pluginsApi: {
      list: (...a: any[]) => listMock(...a),
      install: vi.fn(), scaffold: vi.fn(), enable: vi.fn(), disable: vi.fn(),
      uninstall: vi.fn(), translate: vi.fn(),
      nativeStatus: (...a: any[]) => nativeStatusMock(...a),
      nativeInstall: vi.fn(),
    },
    githubPluginApi: {
      status: (...a: any[]) => ghStatusMock(...a),
      install: (...a: any[]) => ghInstallMock(...a),
      uninstall: vi.fn(), disconnect: vi.fn(),
      connectPat: (...a: any[]) => ghConnectPatMock(...a),
      connectGh: vi.fn(), oauthConfig: vi.fn(), deviceStart: vi.fn(), devicePoll: vi.fn(),
      novels: () => Promise.resolve({ code: 0, data: [{ id: 'n1', title: '雾桥' }] }),
      bind: vi.fn(), unbind: vi.fn(), sync: vi.fn(),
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

const base = {
  account: {}, authMethod: '', scopes: [], connectedAt: 0, oauthConfigured: false,
  gh: { available: false, loggedIn: false, account: '' },
  rateLimit: {}, recentCalls: [], bindings: [],
};
const NOT_INSTALLED = { code: 0, data: { ...base, installed: false, connected: false } };
const INSTALLED = { code: 0, data: { ...base, installed: true, connected: false } };
const CONNECTED = {
  code: 0,
  data: {
    ...base, installed: true, connected: true, authMethod: 'pat',
    account: { login: 'octo-author', name: 'Octo', htmlUrl: 'https://github.com/octo-author' },
    scopes: ['Fine-grained 令牌（权限范围在 GitHub 令牌设置中查看）'],
    bindings: [{
      novelId: 'n1', novelTitle: '雾桥', repo: 'octo/wuqiao', branch: '', pathPrefix: '',
      boundAt: 0, lastSyncAt: 0, lastSyncDetail: '',
    }],
    recentCalls: [{ ts: 1766000000, tool: 'github_list_pulls', repo: 'octo/wuqiao', ok: true, detail: '' }],
  },
};

function renderPage() {
  return render(
    <MemoryRouter>
      <AntApp>
        <Plugins />
      </AntApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  listMock.mockResolvedValue({
    code: 0,
    data: { installed: [], builtins: [], stats: { total: 0, enabled: 0, error: 0, byKind: {} } },
  });
  nativeStatusMock.mockResolvedValue({ code: 0, data: { enabled: false } });
});

describe('内置 GitHub 插件卡', () => {
  it('未装：显示 GitHub 卡与「＋安装」，点安装后打开连接引导', async () => {
    ghStatusMock.mockResolvedValue(NOT_INSTALLED);
    ghInstallMock.mockResolvedValue(INSTALLED);
    renderPage();
    expect(await screen.findByTestId('github-plugin-name')).toHaveTextContent('GitHub');
    expect(screen.getByText(/借助 GitHub 连接器与 CLI 的混合工作流/)).toBeTruthy();
    fireEvent.click(screen.getByTestId('github-install'));
    await waitFor(() => expect(ghInstallMock).toHaveBeenCalled());
    // 安装后打开查看弹窗引导连接：设备码未配置如实说明 + 令牌密码框
    expect(await screen.findByText(/设备码登录尚未配置/)).toBeTruthy();
    const pat = screen.getByTestId('github-pat-input');
    expect(pat.getAttribute('type')).toBe('password');
  });

  it('已装未连接：显示未连接标记与「查看 / 连接账号」', async () => {
    ghStatusMock.mockResolvedValue(INSTALLED);
    renderPage();
    expect(await screen.findByText('未连接账号')).toBeTruthy();
    expect(screen.getByTestId('github-view')).toBeTruthy();
    expect(screen.getByTestId('github-connect')).toBeTruthy();
  });

  it('已连接：显示账号，查看页有权限范围/绑定/最近调用/卸载', async () => {
    ghStatusMock.mockResolvedValue(CONNECTED);
    renderPage();
    expect(await screen.findByText('已连接 @octo-author')).toBeTruthy();
    fireEvent.click(screen.getByTestId('github-view'));
    expect(await screen.findByText(/权限范围/)).toBeTruthy();
    expect(screen.getByText(/雾桥/)).toBeTruthy();
    expect(screen.getByText(/github_list_pulls/)).toBeTruthy();
    expect(screen.getByText('卸载插件')).toBeTruthy();
    expect(screen.getByText('同步稿件')).toBeTruthy();
  });

  it('粘贴令牌连接：令牌只发给后端，成功后切已连接视图不回显', async () => {
    ghStatusMock.mockResolvedValue(INSTALLED);
    ghConnectPatMock.mockResolvedValue(CONNECTED);
    renderPage();
    fireEvent.click(await screen.findByTestId('github-connect'));
    const pat = await screen.findByTestId('github-pat-input');
    fireEvent.change(pat, { target: { value: 'github_pat_fake' } });
    fireEvent.click(screen.getByRole('button', { name: '连 接' }));
    await waitFor(() => expect(ghConnectPatMock).toHaveBeenCalledWith('github_pat_fake'));
    // 连接成功后弹窗切到已连接视图，令牌输入框卸载（不回显）
    await waitFor(() => expect(screen.queryByTestId('github-pat-input')).toBeNull());
    expect(await screen.findByText(/已连接 @octo-author/)).toBeTruthy();
  });
});
