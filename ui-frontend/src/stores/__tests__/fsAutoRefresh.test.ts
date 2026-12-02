/**
 * T-475：自动刷新开关 + 增量刷新 + 外部改动提示（域C D1-6）。
 * 口径：关闭开关后一条推送都不该刷；开启时一个节流窗口内只发一次章节列表请求。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const listChapters = vi.fn();
const chapterGet = vi.fn();

vi.mock('@/api/novel', () => ({
  novelApi: {
    listChapters: (...args: any[]) => listChapters(...args),
    getNovel: vi.fn(),
    getChapters: vi.fn(),
  },
}));
vi.mock('@/api/client', () => ({
  default: { get: (...args: any[]) => chapterGet(...args), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
vi.mock('@/utils/idb', () => ({
  STORES: { NOVELS: 'novels', CHAPTERS: 'chapters' },
  getAll: vi.fn(async () => []),
  put: vi.fn(async () => undefined),
  remove: vi.fn(async () => undefined),
}));
vi.mock('@/api/proseforgeApi', () => ({
  guardApi: {},
  arcApi: {},
  voiceApi: {},
  outlineApi: {},
  revisionApi: {},
}));
vi.mock('antd', () => ({
  message: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

import { useNovelStore } from '@/stores/useNovelStore';
import type { FsChangeMessage } from '@/api/fsWatch';

function message(total = 1, ts = 1000): FsChangeMessage {
  return {
    type: 'fs_change',
    v: 1,
    ts,
    batch: {
      total,
      truncated: false,
      roots: ['exports'],
      dirs: [{ root: 'exports', dir: '书', count: total, kinds: ['created'] }],
      files: [{ root: 'exports', path: '书/第1章.md', kind: 'created' }],
    },
  };
}

beforeEach(() => {
  vi.useRealTimers();
  listChapters.mockReset();
  listChapters.mockResolvedValue({ data: { chapters: [] } });
  chapterGet.mockReset();
  useNovelStore.setState({
    autoRefresh: true,
    fsChangeAt: null,
    fsChangeBatches: 0,
    fsReloadAt: null,
    externalChange: null,
    currentNovel: { id: '42', title: '测试书' } as any,
    chapters: [],
  });
});

describe('自动刷新开关', () => {
  it('默认是开的', () => {
    expect(useNovelStore.getState().autoRefresh).toBe(true);
  });

  it('关掉之后推送一条都不刷（验收 d）', async () => {
    vi.useFakeTimers();
    const store = useNovelStore.getState();
    store.setAutoRefresh(false);
    useNovelStore.getState().applyFsChange(message());
    await vi.advanceTimersByTimeAsync(5000);
    expect(listChapters).not.toHaveBeenCalled();
    expect(useNovelStore.getState().fsChangeAt).toBeNull();
    vi.useRealTimers();
  });

  it('开着时只刷当前作品的章节列表，且节流窗口内只刷一次', async () => {
    vi.useFakeTimers();
    useNovelStore.getState().applyFsChange(message(1, 111));
    useNovelStore.getState().applyFsChange(message(2, 222));
    useNovelStore.getState().applyFsChange(message(3, 333));
    await vi.advanceTimersByTimeAsync(2500);
    expect(listChapters).toHaveBeenCalledTimes(1);
    expect(listChapters).toHaveBeenCalledWith('42');
    expect(useNovelStore.getState().fsChangeBatches).toBe(3);
    expect(useNovelStore.getState().fsChangeAt).toBe(333);
    expect(useNovelStore.getState().fsReloadAt).not.toBeNull();
    vi.useRealTimers();
  });

  it('没有打开作品时不做任何请求', async () => {
    vi.useFakeTimers();
    useNovelStore.setState({ currentNovel: null, chapters: [] });
    useNovelStore.getState().applyFsChange(message());
    await vi.advanceTimersByTimeAsync(3000);
    expect(listChapters).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it('空批次直接忽略', () => {
    useNovelStore.getState().applyFsChange(message(0, 9));
    expect(useNovelStore.getState().fsChangeBatches).toBe(0);
  });

  it('偏好写进 localStorage', () => {
    const store = { data: {} as Record<string, string> };
    (globalThis as any).localStorage = {
      getItem: (k: string) => store.data[k] ?? null,
      setItem: (k: string, v: string) => { store.data[k] = v; },
    };
    useNovelStore.getState().setAutoRefresh(false);
    expect(store.data['lizui-auto-refresh-v1']).toBe('0');
    useNovelStore.getState().setAutoRefresh(true);
    expect(store.data['lizui-auto-refresh-v1']).toBe('1');
    delete (globalThis as any).localStorage;
  });
});

describe('外部改动只提示不覆盖', () => {
  it('服务端正文与编辑器不同 ⇒ 置提示位', async () => {
    chapterGet.mockResolvedValue({ data: { content: '服务端的新文字' } });
    const changed = await useNovelStore.getState().detectExternalChange('7', '我本地的旧文字');
    expect(changed).toBe(true);
    expect(useNovelStore.getState().externalChange?.chapterId).toBe('7');
  });

  it('正文一致 ⇒ 不提示（自己保存后不会自己吓自己）', async () => {
    chapterGet.mockResolvedValue({ data: { content: '一样的' } });
    const changed = await useNovelStore.getState().detectExternalChange('7', '一样的');
    expect(changed).toBe(false);
    expect(useNovelStore.getState().externalChange).toBeNull();
  });

  it('接口失败 ⇒ 不提示（拿不到就不用吓人）', async () => {
    chapterGet.mockRejectedValue(new Error('404'));
    const changed = await useNovelStore.getState().detectExternalChange('7', '本地');
    expect(changed).toBe(false);
    expect(useNovelStore.getState().externalChange).toBeNull();
  });

  it('ack 之后提示消失', async () => {
    chapterGet.mockResolvedValue({ data: { content: '新的' } });
    await useNovelStore.getState().detectExternalChange('7', '旧的');
    expect(useNovelStore.getState().externalChange).not.toBeNull();
    useNovelStore.getState().ackExternalChange();
    expect(useNovelStore.getState().externalChange).toBeNull();
  });
});
