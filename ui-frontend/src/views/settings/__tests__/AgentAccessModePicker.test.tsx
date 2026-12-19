/**
 * @vitest-environment jsdom
 *
 * 2026-12-19 瘦身口径：助手与权限页只保留放手程度（直接干/先问我，
 * 与对话面板同一开关同一真源）、只看不改、永久允许撤销；高级权限折叠区
 * 含助手模式（恒自适应）/作品范围/外部操控三开关。场景页签、快速预设、
 * 操作统计/变更记录/工具明细整组已删，页面不展示。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App as AntApp } from 'antd';

const mockPost = vi.fn(async (url: string) => {
  if (String(url).includes('revoke-tool')) {
    return { data: { code: 0, success: true, data: { allowed_tools: [] } } };
  }
  return { data: { code: 0, success: true, data: {} } };
});

let modeData: Record<string, any> = {};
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
        capabilities: { computer_use: false, browser_control: false, app_launch: false },
        access_mode: 'full',
        workspace_root: '',
        workspace_novel_id: '',
        ...overrides,
      },
    },
  };
}

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async (url: string) => {
      const path = String(url);
      if (path.includes('ai-write-permission')) {
        return { data: { code: 0, success: true, data: modeData } };
      }
      return policyData;
    }),
    post: (...args: any[]) => mockPost(...(args as [string])),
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

describe('AgentSecuritySettings — 瘦身后口径', () => {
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
    modeData = { mode: 'full', allowed_tools: [] };
    policyData = buildPolicy();
  });

  afterEach(() => {
    cleanup();
  });

  it('源码无场景页签/预设/审计三组入口', () => {
    expect(SETTINGS_SRC).not.toContain('tool-registry-matrix');
    expect(SETTINGS_SRC).not.toContain('audit-stats');
    expect(SETTINGS_SRC).not.toContain('agent-policy/audit');
    expect(SETTINGS_SRC).not.toContain('保守');
    expect(SETTINGS_SRC).toContain('data-testid="permission-mode-switch"');
    expect(SETTINGS_SRC).toContain('data-testid="permission-readonly-switch"');
  });

  it('放手程度可在页面切换，与对话面板同源接口', async () => {
    renderSettings();
    await waitFor(() => expect(screen.getByTestId('permission-mode-switch')).toBeTruthy());
    fireEvent.click(screen.getByText('先问我'));
    await waitFor(() => {
      const hit = (mockPost.mock.calls as unknown as Array<[string, any]>).some(
        ([url, payload]) => url === '/settings/ai-write-permission' && payload?.mode === 'workspace_write',
      );
      expect(hit).toBe(true);
    });
  });

  it('永久允许工具可撤销', async () => {
    modeData = { mode: 'full', allowed_tools: ['save_chapter_content'] };
    renderSettings();
    await waitFor(() => expect(screen.getByTestId('revoke-allowed-tool-save_chapter_content')).toBeTruthy());
    fireEvent.click(screen.getByTestId('revoke-allowed-tool-save_chapter_content'));
    await screen.findByText(/撤销「save_chapter_content」的永久允许/);
    const confirms = screen.getAllByRole('button', { name: /撤\s*销/ });
    fireEvent.click(confirms[confirms.length - 1]);
    await waitFor(() => {
      const hit = (mockPost.mock.calls as unknown as Array<[string, any]>).some(
        ([url, payload]) => url === '/settings/ai-write-permission/revoke-tool' && payload?.tool === 'save_chapter_content',
      );
      expect(hit).toBe(true);
    });
  });

  it('高级区外部操控三开关都在，文案明示临时/总是与关=撤销', async () => {
    renderSettings();
    await waitFor(() => expect(screen.getByTestId('capability-switch-computer_use')).toBeTruthy());
    expect(screen.getByTestId('capability-switch-browser_control')).toBeTruthy();
    expect(screen.getByTestId('capability-switch-app_launch')).toBeTruthy();
    expect(screen.getByText(/临时允许/)).toBeTruthy();
    expect(screen.getByText(/撤销总是允许/)).toBeTruthy();
  });
});
