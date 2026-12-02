/**
 * @vitest-environment jsdom
 *
 * T-081 — 受限权限档下 MCP 服务条目的人话状态。
 *
 * 钉四件事：
 *  1. 起不来的服务显示「需要本地命令，当前权限档不允许」，不显示成「未连接/异常」；
 *  2. 界面里不出现「运行中 / 正常 / 已连接」这类会误导的状态字眼；
 *  3. 用户看得到为什么起不来（一句人话），并且能删掉它（危险按钮在场）；
 *  4. 全权档下行为不变：照常显示「已连接」。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';
import { MCPSettingsSection } from '../MCPSettingsSection';

(window as any).matchMedia = (query: string) => ({
  matches: false, media: query, onchange: null,
  addListener: vi.fn(), removeListener: vi.fn(),
  addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
});
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const mockListServers = vi.fn();
const mockListTools = vi.fn();

vi.mock('../../../api/mcp', () => ({
  mcpApi: {
    listServers: () => mockListServers(),
    listTools: (...args: any[]) => mockListTools(...args),
    addServer: vi.fn(),
    deleteServer: vi.fn(),
    connectServer: vi.fn(),
    disconnectServer: vi.fn(),
    refreshTools: vi.fn(),
    testConnection: vi.fn(),
  },
}));

function renderSection() {
  return render(
    <MemoryRouter>
      <App><MCPSettingsSection /></App>
    </MemoryRouter>,
  );
}

const emptyTools = { code: 0, message: 'success', data: { total: 0, tools: [] } };

function serverPayload(overrides: Record<string, any>) {
  return {
    code: 0,
    message: 'success',
    data: {
      servers: [{
        name: 'wechat_reader',
        transport_type: 'stdio',
        command: 'python',
        args: ['-u', 'adapter.py'],
        url: '',
        state: 'disconnected',
        orphaned: true,
        tools_count: 0,
        resources_count: 0,
        prompts_count: 0,
        last_error: '',
        auto_reconnect: true,
        ...overrides,
      }],
      stats: { total_servers: 1, connected: 0, disconnected: 1, error: 0 },
      spawn_policy: { policy: 'read-only', allowed: false },
    },
  };
}

describe('MCPSettingsSection 受限权限档的诚实状态', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListTools.mockResolvedValue(emptyTools);
  });

  it('起不来的服务显示权限原因，不显示「未连接/已连接/运行中」', async () => {
    mockListServers.mockResolvedValue(serverPayload({
      spawn_blocked: true,
      spawn_blocked_reason: '当前权限档（read-only）不允许在本机运行命令，该服务起不来',
    }));

    const { container } = renderSection();
    await waitFor(() => expect(screen.getByText('wechat_reader')).toBeInTheDocument());

    expect(screen.getByText('需要本地命令，当前权限档不允许')).toBeInTheDocument();
    expect(screen.getByText(/这个服务需要在本机运行命令，当前权限档不允许/)).toBeInTheDocument();
    // 误导性状态字眼一律不得出现
    expect(screen.queryByText('未连接')).not.toBeInTheDocument();
    expect(screen.queryByText('已连接')).not.toBeInTheDocument();
    expect(screen.queryByText(/运行中/)).not.toBeInTheDocument();
    expect(screen.queryByText(/正常/)).not.toBeInTheDocument();
    // 删除入口在场（能删掉这条起不来的配置）
    expect(container.querySelector('.ant-btn-dangerous')).not.toBeNull();
  });

  it('孤儿条目（配置在、当前没加载起来）也能看出来', async () => {
    mockListServers.mockResolvedValue(serverPayload({ orphaned: true, spawn_blocked: false }));

    renderSection();
    await waitFor(() => expect(screen.getByText('wechat_reader')).toBeInTheDocument());

    expect(screen.getByText('已保存，未运行')).toBeInTheDocument();
    expect(screen.queryByText(/运行中/)).not.toBeInTheDocument();
  });

  it('正常连接时行为不变（仍显示「已连接」）', async () => {
    mockListServers.mockResolvedValue(serverPayload({
      orphaned: false, state: 'connected', tools_count: 2,
      spawn_blocked: false,
    }));

    renderSection();
    await waitFor(() => expect(screen.getByText('wechat_reader')).toBeInTheDocument());

    expect(screen.getByText('已连接')).toBeInTheDocument();
    expect(screen.queryByText('需要本地命令，当前权限档不允许')).not.toBeInTheDocument();
  });
});
