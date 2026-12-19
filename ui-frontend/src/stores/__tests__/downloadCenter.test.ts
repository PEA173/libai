import { describe, expect, it } from 'vitest';
import {
  parseBookId,
  detailRouteFor,
  platformLabel, KIND_LABELS,
  keepActiveOnly,
  reconcileNovelTasks,
  type BackendTaskRow,
  type NovelTaskLike,
} from '../downloadCenter';

describe('平台解析与详情分流', () => {
  it('外部平台保留前缀，番茄剥前缀', () => {
    expect(parseBookId('qidian_123')).toEqual({ progressKey: 'qidian_123', platform: 'qidian', rawId: '123' });
    expect(parseBookId('jjwxc_456').platform).toBe('jjwxc');
    expect(parseBookId('fanqie_789')).toEqual({ progressKey: '789', platform: 'fanqie', rawId: '789' });
  });

  it('裸 id 平台未知，不猜番茄', () => {
    expect(parseBookId('7143038691944959011').platform).toBe('');
    expect(platformLabel('')).toBe('平台未知');
    const route = detailRouteFor('7143038691944959011', '');
    expect(route.unknownPlatform).toBe(true);
    expect(route.platformText).toBe('平台未知');
  });

  it('起点/晋江详情带前缀走各自平台', () => {
    expect(detailRouteFor('qidian_123').detailBookId).toBe('qidian_123');
    expect(detailRouteFor('123', 'qidian').detailBookId).toBe('qidian_123');
    expect(detailRouteFor('456', 'jjwxc').platformText).toBe('晋江');
    expect(detailRouteFor('789', 'fanqie').detailBookId).toBe('789');
    expect(detailRouteFor('789', 'fanqie').unknownPlatform).toBe(false);
  });
});

describe('清除历史只清已结束', () => {
  it('进行中/暂停保留，完成/失败/取消/中断清掉', () => {
    const tasks = [
      { id: 1, status: 'downloading' },
      { id: 2, status: 'analyzing' },
      { id: 3, status: 'pending' },
      { id: 4, status: 'paused' },
      { id: 5, status: 'completed' },
      { id: 6, status: 'failed' },
      { id: 7, status: 'cancelled' },
      { id: 8, status: 'interrupted' },
      { id: 9, status: 'partial' },
    ];
    // partial 还能补全缺失章节，清历史保留补全入口
expect(keepActiveOnly(tasks).map((t) => t.id)).toEqual([1, 2, 3, 4, 9]);
  });
});

function row(partial: Partial<BackendTaskRow>): BackendTaskRow {
  return {
    task_key: 'novel:x', kind: 'novel', ref_id: 'x', title: '', platform: '',
    status: 'completed', percent: 100, current: 0, total: 0, message: '',
    dest_path: '', file_size: 0, started_at: 0, updated_at: 0, finished_at: 0,
    ...partial,
  };
}

function local(partial: Partial<NovelTaskLike>): NovelTaskLike {
  return {
    bookId: 'x', bookName: '本地书名', platform: '', status: 'downloading',
    percent: 10, currentChapter: 1, totalChapters: 10, message: '',
    startedAt: Date.now() - 60000, elapsedSeconds: 60,
    ...partial,
  };
}

describe('历史对账以后端为准', () => {
  const now = Date.now();

  it('后端状态/平台/落点覆盖本地', () => {
    const merged = reconcileNovelTasks(
      [local({ bookId: 'qidian_1', status: 'downloading', percent: 10 })],
      [row({
        ref_id: 'qidian_1', title: '起点书', platform: 'qidian',
        status: 'interrupted', percent: 30, current: 3, total: 10,
        message: '任务已中断（软件或后端重启），可重试', dest_path: '/books/起点书',
        started_at: now / 1000 - 120,
      })],
      now,
    );
    expect(merged).toHaveLength(1);
    expect(merged[0].status).toBe('interrupted');
    expect(merged[0].platform).toBe('qidian');
    expect(merged[0].bookName).toBe('起点书');
    expect(merged[0].destPath).toBe('/books/起点书');
  });

  it('本地进行中但后端已无 → 标已中断，不假装进行中', () => {
    const merged = reconcileNovelTasks(
      [local({ bookId: 'gone', status: 'downloading', startedAt: now - 120000 })],
      [],
      now,
    );
    expect(merged[0].status).toBe('interrupted');
    expect(merged[0].message).toContain('可重试');
  });

  it('刚注册宽限内的进行中不误标中断', () => {
    const merged = reconcileNovelTasks(
      [local({ bookId: 'fresh', status: 'pending', startedAt: now - 3000 })],
      [],
      now,
    );
    expect(merged[0].status).toBe('pending');
  });

  it('后端有本地没有（另一客户端）补进来；存量已结束保留且平台未知', () => {
    const merged = reconcileNovelTasks(
      [local({ bookId: 'old', status: 'completed', percent: 100, startedAt: now - 86400000 })],
      [row({ ref_id: 'qimao_7', title: '七猫书', platform: 'qimao', status: 'completed', started_at: now / 1000 - 60 })],
      now,
    );
    expect(merged.map((t) => t.bookId)).toEqual(['qimao_7', 'old']);
    expect(merged[0].platform).toBe('qimao');
    expect(merged[1].platform).toBe('');
    expect(platformLabel(merged[1].platform)).toBe('平台未知');
  });
});

describe('下载中心新通道', () => {
  it('插件/更新/浏览器有中文标签', () => {
    expect(KIND_LABELS.plugin).toBe('插件安装');
    expect(KIND_LABELS.update).toBe('软件更新');
    expect(KIND_LABELS.browser).toBe('浏览器下载');
  });
});
