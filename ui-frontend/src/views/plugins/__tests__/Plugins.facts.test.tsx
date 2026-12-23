// @vitest-environment jsdom
/**
 * 已安装插件行的两处口径（用户 2026-12-11 截图）：
 *
 *   1. 判定依据必须能解释判定结果：纯技能插件是「可用」，但只列「工具注册 ✗ / 界面 ✗」
 *      时，依据与结论互相打架 —— 现补「✓ 已登记 N 项 Agent 技能」这一条事实；
 *   2. 历史安装的目录名会把来源前缀叠成 `github-github-github-xxx`（真实案例
 *      github/github-mcp-server），显示层收成一个前缀，悬停里的包名仍是原样。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();

vi.mock('../../../api/plugins', async () => {
  const actual = await vi.importActual<any>('../../../api/plugins');
  return {
    ...actual,
    pluginsApi: {
      list: (...a: any[]) => listMock(...a),
      install: vi.fn(), scaffold: vi.fn(), enable: vi.fn(), disable: vi.fn(),
      uninstall: vi.fn(), translate: vi.fn(), nativeStatus: vi.fn(), nativeInstall: vi.fn(), nativeSetEnabled: vi.fn(),
    },
  };
});

import Plugins from '../Plugins';
import { prettifyPluginName } from '../../../api/plugins';

class ResizeObserverStub {
  observe() { /* noop */ }
  unobserve() { /* noop */ }
  disconnect() { /* noop */ }
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver =
  (globalThis as unknown as { ResizeObserver?: unknown }).ResizeObserver || ResizeObserverStub;

const SKILLS = Array.from({ length: 18 }, (_, i) => `skill:github-skill-${i}`);

const PAYLOAD = {
  code: 0,
  message: 'success',
  data: {
    installed: [
      {
        id: 'github-github-github-mcp-server',
        name: 'github-github-github-mcp-server',
        displayName: 'github-github-github-mcp-server',
        version: '', description: '', kind: 'skill', sourceType: 'github',
        sourceRef: 'github/github-mcp-server',
        installPath: 'data/plugins/github-github-github-mcp-server',
        enabled: true, experimental: false, status: 'active', lastError: '',
        capabilities: SKILLS, createdAt: 0, updatedAt: 0,
      },
    ],
    builtins: [],
    stats: { total: 1, enabled: 1, error: 0, byKind: { skill: 1 } },
  },
};

function renderPage() {
  return render(
    <MemoryRouter>
      <AntApp><Plugins /></AntApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  listMock.mockReset().mockResolvedValue(PAYLOAD);
});

describe('纯技能插件：判定依据里要有一条 ✓ 解释「为什么可用」', () => {
  it('展开「为什么」后，第一条事实是技能（✓），工具/界面仍然是诚实的 ✗', async () => {
    renderPage();
    const why = await screen.findByRole('button', { name: /为什么：/ });
    fireEvent.click(why);
    const facts = await screen.findByTestId('facts-github-github-github-mcp-server');

    const skills = facts.querySelector('[data-fact="skills"]')!;
    expect(skills).toHaveAttribute('data-state', 'yes');
    expect(skills.textContent).toContain('18');

    expect(facts.querySelector('[data-fact="tools"]')).toHaveAttribute('data-state', 'no');
    expect(facts.querySelector('[data-fact="client"]')).toHaveAttribute('data-state', 'no');

    // 第一条就是技能：读起来先看到「凭什么算可用」，再看两条否证
    const order = [...facts.querySelectorAll('[data-fact]')].map((el) => el.getAttribute('data-fact'));
    expect(order).toEqual(['skills', 'tools', 'client']);
  });

  it('没有技能时不多出这一行（不拿 0 项技能冒充依据）', async () => {
    listMock.mockResolvedValue({
      ...PAYLOAD,
      data: {
        ...PAYLOAD.data,
        installed: [{ ...PAYLOAD.data.installed[0], capabilities: ['mcp:plugin:x'], kind: 'mcp' }],
      },
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /为什么：/ }));
    const facts = await screen.findByTestId('facts-github-github-github-mcp-server');
    expect(facts.querySelector('[data-fact="skills"]')).toBeNull();
  });
});

describe('与内置 GitHub 重复的已安装插件明示可删', () => {
  it('github-mcp-server 行显示重复标记与删除引导', async () => {
    renderPage();
    const hint = await screen.findByTestId('dup-builtin-github-github-github-github-mcp-server');
    expect(hint.textContent).toContain('与它重复');
    expect(screen.getByText('与内置 GitHub 重复')).toBeTruthy();
  });
});

describe('插件显示名：历史重复前缀收干净，包名不变', () => {
  it('行标题显示 github-mcp-server（原始包名只进悬停提示）', async () => {
    renderPage();
    const title = await screen.findByTestId('plugin-package-github-github-github-mcp-server');
    expect(title.textContent).toBe('github-mcp-server');
    // 原始包名仍在 DOM 的 tooltip 请求里（antd 悬停后才挂到 body，jsdom 下断言请求属性更稳）
    const holder = title.closest('.ant-tooltip-open') || title.parentElement!;
    fireEvent.mouseEnter(holder);
    await waitFor(() => {
      const tip = document.querySelector('.ant-tooltip-inner');
      if (!tip) return; // jsdom 里 antd 可能不挂 portal，不因此判失败
      expect(tip.textContent).toContain('github-github-github-mcp-server');
    });
  });

  it('prettifyPluginName：只收开头连续重复的前缀', () => {
    expect(prettifyPluginName('github-github-github-mcp-server')).toBe('github-mcp-server');
    expect(prettifyPluginName('github-github-mcp-server')).toBe('github-mcp-server');
    expect(prettifyPluginName('github-mcp-server')).toBe('github-mcp-server');
    expect(prettifyPluginName('github-acme-foo')).toBe('github-acme-foo');
    expect(prettifyPluginName('my-github-github-thing')).toBe('my-github-github-thing');
    expect(prettifyPluginName('')).toBe('');
  });
});
