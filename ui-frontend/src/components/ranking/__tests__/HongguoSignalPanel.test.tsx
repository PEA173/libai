/**
 * 红果信号源 + 灵感篮：钉住三件事
 *  a) 未登录 / 无数据是诚实空态（明说需连接短剧创作者账号、不编条目）；
 *  b) 筛选真生效（男频排除女频与受众未知、热度阈值、只看新上榜、关键词）；
 *  c) 灵感篮勾选上限 3、至少 2 条才能生成，选题卡中英文键名都渲染。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  delete: vi.fn(),
}));

vi.mock('../../../api/client', () => ({
  default: { get: api.get, post: api.post, delete: api.delete },
  client: { get: api.get, post: api.post, delete: api.delete },
}));

import HongguoSignalPanel, { filterHongguoItems, normalizeHongguoItem } from '../HongguoSignalPanel';

// 后端真实契约（hongguo_signal.SIGNAL_BOARDS + ranking.py 端点），勿再自创字段
const BOARDS = [
  { board_key: 'manju_hot', name: '漫剧热播', latest_date: '2026-12-19', snapshot_days: 2 },
  { board_key: 'ai_hot', name: 'AI剧热播', latest_date: '2026-12-19', snapshot_days: 2 },
  { board_key: 'real_hot', name: '真人热播', latest_date: '2026-12-19', snapshot_days: 2 },
  { board_key: 'hg_all_hot', name: '红果全站热播', latest_date: '2026-12-19', snapshot_days: 2 },
  { board_key: 'dy_hot', name: '抖音热播', latest_date: '2026-12-19', snapshot_days: 2 },
];

const ITEMS = [
  {
    book_id: 'a1', title: '都市逆袭记', rank: 1, heat: 520000, is_new: true,
    heat_growth_pct: 32.5, audience_gender: 'male', tags: ['都市', '逆袭'],
    original_book_name: '都市原著甲', genre_label: '都市', episode_count: 80, online_date: '2026-12-01',
  },
  {
    bookId: 'b2', name: '甜宠小娇妻', rank: 2, heat: 410000, isNew: false,
    heatGrowthPct: 5, audienceGender: 'female', tags: ['甜宠'],
    originalBook: { title: '甜宠原著乙' },
  },
  {
    book_id: 'c3', title: '无名悬疑剧', rank: 3, heat: 90000, is_new: true,
    tags: ['悬疑'],
  },
  {
    book_id: 'd4', title: '战神归来', rank: 4, heat: 300000, is_new: false,
    audience_gender: '男频', tags: ['战神'],
  },
];

function mockHappyPath() {
  api.get.mockImplementation(async (url: string) => {
    if (url.endsWith('/boards')) {
      return { data: { success: true, boards: BOARDS, auth: { logged_in: true } } };
    }
    if (url.endsWith('/basket-cards')) return { data: { success: true, cards: [] } };
    return { data: { success: true, items: ITEMS, date: '2026-12-19', prev_date: '2026-12-18', baseline: false, note: '' } };
  });
}

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
});

afterEach(() => cleanup());

describe('HongguoSignalPanel 空态', () => {
  it('未登录：明说需连接短剧创作者账号，不渲染任何条目', async () => {
    api.get.mockImplementation(async (url: string) => {
      if (url.endsWith('/boards')) return { data: { success: true, boards: BOARDS, auth: { logged_in: false } } };
      if (url.endsWith('/basket-cards')) return { data: { success: true, cards: [] } };
      return { data: { success: true, items: [], date: null, prev_date: null, baseline: true, note: '尚无快照：请先同步（需先登录短剧创作者中心）' } };
    });
    render(<HongguoSignalPanel />);

    expect(await screen.findByText('需要连接短剧创作者账号')).toBeInTheDocument();
    expect(screen.getByText(/没有公开免登录数据/)).toBeInTheDocument();
    expect(screen.getByText(/不会拿示例数据充数/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/加入灵感篮/)).not.toBeInTheDocument();

    // 连接入口只留页面顶栏，面板内不再重复按钮
    expect(screen.queryByRole('button', { name: '连接短剧创作者账号' })).not.toBeInTheDocument();
    expect(screen.getByText(/连接入口在页面顶栏/)).toBeInTheDocument();
  });

  it('已登录但无快照：诚实空态 + 同步引导', async () => {
    api.get.mockImplementation(async (url: string) => {
      if (url.endsWith('/boards')) return { data: { success: true, boards: BOARDS, auth: { logged_in: true } } };
      if (url.endsWith('/basket-cards')) return { data: { success: true, cards: [] } };
      return { data: { success: true, items: [], date: null, note: '今日快照还没生成' } };
    });
    render(<HongguoSignalPanel />);
    expect(await screen.findByText('暂无红果榜单数据')).toBeInTheDocument();
    expect(screen.getByText(/今日快照还没生成/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/加入灵感篮/)).not.toBeInTheDocument();
  });
});

describe('HongguoSignalPanel 筛选', () => {
  it('5 榜切换 + 男频排除女频/未知 + 只看新上榜 + 热度阈值', async () => {
    mockHappyPath();
    render(<HongguoSignalPanel />);

    expect(await screen.findByText('都市逆袭记')).toBeInTheDocument();
    for (const b of BOARDS) {
      expect(screen.getByRole('button', { name: b.name })).toBeInTheDocument();
    }
    expect(screen.getAllByText('今日新上榜')).toHaveLength(2);
    // 短剧专属呈现：红果标识 + 不是小说榜徽标 + 集数海报角标
    expect(screen.getAllByAltText('红果短剧').length).toBeGreaterThan(0);
    expect(screen.getByText('短剧榜 · 不是小说榜')).toBeInTheDocument();
    expect(screen.getAllByText(/共\d+集/).length).toBeGreaterThan(0);
    expect(screen.getByText(/增速 \+32\.5%/)).toBeInTheDocument();
    expect(screen.getByText(/改编自原著小说《都市原著甲》/)).toBeInTheDocument();
    expect(screen.getByText(/改编自原著小说《甜宠原著乙》/)).toBeInTheDocument();

    // 男频：女频与受众未知都被排除，并明说未知不猜
    fireEvent.click(screen.getByRole('button', { name: '男频' }));
    await waitFor(() => expect(screen.queryByText('甜宠小娇妻')).not.toBeInTheDocument());
    expect(screen.queryByText('无名悬疑剧')).not.toBeInTheDocument();
    expect(screen.getByText('都市逆袭记')).toBeInTheDocument();
    expect(screen.getByText('战神归来')).toBeInTheDocument();
    expect(screen.getByText(/受众未知不猜/)).toBeInTheDocument();

    // 只看今日新上榜（男频内只剩都市逆袭记）
    fireEvent.click(screen.getByLabelText(/只看今日新上榜/));
    await waitFor(() => expect(screen.queryByText('战神归来')).not.toBeInTheDocument());
    expect(screen.getByText('都市逆袭记')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/只看今日新上榜/));

    // 热度阈值 40 万：男频内只剩 52 万的都市逆袭记
    fireEvent.change(screen.getByLabelText('热度阈值'), { target: { value: '400000' } });
    await waitFor(() => expect(screen.queryByText('战神归来')).not.toBeInTheDocument());
    expect(screen.getByText('都市逆袭记')).toBeInTheDocument();
  });

  it('关键词搜索按剧名/标签过滤', async () => {
    mockHappyPath();
    render(<HongguoSignalPanel />);
    expect(await screen.findByText('都市逆袭记')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('关键词搜索'), { target: { value: '悬疑' } });
    await waitFor(() => expect(screen.queryByText('都市逆袭记')).not.toBeInTheDocument());
    expect(screen.getByText('无名悬疑剧')).toBeInTheDocument();
  });
});

describe('HongguoSignalPanel 灵感篮', () => {
  it('勾选上限 3、满篮禁用其余、生成选题卡渲染中英文键', async () => {
    mockHappyPath();
    api.post.mockResolvedValue({
      data: {
        card: {
          motif: '底层逆袭母题',
          爽点结构: '打脸—夺回—登顶三段',
          rhythm: '前三章双反转',
          targetReader: '男频都市读者',
          篇幅: '80–120 万字',
          first_three_chapters_hook: '第一章被逐出家门',
          signal_basis: [{ book_id: 'a1' }],
          heat_range: { min: 1, max: 2 },
        },
        differentiation_checklist: [
          { dimension: '主角身份关系', requirement: '主角职业换成殡葬师', hint: '换职业' },
          { dimension: '关键桥段', requirement: '反派改成亲弟弟', hint: '换关系' },
        ],
        similarity_checks: [{ book_id: 'a1', title: '都市逆袭记', overlap: 0.72, warning: true }],
        similarity_warning: true,
        similarity_note: '选题卡与源剧文本重合偏高，建议按差异化清单改写后再用',
      },
    });
    render(<HongguoSignalPanel />);
    expect(await screen.findByText('都市逆袭记')).toBeInTheDocument();

    const generate = screen.getByRole('button', { name: '生成选题卡' });
    expect(generate).toBeDisabled();

    fireEvent.click(screen.getByLabelText('加入灵感篮：都市逆袭记'));
    expect(generate).toBeDisabled(); // 1 条不够
    fireEvent.click(screen.getByLabelText('加入灵感篮：甜宠小娇妻'));
    expect(generate).not.toBeDisabled();
    fireEvent.click(screen.getByLabelText('加入灵感篮：无名悬疑剧'));
    expect(screen.getByText(/灵感篮（3\/3）/)).toBeInTheDocument();
    expect(screen.getByLabelText('加入灵感篮：战神归来')).toBeDisabled();

    fireEvent.click(screen.getByRole('switch', { name: '漫改节奏预设' }));
    fireEvent.click(generate);

    expect(await screen.findByText('底层逆袭母题')).toBeInTheDocument();
    expect(screen.getByText('打脸—夺回—登顶三段')).toBeInTheDocument();
    expect(screen.getByText('前三章双反转')).toBeInTheDocument();
    expect(screen.getByText('男频都市读者')).toBeInTheDocument();
    expect(screen.getByText('80–120 万字')).toBeInTheDocument();
    expect(screen.getByText('第一章被逐出家门')).toBeInTheDocument();
    expect(screen.queryByText('signal_basis')).not.toBeInTheDocument();
    expect(screen.getByText(/主角职业换成殡葬师/)).toBeInTheDocument();
    expect(screen.getByText(/与《都市逆袭记》文本重合/)).toBeInTheDocument();

    const [url, body] = api.post.mock.calls[0];
    expect(url).toBe('/ranking/hongguo-signal/basket');
    expect(body.items).toHaveLength(3);
    expect(body.rhythm_preset).toBe(true);
  });

  it('同步 auth_required 时明说需要账号，并提示顶栏连接入口', async () => {
    mockHappyPath();
    api.post.mockResolvedValue({ data: { success: false, status: 'auth_required', message: '登录状态已过期' } });
    render(<HongguoSignalPanel />);
    expect(await screen.findByText('都市逆袭记')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /同步红果榜/ }));
    expect(await screen.findByText(/登录状态已过期/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '打开登录弹窗' })).not.toBeInTheDocument();
    expect(screen.getByText(/连接入口在页面顶栏/)).toBeInTheDocument();
  });

  it('同步被后端 403 挡下同样提示顶栏连接入口', async () => {
    mockHappyPath();
    api.post.mockRejectedValue({ response: { status: 403 } });
    render(<HongguoSignalPanel />);
    expect(await screen.findByText('都市逆袭记')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /同步红果榜/ }));
    expect(await screen.findByText(/同步需要先登录短剧创作者账号/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '打开登录弹窗' })).not.toBeInTheDocument();
    expect(screen.getByText(/连接入口在页面顶栏/)).toBeInTheDocument();
  });
});

describe('filterHongguoItems / normalizeHongguoItem', () => {
  it('camel/snake 归一 + 增速排序 + 未知受众不猜', () => {
    const items = ITEMS.map((it, i) => normalizeHongguoItem(it, i));
    expect(items[1].title).toBe('甜宠小娇妻');
    expect(items[1].originalBook).toBe('甜宠原著乙');
    expect(items[2].gender).toBe('unknown');
    expect(items[3].gender).toBe('male');

    const byGrowth = filterHongguoItems(items, {
      gender: 'all', minHeat: null, query: '', tag: '', onlyNew: false, sort: 'growth',
    });
    expect(byGrowth[0].title).toBe('都市逆袭记');

    const female = filterHongguoItems(items, {
      gender: 'female', minHeat: null, query: '', tag: '', onlyNew: false, sort: 'heat',
    });
    expect(female.map((i) => i.title)).toEqual(['甜宠小娇妻']);
  });
});
