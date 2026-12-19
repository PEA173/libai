/**
 * RankingBookCard - AI 扫榜书籍卡片（可复用）
 *
 * 视觉复刻自 /ranking 页面书籍卡片：大号排名 + 封面图（真实封面/渐变兜底）+
 * 右侧信息（书名/状态/分类/作者/标签/简介/元数据）。
 *
 * 动作区插槽：
 * - 传入 onAddToPool：整排功能按钮折叠为单个「加入孵化卡池」（孵化选书面板用）
 * - 否则渲染 actions 作为动作区（/ranking 列表用，可塞 阅读/拆书/对标/下载 等原按钮）
 */
import { bookCoverSrc } from '../../utils/cover';
import React from 'react';
import { Tag, Typography, Button } from 'antd';
import { DatabaseOutlined, BookOutlined } from '@ant-design/icons';

const { Text } = Typography;

/** T-106：平台没给这个数就显示「平台未提供」，不要把它显示成 0。 */
function unavailableNumber(n?: number): string {
  return n && n > 0 ? n.toLocaleString('zh-CN') : '平台未提供';
}

const BOOK_GRADIENTS = [
  'linear-gradient(135deg, var(--ds-primary) 0%, var(--ds-purple-6, var(--ds-primary)) 100%)',
  'linear-gradient(135deg, var(--ds-magenta-5, var(--ds-primary)) 0%, var(--ds-red-5, var(--ds-error)) 100%)',
  'linear-gradient(135deg, var(--ds-cyan-5, var(--ds-info)) 0%, var(--ds-blue-5, var(--ds-primary)) 100%)',
  'linear-gradient(135deg, var(--ds-green-5, var(--ds-success)) 0%, var(--ds-teal-5, var(--ds-success)) 100%)',
  'linear-gradient(135deg, var(--ds-orange-5, var(--ds-warning)) 0%, var(--ds-gold-5, var(--ds-warning)) 100%)',
  'linear-gradient(135deg, var(--ds-purple-5, var(--ds-primary)) 0%, var(--ds-magenta-4, var(--ds-primary)) 100%)',
  'linear-gradient(135deg, var(--ds-gold-5, var(--ds-warning)) 0%, var(--ds-purple-4, var(--ds-primary)) 100%)',
  'linear-gradient(135deg, var(--ds-purple-4, var(--ds-primary)) 0%, var(--ds-blue-4, var(--ds-primary)) 100%)',
];

const BOOK_GRADIENTS_LIGHT = [
  'linear-gradient(145deg, var(--ds-accent-soft) 0%, var(--ds-canvas-secondary) 100%)',
  'linear-gradient(145deg, var(--ds-warning-soft) 0%, var(--ds-canvas-secondary) 100%)',
  'linear-gradient(145deg, var(--ds-info-soft) 0%, var(--ds-canvas-secondary) 100%)',
  'linear-gradient(145deg, var(--ds-success-soft) 0%, var(--ds-canvas-secondary) 100%)',
  'linear-gradient(145deg, var(--ds-error-soft) 0%, var(--ds-canvas-secondary) 100%)',
  'linear-gradient(145deg, var(--ds-canvas-tertiary) 0%, var(--ds-surface) 100%)',
  'linear-gradient(145deg, var(--ds-brand-pear-soft) 0%, var(--ds-canvas-secondary) 100%)',
  'linear-gradient(145deg, var(--ds-accent-soft) 0%, var(--ds-surface) 100%)',
];
function getCoverGradient(rank: number, isDark: boolean): string {
  const list = isDark ? BOOK_GRADIENTS : BOOK_GRADIENTS_LIGHT;
  return list[(Math.max(1, rank) - 1) % list.length];
}

