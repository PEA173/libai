// @vitest-environment jsdom
/**
 * 可选引擎区四态验收：未下载明示体积+一键下载 / 下载中进度 / 失败可重试 /
 * 已安装可用不给下载按钮。状态全部来自后端接口 mock，前端不写死结论。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';
import type { OptionalEngineStatus } from '../../../api/optionalEngines';

const mockFetch = vi.fn();
const mockInstall = vi.fn();

vi.mock('../../../api/optionalEngines', async () => {
  const actual = await vi.importActual<any>('../../../api/optionalEngines');
  return {
    ...actual,
    fetchOptionalEngines: () => mockFetch(),
    installOptionalEngine: (id: string) => mockInstall(id),
  };
});

// eslint-disable-next-line import/first
import { OptionalEnginesSection } from '../OptionalEnginesSection';

(window as any).matchMedia = (query: string) => ({
  matches: false, media: query, onchange: null,
  addListener: vi.fn(), removeListener: vi.fn(),
  addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
});
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const makeEngine = (over: Partial<OptionalEngineStatus> = {}): OptionalEngineStatus => ({
  id: 'ollama',
  title: '本地模型引擎（Ollama）',
  purpose: '离线跑本地大模型',
  approxSizeMb: 35,
  version: '0.30.11',
  state: 'not_installed',
  installed: false,
  available: false,
  availabilitySource: 'missing',
  installPath: 'G:/app/data/engines/ollama',
  percent: 0,
  downloadedBytes: 0,
  totalBytes: 0,
  message: '',
  error: '',
  downloadSourceConfigured: true,
  restartRequired: false,
  ...over,
});

const libreoffice = (over: Partial<OptionalEngineStatus> = {}): OptionalEngineStatus =>
  makeEngine({
    id: 'libreoffice',
    title: '文档预览引擎（LibreOffice）',
    purpose: '预览 Office 文档',
    approxSizeMb: 145,
    version: '0.2.3',
    ...over,
  });

const renderSection = () => render(
  <App>
    <OptionalEnginesSection />
  </App>,
);

describe('OptionalEnginesSection', () => {
  beforeEach(() => {
    mockFetch.mockReset();
    mockInstall.mockReset();
  });

  it('未下载：明示未下载与体积，给一键下载按钮，不假装可用', async () => {
    mockFetch.mockResolvedValue([makeEngine(), libreoffice()]);
    renderSection();
    expect(await screen.findByText('未下载 · 约 35 MB')).toBeInTheDocument();
    expect(screen.getByText('未下载 · 约 145 MB')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /一键下载安装（约 35 MB）/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /一键下载安装（约 145 MB）/ })).toBeInTheDocument();
    expect(screen.queryByText('已可用')).not.toBeInTheDocument();
  });

  it('点击一键下载调用安装接口并进入下载中', async () => {
    mockFetch.mockResolvedValue([makeEngine(), libreoffice()]);
    mockInstall.mockResolvedValue(makeEngine({ state: 'downloading', percent: 3 }));
    renderSection();
    const btn = await screen.findByRole('button', { name: /一键下载安装（约 35 MB）/ });
    await userEvent.click(btn);
    await waitFor(() => expect(mockInstall).toHaveBeenCalledWith('ollama'));
    expect(await screen.findByText(/下载中/)).toBeInTheDocument();
  });

  it('下载中：显示进度百分比与已下载体积', async () => {
    mockFetch.mockResolvedValue([
      makeEngine({
        state: 'downloading', percent: 42,
        downloadedBytes: 14 * 1024 * 1024, totalBytes: 35 * 1024 * 1024,
        message: '正在下载… 14 / 35 MB',
      }),
      libreoffice({ state: 'installed', installed: true, available: true, availabilitySource: 'downloaded' }),
    ]);
    renderSection();
    expect(await screen.findByText('下载中 42%')).toBeInTheDocument();
    expect(screen.getByText(/14\.0 MB \/ 35\.0 MB/)).toBeInTheDocument();
  });

  it('失败：明示错误并给重试按钮', async () => {
    mockFetch.mockResolvedValue([
      makeEngine({ state: 'failed', error: '下载失败：HTTP 503' }),
      libreoffice(),
    ]);
    renderSection();
    expect((await screen.findAllByText('下载失败')).length).toBeGreaterThan(0);
    expect(screen.getByText(/HTTP 503/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重试下载（约 35 MB）/ })).toBeInTheDocument();
  });

  it('已安装可用：显示已可用与热可用说明，不给下载按钮；系统版明示复用', async () => {
    mockFetch.mockResolvedValue([
      makeEngine({ state: 'installed', installed: false, available: true, availabilitySource: 'system' }),
      libreoffice({ state: 'installed', installed: true, available: true, availabilitySource: 'downloaded' }),
    ]);
    renderSection();
    expect(await screen.findAllByText('已可用')).toHaveLength(2);
    expect(screen.getByText(/已复用系统已安装的版本/)).toBeInTheDocument();
    expect(screen.getByText(/已下载并可用（无需重启梨白）/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /一键下载安装/ })).not.toBeInTheDocument();
  });
});
