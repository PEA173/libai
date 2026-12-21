import React from 'react';
import {
  BookOutlined,
  CrownOutlined,
  FireOutlined,
  RocketOutlined,
  VideoCameraOutlined,
  TeamOutlined,
} from '@ant-design/icons';

// ==================== 常量定义 ====================

/** 排序方式选项 */
export const SORT_OPTIONS = [
  { label: '最近修改', value: 'updatedAt' },
  { label: '创建时间', value: 'createdAt' },
  { label: '字数最多', value: 'wordCount' },
  { label: '书名', value: 'title' },
];

/** VVD 风格高级精装书封基底（黑曜石暗色 / 白瓷温润亮色） */
export const VVD_COVERS_DARK = [
  'linear-gradient(145deg, var(--ds-canvas) 0%, var(--ds-surface) 100%)',
  'linear-gradient(145deg, var(--ds-surface) 0%, var(--ds-canvas) 100%)',
  'linear-gradient(145deg, var(--ds-canvas-secondary, var(--ds-canvas)) 0%, var(--ds-surface) 100%)',
  'linear-gradient(145deg, var(--ds-surface) 0%, var(--ds-card-bg, var(--ds-surface)) 100%)',
  'linear-gradient(145deg, var(--ds-card-bg, var(--ds-surface)) 0%, var(--ds-canvas) 100%)',
];

export const VVD_COVERS_LIGHT = [
  'linear-gradient(145deg, var(--ds-canvas) 0%, var(--ds-surface) 100%)',
  'linear-gradient(145deg, var(--ds-surface) 0%, var(--ds-canvas) 100%)',
  'linear-gradient(145deg, var(--ds-canvas-secondary, var(--ds-canvas)) 0%, var(--ds-surface) 100%)',
  'linear-gradient(145deg, var(--ds-surface) 0%, var(--ds-card-bg, var(--ds-surface)) 100%)',
  'linear-gradient(145deg, var(--ds-card-bg, var(--ds-surface)) 0%, var(--ds-canvas) 100%)',
];

export function getNovelCoverGradient(novel: any, isDark: boolean): string {
  const key = String(novel?.title || novel?.id || 'book');
  let hash = 0;
  for (let i = 0; i < key.length; i++) hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  if (isDark) {
    return VVD_COVERS_DARK[hash % VVD_COVERS_DARK.length];
  }
  return VVD_COVERS_LIGHT[hash % VVD_COVERS_LIGHT.length];
}

export const GENRE_ICONS: Record<string, React.ReactNode> = {
  '男频-西方奇幻': <CrownOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-东方仙侠': <FireOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-科幻末世': <RocketOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-都市日常': <RocketOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-都市修真': <FireOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-都市高武': <CrownOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-历史古代': <BookOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-战神赘婿': <CrownOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-都市种田': <FireOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-传统玄幻': <CrownOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '男频-悬疑灵异': <BookOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '女频-古风世情': <BookOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '女频-玄幻言情': <FireOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '女频-豪门总裁': <CrownOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '女频-青春甜宠': <FireOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '剧本-电影剧本': <VideoCameraOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '剧本-电视剧本': <VideoCameraOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '剧本-短剧剧本': <VideoCameraOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '剧本-话剧剧本': <TeamOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
  '剧本-微电影': <VideoCameraOutlined style={{ fontSize: 48, color: 'var(--ds-alpha-white-78)' }} />,
};

/** 作品类型对应的图标 */
export function getGenreIcon(genre: string) {
  const icon = GENRE_ICONS[genre];
  if (React.isValidElement(icon)) {
    return React.cloneElement(icon as React.ReactElement<any>, {
      style: { fontSize: 16, color: 'var(--ds-text-inverse)' },
    });
  }
  return <BookOutlined style={{ fontSize: 16, color: 'var(--ds-text-inverse)' }} />;
}

/** 状态标签颜色映射 */
export const STATUS_TAG_CONFIG: Record<string, { color: string; text: string }> = {
  draft: { color: 'default', text: '草稿' },
  writing: { color: 'processing', text: '连载中' },
  // 历史导入接口写过 ongoing，未登记时卡片误显「草稿」
  ongoing: { color: 'processing', text: '连载中' },
  completed: { color: 'success', text: '已完结' },
  published: { color: 'purple', text: '已发布' },
};

/** 格式化字数显示：精确到个位，不用万字约数（用户 2026-12-21 要求） */
export function formatWordCount(count: number): string {
  return `${count.toLocaleString()}字`;
}

