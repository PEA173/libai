// @vitest-environment jsdom
/**
 * T-163 乙案（T-182 核对）：内置插件页口径
 *   · 内置能力显示「梨白内置能力 · 中文名」
 *   · 真实包名只进 tooltip（可见文本零 @deepseek-ai）
 *   · 版本号保留
 * 这里把口径钉成 DOM 断言，避免下一轮改动把它抹回去。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const hooksMock = vi.fn();
const nativeStatusMock = vi.fn();

vi.mock('../../../api/plugins', async () => {
  const actual = await vi.importActual<any>('../../../api/plugins');
  return {
    ...actual,
    pluginsApi: {
      list: (...a: any[]) => listMock(...a),
      install: vi.fn(), enable: vi.fn(), disable: vi.fn(), uninstall: vi.fn(),
      nativeStatus: (...a: any[]) => nativeStatusMock(...a),
      nativeInstall: vi.fn(), translate: vi.fn(), scaffold: vi.fn(), detect: vi.fn(),
    },
  };
});

vi.mock('../../../api/agent', () => ({
  getRegisteredHooks: (...a: any[]) => hooksMock(...a),
}));

import Plugins from '../Plugins';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() { /* noop */ }
    unobserve() { /* noop */ }
    disconnect() { /* noop */ }
  };
}

/** 真包名是厂商包，显示名是中文：可见文本只能出现中文名，包名只进 tooltip */
const REC_VENDOR = {
  id: 'dsh-base',
  name: '@deepseek-ai/dsh-base',
  displayName: '基础能力包',
  version: '1.4.2',
  description: '内置基础能力。',
  kind: 'mcp' as const,
  sourceType: 'npm' as const,
  sourceRef: '@deepseek-ai/dsh-base',
  installPath: 'data/plugins/dsh-base',
  manifest: { id: 'dsh-base', name: '@deepseek-ai/dsh-base', kind: 'mcp' as const },
  enabled: true,
  experimental: false,
  status: 'active',
  lastError: '',
  capabilities: ['mcp:base'],
  createdAt: 0,
  updatedAt: 0,
};

const PAYLOAD = {
  code: 0,
  message: 'success',
  data: {
    installed: [REC_VENDOR],
    builtins: [
      { id: 'builtin.web_search', name: '网页搜索', icon: 'globe', description: '设置联网搜索提供方。', route: '/settings?tab=general', experimental: false, configurable: true },
      { id: 'builtin.memory', name: '记忆胶囊', icon: 'brain', description: '跨会话情节记忆。', route: '', experimental: true, configurable: false, hint: '在全局 AI 助手输入栏开启' },
    ],
    stats: { total: 1, enabled: 1, error: 0, byKind: { package: 1 } },
    spawnPolicy: { policy: 'full', allowed: true },
  },
};

function renderPage(mutate?: (p: any) => void) {
  const payload = JSON.parse(JSON.stringify(PAYLOAD));
  if (mutate) mutate(payload);
  listMock.mockReset().mockResolvedValue(payload);
  return render(
    <MemoryRouter>
      <AntApp>
        <Plugins />
      </AntApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  hooksMock.mockReset().mockResolvedValue({ hooks: [], total: 0 });
  nativeStatusMock.mockReset().mockResolvedValue({ code: 0, message: 'success', data: { enabled: false, dependencies: [], bundles: [] } });
});

describe('T-163 乙案：内置能力 = 「梨白内置能力 · 中文名」', () => {
  it('e. 内置能力行标题就是乙案口径（DOM 断言）', async () => {
    renderPage();
    const web = await screen.findByTestId('builtin-name-builtin.web_search');
    expect(web).toHaveTextContent('梨白内置能力 · 网页搜索');
    expect(web.textContent).toMatch(/^梨白内置能力 · 网页搜索$/);
    const mem = await screen.findByTestId('builtin-name-builtin.memory');
    expect(mem.textContent).toMatch(/^梨白内置能力 · 记忆胶囊$/);
    // 分组标题与行内口径一致
    expect(screen.getByText('梨白内置能力')).toBeInTheDocument();
  });

  it('e3. 无配置入口的内置能力不再占行（纯说明行删掉）', async () => {
    renderPage((p) => {
      p.data.builtins.push({
        id: 'builtin.memory_plain', name: '记忆胶囊', icon: 'brain',
        description: '跨会话情节记忆。', route: '', experimental: false,
        configurable: false, hint: '在 AI 助手顶部「记忆胶囊」入口中直接使用',
      });
    });
    await screen.findByTestId('builtin-name-builtin.web_search');
    // route 为空 = 没有独立设置页 → 不占列表
    expect(screen.queryByTestId('builtin-name-builtin.memory_plain')).toBeNull();
    // 那句「在某入口直接用」也不再出现（否则行删了、话还悬着）
    expect(document.body.textContent || '').not.toContain('「记忆胶囊」入口中直接使用');
  });

  it('e2. 内置能力行里不出现内部标识（builtin.xxx 只进 tooltip）', async () => {    renderPage();
    await screen.findByTestId('builtin-name-builtin.web_search');
    expect(document.body.textContent || '').not.toContain('builtin.web_search');
  });

  it('d. 可见文本零厂商包名，但 tooltip 里能查到真包名', async () => {
    renderPage();
    const row = await screen.findByTestId('plugin-package-dsh-base');
    // 可见文本 = 中文显示名
    expect(row.textContent).toBe('基础能力包');
    expect(document.body.textContent || '').not.toContain('@deepseek-ai');
    // tooltip = 真包名 + 来源
    fireEvent.mouseEnter(row);
    await waitFor(() => {
      const tip = screen.getByRole('tooltip');
      expect(tip).toHaveTextContent('包名：@deepseek-ai/dsh-base');
      expect(tip).toHaveTextContent('来源：@deepseek-ai/dsh-base');
    });
  });

  it('d2. 内置能力的 tooltip 里是能力标识（内置子系统没有 npm 包名，不编造）', async () => {
    renderPage();
    const web = await screen.findByTestId('builtin-name-builtin.web_search');
    fireEvent.mouseEnter(web);
    await waitFor(() => expect(screen.getByRole('tooltip')).toHaveTextContent('能力标识：builtin.web_search'));
  });

  it('版本号保留：已装插件仍显示版本标签', async () => {
    renderPage();
    await screen.findByTestId('plugin-package-dsh-base');
    expect(screen.getByText('1.4.2')).toBeInTheDocument();
  });
});
