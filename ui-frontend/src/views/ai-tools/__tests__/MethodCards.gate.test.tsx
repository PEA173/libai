// @vitest-environment jsdom
/**
 * 方法卡面板的三道门。
 *
 * 钉的不是样式，是"AI 的产出能不能混进作者的能力库"：
 * 1. 没展开看过证据，点确认**只负责展开**，一次裁决写入都不许发生；
 * 2. 只有确认过的卡才长出「登记为技能」按钮（后端也会挡，界面不能装作能点）；
 * 3. 取数失败时不许端出"这篇还没有方法卡"——那是把错误冒充成空。
 * jsdom 不跑 CSS，所以这里只断言"条件渲染出没渲染"，折叠的视觉裁切交给真浏览器那层。
 */
import { App as AntdApp } from 'antd';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { list, summary, resolve, promote, estimate, sourcesList } = vi.hoisted(() => ({
  list: vi.fn(),
  summary: vi.fn(),
  resolve: vi.fn(),
  promote: vi.fn(),
  estimate: vi.fn(),
  sourcesList: vi.fn(),
}));

vi.mock('@/api/learningMethods', () => ({
  methodCardsApi: { list, summary, resolve, promote, estimate, distill: vi.fn() },
}));
vi.mock('@/api/learning', () => ({
  learningSourcesApi: { list: sourcesList },
  CATEGORY_OPTIONS: [{ value: 'classic', label: '经典著作' }],
  categoryLabel: (v: string) => v,
  unwrapEnvelope: <T,>(r: any): T => (r?.data?.data ?? r?.data ?? {}) as T,
}));

import MethodCards from '../MethodCards';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver ??= ROStub as unknown as typeof ResizeObserver;
window.matchMedia ??= ((q: string) => ({
  matches: false, media: q, onchange: null,
  addListener: () => {}, removeListener: () => {},
  addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
})) as unknown as typeof window.matchMedia;

const card = (over: Record<string, unknown> = {}) => ({
  id: 7,
  source_id: 3,
  source_title: '矛盾论',
  title: '辨主要矛盾',
  origin_theme: '复杂事物里必有一个起主导作用的矛盾',
  novel_translation: '本章只留一条决定走向的冲突，其余降级或删掉',
  apply_scope: '章节 / 场景',
  check_prompt: '删掉这条冲突，本章还成立吗？',
  training_question: '你这章真正决定走向的那一条是什么？',
  creation_action: '把次要冲突压成一句',
  evidence_quote: '捉住主要矛盾，一切问题就迎刃而解',
  evidence_verified: 1,
  chunk_index: 0,
  chunk_chars: 1200,
  status: 'pending',
  fingerprint: 'fp',
  skill_name: '',
  reject_reason: '',
  usage_count: 0,
  last_used_at: '',
  created_at: '', updated_at: '', resolved_at: '',
  ...over,
});

const SUM = {
  pending: 1, confirmed: 0, rejected: 0,
  evidence_unverified: 0, promoted_to_skill: 0,
  never_used: 0, total_uses: 0, author_rejections: 0, total: 1,
};

beforeEach(() => {
  list.mockReset(); summary.mockReset(); resolve.mockReset();
  promote.mockReset(); estimate.mockReset(); sourcesList.mockReset();
  sourcesList.mockResolvedValue({ items: [{ id: 3, title: '矛盾论', char_count: 4200 }], total: 1 });
  estimate.mockResolvedValue({
    source_id: 3, source_title: '矛盾论', total_chars: 4200, chunks_total: 3,
    chunks_planned: 2, chunks_already_done: 1, chunks_to_call: 1, fed_chars: 2600,
    chunks_dropped: 1, dropped_chars: 1600, max_chunks: 2,
    cards_per_chunk_cap: 4, prompt_version: 'card-v1',
    author_rejections: 0, reburn_due_to_feedback: false,
  });
  summary.mockResolvedValue(SUM);
  list.mockResolvedValue({ items: [card()], total: 1 });
});

