// @vitest-environment jsdom
/**
 * T-079 — 插件页必须把「装插件 = 授权一条命令在本机起进程」摊开给用户看；
 * 受限权限档下不许显示成「已启用」让用户以为它在工作。
 *
 * 断言的都是用户真正看得到的文本与控件状态：命令文本上屏、受限提示可读、
 * 开关不可点、不出现「已启用」这类误导状态。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const installMock = vi.fn();
const enableMock = vi.fn();
const disableMock = vi.fn();
const uninstallMock = vi.fn();
const detectMock = vi.fn();
const nativeStatusMock = vi.fn();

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
      detect: (...a: any[]) => detectMock(...a),
      nativeStatus: (...a: any[]) => nativeStatusMock(...a),
    },
  };
});

const hooksMock = vi.fn();
vi.mock('../../../api/agent', () => ({
  getRegisteredHooks: (...a: any[]) => hooksMock(...a),
}));

import Plugins from '../Plugins';
import { formatSpawnCommand, isSpawnBlocked, pluginSpawnCommands } from '../../../api/plugins';

class ResizeObserverStub {
  observe() { /* noop */ }
  unobserve() { /* noop */ }
  disconnect() { /* noop */ }
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver =
  (globalThis as unknown as { ResizeObserver?: unknown }).ResizeObserver || ResizeObserverStub;

const COMMAND_TEXT = 'npx -y demo-mcp-server';

/** 全权权限档：插件已启用且能调用（有 mcp 能力 + 命令可跑） */
const FULL_ACCESS = {
  code: 0,
  message: 'success',
  data: {
    installed: [{
      id: 'demo-mcp', name: 'demo-mcp', displayName: '演示 MCP 插件', version: '1.0.0',
      description: '提供一个演示用的 MCP 服务器。', kind: 'mcp', sourceType: 'npm',
      sourceRef: 'dsh-plugin-demo-mcp', installPath: 'data/plugins/demo-mcp',
      enabled: true, experimental: false, status: 'active', lastError: '',
      capabilities: ['mcp:plugin:demo-mcp'],
      spawnCommands: [{ command: 'npx', args: ['-y', 'demo-mcp-server'] }],
      spawnBlocked: false,
      createdAt: 0, updatedAt: 0,
    }],
    builtins: [],
    stats: { total: 1, enabled: 1, error: 0, byKind: { mcp: 1 } },
    spawnPolicy: { policy: 'danger-full-access', allowed: true },
  },
};

/** 受限权限档：插件有命令但没启用（后端 reason=spawn_denied 落库后的形态） */
const RESTRICTED = {
  code: 0,
  message: 'success',
  data: {
    installed: [{
      id: 'cmd-plugin', name: 'cmd-plugin', displayName: '需要命令的插件', version: '1.0.0',
      description: '靠一条本地命令提供能力。', kind: 'mcp', sourceType: 'npm',
      sourceRef: 'dsh-plugin-cmd', installPath: 'data/plugins/cmd-plugin',
      enabled: false, experimental: false, status: 'error',
      lastError: '这个插件需要在本机运行命令，当前权限档不允许，因此没有启用：python -m demo_srv',
      capabilities: [],
      spawnCommands: [{ command: 'python', args: ['-m', 'demo_srv'] }],
      spawnBlocked: true,
      createdAt: 0, updatedAt: 0,
    }],
    builtins: [],
    stats: { total: 1, enabled: 0, error: 1, byKind: { mcp: 1 } },
    spawnPolicy: { policy: 'read-only', allowed: false },
  },
};