function formatNumber(n: number): string {
  if (!n) return '0';
  if (n >= 10000) return `${(n / 10000).toFixed(1)}万`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}千`;
  return String(n);
}

export interface RankingBook {
  id: string;
  book_id?: string;
  rank: number;
  name: string;
  author: string;
  category?: string;
  subCategory?: string;
  words?: number;
  status?: string;
  heat?: number;
  heatLabel?: string;
  collectionCount?: number;
  tags?: string[];
  description?: string;
  coverUrl?: string;
}

interface RankingBookCardProps {
  book: RankingBook;
  isDark: boolean;
  /** 操作区插槽：提供则渲染（如 /ranking 的阅读/拆书/对标/下载）；onAddToPool 优先 */
  actions?: React.ReactNode;
  /** 是否已加入卡池（onAddToPool 模式下的按钮禁用态） */
  pooled?: boolean;
  /** 加入孵化卡池：提供则把整排功能按钮替换为单个「加入孵化卡池」 */
  onAddToPool?: (book: RankingBook) => void;
  /** 整卡点击（如 /ranking 触发拆书） */
  onCardClick?: (book: RankingBook) => void;
  showBorder?: boolean;
}

export const RankingBookCard: React.FC<RankingBookCardProps> = ({
  book,
  isDark,
  actions,
  pooled = false,
  onAddToPool,
  onCardClick,
  showBorder = true,
}) => {
  const textSecondary = isDark ? 'var(--ds-alpha-white-15)' : 'var(--ds-alpha-black-12)';

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        padding: '16px 12px',
        gap: 16,
        borderBottom: showBorder ? `1px solid var(--ds-border)` : 'none',
        cursor: onCardClick ? 'pointer' : 'default',
        transition: 'background 0.2s',
        width: '100%',
      }}
      onClick={onCardClick ? () => onCardClick(book) : undefined}
      onMouseEnter={(e) => { if (onCardClick) { (e.currentTarget as HTMLDivElement).style.background = isDark ? 'var(--ds-alpha-white-4)' : 'var(--ds-alpha-black-3)'; } }}
      onMouseLeave={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'transparent'; }}
    >
      {/* 大号排名 */}
      <div style={{
        width: 48,
        textAlign: 'center',
        flexShrink: 0,
        fontSize: book.rank <= 3 ? 28 : 22,
        fontWeight: 800,
        color: book.rank === 1 ? 'var(--ds-red-6, var(--ds-error))' : book.rank === 2 ? 'var(--ds-volcano-6, var(--ds-warning))' : book.rank === 3 ? 'var(--ds-orange-6, var(--ds-warning))' : textSecondary,
        fontFamily: '"DIN Alternate", "Helvetica Neue", sans-serif',
        lineHeight: 1,
        opacity: book.rank <= 3 ? 1 : 0.6,
      }}>
        {String(book.rank).padStart(2, '0')}
      </div>

      {/* 封面 */}
      <div style={{ flexShrink: 0 }}>
        {book.coverUrl ? (
          <img
            src={bookCoverSrc(book.coverUrl)}
            alt={book.name}
            style={{ width: 64, height: 85, objectFit: 'cover', borderRadius: 6, boxShadow: 'var(--ds-shadow-subtle)' }}
            onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
          />
        ) : (
          <div style={{
            width: 64, height: 85, borderRadius: 6,
            background: getCoverGradient(book.rank, isDark),
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            boxShadow: 'var(--ds-shadow-subtle)',
          }}>
            <BookOutlined style={{ color: isDark ? 'var(--ds-alpha-white-78)' : 'var(--ds-text-tertiary)', fontSize: 22 }} />
          </div>
        )}
      </div>

      {/* 右侧信息 */}
      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 4 }}>
        {/* 书名 + 分类 + 状态 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Text strong style={{
            color: 'var(--ds-text-primary)', fontSize: 16,
            lineHeight: '24px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          }}>
            {book.name}
          </Text>
          {book.category && (
            <Tag color="blue" style={{ borderRadius: 10, fontSize: 11, flexShrink: 0 }}>{book.category}</Tag>
          )}
          {book.status && (
            <Tag color={book.status === '连载中' ? 'processing' : book.status === '已完结' ? 'success' : 'default'} style={{ borderRadius: 10, fontSize: 11, flexShrink: 0 }}>
              {book.status}
            </Tag>
          )}
        </div>

        {/* 作者 */}
        <Text type="secondary" style={{ fontSize: 13, lineHeight: '20px' }}>{book.author}</Text>

        {/* 标签 */}
        {book.tags && book.tags.length > 0 && (
          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginBottom: 4 }}>
            {book.tags.slice(0, 3).map((tag, idx) => (
              <Tag key={idx} style={{ fontSize: 11, borderRadius: 4, margin: 0 }}>{tag}</Tag>
            ))}
          </div>
        )}

        {/* 简介（单行截断，不完整显示） */}
        {book.description && (
          <Text type="secondary" style={{
            fontSize: 12, lineHeight: '18px',
            overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          }}>
            {book.description}
          </Text>
        )}

        {/* 元数据 + 动作区 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 2, flexWrap: 'wrap' }}>
          <Text type="secondary" style={{ fontSize: 12 }}>{book.heatLabel || '热度'}: {unavailableNumber(book.heat)}</Text>
          <Text type="secondary" style={{ fontSize: 12, color: textSecondary }}>|</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{formatNumber(book.words || 0)}字</Text>

          <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, flexShrink: 0 }}>
            {onAddToPool ? (
              <Button
                size="small"
                type={pooled ? 'default' : 'primary'}
                icon={<DatabaseOutlined />}
                disabled={pooled}
                onClick={(e) => { e.stopPropagation(); onAddToPool(book); }}
                style={{
                  borderRadius: 6, fontSize: 12, height: 26,
                  background: pooled ? undefined : 'var(--ds-accent)',
                  borderColor: pooled ? undefined : 'var(--ds-accent)',
                  color: pooled ? 'var(--ds-success)' : undefined,
                }}
              >
                {pooled ? '已加入' : '加入孵化卡池'}
              </Button>
            ) : actions}
          </div>
        </div>
      </div>
    </div>
  );
};

export default RankingBookCard;