// @vitest-environment jsdom
/**
 * 「AI 帮我扩展」并入「原创灵感」同一张卡的契约测试（2026-12-13 用户指定）。
 *
 * 锁的是合并后的四件事：
 *   1. 整页只有一个输入框，第二个「你想让 AI 围绕什么发散」与第二张卡标题都不再存在；
 *   2. 输入框那段话就是扩展方向（为空则按钮显示「AI 自由发散」）；
 *   3. 今日爆款榜只抓一次，生成请求里自动带上同一份榜单文本，不再单独抓第二次；
 *   4. 生成数量常显在主按钮旁；方案卡与「完成本步并继续」都落在这张卡里。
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

const streamPoolSource = vi.fn();
vi.mock('@/api/incubate', () => ({
  inspirationApi: {
    list: vi.fn(async () => ({ items: [] })),
    search: vi.fn(async () => ({ items: [] })),
    create: vi.fn(async () => ({})),
  },
  streamPoolSource: (...args: unknown[]) => streamPoolSource(...args),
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

function projectOf(): IncubationProject {
  return {
    project_id: 'p-merged',
    project_name: '合并测试项目',
    selected_sources: ['inspiration_ideation'],
    source_selection_status: 'confirmed',
    current_stage: 'source',
    ai_content: {
      // 预置 3 条灵感：让「完成本步」不必走二次确认
      source_cards: [1, 2, 3].map((i) => ({
        type: 'inspiration',
        id: `insp_${i}`,
        title: `已有灵感 ${i}`,
        content: `已有灵感的正文 ${i}`,
        added_at: '2026-12-13T04:00:00.000Z',
      })),
    },
    blueprint: {
      story_length: 'long',
      channel: 'male',
      category: '都市高武',
      core_genres: ['都市高武'],
      key_tags: ['神豪'],
    },
  } as unknown as IncubationProject;
}

function renderWorkbench(project: IncubationProject, onComplete = () => {}) {
  return render(
    <MemoryRouter>
      <InspirationIdeationWorkbench sourceKey="inspiration_ideation" onComplete={onComplete} project={project} />
    </MemoryRouter>
  );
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

function noteBox(): HTMLTextAreaElement {
  const box = document.querySelector('[data-testid="inspiration-note"]') as HTMLTextAreaElement | null;
  if (!box) throw new Error('未找到灵感输入框');
  return box;
}

function buttonByText(text: string): HTMLButtonElement {
  const btn = [...document.querySelectorAll('button')].find((b) => (b.textContent ?? '').includes(text));
  if (!btn) throw new Error(`未找到按钮「${text}」`);
  return btn as HTMLButtonElement;
}

beforeEach(() => {
  mem.clear();
  getRanking.mockReset();
  streamPoolSource.mockReset();
  getRanking.mockResolvedValue(rankingRes([
    bookOf({ id: 'a', name: '开局签到荒古圣体', tags: ['神豪', '返利'], heat: 620000, category: '都市高武' }),
    bookOf({ id: 'b', name: '末世囤货十年', tags: ['末世', '囤货'], heat: 189000, category: '科幻末世', rank: 2 }),
  ]));
  streamPoolSource.mockResolvedValue({
    cards: [{ title: '方案甲', content: '方案甲的正文', category: 'gold_finger' }],
    violations: [],
  });
});

describe('AI 扩展并入原创灵感单卡', () => {
  it('整页只有一个输入框，第二张卡与它的标题都不再存在', async () => {
    renderWorkbench(projectOf());
    await openIdeationTab();
    expect(document.querySelectorAll('textarea')).toHaveLength(1);
    expect(noteBox()).toBeTruthy();
    const body = document.body.textContent ?? '';
    expect(body).not.toContain('AI 帮我扩展');
    expect(body).not.toContain('你想让 AI 围绕什么发散');
    expect(body).not.toContain('引用今日爆款对标');
  });

  it('输入框那段话就是扩展方向：按钮文案随有无文字切换', async () => {
    renderWorkbench(projectOf());
    await openIdeationTab();
    expect(buttonByText('AI 自由发散')).toBeTruthy();

    fireEvent.change(noteBox(), { target: { value: '主角靠给人试毒赚钱升级' } });
    await waitFor(() => expect(buttonByText('AI 围绕这段扩展')).toBeTruthy());
  });

  it('生成时把输入框文字与上方那份榜单一起带上，不重复抓榜', async () => {
    renderWorkbench(projectOf());
    await openIdeationTab();
    await waitFor(() => expect(getRanking).toHaveBeenCalled());
    const callsAfterGrab = getRanking.mock.calls.length;

    fireEvent.change(noteBox(), { target: { value: '主角靠给人试毒赚钱升级' } });
    fireEvent.click(buttonByText('AI 围绕这段扩展'));

    await waitFor(() => expect(streamPoolSource).toHaveBeenCalled());
    const options = streamPoolSource.mock.calls[0][4] as { custom_prompt: string };
    expect(options.custom_prompt).toContain('主角靠给人试毒赚钱升级');
    expect(options.custom_prompt).toContain('今日爆款对标');
    expect(options.custom_prompt).toContain('开局签到荒古圣体');
    // 抓榜次数不因生成而增加：整页只抓这一份
    expect(getRanking.mock.calls.length).toBe(callsAfterGrab);
  });

  it('生成数量常显在主按钮旁，方案卡与完成按钮都落在这张卡里', async () => {
    let completed = false;
    renderWorkbench(projectOf(), () => { completed = true; });
    await openIdeationTab();
    // 不展开「高级设置」也能看到数量选择
    expect(document.body.textContent).toContain('生成数量');
    const countInput = document.querySelector<HTMLInputElement>('input[aria-label="生成数量"]');
    expect(countInput?.value).toBe('3');

    fireEvent.change(noteBox(), { target: { value: '试毒升级' } });
    fireEvent.click(buttonByText('AI 围绕这段扩展'));
    await waitFor(() => expect(document.body.textContent).toContain('方案甲'));

    const card = document.querySelector('.ant-card') as HTMLElement;
    expect(card.contains(document.querySelector('[data-testid="ideation-generate"]'))).toBe(true);
    expect(card.textContent).toContain('方案甲');
    const complete = document.querySelector('[data-testid="ideation-complete"]') as HTMLButtonElement;
    expect(card.contains(complete)).toBe(true);

    fireEvent.click(complete);
    await waitFor(() => expect(completed).toBe(true));
  });
});
