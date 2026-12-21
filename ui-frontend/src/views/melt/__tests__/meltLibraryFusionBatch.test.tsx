// @vitest-environment jsdom
/**
 * 40簇小体量批·线B：熔卡送去百书熔炼 + 多选批量删除。
 * - 全选当前页 → 批量删除确认弹窗写清张数 → 调 batchDeleteCards → 列表刷新
 * - 选中一张送熔炼 → toFusion → 跳 /fusion/:sessionId
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';

const mocks = vi.hoisted(() => ({
  navigate: vi.fn(),
  meta: vi.fn(),
  listTasks: vi.fn(),
  listCards: vi.fn(),
  batchDeleteCards: vi.fn(),
  toFusion: vi.fn(),
  deleteCard: vi.fn(),
}));

vi.mock('react-router-dom', () => ({ useNavigate: () => mocks.navigate }));
vi.mock('@/api/melt', () => ({
  meltApi: {
    meta: mocks.meta,
    listTasks: mocks.listTasks,
    listCards: mocks.listCards,
    batchDeleteCards: mocks.batchDeleteCards,
    toFusion: mocks.toFusion,
    deleteCard: mocks.deleteCard,
    favorite: vi.fn(),
    updateCard: vi.fn(),
    fuse: vi.fn(),
    createTask: vi.fn(),
    runTask: vi.fn(),
    cancelTask: vi.fn(),
    deleteTask: vi.fn(),
  },
}));
vi.mock('@/views/fusion/MeltCardPicker', () => ({
  meltCardToAsset: (c: any) => ({ title: c.title, source_ref: `melt:${c.id}` }),
}));
vi.mock('@/stores/useFusionStore', () => ({
  useFusionStore: { getState: () => ({ createSession: vi.fn() }) },
}));

import MeltLibrary from '../MeltLibrary';

const card = (id: string, title: string) => ({
  id,
  task_id: null,
  type: 'setting',
  title,
  content: `${title}内容`,
  category: '',
  tags: [],
  rarity: 'common',
  description: '',
  favorite: false,
  source_title: '测试书',
  created_at: '',
  updated_at: '',
});

async function renderCards() {
  render(
    <App>
      <MeltLibrary />
    </App>,
  );
  fireEvent.click(await screen.findByRole('tab', { name: /素材卡/ }));
  await screen.findByText('卡甲');
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.meta.mockResolvedValue({
    code: 0,
    data: { types: [], rarities: [], stats: { cards: 2, tasks: 0 } },
  });
  mocks.listTasks.mockResolvedValue({ code: 0, data: { items: [] } });
  mocks.listCards.mockResolvedValue({
    code: 0,
    data: { items: [card('c1', '卡甲'), card('c2', '卡乙')], total: 2 },
  });
  mocks.batchDeleteCards.mockResolvedValue({ code: 0, data: { deleted: 2 } });
  mocks.toFusion.mockResolvedValue({
    code: 0,
    data: { session_id: 's1', asset_ids: ['a1'] },
  });
});

describe('熔书库：批量删除与送熔炼', () => {
  it('全选当前页 → 确认弹窗写清删几张 → 批量删并刷新', async () => {
    await renderCards();
    fireEvent.click(screen.getByText('全选当前页'));
    const batchBtn = await screen.findByRole('button', { name: /批量删除（2）/ });
    fireEvent.click(batchBtn);
    expect((await screen.findAllByText(/批量删除 2 张素材卡/, {}, { timeout: 8000 })).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/方案里带入的素材是独立副本/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '删除 2 张' }));
    await waitFor(() =>
      expect(mocks.batchDeleteCards).toHaveBeenCalledWith(['c1', 'c2']),
    );
    // 删后列表刷新（listCards 再次调用）
    await waitFor(() => expect(mocks.listCards.mock.calls.length).toBeGreaterThan(1));
  });

  it('选中一张送去百书熔炼 → toFusion 后跳熔炼会话', async () => {
    await renderCards();
    const checkboxes = screen.getAllByRole('checkbox');
    // DOM 顺序：只看收藏、全选当前页、卡甲、卡乙 → 倒数第二个是卡甲
    fireEvent.click(checkboxes[checkboxes.length - 2]);
    fireEvent.click(
      await screen.findByRole('button', { name: /送选中去百书熔炼（1）/ }),
    );
    await waitFor(() => expect(mocks.toFusion).toHaveBeenCalledWith('c1'));
    await waitFor(() => expect(mocks.navigate).toHaveBeenCalledWith('/fusion/s1'));
  });
});