/** 作品频道类型（未分类：题材/标签都没写明频道，不编造归入男频） */
export type NovelChannel = '男频' | '女频' | '短篇' | '剧本' | '未分类';

/**
 * 推导作品所属频道（卡片标签展示与频道筛选共用，保证两者一致）。
 */
export function getNovelChannel(novel: { genre?: unknown; tags?: unknown }): NovelChannel {
  const rawGenres = Array.isArray(novel.genre) ? novel.genre : novel.genre ? [novel.genre] : [];
  for (const g of rawGenres) {
    if (typeof g !== 'string' || !g) continue;
    if (g.startsWith('短篇-') || g === '短篇') return '短篇';
    if (g.startsWith('剧本-') || g === '剧本') return '剧本';
    if (g.startsWith('男频-') || g === '男频') return '男频';
    if (g.startsWith('女频-') || g === '女频') return '女频';
  }
  const tags = Array.isArray(novel.tags) ? novel.tags : [];
  for (const t of tags) {
    if (t === '短篇' || t === '男频' || t === '女频' || t === '剧本') return t;
  }
  // 书架严查1：原默认全算男频，没分类的书把男频计数撑虚高、点男频筛选又混进来
  return '未分类';
}

/** 格式化创建时间（年月日时分） */
export function formatCreatedTime(value?: string): string {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 获取今天的日期字符串 YYYY-MM-DD */
export function getTodayStr(): string {
  return new Date().toISOString().split('T')[0];
}

// ==================== 样式定义 ====================

/** 获取主题感知的样式 */
export function getThemedStyles(isDark: boolean) {
  return {
    container: {
      display: 'flex',
      flexDirection: 'column' as const,
      gap: 10,
      // 全宽（2026-12-19）：书架铺满可用宽，左右只留 padding
      padding: '4px 24px 32px',
      width: '100%',
      boxSizing: 'border-box' as const,
      minHeight: '100%',
    },
    headerCard: {
      borderRadius: 12,
      background: 'var(--ds-surface)',
      border: '1px solid var(--ds-border)',
      boxShadow: isDark ? 'var(--ds-edge-highlight), var(--ds-shadow-card)' : 'var(--ds-shadow-card)',
      transition: 'all 0.24s cubic-bezier(0.22, 1, 0.36, 1)',
    },
    headerLeft: {
      display: 'flex',
      alignItems: 'center',
      gap: 12,
      flexShrink: 0,
      whiteSpace: 'nowrap' as const,
      minWidth: 'fit-content' as const,
    },
    headerTitle: {
      margin: 0,
      color: 'var(--ds-text-primary)',
      fontSize: 22,
      fontWeight: 600,
    },
    headerSubtitle: {
      color: 'var(--ds-text-secondary)',
      fontSize: 14,
    },
    primaryBtn: {
      background: 'var(--ds-accent)',
      borderColor: 'var(--ds-accent)',
      fontWeight: 500,
      boxShadow: 'var(--ds-shadow-xs)',
    },
    filterBar: {
      display: 'flex',
      alignItems: 'center',
      gap: 16,
      flexWrap: 'wrap' as const,
      minHeight: 48,
    },
    searchInput: {
      width: 280,
    },
    sortSelect: {
      width: 140,
    },
    novelCard: {
      borderRadius: 12,
      overflow: 'hidden' as const,
      background: 'var(--ds-surface)',
      border: '1px solid var(--ds-border)',
      cursor: 'pointer',
      transition: 'all 0.22s cubic-bezier(0.16, 1, 0.3, 1)',
      height: '100%',
      display: 'flex',
      flexDirection: 'column' as const,
      boxShadow: isDark ? 'var(--ds-edge-highlight), var(--ds-shadow-card)' : 'var(--ds-shadow-card)',
    },
    novelCardHover: {
      transform: 'translateY(-5px)',
      boxShadow: isDark ? 'var(--ds-edge-highlight-hover), var(--ds-shadow-floating)' : 'var(--ds-shadow-floating)',
      borderColor: 'var(--ds-border-hover)',
    },
    coverArea: {
      height: 104,
      display: 'flex',
      flexDirection: 'column' as const,
      justifyContent: 'space-between',
      padding: '10px 12px',
      position: 'relative' as const,
      overflow: 'hidden' as const,
    },
    coverOverlay: {
      position: 'absolute' as const,
      top: 0,
      left: 0,
      right: 0,
      bottom: 0,
      background: 'linear-gradient(180deg, transparent 40%, var(--ds-bg-scrim) 100%)',
    },
    cardBody: {
      padding: '10px 12px',
      flex: 1,
      display: 'flex',
      flexDirection: 'column' as const,
      gap: 6,
      background: 'var(--ds-surface)',
    },
    cardTitle: {
      fontSize: 16,
      fontWeight: 600,
      color: 'var(--ds-text-primary)',
      margin: 0,
      overflow: 'hidden' as const,
      textOverflow: 'ellipsis' as const,
      whiteSpace: 'nowrap' as const,
    },
    cardDescription: {
      color: 'var(--ds-text-secondary)',
      fontSize: 13,
      lineHeight: '20px',
      display: '-webkit-box',
      WebkitLineClamp: 2,
      WebkitBoxOrient: 'vertical' as const,
      overflow: 'hidden' as const,
      textOverflow: 'ellipsis' as const,
      margin: 0,
      flex: 1,
    },
    cardFooter: {
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'space-between',
      paddingTop: 8,
      borderTop: '1px solid var(--ds-separator)',
    },
    cardFooterInfo: {
      display: 'flex',
      alignItems: 'center',
      gap: 12,
    },
    cardFooterInfoItem: {
      color: 'var(--ds-text-tertiary)',
      fontSize: 12,
      display: 'flex',
      alignItems: 'center',
      gap: 4,
    },
    cardActions: {
      display: 'flex',
      alignItems: 'center',
      gap: 4,
    },
    actionBtn: {
      width: 32,
      height: 32,
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      borderRadius: 8,
      border: 'none',
      background: isDark ? 'var(--ds-alpha-white-6)' : 'var(--ds-alpha-black-4)',
      color: isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
      cursor: 'pointer',
      transition: 'all 0.2s',
      fontSize: 14,
    },
    editBtn: {
      background: 'var(--ds-interactive-bg-soft)',
      color: 'var(--ds-interactive-text)',
    },
    moreBtn: {
      background: isDark ? 'var(--ds-alpha-white-6)' : 'var(--ds-alpha-black-4)',
      color: isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
    },
    emptyContainer: {
      padding: '80px 0',
      borderRadius: 12,
      background: isDark ? 'var(--ds-alpha-white-6)' : 'var(--ds-alpha-white-50)',
      border: isDark ? '1px solid var(--ds-border-inverse)' : '1px solid var(--ds-border-default)',
    },
    emptyDescription: {
      color: isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
      fontSize: 14,
    },
    statsBar: {
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      gap: 48,
      padding: '16px 24px',
      borderRadius: 12,
      background: isDark ? 'var(--ds-alpha-white-6)' : 'var(--ds-bg-surface-elevated)',
      border: isDark ? '1px solid var(--ds-border-inverse)' : '1px solid var(--ds-border-default)',
    },
    statsItem: {
      display: 'flex',
      flexDirection: 'column' as const,
      alignItems: 'center',
      gap: 4,
    },
    statsValue: {
      fontSize: 24,
      fontWeight: 700,
      color: isDark ? 'var(--ds-text-primary)' : 'var(--ds-text-primary)',
    },
    statsLabel: {
      fontSize: 13,
      color: isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
    },
    statsDivider: {
      width: 1,
      height: 36,
      background: isDark ? 'var(--ds-alpha-white-8)' : 'var(--ds-border-default)',
    },
    formItemLabel: {
      color: isDark ? 'var(--ds-text-primary)' : 'var(--ds-text-primary)',
    },
    inputStyle: {
      background: isDark ? 'var(--ds-alpha-white-6)' : 'var(--ds-bg-surface)',
      borderColor: isDark ? 'var(--ds-alpha-white-10)' : 'var(--ds-border-default)',
      color: isDark ? 'var(--ds-text-primary)' : 'var(--ds-text-primary)',
    },
    tabBarStyle: {
      borderBottom: isDark ? '1px solid var(--ds-alpha-white-6)' : '1px solid var(--ds-border-default)',
    },
    importArea: {
      background: isDark ? 'var(--ds-alpha-white-6)' : 'var(--ds-bg-canvas)',
      border: isDark ? '1px dashed var(--ds-alpha-white-10)' : '1px dashed var(--ds-border-default)',
    },
    importOptions: {
      background: 'var(--ds-surface)',
      border: '1px solid var(--ds-border-light)',
    },
  };
}
