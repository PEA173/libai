/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';
import { Modal } from 'antd';
import { WorkbenchConsole } from '../WorkbenchConsole';
import { useWorkbenchConsoleStore } from '../../../stores/useWorkbenchConsoleStore';
import client from '../../../api/client';

const mcpTestState = vi.hoisted(() => ({ state: 'disconnected' as string }));

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async (url: string) => url === '/mcp/servers'
      ? ({ servers: [{ name: 'test_mcp', transport_type: 'stdio', state: mcpTestState.state, status: mcpTestState.state, command: 'node', args: ['server.js'], tool_count: 2 }] })
      : url === '/mcp/tools'
        ? ({ data: { tools: [{ name: 'search' }, { name: 'fetch' }] } })
        : ({ success: true, allow_terminal: true, active_processes: [] })),
    post: vi.fn(async () => ({ success: true, data: { connected: true, tools_count: 2, tools_registered: 2 } })),
    delete: vi.fn(async () => ({ success: true })),
  },
}));

describe('WorkbenchConsole 终端输入与交互渲染验证', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mcpTestState.state = 'disconnected';
    useWorkbenchConsoleStore.setState({
      isOpen: true,
      activeTab: 'terminal',
      allowTerminal: true,
      isRunning: false,
      terminalLines: [
        { id: '1', type: 'info', text: '控制台已就绪', timestamp: '10:00:00' },
      ],
      commandHistory: [],
      historyIndex: -1,
      activeProcesses: [],
    });
  });

  it('当 allowTerminal 为 true 时，终端输入框正常可用（非 disabled），且不出现禁用红字', () => {
    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);

    const input = screen.getByPlaceholderText(/输入命令后回车执行/);
    expect(input).toBeInTheDocument();
    expect(input).not.toBeDisabled();
    expect(screen.queryByText(/终端已被安全策略禁用/)).not.toBeInTheDocument();
  });

  it('当 allowTerminal 为 false 时，显示提示并提供一键启用终端按钮，点击可触发 enableTerminal', () => {
    const enableSpy = vi.fn().mockResolvedValue(true);
    useWorkbenchConsoleStore.setState({
      allowTerminal: false,
      enableTerminal: enableSpy,
    });

    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);

    expect(screen.getByText('终端已被安全策略禁用')).toBeInTheDocument();
    const enableBtn = screen.getByRole('button', { name: '一键启用终端' });
    expect(enableBtn).toBeInTheDocument();

    fireEvent.click(enableBtn);
    expect(enableSpy).toHaveBeenCalled();
  });

  it('快捷预设指令按钮在 allowTerminal 开启时可正常点击并触发执行', () => {
    const executeSpy = vi.fn();
    useWorkbenchConsoleStore.setState({
      executeCommand: executeSpy,
    });

    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);

    const dirBtn = screen.getByRole('button', { name: '查看目录' });
    expect(dirBtn).not.toBeDisabled();

    fireEvent.click(dirBtn);
    expect(executeSpy).toHaveBeenCalledWith('dir');
  });

  it('当正在执行命令 (isRunning) 时，出现终止进程按钮 (Ctrl+C)', () => {
    const termSpy = vi.fn();
    useWorkbenchConsoleStore.setState({
      isRunning: true,
      terminateProcess: termSpy,
    });

    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);

    const termBtn = screen.getByRole('button', { name: /终止进程/ });
    expect(termBtn).toBeInTheDocument();

    fireEvent.click(termBtn);
    expect(termSpy).toHaveBeenCalled();
  });

  it('控制台标签右键提供刷新/切换/复制/收起，刷新沿用现有状态加载函数', async () => {
    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);
    const mcpTab = screen.getByRole('button', { name: /外部服务/ });
    fireEvent.click(mcpTab);
    await screen.findByText('test_mcp');
    vi.mocked(client.get).mockClear();

    fireEvent.contextMenu(mcpTab, { bubbles: true, cancelable: true, button: 2, clientX: 40, clientY: 40 });
    const menu = screen.getByRole('menu', { name: '控制台标签操作' });
    expect(menu).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '刷新外部服务数据' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '复制面板名称' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '收起控制台' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('menuitem', { name: '刷新外部服务数据' }));
    await waitFor(() => expect(client.get).toHaveBeenCalledWith('/mcp/servers'));
  });

  it('MCP 服务器卡片菜单读取真实服务器信息并将分析交给已有全局 AI 预填链', async () => {
    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);
    const mcpTab = screen.getByRole('button', { name: /外部服务/ });
    fireEvent.click(mcpTab);
    await screen.findByText('test_mcp');
    const serverName = screen.getByText('test_mcp');
    fireEvent.contextMenu(serverName, { bubbles: true, cancelable: true, button: 2, clientX: 50, clientY: 60 });

    const menu = screen.getByRole('menu', { name: '外部服务操作' });
    expect(menu).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '复制连接信息' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '刷新服务器状态' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '刷新发现工具' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '复制工具清单' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '编辑服务器配置' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '连接服务器' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '移除服务器…' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '测试连接' })).toBeInTheDocument();

    const received: string[] = [];
    const onPrefill = (event: Event) => {
      received.push(String((event as CustomEvent<{ text?: string }>).detail?.text ?? ''));
    };
    window.addEventListener('ai-assistant-prefill', onPrefill);
    try {
      fireEvent.click(screen.getByRole('menuitem', { name: '让 AI 分析连接状态' }));
      expect(received).toHaveLength(1);
      expect(received[0]).toContain('test_mcp');
      expect(received[0]).toContain('stdio');
      expect(received[0]).toContain('不要声称已执行连接/断开操作');
    } finally {
      window.removeEventListener('ai-assistant-prefill', onPrefill);
    }
  });

  it('MCP 右键连接动作调用已有连接 API', async () => {
    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: /外部服务/ }));
    await screen.findByText('test_mcp');
    fireEvent.contextMenu(screen.getByText('test_mcp'), {
      bubbles: true, cancelable: true, button: 2, clientX: 50, clientY: 60,
    });
    fireEvent.click(screen.getByRole('menuitem', { name: '连接服务器' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledWith('/mcp/servers/test_mcp/connect'));
  });

  it('MCP 右键断开动作只在已连接状态显示并调用已有断开 API', async () => {
    mcpTestState.state = 'connected';
    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: /外部服务/ }));
    await screen.findByText('test_mcp');
    fireEvent.contextMenu(screen.getByText('test_mcp'), {
      bubbles: true, cancelable: true, button: 2, clientX: 50, clientY: 60,
    });
    expect(screen.getByRole('menuitem', { name: '断开连接' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: '断开连接' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledWith('/mcp/servers/test_mcp/disconnect'));
  });

  it('MCP 右键测试连接和刷新工具调用正确接口', async () => {
    render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: /外部服务/ }));
    await screen.findByText('test_mcp');

    fireEvent.contextMenu(screen.getByText('test_mcp'), {
      bubbles: true, cancelable: true, button: 2, clientX: 50, clientY: 60,
    });
    fireEvent.click(screen.getByRole('menuitem', { name: '测试连接' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledWith('/mcp/test-connection', expect.objectContaining({
      name: 'test_mcp',
      transport_type: 'stdio',
      command: 'node',
    })));

    fireEvent.contextMenu(screen.getByText('test_mcp'), {
      bubbles: true, cancelable: true, button: 2, clientX: 50, clientY: 60,
    });
    fireEvent.click(screen.getByRole('menuitem', { name: '刷新发现工具' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledWith('/mcp/servers/test_mcp/refresh'));
  });

  it('MCP 右键移除服务器调用带确认配置的删除流程，未确认前不会删', async () => {
    const confirmConfigRef: { current: { title?: string; okType?: string; onCancel?: () => void; onOk?: () => Promise<void> } | null } = { current: null };
    const confirmSpy = vi.spyOn(Modal, 'confirm').mockImplementation((config) => {
      confirmConfigRef.current = config as typeof confirmConfigRef.current;
      return { destroy: vi.fn(), update: vi.fn() } as any;
    });
    try {
      render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);
      fireEvent.click(screen.getByRole('button', { name: /外部服务/ }));
      await screen.findByText('test_mcp');
      fireEvent.contextMenu(screen.getByText('test_mcp'), {
        bubbles: true, cancelable: true, button: 2, clientX: 50, clientY: 60,
      });
      fireEvent.click(screen.getByRole('menuitem', { name: '移除服务器…' }));
      await waitFor(() => expect(confirmSpy).toHaveBeenCalled());
      expect(confirmConfigRef.current?.title).toBe('移除外部服务「test_mcp」？');
      expect(confirmConfigRef.current?.okType).toBe('danger');
      expect(client.delete).not.toHaveBeenCalled();
      confirmConfigRef.current?.onCancel?.();
    } finally {
      confirmSpy.mockRestore();
    }
  });
});
