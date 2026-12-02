// @vitest-environment jsdom
/**
 * T-220 e/h/j：转正式书架之后「想改怎么办」
 *
 * 用户原话：「点『一键转正式书架』…建好后不能一键撤回 — 若是想修改怎么办？」
 *   e 步骤条与蓝图胶囊同源（assertStageFlowParity），并新增「有内容但未确认」在两处一致
 *   h 孵化项目已生成作品时，页面上有直达作品的入口
 *   j 新文案不含「不能一键撤回」这种含糊说法，且说清后续可改路径
 *   附：转完之后把作品 id 写回孵化项目（否则「回到孵化项目」永远找不到来路）
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { IncubationBlueprintDock } from '@/components/incubation/IncubationBlueprintDock';
import IncubationProgress from '@/components/incubation/IncubationProgress';
import { assertStageFlowParity } from '@/utils/stageFlow';
import { CONVERT_TO_NOVEL_CONSEQUENCE, NOVEL_LINKED_TAG, OPEN_PRODUCT_FROM_INCUBATION } from '@/design-system/copy/plainCopy';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useNovelStore } from '@/stores/useNovelStore';
import { novelApi } from '@/api/novel';
import type { IncubationProject } from '@/types/incubation';

vi.mock('@/api/novel', () => ({
  novelApi: { fromIncubation: vi.fn(async () => ({ data: { id: 'nv_t220' } })) },
  addNovel: vi.fn(),
}));
/* 建书载荷的字段映射另有单测；这里只验「建完之后有没有把 id 写回孵化项目」 */
vi.mock('@/utils/incubationToNovel', () => ({
  incubationToNovelPayload: vi.fn(() => ({ title: '黑暗西游' })),
}));
vi.mock('@/utils/idb', () => ({
  STORES: { INCUBATION_PROJECTS: 'incubation_projects' },
  put: vi.fn(async () => undefined),
  getAll: vi.fn(async () => []),
  remove: vi.fn(async () => undefined),
  clear: vi.fn(async () => undefined),
  putBatch: vi.fn(async () => undefined),
}));
vi.mock('@/api/incubationSync', () => ({
  isValidProjectJson: () => true,
  incubationSyncApi: {
    putProject: vi.fn(async () => ({ version: 1 })),
    deleteProject: vi.fn(async () => ({ version: 1 })),
    getProjects: vi.fn(async () => ({ version: 1, projects: [] })),
    getVersion: vi.fn(async () => ({ version: 1 })),
  },
}));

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
      matches: false,
      media: q,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
});

beforeEach(() => {
  useNovelStore.setState({ novels: [], isInitialized: true } as never);
  useIncubationStore.setState({ projects: [], isLoaded: true });
});

afterEach(async () => {
  /* 这个文件会走"建书 → 写回项目"的真实链路，其中 pushProject 是 fire-and-forget。
     不在这里把它冲干净，它会在环境拆掉之后才落地并触发一次 React flush，
     于是 vitest 记一个 "window is not defined" 的 Uncaught Exception（假红来源）。 */
  await act(async () => {
    await new Promise<void>((resolve) => {
      setTimeout(resolve, 20);
    });
  });
  cleanup();
  vi.clearAllMocks();
  useIncubationStore.setState({ projects: [], isLoaded: false });
});

function makeProject(over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: 'ip_t220e',
    project_name: '测试孵化项目',
    status: 'in_progress',
    current_step: 'workspace',
    current_stage: 'title',
    source_selection_status: 'confirmed',
    selected_sources: [],
    source_processing_status: {},
    stage_progress: {},
    stage_contents: {},
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    blueprint: { title: '黑暗西游', intro: '', genre: '东方玄幻', channel: 'male', category: '东方玄幻' },
    linked_novel_id: null,
    archived: false,
    created_at: '2026-10-01T00:00:00.000Z',
    updated_at: '2026-10-01T00:00:00.000Z',
    last_saved_at: null,
    ...over,
  } as unknown as IncubationProject;
}

function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc">{loc.pathname}</div>;
}

