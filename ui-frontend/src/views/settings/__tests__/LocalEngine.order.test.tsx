// @vitest-environment jsdom
/**
 * 本地推理引擎页的**分区顺序**（2026-12-11 用户要求「优化功能的顺序位置」）。
 *
 * 顺序不是审美问题，是动作顺序：先确认机器能不能跑 → 再看引擎在不在 →
 * 然后选模型、看已下载文件、管目录 → 最后才是「网上还有没有别的」。
 * 从前硬件检测 / 推荐 / 文件管理 / 全网检索散在「模型配置」里，用户得在两页之间来回跳。
 *
 * 这里只钉一件事：这几个分区按上面的顺序出现（用文本在 DOM 里的先后位置判断），
 * 具体内容与行为由各自组件的测试负责。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';
import type { LocalEngineSnapshot } from '../../../api/localEngine';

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

const getMock = vi.fn(async (url?: string, _config?: unknown) => {
  if (String(url).includes('/health/local-model-recs')) {
    return {
      success: true,
      data: {
        writing_zone: [
          { name: 'Qwen2.5-1.5B-Instruct', tag: 'Q4_K_M', size: '1.1 GB', vram_required: '1.6 GB', desc: '低延迟' },
        ],
        analysis_zone: [],
        learning_zone: [],
      },
    };
  }
  if (String(url).includes('/ollama/local-models')) {
    return {
      success: true,
      data: { models: [], total_size_human: '0 B', models_dir: 'D:/libai/models', is_custom_dir: false },
    };
  }
  if (String(url).includes('/health/download-status')) return { success: true, data: {} };
  return { success: true, data: {} };
});

vi.mock('../../../api/client', () => ({
  default: {
    get: (url?: string, config?: unknown) => getMock(url, config),
    post: async () => ({ success: true }),
  },
  aiClient: {
    get: (url?: string, config?: unknown) => getMock(url, config),
    post: async () => ({ success: true }),
  },
}));

vi.mock('../../../api/health', async () => {
  const actual = await vi.importActual<any>('../../../api/health');
  return {
    ...actual,
    healthApi: {
      ...(actual.healthApi || {}),
      getHardwareDiagnostic: async () => ({
        success: true,
        data: {
          os: 'Windows',
          cpu_cores: 8,
          ram_gb: 16,
          gpu_name: 'GTX 1060',
          vram_gb: 6,
          ollama_status: 'offline',
          registry_version: 'test',
          recommendations: [
            {
              name: 'Qwen2.5-1.5B-Instruct',
              ollama_tag: 'qwen2.5:1.5b',
              category: '极速写作',
              status: 'perfect',
              tag_type: 'writing',
              params_b: 1.5,
              required_vram_gb: 1.9,
              reason: '完全装得下',
              download_url: 'https://example.com/a.gguf',
            },
          ],
        },
      }),
      getDiskSpace: async () => ({ success: true, data: { free_gb: 100, total_gb: 500, path: 'D:' } }),
    },
  };
});

// eslint-disable-next-line import/first
import { LocalEngine } from '../LocalEngine';

(globalThis as any).ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
(globalThis as any).matchMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: vi.fn(),
  removeListener: vi.fn(),
  addEventListener: vi.fn(),
  removeEventListener: vi.fn(),
  dispatchEvent: vi.fn(),
});

const snapshot: LocalEngineSnapshot = {
  generatedAt: '2026-12-11T00:00:00',
  engines: [],
  active: { activeModel: null, provider: null, engine: null },
  vram: {
    gpuName: 'GTX 1060',
    totalVramGb: 6,
    usedVramGb: 0,
    freeVramGb: 6,
    effectiveFreeVramGb: 5.2,
    level: 'medium',
    text: '',
    hasGpu: true,
    modelName: '',
    inferenceMode: 'idle',
  },
  recommendations: [
    {
      name: 'Qwen2.5-3B-Instruct',
      zone: 'writing',
      zoneLabel: '写作',
      tag: 'Q4_K_M',
      params: '3B',
      sizeGb: 2.1,
      vramEstimateGb: 2.6,
      fitsFreeVram: true,
      downloadUrl: 'https://example.com/b.gguf',
      repoPath: 'qwen/Qwen2.5-3B-Instruct-GGUF',
      description: '日常续写',
      files: [{ filename: 'b.gguf', downloadUrl: 'https://example.com/b.gguf', shardIndex: null, shardCount: 1 }],
      isSharded: false,
      shardCount: 1,
    } as any,
  ],
  downloadedModels: [{ filename: '已有一个模型.gguf', sizeGb: 1.2, source: 'gguf_file' }],
  hasDownloadedModels: true,
  modelsScan: {
    ggufCount: 1,
    ollamaModelsDir: 'D:/models',
    ollamaModelsDirInAppDir: true,
    ollamaModelsFromTags: 0,
    ollamaModelsFromFiles: 1,
    ollamaTagsOk: false,
    listAuthoritative: true,
  },
  ollamaPerf: { kvCacheType: 'q8_0', flashAttentionEnabled: false, flashAttentionSupported: false },
  warnings: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  mockFetchSnapshot.mockResolvedValue(snapshot);
});

describe('本地推理引擎：分区顺序', () => {
  it('硬件 → 已下载模型 → 模型推荐与检索，顺序固定', async () => {
    const { container } = render(
      <App>
        <LocalEngine />
      </App>,
    );

    await waitFor(() => expect(container.textContent || '').toContain('硬件检测与可用模型'));

    const text = container.textContent || '';
    const order = ['硬件检测与可用模型', '已下载模型', 'GGUF 模型推荐与检索'];
    const positions = order.map((label) => text.indexOf(label));
    positions.forEach((pos, index) => {
      expect(pos, `「${order[index]}」没找到`).toBeGreaterThanOrEqual(0);
    });
    for (let i = 1; i < positions.length; i += 1) {
      expect(positions[i], `「${order[i]}」应排在「${order[i - 1]}」之后`).toBeGreaterThan(positions[i - 1]);
    }

    // 三个分段同在一张卡里，且面板内容按 zone → all → search 排下来（都属于这张卡内部）
    ['完整模型库', '全网检索'].forEach((label) => expect(text).toContain(label)); // 批4A：按显存推荐为主路，完整库/全网折叠兜底
    const cardAt = text.indexOf('GGUF 模型推荐与检索');
    const zoneAt = text.indexOf('按用途分三档');
    const allAt = text.indexOf('完整清单：可按用途筛选');
    const searchAt = text.indexOf('本地清单里没有的');
    [zoneAt, allAt, searchAt].forEach((at) => expect(at).toBeGreaterThan(cardAt));
    expect(allAt).toBeGreaterThan(zoneAt);
    expect(searchAt).toBeGreaterThan(allAt);
  });

  it('本地模型文件管理在「已下载模型」卡里，不再单独占一块', async () => {
    const { container } = render(
      <App>
        <LocalEngine />
      </App>,
    );
    await waitFor(() => expect(container.textContent || '').toContain('已下载模型'));

    await waitFor(() => expect(container.textContent || '').toContain('存储路径'));
    const text = container.textContent || '';
    const downloadedAt = text.indexOf('已下载模型');
    const recommendAt = text.indexOf('GGUF 模型推荐与检索');
    // 文件管理（存储路径 / 打开文件夹）必须落在这两个标题之间
    expect(text.indexOf('存储路径')).toBeGreaterThan(downloadedAt);
    expect(text.indexOf('存储路径')).toBeLessThan(recommendAt);
  });

  /**
   * 显存水位并进硬件卡（2026-12-11 用户要求「把这两个整合在一起」）。
   * 原先「显存」是硬件卡后面独立一张卡，同一件事要上下对照；现在它是硬件卡内部的一个区块。
   */
  it('显存水位与 Ollama 开关并在「硬件检测与可用模型」卡内，不再单独成卡', async () => {
    const { container } = render(
      <App>
        <LocalEngine />
      </App>,
    );
    await waitFor(() => expect(container.textContent || '').toContain('硬件检测与可用模型'));
    await waitFor(() => expect(container.textContent || '').toContain('显存水位'));

    const text = container.textContent || '';
    const hwAt = text.indexOf('硬件检测与可用模型');
    const waterlineAt = text.indexOf('显存水位');
    const downloadedAt = text.indexOf('已下载模型');

    // 区块必须落在硬件卡标题之后、「已下载模型」之前 → 说明它在硬件卡内部，没有跑到下一段
    expect(waterlineAt).toBeGreaterThan(hwAt);
    expect(waterlineAt).toBeLessThan(downloadedAt);

    // 四项读数与页脚开关都还在，整合不丢信息
    expect(text).toContain('模型可用上限');
    expect(text).toContain('物理空闲');
    expect(text).toContain('Ollama 引擎开关');
    expect(text).toContain('KV cache q8_0');
  });

  /**
   * 空态并进「已下载模型」卡（2026-12-11 用户要求「把这两个整合在一起」）。
   * 原先没有模型时，页面先来一张「本机还没有任何已下载的本地模型」，紧跟着
   * 「已下载模型」卡又说一遍「清单可信地为空」——同一件事两处说，用户要多扫一遍。
   */
  it('没有已下载模型时只有一张卡：空态、推荐入口、文件管理都在「已下载模型」里', async () => {
    mockFetchSnapshot.mockResolvedValue({
      ...snapshot,
      downloadedModels: [],
      hasDownloadedModels: false,
      modelsScan: { ...snapshot.modelsScan, ggufCount: 0, ollamaModelsFromTags: 0, ollamaModelsFromFiles: 0 },
    });

    const { container } = render(
      <App>
        <LocalEngine />
      </App>,
    );
    await waitFor(() => expect(container.textContent || '').toContain('本机还没有任何已下载的本地模型'));
    // 文件管理自己的接口是异步的，等它落地再取文本，否则下标会是 -1
    await waitFor(() => expect(container.textContent || '').toContain('存储路径'));

    const text = container.textContent || '';
    const titleAt = text.indexOf('已下载模型');
    const emptyAt = text.indexOf('本机还没有任何已下载的本地模型');
    const ctaHintAt = text.indexOf('不知道下哪个');
    const pathAt = text.indexOf('存储路径');

    // 标题 → 空态 → 推荐入口 → 文件管理，全在同一张卡里首尾相接
    expect(emptyAt).toBeGreaterThan(titleAt);
    expect(ctaHintAt).toBeGreaterThan(emptyAt);
    expect(pathAt).toBeGreaterThan(ctaHintAt);

    // 空态只出现一次；旧卡的重复文案不应再出现
    expect(text.split('本机还没有任何已下载的本地模型').length - 1).toBe(1);
    expect(text).not.toContain('清单可信地为空');

    // 推荐按钮就在空态里，用户不用自己去找（按钮的可访问名带图标标签，按可见文案判定）
    const buttons = screen.getAllByRole('button').map((b) => b.textContent || '');
    expect(buttons.filter((label) => label.includes('按我的显卡推荐')).length).toBe(1);
  });

  /**
   * 推荐与检索并在同一张卡（2026-12-11 用户要求「把这三个整合在一起」）。
   * 原先「按显存分级」「更多可选模型」「全网检索」是三张独立卡，各有一个标题，
   * 用户得一路往下滚才能发现还有别的入口；现在是一张卡 + 三个分段。
   */
  it('推荐与检索并在同一张卡，分段切换显示对应面板', async () => {
    const { container } = render(
      <App>
        <LocalEngine />
      </App>,
    );
    await waitFor(() => expect(container.textContent || '').toContain('GGUF 模型推荐与检索'));

    // 一张卡只出现一次标题，旧的三张卡标题不再出现
    expect((container.textContent || '').split('GGUF 模型推荐与检索').length - 1).toBe(1);
    expect(container.textContent).not.toContain('更多可选模型 · 按我的显卡推荐');

    // 默认落在「按显存分级」：检索框被收在「全网检索」那一档里，现在不可见
    const searchInput = screen.getByPlaceholderText('输入模型关键词，如 gemma、qwen、llama...');
    expect(searchInput).not.toBeVisible();

    // 批4A：完整库/全网折叠兜底，先展开再切到全网检索
    const summary = screen.getByText(/推荐里没有合适的/);
    let node: HTMLElement | null = summary;
    while (node) { if (node.tagName === 'DETAILS') (node as HTMLDetailsElement).open = true; node = node.parentElement; }
    fireEvent.click(screen.getByText('全网检索'));
    await waitFor(() => expect(searchInput).toBeVisible());

    // 切回完整模型库，检索框隐藏但不卸载
    fireEvent.click(screen.getByText('完整模型库'));
    await waitFor(() => expect(searchInput).not.toBeVisible());
  });
});
