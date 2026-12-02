// @vitest-environment jsdom
/**
 * 学习来源面板的失败诚实性守卫。
 *
 * 要拦的错误形状只有一个：接口失败却被渲染成「库里没有东西」。
 * 这条面板第一次落地时就是这样的——`list()` 因为信封解包拿到 undefined，
 * 于是永远走 Empty 分支，界面说「还没有学习来源」，而后端日志里全是 200。
 * 空库和取不到必须在界面上长得不一样。
 */
import { App as AntdApp } from 'antd';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { list, get, remove } = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn(), remove: vi.fn() }));

vi.mock('@/api/learning', () => ({
  CATEGORY_OPTIONS: [
    { value: 'classic', label: '经典著作' },
    { value: 'theory', label: '文艺/叙事理论' },
  ],
  categoryLabel: (v: string) => (v === 'classic' ? '经典著作' : v),
  learningSourcesApi: {
    list,
    get,
    create: vi.fn(),
    upload: vi.fn(),
    update: vi.fn(),
    remove,
  },
}));

import LearningSources from '../LearningSources';

// jsdom 没有这两个内核 API：antd 的 List/Space.Compact 一挂就炸在 effect 里，
// 报的还是 "An error occurred in the <Deprecated.List> component"，跟被测语义无关
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;
window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: () => {},
  removeListener: () => {},
  addEventListener: () => {},
  removeEventListener: () => {},
  dispatchEvent: () => false,
})) as unknown as typeof window.matchMedia;

const ROW = {
  id: 1,
  title: '实践论',
  author: '毛泽东',
  category: 'classic',
  source_type: 'paste',
  char_count: 8123,
  tags: [],
  notes: '',
  content_preview: '通过实践而发现真理，又通过实践而证实真理和发展真理。',
  created_at: '2026-10-03 18:00:00',
  updated_at: '2026-10-03 18:00:00',
};

beforeEach(() => {
  list.mockReset();
  get.mockReset();
  remove.mockReset();
});

const renderPanel = () => render(<AntdApp><LearningSources /></AntdApp>);

const listCard = () => screen.getByText('来源列表').closest('.ant-card') as HTMLElement;

describe('学习来源面板：失败不许冒充空库', () => {
  it('列表接口失败 → 报原因并把计数改成「未知」，不出现「还没有学习来源」', async () => {
    list.mockRejectedValue({ response: { data: { msg: '查询失败: no such table' } } });
    renderPanel();

    const card = await waitFor(() => listCard());
    await waitFor(() => expect(within(card).getByText('这一栏现在没有可信的计数')).toBeInTheDocument());
    expect(within(card).getByText('（未知）')).toBeInTheDocument();
    expect(within(card).queryByText(/还没有学习来源/)).toBeNull();
    // 后端原话要出现在面板上，不能只剩一句"加载失败"
    expect(within(card).getByText(/查询失败: no such table/)).toBeInTheDocument();
  });

  it('列表成功 → 才允许说「还没有学习来源」', async () => {
    list.mockResolvedValue({ items: [], total: 0 });
    renderPanel();
    // 等"真正要验的那句话"，不能等「（0）」：首帧 items 就是空数组，计数天然是 0，
    // 那样会在 loading 还没结束时断言，用例只是碰巧跑得快才绿（实测会偶发红）
    const card = await waitFor(() => {
      within(listCard()).getByText(/还没有学习来源/);
      return listCard();
    });
    expect(within(card).getByText(/还没有学习来源/)).toBeInTheDocument();
    expect(within(card).queryByText('加载中…')).toBeNull();
    expect(listCard().textContent).toContain('（0）');
  });

  it('读全文失败 → 抽屉里给原因，不给一篇空白正文', async () => {
    list.mockResolvedValue({ items: [ROW], total: 1 });
    get.mockRejectedValue({ response: { data: { detail: '学习来源不存在' } } });
    renderPanel();
    await waitFor(() => expect(screen.getByText('实践论')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /阅读全文/ }));
    const drawer = await waitFor(
      () => screen.getByText('这篇的正文没读出来').closest('.ant-drawer') as HTMLElement,
    );
    expect(within(drawer).getByText(/学习来源不存在/)).toBeInTheDocument();
  });

  it('删除失败 → 原因写在面板上、行不许从列表里消失，且不许留 Unhandled Rejection', async () => {
    list.mockResolvedValue({ items: [ROW], total: 1 });
    remove.mockRejectedValue({ response: { data: { msg: 'database is locked' } } });
    renderPanel();
    await waitFor(() => expect(screen.getByText('实践论')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /删除/ }));
    await waitFor(() => expect(document.querySelector('.ant-modal-body')).toBeTruthy());
    const modalBody = document.querySelector('.ant-modal-body') as HTMLElement;
    fireEvent.click(within(modalBody).getByRole('button', { name: /删\s*除/ }));

    // onOk 不 reject（antd 不吞 rejected promise，浏览器里就是一条未捕获拒绝）；
    // 失败改成常驻横幅 + 行留在原地，计数仍然报它真实看到的 1
    await waitFor(() => expect(within(listCard()).getByText(/这一步没做成/)).toBeInTheDocument());
    expect(within(listCard()).getByText(/删除「实践论」没删掉：database is locked/)).toBeInTheDocument();
    expect(within(listCard()).getByText('（1）')).toBeInTheDocument();
    expect(screen.getByText('实践论')).toBeInTheDocument();
  });
});
