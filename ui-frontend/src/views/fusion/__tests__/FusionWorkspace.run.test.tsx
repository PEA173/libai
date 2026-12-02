// ui-frontend/src/views/fusion/__tests__/FusionWorkspace.run.test.tsx
// @vitest-environment jsdom
/**
 * T-068 百书熔炉：生成的真进步 + 后台可最小化。
 *
 * 断言（铁律：进度必须来自真实事件，不许假计时、不许假阶段）：
 * 1) 面板只按后端 stage 事件更新——没有事件时一条步骤都不显示（前端不自己编第一步）；
 * 2) 步骤 detail 的事实（资产数 / 后端耗时）如实显示，用时来自真实墙钟；
 * 3) 点「最小化」→ 收起为悬浮状态条，且流的 signal.aborted 仍为 false（后台真的在跑）；
 * 4) 收起期间事件继续推进，展开回来步骤与计时连续（runId / startedAt / steps 都没变）。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import type { FusionAsset, FusionBlueprint, FusionSession } from '@/api/fusion';

/* jsdom 没有 ResizeObserver：antd 的 Empty / TextArea(autoSize) / Tag 走 rc-resize-observer 会炸 */
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const ASSETS: FusionAsset[] = [
  {
    id: 'faset_1', session_id: 'fses_t068', source_inspiration_id: '', source_type: 'book',
    source_work_id: '', source_work_title: '凡骨', asset_type: 'power_system',
    title: '灵石即寿命', content: '寿元可被抽取交易', source_excerpt: '', source_ref: '',
    benchmark_field: '', selected: true, modified_content: '', created_at: '', updated_at: '',
  },
  {
    id: 'faset_2', session_id: 'fses_t068', source_inspiration_id: '', source_type: 'book',
    source_work_id: '', source_work_title: '神通者', asset_type: 'pleasure_mechanism',
    title: '多法合一', content: '多套功法并行', source_excerpt: '', source_ref: '',
    benchmark_field: '', selected: true, modified_content: '', created_at: '', updated_at: '',
  },
];

function sessionFixture(): FusionSession {
  return {
    id: 'fses_t068', name: 'T068 熔炉', status: 'active', current_draft: '',
    current_version: '', current_blueprint_id: '', assets: ASSETS, decisions: [],
    created_at: '', updated_at: '', saved_at: '',
  };
}

function blueprintFixture(): FusionBlueprint {
  return {
    id: 'fbp_t068', session_id: 'fses_t068', version: '', status: 'draft',
    positioning: 'AI positioning', target_reader: '', selling_points: '', story_core: '',
    worldview: '', characters: '', main_conflict: '', plot_framework: '', opening_hook: '',
    pleasure_mechanism: '', rhythm: '', commercial_strategy: '', writing_rules: '',
    source_assets: [], traceability: {}, originality_report: {}, legacy_seed_json: {},
    created_at: '', updated_at: '',
  };
}

/* 只替换 CRUD：streamFusionGenerate 保持真实现（这样连 SSE 解析一起被测到） */
vi.mock('@/api/fusion', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/fusion')>();
  return {
    ...actual,
    createFusionSession: vi.fn(async () => sessionFixture()),
    listFusionSessions: vi.fn(async () => [sessionFixture()]),
    getFusionSession: vi.fn(async () => sessionFixture()),
    updateFusionSession: vi.fn(async () => sessionFixture()),
    addFusionAsset: vi.fn(async () => ({ asset: ASSETS[0], duplicate: false })),
    updateFusionAsset: vi.fn(async () => ASSETS[0]),
    deleteFusionAsset: vi.fn(async () => true),
    generateFusionBlueprint: vi.fn(async () => ({ blueprint: null, ai_available: false, error: '' })),
    proposeFusionDecisions: vi.fn(async () => ({ proposals: [], ai_available: true, error: '' })),
    appendFusionDecision: vi.fn(async () => []),
    listFusionBlueprints: vi.fn(async () => []),
    updateFusionBlueprint: vi.fn(async () => null),
    adoptFusionBlueprint: vi.fn(async () => ({ blueprint: null, version: null })),
    createFusionVersion: vi.fn(async () => null),
    listFusionVersions: vi.fn(async () => []),
    restoreFusionVersion: vi.fn(async () => null),
    runOriginalityCheck: vi.fn(async () => ({})),
    incubateFusionBlueprint: vi.fn(async () => ({ blueprint: null, project_id: '' })),
    materializeFusionBlueprint: vi.fn(async () => ({ novel_id: '', title: '', idempotent: false })),
  };
});

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn(async () => []),
}));

import { useFusionStore } from '@/stores/useFusionStore';
import FusionWorkspace from '../FusionWorkspace';

