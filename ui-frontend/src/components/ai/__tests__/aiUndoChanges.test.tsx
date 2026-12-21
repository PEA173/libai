// @vitest-environment jsdom
/**
 * 40簇线A：AI 改动一键撤销（统一面板工单区唯一入口）。
 * 钉住：列表明示最近改动与恢复摘要；已撤回禁用防重复撤；撤前确认；
 * 冲突（AI 改后又被改）明示后二次确认才带 confirm_overwrite；撤后同步编辑器事件。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';

const postMock = vi.fn();
vi.mock('../../../api/client', () => ({
  default: { post: (...args: any[]) => postMock(...args), get: vi.fn() },
}));
const setCachedMock = vi.fn();
vi.mock('../../../stores/useNovelStore', () => ({
  setCachedChapterContent: (...args: any[]) => setCachedMock(...args),
}));

import { AIUndoChanges, type AIUndoItem } from '../AIUndoChanges';

const item = (over: Partial<AIUndoItem> = {}): AIUndoItem => ({
  snapshot_id: 'snap-1',
  tool: 'save_chapter_content',
  tool_label: '修改章节正文',
  row_id: 'ch-1',
  novel_id: '7',
  target: '第1章《开梨》',
  digest: '修改章节正文：第1章《开梨》（正文约 20 字）',
  restore_summary: '恢复成：标题「开梨」、正文 9 字',
  status: 'open',
  created_at: '2026-12-20T12:00:00',
  undoable: true,
  ...over,
});

const renderUndo = (items: AIUndoItem[], onRefresh = vi.fn()) => {
  render(
    <App>
      <AIUndoChanges items={items} keepRecent={5} onRefresh={onRefresh} />
    </App>,
  );
  return onRefresh;
};

beforeEach(() => {
  postMock.mockReset();
  setCachedMock.mockReset();
  document.body.innerHTML = '';
});
afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
});

describe('AIUndoChanges', () => {
  it('折叠条明示可撤回次数，展开列出正文/大纲与已撤回禁用', async () => {
    renderUndo([
      item(),
      item({
        snapshot_id: 'snap-2', tool: 'outline.update', tool_label: '修改大纲条目',
        target: '大纲条目《卷一》', status: 'undone', undoable: false,
        restore_summary: '恢复成：标题「卷一」、正文 5 字',
      }),
    ]);
    expect(screen.getByTestId('ai-undo-toggle')).toHaveTextContent('AI 最近改动 2 次，可撤回 1 次');
    fireEvent.click(screen.getByTestId('ai-undo-toggle'));
    const rows = await screen.findAllByTestId('ai-undo-item');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('修改章节正文：第1章《开梨》');
    expect(rows[1]).toHaveTextContent('修改大纲条目：大纲条目《卷一》');
    const actions = screen.getAllByTestId('ai-undo-action');
    expect(actions[0]).toBeEnabled();
    expect(actions[1]).toBeDisabled();
    expect(actions[1]).toHaveTextContent('已撤回');
    expect(screen.getByTestId('ai-undo-list')).toHaveTextContent('只保留最近 5 次');
  });

  it('撤前确认，确认后调用撤销端点并同步编辑器', async () => {
    postMock.mockResolvedValue({
      success: true,
      message: '已撤回这次改动',
      data: {
        restore_summary: '恢复成：标题「开梨」、正文 9 字',
        novel_id: '7', restored_content: '原文九个字左右。',
      },
    });
    const events: any[] = [];
    const listener = (e: Event) => events.push((e as CustomEvent).detail);
    window.addEventListener('agent-action-executed', listener);
    const onRefresh = renderUndo([item()]);
    fireEvent.click(screen.getByTestId('ai-undo-toggle'));
    fireEvent.click(await screen.findByTestId('ai-undo-action'));
    // 确认框先出现，未确认前不发请求
    expect((await screen.findAllByText('撤回这次 AI 改动？')).length).toBeGreaterThan(0);
    expect(postMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /^撤\s*回$/ }));
    await waitFor(() => expect(postMock).toHaveBeenCalledWith(
      '/agent/undo/snap-1', { profile: 'lzh-assistant', confirm_overwrite: false },
    ));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(setCachedMock).toHaveBeenCalledWith('7', 'ch-1', '');
    expect(events).toHaveLength(1);
    expect(events[0].arguments).toEqual({ chapter_id: 'ch-1', content: '原文九个字左右。' });
    window.removeEventListener('agent-action-executed', listener);
  });

  it('冲突态明示后二次确认才覆盖，取消不发覆盖请求', async () => {
    postMock
      .mockResolvedValueOnce({
        success: false,
        message: '这条内容在你之后又被改过，撤回会覆盖新内容，确认后再试一次',
        data: { needs_confirm: true, restore_summary: '恢复成：标题「开梨」、正文 9 字' },
      })
      .mockResolvedValueOnce({
        success: true, message: '已撤回这次改动',
        data: { restore_summary: '恢复成：标题「开梨」、正文 9 字', novel_id: '7', restored_content: '原文。' },
      });
    renderUndo([item()]);
    fireEvent.click(screen.getByTestId('ai-undo-toggle'));
    fireEvent.click(await screen.findByTestId('ai-undo-action'));
    fireEvent.click(await screen.findByRole('button', { name: /^撤\s*回$/ }));
    expect((await screen.findAllByText('这条内容之后又被改过')).length).toBeGreaterThan(0);
    expect(postMock).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: /仍要撤回/ }));
    await waitFor(() => expect(postMock).toHaveBeenCalledTimes(2));
    expect(postMock).toHaveBeenLastCalledWith(
      '/agent/undo/snap-1', { profile: 'lzh-assistant', confirm_overwrite: true },
    );
  });

  it('无记录时不渲染入口', () => {
    renderUndo([]);
    expect(screen.queryByTestId('ai-undo-changes')).toBeNull();
  });
});
