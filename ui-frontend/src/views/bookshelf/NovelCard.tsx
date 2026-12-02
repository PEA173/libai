import { useState, useMemo, memo } from 'react';
import { Col, Card, Dropdown, Typography, Tag } from 'antd';
import {
  MoreOutlined,
  FileTextOutlined,
  BookOutlined,
  ClockCircleOutlined,
} from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  getThemedStyles,
  getNovelCoverGradient,
  STATUS_TAG_CONFIG,
  getNovelChannel,
  getGenreIcon,
  formatWordCount,
  formatCreatedTime,
} from './bookshelfHelpers';

const { Paragraph } = Typography;

export interface NovelCardProps {
  novel: any;
  isDark: boolean;
  onEdit: (id: string) => void;
  onViewNovel: (id: string) => void;
  onDelete: (id: string) => void;
  getMoreMenuItems: (id: string) => any[];
  batchMode?: boolean;
  selected?: boolean;
  onToggleSelect?: (id: string) => void;
}

export const NovelCard = memo(function NovelCard({
  novel,
  isDark,
  onEdit: _onEdit,
  onViewNovel,
  onDelete: _onDelete,
  getMoreMenuItems,
  batchMode,
  selected,
  onToggleSelect,
}: NovelCardProps) {
  const [isHovered, setIsHovered] = useState(false);
  const styles = getThemedStyles(isDark);
  const genre = useMemo(() => {
    if (Array.isArray(novel?.genre) && novel.genre.length > 0 && novel.genre[0]) {
      return String(novel.genre[0]);
    }
    if (typeof novel?.genre === 'string' && novel.genre.trim()) {
      return novel.genre.trim();
    }
    return '男频-传统玄幻';
  }, [novel?.genre]);

  const displayGenre = useMemo(() => {
    return genre.replace(/^(男频|女频|剧本)-/, '') || '作品';
  }, [genre]);

  const coverGradient = useMemo(() => getNovelCoverGradient(novel, isDark), [novel, isDark]);
  const statusConfig = STATUS_TAG_CONFIG[novel?.status] || STATUS_TAG_CONFIG['draft'];
  const channel = getNovelChannel(novel);

  const cleanSynopsis = useMemo(() => {
    let desc = (novel.description || '').trim();
    if (!desc) return '暂无作品设定与简介…';
    if (novel.title && desc.startsWith(`《${novel.title}》`)) {
      desc = desc.slice(novel.title.length + 2).trim();
    }
    desc = desc.replace(/^(?:小说名|作品名|书名)[:：][^\n\r]+\s*/i, '');
    desc = desc.replace(/^(?:作者|著者)[:：][^\n\r]+\s*/i, '');
    desc = desc.replace(/^(?:内容简介|文案|简介)[:：]\s*/i, '');
    return desc.trim() || '暂无作品设定与简介…';
  }, [novel.description, novel.title]);

  return (
    <Col xs={24} sm={12} md={8} lg={6} xl={6} xxl={4} style={{ position: 'relative' }}>
      {/* 批量选择复选框 */}
      {batchMode && (
        <div
          onClick={(e) => { e.stopPropagation(); onToggleSelect?.(novel.id); }}
          style={{
            position: 'absolute', top: 10, left: 10, zIndex: DS_Z.fab,
            width: 22, height: 22, borderRadius: 6,
            border: selected ? '2px solid var(--ds-accent)' : '2px solid var(--ds-border-hover)',
            background: selected ? 'var(--ds-accent)' : 'var(--ds-surface)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            cursor: 'pointer', transition: 'all 0.2s',
          }}
        >
          {selected && <span style={{ color: 'var(--ds-text-inverse)', fontSize: 13, fontWeight: 700 }}>✓</span>}
        </div>
      )}
      <Card
        data-novel-id={String(novel.id)}
        style={{
          ...styles.novelCard,
          ...(isHovered ? styles.novelCardHover : {}),
          ...(selected ? { outline: '2px solid var(--ds-accent)', outlineOffset: -2 } : {}),
        }}
        styles={{ body: { padding: 0, flex: 1, display: 'flex', flexDirection: 'column' } }}
        onMouseEnter={() => setIsHovered(true)}
        onMouseLeave={() => setIsHovered(false)}
        onClick={batchMode ? () => onToggleSelect?.(novel.id) : () => onViewNovel(novel.id)}
      >
        {/* VVD 沉浸式实体精装书封区域（智能优先渲染自定义封面图，缺省回退质感渐变） */}
        <div
          style={{
            ...styles.coverArea,
            background: (novel.coverUrl || novel.cover_url)
              ? `url(${novel.coverUrl || novel.cover_url}) center/cover no-repeat`
              : coverGradient,
          }}
        >
          {/* 左侧书脊立体折痕光影 (Book Spine 3D Crease) */}
          <div
            style={{
              position: 'absolute',
              left: 0,
              top: 0,
              bottom: 0,
              width: 14,
              background: 'linear-gradient(90deg, var(--ds-alpha-black-40) 0%, var(--ds-alpha-white-6) 40%, var(--ds-alpha-black-12) 100%)',
              pointerEvents: 'none',
            }}
          />

          {/* 细腻微磨砂噪点薄膜 */}
          <div
            style={{
              position: 'absolute',
              inset: 0,
              backgroundImage: 'url(/textures/noise.svg)',
              backgroundSize: '160px 160px',
              opacity: isDark ? 0.22 : 0.12,
              mixBlendMode: 'overlay',
              pointerEvents: 'none',
            }}
          />

          {/* 顶部标签行：分类晶莹玻璃胶囊与快捷更多菜单 */}
          <div style={{ position: 'relative', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span
              style={{
                fontSize: 10,
                fontWeight: 600,
                padding: '2px 8px',
                borderRadius: 9999,
                background: 'var(--ds-surface-secondary)',
                color: isDark ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
                border: '1px solid var(--ds-border)',
                backdropFilter: 'blur(8px)',
                letterSpacing: '0.04em',
              }}
            >
              {displayGenre}
            </span>
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>{getGenreIcon(genre)}</span>
            <div
              onClick={(e) => e.stopPropagation()}
              style={{ display: 'inline-flex', alignItems: 'center' }}
            >
              <Dropdown menu={{ items: getMoreMenuItems(novel.id) }} trigger={['click']}>
                <button
                  type="button"
                  style={{
                    width: 26,
                    height: 26,
                    borderRadius: 6,
                    border: 'none',
                    background: 'var(--ds-surface-secondary)',
                    color: 'var(--ds-text-secondary)',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    fontSize: 13,
                    transition: 'all 0.18s ease',
                  }}
                  title="更多操作"
                >
                  <MoreOutlined />
                </button>
              </Dropdown>
            </div>
          </div>

          {/* 封面上典雅书名排版 */}
          <div style={{ position: 'relative', paddingLeft: 4 }}>
            <div
              style={{
                fontSize: 14.5,
                fontWeight: 700,
                color: 'var(--ds-text-primary)',
                fontFamily: '"Noto Serif SC", "Songti SC", "SimSun", serif, system-ui',
                lineHeight: 1.35,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                display: '-webkit-box',
                WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical',
                letterSpacing: '0.02em',
              }}
            >
              {novel.title}
            </div>
            {novel.author ? (
              <div
                style={{
                  fontSize: 11,
                  color: 'var(--ds-text-secondary)',
                  marginTop: 4,
                  fontWeight: 500,
                }}
              >
                著 · {novel.author}
              </div>
            ) : null}
          </div>
        </div>

        {/* 卡片下半部：简介与元数据信息（不再重复展示书名标题） */}
        <section style={styles.cardBody}>
          <Paragraph
            style={{
              ...styles.cardDescription,
              margin: 0,
              minHeight: 34,
              fontSize: 12,
              lineHeight: 1.45,
            }}
            ellipsis={{ rows: 2 }}
          >
            {cleanSynopsis}
          </Paragraph>
          <footer style={styles.cardFooter}>
            <span style={styles.cardFooterInfo}>
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 600,
                  padding: '1px 6px',
                  borderRadius: 4,
                  background: 'var(--ds-field-bg)',
                  border: '1px solid var(--ds-border)',
                  color: 'var(--ds-text-secondary)',
                }}
              >
                {channel}
              </span>
              <span style={styles.cardFooterInfoItem}>
                <FileTextOutlined />
                {novel.wordCount !== undefined ? formatWordCount(novel.wordCount) : '–'}
              </span>
              <span style={styles.cardFooterInfoItem}>
                <BookOutlined />
                {novel.chapterCount !== undefined ? `${novel.chapterCount}章` : '–'}
              </span>
            </span>
            <Tag color={statusConfig.color} style={{ margin: 0, fontSize: 11, lineHeight: '18px', padding: '0 6px', borderRadius: 4 }}>
              {statusConfig.text}
            </Tag>
          </footer>
          {formatCreatedTime(novel.createdAt) && (
            <div style={{ marginTop: 6, fontSize: 11, color: 'var(--ds-text-tertiary)', display: 'flex', alignItems: 'center', gap: 4 }}>
              <ClockCircleOutlined />
              创建于 {formatCreatedTime(novel.createdAt)}
            </div>
          )}
        </section>
      </Card>
    </Col>
  );
});
