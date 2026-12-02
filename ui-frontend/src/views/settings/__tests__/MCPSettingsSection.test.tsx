/**
 * @vitest-environment jsdom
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
const mockAddServer = vi.fn();
const mockDeleteServer = vi.fn();
const mockConnectServer = vi.fn();
const mockDisconnectServer = vi.fn();
const mockRefreshTools = vi.fn();
const mockTestConnection = vi.fn();

vi.mock('../../../api/mcp', () => ({
  mcpApi: {
    listServers: () => mockListServers(),
    listTools: (...args: any[]) => mockListTools(...args),
    addServer: (...args: any[]) => mockAddServer(...args),
    deleteServer: (...args: any[]) => mockDeleteServer(...args),
    connectServer: (...args: any[]) => mockConnectServer(...args),
    disconnectServer: (...args: any[]) => mockDisconnectServer(...args),
    refreshTools: (...args: any[]) => mockRefreshTools(...args),
    testConnection: (...args: any[]) => mockTestConnection(...args),
    listPresets: vi.fn().mockResolvedValue({ code: 0, message: 'success', data: { presets: [] } }),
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

describe('MCPSettingsSection rendering and backend-field resilience', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListTools.mockResolvedValue(emptyTools);
  });

  it('renders snake_case STDIO fields and server error state', async () => {
    mockListServers.mockResolvedValue({
      code: 0, message: 'success',
      data: {
        servers: [{
          name: 'wechat_chat_reader', transport_type: 'stdio', command: 'python',
          args: ['-u', 'adapter.py'], url: '', state: 'error', tools_count: 1,
          resources_count: 0, prompts_count: 0, last_error: '无法启动外部进程',
          auto_reconnect: true,
        }],
        stats: { total_servers: 1, connected: 0, disconnected: 0, error: 1 },
      },
    });
    mockListTools.mockResolvedValue({
      code: 0, message: 'success',
      data: { total: 1, tools: [{ name: 'wechat_read_recent_messages', description: '读取微信最近聊天记录', category: 'social' }] },
    });

    renderSection();
    await waitFor(() => expect(screen.getByText('wechat_chat_reader')).toBeInTheDocument());
    expect(screen.getByText('STDIO')).toBeInTheDocument();
    expect(screen.getByText('异常')).toBeInTheDocument();
    expect(screen.getByText(/无法启动外部进程/)).toBeInTheDocument();
  });

  it('shows empty-state guidance when no MCP servers are configured', async () => {
    mockListServers.mockResolvedValue({
      code: 0, message: 'success',
      data: { servers: [], stats: { total_servers: 0, connected: 0, disconnected: 0, error: 0 } },
    });
    renderSection();
    await waitFor(() => expect(screen.getByText(/暂未配置任何外部服务/)).toBeInTheDocument());
    expect(screen.getByText(/添加外部服务/)).toBeInTheDocument();
  });

  it('does not crash when transport fields are missing', async () => {
    mockListServers.mockResolvedValue({
      code: 0, message: 'success', data: { servers: [{ name: 'broken_meta_server', state: 'disconnected' }] },
    });
    renderSection();
    await waitFor(() => expect(screen.getByText('broken_meta_server')).toBeInTheDocument());
    expect(screen.getByText('STDIO')).toBeInTheDocument();
  });
});
