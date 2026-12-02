// @vitest-environment jsdom
/**
 * T-181 插件页：列出 / 启停 / 安装 三项可用；内置能力按「梨白内置能力 · xxx」显示，
 * 包名收进 tooltip，DOM 里零 @deepseek-ai。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const installMock = vi.fn();
const enableMock = vi.fn();
const disableMock = vi.fn();
const uninstallMock = vi.fn();
const nativeStatusMock = vi.fn();
const hooksMock = vi.fn();

vi.mock('../../../api/plugins', async () => {
  const actual = await vi.importActual<any>('../../../api/plugins');
  return {
    ...actual,
    pluginsApi: {
      list: (...a: any[]) => listMock(...a),
      install: (...a: any[]) => installMock(...a),
      enable: (...a: any[]) => enableMock(...a),
      disable: (...a: any[]) => disableMock(...a),
      uninstall: (...a: any[]) => uninstallMock(...a),
      nativeStatus: (...a: any[]) => nativeStatusMock(...a),
      nativeInstall: vi.fn().mockResolvedValue({ code: 0, data: { ok: true } }),
      translate: vi.fn(),
      scaffold: vi.fn(),
      detect: vi.fn(),
    },
  };
});

vi.mock('../../../api/agent', () => ({
  getRegisteredHooks: (...a: any[]) => hooksMock(...a),
}));

import Plugins from '../Plugins';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() { /* noop */ }
    unobserve() { /* noop */ }
    disconnect() { /* noop */ }
  };
}

const REC = {
  id: 'whale-girl',
  name: 'whale-girl',
  displayName: '鲸鱼挂件',
  version: '0.2.0',
  description: '桌面上的一只小鲸鱼。',
  kind: 'mcp' as const,
  sourceType: 'github' as const,
  sourceRef: 'vlln/whale-girl',
  installPath: 'data/plugins/whale-girl',
  manifest: { id: 'whale-girl', name: 'whale-girl', kind: 'mcp' as const },
  enabled: true,
  experimental: false,
  status: 'active',
  lastError: '',
  capabilities: ['mcp:whale'],
  createdAt: 0,
  updatedAt: 0,
};

const PAYLOAD = {
  code: 0,
  message: 'success',
  data: {
    installed: [REC],
    builtins: [
      { id: 'builtin.web_search', name: '网页搜索', icon: 'globe', description: '设置联网搜索提供方、结果条数与触发策略。', route: '/settings?tab=general', experimental: false, configurable: true },
    ],
    stats: { total: 1, enabled: 1, error: 0, byKind: { mcp: 1 } },
    spawnPolicy: { policy: 'full', allowed: true },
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
  listMock.mockReset().mockResolvedValue(PAYLOAD);
  installMock.mockReset().mockResolvedValue({
    code: 0,
    message: 'success',
    data: { success: true, plugin: REC, steps: [{ step: 'npm-install', label: '安装', ok: true }] },
  });
  enableMock.mockReset().mockResolvedValue({ code: 0, message: 'success', data: { success: true, plugin: { ...REC, enabled: true } } });
  disableMock.mockReset().mockResolvedValue({ code: 0, message: 'success', data: { success: true, plugin: { ...REC, enabled: false } } });
  uninstallMock.mockReset();
  hooksMock.mockReset().mockResolvedValue({ hooks: [], total: 0 });
  nativeStatusMock.mockReset().mockResolvedValue({
    code: 0,
    message: 'success',
    data: {
      enabled: false,
      switch: 'PLUGIN_NATIVE',
      profile: 'lzh-app',
      dsh_home: 'G:/probe',
      script: 'install.py',
      script_exists: true,
      exists: true,
      // 真包名只允许出现在接口与 tooltip 里，不许直接上屏
      dependencies: ['@deepseek-ai/dsh-base'],
      bundles: ['@deepseek-ai/dsh-base'],
    },
  });
});

describe('h. 插件页三项可用 + 零厂商包名', () => {
  it('列出已装插件：名称 / 版本 / 来源 / 状态都在', async () => {
    renderPage();
    const row = await screen.findByTestId('plugin-package-whale-girl');
    expect(row).toBeInTheDocument();
    expect(screen.getByText('0.2.0')).toBeInTheDocument();
    expect(screen.getByText('GitHub')).toBeInTheDocument();
    expect(screen.getByText('鲸鱼挂件')).toBeInTheDocument();
  });

  it('启停可用：关掉会调 disable，打开会调 enable', async () => {
    renderPage();
    await screen.findByTestId('plugin-package-whale-girl');
    const switches = screen.getAllByRole('switch');
    const live = switches.find((s) => !(s as HTMLButtonElement).disabled) as HTMLElement;
    expect(live).toBeTruthy();
    fireEvent.click(live);
    await waitFor(() => expect(disableMock.mock.calls.length + enableMock.mock.calls.length).toBe(1));
  });

  it('安装可用：填来源 → 安装 → 调 install 接口', async () => {
    renderPage();
    await screen.findByTestId('plugin-package-whale-girl');
    fireEvent.click(screen.getByRole('button', { name: /添加插件/ }));
    fireEvent.click(await screen.findByText('安装第三方插件'));
    const box = await screen.findByPlaceholderText('例如 story-rhythm');
    fireEvent.change(box, { target: { value: 'whale-girl-2' } });
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: '安 装' }));
    await waitFor(() => expect(installMock).toHaveBeenCalled());
  });

  it('界面零厂商包名：DOM 文本里没有 @deepseek-ai', async () => {
    renderPage();
    await screen.findByTestId('plugin-package-whale-girl');
    expect(document.body.textContent || '').not.toContain('@deepseek-ai');
  });

  it('内置能力按「梨白内置能力 · 中文名」显示，内部标识收进 tooltip', async () => {
    renderPage();
    const builtin = await screen.findByTestId('builtin-name-builtin.web_search');
    expect(builtin).toHaveTextContent('梨白内置能力 · 网页搜索');
    fireEvent.mouseEnter(builtin);
    await waitFor(() => expect(screen.getByRole('tooltip')).toHaveTextContent('能力标识：builtin.web_search'));
  });

  it('已装插件的 tooltip 里能看到真包名', async () => {
    renderPage();
    const pkg = await screen.findByTestId('plugin-package-whale-girl');
    fireEvent.mouseEnter(pkg);
    await waitFor(() => expect(screen.getByRole('tooltip')).toHaveTextContent('包名：whale-girl'));
  });
});