/** 可手动 push 的假 SSE 流：由测试决定事件何时到达（不用固定 sleep 猜时序） */
type ChunkResult = { done: boolean; value?: Uint8Array };

class FakeSSE {
  private chunks: string[] = [];
  private waiting: Array<{
    resolve: (r: ChunkResult) => void;
    reject: (e: Error) => void;
  }> = [];
  private closed = false;
  private failure: Error | null = null;
  private encoder = new TextEncoder();

  push(event: Record<string, unknown>): void {
    const text = `data: ${JSON.stringify(event)}\n\n`;
    const next = this.waiting.shift();
    if (next) next.resolve({ done: false, value: this.encoder.encode(text) });
    else this.chunks.push(text);
  }

  close(): void {
    this.closed = true;
    while (this.waiting.length) this.waiting.shift()!.resolve({ done: true });
  }

  /** 模拟真实断流：abort 后挂起中的 read() 以 AbortError 拒绝（和浏览器行为一致） */
  failWithAbort(): void {
    this.failure = new DOMException('The operation was aborted.', 'AbortError');
    this.closed = true;
    while (this.waiting.length) this.waiting.shift()!.reject(this.failure);
  }

  private read(): Promise<ChunkResult> {
    if (this.failure) return Promise.reject(this.failure);
    const chunk = this.chunks.shift();
    if (chunk !== undefined) return Promise.resolve({ done: false, value: this.encoder.encode(chunk) });
    if (this.closed) return Promise.resolve({ done: true });
    return new Promise<ChunkResult>((resolve, reject) => this.waiting.push({ resolve, reject }));
  }

  get reader() {
    return { read: () => this.read() };
  }
}

let sse: FakeSSE;
let fetchMock: ReturnType<typeof vi.fn>;

function renderWorkspace() {
  useFusionStore.setState({
    session: sessionFixture(),
    sessions: [],
    sessionsLoaded: true,
    blueprint: null,
    blueprints: [],
    versions: [],
    proposals: [],
    proposing: false,
    generating: false,
    saveStatus: 'saved',
    run: {
      runId: '', sessionId: '', status: 'idle', steps: [],
      startedAt: 0, elapsedMs: 0, error: '',
    },
    runMinimized: false,
  });
  return render(
    <MemoryRouter initialEntries={['/fusion/fses_t068']}>
      <FusionWorkspace />
    </MemoryRouter>
  );
}

/** 切到「融合方案」Tab（生成按钮在这里） */
async function openBlueprintTab() {
  fireEvent.click(screen.getByRole('tab', { name: '融合方案' }));
  await waitFor(() => expect(screen.getByTestId('fusion-generate')).toBeInTheDocument());
}

async function startGenerate() {
  fireEvent.click(screen.getByTestId('fusion-generate'));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
  return { url: String(url), init };
}

beforeEach(() => {
  sse = new FakeSSE();
  fetchMock = vi.fn(async (_url: string, init: RequestInit) => {
    // 让 abort 真的断流：挂起中的 read() 以 AbortError 拒绝
    init?.signal?.addEventListener('abort', () => sse.failWithAbort());
    return {
      ok: true,
      status: 200,
      body: { getReader: () => sse.reader },
      text: async () => '',
    };
  });
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  sse.close();
  vi.unstubAllGlobals();
  cleanup();
});

