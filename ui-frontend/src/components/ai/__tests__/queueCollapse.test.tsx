// @vitest-environment jsdom
/**
 * 排队任务面板折叠（2026-12-11 用户反馈）
 *
 * 用户原话：「ai对话中排队任务面板增加折叠功能，避免大量排队任务遮挡对话页面」。
 *
 * 口径：
 *   · 少量（< 4 条）默认展开，保持原来「一眼看到在排什么」的手感；
 *   · 大量（≥ 4 条）自动收起成一行摘要，只留「排队中 · N 条 + 展开」；
 *   · 用户自己点过之后以用户为准 —— 之后条数继续涨也不再自动收起；
 *   · 收起不丢东西：草稿先保存、条数/暂停态照旧显示，队列本身不受影响。
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MessageQueuePanel, type MessageQueueItem } from '../../GlobalAIAssistant.queue';

const makeItems = (n: number): MessageQueueItem[] =>
  Array.from({ length: n }, (_, i) => ({ id: 'q' + (i + 1), content: '第 ' + (i + 1) + ' 条排队内容' }));

function renderPanel(items: MessageQueueItem[], extra: { paused?: boolean; onEdit?: () => void } = {}) {
  const view = render(
    <MessageQueuePanel
      items={items}
      paused={extra.paused}
      onEdit={extra.onEdit ?? (() => {})}
      onSendNow={() => {}}
      onDelete={() => {}}
    />,
  );
  return view;
}

describe('排队面板折叠', () => {
  it('2 条：默认展开，列表和每一条都在', () => {
    renderPanel(makeItems(2));
    const panel = screen.getByTestId('message-queue-panel');
    expect(panel.getAttribute('data-collapsed')).toBe('0');
    expect(screen.getByTestId('message-queue-toggle').getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByTestId('message-queue-item-0')).toBeTruthy();
    expect(screen.getByTestId('message-queue-item-1')).toBeTruthy();
  });

  it('4 条：自动收起成一行摘要，不再渲染列表（不遮挡对话）', () => {
    renderPanel(makeItems(4));
    const panel = screen.getByTestId('message-queue-panel');
    expect(panel.getAttribute('data-collapsed')).toBe('1');
    expect(panel.getAttribute('data-queue-length')).toBe('4');
    // 摘要里仍然能看出排了几条
    expect(screen.getByTestId('message-queue-count').textContent).toContain('4');
    const toggle = screen.getByTestId('message-queue-toggle');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    // 列表整块不渲染：条目、编辑/删除键都不在 DOM
    expect(screen.queryByTestId('message-queue-item-0')).toBeNull();
    expect(screen.queryByTestId('message-queue-delete-0')).toBeNull();
  });

  it('点「展开」看全列表，再点「收起」收回摘要', () => {
    renderPanel(makeItems(6));
    fireEvent.click(screen.getByTestId('message-queue-toggle'));
    expect(screen.getByTestId('message-queue-panel').getAttribute('data-collapsed')).toBe('0');
    expect(screen.getByTestId('message-queue-item-5')).toBeTruthy();
    expect(screen.getByTestId('message-queue-toggle').getAttribute('aria-expanded')).toBe('true');

    fireEvent.click(screen.getByTestId('message-queue-toggle'));
    expect(screen.getByTestId('message-queue-panel').getAttribute('data-collapsed')).toBe('1');
    expect(screen.queryByTestId('message-queue-item-5')).toBeNull();
  });

  it('用户手动展开后，条数继续增加也不会自己收起来', () => {
    const { rerender } = renderPanel(makeItems(4));
    expect(screen.getByTestId('message-queue-panel').getAttribute('data-collapsed')).toBe('1');

    fireEvent.click(screen.getByTestId('message-queue-toggle'));
    expect(screen.getByTestId('message-queue-panel').getAttribute('data-collapsed')).toBe('0');

    act(() => {
      rerender(
        <MessageQueuePanel
          items={makeItems(12)}
          onEdit={() => {}}
          onSendNow={() => {}}
          onDelete={() => {}}
        />,
      );
    });
    // 用户的选择优先：12 条了仍然展开
    expect(screen.getByTestId('message-queue-panel').getAttribute('data-collapsed')).toBe('0');
    expect(screen.getByTestId('message-queue-item-11')).toBeTruthy();
  });

  it('收起时正在编辑的草稿先保存，不因输入框卸载而丢失', () => {
    const onEdit = vi.fn();
    renderPanel(makeItems(5), { onEdit });
    fireEvent.click(screen.getByTestId('message-queue-toggle')); // 展开
    fireEvent.click(screen.getByTestId('message-queue-edit-btn-0'));
    const input = screen.getByTestId('message-queue-edit-0') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '改到一半就收起' } });
    fireEvent.click(screen.getByTestId('message-queue-toggle')); // 收起
    expect(onEdit).toHaveBeenCalledWith('q1', '改到一半就收起');
    expect(screen.queryByTestId('message-queue-edit-0')).toBeNull();
  });

  it('收起时仍然显示暂停态：用户知道队列卡住了', () => {
    renderPanel(makeItems(5), { paused: true });
    expect(screen.getByTestId('message-queue-panel').getAttribute('data-collapsed')).toBe('1');
    expect(screen.getByTestId('message-queue-hint').textContent).toContain('已暂停');
  });

  it('展开时列表限高滚动，几十条也不会顶穿页面', () => {
    renderPanel(makeItems(30));
    fireEvent.click(screen.getByTestId('message-queue-toggle'));
    const list = screen.getByTestId('message-queue-item-0').parentElement as HTMLElement;
    expect(list.style.maxHeight).toBeTruthy();
    expect(list.style.overflowY).toBe('auto');
  });
});
