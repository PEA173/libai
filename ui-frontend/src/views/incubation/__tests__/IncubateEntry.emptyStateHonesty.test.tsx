// @vitest-environment jsdom
/**
 * /incubate 承载页不许在"库里明明有项目"时说「还没有孵化项目」。
 *
 * 现场（e2e 日志抓的）：地址已经是 /incubate/{id}/workspace，main 里却还是承载页——
 * 懒加载路由等 chunk 时 React 会把上一个页面留在屏幕上。那一屏写着"还没有"，
 * 而侧栏同一时刻列着 3 条。这不是两份数据，是**一份数据被渲染成了两句相反的话**。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import type { IncubationProject } from '@/types/incubation';

vi.mock('@/utils/idb', () => ({
  STORES: { INCUBATION_PROJECTS: 'incubation_projects' },
  getAll: vi.fn(async () => []),
  put: vi.fn(async () => {}),
  remove: vi.fn(async () => {}),
  clear: vi.fn(async () => {}),
  putBatch: vi.fn(async () => {}),
}));
vi.mock('@/api/incubationSync', () => ({
  incubationSyncApi: {
    getVersion: vi.fn(async () => ({ version: 1 })),
    getProjects: vi.fn(async () => ({ version: 1, projects: [] })),
    putProject: vi.fn(async () => ({ version: 2, ok: true })),
    deleteProject: vi.fn(async () => ({ version: 2, ok: true })),
  },
  isValidProjectJson: () => true,
}));
vi.mock('@/components/incubation/CreateProjectButton', () => ({
  default: () => <button type="button">新建孵化项目</button>,
}));

import { useIncubationStore } from '@/stores/useIncubationStore';
import IncubateEntry from '../IncubateEntry';

function p(over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: 'ip_1',
    project_name: '有货的项目',
    blueprint: { title: '', intro: '' },
    stage_contents: {},
    ai_content: {},
    current_stage: 'source',
    status: 'in_progress',
    archived: false,
    created_at: '2026-10-01T00:00:00.000Z',
    updated_at: '2026-10-02T00:00:00.000Z',
    ...over,
  } as unknown as IncubationProject;
}

function renderEntry() {
  return render(
    <MemoryRouter initialEntries={['/incubate']}>
      <IncubateEntry />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  useIncubationStore.setState({ projects: [], isLoaded: false, loadError: null } as any);
});

describe('/incubate 空态诚实性', () => {
  it('有活项目且已加载完 → 只许是转圈，不许说"还没有"', () => {
    useIncubationStore.setState({ projects: [p()], isLoaded: true } as any);
    renderEntry();
    expect(screen.queryByText('还没有孵化项目')).toBeNull();
    expect(document.querySelector('.ant-spin')).toBeTruthy();
  });

  it('一条都没有 → 才许说"还没有孵化项目"', () => {
    useIncubationStore.setState({ projects: [], isLoaded: true } as any);
    renderEntry();
    expect(screen.getByText('还没有孵化项目')).toBeInTheDocument();
  });

  it('全是已归档 → 说清"几条都已归档"，不要谎称一条都没有', () => {
    useIncubationStore.setState({ projects: [p({ archived: true }), p({ project_id: 'ip_2', archived: true })], isLoaded: true } as any);
    renderEntry();
    expect(screen.queryByText('还没有孵化项目')).toBeNull();
    expect(screen.getByText(/2 条都已归档/)).toBeInTheDocument();
  });

  it('加载失败也要给出路，而不是转圈转到天荒地老', () => {
    useIncubationStore.setState({ projects: [], isLoaded: false, loadError: '后端不可用' } as any);
    renderEntry();
    expect(screen.getByText('还没有孵化项目')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '新建孵化项目' })).toBeInTheDocument();
  });
});
