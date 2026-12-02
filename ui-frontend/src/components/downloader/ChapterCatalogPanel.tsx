/**
 * ChapterCatalogPanel —— 完整章节目录面板（V26.4）
 *
 * 官方目录 × 本地下载状态逐章对齐，唯一实现、两处消费：
 * - 下载书库详情抽屉（DownloadedNovelDrawer）新「完整目录」Tab
 * - 孵化「AI 扫榜」面板书籍图标点开的章节目录 Modal
 *
 * 支持 全部/已下载/缺失 三态过滤 + 分页；缺失章显示官方真实标题。
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Empty, Input, Segmented, Spin, Tag, Typography, Select } from 'antd';
import { CheckCircleFilled, SearchOutlined } from '@ant-design/icons';
import { getNovelCatalog, type CatalogChapter, type NovelCatalog } from '../../api/downloader';

const { Text } = Typography;

const PAGE_SIZE_OPTIONS: { value: number; label: string }[] = [
  { value: 50, label: '50 条/页' },
  { value: 100, label: '100 条/页' },
  { value: 200, label: '200 条/页' },
  { value: 1000000, label: '全部' },
];

type FilterKey = 'all' | 'downloaded' | 'missing';

export const ChapterCatalogPanel: React.FC<{
  /** 书库 novel id 或 source_book_id（含 fanqie_ 前缀均可） */
  novelId: string;
  /** 面板标题下方的一句话说明（可选） */
  subtitle?: string;
  /** 点击已下载章节时回调（下载书库场景可跳转阅读） */
  onOpenChapter?: (chapterNumber: number) => void;
}> = ({ novelId, subtitle, onOpenChapter }) => {
  const [catalog, setCatalog] = useState<NovelCatalog | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState<FilterKey>('all');
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(100);

  const load = useCallback(
    async (refresh = false) => {
      if (!novelId) return;
      setLoading(true);
      setError('');
      try {
        const d = await getNovelCatalog(novelId, refresh);
        setCatalog(d);
      } catch (e: any) {
        setError(e?.response?.data?.detail || e?.message || '目录加载失败');
      } finally {
        setLoading(false);
      }
    },
    [novelId],
  );

  useEffect(() => {
    setFilter('all');
    setKeyword('');
    setPage(1);
    void load(false);
  }, [novelId, load]);

  const chapters: CatalogChapter[] = catalog?.chapters ?? [];
  const filtered = chapters.filter((c) => {
    if (filter === 'downloaded' && !c.downloaded) return false;
    if (filter === 'missing' && c.downloaded) return false;
    if (keyword && !(c.title.includes(keyword) || String(c.number).includes(keyword))) return false;
    return true;
  });
  const pageItems = filtered.slice((page - 1) * pageSize, page * pageSize);

  return (
    <div>
      {/* 统计头 */}
      {catalog && (
        <div style={{ marginBottom: 10, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Text strong style={{ fontSize: 13 }}>
            {catalog.title}
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{catalog.author}</Text>
          <Tag color={catalog.downloaded >= catalog.total ? 'success' : 'warning'} style={{ margin: 0, fontSize: 11 }}>
            {catalog.downloaded}/{catalog.total} 章
          </Tag>
          {catalog.missing > 0 && (
            <Tag color="orange" style={{ margin: 0, fontSize: 11 }}>
              缺 {catalog.missing} 章
            </Tag>
          )}
          {!catalog.official_toc && (
            <Tag style={{ margin: 0, fontSize: 11 }}>官方目录未获取（本地视角）</Tag>
          )}
          {subtitle ? (
            <Text type="secondary" style={{ fontSize: 11 }}>{subtitle}</Text>
          ) : null}
        </div>
      )}

      {/* 过滤器 + 搜索 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
        <Segmented
          size="small"
          value={filter}
          onChange={(v) => { setFilter(v as FilterKey); setPage(1); }}
          options={[
            { value: 'all', label: `全部 ${catalog?.total ?? 0}` },
            { value: 'downloaded', label: `已下载 ${catalog?.downloaded ?? 0}` },
            { value: 'missing', label: `缺失 ${catalog?.missing ?? 0}` },
          ]}
        />
        <Input
          size="small"
          allowClear
          prefix={<SearchOutlined style={{ color: 'var(--ds-text-secondary, var(--ds-neutral-400))' }} />}
          placeholder="搜章名/章号"
          style={{ width: 170 }}
          value={keyword}
          onChange={(e) => { setKeyword(e.target.value); setPage(1); }}
        />
        <a
          onClick={() => void load(true)}
          style={{ fontSize: 12, marginLeft: 'auto' }}
        >
          刷新官方目录
        </a>
      </div>

      {/* 列表 */}
      <Spin spinning={loading}>
        {error ? (
          <div style={{ color: 'var(--ds-warning-500)', fontSize: 12, padding: '12px 0' }}>{error}</div>
        ) : pageItems.length === 0 ? (
          <Empty
            description={chapters.length === 0 ? '尚无目录数据（拆书/下载后生成）' : '当前过滤条件下没有章节'}
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            style={{ padding: '20px 0' }}
          />
        ) : (
          <div style={{ maxHeight: 460, overflow: 'auto', border: '1px solid var(--ds-border)', borderRadius: 8 }}>
            {pageItems.map((c) => (
              <div
                key={c.number}
                onClick={() => {
                  if (c.downloaded && onOpenChapter) onOpenChapter(c.number);
                }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '5px 10px',
                  borderBottom: '1px solid var(--ds-border)',
                  fontSize: 12,
                  cursor: c.downloaded && onOpenChapter ? 'pointer' : 'default',
                  opacity: c.downloaded ? 1 : 0.75,
                }}
              >
                <span style={{ width: 46, textAlign: 'right', color: 'var(--ds-text-secondary, var(--ds-neutral-500))', flexShrink: 0 }}>
                  {c.number}
                </span>
                {c.downloaded ? (
                  <CheckCircleFilled style={{ color: 'var(--ds-success-500)', fontSize: 12, flexShrink: 0 }} />
                ) : (
                  <Tag color="orange" style={{ margin: 0, fontSize: 10, lineHeight: '16px', flexShrink: 0 }}>
                    缺失
                  </Tag>
                )}
                <span
                  style={{
                    flex: 1,
                    minWidth: 0,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    color: c.downloaded ? 'var(--ds-text-primary, var(--ds-neutral-800))' : 'var(--ds-text-secondary, var(--ds-neutral-400))',
                  }}
                  title={c.title}
                >
                  {c.title}
                </span>
                {c.downloaded && c.word_count ? (
                  <Text type="secondary" style={{ fontSize: 11, flexShrink: 0 }}>
                    {c.word_count} 字
                  </Text>
                ) : null}
              </div>
            ))}
          </div>
        )}

        {filtered.length > pageSize && (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 8 }}>
            <Text type="secondary" style={{ fontSize: 11 }}>
              第 {(page - 1) * pageSize + 1}-{Math.min(page * pageSize, filtered.length)} 条 / 共 {filtered.length} 条
            </Text>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              {/* V26.8: 单页条数切换（用户要求） */}
              <Select
                size="small"
                value={pageSize}
                onChange={(v) => { setPageSize(v); setPage(1); }}
                options={PAGE_SIZE_OPTIONS.map((n) => ({ value: n, label: `${n} 条/页` }))}
                style={{ width: 92 }}
              />
              <a onClick={() => setPage((p) => Math.max(1, p - 1))} style={{ fontSize: 12, opacity: page > 1 ? 1 : 0.4 }}>
                上一页
              </a>
              <Text type="secondary" style={{ fontSize: 12 }}>{page} / {Math.ceil(filtered.length / pageSize)}</Text>
              <a
                onClick={() => setPage((p) => (p * pageSize < filtered.length ? p + 1 : p))}
                style={{ fontSize: 12, opacity: page * pageSize < filtered.length ? 1 : 0.4 }}
              >
                下一页
              </a>
            </div>
          </div>
        )}
      </Spin>
    </div>
  );
};

export default ChapterCatalogPanel;
