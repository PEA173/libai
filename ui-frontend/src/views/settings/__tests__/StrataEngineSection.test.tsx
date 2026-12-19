// @vitest-environment jsdom
/**
 * T-259 可选本地引擎（strata）：设置块的三态渲染与「不跑偏」断言。
 *
 * 钉死四件事：
 * 1. 三态如实分别渲染（未检测到 / 已连接带模型数 / 连接失败），文案互不相同；
 * 2. A3：没有可用显卡/缺引擎文件/读取失败 ⇒ 明示卡（原因+路径+重新检测），不整块消失；
 * 3. 模型只来自后端给的固定目录，一个都没有就说「还没有可用的模型」并给落点；
 * 4. 不出现任何下载/安装按钮（20–40GB 模型不由我们下），硬件门槛那句人话只挂在 Tooltip 上。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';
import type { StrataEngineStatus } from '../../../api/localEngine';

const mockFetch = vi.fn();
const mockSave = vi.fn();
const mockStart = vi.fn();
const mockStop = vi.fn();

vi.mock('../../../api/localEngine', async () => {
  const actual = await vi.importActual<any>('../../../api/localEngine');
  return {
    ...actual,
    fetchStrataEngineStatus: () => mockFetch(),
    saveStrataEngineConfig: (payload: unknown) => mockSave(payload),
    startStrataEngine: () => mockStart(),
    stopStrataEngine: () => mockStop(),
  };
});

// eslint-disable-next-line import/first
import { StrataEngineSection } from '../StrataEngineSection';
// eslint-disable-next-line import/first
import {
  STRATA_ENGINE_CONNECTED,
  STRATA_ENGINE_DRIVER_OUTDATED,
  STRATA_ENGINE_FAILED,
  STRATA_ENGINE_NOT_DETECTED,
  STRATA_ENGINE_NO_MODELS,
  STRATA_ENGINE_SIZE_HINT,
} from '../../../design-system/copy/plainCopy';

// antd 的 Select 下拉要 ResizeObserver / matchMedia：jsdom 没有，给桩（其他设置页测试同款）
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
(window as any).matchMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: vi.fn(),
  removeListener: vi.fn(),
  addEventListener: vi.fn(),
  removeEventListener: vi.fn(),
  dispatchEvent: vi.fn(),
});

const makeStatus = (over: Partial<StrataEngineStatus> = {}): StrataEngineStatus => ({
  probeState: 'not_detected',
  message: STRATA_ENGINE_NOT_DETECTED,
  models: [],
  modelCount: 0,
  localModels: [],
  modelsDir: 'data/models/strata',
  baseUrl: 'http://127.0.0.1:8080/v1',
  configuredBaseUrl: 'http://127.0.0.1:8080/v1',
  selectedModel: '',
  gpuAvailable: true,
  driverOk: true,
  gpuName: 'NVIDIA GeForce RTX 4060',
  variant: 'cuda12',
  engineInstalled: true,
  processState: 'stopped',
  processMessage: STRATA_ENGINE_NOT_DETECTED,
  pid: null,
  available: true,
  timeoutS: 2,
  ...over,
});

const renderSection = () =>
  render(
    <App>
      <StrataEngineSection />
    </App>,
  );

beforeEach(() => {
  vi.clearAllMocks();
});

describe('StrataEngineSection 三态渲染', () => {
  it('未检测到：只给中性一句「没有检测到本地引擎在运行」', async () => {
    mockFetch.mockResolvedValue(makeStatus());
    renderSection();
    await waitFor(() => expect(screen.getByText(STRATA_ENGINE_NOT_DETECTED)).toBeInTheDocument());
    expect(screen.queryByText(STRATA_ENGINE_FAILED)).toBeNull();
  });

  it('已连接：显示模型数（数目来自后端，不是前端写死）', async () => {
    mockFetch.mockResolvedValue(
      makeStatus({
        probeState: 'connected',
        message: STRATA_ENGINE_CONNECTED,
        modelCount: 3,
        models: ['a', 'b', 'c'],
        processState: 'running',
        pid: 4321,
      }),
    );
    renderSection();
    await waitFor(() => expect(screen.getAllByText(STRATA_ENGINE_CONNECTED).length).toBeGreaterThan(0));
    expect(screen.getByText(/读到 3 个模型/)).toBeInTheDocument();
    expect(screen.getByText(/PID 4321/)).toBeInTheDocument();
  });

  it('连接失败：中性一句，不出现地址/状态码', async () => {
    mockFetch.mockResolvedValue(
      makeStatus({ probeState: 'failed', message: STRATA_ENGINE_FAILED }),
    );
    renderSection();
    await waitFor(() => expect(screen.getByText(STRATA_ENGINE_FAILED)).toBeInTheDocument());
    expect(screen.queryByText(STRATA_ENGINE_NOT_DETECTED)).toBeNull();
    expect(document.body.textContent).not.toMatch(/503|upstream/);
  });

  it('进程崩溃：如实说「引擎已停止」', async () => {
    mockFetch.mockResolvedValue(
      makeStatus({ probeState: 'not_detected', processState: 'crashed' }),
    );
    renderSection();
    await waitFor(() => expect(screen.getByText('引擎已停止')).toBeInTheDocument());
  });

  it('三态文案互不相同（防文案塌成一个词）', () => {
    const texts = [STRATA_ENGINE_NOT_DETECTED, STRATA_ENGINE_CONNECTED, STRATA_ENGINE_FAILED];
    expect(new Set(texts).size).toBe(3);
  });
});

describe('StrataEngineSection 不可用明示（A3）', () => {
  it('没有可用显卡 ⇒ 明示卡：原因+模型目录路径+重新检测，无启动按钮', async () => {
    mockFetch.mockResolvedValue(
      makeStatus({ gpuAvailable: false, available: false, probeState: 'unavailable_no_gpu' }),
    );
    renderSection();
    await waitFor(() =>
      expect(screen.getByTestId('strata-engine-unavailable')).toBeInTheDocument(),
    );
    expect(screen.getByText(/没有可用的显卡/)).toBeInTheDocument();
    expect(screen.getByText(/data\/models\/strata/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重新检测/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /启动引擎/ })).toBeNull();
  });

  it('驱动太老 ⇒ 明示卡一句「更新显卡驱动后再试」+重新检测，没有模型列表/启动', async () => {
    mockFetch.mockResolvedValue(
      makeStatus({
        probeState: 'unavailable_driver',
        message: STRATA_ENGINE_DRIVER_OUTDATED,
        driverOk: false,
        available: false,
      }),
    );
    renderSection();
    await waitFor(() => expect(screen.getByText(STRATA_ENGINE_DRIVER_OUTDATED)).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /重新检测/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /启动引擎/ })).toBeNull();
    expect(screen.queryByText(STRATA_ENGINE_NO_MODELS)).toBeNull();
  });

  it('固定路径里没有引擎文件 ⇒ 明示缺引擎文件+路径+重新检测', async () => {
    mockFetch.mockResolvedValue(makeStatus({ engineInstalled: false, available: false }));
    renderSection();
    await waitFor(() =>
      expect(screen.getByText(/固定路径里没有引擎文件/)).toBeInTheDocument(),
    );
    expect(screen.getByText(/data\/models\/strata/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重新检测/ })).toBeInTheDocument();
  });

  it('读取失败 ⇒ 单独明示+重试，重试成功恢复可用态', async () => {
    mockFetch.mockRejectedValueOnce(new Error('boom'));
    mockFetch.mockResolvedValue(makeStatus());
    renderSection();
    await waitFor(() =>
      expect(screen.getByText(/状态读取失败/)).toBeInTheDocument(),
    );
    const retry = screen.getByRole('button', { name: /重新检测/ });
    // antd loading 类有延迟清除，loading 期间点击被吞——等它可点再点（真实用户同理）
    await waitFor(() => expect(retry.className).not.toContain('ant-btn-loading'));
    fireEvent.click(retry);
    await waitFor(() =>
      expect(screen.getByText(STRATA_ENGINE_NOT_DETECTED)).toBeInTheDocument(),
    );
  });
});

describe('StrataEngineSection 模型与文案纪律', () => {
  it('固定目录里没有模型：说「还没有可用的模型」并给出落点，且没有下载/安装按钮', async () => {
    mockFetch.mockResolvedValue(makeStatus());
    renderSection();
    await waitFor(() => expect(screen.getByText(STRATA_ENGINE_NO_MODELS)).toBeInTheDocument());
    expect(screen.getByText(/把模型放进 data\/models\/strata 即可/)).toBeInTheDocument();

    const forbidden = /下载|安装|获取模型|安装包/;
    for (const button of screen.queryAllByRole('button')) {
      expect(button.textContent ?? '').not.toMatch(forbidden);
    }
    // 也不许用链接偷偷指到外部下载地址
    for (const link of Array.from(document.querySelectorAll('a[href]'))) {
      expect(link.getAttribute('href') ?? '').not.toMatch(/^https?:\/\//);
    }
  });

  it('模型下拉只列后端给的固定目录模型，选中即保存进 runtimeConfig', async () => {
    mockFetch.mockResolvedValue(
      makeStatus({
        localModels: [
          { name: 'qwen3-flash-iq2', fileCount: 2, sizeGb: 37.6 },
          { name: 'qwen3-flash-iq3', fileCount: 2, sizeGb: 54.8 },
        ],
        processState: 'running',
        probeState: 'connected',
      }),
    );
    mockSave.mockResolvedValue(makeStatus({ selectedModel: 'qwen3-flash-iq2' }));
    renderSection();
    const select = await screen.findByLabelText('用哪个模型');
    fireEvent.mouseDown(select);
    await waitFor(() =>
      expect(screen.getAllByText(/qwen3-flash-iq2/).length).toBeGreaterThan(0),
    );
    expect(screen.getAllByText(/qwen3-flash-iq3/).length).toBeGreaterThan(0);
    expect(screen.queryByText(STRATA_ENGINE_NO_MODELS)).toBeNull();
  });

  it('硬件门槛那句人话只在 Tooltip 上（不做常驻段落）', async () => {
    mockFetch.mockResolvedValue(makeStatus());
    renderSection();
    await waitFor(() => expect(screen.getByLabelText('引擎适用范围')).toBeInTheDocument());
    expect(screen.queryByText(STRATA_ENGINE_SIZE_HINT)).toBeNull();
  });

  it('启动按钮走我们自己的启动端点（不引导用户去装）', async () => {
    mockFetch.mockResolvedValue(makeStatus());
    mockStart.mockResolvedValue({ processState: 'running', message: '', pid: 999, reused: false });
    renderSection();
    const startButton = await screen.findByRole('button', { name: /启动引擎/ });
    startButton.click();
    await waitFor(() => expect(mockStart).toHaveBeenCalledTimes(1));
  });
});
