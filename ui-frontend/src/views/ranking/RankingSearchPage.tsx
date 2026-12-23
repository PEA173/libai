import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Avatar, Button, Card, Checkbox, Empty, Input, Modal, Space, Spin, Tag, Tooltip, Typography, message } from 'antd';
import {
  ArrowLeftOutlined, BookOutlined, DeleteOutlined, ExperimentOutlined, EyeOutlined,
  FireOutlined, ProfileOutlined, ReadOutlined, SearchOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useRankingStore } from '../../stores/useRankingStore';
import { useInspirationBoxStore } from '../../stores/useInspirationBoxStore';
import { useDownloadStore } from '../../stores/useNovelDownloadStore';
import { clientV1 } from '../../api/client';
import { deconstructFull } from '@/api/inspiration';
import { ensureModelReady } from '../../lib/modelReadyGuard';
import { findDeconstructDepth, loadDeconstructDepthKey } from '../../constants/deconstructDepth';
import { coverageReportMarkdown } from '@/utils/deconstructReport';
import { openBookReadTab } from '@/utils/openBookReadTab';
import { FanqieNovelDetailModal } from '../../components/downloader/FanqieNovelDetailModal';
import { DeconExportButton, type DeconExportSource } from '../../components/DeconExportButton';
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  addFanqieSearchHistory, clearFanqieSearchHistory,
  getFanqieSearchHistory, removeFanqieSearchHistory,
} from '../../utils/fanqieSearchHistory';

const { Search } = Input;
const { Text, Paragraph } = Typography;

function formatNumber(n: number): string {
  if (!n || n <= 0) return '0';
  if (n >= 100000000) return (n / 100000000).toFixed(1) + '亿';
  if (n >= 10000) return (n / 10000).toFixed(1) + '万';
  if (n >= 1000) return (n / 1000).toFixed(1) + '千';
  return String(n);
}

function proxyCoverUrl(url: string | undefined): string {
  if (!url) return '';
  if (url.startsWith('/api/ranking/proxy-image?url=') || url.startsWith('/api/ranking/cover/')) return url;
  if (url.includes('fqnovelpic.com') || url.includes('fanqienovel.com/novel-pic')) {
    return `/api/ranking/proxy-image?url=${encodeURIComponent(url)}`;
  }
  return url;
}

/** 扫榜搜书独立页面：输入联动搜索（防抖），搜索词在地址 ?q= 可恢复。
 * 原弹窗/抽屉两套结果收敛到这一页；详情/阅读/拆书解构/评级/+对标保留。 */
