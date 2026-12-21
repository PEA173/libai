// @vitest-environment jsdom
/**
 * careless P1-13 回归：plugins 已装行徽章去重 / 空 pill 不渲染 /
 * 正文只留一处 / 已装列表先于未装的内置分区。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const nativeStatusMock = vi.fn();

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

const PAYLOAD = {
  code: 0,
  message: 'success',
  data: {
    installed: [{
      id: 'slot-probe', name: 'slot-probe', displayName: 'slot-probe 四槽位探针', version: '1.0.1',
      description: '验证导航/编辑器/孵化/命令四槽位与上下文', kind: 'package',
      // 历史数据来源是占位符：不许渲染成空 pill
      sourceType: '—', sourceRef: '', installPath: 'data/plugins/slot-probe',
      enabled: true, experimental: false, status: 'active', lastError: '',
      capabilities: ['micro_app:slot-probe'], createdAt: 0, updatedAt: 0,
      manifest: {
        microWorkbenchSlug: 'slot-probe',
        slots: ['nav_page', 'editor_panel', 'incubation_widget', 'command'],
      },
    }],
    builtins: [],
    stats: { total: 1, enabled: 1, error: 0, byKind: { package: 1 } },
  },
};

beforeEach(() => {
  listMock.mockReset().mockResolvedValue(PAYLOAD);
  nativeStatusMock.mockReset().mockResolvedValue({
    code: 0, message: 'success', data: { enabled: false },
  });
});

describe('careless P1-13 plugins 已装行', () => {
  it('徽章合并去重、无空 pill、正文不三重复述', async () => {
    render(
      <MemoryRouter>
        <AntApp>
          <Plugins />
        </AntApp>
      </MemoryRouter>,
    );
    const name = await screen.findByTestId('plugin-package-slot-probe');
    const row = name.closest('.ds-plugin-row') as HTMLElement;
    expect(row).toBeTruthy();
    // 只留 范围 + 版本 + 一个合并出现位置 pill
    expect(screen.getByText('自带界面')).toBeInTheDocument();
    expect(screen.getByText('1.0.1')).toBeInTheDocument();
    expect(screen.getByText('出现位置：导航独立页、编辑器扩展、孵化小部件、命令面板')).toBeInTheDocument();
    expect(screen.queryByText('普通包')).not.toBeInTheDocument();
    expect(screen.queryByText('导航独立页')).not.toBeInTheDocument();
    // 空/占位 pill 不渲染：行内没有任何只含「—」的标签
    const tagTexts = Array.from(row.querySelectorAll('.ant-tag')).map((t) => (t.textContent || '').trim());
    expect(tagTexts).toHaveLength(3);
    expect(tagTexts).not.toContain('—');
    expect(tagTexts.every((t) => t.length > 0)).toBe(true);
    // 正文只留描述一处：reason 复述与「已启用 N 项能力」不再出现
    expect(screen.getByText('验证导航/编辑器/孵化/命令四槽位与上下文')).toBeInTheDocument();
    expect(screen.queryByText(/微插件界面已按安装位置出现/)).not.toBeInTheDocument();
    expect(screen.queryByText(/已启用 1 项能力/)).not.toBeInTheDocument();
  });

  it('已装列表先于内置（可能未装）分区', async () => {
    render(
      <MemoryRouter>
        <AntApp>
          <Plugins />
        </AntApp>
      </MemoryRouter>,
    );
    const installedHead = await screen.findByText('已安装插件');
    const builtinHead = await screen.findByText('内置插件');
    // DOCUMENT_POSITION_FOLLOWING = 4：builtin 在 installed 之后
    expect(installedHead.compareDocumentPosition(builtinHead) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
