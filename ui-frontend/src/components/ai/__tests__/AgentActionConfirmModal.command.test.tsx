// @vitest-environment jsdom
/**
 * T-081 — WRITE 确认门必须在「同意」之前摊开将要执行的本机命令行。
 *
 * 钉两件事：
 *  1. buildConfirmCommand 的推导规则（deploy → python -u <脚本>；add_server → 命令 + 参数）；
 *  2. AgentActionConfirmModal 真的把这条命令渲染出来（不是只存在 state 里）。
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { AgentActionConfirmModal, buildConfirmCommand } from '../AgentActionConfirmModal';

describe('buildConfirmCommand', () => {
  it('deploy：给出 python 拉起适配器脚本的命令行', () => {
    const cmd = buildConfirmCommand('mcp_deploy_custom_server', { server_name: 'wechat reader' });
    expect(cmd).toContain('python');
    expect(cmd).toContain('-u');
    expect(cmd).toContain('backend/data/mcp_adapters/wechat_reader.py');
  });

  it('add_server（stdio）：命令 + 参数拼成一行', () => {
    const cmd = buildConfirmCommand('mcp_add_server', {
      name: 'x', transport_type: 'stdio', command: 'npx', args: '["-y", "@mcp/server"]',
    });
    expect(cmd).toBe('npx -y @mcp/server');
  });

  it('非 stdio 与普通写工具不硬塞命令行', () => {
    expect(buildConfirmCommand('mcp_add_server', { transport_type: 'sse', url: 'https://x' })).toBe('');
    expect(buildConfirmCommand('save_chapter_content', { content: 'x' })).toBe('');
  });
});

function renderModal(tool: string, args: Record<string, any>) {
  return render(
    <App>
      <AgentActionConfirmModal
        open
        request={{ tool, arguments: args }}
        onClose={() => {}}
      />
    </App>,
  );
}

describe('AgentActionConfirmModal 命令行可见性', () => {
  it('MCP 部署确认框渲染出将在本机运行的命令', () => {
    renderModal('mcp_deploy_custom_server', {
      server_name: 'wechat_reader',
      python_code: "print('hi')",
    });
    expect(screen.getByText(/将在本机运行的命令/)).toBeInTheDocument();
    const box = screen.getByTestId('confirm-local-command');
    expect(box.textContent).toContain('python -u');
    expect(box.textContent).toContain('backend/data/mcp_adapters/wechat_reader.py');
  });

  it('MCP 挂载确认框渲染出将在本机运行的命令', () => {
    renderModal('mcp_add_server', {
      name: 'demo', transport_type: 'stdio', command: 'npx', args: '["-y", "@mcp/server"]',
    });
    expect(screen.getByText(/将在本机运行的命令/)).toBeInTheDocument();
    expect(screen.getByTestId('confirm-local-command').textContent).toContain('npx -y @mcp/server');
  });
});