const profileStatus = (names: string[]) => ({
  code: 0,
  message: 'success',
  data: {
    enabled: true, switch: 'PLUGIN_NATIVE', profile: 'lzh-app', dsh_home: 'G:/dsh',
    script: 'scripts/dsh_install_plugin.py', script_exists: true, exists: true,
    dependencies: names,
    bundles: names,
  },
});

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
  listMock.mockReset().mockResolvedValue(FULL_ACCESS);
  installMock.mockReset();
  enableMock.mockReset();
  disableMock.mockReset();
  uninstallMock.mockReset();
  detectMock.mockReset();
  nativeStatusMock.mockReset().mockResolvedValue(profileStatus(['dsh-plugin-demo-mcp']));
  hooksMock.mockReset().mockResolvedValue({ hooks: [], total: 0 });
});

describe('spawn_commands：插件会跑哪条命令，界面上看得见', () => {
  it('插件条目里列出真实命令行（不是「某条命令」这种模糊说法）', async () => {
    renderPage();
    await screen.findByText('演示 MCP 插件');

    const block = await screen.findByTestId('spawn-cmd-demo-mcp');
    expect(block.textContent).toContain('会在本机运行');
    expect(block.textContent).toContain(COMMAND_TEXT);
    // 全权权限档下没有「不允许」的提示
    expect(screen.queryByTestId('spawn-blocked-demo-mcp')).not.toBeInTheDocument();
  });

  it('安装完成后在安装详情里列出这条命令', async () => {
    installMock.mockResolvedValue({
      code: 0,
      message: '插件安装成功',
      data: {
        success: true,
        manifest: { id: 'demo-mcp', name: 'demo-mcp', displayName: '演示 MCP 插件', kind: 'mcp' },
        spawnCommands: [{ command: 'npx', args: ['-y', 'demo-mcp-server'] }],
        spawnPolicy: { policy: 'danger-full-access', allowed: true },
        steps: [],
      },
    });

    renderPage();
    await screen.findByText('已安装插件');
    fireEvent.click(screen.getByRole('button', { name: /添加插件/ }));
    fireEvent.click(await screen.findByText('安装第三方插件'));

    const input = await screen.findByPlaceholderText('例如 story-rhythm');
    fireEvent.change(input, { target: { value: 'dsh-plugin-demo-mcp' } });
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '安 装' }));

    expect(await screen.findByText('安装详情')).toBeInTheDocument();
    const detail = await screen.findByTestId('install-detail-spawn');
    expect(detail.textContent).toContain(COMMAND_TEXT);
  });

  it('本地目录安装前预览：输入路径就列出将执行的命令', async () => {
    detectMock.mockResolvedValue({
      code: 0,
      message: 'success',
      data: {
        manifest: {
          id: 'local-mcp', name: 'local-mcp', kind: 'mcp',
          spawnCommands: [{ command: 'node', args: ['srv.js', '--port', '0'] }],
        },
        spawnPolicy: { policy: 'danger-full-access', allowed: true },
      },
    });

    renderPage();
    await screen.findByText('已安装插件');
    fireEvent.click(screen.getByRole('button', { name: /添加插件/ }));
    fireEvent.click(await screen.findByText('安装第三方插件'));

    const input = await screen.findByPlaceholderText('例如 story-rhythm');
    fireEvent.change(input, { target: { value: 'G:/plugins/local-mcp' } });

    const preview = await screen.findByTestId('install-spawn-preview', {}, { timeout: 4000 });
    expect(preview.textContent).toContain('这个插件会在本机运行以下命令');
    expect(preview.textContent).toContain('node srv.js --port 0');
  });
});

