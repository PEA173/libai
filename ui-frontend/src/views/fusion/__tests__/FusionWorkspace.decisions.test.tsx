// ui-frontend/src/views/fusion/__tests__/FusionWorkspace.decisions.test.tsx
// @vitest-environment jsdom
/**
 * T-066 百书熔炉：与 AI 讨论 → 逐条拍板 → 生成方案（取代"设各书占比"）
 *
 * 断言：
 * 1) 页面不再出现「占比 / 权重 / %」这类可调控件（调权重步骤、书级权重滑杆、反套路强度滑杆全删）；
 * 2) 「和 AI 讨论」区块能渲染 propose 返回的主张条目（议题 + 建议 + 理由 + 风险）；
 * 3) 每条主张给「采纳 / 否决 / 让我改」三个动作，采纳后落一条 decisions 记录。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import type { FusionAsset, FusionDecision, FusionProposal, FusionSession } from '@/api/fusion';

/* jsdom 没有 ResizeObserver，antd 的 Empty/TextArea(autoSize)/Tag 走 rc-resize-observer 会炸
   （仓库其它 jsdom 用例同样打桩，如 layout/__tests__/ShellWiring.test.tsx） */
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

/* vi.mock 的工厂会被提升到文件顶部，所以夹具必须用 vi.hoisted 一起提升 */
const fixture = vi.hoisted(() => {
  const proposals = [
    {
      topic: '金手指',
      recommendation: '借《凡骨》的「灵石即寿命」+《神通者》的「多法合一」',
      why: '代价可量化，冲突天然存在',
      options: ['只借代价机制', '代价 + 多法合一'],
      risk: '两者叠加会让升级曲线过快',
    },
    {
      topic: '开篇钩子',
      recommendation: '开局第一屏就交代寿元余额不足',
      why: '读者立刻知道代价',
      options: ['余额不足开场'],
      risk: '交代过密会变成设定说明',
    },
  ];
  const decisions: Array<Record<string, unknown>> = [];
  const appendDecision = vi.fn(async (_sid: string, d: Record<string, unknown>) => {
    /* 显式标注类型：展开 Record 后再补 by/at，字面量类型会丢掉索引签名，
       导致下面 rec.topic 取不到（TS2339） */
    const rec: Record<string, unknown> = { ...d, by: 'author', at: '2026-10-26 00:00:00' };
    const idx = decisions.findIndex((x) => x.topic === rec.topic);
    if (idx >= 0) decisions[idx] = rec;
    else decisions.push(rec);
    return [...decisions];
  });
  return { proposals, decisions, appendDecision };
});

const PROPOSALS = fixture.proposals as FusionProposal[];
const storedDecisions = fixture.decisions as unknown as FusionDecision[];

const ASSETS: FusionAsset[] = [
  {
    id: 'faset_a', session_id: 'fses_t066', source_inspiration_id: '', source_type: 'book',
    source_work_id: '', source_work_title: '凡骨', asset_type: 'power_system',
    title: '灵石即寿命', content: '寿元可被抽取交易', source_excerpt: '', source_ref: '',
    benchmark_field: '', selected: true, modified_content: '', created_at: '', updated_at: '',
  },
  {
    id: 'faset_b', session_id: 'fses_t066', source_inspiration_id: '', source_type: 'book',
    source_work_id: '', source_work_title: '神通者', asset_type: 'pleasure_mechanism',
    title: '多法合一', content: '多套功法并行', source_excerpt: '', source_ref: '',
    benchmark_field: '', selected: true, modified_content: '', created_at: '', updated_at: '',
  },
];

function sessionFixture(): FusionSession {
  return {
    id: 'fses_t066', name: 'T066 熔炉', status: 'active', current_draft: '',
    current_version: '', current_blueprint_id: '', assets: ASSETS,
    decisions: [...storedDecisions], created_at: '', updated_at: '', saved_at: '',
  };
}

const appendDecision = fixture.appendDecision;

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
  proposeFusionDecisions: vi.fn(async () => ({ proposals: fixture.proposals, ai_available: true, error: '' })),
  appendFusionDecision: fixture.appendDecision,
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

/* 市场认知预取：默认挂起，用来验证「点击开始熔炼不等待榜单检索，立即派发 AI 启动事件」 */
const marketPrefetch = vi.hoisted(() => {
  const fetchMarketCognition = vi.fn(
    (_params?: unknown): Promise<null> => new Promise<null>(() => {}),
  );
  return { fetchMarketCognition };
});

vi.mock('@/api/incubate', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/incubate')>();
  return {
    ...actual,
    fetchMarketCognition: marketPrefetch.fetchMarketCognition,
  };
});

import { useFusionStore } from '@/stores/useFusionStore';
import FusionWorkspace from '../FusionWorkspace';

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
  });
  return render(
    <MemoryRouter initialEntries={['/fusion/fses_t066']}>
      <FusionWorkspace />
    </MemoryRouter>
  );
}

