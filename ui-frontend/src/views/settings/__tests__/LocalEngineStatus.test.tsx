// @vitest-environment jsdom
/**
 * T-185 本地推理引擎：界面字段与文案的**来源**验收。
 *
 * 钉死两件事：
 * 1. 卡片上的端口、状态、引擎文件来源、诊断里的路径，全部来自
 *    GET /api/ollama/engines 的快照（改后端返回什么，界面就跟着变），不是前端写死；
 * 2. 引擎文件缺失时，「未就绪」的失败文案是中性人话：不出现路径、端口、异常名，
 *    也绝不把缺失当成可用。
 *
 * 说明：端口是引擎的配置事实（卡片上一直展示），这里的「中性」断言只针对**失败提示文案**
 * （Alert 容器内文本 + 后端 error 字段），那是给用户看的解释。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';
import type { EngineInfo, LocalEngineSnapshot } from '../../../api/localEngine';

const mockFetchSnapshot = vi.fn();

vi.mock('../../../api/localEngine', async () => {
  const actual = await vi.importActual<any>('../../../api/localEngine');
  return {
    ...actual,
    fetchLocalEngineSnapshot: () => mockFetchSnapshot(),
    startOllamaEngine: vi.fn(),
    unloadOllamaModel: vi.fn(),
    runEngineBenchmark: vi.fn(),
  };
});

// eslint-disable-next-line import/first
import { LocalEngine } from '../LocalEngine';

(window as any).matchMedia = (query: string) => ({
  matches: false, media: query, onchange: null,
  addListener: vi.fn(), removeListener: vi.fn(),
  addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
});
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const makeEngine = (over: Partial<EngineInfo> = {}): EngineInfo => ({
  name: 'ollama',
  label: 'Ollama',
  running: false,
  port: 11434,
  host: '127.0.0.1',
  baseUrl: 'http://127.0.0.1:11434',
  pid: null,
  processName: '',
  uptimeSeconds: null,
  binaryPresent: true,
  binaryPath: 'G:/app/backend/bin/ollama.exe',
  binarySource: 'embedded',
  model: null,
  loadedModels: [],
  installedModels: [],
  portOpen: false,
  error: null,
  engineState: 'not_listening',
  listenerIsEngine: null,
  probeAttempts: 0,
  runtimeState: null,
  gpuLayers: null,
  flashAttn: 'unknown',
  lastBenchmark: null,
  accel: null,
  ...over,
});

const makeSnapshot = (ollama: Partial<EngineInfo> = {}): LocalEngineSnapshot => ({
  generatedAt: '2026-01-01T00:00:00',
  engines: [makeEngine({ name: 'llama_server', label: 'llama-server', port: 8080, baseUrl: 'http://127.0.0.1:8080' }), makeEngine(ollama)],
  active: { activeModel: null, provider: null, engine: null },
  vram: {
    gpuName: '', totalVramGb: 0, usedVramGb: 0, freeVramGb: 0, effectiveFreeVramGb: 0,
    level: 'unknown', text: '', hasGpu: false, modelName: '', inferenceMode: 'idle',
  },
  recommendations: [],
  downloadedModels: [],
  hasDownloadedModels: false,
  modelsScan: {
    ggufCount: 0, ollamaModelsDir: '', ollamaModelsDirInAppDir: true,
    ollamaModelsFromTags: 0, ollamaModelsFromFiles: 0,
    ollamaTagsOk: false, listAuthoritative: true,
  },
  ollamaPerf: { kvCacheType: 'q8_0', flashAttentionEnabled: false, flashAttentionSupported: false },
  warnings: [],
});

const renderPage = () => render(<App><LocalEngine /></App>);

beforeEach(() => {
  vi.clearAllMocks();
});

describe('卡片字段来自后端快照（不是前端写死）', () => {
  it('端口与「用的哪一份」跟着后端变', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot({ port: 11555, baseUrl: 'http://127.0.0.1:11555', binarySource: 'system' }));
    renderPage();

    await waitFor(() => expect(screen.getByText('端口 11555')).toBeInTheDocument());
    expect(screen.getByText('使用系统已安装的引擎')).toBeInTheDocument();
    expect(screen.queryByText('端口 11434')).not.toBeInTheDocument();
  });

  it('后端换成内置那份 → 界面从不提「系统已安装」', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot({ port: 22434, baseUrl: 'http://127.0.0.1:22434', binarySource: 'embedded' }));
    renderPage();

    await waitFor(() => expect(screen.getByText('端口 22434')).toBeInTheDocument());
    // 两套运行时都是内置那份（每张卡一条）
    expect(screen.getAllByText('内置引擎在位')).toHaveLength(2);
    expect(screen.queryByText('使用系统已安装的引擎')).not.toBeInTheDocument();
  });

  it('引擎文件路径只在「诊断信息」里、且原样取自后端', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot({ binaryPath: 'D:/somewhere/bin/ollama.exe' }));
    renderPage();

    await waitFor(() => expect(screen.getAllByText('诊断信息').length).toBeGreaterThan(0));
    // 折叠状态下不渲染诊断内容
    expect(screen.queryByText(/D:\/somewhere\/bin\/ollama\.exe/)).not.toBeInTheDocument();

    // 第二张卡是 ollama（第一张是 llama-server）
    await userEvent.click(screen.getAllByText('诊断信息')[1]);
    await waitFor(() =>
      expect(screen.getByText(/D:\/somewhere\/bin\/ollama\.exe/)).toBeInTheDocument(),
    );
  });

  it('运行状态来自 engine_state：ready → 运行中灯与标签', async () => {
    mockFetchSnapshot.mockResolvedValue(makeSnapshot({ running: true, engineState: 'ready', pid: 987, processName: 'ollama.exe' }));
    renderPage();

    await waitFor(() => expect(screen.getByText('运行中')).toBeInTheDocument());
    expect(screen.getByText('PID 987')).toBeInTheDocument();
  });
});

describe('引擎文件缺失：中性文案，不假装可用', () => {
  it('失败文案不含路径/端口/异常名，且不给「拉起引擎」按钮', async () => {
    mockFetchSnapshot.mockResolvedValue(
      makeSnapshot({
        binaryPresent: false,
        binarySource: 'missing',
        binaryPath: 'G:/app/backend/bin/ollama.exe',
        error: '本地推理引擎未就绪，请稍后再试',
        errorCode: 'engine_missing',
      } as any),
    );
    renderPage();

    await waitFor(() => expect(screen.getAllByText('引擎文件缺失').length).toBeGreaterThan(0));

    // 失败提示：只认 Alert 容器内的文本
    const alerts = screen.getAllByRole('alert');
    const failureText = alerts.map((node) => node.textContent || '').join('\u000a');
    expect(failureText).toContain('这套引擎现在用不了');
    expect(failureText).not.toMatch(/[A-Za-z]:[\\/]/u); // 没有盘符路径
    expect(failureText).not.toContain('ollama.exe');
    expect(failureText).not.toContain('11434'); // 没有端口
    expect(failureText).not.toContain('binary_source'); // 没有内部字段名

    // 不能假装可用：缺失时不给拉起按钮
    expect(screen.queryByRole('button', { name: /拉起引擎/ })).not.toBeInTheDocument();
  });
});