describe('受限权限档：不假装成功', () => {
  it('显示「需要在本机运行命令，当前权限档不允许」，且没有任何「已启用」状态', async () => {
    listMock.mockResolvedValue(RESTRICTED);
    nativeStatusMock.mockResolvedValue(profileStatus([]));

    renderPage();
    await screen.findByText('需要命令的插件');

    const blocked = await screen.findByTestId('spawn-blocked-cmd-plugin');
    expect(blocked.textContent).toContain('需要在本机运行命令');
    expect(blocked.textContent).toContain('当前权限档不允许');

    // 命令依旧可见（用户要知道它到底想跑什么）
    expect(screen.getByTestId('spawn-cmd-cmd-plugin').textContent).toContain('python -m demo_srv');

    // 开关：未启用且不可点（点了必然失败，不给假按钮）
    const row = screen.getByText('需要本地命令').closest('.ds-plugin-row') as HTMLElement;
    expect(row).not.toBeNull();
    const toggle = within(row).getByRole('switch', { name: '启用或停用 需要命令的插件' });
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(toggle).toBeDisabled();

    // 整行不出现「已启用」字样，也不再把权限问题报成「启用失败」
    expect(within(row).queryByText(/已启用/)).toBeNull();
    expect(within(row).queryByText('启用失败')).toBeNull();

    fireEvent.click(toggle);
    expect(enableMock).not.toHaveBeenCalled();
    expect(screen.queryByText(/已启用「/)).toBeNull();
  });

  it('后端返回 409 时如实展示原因，不吞成「未知错误」', async () => {
    // 策略在页面加载后被收紧：开关仍可点，但后端拒绝启用
    listMock.mockResolvedValue({
      ...FULL_ACCESS,
      data: {
        ...FULL_ACCESS.data,
        installed: [{
          ...FULL_ACCESS.data.installed[0],
          enabled: false,
          status: 'installed',
          capabilities: [],
        }],
      },
    });
    enableMock.mockRejectedValue({
      response: {
        status: 409,
        data: {
          code: 409,
          reason: 'spawn_denied',
          message: '需要在本机运行命令，当前权限档不允许，因此无法启用。',
        },
      },
    });

    renderPage();
    await screen.findByText('演示 MCP 插件');
    const toggle = screen.getByRole('switch', { name: '启用或停用 演示 MCP 插件' });
    fireEvent.click(toggle);

    expect(await screen.findByText(/需要在本机运行命令，当前权限档不允许/)).toBeInTheDocument();
    expect(screen.queryByText(/已启用「演示 MCP 插件」/)).toBeNull();
  });
});

describe('纯函数：命令提取与受限判定', () => {
  it('formatSpawnCommand 把 command + args 拼成一行', () => {
    expect(formatSpawnCommand({ command: 'python', args: ['-m', 'srv'] })).toBe('python -m srv');
    expect(formatSpawnCommand({ command: 'srv' })).toBe('srv');
  });

  it('pluginSpawnCommands 记录优先、退回 manifest、都没有就是空数组', () => {
    expect(pluginSpawnCommands(null)).toEqual([]);
    expect(pluginSpawnCommands({ spawnCommands: [{ command: 'a' }] })).toEqual([{ command: 'a' }]);
    expect(pluginSpawnCommands({
      manifest: { id: 'x', name: 'x', kind: 'mcp', spawnCommands: [{ command: 'b' }] },
    })).toEqual([{ command: 'b' }]);
    expect(pluginSpawnCommands({ spawnCommands: [], manifest: { id: 'x', name: 'x', kind: 'skill' } })).toEqual([]);
  });

  it('isSpawnBlocked 只对「有命令」的插件生效，且优先用后端字段', () => {
    const base = {
      id: 'p', name: 'p', displayName: 'p', version: '', description: '',
      kind: 'mcp' as const, sourceType: 'npm' as const, sourceRef: 'p', installPath: 'x',
      manifest: { id: 'p', name: 'p', kind: 'mcp' as const },
      enabled: false, experimental: false, status: 'error', lastError: '',
      capabilities: [] as string[], createdAt: 0, updatedAt: 0,
    };
    expect(isSpawnBlocked({ ...base, spawnCommands: [] }, false)).toBe(false);
    expect(isSpawnBlocked({ ...base, spawnCommands: [{ command: 'x' }], spawnBlocked: true }, true)).toBe(true);
    expect(isSpawnBlocked({ ...base, spawnCommands: [{ command: 'x' }], spawnBlocked: false }, false)).toBe(false);
  });
});