/* 主张卡子树定位器。
   为什么不在整页上 getByRole('button', { name: /xxx/ })：无障碍名要对文档里每个节点各算一遍，
   这个页面 DOM 上万节点，单次 2s 起步且逐次变慢（实测 2.2s → 15s → 16s），三次就把 30s 用例
   预算耗光（表现为「Test timed out」，不是断言失败）。限定在卡片子树里查，语义不变。 */
function proposalCards(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>('[data-testid^="proposal-"]'));
}

async function openBlueprintTab() {
  const tab = screen.getByRole('tab', { name: '融合方案' });
  fireEvent.click(tab);
  await waitFor(() => expect(screen.getByText('和 AI 讨论')).toBeInTheDocument());
}

beforeEach(() => {
  fixture.decisions.length = 0;
  appendDecision.mockClear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** 生成已改走 /generate/stream：这里把 fetch 换成一个"立刻完成的假 SSE 流"，
 *  只为了拿到真实发出的请求体（拍板结果到底有没有进 recipe.decisions）。 */
function stubStreamDone(): Array<Record<string, unknown>> {
  const sent: Array<Record<string, unknown>> = [];
  const blueprint = {
    id: 'fbp_t066', session_id: 'fses_t066', version: '', status: 'draft',
    positioning: 'AI positioning', target_reader: '', selling_points: '', story_core: '',
    worldview: '', characters: '', main_conflict: '', plot_framework: '', opening_hook: '',
    pleasure_mechanism: '', rhythm: '', commercial_strategy: '', writing_rules: '',
    source_assets: [], traceability: {}, originality_report: {}, legacy_seed_json: {},
    created_at: '', updated_at: '',
  };
  const frames = [
    { type: 'stage', key: 'read_sources', label: '读取创作资产', state: 'done', at: 0, detail: { assets: 2 } },
    { type: 'stage', key: 'generate', label: 'AI 生成融合方案', state: 'done', at: 10, detail: { elapsed_ms: 10, modules: 13, modules_total: 13 } },
    { type: 'done', at: 12, elapsed_ms: 10, data: { blueprint, ai_available: true, modules: 13, modules_total: 13 } },
  ].map((evt) => `data: ${JSON.stringify(evt)}\n\n`);

  vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
    sent.push(JSON.parse(String(init.body)) as Record<string, unknown>);
    let i = 0;
    return {
      ok: true,
      status: 200,
      body: {
        getReader: () => ({
          read: async () => (i < frames.length
            ? { done: false, value: new TextEncoder().encode(frames[i++]) }
            : { done: true }),
        }),
      },
      text: async () => '',
    };
  }));
  return sent;
}

