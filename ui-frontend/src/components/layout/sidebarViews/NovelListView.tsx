/* ========================================
 * NovelListView — 侧栏「作品」视图
 * ======================================== */
import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useNovelStore } from '@/stores/useNovelStore';
import ObjectListView, { type ListRow } from './ObjectListView';
import { getNovelChannel } from '@/views/bookshelf/Bookshelf';

/** 与书架页频道筛选同源：全部 / 男频 / 女频 / 剧本 */
const CHANNEL_FILTERS = [
  { label: '全部', value: 'all' },
  { label: '男频', value: '男频' },
  { label: '女频', value: '女频' },
  { label: '剧本', value: '剧本' },
];

function formatWords(n: number): string {
  // 精确到个位，不用万字约数（用户 2026-12-21 要求）
  return `${n.toLocaleString()} 字`;
}

export default function NovelListView({ activeId, compact = false }: { activeId: string | null; compact?: boolean }) {
  const navigate = useNavigate();
  const novels = useNovelStore((s) => s.novels);
  const isInitialized = useNovelStore((s) => s.isInitialized);
  const loadNovels = useNovelStore((s) => s.loadNovels);
  // 频道筛选：与书架页同一套 getNovelChannel 派生，口径一致
  const [channelFilter, setChannelFilter] = useState('all');

  useEffect(() => {
    if (!isInitialized) void loadNovels();
  }, [isInitialized, loadNovels]);

  const rows: ListRow[] = useMemo(
    () =>
      novels
        .filter((n) => channelFilter === 'all' || getNovelChannel(n) === channelFilter)
        .map((n) => ({
          id: n.id,
          title: n.title,
          meta: `${n.chapterCount ?? 0} 章 · ${formatWords(n.wordCount ?? 0)}`,
        })),
    [novels, channelFilter]
  );

  return (
    <ObjectListView
      rows={rows}
      totalCount={novels.length}
      filters={CHANNEL_FILTERS}
      activeFilter={channelFilter}
      onFilterChange={setChannelFilter}
      activeId={activeId}
      onSelect={(id) => navigate(`/chapters/${id}`)}
      searchPlaceholder="搜索作品"
      emptyText="还没有作品，去书架新建一部"
      loading={!isInitialized}
      compact={compact}
      action={{ label: '去书架新建', onClick: () => navigate('/') }}
    />
  );
}
