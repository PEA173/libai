// @vitest-environment jsdom
/**
 * T-212：状态与流程一致性（六处「自相矛盾 / 会把小白带坑里」）
 *   a 评审团分母 = 下方真实渲染的席位卡数（动态）
 *   b 创作来源空内容时主按钮 disabled，并给出「先去补充来源」引导按钮
 *   c 允许跳过时必须有二次确认（确认框出现且写明后果）
 *   d 面包屑只留一层，且不显示系统自动编号
 *   e 蓝图卡与左侧流程项逐一相等（数量 + 顺序 + 状态）
 *   f 「一键转正式书架」点击前就有后果说明（公开 / 撤回）
 *   g 「召开并推进首轮」标注预计耗时与消耗
 *   h 最后一次保存超过 3 天时给一句中性提示
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import { AGENT_MEMBERS, SwarmRoundtablePanel } from '@/views/editor/SwarmRoundtablePanel';
import { IncubationBlueprintDock } from '@/components/incubation/IncubationBlueprintDock';
import IncubationProgress from '@/components/incubation/IncubationProgress';
import AutoSaveIndicator, { STALE_SAVE_DAYS } from '@/components/incubation/AutoSaveIndicator';
import SourceStagePanel from '@/components/incubation/SourceStagePanel';
import { breadcrumbLayers, PageBreadcrumb } from '@/components/layout/WorkbenchToolbar';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useDebateStore } from '@/stores/useDebateStore';
import { debateApi } from '@/api/debate';
import { INCUBATION_STAGES } from '@/constants/incubationStages';
import { assertStageFlowParity } from '@/utils/stageFlow';
import type { IncubationProject } from '@/types/incubation';

/* 孵化页的每个子工作台都会伸手要后端；这里只测静态文案与计数，一律不真发请求 */
vi.mock('@/api/incubate', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/incubate')>();
  return {
    ...actual,
    runAssistant: vi.fn(async () => ({})),
    autoSelectMaterials: vi.fn(async () => ({})),
  };
});

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (q: string) => ({
      matches: false, media: q, onchange: null,
      addListener: () => {}, removeListener: () => {},
      addEventListener: () => {}, removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
});

afterEach(() => {
  cleanup();
  useIncubationStore.setState({ projects: [], isLoaded: false });
  vi.restoreAllMocks();
});

/** 一个「什么都没填」的孵化项目：来源为空、阶段全未开始 */
function emptyProject(over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: 'ip_t212',
    project_name: '新建孵化项目 4',
    status: 'in_progress',
    current_step: 'workspace',
    current_stage: 'source',
    source_selection_status: 'confirmed',
    selected_sources: [],
    source_processing_status: {},
    stage_progress: {},
    stage_contents: {},
    ai_content: {},
    blueprint: { title: '', intro: '', genre: '', channel: '', category: '' },
    linked_novel_id: null,
    archived: false,
    created_at: '2026-10-01T00:00:00.000Z',
    updated_at: '2026-10-01T00:00:00.000Z',
    last_saved_at: null,
    ...over,
  } as unknown as IncubationProject;
}

function stubAutoSave() {
  return { status: 'idle', schedule: vi.fn(), flushNow: vi.fn(), retry: vi.fn() } as never;
}

describe('a 评审团分母 = 真实渲染的席位卡数', () => {
  beforeEach(() => {
    useDebateStore.setState({ debateId: null, status: 'unknown', history: [], loading: false, mutedAgents: [] });
    vi.spyOn(debateApi, 'history').mockResolvedValue({ success: true, messages: [], status: 'debating' } as never);
  });

  it('分母等于 [data-cabinet-seat] 的卡片数，且等于 AGENT_MEMBERS.length', async () => {
    render(
      <AntdApp>
        <SwarmRoundtablePanel visible onClose={vi.fn()} novelId={1} chapterTitle="第一章" />
      </AntdApp>
    );
    const seats = await waitFor(() => {
      const list = document.querySelectorAll('[data-cabinet-seat]');
      expect(list.length).toBeGreaterThan(0);
      return list;
    });
    const counter = document.querySelector('[data-testid="cabinet-counter"]');
    expect(counter).not.toBeNull();
    const shown = (counter?.textContent || '').replace(/\s+/g, ' ').trim();
    const total = Number(shown.split('/')[1].replace(/[^0-9]/g, ''));
    // 三条口径必须同一个数：卡片数 / 分母 / 成员表长度
    expect(total).toBe(seats.length);
    expect(total).toBe(AGENT_MEMBERS.length);
  });

  it('g 主按钮旁的耗时与消耗说明是可见文字（不是只有悬停提示）', async () => {
    render(
      <AntdApp>
        <SwarmRoundtablePanel visible onClose={vi.fn()} novelId={1} chapterTitle="第一章" />
      </AntdApp>
    );
    const hint = await screen.findByTestId('debate-cost-hint');
    expect(hint.textContent).toMatch(/一到三分钟/);
    expect(hint.textContent).toContain(AGENT_MEMBERS.length + ' 位评委');
    // 有耗时/消耗，也要说清花的是什么
    expect(hint.textContent).toMatch(/模型额度/);
  });
});