const renderPanel = () => render(<AntdApp><MethodCards initialSourceId={3} /></AntdApp>);

describe('方法卡面板：确认门与失败诚实性', () => {
  it('收起态看不到证据与可执行动作，也确认不了', async () => {
    resolve.mockResolvedValue(card({ status: 'confirmed' }));
    renderPanel();
    await waitFor(() => expect(screen.getByText('辨主要矛盾')).toBeInTheDocument());

    expect(screen.queryByText(/捉住主要矛盾/)).toBeNull();
    expect(screen.queryByText(/删掉这条冲突/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /展开再确认/ }));
    expect(resolve).not.toHaveBeenCalled();
    // 展开才出现八段全貌
    await waitFor(() => expect(screen.getByText(/捉住主要矛盾/)).toBeInTheDocument());
    expect(screen.getByText(/删掉这条冲突，本章还成立吗？/)).toBeInTheDocument();
    expect(screen.getByText(/本章只留一条决定走向的冲突/)).toBeInTheDocument();
  });

  it('展开之后确认才真的写，且 pending 卡上根本没有「登记为技能」按钮', async () => {
    resolve.mockResolvedValue(card({ status: 'confirmed' }));
    list.mockResolvedValue({ items: [card()], total: 1 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('辨主要矛盾')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /展开再确认/ }));
    expect(screen.queryByRole('button', { name: /登记为技能/ })).toBeNull();

    fireEvent.click(await screen.findByRole('button', { name: /确认这张/ }));
    await waitFor(() => expect(resolve).toHaveBeenCalledWith(7, 'confirmed', ''));
  });

  it('已确认的卡才给登记成技能；证据查不到的挂黄牌', async () => {
    list.mockResolvedValue({
      items: [
        card({ id: 8, status: 'confirmed' }),
        card({ id: 9, title: '假证据卡', evidence_verified: 0 }),
      ],
      total: 2,
    });
    summary.mockResolvedValue({ ...SUM, pending: 1, confirmed: 1, evidence_unverified: 1, total: 2 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('假证据卡')).toBeInTheDocument());

    expect(screen.getAllByText('原文里找不到这句')).toHaveLength(1);
    const promoteBtns = screen.getAllByRole('button', { name: /登记为技能/ });
    expect(promoteBtns).toHaveLength(1);
    promote.mockResolvedValue({ card_id: 8, skill_name: 'method_card_8', path: '', description: '' });
    fireEvent.click(promoteBtns[0]);
    await waitFor(() => expect(promote).toHaveBeenCalledWith(8));
  });

  it('取数失败 → 说"不可信"，不许端出「这篇还没有方法卡」', async () => {
    list.mockRejectedValue({ response: { data: { msg: 'no such table: method_cards' } } });
    renderPanel();
    const panel = await waitFor(
      () => screen.getByText('这一屏的数据不可信').closest('.ant-alert') as HTMLElement,
    );
    expect(within(panel).getByText(/no such table: method_cards/)).toBeInTheDocument();
    expect(screen.queryByText(/这篇还没有方法卡/)).toBeNull();
    // 计数在拿不到时不报 0：pending 那个数字来自 summary，它失败就不渲染盘点条
    expect(screen.queryByText(/待确认 1/)).toBeNull();
  });

  it('预演把"真调用几次 / 还剩多少字没处理"写在按钮前面', async () => {
    renderPanel();
    await waitFor(() => expect(screen.getByText('辨主要矛盾')).toBeInTheDocument());
    expect(screen.getByText(/本次真调用/)).toBeInTheDocument();
    expect(screen.getByText(/未处理 1 块/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /开始提炼/ }));
    const dlg = await waitFor(() => document.querySelector('.ant-modal-body') as HTMLElement);
    expect(within(dlg).getByText(/本次调用模型：/)).toBeInTheDocument();
    expect(within(dlg).getByText(/未处理 1 块 \/ 1,600 字/)).toBeInTheDocument();
    expect(within(dlg).getByText(/结果一律先落「待确认」/)).toBeInTheDocument();
  });
});
