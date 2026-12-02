// @vitest-environment jsdom
/**
 * T-181 助手模式：三种模式 + 真实工具数量；可切换；能力没打通的模式不上屏为可选；
 * 切换后新建/续聊的请求里带的是新模式。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntApp } from 'antd';

const listModesMock = vi.fn();
const setModeMock = vi.fn();

vi.mock('../../../api/assistantHub', () => ({
  assistantHubApi: {
    listModes: (...a: any[]) => listModesMock(...a),
    setCurrentMode: (...a: any[]) => setModeMock(...a),
  },
}));

import { AssistantModeSettings } from '../AssistantModeSettings';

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

const STORAGE = {
  dbPath: 'G:/lzh/backend/data/app.db',
  dataDir: 'G:/lzh/backend/data',
  sessionsTable: 'assistant_chat_sessions',
  kernelRoot: 'G:/lzh/data/dsh-home/sessions',
  kernelRootExists: true,
};

const MODES = [
  {
    id: 'minimal', name: '精简', description: '只读查阅：核设定、查资料、问答润色，动不到任何文件。',
    toolScope: 'read_only', toolCount: 5, available: true, selected: false, chatDefaults: {},
  },
  {
    id: 'standard', name: '标准', description: '日常创作：读写当前作品，需要资料时自动联网检索。',
    toolScope: 'workspace_write', toolCount: 16, available: true, selected: true, chatDefaults: {},
  },
  {
    id: 'custom', name: '定制模式', description: '完全工具面：跨目录整理素材、批量改文件时使用。',
    toolScope: 'full', toolCount: 20, available: true, selected: false, chatDefaults: {},
  },
];

function renderSection() {
  return render(
    <AntApp>
      <AssistantModeSettings />
    </AntApp>,
  );
}

beforeEach(() => {
  listModesMock.mockReset();
  setModeMock.mockReset();
  listModesMock.mockResolvedValue({ modes: MODES, current: 'standard', storage: STORAGE });
});

describe('f. 列出三种模式 + 工具数量 + 可切换', () => {
  it('标准 / 定制模式 / 精简三种模式都在，各带真实工具数量与一句话说明', async () => {
    renderSection();
    expect(await screen.findByTestId('mode-row-standard')).toBeInTheDocument();
    expect(screen.getByTestId('mode-row-minimal')).toBeInTheDocument();
    expect(screen.getByTestId('mode-row-custom')).toBeInTheDocument();
    expect(screen.getByTestId('mode-tools-minimal')).toHaveTextContent('工具 5 项');
    expect(screen.getByTestId('mode-tools-standard')).toHaveTextContent('工具 16 项');
    expect(screen.getByTestId('mode-tools-custom')).toHaveTextContent('工具 20 项');
    expect(screen.getByText('只读查阅：核设定、查资料、问答润色，动不到任何文件。')).toBeInTheDocument();
    // 当前模式一眼看得出
    expect(screen.getByTestId('mode-current')).toHaveTextContent('标准');
  });

  it('切换后当前模式变了，切换请求里带的就是新模式', async () => {
    setModeMock.mockResolvedValue({
      modes: MODES.map((m) => ({ ...m, selected: m.id === 'minimal' })),
      current: 'minimal',
      storage: STORAGE,
    });
    renderSection();
    await screen.findByTestId('mode-row-minimal');
    fireEvent.click(screen.getByTestId('mode-select-minimal'));
    await waitFor(() => expect(setModeMock).toHaveBeenCalledWith('minimal'));
    await waitFor(() => expect(screen.getByTestId('mode-current')).toHaveTextContent('精简'));
  });

  it('切换失败只说「没能切换」，不回显内部原因', async () => {
    setModeMock.mockRejectedValue(new Error('409 这个模式暂时不可用'));
    renderSection();
    await screen.findByTestId('mode-row-minimal');
    fireEvent.click(screen.getByTestId('mode-select-minimal'));
    await waitFor(() => expect(screen.getByTestId('mode-current')).toHaveTextContent('标准'));
    expect(screen.queryByText(/409/)).not.toBeInTheDocument();
  });
});

describe('g. 能用的才展示：不可用模式整块不渲染', () => {
  it('若后端返回了 available=false 的模式，整块不渲染，不显示灰掉的「暂不可用」卡片', async () => {
    listModesMock.mockResolvedValue({
      modes: [
        ...MODES.slice(0, 2),
        { ...MODES[2], available: false },
      ],
      current: 'standard',
      storage: STORAGE,
    });
    renderSection();
    await screen.findByTestId('mode-row-standard');
    expect(screen.queryByTestId('mode-row-custom')).not.toBeInTheDocument();
    expect(screen.queryByText('暂不可用')).not.toBeInTheDocument();
  });
});
