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
import { render, waitFor } from '@testing-library/react';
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
  it('硬件 → 已下载模型 → 分级推荐 → 更多可选 → 全网检索，顺序固定', async () => {
    const { container } = render(
      <App>
        <LocalEngine />
      </App>,
    );

    await waitFor(() => expect(container.textContent || '').toContain('硬件检测与可用模型'));

    const text = container.textContent || '';
    const order = [
      '硬件检测与可用模型',
      '已下载模型',
      'GGUF 端侧模型推荐（按显存分级）',
      '更多可选模型 · 按我的显卡推荐',
      '全网 GGUF 模型检索',
    ];
    const positions = order.map((label) => text.indexOf(label));
    positions.forEach((pos, index) => {
      expect(pos, `「${order[index]}」没找到`).toBeGreaterThanOrEqual(0);
    });
    for (let i = 1; i < positions.length; i += 1) {
      expect(positions[i], `「${order[i]}」应排在「${order[i - 1]}」之后`).toBeGreaterThan(positions[i - 1]);
    }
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
    const recommendAt = text.indexOf('GGUF 端侧模型推荐');
    // 文件管理（存储路径 / 打开文件夹）必须落在这两个标题之间
    expect(text.indexOf('存储路径')).toBeGreaterThan(downloadedAt);
    expect(text.indexOf('存储路径')).toBeLessThan(recommendAt);
  });
});
