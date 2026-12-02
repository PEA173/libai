// @vitest-environment jsdom
/**
 * 这两个视图是「孵化项目与正式作品同级」这条决定的落地点。
 * 同级意味着：两者都能在侧栏里被发现、都能一键进入自己的工作上下文，
 * 而不是孵化退回书架的一个 tab（改造前的现状 /?tab=incubation）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
// vitest 未开 globals，jest-dom 匹配器须每个 jsdom 用例文件自行注册（同 ActivityBar.test.tsx:9）
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import NovelListView from '../sidebarViews/NovelListView';
import ProjectListView from '../sidebarViews/ProjectListView';
import type { Novel } from '@/types/models';
import type { IncubationProject } from '@/types/incubation';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const navigate = vi.fn();
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return { ...actual, useNavigate: () => navigate };
});

const novels = [
  { id: '42', title: '退潮第七天', status: 'writing', chapterCount: 3, wordCount: 12000 },
  { id: '7', title: '旧城灯火', status: 'completed', chapterCount: 17, wordCount: 84000 },
] as unknown as Novel[];

const projects = [
  {
    project_id: 'ip_a', project_name: '孵化·海雾列车', status: 'in_progress',
    current_stage: 'outline', archived: false, updated_at: '2026-09-28T10:00:00Z',
    linked_novel_id: null,
  },
  {
    project_id: 'ip_b', project_name: '孵化·废弃站台', status: 'completed_linked',
    current_stage: 'complete', archived: false, updated_at: '2026-09-27T10:00:00Z',
    linked_novel_id: '99',
  },
  {
    project_id: 'ip_c', project_name: '孵化·已归档的', status: 'not_started',
    current_stage: 'source', archived: true, updated_at: '2026-09-01T10:00:00Z',
    linked_novel_id: null,
  },
] as unknown as IncubationProject[];

const novelState = { novels, isInitialized: true, loadNovels: vi.fn() };
const projectState = { projects, isLoaded: true, loadError: null, loadProjects: vi.fn() };

vi.mock('@/stores/useNovelStore', () => ({
  useNovelStore: (sel: (s: typeof novelState) => unknown) => sel(novelState),
}));
vi.mock('@/stores/useIncubationStore', () => ({
  useIncubationStore: (sel: (s: typeof projectState) => unknown) => sel(projectState),
}));

function wrap(ui: ReactNode) {
  return render(<MemoryRouter initialEntries={['/']}><App>{ui}</App></MemoryRouter>);
}

beforeEach(() => { navigate.mockClear(); });

describe('NovelListView', () => {
  it('列出全部作品', () => {
    wrap(<NovelListView activeId="42" />);
    expect(screen.getByText('退潮第七天')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /旧城灯火/ })).toBeInTheDocument();
  });

  it('选中项带 aria-current', () => {
    wrap(<NovelListView activeId="42" />);
    expect(screen.getByRole('button', { name: /退潮第七天/ })).toHaveAttribute('aria-current', 'true');
  });

  it('点击作品跳章节编辑器', () => {
    wrap(<NovelListView activeId={null} />);
    fireEvent.click(screen.getByRole('button', { name: /旧城灯火/ }));
    expect(navigate).toHaveBeenCalledWith('/chapters/7');
  });

  it('数据未初始化时会触发 loadNovels', () => {
    novelState.isInitialized = false;
    wrap(<NovelListView activeId={null} />);
    expect(novelState.loadNovels).toHaveBeenCalled();
    novelState.isInitialized = true;
  });
});

describe('ProjectListView', () => {
  it('默认隐藏已归档项目', () => {
    wrap(<ProjectListView activeId={null} />);
    expect(screen.getByText('孵化·海雾列车')).toBeInTheDocument();
    expect(screen.queryByText('孵化·已归档的')).not.toBeInTheDocument();
  });

  it('已关联正式作品的项目带前缀标记（孵化完成后的去向必须可见）', () => {
    wrap(<ProjectListView activeId={null} />);
    expect(screen.getByRole('button', { name: /\[已转正式作品\] 孵化·废弃站台/ })).toBeInTheDocument();
  });

  it('点击项目跳孵化工作区', () => {
    wrap(<ProjectListView activeId={null} />);
    // 锚到行首：18626e8 给每行加了删除按钮，它的 aria-label 是「删除 <项目名>」，
    // 不限定行首就会同时命中两个 button——更糟的是它可能点到"删除"上去，
    // 那这条用例变成删项目而不是跳工作区，断言却照样能过。
    fireEvent.click(screen.getByRole('button', { name: /^孵化·海雾列车/ }));
    expect(navigate).toHaveBeenCalledWith('/incubate/ip_a/workspace');
  });

  it('阶段显示中文，不把英文 key 露给用户', () => {
    wrap(<ProjectListView activeId={null} />);
    expect(screen.getByText('主线大纲')).toBeInTheDocument();
    expect(screen.queryByText('outline')).not.toBeInTheDocument();
    expect(screen.queryByText('completed_linked')).not.toBeInTheDocument();
  });
});
