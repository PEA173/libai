import React, { useState } from 'react';
import { Input, Card, Tag, Avatar, Spin, message, Typography, Modal, Empty, Badge, Checkbox, Button, Space, Tooltip, Popover } from 'antd';
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  SearchOutlined, UserOutlined, BookOutlined, FireOutlined,
  EyeOutlined, ClockCircleOutlined, ReadOutlined,
  TeamOutlined, CalendarOutlined, FileTextOutlined,
  ThunderboltOutlined, ProfileOutlined,
  DeleteOutlined,
} from '@ant-design/icons';
import { useRankingStore } from '../stores/useRankingStore';
import { clientV1 } from '../api/client';
import { useSettingsStore } from '../stores/useSettingsStore';
import { DS_Z } from '@/design-system/tokens/layers';
import { FanqieNovelDetailModal } from './downloader/FanqieNovelDetailModal';
import {
  getFanqieSearchHistory,
  addFanqieSearchHistory,
  removeFanqieSearchHistory,
  clearFanqieSearchHistory,
} from '../utils/fanqieSearchHistory';

const { Search } = Input;
const { Text, Paragraph } = Typography;

function getStyles(_isDark: boolean) {
  return {
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
    cardBg: 'var(--ds-surface)',
    cardBorder: 'var(--ds-border)',
    drawerBg: 'var(--ds-canvas)',
    hoverBg: 'var(--ds-surface-hover)',
  };
}

function formatNumber(n: number): string {
  if (!n || n <= 0) return '0';
  if (n >= 100000000) return (n / 100000000).toFixed(1) + '亿';
  if (n >= 10000) return (n / 10000).toFixed(1) + '万';
  if (n >= 1000) return (n / 1000).toFixed(1) + '千';
  return String(n);
}

function formatTime(timeStr: string): string {
  if (!timeStr) return '未知';
  try {
    const d = new Date(timeStr);
    if (isNaN(d.getTime())) return timeStr;
    const now = new Date();
    const diff = now.getTime() - d.getTime();
    if (diff < 60000) return '刚刚';
    if (diff < 3600000) return `${Math.floor(diff / 60000)}分钟前`;
    if (diff < 86400000) return `${Math.floor(diff / 3600000)}小时前`;
    if (diff < 2592000000) return `${Math.floor(diff / 86400000)}天前`;
    return d.toLocaleDateString('zh-CN');
  } catch {
    return timeStr;
  }
}

function proxyCoverUrl(url: string | undefined): string {
  if (!url) return '';
  // 已是代理URL或本地缓存封面，直接返回（避免双重编码）
  if (url.startsWith('/api/ranking/proxy-image?url=') || url.startsWith('/api/ranking/cover/')) return url;
  // 番茄CDN图片需要通过后端代理绕过浏览器 ORB 策略
  if (url.includes('fqnovelpic.com') || url.includes('fanqienovel.com/novel-pic')) {
    return `/api/ranking/proxy-image?url=${encodeURIComponent(url)}`;
  }
  return url;
}

function getCoverGradient(seed: number, isDark = true) {
  const gradients = isDark ? [
    'linear-gradient(135deg, var(--ds-primary) 0%, var(--ds-purple-6, var(--ds-primary)) 100%)',
    'linear-gradient(135deg, var(--ds-magenta-5, var(--ds-primary)) 0%, var(--ds-red-5, var(--ds-error)) 100%)',
    'linear-gradient(135deg, var(--ds-cyan-5, var(--ds-info)) 0%, var(--ds-blue-5, var(--ds-primary)) 100%)',
    'linear-gradient(135deg, var(--ds-green-5, var(--ds-success)) 0%, var(--ds-teal-5, var(--ds-success)) 100%)',
    'linear-gradient(135deg, var(--ds-orange-5, var(--ds-warning)) 0%, var(--ds-gold-5, var(--ds-warning)) 100%)',
    'linear-gradient(135deg, var(--ds-purple-5, var(--ds-primary)) 0%, var(--ds-magenta-4, var(--ds-primary)) 100%)',
  ] : [
    'linear-gradient(145deg, var(--ds-accent-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-warning-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-info-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-success-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-error-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-canvas-tertiary) 0%, var(--ds-surface) 100%)',
  ];
  return gradients[seed % gradients.length];
}