describe('e 步骤条与蓝图胶囊同源（含「有内容但未确认」）', () => {
  it('8 + 8 项逐项相等：state 与 checkStatus 都一致', () => {
    const project = makeProject({
      current_stage: 'title',
      // source = 你确认完成；world = 有内容但没确认（两处必须都记成 content_only）
      stage_progress: { source: 'completed' },
      stage_contents: { world: { draft: '灵气复苏，宗门林立' } } as never,
    });
    render(
      <MemoryRouter>
        <div>
          <IncubationProgress project={project} isDark={false} currentStage={project.current_stage} onSelect={vi.fn()} />
          <IncubationBlueprintDock project={project} isDark={false} />
        </div>
      </MemoryRouter>,
    );
    const all = [...document.querySelectorAll('[data-flow="stage"]')] as HTMLElement[];
    expect(all.length).toBe(16);
    const pick = (slice: HTMLElement[]) =>
      slice.map((el) => ({
        key: el.getAttribute('data-stage-key') || '',
        state: el.getAttribute('data-stage-state') || '',
        checkStatus: el.getAttribute('data-stage-check') || '',
      }));
    const left = pick(all.slice(0, 8));
    const right = pick(all.slice(8));
    assertStageFlowParity(left, right);
    // 「有内容但未确认」在两处都是 content_only
    expect(left.find((i) => i.key === 'world')?.checkStatus).toBe('content_only');
    expect(right.find((i) => i.key === 'world')?.checkStatus).toBe('content_only');
    // 「你确认完成」在两处都是 confirmed
    expect(left.find((i) => i.key === 'source')?.checkStatus).toBe('confirmed');
    expect(right.find((i) => i.key === 'source')?.checkStatus).toBe('confirmed');
  });
});

describe('h 已生成作品时：孵化页有直达作品的入口', () => {
  it('状态标签 + 「进入作品」按钮，点击真的跳到该作品', async () => {
    const project = makeProject({ status: 'completed_linked', linked_novel_id: 'nv_9' });
    render(
      <MemoryRouter initialEntries={['/incubate/ip_t220e/workspace']}>
        <AntdApp>
          <IncubationBlueprintDock project={project} isDark={false} />
          <LocationProbe />
        </AntdApp>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('novel-linked-tag').textContent).toBe(NOVEL_LINKED_TAG);
    const open = screen.getByTestId('open-linked-novel');
    expect(open.textContent).toContain(OPEN_PRODUCT_FROM_INCUBATION);
    fireEvent.click(open);
    await waitFor(() => expect(screen.getByTestId('loc').textContent).toBe('/chapters/nv_9'));
    // 已经生成过就不再给「一键转」（否则会悄悄建出第二本书）
    expect(screen.queryByRole('button', { name: /一键转正式书架/ })).toBeNull();
  });
});

describe('j 转书架后的文案：不含「不能一键撤回」，说清后续可改路径', () => {
  it('常驻说明与悬停说明都是新口径', () => {
    render(
      <MemoryRouter>
        <IncubationBlueprintDock project={makeProject()} isDark={false} />
      </MemoryRouter>,
    );
    const note = screen.getByTestId('convert-consequence');
    const text = note.textContent || '';
    expect(text).not.toContain('不能一键撤回');
    expect(text).toContain('会生成正式作品并进入你的书架');
    expect(text).toContain('之后可以随时在作品里改');
    expect(text).toContain('另存一份新项目');
    expect(text).toContain('原作品不受影响');
    // 不公开/不上传这两条 T-212 的后果说明必须保住
    expect(text).toContain('不公开');
    expect(text).toContain('不上传任何平台');
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('之后可以随时在作品里改');
  });

  it('已生成作品后，说明换成回流路径，而不是继续讲"能不能撤回"', () => {
    render(
      <MemoryRouter>
        <IncubationBlueprintDock project={makeProject({ status: 'completed_linked', linked_novel_id: 'nv_9' })} isDark={false} />
      </MemoryRouter>,
    );
    const text = screen.getByTestId('convert-consequence').textContent || '';
    expect(text).toContain('已生成正式作品');
    expect(text).toContain('回到孵化项目');
    expect(text).toContain('原作品不受影响');
    expect(text).not.toContain('不能一键撤回');
  });
});

describe('附：转完之后把作品 id 写回孵化项目', () => {
  it('点确认 → linked_novel_id 落库、status=completed_linked', async () => {
    const project = makeProject();
    useIncubationStore.setState({ projects: [project], isLoaded: true });
    render(
      <MemoryRouter>
        <AntdApp>
          <IncubationBlueprintDock project={project} isDark={false} />
          <LocationProbe />
        </AntdApp>
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: /一键转正式书架/ }));
    fireEvent.click(await screen.findByRole('button', { name: /确认立即建书并导入设定/ }));
    await waitFor(() => {
      const stored = useIncubationStore.getState().projects.find((p) => p.project_id === project.project_id);
      expect(stored?.linked_novel_id).toBe('nv_t220');
      expect(stored?.status).toBe('completed_linked');
    });
    expect((novelApi.fromIncubation as unknown as { mock: { calls: unknown[] } }).mock.calls.length).toBe(1);
    await waitFor(() => expect(screen.getByTestId('loc').textContent).toBe('/chapters/nv_t220'));
  });
});