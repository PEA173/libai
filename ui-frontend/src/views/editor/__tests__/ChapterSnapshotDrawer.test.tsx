/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ChapterSnapshotDrawer from '../ChapterSnapshotDrawer';
import { novelApi } from '@/api/novel';

vi.mock('@/api/novel', () => ({
  novelApi: {
    listChapterVersions: vi.fn(),
    getChapterVersion: vi.fn(),
    createSnapshot: vi.fn(),
    rollbackVersion: vi.fn(),
    publishChapter: vi.fn(),
  },
}));

describe('G-16 章节历史快照与双栏对照时光机 (ChapterSnapshotDrawer)', () => {
  const mockVersions = [
    {
      version: 2,
      versionNo: 2,
      createdAt: '2026-11-14 00:00:00',
      wordCount: 1500,
      source: '修改前快照',
      published: true,
      publishedAt: '2026-11-14 00:05:00',
    },
    {
      version: 1,
      versionNo: 1,
      createdAt: '2026-11-13 23:00:00',
      wordCount: 1200,
      source: '初始草稿',
      published: false,
      publishedAt: '',
    },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(novelApi.listChapterVersions).mockResolvedValue(mockVersions);
    vi.mocked(novelApi.getChapterVersion).mockImplementation(async (_n, _c, v) => ({
      version: v,
      versionNo: v,
      createdAt: '2026-11-14 00:00:00',
      wordCount: v === 2 ? 1500 : 1200,
      source: v === 2 ? '修改前快照' : '初始草稿',
      published: v === 2,
      publishedAt: '',
      revisionId: '',
      content: v === 2 ? '第二版快照正文内容：主角拔出了紫霄神剑。' : '第一版正文内容：主角在后山修行。',
    }));
  });

  it('1. 打开抽屉时正确拉取并渲染版本快照时间轴', async () => {
    render(
      <ChapterSnapshotDrawer
        open={true}
        onClose={vi.fn()}
        novelId="novel_1"
        chapterId="ch_1"
        currentContent="当前正在编辑的第三版正文"
      />
    );

    expect(await screen.findByText('章节历史快照与对照 (Snapshots)')).toBeTruthy();
    expect(await screen.findByText('v2')).toBeTruthy();
    expect(screen.getByText('v1')).toBeTruthy();
    expect(screen.getByText('已发布')).toBeTruthy();
  });

  it('2. 默认加载最新快照并渲染双栏并排对照', async () => {
    render(
      <ChapterSnapshotDrawer
        open={true}
        onClose={vi.fn()}
        novelId="novel_1"
        chapterId="ch_1"
        currentContent="当前正在编辑的第三版正文"
      />
    );

    expect(await screen.findByText('历史快照草稿 (v2)')).toBeTruthy();
    expect(screen.getByText('当前最新编辑稿 (Live Draft)')).toBeTruthy();
    expect(await screen.findByText('第二版快照正文内容：主角拔出了紫霄神剑。')).toBeTruthy();
    expect(screen.getByText('当前正在编辑的第三版正文')).toBeTruthy();
  });

  it('3. 点击切换视图模式至精细差异对比 (Diff View)', async () => {
    render(
      <ChapterSnapshotDrawer
        open={true}
        onClose={vi.fn()}
        novelId="novel_1"
        chapterId="ch_1"
        currentContent="当前正在编辑的第三版正文"
      />
    );

    const diffRadio = await screen.findByText('精细差异');
    fireEvent.click(diffRadio);

    expect(await screen.findByText('快照独有（已删除）')).toBeTruthy();
    expect(screen.getByText('当前新增内容')).toBeTruthy();
  });
});