describe('b/c 创作来源空内容：主按钮不可点，跳过要二次确认', () => {
  /** 来源已选、但一条产物都还没有（正是截图里「暂无产物」那种项目） */
  const noProduct = () =>
    emptyProject({
      selected_sources: ['inspiration'] as never,
      source_processing_status: { inspiration: 'completed' } as never,
    });

  it('b 主按钮 disabled，且存在可点的「先去补充来源」引导按钮', async () => {
    render(
      <SourceStagePanel project={noProduct()} isDark={false} autoSave={stubAutoSave()} />
    );
    const next = await screen.findByTestId('source-stage-next');
    expect(next).toBeDisabled();
    const guide = screen.getByRole('button', { name: '先去补充来源' });
    expect(guide).toBeEnabled();
    // 旧文案「（不推荐）」那种挂着能点的小字必须消失
    expect(document.body.textContent || '').not.toContain('（不推荐）');
  });

  it('c 点「仍要跳过」必须先弹确认框，并写明跳过的后果', async () => {
    render(
      <SourceStagePanel project={noProduct()} isDark={false} autoSave={stubAutoSave()} />
    );
    fireEvent.click(await screen.findByRole('button', { name: '仍要跳过' }));
    const consequence = await screen.findByTestId('skip-consequence');
    expect(consequence.textContent).toMatch(/后面几步没有依据/);
  });
});

describe('d 面包屑：只留一层，且不含系统自动编号', () => {
  it('打开孵化项目时面包屑只有对象那一层', async () => {
    useIncubationStore.setState({
      projects: [emptyProject({ project_name: '新建孵化项目 4' })],
      isLoaded: true,
    });
    render(
      <MemoryRouter initialEntries={['/incubate/ip_t212/workspace']}>
        <PageBreadcrumb />
      </MemoryRouter>
    );
    const crumb = document.querySelector('.ds-breadcrumb') as HTMLElement;
    const layers = (crumb.getAttribute('data-crumbs') || '').split('>').filter(Boolean);
    expect(layers).toHaveLength(1);
    const text = crumb.textContent || '';
    // 剥掉项目自己的名字再看：类别「孵化项目」只该出现一次（名字里的「新建孵化项目」不算）
    const withoutName = text.replace('新建孵化项目', '');
    expect((withoutName.match(/孵化项目/g) || []).length).toBe(1);
    expect(text.startsWith('孵化项目 · ')).toBe(true);
    expect(text).not.toMatch(/新建孵化项目\s*\d/);
    // 视图层「孵化工作区」也不该再叠在前面
    expect(text).not.toContain('孵化工作区');
  });

  it('纯函数口径：有对象 → 1 层；无对象 → 视图 › 页面', () => {
    expect(breadcrumbLayers({ viewTitle: '孵化工作区', pageTitle: '孵化项目', objectLabel: '孵化项目 · 新建孵化项目' }))
      .toEqual(['孵化项目 · 新建孵化项目']);
    expect(breadcrumbLayers({ viewTitle: 'AI 扫榜/排行榜', pageTitle: '排行榜', objectLabel: null }))
      .toEqual(['AI 扫榜/排行榜', '排行榜']);
  });
});

describe('e 蓝图卡与左侧流程：项数与状态逐一相等', () => {
  it('两处渲染出来的条目数量、顺序、状态完全一致', async () => {
    const project = emptyProject({
      current_stage: 'title',
      stage_progress: { source: 'completed' },
      // 只给读书名/定位三键：其余蓝图字段本用例用不到，按 Partial 夹具处理
      blueprint: { title: '黑暗西游', intro: '', genre: '', channel: 'male', category: '东方玄幻' } as never,
    });
    render(
      <MemoryRouter>
        <div>
          <IncubationProgress project={project} isDark={false} currentStage={project.current_stage} onSelect={vi.fn()} />
          <IncubationBlueprintDock project={project} isDark={false} />
        </div>
      </MemoryRouter>
    );
    const all = [...document.querySelectorAll('[data-flow="stage"]')] as HTMLElement[];
    // 前 8 个是左侧流程条，后 8 个是蓝图胶囊（单源之后两边都是 8 项）
    expect(all.length).toBe(INCUBATION_STAGES.length * 2);
    const pick = (slice: HTMLElement[]) => slice.map((el) => ({
      key: el.getAttribute('data-stage-key') || '',
      state: el.getAttribute('data-stage-state') || '',
    }));
    const left = pick(all.slice(0, INCUBATION_STAGES.length));
    const right = pick(all.slice(INCUBATION_STAGES.length));
    expect(left.map((i) => i.key)).toEqual(INCUBATION_STAGES.map((s) => s.key));
    assertStageFlowParity(left, right);
  });
});

describe('f 「一键转正式书架」点击前就说清后果', () => {
  /* T-220 改口径：只说「不能一键撤回」等于没回答"想改怎么办"，
     所以 T-212 这条跟着收口——保留"不公开"（后果），追加"之后怎么改"（出路）。 */
  it('后果说明常驻可见：不公开、且说清之后可以改、可以另存重做', () => {
    render(
      <MemoryRouter>
        <IncubationBlueprintDock project={emptyProject()} isDark={false} />
      </MemoryRouter>
    );
    const note = screen.getByTestId('convert-consequence');
    expect(note.textContent).toMatch(/不公开/);
    expect(note.textContent).toContain('之后可以随时在作品里改');
    expect(note.textContent).toContain('另存一份新项目');
    expect(note.textContent).not.toContain('不能一键撤回');
  });
});

describe('h 最后保存超过 3 天：给中性提示', () => {
  const daysAgo = (n: number) => new Date(Date.now() - n * 86_400_000).toISOString();

  it('4 天前保存 → 出现「已有 4 天未保存」，不夸张不弹窗', () => {
    render(<AutoSaveIndicator status="idle" isDark={false} lastSavedAt={daysAgo(4)} />);
    const hint = screen.getByTestId('stale-save-hint');
    expect(hint.textContent).toContain('已有 4 天未保存');
  });

  it('阈值以内（1 天前）不打扰', () => {
    render(<AutoSaveIndicator status="idle" isDark={false} lastSavedAt={daysAgo(1)} />);
    expect(screen.queryByTestId('stale-save-hint')).toBeNull();
    expect(STALE_SAVE_DAYS).toBe(3);
  });
});
