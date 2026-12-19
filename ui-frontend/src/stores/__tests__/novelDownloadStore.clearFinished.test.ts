import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/api/downloader', () => ({
  startDownload: vi.fn(async () => ({})),
  getDownloadProgress: vi.fn(async () => ({
    status: 'downloading', current_chapter: 5, total_chapters: 10, percent: 50,
    message: '下载中', elapsed_seconds: 30,
  })),
  cancelDownload: vi.fn(async () => ({})),
  retryMissingChaptersApi: vi.fn(async () => ({ success: true })),
  listDownloadTasks: vi.fn(async () => ({ tasks: [], summary: { download_dir: '', total_bytes: 0, file_count: 0 } })),
  recordDownloadTask: vi.fn(async () => ({})),
  deleteDownloadTaskRecord: vi.fn(async () => ({})),
}));

import { useNovelDownloadStore, type DownloadTask } from '../useNovelDownloadStore';
import { getDownloadProgress } from '@/api/downloader';

function task(partial: Partial<DownloadTask>): DownloadTask {
  return {
    bookId: '1', bookName: '书', platform: '', status: 'downloading', percent: 50,
    currentChapter: 5, totalChapters: 10, message: '', startedAt: Date.now(),
    elapsedSeconds: 30, sawLive: true,
    ...partial,
  };
}

describe('小说下载 store 清除历史', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useNovelDownloadStore.setState({ tasks: [] });
  });
  afterEach(() => {
    vi.useRealTimers();
    useNovelDownloadStore.setState({ tasks: [] });
  });

  it('clearAll 不再清活跃任务、也不停轮询', async () => {
    useNovelDownloadStore.setState({
      tasks: [
        task({ bookId: 'active', status: 'downloading' }),
        task({ bookId: 'done', status: 'completed', percent: 100 }),
        task({ bookId: 'bad', status: 'failed' }),
        task({ bookId: 'cut', status: 'interrupted' }),
      ],
    });
    // 先挂上轮询（registerTask 会 ensurePolling）
    useNovelDownloadStore.getState().registerTask('qidian_42', '起点新书');
    const before = (getDownloadProgress as any).mock.calls.length;

    useNovelDownloadStore.getState().clearAll();

    const ids = useNovelDownloadStore.getState().tasks.map((t) => t.bookId);
    expect(ids).toContain('active');
    expect(ids).toContain('qidian_42');
    expect(ids).not.toContain('done');
    expect(ids).not.toContain('bad');
    expect(ids).not.toContain('cut');

    // 轮询仍在跑：推进 2s 应再查进度
    await vi.advanceTimersByTimeAsync(2100);
    expect((getDownloadProgress as any).mock.calls.length).toBeGreaterThan(before);
  });

  it('registerTask 保留外部平台前缀与 platform 字段', () => {
    useNovelDownloadStore.getState().registerTask('jjwxc_99', '晋江书');
    const t = useNovelDownloadStore.getState().tasks.find((x) => x.bookId === 'jjwxc_99');
    expect(t?.platform).toBe('jjwxc');
    useNovelDownloadStore.getState().registerTask('fanqie_88', '番茄书');
    const f = useNovelDownloadStore.getState().tasks.find((x) => x.bookId === '88');
    expect(f?.platform).toBe('fanqie');
    useNovelDownloadStore.getState().registerTask('777', '裸id书');
    const bare = useNovelDownloadStore.getState().tasks.find((x) => x.bookId === '777');
    expect(bare?.platform).toBe('');
  });

  it('进行中任务拒绝移除（防孤儿）', () => {
    useNovelDownloadStore.setState({ tasks: [task({ bookId: 'run', status: 'analyzing' })] });
    useNovelDownloadStore.getState().removeTask('run');
    expect(useNovelDownloadStore.getState().tasks).toHaveLength(1);
  });
});