/** onSearch：宿主页已有更全的检索结果弹窗时委托过去（如 AI 扫榜页的批量拆书弹窗），
 * 本组件只留一个搜索框入口，不再与宿主按钮并排成双搜索入口（边角批2 第14项）。 */
export const UnifiedSearchBar: React.FC<{ onSearch?: (query: string) => void }> = ({ onSearch }) => {
  const { theme: currentTheme } = useSettingsStore();
  const isDark = currentTheme === 'dark';
  const styles = getStyles(isDark);

  const [query, setQuery] = useState('');
  const [platform] = useState('fanqie');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedBook, setSelectedBook] = useState<any | null>(null);
  const [bookDetailOpen, setBookDetailOpen] = useState(false);
  const [selectedBookIds, setSelectedBookIds] = useState<Set<string>>(new Set());
  const [batchLoading, setBatchLoading] = useState(false);
  const [searchHistory, setSearchHistory] = useState<string[]>(() => getFanqieSearchHistory());

  const {
    selectedPlatform,
    searchResults, searchLoading, searchBooks,
    authorSearchResults, authorSearchLoading, searchedAuthorInfo,
    searchAuthor, clearAuthorSearch,
  } = useRankingStore();

  const activePlatform = selectedPlatform || platform;

  const handleSearch = async (value?: string) => {
    const q = (value ?? query).trim();
    if (!q) return;
    setQuery(q);
    setSearchHistory(addFanqieSearchHistory(q));
    setSelectedBookIds(new Set());
    if (onSearch) { onSearch(q); return; }
    setDrawerOpen(true);
    await Promise.allSettled([
      searchBooks(q, activePlatform),
      searchAuthor(q, activePlatform),
    ]);
  };

  const handleBookClick = (book: any) => {
    setSelectedBook(book);
    setBookDetailOpen(true);
  };

  const handleUploadFulltext = (_book: any) => {
    message.info('全文拆解入口已下线，请使用拆书功能重新发起');
  };

  // ===== 多选批量操作 =====
  const toggleBookSelection = (bookId: string, e?: React.MouseEvent) => {
    e?.stopPropagation();
    setSelectedBookIds(prev => {
      const next = new Set(prev);
      if (next.has(bookId)) next.delete(bookId);
      else next.add(bookId);
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (selectedBookIds.size === safeBooks.length && safeBooks.length > 0) {
      setSelectedBookIds(new Set());
    } else {
      setSelectedBookIds(new Set(safeBooks.map((b: any) => b.platform_book_id || '')));
    }
  };

  const handleBatchDeconstruction = async () => {
    message.info('全文拆解入口已下线，请使用拆书功能重新发起');
  };

  const [batchRatings, setBatchRatings] = useState<Array<{ author: string; tier: string }>>([]);
  const handleBatchProfile = async () => {
    const selectedBooks = safeBooks.filter((b: any) => selectedBookIds.has(b.platform_book_id || ''));
    if (selectedBooks.length === 0) return;
    const uniqueAuthors = Array.from(new Set(selectedBooks.map((b: any) => b.author).filter(Boolean)));
    setBatchLoading(true);
    // 批1B：原实现 fetch 错端点（/api/ranking/search）、不查状态码、结果丢弃，
    // 只要没抛异常就计数报成功。现在真调作者评级端点，只认返回的段位。
    const rated: Array<{ author: string; tier: string }> = [];
    const failed: string[] = [];
    for (const author of uniqueAuthors) {
      try {
        const res: any = await clientV1.get('/ranking/search-author', {
          params: { author, platform: activePlatform },
        });
        const tier = res?.author_info?.tier;
        if (tier) {
          rated.push({ author, tier });
        } else {
          failed.push(author);
        }
      } catch (err) {
        console.warn('Batch author rating query failed for', author, err);
        failed.push(author);
      }
    }
    setBatchRatings(rated);
    setBatchLoading(false);
    if (rated.length) {
      message.success(`批量评级完成 ${rated.length}/${uniqueAuthors.length} 位：${rated.map((r) => `${r.author} ${r.tier}`).join('；')}`);
    }
    if (failed.length) {
      message.warning(`以下作者评级失败（未查到段位）：${failed.join('、')}`);
    }
  };

  const safeBooks = React.useMemo(() => {
    const aList = Array.isArray(authorSearchResults) ? authorSearchResults : [];
    const bList = Array.isArray(searchResults) ? searchResults : [];
    if (bList.length === 0) return aList;
    const seen = new Set<string>();
    const merged: any[] = [];
    for (const item of [...aList, ...bList]) {
      const k = String(item?.platform_book_id || item?.book_id || item?.id || item?.title || item?.name || '');
      if (!k || seen.has(k)) continue;
      seen.add(k);
      merged.push({
        ...item,
        platform_book_id: item?.platform_book_id || item?.book_id || item?.id || '',
        title: item?.title || item?.name || '未命名',
      });
    }
    return merged;
  }, [authorSearchResults, searchResults]);
  const authorInfo = searchedAuthorInfo || null;
  const anyLoading = Boolean(authorSearchLoading || searchLoading);

  return (
    <>
      {/* 统一搜索栏（扫榜页内工具栏，2026-12-19 自顶栏移回；顶栏只留全局命令搜索） */}
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginRight: 8 }}>
        <Popover
          trigger="focus"
          placement="bottomRight"
          open={searchHistory.length > 0 ? undefined : false}
          content={
            <div style={{ width: 240 }} onMouseDown={(e) => e.preventDefault()}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>搜索记录</Text>
                <Button
                  type="link"
                  size="small"
                  icon={<DeleteOutlined />}
                  onClick={() => setSearchHistory(clearFanqieSearchHistory())}
                  style={{ padding: 0, fontSize: 12 }}
                >
                  清空
                </Button>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {(Array.isArray(searchHistory) ? searchHistory : []).map((item) => (
                  <Tag
                    key={item}
                    closable
                    onClose={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      setSearchHistory(removeFanqieSearchHistory(item));
                    }}
                    onClick={() => {
                      setQuery(item);
                      void handleSearch(item);
                    }}
                    style={{ cursor: 'pointer', margin: 0 }}
                  >
                    {item}
                  </Tag>
                ))}
              </div>
            </div>
          }
        >
          <Search
            placeholder="搜榜单作品或作者..."
            enterButton={<SearchOutlined />}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onSearch={(v) => void handleSearch(v)}
            loading={anyLoading}
            size="small"
            allowClear
            style={{ width: 220 }}
          />
        </Popover>
      </div>

      {/* 作品与作者检索结果弹窗 */}
      <Modal
        title={<span style={{ fontWeight: 600 }}>作品与作者检索</span>}
        open={drawerOpen}
        onCancel={() => { setDrawerOpen(false); clearAuthorSearch(); }}
        footer={null}
        centered
        width={panelWidth(640)}
        styles={{ body: { background: styles.drawerBg, padding: 0, maxHeight: '74vh', overflowY: 'auto' } }}
      >
        {/* 顶部重新搜索栏 + 搜索记录 */}
        <div style={{
          padding: '12px 20px',
          background: styles.cardBg,
          borderBottom: `1px solid ${styles.cardBorder}`,
        }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <Search
              placeholder="重新搜榜单作品或作者..."
              enterButton={<SearchOutlined />}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onSearch={(v) => void handleSearch(v)}
              loading={anyLoading}
              size="small"
              allowClear
              style={{ flex: 1 }}
            />
          </div>
          {searchHistory.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>最近搜索：</Text>
              {(Array.isArray(searchHistory) ? searchHistory : []).slice(0, 8).map((item) => (
                <Tag
                  key={item}
                  closable
                  onClose={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setSearchHistory(removeFanqieSearchHistory(item));
                  }}
                  onClick={() => void handleSearch(item)}
                  style={{ cursor: 'pointer', margin: 0, fontSize: 12 }}
                >
                  {item}
                </Tag>
              ))}
              <Button
                type="link"
                size="small"
                onClick={() => setSearchHistory(clearFanqieSearchHistory())}
                style={{ padding: '0 4px', fontSize: 12, height: 20 }}
              >
                清空
              </Button>
            </div>
          )}
        </div>
        <Spin
          spinning={anyLoading}
          tip="正在检索本地数据库与源站..."
          style={{ minHeight: 360 }}
        >
          {safeBooks.length === 0 && !anyLoading ? (
            <div style={{ padding: '16px 20px' }}>
              <Empty
                description={<span style={{ color: styles.textSecondary }}>未找到该作者的作品<br />请检查作者名或稍后重试</span>}
              />
            </div>
          ) : (
            <div style={{ padding: '16px 20px', overflowY: 'auto' }}>
              {/* 作者信息卡片 */}
              {authorInfo && (
                <Card
                  size="small"
                  style={{
                    marginBottom: 16,
                    borderRadius: 12,
                    background: isDark ? 'linear-gradient(135deg, var(--ds-surface-elevated) 0%, var(--ds-surface) 100%)' : 'var(--ds-surface)',
                    border: `1px solid ${styles.cardBorder}`,
                  }}
                  styles={{ body: { padding: 16 } }}
                >
                  <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
                    {/* 作者头像 */}
                    <Avatar
                      size={64}
                      src={proxyCoverUrl(authorInfo.avatar_url) || undefined}
                      style={{
                        borderRadius: 12,
                        background: authorInfo.avatar_url
                          ? undefined
                          : getCoverGradient((authorInfo.name || '').charCodeAt(0) || 0, isDark),
                        flexShrink: 0,
                        boxShadow: 'var(--ds-shadow-md)',
                      }}
                    >
                      {!authorInfo.avatar_url && (authorInfo.name?.[0] || <UserOutlined />)}
                    </Avatar>
                    {/* 作者信息 */}
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                        <Text strong style={{ fontSize: 18, color: styles.textPrimary }}>
                          {authorInfo.name || '未知作者'}
                        </Text>
                        <Tag color="blue" style={{ borderRadius: 10, fontSize: 11 }}>
                          {authorInfo.platform === 'fanqie' ? '番茄小说' : authorInfo.platform}
                        </Tag>
                        {authorInfo.tier && (
                          <Tooltip title="作者实力评级：综合字数、产出、上榜、人气多维评分得出的段位">
                            <Tag color="purple" style={{ borderRadius: 10, fontSize: 11 }}>
                              <FireOutlined style={{ marginRight: 2 }} />{authorInfo.tier}
                            </Tag>
                          </Tooltip>
                        )}
                      </div>
                      <div style={{ display: 'flex', gap: 20, flexWrap: 'wrap', marginBottom: 4 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                          <BookOutlined style={{ fontSize: 12, color: styles.textSecondary }} />
                          <Text style={{ fontSize: 13, color: styles.textSecondary }}>作品</Text>
                          <Text strong style={{ fontSize: 14, color: styles.textPrimary }}>
                            {authorInfo.works_count || 0}
                          </Text>
                          <Text style={{ fontSize: 12, color: styles.textSecondary }}>本</Text>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                          <ReadOutlined style={{ fontSize: 12, color: styles.textSecondary }} />
                          <Text style={{ fontSize: 13, color: styles.textSecondary }}>总字数</Text>
                          <Text strong style={{ fontSize: 14, color: styles.textPrimary }}>
                            {formatNumber(authorInfo.total_words || 0)}
                          </Text>
                        </div>
                        {authorInfo.fans_count > 0 && (
                          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                            <TeamOutlined style={{ fontSize: 12, color: 'var(--ds-error)' }} />
                            <Text style={{ fontSize: 13, color: styles.textSecondary }}>粉丝</Text>
                            <Text strong style={{ fontSize: 14, color: 'var(--ds-error)' }}>
                              {formatNumber(authorInfo.fans_count)}
                            </Text>
                          </div>
                        )}
                        {authorInfo.creation_days > 0 && (
                          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                            <CalendarOutlined style={{ fontSize: 12, color: styles.textSecondary }} />
                            <Text style={{ fontSize: 13, color: styles.textSecondary }}>创作</Text>
                            <Text strong style={{ fontSize: 14, color: styles.textPrimary }}>
                              {authorInfo.creation_days}
                            </Text>
                            <Text style={{ fontSize: 12, color: styles.textSecondary }}>天</Text>
                          </div>
                        )}
                        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                          <Tag color="green" style={{ fontSize: 11, margin: 0, padding: '0 6px', lineHeight: '18px' }}>
                            已完结 {authorInfo.completed_count || 0} 本
                          </Tag>
                        </div>
                      </div>
                      {/* 作者简介 */}
                      {authorInfo.introduction && (
                        <div style={{
                          marginTop: 8,
                          padding: '8px 12px',
                          borderRadius: 8,
                          background: 'var(--ds-bg-subtle)',
                        }}>
                          <Paragraph
                            ellipsis={{ rows: 2 }}
                            style={{
                              fontSize: 12,
                              color: styles.textSecondary,
                              marginBottom: 0,
                              lineHeight: 1.5,
                            }}
                          >
                            {authorInfo.introduction}
                          </Paragraph>
                        </div>
                      )}
                    </div>
                  </div>
                </Card>
              )}

              {batchRatings.length > 0 && (
                <div style={{ marginBottom: 8, display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>批量评级结果：</Text>
                  {batchRatings.map((r) => (
                    <Tag key={r.author} color="purple" style={{ margin: 0, fontSize: 11 }}>
                      {r.author} · {r.tier}
                    </Tag>
                  ))}
                </div>
              )}
              {/* 作品列表标题 + 批量操作 */}
              <div style={{ marginBottom: 8, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
                <Text strong style={{ fontSize: 14, color: styles.textPrimary }}>
                  全部作品（{safeBooks.length}）
                  {selectedBookIds.size > 0 && (
                    <Tag color="purple" style={{ marginLeft: 8, fontSize: 11 }}>
                      已选 {selectedBookIds.size} 本
                    </Tag>
                  )}
                </Text>
                <Space size={4}>
                  <Tooltip title="全文拆解入口已下线">
                  <Button
                    size="small"
                    type="primary"
                    ghost
                    icon={<ThunderboltOutlined />}
                    disabled
                    onClick={handleBatchDeconstruction}
                    style={{ fontSize: 12, borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)' }}
                  >
                    批量拆解
                  </Button>
                  </Tooltip>
                  <Tooltip title="批量评级：对选中作品的作者做实力评级（多维评分给出段位）">
                  <Button
                    size="small"
                    type="primary"
                    ghost
                    icon={<ProfileOutlined />}
                    disabled={selectedBookIds.size === 0 || batchLoading}
                    loading={batchLoading}
                    onClick={handleBatchProfile}
                    style={{ fontSize: 12, borderColor: 'var(--ds-success)', color: 'var(--ds-success)' }}
                  >
                    批量评级
                  </Button>
                  </Tooltip>
                  <Button
                    size="small"
                    type="text"
                    disabled={safeBooks.length === 0 || batchLoading}
                    onClick={toggleSelectAll}
                    style={{ fontSize: 12 }}
                  >
                    {selectedBookIds.size === safeBooks.length && safeBooks.length > 0 ? '取消全选' : '全选'}
                  </Button>
                </Space>
              </div>

              {/* 作品列表 */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                {safeBooks.map((book: any, idx: number) => {
                  const coverSeed = (book.title || '').charCodeAt(0) || idx;
                  const heat = book.heat || book.weekly_clicks || 0;
                  const isCompleted = (book.status || '').includes('完');
                  const bookId = book.platform_book_id || '';
                  const isSelected = selectedBookIds.has(bookId);
                  return (
                    <Card
                      key={bookId || idx}
                      size="small"
                      hoverable
                      onClick={() => handleBookClick(book)}
                      style={{
                        borderRadius: 10,
                        background: isSelected
                          ? 'var(--ds-accent-bg)'
                          : styles.cardBg,
                        border: isSelected
                          ? '2px solid var(--ds-accent)'
                          : `1px solid ${styles.cardBorder}`,
                        cursor: 'pointer',
                        transition: 'all 0.2s',
                        position: 'relative',
                      }}
                      styles={{ body: { padding: 12 } }}
                    >
                      {/* 多选复选框 */}
                      <div
                        style={{ position: 'absolute', top: 8, right: 8, zIndex: DS_Z.control }}
                        onClick={(e) => e.stopPropagation()}
                      >
                        <Checkbox
                          checked={isSelected}
                          onChange={() => toggleBookSelection(bookId)}
                          style={{ transform: 'scale(1.1)' }}
                        />
                      </div>
                      <div style={{ display: 'flex', gap: 12 }}>
                        {/* 封面 */}
                        <div
                          style={{
                            width: 64,
                            height: 88,
                            borderRadius: 6,
                            overflow: 'hidden',
                            flexShrink: 0,
                            background: book.cover_url ? undefined : getCoverGradient(coverSeed, isDark),
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            boxShadow: 'var(--ds-shadow-sm)',
                          }}
                        >
                          {book.cover_url ? (
                            <img
                              src={proxyCoverUrl(book.cover_url)}
                              alt={book.title}
                              style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                              onError={(e) => {
                                (e.target as HTMLImageElement).style.display = 'none';
                                const parent = (e.target as HTMLImageElement).parentElement;
                                if (parent) parent.style.background = getCoverGradient(coverSeed, isDark);
                              }}
                            />
                          ) : (
                            <BookOutlined style={{ color: 'var(--ds-text-inverse)', fontSize: 24 }} />
                          )}
                        </div>

                        {/* 信息 */}
                        <div style={{ flex: 1, minWidth: 0 }}>
                          {/* 标题行 */}
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                            <Text
                              strong
                              ellipsis
                              style={{ fontSize: 14, color: styles.textPrimary, maxWidth: 300 }}
                            >
                              {book.title || '未知'}
                            </Text>
                            <Tag
                              color={isCompleted ? 'success' : 'processing'}
                              style={{ fontSize: 10, lineHeight: '16px', padding: '0 4px', margin: 0, borderRadius: 4 }}
                            >
                              {book.status || '连载中'}
                            </Tag>
                          </div>

                          {/* 分类行 */}
                          <div style={{ marginBottom: 6 }}>
                            <Tag style={{ fontSize: 10, lineHeight: '16px', padding: '0 4px', margin: 0, borderRadius: 4 }}>
                              {book.category || '未知'}
                            </Tag>
                            {book.current_rank > 0 && (
                              <Badge
                                count={`#${book.current_rank}`}
                                style={{
                                  backgroundColor: 'var(--ds-warning)',
                                  marginLeft: 4,
                                  fontSize: 10,
                                  lineHeight: '16px',
                                  height: 16,
                                  minWidth: 24,
                                }}
                              />
                            )}
                          </div>

                          {/* 数据指标行 */}
                          <div style={{ display: 'flex', gap: 14, marginBottom: 4, flexWrap: 'wrap' }}>
                            <Text style={{ fontSize: 11, color: styles.textSecondary }}>
                              <ReadOutlined style={{ marginRight: 3 }} />
                              {formatNumber(book.word_count || 0)}字
                            </Text>
                            <Text style={{ fontSize: 11, color: styles.textSecondary }}>
                              <FireOutlined style={{ marginRight: 3 }} />
                              {formatNumber(heat)}在读
                            </Text>
                            {book.collection_count > 0 && (
                              <Text style={{ fontSize: 11, color: styles.textSecondary }}>
                                <EyeOutlined style={{ marginRight: 3 }} />
                                {formatNumber(book.collection_count)}收藏
                              </Text>
                            )}
                            {book.updated_at && (
                              <Text style={{ fontSize: 11, color: styles.textSecondary }}>
                                <ClockCircleOutlined style={{ marginRight: 3 }} />
                                {formatTime(book.updated_at)}
                              </Text>
                            )}
                          </div>

                          {/* 最近更新章节 */}
                          {book.last_chapter_title && (
                            <div style={{ marginBottom: 6 }}>
                              <Text style={{ fontSize: 11, color: styles.textSecondary }}>
                                <FileTextOutlined style={{ marginRight: 3 }} />
                                最新：{book.last_chapter_title}
                              </Text>
                            </div>
                          )}

                          {/* 简介 */}
                          <Paragraph
                            ellipsis={{ rows: 2 }}
                            style={{
                              fontSize: 12,
                              color: styles.textSecondary,
                              marginBottom: 0,
                              lineHeight: 1.5,
                            }}
                          >
                            {book.synopsis || '暂无简介'}
                          </Paragraph>
                        </div>
                      </div>
                    </Card>
                  );
                })}
              </div>
            </div>
          )}
        </Spin>
      </Modal>

      {/* 作品详情弹窗（1:1复刻版，含阅读器、EPUB导出与段评） */}
      {selectedBook && (
        <FanqieNovelDetailModal
          open={bookDetailOpen}
          bookId={selectedBook.platform_book_id || selectedBook.book_id || ''}
          initialTitle={selectedBook.title || selectedBook.name || ''}
          initialAuthor={selectedBook.author || ''}
          initialCover={selectedBook.cover_url || ''}
          onClose={() => setBookDetailOpen(false)}
          onStartDeconstruct={() => handleUploadFulltext(selectedBook)}
        />
      )}
    </>
  );
};