describe('百书熔炉：讨论 → 拍板（不再设各书占比）', () => {
  it('页面不再出现占比/权重类可调控件', async () => {
    const { container } = renderWorkspace();
    await openBlueprintTab();

    const text = container.textContent || '';
    expect(text).not.toContain('调权重');
    expect(text).not.toContain('每本书的影响比例');
    expect(text).not.toContain('书级权重');
    expect(text).not.toContain('占比');
    expect(text).not.toContain('反套路强度');
    expect(text).not.toContain('%');
    // 滑杆全部删除（权重滑杆 + 强度滑杆）
    expect(container.querySelectorAll('.ant-slider').length).toBe(0);
  });

  it('「和 AI 讨论」区块渲染主张条目（议题/建议/理由/风险）与三个动作', async () => {
    const { container } = renderWorkspace();
    await openBlueprintTab();

    fireEvent.click(screen.getByTestId('fusion-propose'));

    await waitFor(() => expect(screen.getByText('金手指')).toBeInTheDocument());
    expect(screen.getByText(PROPOSALS[0].recommendation)).toBeInTheDocument();
    expect(screen.getByText(`理由：${PROPOSALS[0].why}`)).toBeInTheDocument();
    expect(screen.getByText(`风险：${PROPOSALS[0].risk}`)).toBeInTheDocument();
    expect(screen.getByText('开篇钩子')).toBeInTheDocument();
    // 每个议题一条主张卡，各带三个动作（用稳定 testid，不再整页算无障碍名）
    const cards = proposalCards(container);
    expect(cards.length).toBe(PROPOSALS.length);
    for (const card of cards) {
      expect(within(card).getByTestId('decision-adopt')).toBeInTheDocument();
      expect(within(card).getByTestId('decision-reject')).toBeInTheDocument();
      expect(within(card).getByTestId('decision-revise')).toBeInTheDocument();
    }
  });

  it('采纳一条主张 → 落一条 decisions（adopt + 建议内容），UI 标记已采纳', async () => {
    const { container } = renderWorkspace();
    await openBlueprintTab();

    fireEvent.click(screen.getByTestId('fusion-propose'));
    await waitFor(() => expect(screen.getByText('金手指')).toBeInTheDocument());

    fireEvent.click(within(proposalCards(container)[0]).getByTestId('decision-adopt'));

    await waitFor(() => expect(appendDecision).toHaveBeenCalledTimes(1));
    const [, payload] = appendDecision.mock.calls[0];
    expect(payload.verdict).toBe('adopt');
    expect(payload.topic).toBe('金手指');
    expect(payload.chosen).toContain('灵石即寿命');
    await waitFor(() => expect(screen.getByText(/已采纳/)).toBeInTheDocument());
  });

  it('否决一条主张必须填理由，理由写进 decisions（生成时据此避开）', async () => {
    const { container } = renderWorkspace();
    await openBlueprintTab();

    fireEvent.click(screen.getByTestId('fusion-propose'));
    await waitFor(() => expect(screen.getByText('开篇钩子')).toBeInTheDocument());

    const rejectCard = proposalCards(container)[1];
    fireEvent.click(within(rejectCard).getByTestId('decision-reject'));
    const reasonBox = await within(rejectCard).findByPlaceholderText(/为什么不要它/);
    fireEvent.change(reasonBox, { target: { value: '开局说明文太闷' } });
    fireEvent.click(within(rejectCard).getByTestId('decision-reject-confirm'));

    await waitFor(() => expect(appendDecision).toHaveBeenCalledTimes(1));
    const [, payload] = appendDecision.mock.calls[0];
    expect(payload.verdict).toBe('reject');
    expect(payload.topic).toBe('开篇钩子');
    expect(payload.rationale).toBe('开局说明文太闷');
    await waitFor(() => expect(screen.getByText(/生成时会明确告诉 AI 不要用/)).toBeInTheDocument());
  });

  it('「让我改」→ decisions 落 revise，UI 标为已改，并作为「已拍板」约束进生成入参', async () => {
    const sent = stubStreamDone();
    const { container } = renderWorkspace();
    await openBlueprintTab();

    fireEvent.click(screen.getByTestId('fusion-propose'));
    await waitFor(() => expect(screen.getByText('金手指')).toBeInTheDocument());

    const card = proposalCards(container)[0];
    fireEvent.click(within(card).getByTestId('decision-revise'));
    const box = await within(card).findByPlaceholderText(/改成你想怎么写/);
    fireEvent.change(box, { target: { value: '灵石即寿命，但只能反向透支' } });
    fireEvent.click(within(card).getByTestId('decision-revise-confirm'));

    await waitFor(() => expect(appendDecision).toHaveBeenCalledTimes(1));
    const [, payload] = appendDecision.mock.calls[0];
    expect(payload.verdict).toBe('revise');
    expect(payload.topic).toBe('金手指');
    expect(payload.chosen).toBe('灵石即寿命，但只能反向透支');

    // UI 标为"已改"，不是"已采纳"（两条语义在生成时的约束也不同）
    await waitFor(() => expect(within(card).getByText(/已改成你写的版本/)).toBeInTheDocument());
    expect(within(card).queryByText(/已采纳/)).toBeNull();

    // 这条拍板必须进生成的入参（后端据此写进 prompt 的「已拍板」约束块），不是被忽略
    fireEvent.click(screen.getByTestId('fusion-generate'));
    await waitFor(() => expect(sent).toHaveLength(1));
    const recipe = sent[0].recipe as { decisions: FusionDecision[] };
    expect(recipe.decisions).toEqual([
      expect.objectContaining({
        topic: '金手指',
        verdict: 'revise',
        chosen: '灵石即寿命，但只能反向透支',
      }),
    ]);
  });
});
describe('开始熔炼立即启动 AI（不被榜单检索阻塞）', () => {
  it('市场认知预取未返回时点击按钮：1 秒内派发启动事件，且不再停在检索态', async () => {
    marketPrefetch.fetchMarketCognition.mockClear();
    const details: Array<Record<string, unknown>> = [];
    const onStart = (e: Event) => details.push((e as CustomEvent<Record<string, unknown>>).detail);
    window.addEventListener('global-ai:start-fusion-smelt', onStart);
    try {
      renderWorkspace();
      // 进入工作台时后台已发起市场认知预取，但接口尚未返回
      await waitFor(() => expect(marketPrefetch.fetchMarketCognition).toHaveBeenCalled());
      fireEvent.click(screen.getByRole('button', { name: /打开 AI 面板熔炼/ }));

      await waitFor(() => expect(details).toHaveLength(1), { timeout: 1500 });
      expect(details[0].marketCognition).toBeNull();
      expect(Array.isArray(details[0].chapterAttachments)).toBe(true);
      expect((details[0].chapterAttachments as unknown[]).length).toBe(2);
      // 不出现「正在检索榜单与昨日首秀…」的阻塞态，按钮随即回到可用
      expect(screen.queryByText(/正在检索榜单与昨日首秀/)).toBeNull();
      await waitFor(() => expect(screen.getByRole('button', { name: /打开 AI 面板熔炼/ })).toBeEnabled());
    } finally {
      window.removeEventListener('global-ai:start-fusion-smelt', onStart);
    }
  });
});
