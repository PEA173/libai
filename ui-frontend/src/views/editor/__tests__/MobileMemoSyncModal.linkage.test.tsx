/** @vitest-environment jsdom */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MobileMemoSyncModal } from '../MobileMemoSyncModal';
import { client } from '@/api/client';

const mockMemos = [
  {
    memo_id: 'memo_999',
    title: '深夜灵感：纯阳天劫',
    content: '第七章主角渡劫引发天地异象',
    category: '剧情',
    merged_to_novel: 0,
    created_at: '2026-11-12 22:30:00',
  },
];

vi.mock('@/api/client', () => ({
  client: {
    get: vi.fn().mockImplementation((url: string) => {
      if (url.includes('/settings/mobile/ips')) {
        return Promise.resolve({
          data: {
            code: 0,
            data: { ips: [{ ip: '192.168.1.100' }] },
          },
        });
      }
      if (url.includes('/settings/mobile/memo/list')) {
        return Promise.resolve({
          data: {
            code: 0,
            data: mockMemos,
          },
        });
      }
      return Promise.resolve({ data: { code: 0, data: null } });
    }),
    post: vi.fn().mockResolvedValue({
      data: { code: 0, message: 'success' },
    }),
  },
}));

describe('G-07 移动端随身灵感闪记正文插入与章节挂接闭环 (MobileMemoSyncModal)', () => {
  it('应当渲染插入正文按钮并触发 onInsertToEditor 回调', async () => {
    const handleInsert = vi.fn();
    render(
      <MobileMemoSyncModal
        open={true}
        onClose={() => {}}
        novelId="1"
        currentChapterId="chap_07"
        currentChapterTitle="第七章 渡劫"
        onInsertToEditor={handleInsert}
      />
    );

    await waitFor(() => {
      expect(screen.queryByText(/深夜灵感：纯阳天劫/)).not.toBeNull();
    });

    const insertBtn = screen.getByRole('button', { name: /插入正文/i });
    expect(insertBtn).toBeDefined();

    fireEvent.click(insertBtn);
    expect(handleInsert).toHaveBeenCalledWith('第七章主角渡劫引发天地异象');
  });

  it('应当渲染挂接本章按钮并发送包含 chapter_id 的合并请求', async () => {
    render(
      <MobileMemoSyncModal
        open={true}
        onClose={() => {}}
        novelId="1"
        currentChapterId="chap_07"
        currentChapterTitle="第七章 渡劫"
      />
    );

    await waitFor(() => {
      expect(screen.queryByText(/深夜灵感：纯阳天劫/)).not.toBeNull();
    });

    const attachBtn = screen.getByRole('button', { name: /挂接本章/i });
    expect(attachBtn).toBeDefined();

    fireEvent.click(attachBtn);
    expect(client.post).toHaveBeenCalledWith('/settings/mobile/memo/merge', {
      memo_id: 'memo_999',
      novel_id: '1',
      chapter_id: 'chap_07',
    });
  });
});
