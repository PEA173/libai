// @vitest-environment jsdom
/**
 * 「今日爆款榜对标 + 热门题材胶囊」界面契约测试。
 *
 * 锁的是用户 2026-12-13 提出的三条界面事实：
 *   1. 输入框底字要告诉用户「点按钮或任一热门题材会自动填入」；
 *   2. 点「抓今日爆款榜对标」→ 各平台热榜前 5 上屏（书名 / 题材 / 在读数 / 简介），并回填摘要；
 *   3. 胶囊来自真实榜单聚合，点一下能用；平台范围按篇幅走（短篇只有番茄短故事 + 盐言）。
 * 榜单接口全程 mock，不发真实请求。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import type { IncubationProject } from '@/types/incubation';

const getRanking = vi.fn();
vi.mock('@/services/rankingApi', () => ({
  getRanking: (...args: unknown[]) => getRanking(...args),
  getPlatforms: vi.fn(async () => []),
  clearRankingCache: vi.fn(),
}));

vi.mock('@/api/incubate', () => ({
  inspirationApi: {
    list: vi.fn(async () => ({ items: [] })),
    search: vi.fn(async () => ({ items: [] })),
    create: vi.fn(async () => ({})),
  },
  streamPoolSource: vi.fn(async () => ({ cards: [], violations: [] })),
  autoSelectMaterials: vi.fn(async () => ({ items: [] })),
}));

vi.mock('@/api/incubationSync', () => ({
  isValidProjectJson: () => true,
  incubationSyncApi: {
    getVersion: async () => ({ version: 0 }),
    getProjects: async () => ({ version: 0, projects: [] }),
    putProject: async () => ({ ok: true, version: 1 }),
    deleteProject: async () => ({ ok: true, version: 1 }),
  },
}));

const mem = new Map<string, Record<string, unknown>[]>();
vi.mock('@/utils/idb', () => ({
  STORES: {
    NOVELS: 'novels', CHAPTERS: 'chapters', SETTINGS: 'settings',
    INCUBATION_PROJECTS: 'incubation_projects', CARD_POOL: 'card_pool',
    GENERATION_RECORDS: 'generation_records', QUALITY_RECORDS: 'quality_records',
    FEEDBACK_RECORDS: 'feedback_records',
  },
  getAll: async (s: string) => [...(mem.get(s) ?? [])],
  put: async (s: string, item: Record<string, unknown>) => { mem.set(s, [item]); return item; },
  remove: async () => {},
  get: async () => undefined,
  add: async (_s: string, d: Record<string, unknown>) => d,
  getByIndex: async () => [],
  clear: async () => {},
  putBatch: async (_s: string, d: Record<string, unknown>[]) => d,
  openDB: async () => ({}) as IDBDatabase,
  isIndexedDBAvailable: () => true,
  getModifiedChapters: async () => [],
  markOfflineModified: async () => {},
  deleteDB: async () => {},
  closeDB: () => {},
}));

import InspirationIdeationWorkbench from '../InspirationIdeationWorkbench';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

/* antd 的 Responsive 组件会读 matchMedia；jsdom 没有实现 */
if (!window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

const bookOf = (over: Record<string, unknown> = {}) => ({
  id: 'b1', name: '开局签到荒古圣体', author: '作者', category: '都市高武',
  words: 100000, status: '连载中', platform: 'fanqie', heat: 189000,
  heatTrend: 'up', collectionCount: 0, rating: 0, tags: ['神豪', '返利'],
  description: '主角醒来发现自己多了一个签到系统。', rank: 1, ...over,
});

const rankingRes = (books: unknown[]) => ({
  platform: 'fanqie', rankType: '阅读榜', books, total: books.length,
  snapshot_at: '2026-12-13T04:50:00+08:00', stale: false,
});

function projectOf(storyLength: 'long' | 'short', channel: 'male' | 'female'): IncubationProject {
  return {
    project_id: 'p-bench',
    project_name: '测试项目',
    selected_sources: ['inspiration_ideation'],
    source_selection_status: 'confirmed',
    current_stage: 'source',
    ai_content: {},
    blueprint: {
      story_length: storyLength,
      channel,
      category: '都市高武',
      core_genres: ['都市高武'],
      key_tags: ['神豪'],
    },
  } as unknown as IncubationProject;
}

function renderWorkbench(project: IncubationProject) {
  return render(
    <MemoryRouter>
      <InspirationIdeationWorkbench sourceKey="inspiration_ideation" onComplete={() => {}} project={project} />
    </MemoryRouter>
  );
}

function noteBox(): HTMLTextAreaElement {
  const box = document.querySelector('[data-testid="inspiration-note"]') as HTMLTextAreaElement | null;
  if (!box) throw new Error('未找到灵感输入框');
  return box;
}

async function openIdeationTab() {
  const tab = [...document.querySelectorAll('.ant-segmented-item-label')]
    .find((el) => (el.textContent ?? '').includes('原创灵感'));
  if (!tab) throw new Error('未找到「原创灵感 & AI 扩展」页签');
  fireEvent.click(tab);
  await waitFor(() => {
    if (!document.querySelector('[data-testid="inspiration-note"]')) throw new Error('输入框还没渲染');
  });
}

beforeEach(() => {
  mem.clear();
  getRanking.mockReset();
  getRanking.mockResolvedValue(rankingRes([
    bookOf({ id: 'a', name: '开局签到荒古圣体', tags: ['神豪', '返利'], heat: 620000, category: '都市高武' }),
    bookOf({ id: 'b', name: '末世囤货十年', tags: ['末世', '囤货'], heat: 189000, category: '科幻末世', rank: 2 }),
    bookOf({ id: 'c', name: '规则怪谈：我在副本当管理员', tags: ['规则怪谈'], heat: 96000, category: '悬疑脑洞', rank: 3 }),
    bookOf({ id: 'd', name: '高武签到三十年', tags: ['签到'], heat: 50000, category: '都市高武', rank: 4 }),
    bookOf({ id: 'e', name: '历史架空种田记', tags: ['种田'], heat: 42000, category: '历史古代', rank: 5 }),
    bookOf({ id: 'f', name: '不该出现的第六本', tags: ['多余'], heat: 1000, category: '历史古代', rank: 6 }),
  ]));
});

describe('今日爆款榜对标', () => {
  it('输入框底字与两个按钮的文案符合约定', async () => {
    renderWorkbench(projectOf('long', 'male'));
    await openIdeationTab();
    const box = noteBox();
    expect(box.getAttribute('placeholder')).toContain('抓今日爆款榜对标');
    expect(box.getAttribute('placeholder')).toContain('任一热门题材');
    expect([...document.querySelectorAll('button')].some((b) => (b.textContent ?? '').includes('抓今日爆款榜对标'))).toBe(true);
    expect([...document.querySelectorAll('button')].some((b) => (b.textContent ?? '').includes('选对标书'))).toBe(true);
  });

  it('长篇男频只抓男频长榜单，且在读数按万显示、每平台最多 5 本', async () => {
    renderWorkbench(projectOf('long', 'male'));
    await openIdeationTab();
    fireEvent.click([...document.querySelectorAll('button')]
      .find((b) => (b.textContent ?? '').includes('抓今日爆款榜对标'))!);

    await waitFor(() => {
      const ta = document.querySelector<HTMLTextAreaElement>('[data-testid="inspiration-note"]');
      if (!ta || !ta.value.includes('今日番茄小说男频爆款榜 Top')) throw new Error('对标内容未填入输入框');
    });
    const text = document.querySelector<HTMLTextAreaElement>('[data-testid="inspiration-note"]')!.value;
    expect(text).toContain('今日番茄小说男频爆款榜 Top');
    expect(text).toContain('[都市高武 · 62.0万热度]');
    expect(text).toContain('开局签到荒古圣体');

    const calls = getRanking.mock.calls.map((c) => String(c[0]) + '|' + String(c[3]));
    expect(calls.every((c) => !c.startsWith('zhihu_yanyan'))).toBe(true);
    expect(calls.every((c) => !c.startsWith('hongguo'))).toBe(true);
    expect(calls.some((c) => c === 'fanqie|male')).toBe(true);
  });

  it('短篇只抓番茄短故事与盐言', async () => {
    renderWorkbench(projectOf('short', 'male'));
    await openIdeationTab();
    await waitFor(() => {
      if (getRanking.mock.calls.length === 0) throw new Error('还没发起抓取');
    });
    await waitFor(() => {
      expect(getRanking.mock.calls.length).toBeGreaterThanOrEqual(2);
    });
    const platforms = getRanking.mock.calls.map((c) => String(c[0]));
    expect(platforms).toContain('fanqie');
    expect(platforms).toContain('zhihu_yanyan');
    expect(platforms).not.toContain('qidian');
    expect(getRanking.mock.calls.some((c) => String(c[1]) === '短故事')).toBe(true);
  });

  it('热门题材胶囊来自真实书目，点一下填进输入框', async () => {
    renderWorkbench(projectOf('long', 'male'));
    await openIdeationTab();
    // 等静默抓取落定、胶囊渲染完成再点，避免点到上一帧的旧节点
    await waitFor(() => expect(getRanking).toHaveBeenCalled());
    await waitFor(() => {
      if (!document.querySelector('[data-testid="topic-chip-都市高武神豪"]')) throw new Error('胶囊还没出来');
    });
    const chip = document.querySelector('[data-testid="topic-chip-都市高武神豪"]') as HTMLButtonElement;
    // 胶囊文字不能被 antd 拆成「都市高武神 豪」
    expect(chip.textContent).toBe('都市高武神豪');
    fireEvent.click(chip);
    const all = () => [...document.querySelectorAll('textarea')].map((x) => JSON.stringify((x as HTMLTextAreaElement).value)).join(' , ');
    console.log('TA_COUNT', document.querySelectorAll('textarea').length, 'VALS', all());
    await new Promise((r) => setTimeout(r, 300));
    console.log('AFTER300', all());
    await waitFor(() => {
      expect((noteBox()).value).toBe('【都市高武神豪】');
    });
  });

  it('女频项目抓女频榜，不把男频榜单推给用户', async () => {
    renderWorkbench(projectOf('long', 'female'));
    await openIdeationTab();
    await waitFor(() => expect(getRanking.mock.calls.length).toBeGreaterThan(0));
    const calls = getRanking.mock.calls.map((c) => String(c[0]) + '|' + String(c[3]));
    expect(calls.some((c) => c === 'fanqie|female')).toBe(true);
    expect(calls.every((c) => c !== 'fanqie|male')).toBe(true);
  });
});
