// @vitest-environment jsdom
/**
 * 熔炼选书草稿固化错字回归（2026-12-20）：
 * 后端修好书名（「让我夫考试」→「让我去考试」）后，localStorage 草稿
 * libai_fusion_picker_draft_v1 里已选书的旧 title 仍原样显示。
 * 修复：新列表（榜单/搜索/我的书籍）到达后按 id 对账刷新已选书元数据，
 * 并写回草稿；本地 text/segments 保留，跨平台/跨来源同 id 不误刷。
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { ReactNode } from 'react';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  MemoryRouter: ({ children }: { children: ReactNode }) => children,
}));

const getRanking = vi.fn();
vi.mock('@/services/rankingApi', () => ({
  getRanking: (...args: unknown[]) => getRanking(...args),
  getPlatforms: vi.fn().mockResolvedValue([]),
}));

vi.mock('@/api/fanqieSiteSearch', () => ({
  searchFanqieBooks: vi.fn(),
}));

vi.mock('@/api/downloader', () => ({
  getNovelChapters: vi.fn().mockResolvedValue({ chapters: [], total: 100 }),
  getChapterContent: vi.fn(),
}));

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: vi.fn().mockResolvedValue({ data: { skills: [] } }),
    builtinDetail: vi.fn().mockResolvedValue({ data: { content: '' } }),
  },
}));

vi.mock('@/stores/useNovelStore', () => {
  const state = { novels: [], loadNovels: vi.fn() };
  const useNovelStore = (sel: any) => sel(state);
  return { useNovelStore };
});

vi.mock('@/stores/useFusionStore', () => {
  const state = { createSession: vi.fn() };
  const useFusionStore = (sel: any) => sel(state);
  return { useFusionStore };
});

const STALE_TITLE = '全球死考：刚下刑场你让我夫考试';
const FRESH_TITLE = '全球死考：刚下刑场你让我去考试';

function pickerBook(over: Record<string, unknown> = {}) {
  return {
    id: 'b1', title: STALE_TITLE, author: '旧作者', category: '悬疑脑洞',
    description: '旧简介让我夫考试', source: 'ranking', platform: 'fanqie',
    ...over,
  } as any;
}

describe('reconcilePickerSelectedData 草稿对账', () => {
  afterEach(() => cleanup());

  it('同 id 新列表刷新 title/author/description，本地 text 保留', async () => {
    const { reconcilePickerSelectedData } = await import('../FusionBookPicker');
    const selected = { b1: pickerBook({ text: '本地正文', cover: 'old.png' }) };
    const fresh = [pickerBook({
      title: FRESH_TITLE, author: '我爱吃猫片哇',
      description: '新简介让我去考试', cover: '',
    })];
    const next = reconcilePickerSelectedData(selected, fresh);
    expect(next.b1.title).toBe(FRESH_TITLE);
    expect(next.b1.author).toBe('我爱吃猫片哇');
    expect(next.b1.description).toBe('新简介让我去考试');
    expect(next.b1.text).toBe('本地正文');
    expect(next.b1.cover).toBe('old.png'); // 空字段不覆盖
  });

  it('跨平台/跨来源同 id 不误刷，无变化返回原引用', async () => {
    const { reconcilePickerSelectedData } = await import('../FusionBookPicker');
    const selected = { b1: pickerBook() };
    expect(reconcilePickerSelectedData(selected, [
      pickerBook({ title: '别平台的书', platform: 'qidian' }),
    ])).toBe(selected);
    expect(reconcilePickerSelectedData(selected, [
      pickerBook({ title: '我的作品', source: 'mine', platform: undefined }),
    ])).toBe(selected);
    expect(reconcilePickerSelectedData(selected, [pickerBook()])).toBe(selected);
    expect(reconcilePickerSelectedData(selected, [])).toBe(selected);
  });

  it('草稿旧错字在新榜单到达后消失并写回 localStorage', async () => {
    // 草稿在模块加载时读入：先注入旧错字草稿，再重置模块动态 import
    localStorage.setItem('libai_fusion_picker_draft_v1', JSON.stringify({
      selected: ['b1'],
      data: { b1: pickerBook() },
      chapterScopes: { b1: { start: 1, end: 10 } },
      introOnly: {},
      customPrompt: '',
    }));
    getRanking.mockResolvedValue({
      books: [{
        id: 'b1', bookId: 'b1', rank: 1, name: FRESH_TITLE,
        author: '我爱吃猫片哇', category: '悬疑脑洞', platform: 'fanqie',
        description: '新简介', tags: [], heat: 1,
      }],
      total: 1,
    });
    vi.resetModules();
    const { default: FusionBookPicker } = await import('../FusionBookPicker');
    render(<FusionBookPicker open onClose={() => {}} />);

    await waitFor(() => expect(screen.queryByText(STALE_TITLE)).not.toBeInTheDocument());
    expect(screen.getAllByText(FRESH_TITLE).length).toBeGreaterThan(0);
    await waitFor(() => {
      const draft = JSON.parse(localStorage.getItem('libai_fusion_picker_draft_v1') || '{}');
      expect(draft.data.b1.title).toBe(FRESH_TITLE);
    });
  });
});