export default function RankingSearchPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const platform = searchParams.get('platform') || 'fanqie';
  const [query, setQuery] = useState(searchParams.get('q') || '');
  const [history, setHistory] = useState<string[]>(() => getFanqieSearchHistory());
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [batchLoading, setBatchLoading] = useState(false);
  const [batchRatings, setBatchRatings] = useState<Array<{ author: string; tier: string }>>([]);
  const [detailBook, setDetailBook] = useState<any | null>(null);
  const [decon, setDecon] = useState<{ title: string; content: string; raw?: DeconExportSource | null } | null>(null);
  const [deconLoadingId, setDeconLoadingId] = useState('');
  const lastSearchedRef = useRef('');

  const {
    searchResults, searchLoading, searchBooks,
    authorSearchResults, authorSearchLoading, searchedAuthorInfo, searchAuthor,
  } = useRankingStore();
  const saveRankingBook = useInspirationBoxStore((s) => s.saveRankingBook);
  const anyLoading = Boolean(searchLoading || authorSearchLoading);

  const runSearch = useCallback((q: string) => {
    const kw = q.trim();
    if (!kw || kw === lastSearchedRef.current) return;
    lastSearchedRef.current = kw;
    setSelectedIds(new Set());
    void Promise.allSettled([searchBooks(kw, platform), searchAuthor(kw, platform)]);
  }, [platform, searchBooks, searchAuthor]);

  // 输入联动：停顿 400ms 自动搜，地址同步 ?q=（刷新/切标签回来可恢复）
  useEffect(() => {
    const kw = query.trim();
    const t = setTimeout(() => {
      setSearchParams(kw ? { q: kw, platform } : { platform }, { replace: true });
      if (kw) runSearch(kw);
    }, 400);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, platform]);

  const submit = (value?: string) => {
    const kw = (value ?? query).trim();
    if (!kw) return;
    setQuery(kw);
    setHistory(addFanqieSearchHistory(kw));
    lastSearchedRef.current = '';
    runSearch(kw);
  };

  const safeBooks = useMemo(() => {
    const seen = new Set<string>();
    const merged: any[] = [];
    for (const item of [...(authorSearchResults || []), ...(searchResults || [])]) {
      const k = String(item?.platform_book_id || item?.book_id || item?.id || item?.title || item?.name || '');
      if (!k || seen.has(k)) continue;
      seen.add(k);
      merged.push({ ...item, platform_book_id: item?.platform_book_id || item?.book_id || item?.id || '', title: item?.title || item?.name || '未命名' });
    }
    return merged;
  }, [authorSearchResults, searchResults]);

  const toggleSelect = (id: string) => setSelectedIds((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  const handleSaveBenchmark = async (book: any) => {
    const r = await saveRankingBook({
      book_id: book.platform_book_id, name: book.title, author: book.author || '',
      category: book.category || '', platform: book.platform || platform,
      heat: book.heat || book.read_count || 0, description: book.synopsis || '',
    });
    if (r === 'saved') {
      message.success({
        content: (<span>已收藏到灵感暂存箱<Button size="small" type="primary" style={{ marginLeft: 8 }}
          onClick={() => { message.destroy('bench-saved'); navigate('/inspirations'); }}>前往灵感箱</Button></span>),
        duration: 5, key: 'bench-saved',
      });
    } else if (r === 'exists') message.info('该书已在灵感暂存箱中');
  };

  const handleRating = async (book: any) => {
    if (!book.author) { message.warning('这本书没作者名，评不了级'); return; }
    try {
      const res: any = await clientV1.get('/ranking/search-author', { params: { author: book.author, platform } });
      const tier = res?.author_info?.tier;
      if (tier) message.success(`${book.author} · ${tier}`);
      else message.warning(`未查到「${book.author}」的段位`);
    } catch { message.warning(`「${book.author}」评级失败，稍后重试`); }
  };

  const deconstructOne = async (book: any): Promise<boolean> => {
    if (!ensureModelReady('AI 拆书解构')) return false;
    const bookId = String(book.platform_book_id || '').replace(/^fanqie_/, '');
    try { useDownloadStore.getState().registerTask(bookId, book.title || ''); } catch { /* 忽略 */ }
    const depth = findDeconstructDepth(loadDeconstructDepthKey());
    const res = await deconstructFull([{
      book_id: bookId, name: book.title || '', author: book.author || '',
      category: book.category === '未知' ? '' : (book.category || ''),
      gender: 'male', platform: book.platform || platform,
      heat: book.heat || book.read_count || 0, cover_url: book.cover_url || '',
      description: book.synopsis || '',
    } as any], undefined, depth.channel, depth.max, depth.timeout, undefined, undefined, undefined, depth.sampleWindows);
    const genes = (res as any)?.results?.[bookId] || (res as any)?.results?.[book.platform_book_id];
    if (!genes) {
      setDecon({ title: book.title, content: `拆书失败：${(res as any)?.errors?.[bookId] || '后端未返回本书拆解结果（正文残缺或模型无有效输出）'}` });
      return false;
    }
    const cov = (res as any)?.coverage?.[bookId] || (res as any)?.coverage?.[book.platform_book_id] || null;
    const reportMd = coverageReportMarkdown(cov);
    setDecon({
      title: book.title,
      content: `${reportMd ? `${reportMd}\n\n` : ''}${JSON.stringify(genes, null, 2)}`,
      raw: { title: book.title, cov, genes },
    });
    return true;
  };

  const handleDeconstruct = async (book: any) => {
    setDeconLoadingId(book.platform_book_id);
    try { await deconstructOne(book); }
    catch { setDecon({ title: book.title, content: '拆书失败，请检查模型配置后重试。' }); }
    finally { setDeconLoadingId(''); }
  };

  const handleBatchDeconstruct = async () => {
    const books = safeBooks.filter((b) => selectedIds.has(b.platform_book_id));
    if (!books.length) return;
    setBatchLoading(true);
    let ok = 0;
    try {
      for (const b of books) { if (await deconstructOne(b)) ok += 1; }
      if (ok === books.length) message.success(`批量拆书解构完成 ${ok} 本（结果见弹窗，最后一本）`);
      else if (ok > 0) message.warning(`批量拆书部分完成：成功 ${ok}/${books.length} 本`);
      else message.error(`批量拆书全部失败（${books.length} 本）`);
    } finally { setBatchLoading(false); }
  };

  const handleBatchRating = async () => {
    const authors = [...new Set(safeBooks.filter((b) => selectedIds.has(b.platform_book_id)).map((b) => b.author).filter(Boolean))];
    if (!authors.length) return;
    setBatchLoading(true);
    const rated: Array<{ author: string; tier: string }> = [];
    const failed: string[] = [];
    try {
      for (const author of authors) {
        try {
          const res: any = await clientV1.get('/ranking/search-author', { params: { author, platform } });
          const tier = res?.author_info?.tier;
          if (tier) rated.push({ author, tier }); else failed.push(author);
        } catch { failed.push(author); }
      }
      setBatchRatings(rated);
      if (rated.length) message.success(`批量评级完成 ${rated.length}/${authors.length} 位`);
      if (failed.length) message.warning(`以下作者评级失败：${failed.join('、')}`);
    } finally { setBatchLoading(false); }
  };

  const authorInfo = searchedAuthorInfo || null;

  return (
    <div style={{ padding: '16px 24px', maxWidth: 980, margin: '0 auto' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate(-1)}>返回扫榜</Button>
        <Text strong style={{ fontSize: 18 }}>搜索榜单作品</Text>
        {safeBooks.length > 0 && <Text type="secondary">共 {safeBooks.length} 本</Text>}
        {anyLoading && <Text type="secondary">搜索中…</Text>}
      </div>
      <Search
        placeholder="搜榜单作品或作者，支持拼音（全拼/首字母）..."
        enterButton={<SearchOutlined />}
        value={query}
        autoFocus
        onChange={(e) => setQuery(e.target.value)}
        onSearch={submit}
        loading={anyLoading}
        allowClear
        size="large"
      />
      {history.length > 0 && (
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, marginTop: 10 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>搜索记录：</Text>
          {history.slice(0, 10).map((item) => (
            <Tag key={item} closable
              onClose={(e) => { e.preventDefault(); e.stopPropagation(); setHistory(removeFanqieSearchHistory(item)); }}
              onClick={() => submit(item)} style={{ cursor: 'pointer', margin: 0 }}>{item}</Tag>
          ))}
          <Button type="link" size="small" icon={<DeleteOutlined />}
            onClick={() => setHistory(clearFanqieSearchHistory())} style={{ padding: 0, fontSize: 12 }}>清空</Button>
        </div>
      )}

      <Spin spinning={anyLoading && safeBooks.length === 0} tip="正在检索本地榜单与源站..." style={{ minHeight: 240 }}>
        <div style={{ marginTop: 16 }}>
          {authorInfo && (
            <Card size="small" style={{ marginBottom: 16, borderRadius: 12 }}>
              <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
                <Avatar size={56} src={proxyCoverUrl(authorInfo.avatar_url) || undefined} style={{ borderRadius: 12 }}>
                  {!authorInfo.avatar_url && (authorInfo.name?.[0] || '作')}
                </Avatar>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <Space wrap>
                    <Text strong style={{ fontSize: 17 }}>{authorInfo.name || '未知作者'}</Text>
                    {authorInfo.tier && <Tag color="purple"><FireOutlined /> {authorInfo.tier}</Tag>}
                    <Text type="secondary">作品 {authorInfo.works_count || 0} 本 · 总字数 {formatNumber(authorInfo.total_words || 0)}
                      {authorInfo.fans_count > 0 ? ` · 粉丝 ${formatNumber(authorInfo.fans_count)}` : ''}
                      {` · 已完结 ${authorInfo.completed_count || 0} 本`}</Text>
                  </Space>
                  {authorInfo.introduction && (
                    <Paragraph ellipsis={{ rows: 2 }} type="secondary" style={{ margin: '6px 0 0', fontSize: 12 }}>
                      {authorInfo.introduction}
                    </Paragraph>
                  )}
                </div>
              </div>
            </Card>
          )}

          {batchRatings.length > 0 && (
            <div style={{ marginBottom: 10, display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
              <Text type="secondary" style={{ fontSize: 12 }}>批量评级结果：</Text>
              {batchRatings.map((r) => <Tag key={r.author} color="purple" style={{ margin: 0 }}>{r.author} · {r.tier}</Tag>)}
            </div>
          )}

          {safeBooks.length > 0 && (
            <div style={{ marginBottom: 10, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <Text strong>相关作品（{safeBooks.length} 本）
                {selectedIds.size > 0 && <Tag color="purple" style={{ marginLeft: 8 }}>已选 {selectedIds.size} 本</Tag>}
              </Text>
              <Space size={4}>
                <Button size="small" icon={<ThunderboltOutlined />} disabled={selectedIds.size === 0 || batchLoading}
                  loading={batchLoading} onClick={() => void handleBatchDeconstruct()}>批量拆书解构</Button>
                <Button size="small" icon={<ProfileOutlined />} disabled={selectedIds.size === 0 || batchLoading}
                  loading={batchLoading} onClick={() => void handleBatchRating()}>批量评级</Button>
                <Button size="small" type="text" disabled={batchLoading}
                  onClick={() => setSelectedIds(selectedIds.size === safeBooks.length ? new Set() : new Set(safeBooks.map((b) => b.platform_book_id)))}>
                  {selectedIds.size === safeBooks.length ? '取消全选' : '全选'}
                </Button>
              </Space>
            </div>
          )}

          {!anyLoading && query.trim() && safeBooks.length === 0 && (
            <Empty description={<span>未找到相关作品<br />换个关键词试试，拼音也可以（如 shirizhongyan / srzy）</span>} />
          )}
          {!query.trim() && safeBooks.length === 0 && (
            <Empty description="输入书名或作者名开始搜索，拼音也可以" />
          )}

          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {safeBooks.map((book: any, idx: number) => {
              const bookId = book.platform_book_id || '';
              const isSelected = selectedIds.has(bookId);
              const heat = book.heat || book.read_count || book.weekly_clicks || 0;
              return (
                <Card key={bookId || idx} size="small"
                  style={{ borderRadius: 10, border: isSelected ? '2px solid var(--ds-accent)' : undefined }}
                  styles={{ body: { padding: 12 } }}>
                  <div style={{ display: 'flex', gap: 12 }}>
                    <Checkbox checked={isSelected} onChange={() => toggleSelect(bookId)} style={{ marginTop: 4 }} />
                    <div style={{ width: 60, height: 82, borderRadius: 6, overflow: 'hidden', flexShrink: 0, background: 'var(--ds-surface-hover)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                      {book.cover_url
                        ? <img src={proxyCoverUrl(book.cover_url)} alt={book.title} style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                            onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }} />
                        : <BookOutlined style={{ fontSize: 22 }} />}
                    </div>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <Space wrap size={6}>
                        <Text strong style={{ fontSize: 15 }}>{book.title}</Text>
                        <Tag color={(book.status || '').includes('完') ? 'success' : 'processing'} style={{ margin: 0 }}>{book.status || '连载中'}</Tag>
                        {book.category && book.category !== '未知' && <Tag style={{ margin: 0 }}>{book.category}</Tag>}
                        {book.current_rank > 0 && <Tag color="gold" style={{ margin: 0 }}>#{book.current_rank}</Tag>}
                      </Space>
                      <div style={{ marginTop: 4 }}>
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          {book.author || '未知作者'} · {book.word_count ? `${formatNumber(book.word_count)}字` : '字数源站未提供'} · {heat ? `${formatNumber(heat)}在读` : '热度源站未提供'}
                          {book.collection_count > 0 ? ` · ${formatNumber(book.collection_count)}收藏` : ''}
                          {book.last_chapter_title ? ` · 最新：${book.last_chapter_title}` : ''}
                        </Text>
                      </div>
                      <Paragraph ellipsis={{ rows: 2 }} type="secondary" style={{ fontSize: 12, margin: '4px 0 8px' }}>
                        {book.synopsis || '暂无简介'}
                      </Paragraph>
                      <Space wrap size={6}>
                        <Button size="small" icon={<EyeOutlined />} onClick={() => setDetailBook(book)}>详情</Button>
                        <Button size="small" icon={<ReadOutlined />}
                          onClick={() => openBookReadTab(navigate, { bookId: String(bookId).replace(/^fanqie_/, ''), title: book.title })}>阅读</Button>
                        <Button size="small" icon={<ExperimentOutlined />} loading={deconLoadingId === bookId}
                          onClick={() => void handleDeconstruct(book)}>拆书解构</Button>
                        <Tooltip title="作者实力评级">
                          <Button size="small" icon={<ProfileOutlined />} onClick={() => void handleRating(book)}>评级</Button>
                        </Tooltip>
                        <Button size="small" onClick={() => void handleSaveBenchmark(book)}>+对标</Button>
                      </Space>
                    </div>
                  </div>
                </Card>
              );
            })}
          </div>
        </div>
      </Spin>

      {detailBook && (
        <FanqieNovelDetailModal
          open
          bookId={detailBook.platform_book_id || detailBook.book_id || ''}
          initialTitle={detailBook.title || ''}
          initialAuthor={detailBook.author || ''}
          initialCover={detailBook.cover_url || ''}
          onClose={() => setDetailBook(null)}
          onStartDeconstruct={() => void handleDeconstruct(detailBook)}
        />
      )}
      <Modal open={Boolean(decon)} title={`拆书解构 · ${decon?.title || ''}`} footer={null}
        onCancel={() => setDecon(null)} width={panelWidth(760)} styles={{ body: { maxHeight: '72vh', overflowY: 'auto' } }}>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginBottom: 8 }}>
          <DeconExportButton source={decon?.raw || null} />
        </div>
        <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 12 }}>{decon?.content}</pre>
      </Modal>
    </div>
  );
}
