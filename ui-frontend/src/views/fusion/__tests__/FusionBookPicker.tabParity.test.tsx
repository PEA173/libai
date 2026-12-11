// @vitest-environment jsdom
/**
 * 熔炉榜单页签 == AI 扫榜页签（用户要求「对齐成扫榜的完整页签」）。
 *
 * 以前熔炉只看后端 rankTypes：七猫只给 6 个榜（没有女频那五个）、起点没有 8 个榜。
 * 扫榜有、熔炉没有，同一平台点进去看到的是残缺的一套。后来为「对齐」又凭印象
 * 多加了番茄「男频完本榜」——扫榜频道表里根本没有这个榜，2026-12-11 已删掉。
 * 现在两边读同一张 `@/constants/rankingBoards` 表，这里逐项比对：
 *   1) 每个平台的页签文字 / 顺序与表完全一致；
 *   2) 点下去发出的 rank_type / gender 就是表里写的；
 *   3) 带频道切换：番茄女频 → 切七猫仍落在女频榜；
 *   4) 表外平台（后端新增、前端没登记）仍回落到 rankTypes，不会空白。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { ReactNode } from 'react';
import { RANKING_PLATFORMS, findRankingPlatform } from '@/constants/rankingBoards';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  MemoryRouter: ({ children }: { children: ReactNode }) => children,
}));

const getRanking = vi.fn();
vi.mock('@/services/rankingApi', () => ({
  getRanking: (...args: unknown[]) => getRanking(...args),
  getPlatforms: vi.fn().mockResolvedValue([
    { id: 'fanqie', name: '番茄小说', rankTypes: ['阅读榜', '新书榜', '完本榜', '短故事'] },
    { id: 'qimao', name: '七猫中文网', rankTypes: ['大热榜·日', '大热榜·月', '新书榜', '收藏榜', '更新榜', '完结榜'] },
    { id: 'qidian', name: '起点中文网', rankTypes: ['月票榜', '畅销榜'] },
    { id: 'jjwxc', name: '晋江文学城', rankTypes: ['总分榜', '月榜'] },
    { id: 'faloo', name: '飞卢小说', rankTypes: ['鲜花榜', '月票榜'] },
    // 表外平台：前端没登记，只能回落 rankTypes
    { id: 'brandnew', name: '新接入平台', rankTypes: ['总榜', '潜力榜'] },
  ]),
}));

vi.mock('@/api/fanqieSiteSearch', () => ({ searchFanqieBooks: vi.fn() }));

vi.mock('@/api/downloader', () => ({
  getNovelChapters: vi.fn().mockResolvedValue({ chapters: [], total: 0 }),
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
  return { useNovelStore: (sel: any) => sel(state) };
});

vi.mock('@/stores/useFusionStore', () => {
  const state = { createSession: vi.fn() };
  return { useFusionStore: (sel: any) => sel(state) };
});

import FusionBookPicker from '../FusionBookPicker';

function book(i: number, platform: string) {
  return {
    id: `b${i}`, bookId: `b${i}`, rank: i, name: `榜单书 ${i}`, author: '作者',
    category: '玄幻脑洞', words: 1000, status: '连载中', platform, heat: 1,
    heatTrend: 'stable' as const, collectionCount: 0, rating: 0, tags: [], description: '简介',
  };
}

function paged(platform: string) {
  return (...args: unknown[]) => {
    const limit = Number(args[5] ?? 30);
    const offset = Number(args[6] ?? 0);
    const all = Array.from({ length: 12 }, (_, i) => book(i + 1, platform));
    return Promise.resolve({ books: all.slice(offset, offset + limit), total: 12 });
  };
}

async function renderPicker() {
  render(<FusionBookPicker open onClose={() => {}} />);
  await waitFor(() => expect(screen.getByText('榜单书 1')).toBeInTheDocument());
}

/**
 * 当前界面上「页签行」里的按钮文字，按 DOM 顺序。
 * antd 会在两个汉字之间插一个空格（「月 榜」），这里统一去掉空白再比，
 * 比的是页签本身，不是 typography 细节。
 */
