/** @vitest-environment jsdom */
/**
 * 假成功串 A 线前端回归：
 * - 梗建议已整删（下线后挂载没人能打开），本文件只守备忘两条
 * - 章节备忘录添加走后端落库，成功才进列表
 * - 手机备忘局域网未开启时不给 127 地址，明示+开启按钮
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import EditorMemoPanel from '../EditorMemoPanel';
import { MobileMemoSyncPanel } from '../MobileMemoSyncPanel';
import type { ThemeColors } from '../editorTypes';

const theme: ThemeColors = {
  bg: 'var(--ds-surface)', cardBg: 'var(--ds-surface)', border: 'var(--ds-border)',
  toolbarBg: 'var(--ds-surface-secondary)', textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)', textTertiary: 'var(--ds-text-tertiary)',
  accent: 'var(--ds-primary)', accentHover: 'var(--ds-primary)', editorBg: 'var(--ds-surface)',
  hoverBg: 'var(--ds-surface-secondary)', activeBg: 'var(--ds-surface-secondary)',
};

const memoCreateMock = vi.fn();
vi.mock('../../../api/creative', () => ({
  memosApi: {
    create: (...a: any[]) => memoCreateMock(...a),
    update: vi.fn().mockResolvedValue({}),
    remove: vi.fn().mockResolvedValue({}),
    list: vi.fn().mockResolvedValue({ data: [] }),
  },
}));
vi.mock('@/api/client', () => ({
  client: {
    get: vi.fn().mockImplementation((url: string) => {
      if (url.includes('/settings/mobile/ips')) {
        return Promise.resolve({ data: { primary_ip: '127.0.0.1', ips: [], lan_port: 18766, lan_listening: false } });
      }
      return Promise.resolve({ code: 0, data: [] });
    }),
    post: vi.fn().mockResolvedValue({ success: true }),
  },
}));

beforeEach(() => { vi.clearAllMocks(); });

describe('章节备忘录落库', () => {
  it('添加走后端 create（snake_case + chapter_key），成功才进列表', async () => {
    memoCreateMock.mockResolvedValue({ data: { id: 42 } });
    const setMemos = vi.fn();
    render(
      <EditorMemoPanel theme={theme} memos={[]} setMemos={setMemos}
        memoInput="记得回收铜钥匙" setMemoInput={vi.fn()} memoTag="待办" setMemoTag={vi.fn()}
        memoFilter="all" setMemoFilter={vi.fn()} selectedChapter="ch_1" novelId="novel-abc" />,
    );
    fireEvent.click(screen.getByText('章节备忘录'));
    fireEvent.keyDown(screen.getByPlaceholderText('添加备忘录...'), { key: 'Enter', code: 'Enter' });
    await waitFor(() => expect(memoCreateMock).toHaveBeenCalled());
    expect(memoCreateMock.mock.calls[0][0]).toMatchObject({
      novel_id: 'novel-abc', chapter_key: 'ch_1', category: '待办', content: '记得回收铜钥匙',
    });
    await waitFor(() => expect(setMemos).toHaveBeenCalled());
  });
});

describe('手机备忘地址', () => {
  it('局域网未开启时不给 127 地址，明示并给开启按钮', async () => {
    render(<MobileMemoSyncPanel active novelId="1" />);
    expect(await screen.findByText(/没检测到局域网 IP/, undefined, { timeout: 10000 })).toBeTruthy();
    expect(screen.queryByText(/127\.0\.0\.1:\d+\/mobile/)).toBeNull();
    expect(screen.getByRole('button', { name: /开启局域网远程/ })).toBeTruthy();
  });
});