describe('百书熔炉：生成的进步与后台最小化', () => {
  it('面板只按后端 stage 事件更新，事实与用时如实显示', async () => {
    renderWorkspace();
    await openBlueprintTab();
    const { url, init } = await startGenerate();

    expect(url).toContain('/api/v1/fusion/sessions/fses_t068/generate/stream');
    expect(init.method).toBe('POST');

    // 面板出现了，但还没有任何步骤：前端不自己编第一步
    await waitFor(() => expect(screen.getByTestId('fusion-run-panel')).toBeInTheDocument());
    expect(screen.queryByTestId('run-step-read_sources')).toBeNull();
    expect(screen.getByTestId('fusion-run-elapsed').textContent).toMatch(/已用 \d+(\.\d+)?s/);

    sse.push({
      type: 'stage', key: 'read_sources', label: '读取创作资产', state: 'done', at: 0,
      detail: { assets: 2, chars: 34, sources: 2, decisions: 1 },
    });
    await waitFor(() =>
      expect(screen.getByTestId('run-step-read_sources')).toHaveAttribute('data-step-state', 'done')
    );
    const readStep = screen.getByTestId('run-step-read_sources');
    expect(readStep.textContent).toContain('2 项资产');
    expect(readStep.textContent).toContain('34 字');

    sse.push({
      type: 'stage', key: 'generate', label: 'AI 生成融合方案', state: 'running', at: 6,
      detail: { assets: 2, chars: 34 },
    });
    await waitFor(() =>
      expect(screen.getByTestId('run-step-generate')).toHaveAttribute('data-step-state', 'running')
    );

    sse.push({
      type: 'stage', key: 'generate', label: 'AI 生成融合方案', state: 'done', at: 1240,
      detail: { elapsed_ms: 1234, ai_available: true, modules: 12, modules_total: 13, blueprint_id: 'fbp_t068' },
    });
    sse.push({
      type: 'done', at: 1245, elapsed_ms: 1234,
      data: { blueprint: blueprintFixture(), ai_available: true, modules: 12, modules_total: 13, assets: 2 },
    });
    sse.close();

    await waitFor(() => expect(useFusionStore.getState().run.status).toBe('done'));
    const genStep = screen.getByTestId('run-step-generate');
    expect(genStep).toHaveAttribute('data-step-state', 'done');
    // detail 里的耗时是后端这一次调用量出来的，不是前端编的
    expect(genStep.textContent).toContain('耗时 1.2s');
    expect(genStep.textContent).toContain('12/13 个模块已填');
    expect(useFusionStore.getState().blueprint?.id).toBe('fbp_t068');
    // 步骤顺序就是事件顺序，且只有两个真实阶段
    expect(useFusionStore.getState().run.steps.map((s) => s.key)).toEqual(['read_sources', 'generate']);
  });

  it('最小化 → 悬浮状态条且流不中断；展开后步骤与计时连续', async () => {
    renderWorkspace();
    await openBlueprintTab();
    const { init } = await startGenerate();
    const signal = init.signal as AbortSignal;
    expect(signal).toBeInstanceOf(AbortSignal);
    const { runId, startedAt } = useFusionStore.getState().run;

    sse.push({
      type: 'stage', key: 'read_sources', label: '读取创作资产', state: 'done', at: 0,
      detail: { assets: 2, chars: 34, sources: 2 },
    });
    sse.push({
      type: 'stage', key: 'generate', label: 'AI 生成融合方案', state: 'running', at: 9,
      detail: { assets: 2, chars: 34 },
    });
    await waitFor(() =>
      expect(screen.getByTestId('run-step-generate')).toHaveAttribute('data-step-state', 'running')
    );

    fireEvent.click(screen.getByTestId('fusion-run-minimize'));

    const fab = await screen.findByTestId('fusion-run-fab');
    expect(screen.queryByTestId('fusion-run-panel')).toBeNull();
    expect(fab.textContent).toMatch(/正在生成 · 已用 \d+(\.\d+)?s/);
    expect(screen.getByTestId('fusion-run-expand')).toBeInTheDocument();
    // 收起只是卸载面板，不碰模块作用域的 AbortController
    expect(signal.aborted).toBe(false);

    // 收起期间事件照常推进（"后台继续跑"是真的）
    sse.push({
      type: 'stage', key: 'generate', label: 'AI 生成融合方案', state: 'done', at: 2010,
      detail: { elapsed_ms: 2000, ai_available: true, modules: 13, modules_total: 13 },
    });
    sse.push({
      type: 'done', at: 2015, elapsed_ms: 2000,
      data: { blueprint: blueprintFixture(), ai_available: true, modules: 13, modules_total: 13 },
    });
    sse.close();
    await waitFor(() => expect(useFusionStore.getState().run.status).toBe('done'));
    expect(signal.aborted).toBe(false);

    fireEvent.click(screen.getByTestId('fusion-run-expand'));
    await waitFor(() => expect(screen.getByTestId('fusion-run-panel')).toBeInTheDocument());

    const run = useFusionStore.getState().run;
    expect(run.runId).toBe(runId);            // 还是同一次运行
    expect(run.startedAt).toBe(startedAt);    // 计时起点没重置 → 计时连续
    expect(run.steps.map((s) => s.key)).toEqual(['read_sources', 'generate']);
    expect(screen.getByTestId('run-step-generate')).toHaveAttribute('data-step-state', 'done');
    expect(screen.getByTestId('fusion-run-elapsed').textContent).toMatch(/已用 \d+(\.\d+)?s/);
  });

  it('中止 = 真的 abort 流，而不是假装停止', async () => {
    renderWorkspace();
    await openBlueprintTab();
    const { init } = await startGenerate();
    const signal = init.signal as AbortSignal;

    sse.push({
      type: 'stage', key: 'read_sources', label: '读取创作资产', state: 'done', at: 0,
      detail: { assets: 2, chars: 34, sources: 2 },
    });
    await waitFor(() => expect(screen.getByTestId('run-step-read_sources')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('fusion-run-abort'));

    await waitFor(() => expect(useFusionStore.getState().run.status).toBe('error'));
    expect(signal.aborted).toBe(true);
    expect(useFusionStore.getState().run.error).toBe('已中止生成');
    expect(screen.getByTestId('fusion-run-error')).toHaveTextContent('已中止生成');
  });
});