function strip(s: string): string {
  return s.replace(/\s+/g, '');
}

function tabLabels(): string[] {
  const count = screen.getByTestId('fusion-board-count');
  const tabsRow = count.parentElement!.children[1] as HTMLElement;
  return Array.from(tabsRow.querySelectorAll('button')).map((b) => strip(b.textContent || ''));
}

function tabLabelsOf(platformId: string): string[] {
  return Object.values(findRankingPlatform(platformId)!.tabs).map((t) => strip(t.label));
}

beforeEach(() => {
  getRanking.mockReset();
  getRanking.mockImplementation(paged('fanqie'));
});

afterEach(() => {
  cleanup();
});

describe('页签与 AI 扫榜逐项一致', () => {
  it('番茄：5 个页签与扫榜一致，不再多出「男频完本榜」', async () => {
    await renderPicker();
    const expected = tabLabelsOf('fanqie');
    await waitFor(() => expect(tabLabels()).toEqual(expected));
    expect(expected).toHaveLength(5);
    expect(expected).not.toContain('男频完本榜');
    expect(expected).toContain('短故事');
  });

  it('七猫：补齐女频五个榜（扫榜有、熔炉以前没有）', async () => {
    await renderPicker();
    fireEvent.click(screen.getByRole('button', { name: '七猫中文网' }));
    const expected = tabLabelsOf('qimao');
    await waitFor(() => expect(tabLabels()).toEqual(expected));
    expect(expected).toContain('女频大热榜');
    expect(expected).toContain('女频完结榜');
  });

  it('起点 / 飞卢 / 晋江：页签数与扫榜表一致', async () => {
    await renderPicker();
    for (const p of RANKING_PLATFORMS.filter((x) => ['qidian', 'faloo', 'jjwxc'].includes(x.id))) {
      fireEvent.click(screen.getByRole('button', { name: p.label }));
      const expected = tabLabelsOf(p.id);
      await waitFor(() => expect(tabLabels()).toEqual(expected));
    }
  });

  it('点女频榜发出的 rank_type / gender 就是表里写的', async () => {
    await renderPicker();
    fireEvent.click(screen.getByRole('button', { name: '七猫中文网' }));
    getRanking.mockClear();
    fireEvent.click(await screen.findByRole('button', { name: '女频更新榜' }));
    await waitFor(() => {
      const call = getRanking.mock.calls.at(-1);
      expect(call?.[0]).toBe('qimao');
      expect(call?.[1]).toBe('更新榜');
      expect(call?.[2]).toBeUndefined();
      expect(call?.[3]).toBe('female');
    });
  });

  it('换平台保留频道：番茄女频 → 七猫仍落在女频榜', async () => {
    await renderPicker();
    fireEvent.click(screen.getByRole('button', { name: '女频阅读榜' }));
    getRanking.mockClear();
    fireEvent.click(screen.getByRole('button', { name: '七猫中文网' }));
    await waitFor(() => {
      const call = getRanking.mock.calls.at(-1);
      expect(call?.[0]).toBe('qimao');
      expect(call?.[3]).toBe('female');
    });
    // 选中的页签是七猫女频第一个榜，而不是从男频大热榜重新开始
    const femaleHot = await screen.findByRole('button', { name: '女频大热榜' });
    expect(femaleHot.className).toContain('ant-btn-primary');
  });

  it('表外平台仍回落 rankTypes，不变成空白', async () => {
    await renderPicker();
    fireEvent.click(screen.getByRole('button', { name: '新接入平台' }));
    await waitFor(() => expect(tabLabels()).toEqual(['总榜', '潜力榜']));
    expect(getRanking.mock.calls.at(-1)?.[1]).toBe('总榜');
  });
});
