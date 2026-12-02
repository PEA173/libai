// @vitest-environment jsdom
/**
 * T-349 —— 左侧对话列表：主行是「对话摘要标题」，副行还是「N 条 · 时间」
 *
 * 用户原话：「……改为自动为当前对话生成对话摘要标题，这样在对话列表中可以直接看到」
 * 现状问题：列表显示的是**首条消息截断**（『Qwen2.5-VL-3B帮我找一下这…』），
 * 一眼看不出这个对话在聊什么。
 *
 * 本文件用真实的 GlobalChatSessionList 渲染（不 mock 呈现层），钉：
 *  g. 主行显示摘要标题；没有摘要 ⇒ 回落首条消息截断；副行保持「N 条 · 时间」；
 *  h. 超长标题单行省略（text-overflow: ellipsis）且 title 属性给全文；
 *  e. 「更多」菜单里的「重命名」「重新生成标题」真的接上了（回调拿得到 id/新标题）；
 *  另加：手动标题优先于自动摘要标题；生成中不显示任何状态（不闪、不占位）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { GlobalChatSessionList } from '../GlobalChatSessionList';
import { formatSessionTime } from '../chatSessionModel';
import type { ChatSession, Message } from '../../GlobalAIAssistant.types';

const AT = '2026-11-01T05:42:00.000Z';
const UPDATED = '2026-11-01T05:42:00.000Z';

const msg = (id: string, role: 'user' | 'assistant', content: string): Message => ({
  id, role, content, timestamp: AT, status: 'done',
});

const base = {
  createdAt: AT,
  updatedAt: UPDATED,
  messages: [msg('m1', 'user', 'Qwen2.5-VL-3B帮我找一下这个模型的资料'), msg('m2', 'assistant', '好的，这就去查。')],
} as const;

const withSummary = (over: Partial<ChatSession> = {}): ChatSession => ({
  id: 's-summary',
  title: '',
  messages: [...base.messages] as Message[],
  createdAt: AT,
  updatedAt: UPDATED,
  summaryTitle: '查 Qwen2.5-VL-3B 模型资料',
  summaryUpdatedAt: AT,
  summaryMessageCount: 2,
  ...over,
});

const renderList = (sessions: ChatSession[], props: Partial<React.ComponentProps<typeof GlobalChatSessionList>> = {}) =>
  render(
    <GlobalChatSessionList
      draft={null}
      sessions={sessions}
      currentSessionId={null}
      hasMessages={false}
      isDark={false}
      onSelect={vi.fn()}
      onDelete={vi.fn()}
      {...props}
    />,
  );

const rowOf = (index = 0) => screen.getAllByTestId('chat-session-row')[index];
const titleOf = (index = 0) => within(rowOf(index)).getByTestId('chat-session-title');

describe('g 列表主行显示摘要标题，副行保持「N 条 · 时间」', () => {
  it('有摘要标题时主行就是摘要标题（不再是首条消息截断）', () => {
    renderList([withSummary()]);
    expect(titleOf()).toHaveTextContent('查 Qwen2.5-VL-3B 模型资料');
    expect(screen.queryByText(/Qwen2.5-VL-3B帮我找一下这/)).toBeNull();
  });

  it('副行仍是「N 条 · 时间」，没有被标题挤掉', () => {
    renderList([withSummary()]);
    const time = formatSessionTime(UPDATED);
    expect(rowOf().textContent).toContain('2 条');
    expect(time).not.toBe('');
    expect(rowOf().textContent).toContain(time);
  });

  it('没有摘要（还没生成/生成失败）⇒ 回落首条消息截断', () => {
    renderList([withSummary({ summaryTitle: undefined })]);
    // 这就是 T-349 之前的现状：首条消息截断（15 字 + …）
    expect(titleOf()).toHaveTextContent('Qwen2.5-VL-3B帮我…');
  });

  it('手动重命名过的会话：主行显示手动标题（手动 > 自动摘要）', () => {
    renderList([withSummary({ title: '第三章开头', titleManual: true })]);
    expect(titleOf()).toHaveTextContent('第三章开头');
  });

  it('生成中不画任何状态（不闪、不占位）', () => {
    renderList([withSummary({ summaryTitle: undefined })]);
    expect(screen.queryByText(/生成中/)).toBeNull();
    expect(screen.queryByText(/摘要生成/)).toBeNull();
    // 标题永远有内容：要么摘要，要么首条消息截断
    expect(titleOf().textContent?.trim().length).toBeGreaterThan(0);
  });
});

describe('h 超长标题单行省略，title 属性给全文', () => {
  it('ellipsis + nowrap + title=全文', () => {
    const long = '把第三章开头的雨夜独白改成白天集市里的追逐戏还要保留伏笔';
    renderList([withSummary({ summaryTitle: long })]);
    const el = titleOf();
    expect(el).toHaveTextContent(long);
    expect(el.getAttribute('title')).toBe(long);
    expect(el.style.textOverflow).toBe('ellipsis');
    expect(el.style.whiteSpace).toBe('nowrap');
    expect(el.style.overflow).toBe('hidden');
  });
});

describe('e 「更多」菜单：重命名 / 重新生成标题', () => {
  it('点「更多」出菜单，两项都在', () => {
    renderList([withSummary()], { onRename: vi.fn(), onRegenerateTitle: vi.fn() });
    fireEvent.click(within(rowOf()).getByTestId('chat-session-more'));
    expect(screen.getByTestId('chat-session-rename')).toHaveTextContent('重命名');
    expect(screen.getByTestId('chat-session-regenerate')).toHaveTextContent('重新生成标题');
  });

  it('重命名：就地输入 + 回车 ⇒ onRename(id, 新标题)，且不触发选中会话', () => {
    const onRename = vi.fn();
    const onSelect = vi.fn();
    renderList([withSummary()], { onRename, onRegenerateTitle: vi.fn(), onSelect });
    fireEvent.click(within(rowOf()).getByTestId('chat-session-more'));
    fireEvent.click(screen.getByTestId('chat-session-rename'));
    const input = within(rowOf()).getByTestId('chat-session-title-input');
    expect((input as HTMLInputElement).value).toBe('查 Qwen2.5-VL-3B 模型资料');
    fireEvent.change(input, { target: { value: '模型资料整理' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onRename).toHaveBeenCalledWith('s-summary', '模型资料整理');
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('重新生成标题 ⇒ onRegenerateTitle(id)（是否二次确认由面板决定）', () => {
    const onRegenerateTitle = vi.fn();
    renderList([withSummary({ title: '我自己起的名字', titleManual: true })], { onRename: vi.fn(), onRegenerateTitle });
    fireEvent.click(within(rowOf()).getByTestId('chat-session-more'));
    fireEvent.click(screen.getByTestId('chat-session-regenerate'));
    expect(onRegenerateTitle).toHaveBeenCalledWith('s-summary');
  });

  it('没给回调就不画「更多」（能用的才展示）', () => {
    renderList([withSummary()]);
    expect(screen.queryByTestId('chat-session-more')).toBeNull();
  });
});

describe('搜索：按用户看见的名字匹配（摘要标题也搜得到）', () => {
  it('搜「模型资料」能筛出这条', () => {
    renderList([withSummary(), withSummary({ id: 's2', summaryTitle: '封面文字配色调整' })], { searchText: '模型资料' });
    const rows = screen.getAllByTestId('chat-session-row');
    expect(rows.length).toBe(1);
    expect(within(rows[0]).getByTestId('chat-session-title')).toHaveTextContent('查 Qwen2.5-VL-3B 模型资料');
  });
});
