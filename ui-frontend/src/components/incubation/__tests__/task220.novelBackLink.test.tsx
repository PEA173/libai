// @vitest-environment jsdom
/**
 * T-220 g/i：作品页 →「回到孵化项目」/「另存为新的孵化项目」
 *
 * 用户原话：「点『一键转正式书架』…建好后不能一键撤回 — 若是想修改怎么办？」
 *   g 作品页有「回到孵化项目」入口，点了真的导航到该项目
 *   i 「另存为新的孵化项目」真的建出新项目（新 id ≠ 原 id，原作品/原项目一字未改）
 *   附：找不到对应孵化项目时整块不渲染（不许画饼）
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import NovelBackToIncubation from '@/components/incubation/NovelBackToIncubation';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { BACK_TO_INCUBATION, SAVE_AS_NEW_INCUBATION } from '@/design-system/copy/plainCopy';
import type { IncubationProject } from '@/types/incubation';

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

function ProjectFixture(over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: 'ip_origin',
    project_name: '黑暗西游',
    status: 'completed_linked',
    current_step: 'workspace',
    current_stage: 'outline',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: { source: 'completed' },
    stage_contents: { world: { draft: '灵气复苏' } },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    blueprint: { title: '黑暗西游', intro: '简介', genre: '东方玄幻', channel: 'male', category: '东方玄幻' },
    linked_novel_id: 'nv_1',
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

function renderBack(novelId = 'nv_1') {
  return render(
    <MemoryRouter initialEntries={['/books/nv_1/settings']}>
      <NovelBackToIncubation novelId={novelId} isDark={false} />
      <LocationProbe />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  useIncubationStore.setState({ projects: [ProjectFixture()], isLoaded: true });
});

afterEach(() => {
  cleanup();
  useIncubationStore.setState({ projects: [], isLoaded: false });
});

describe('g 作品页 → 回到孵化项目', () => {
  it('入口存在，点了导航到该孵化项目的孵化工作区', async () => {
    renderBack();
    const back = screen.getByTestId('back-to-incubation');
    expect(back.textContent).toContain(BACK_TO_INCUBATION);
    fireEvent.click(back);
    await waitFor(() => expect(screen.getByTestId('loc').textContent).toBe('/incubate/ip_origin/workspace'));
  });

  it('作品页（作品设置页）真的挂载了这个入口', () => {
    const src = readFileSync(
      resolve(process.cwd(), 'src/views/bookshelf/BookSettings.tsx'),
      'utf8',
    );
    expect(src).toContain('NovelBackToIncubation');
    expect(src).toMatch(/<NovelBackToIncubation\b/);
  });

  it('找不到对应的孵化项目就整块不渲染（不留点了没反应的入口）', () => {
    useIncubationStore.setState({ projects: [ProjectFixture({ linked_novel_id: null })], isLoaded: true });
    renderBack();
    expect(screen.queryByTestId('novel-back-to-incubation')).toBeNull();
    expect(screen.queryByTestId('back-to-incubation')).toBeNull();
  });
});

describe('i 另存为新的孵化项目（重做路径）', () => {
  it('真的建出新项目：新 id ≠ 原 id，设定复制过来，原项目与作品一字未改', async () => {
    const origin = ProjectFixture();
    useIncubationStore.setState({ projects: [origin], isLoaded: true });
    const originSnapshot = JSON.parse(JSON.stringify(origin));
    renderBack();
    fireEvent.click(screen.getByTestId('save-as-new-incubation'));
    await waitFor(() => {
      expect(useIncubationStore.getState().projects.length).toBe(2);
    });
    const created = useIncubationStore.getState().projects.find((p) => p.project_id !== 'ip_origin')!;
    expect(created).toBeTruthy();
    expect(created.project_id).not.toBe('ip_origin');
    expect(created.project_name).toContain('黑暗西游');
    // 设定跟着走（这才是"另存一份去重做"）
    expect(created.blueprint.title).toBe('黑暗西游');
    expect((created.stage_contents as Record<string, { draft?: string }>).world?.draft).toBe('灵气复苏');
    expect(created.stage_progress.source).toBe('completed');
    // 新项目还没生成过作品：不许继承 linked_novel_id（否则它会显示"已生成"并跳到原作品）
    expect(created.linked_novel_id).toBeNull();
    // 原项目一字未改 → 原作品不受影响
    const originAfter = useIncubationStore.getState().projects.find((p) => p.project_id === 'ip_origin');
    expect(JSON.parse(JSON.stringify(originAfter))).toEqual(originSnapshot);
    // 建完直接落到新项目的孵化工作区
    await waitFor(() =>
      expect(screen.getByTestId('loc').textContent).toBe(`/incubate/${created.project_id}/workspace`),
    );
    expect(SAVE_AS_NEW_INCUBATION).toBe('另存为新的孵化项目');
  });

  it('说明文案写清「只复制设定、不动这本作品」', () => {
    renderBack();
    expect(screen.getByTestId('novel-back-to-incubation').textContent).toContain('这本作品不会被改动');
  });
});
