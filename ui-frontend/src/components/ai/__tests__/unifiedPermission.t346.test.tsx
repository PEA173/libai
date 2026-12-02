/**
 * @vitest-environment jsdom
 *
 * T-346：权限合并成**一个**控件 / 一个真源 / 四档。
 *
 *   a. 面板上权限控件只有 1 个（旧的三档选择器文件已删、不再被引用）
 *   b. 四档全部出现在同一个菜单里，且顺序 = 由窄到宽
 *   c. 旧值迁移：read_only / confirm / auto / workspace 都要映射到四档
 *   f. 设置页里没有第二个权限开关
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { readFileSync, existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { App as AntApp } from 'antd';

import {
  PERMISSION_TIER_ORDER,
  PERMISSION_TIER_LABELS,
  normalizePermissionTier,
  permissionTierLabel,
} from '../../../design-system/copy/plainCopy';

const mockPost = vi.fn(async () => ({ data: { code: 0, success: true, data: {} } }));
let modeData: Record<string, any> = {};

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async (url: string) => {
      if (String(url).includes('write-permission')) return modeData;
      return { data: { data: {} } };
    }),
    post: (...args: any[]) => mockPost(...(args as [])),
  },
}));

import { AgentPermissionPicker } from '../AgentPermissionPicker';

const ASSISTANT_SRC = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.tsx'), 'utf-8');
const SETTINGS_SRC = readFileSync(resolve(__dirname, '../../../views/settings/AgentSecuritySettings.tsx'), 'utf-8');
const PANEL_DIR = resolve(__dirname, '..');

function renderPicker() {
  return render(
    <AntApp>
      <AgentPermissionPicker isDark={false} />
    </AntApp>,
  );
}

describe('T-346 唯一权限控件（四档）', () => {
  beforeEach(() => {
    cleanup();
    mockPost.mockClear();
    modeData = { data: { code: 0, success: true, data: { mode: 'workspace_write' } } };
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
  });

  afterEach(() => {
    cleanup();
  });

  // ---- a. 只有一个控件 ----
  it('a. 旧的三档选择器文件已删除，全仓不再引用', () => {
    expect(existsSync(resolve(PANEL_DIR, 'AIWritePermissionPicker.tsx'))).toBe(false);
    expect(ASSISTANT_SRC).not.toContain('AIWritePermissionPicker');
    expect(ASSISTANT_SRC.match(/<AgentPermissionPicker/g)?.length).toBe(1);
    expect(ASSISTANT_SRC.match(/import \{ AgentPermissionPicker \}/g)?.length).toBe(1);
  });

  it('a. 渲染出来只有 1 个权限触发按钮', async () => {
    renderPicker();
    await waitFor(() => expect(screen.getAllByTestId('permission-trigger').length).toBe(1));
    expect(screen.queryByTestId('ai-write-permission-trigger')).toBeNull();
  });

  // ---- b. 四档在同一个菜单里 ----
  it('b. 菜单里有且只有四档，顺序由窄到宽', async () => {
    renderPicker();
    const trigger = await screen.findByTestId('permission-trigger');
    fireEvent.click(trigger);
    await waitFor(() => expect(screen.getByTestId('permission-menu')).toBeTruthy());
    for (const tier of PERMISSION_TIER_ORDER) {
      expect(screen.getByTestId('permission-tier-' + tier)).toBeTruthy();
      expect(screen.getAllByText(PERMISSION_TIER_LABELS[tier]).length).toBeGreaterThan(0);
    }
    expect(screen.getAllByRole('menuitemradio').length).toBe(4);
  });

  it('b. 每档都有一句说明（中性、不出现内部术语）', async () => {
    renderPicker();
    fireEvent.click(await screen.findByTestId('permission-trigger'));
    await waitFor(() => expect(screen.getByTestId('permission-menu')).toBeTruthy());
    const menu = screen.getByTestId('permission-menu').textContent || '';
    expect(menu).toContain('只能查看与检索');
    expect(menu).toContain('每次改动前先问你');
    expect(menu).toContain('每次都有记录');
    expect(menu).toContain('执行前会再次确认');
    for (const banned of ['access_mode', 'mutation_gate', 'T-346', 'allow_terminal']) {
      expect(menu).not.toContain(banned);
    }
  });

  it('b. 当前档位就在触发按钮上（不用点开才知道）', async () => {
    modeData = { data: { code: 0, success: true, data: { mode: 'auto' } } };
    renderPicker();
    await waitFor(() => expect(screen.getByTestId('permission-current-label').textContent).toBe('自动执行'));
  });

  // ---- c. 旧值迁移 ----
  it('c. 旧三档 / 旧四档字面量都映射到同一批四档（参数化）', () => {
    const cases: Array<[string, string]> = [
      ['read_only', 'read_only'],
      ['confirm', 'workspace_write'],
      ['auto', 'auto'],
      ['workspace', 'workspace_write'],
      ['workspace_write', 'workspace_write'],
      ['full', 'full'],
      ['READ_ONLY', 'read_only'],
      ['', 'workspace_write'],
      ['不认识的值', 'workspace_write'],
    ];
    for (const [input, expected] of cases) {
      expect(normalizePermissionTier(input)).toBe(expected);
    }
    expect(permissionTierLabel('confirm')).toBe('工作区内修改');
    expect(permissionTierLabel('auto')).toBe('自动执行');
  });

  // ---- 写入口只有一个 ----
  it('切换档位只发一个请求，打到唯一的写端点', async () => {
    renderPicker();
    fireEvent.click(await screen.findByTestId('permission-trigger'));
    await waitFor(() => expect(screen.getByTestId('permission-tier-auto')).toBeTruthy());
    fireEvent.click(screen.getByTestId('permission-tier-auto'));
    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
    const [url, payload] = mockPost.mock.calls[0] as unknown as [string, any];
    expect(url).toBe('/settings/ai-write-permission');
    expect(payload).toEqual({ mode: 'auto' });
  });

  // ---- f. 设置页没有第二个开关 ----
  it('f. 设置页不再出现权限档单选，仅只读回显', () => {
    expect(SETTINGS_SRC).not.toContain('ACCESS_MODE_OPTIONS');
    expect(SETTINGS_SRC).not.toContain('handleSelectAccessMode');
    expect(SETTINGS_SRC).toContain('permission-tier-readonly');
  });
});
