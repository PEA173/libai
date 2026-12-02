/**
 * @vitest-environment jsdom
 *
 * T-346：设置页**不再**有第二个权限开关（旧三档单选已删）。
 * 现在设置页只做只读回显：「当前：X」+ 一句"在对话面板顶部切换"。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App as AntApp } from 'antd';

const mockPost = vi.fn(async () => ({ data: { code: 0, success: true, data: {} } }));

let policyData: Record<string, any> = {};

function buildPolicy(overrides: Record<string, any> = {}) {
  return {
    data: {
      code: 0,
      success: true,
      data: {
        mutation_gate_mode: 'always_ask',
        plan_approval_enforced: true,
        audit_logging_enabled: true,
        allow_terminal: false,
        autonomous_whitelist: [],
        capabilities: {},
        access_mode: 'workspace_write',
        workspace_root: 'G:/ws-root',
        workspace_novel_id: '',
        label: '全局 AI',
        description: '',
        ceiling: { capabilities: [], tools: [] },
        locked_capabilities: [],
        presets: {},
        preset_labels: {},
        effective_note: '保存后将在下次会话生效',
        ...overrides,
      },
    },
  };
}

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async (url: string) => {
      const path = String(url);
      if (path.includes('agent-policy/audit')) return { data: { data: { entries: [] } } };
      if (path.includes('audit-stats')) return { data: { data: { total: 0 } } };
      if (path.includes('tool-registry-matrix')) return { data: { data: { tools: [] } } };
      return policyData;
    }),
    post: (...args: any[]) => mockPost(...(args as [])),
  },
}));

import { AgentSecuritySettings } from '../AgentSecuritySettings';

const SETTINGS_SRC = readFileSync(resolve(__dirname, '../AgentSecuritySettings.tsx'), 'utf-8');

function renderSettings() {
  return render(
    <AntApp>
      <AgentSecuritySettings />
    </AntApp>,
  );
}

describe('AgentSecuritySettings — T-346 只读回显（无第二个权限开关）', () => {
  beforeEach(() => {
    cleanup();
    mockPost.mockClear();
    if (typeof window !== 'undefined' && !window.matchMedia) {
      Object.defineProperty(window, 'matchMedia', {
        writable: true,
        value: vi.fn().mockImplementation((query: string) => ({
          matches: false,
          media: query,
          onchange: null,
          addListener: vi.fn(),
          removeListener: vi.fn(),
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
          dispatchEvent: vi.fn(),
        })),
      });
    }
    policyData = buildPolicy();
  });

  afterEach(() => {
    cleanup();
  });

  it('源码里没有权限档的 Radio / 选项表（第二个入口已删）', () => {
    expect(SETTINGS_SRC).not.toContain('ACCESS_MODE_OPTIONS');
    expect(SETTINGS_SRC).not.toContain('handleSelectAccessMode');
    expect(SETTINGS_SRC).toContain('data-testid="permission-tier-readonly"');
  });

  it('只显示当前档位，且说明切换位置（不做成可选控件）', async () => {
    renderSettings();
    await waitFor(() => expect(screen.getByText('当前：工作区内修改')).toBeTruthy());
    expect(screen.getByText(/权限在对话面板顶部切换/)).toBeTruthy();
    // 面板里不允许出现权限档的单选项
    expect(screen.queryByRole('radio', { name: /完全权限/ })).toBeNull();
    expect(screen.queryByRole('radio', { name: /仅可查看/ })).toBeNull();
  });

  it('四档都能如实回显（auto / full 不再被折成别的档）', async () => {
    policyData = buildPolicy({ access_mode: 'auto' });
    renderSettings();
    await waitFor(() => expect(screen.getByText('当前：自动执行')).toBeTruthy());
  });
});

describe('AgentSecuritySettings — T-346 工作区目录（独立设置项）', () => {
  beforeEach(() => {
    cleanup();
    mockPost.mockClear();
    if (typeof window !== 'undefined' && !window.matchMedia) {
      Object.defineProperty(window, 'matchMedia', {
        writable: true,
        value: vi.fn().mockImplementation((query: string) => ({
          matches: false,
          media: query,
          onchange: null,
          addListener: vi.fn(),
          removeListener: vi.fn(),
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
          dispatchEvent: vi.fn(),
        })),
      });
    }
    policyData = buildPolicy({ workspace_root: 'G:/ws-root', workspace_root_default: 'G:/软件根' });
  });

  afterEach(() => {
    cleanup();
  });

  it('t. 显示真实当前路径，且「仅可查看」档下这一节也在', async () => {
    policyData = buildPolicy({
      access_mode: 'read_only',
      workspace_root: 'G:/ws-root',
      workspace_root_default: 'G:/软件根',
    });
    renderSettings();
    await waitFor(() => expect((screen.getByTestId('workspace-root-input') as HTMLInputElement).value).toBe('G:/ws-root'));
    expect(screen.getByTestId('workspace-root-change')).toBeTruthy();
    expect(screen.getByTestId('workspace-root-default')).toBeTruthy();
    expect(screen.getByText(/AI 只能在这个目录里修改文件；读取不受限/)).toBeTruthy();
  });

  it('w. 「恢复默认」把后端给的默认值原样提交（前端不写死路径）', async () => {
    renderSettings();
    // 等策略灌进表单（此时后端给的默认值才在 state 里），再点按钮
    await waitFor(() => expect((screen.getByTestId('workspace-root-input') as HTMLInputElement).value).toBe('G:/ws-root'));
    fireEvent.click(screen.getByTestId('workspace-root-default'));
    await waitFor(() => {
      const hit = (mockPost.mock.calls as unknown as Array<[string, any]>).some(
        ([url, payload]) => url === '/settings/agent-policy' && payload?.workspace_root === 'G:/软件根',
      );
      expect(hit).toBe(true);
    });
  });
});
