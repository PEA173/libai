import { useState, useMemo, memo } from 'react';
import { Dropdown, Tag } from 'antd';
import { MoreOutlined } from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  STATUS_TAG_CONFIG,
  formatWordCount,
} from './bookshelfHelpers';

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

/** 相对更新时间：「刚刚」/「3 小时前」/「昨天」/「3 天前」/「2 个月前」/「2026-01-02」 */
export function formatRelativeUpdate(value?: string): string {
  if (!value) return '';
  const t = new Date(value).getTime();
  if (Number.isNaN(t)) return '';
  const diff = Date.now() - t;
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;
  if (diff < minute) return '刚刚';
  if (diff < hour) return `${Math.floor(diff / minute)} 分钟前`;
  if (diff < day) return `${Math.floor(diff / hour)} 小时前`;
  if (diff < 2 * day) return '昨天';
  if (diff < 30 * day) return `${Math.floor(diff / day)} 天前`;
  if (diff < 365 * day) return `${Math.floor(diff / (30 * day))} 个月前`;
  const d = new Date(t);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

const SERIF = '"Noto Serif SC", "Songti SC", "SimSun", serif, system-ui';

/** 无封面默认封面：题材定色系（colors.css --ds-cover-N-* 共 12 套），书名哈希定款。
 *  同书恒定、多书分散，不再整排纯黑。 */
const GENRE_COVER_SETS: Array<{ keywords: string[]; covers: number[] }> = [
  { keywords: ['仙侠', '玄幻', '修真', '修仙', '武侠', '洪荒'], covers: [2, 1, 7, 6] },
  { keywords: ['科幻', '末世', '星际', '机甲', '赛博'], covers: [9, 11, 1, 6] },
  { keywords: ['都市', '现实', '职场', '商战', '重生'], covers: [6, 1, 3, 11] },
  { keywords: ['历史', '军事', '古代', '朝堂', '三国'], covers: [4, 3, 12, 8] },
  { keywords: ['言情', '甜宠', '豪门', '婚恋', '女频', '宫斗', '宅斗'], covers: [10, 5, 3, 8] },
  { keywords: ['悬疑', '恐怖', '灵异', '推理', '惊悚', '怪谈'], covers: [11, 5, 3, 1] },
  { keywords: ['游戏', '竞技', '电竞', '体育'], covers: [9, 2, 6, 1] },
  { keywords: ['奇幻', '西方', '魔法', '异界'], covers: [7, 5, 2, 9] },
];

export function pickCoverPalette(title: string, genre: string): number {
  let hash = 0;
  const seed = `${title || ''}|${genre || ''}`;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  const set = GENRE_COVER_SETS.find((s) => s.keywords.some((k) => (genre || '').includes(k)));
  if (set) return set.covers[hash % set.covers.length];
  return (hash % 12) + 1;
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
  void isDark; // 封面占位走令牌随主题，isDark 保留在 props 兼容调用方
  const genre = useMemo(() => {
    if (Array.isArray(novel?.genre) && novel.genre.length > 0 && novel.genre[0]) {
      return String(novel.genre[0]);
    }
    if (typeof novel?.genre === 'string' && novel.genre.trim()) {
      return novel.genre.trim();
    }
    // 书架严查1：没填题材就明说未分类，原默认编造「传统玄幻」印在封面上是假数据
    return '';
  }, [novel?.genre]);

  const displayGenre = useMemo(
    () => genre.replace(/^(男频|女频|剧本)-/, '') || '未分类',
    [genre],
  );
  const statusConfig = STATUS_TAG_CONFIG[novel?.status] || STATUS_TAG_CONFIG['draft'];
  // 书架严查1：store 把后端 cover_url 映射为 cover，卡片原只读 coverUrl/cover_url，
  // 真封面永远不显示、整排都是占位封面。三个字段名都认。
  const coverUrl = novel.coverUrl || novel.cover_url || novel.cover;
  const [coverBroken, setCoverBroken] = useState(false);
  const hasCover = Boolean(coverUrl) && !coverBroken;

  const coverPalette = useMemo(
    () => pickCoverPalette(String(novel.title || ''), genre),
    [novel.title, genre],
  );
  const titleText = String(novel.title || '未命名作品');
  const titleFontSize = titleText.length <= 4 ? 34 : titleText.length <= 8 ? 28 : titleText.length <= 14 ? 23 : 19;

  const relativeUpdate = formatRelativeUpdate(novel.updatedAt || novel.createdAt);
  const statsLeft = [
    novel.wordCount !== undefined ? formatWordCount(novel.wordCount) : '–',
    novel.chapterCount !== undefined ? `${novel.chapterCount} 章` : '–',
  ].join(' · ');
  const statsRight = relativeUpdate ? `${relativeUpdate}更新` : '';

  const showActions = isHovered && !batchMode;

  return (
    <div
      style={{ position: 'relative', minWidth: 0, display: 'flex', flexDirection: 'column' }}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
      onFocus={() => setIsHovered(true)}
      onBlur={() => setIsHovered(false)}
    >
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

      {/* 封面做主角（批3 小改）：3:4 封面独立成卡，信息移到卡下，不再有卡内白信息区。
          无封面用深色排版占位（令牌随主题：亮色深底、深色反转为浅底），书名衬线排版。 */}
      <div
        data-novel-id={String(novel.id)}
        role="button"
        tabIndex={0}
        aria-label={novel.title}
        onClick={batchMode ? () => onToggleSelect?.(novel.id) : () => onViewNovel(novel.id)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (batchMode) onToggleSelect?.(novel.id);
            else onViewNovel(novel.id);
          }
        }}
        style={{
          position: 'relative',
          aspectRatio: '3 / 4',
          overflow: 'hidden',
          flexShrink: 0,
          cursor: 'pointer',
          borderRadius: 'var(--ds-radius-card)',
          border: selected ? '1px solid var(--ds-accent)' : '1px solid var(--ds-border)',
          background: `var(--ds-cover-${coverPalette}-bg)`,
          boxShadow: isHovered ? 'var(--ds-shadow-floating)' : 'var(--ds-shadow-card)',
          transform: isHovered && !batchMode ? 'translateY(-4px)' : 'none',
          transition: 'transform 0.22s cubic-bezier(0.16, 1, 0.3, 1), box-shadow 0.22s ease',
        }}
      >
        {/* 真封面用 img 渲染：加载失败回退排版占位，不再 background 静默空白 */}
        {hasCover && (
          <img
            src={coverUrl}
            alt=""
            loading="lazy"
            onError={() => setCoverBroken(true)}
            style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', pointerEvents: 'none' }}
          />
        )}
        {/* 左侧书脊折痕 */}
        <div
          style={{
            position: 'absolute', left: 0, top: 0, bottom: 0, width: 10,
            background: 'linear-gradient(90deg, var(--ds-alpha-black-12) 0%, transparent 100%)',
            pointerEvents: 'none',
          }}
        />

        {!hasCover && (
          <>
            {/* 水印大字：书名首字衬线巨字，低透明压底 */}
            <div
              aria-hidden
              style={{
                position: 'absolute', right: -36, bottom: -46,
                fontSize: 168, lineHeight: 1, fontWeight: 700, fontFamily: SERIF,
                color: 'color-mix(in srgb, var(--ds-cover-fg) 6%, transparent)',
                pointerEvents: 'none', userSelect: 'none',
              }}
            >
              {titleText.charAt(0)}
            </div>
            {/* 内框线 */}
            <div
              aria-hidden
              style={{
                position: 'absolute', inset: 10, borderRadius: 10,
                border: '1px solid color-mix(in srgb, var(--ds-cover-fg) 22%, transparent)',
                pointerEvents: 'none',
              }}
            />
            <div
              style={{
                position: 'absolute', inset: 0,
                display: 'flex', flexDirection: 'column', alignItems: 'center',
                padding: '42px 22px 20px', textAlign: 'center',
              }}
            >
              <div style={{ fontSize: 11, letterSpacing: '0.32em', textIndent: '0.32em', color: `var(--ds-cover-${coverPalette}-accent)`, fontWeight: 600 }}>
                {displayGenre}
              </div>
              <div
                style={{
                  marginTop: '16%', fontSize: titleFontSize, fontWeight: 700, lineHeight: 1.4,
                  color: 'var(--ds-cover-fg)', fontFamily: SERIF, letterSpacing: '0.06em',
                  display: '-webkit-box', WebkitLineClamp: 3,
                  WebkitBoxOrient: 'vertical', overflow: 'hidden',
                }}
              >
                {titleText}
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 14 }} aria-hidden>
                <span style={{ width: 26, height: 1, background: `var(--ds-cover-${coverPalette}-accent)`, opacity: 0.75 }} />
                <span style={{ width: 5, height: 5, transform: 'rotate(45deg)', background: `var(--ds-cover-${coverPalette}-accent)` }} />
                <span style={{ width: 26, height: 1, background: `var(--ds-cover-${coverPalette}-accent)`, opacity: 0.75 }} />
              </div>
              {/* 没填作者就不印署名，原「梨白出品」是编造署名 */}
              {novel.author ? (
                <div style={{ marginTop: 'auto', fontSize: 12, letterSpacing: '0.14em', color: 'color-mix(in srgb, var(--ds-cover-fg) 78%, transparent)', fontWeight: 500 }}>
                  {`${novel.author} 著`}
                </div>
              ) : null}
            </div>
          </>
        )}

        {/* 顶部行：状态胶囊（左）+ 更多菜单（右，hover/焦点时出现） */}
        <div
          style={{
            position: 'absolute', top: 16, left: 18, right: 16,
            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
          }}
        >
          <Tag
            style={{
              margin: 0, fontSize: 11, lineHeight: '18px', padding: '0 8px', borderRadius: 999,
              background: 'var(--ds-cover-chip-bg)', color: 'var(--ds-cover-fg)',
              border: '1px solid color-mix(in srgb, var(--ds-cover-fg) 28%, transparent)',
              backdropFilter: 'blur(6px)',
            }}
          >
            {statusConfig.text}
          </Tag>
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              display: 'inline-flex', alignItems: 'center',
              opacity: showActions ? 1 : 0,
              pointerEvents: showActions ? 'auto' : 'none',
              transition: 'opacity 0.18s ease',
            }}
          >
            <Dropdown menu={{ items: getMoreMenuItems(novel.id) }} trigger={['click']}>
              <button
                type="button"
                style={{
                  width: 26, height: 26, borderRadius: 8,
                  background: 'var(--ds-cover-chip-bg)',
                  color: 'var(--ds-cover-fg)', cursor: 'pointer',
                  border: '1px solid color-mix(in srgb, var(--ds-cover-fg) 28%, transparent)',
                  backdropFilter: 'blur(6px)',
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  fontSize: 13,
                }}
                title="更多操作"
                aria-label="更多操作"
              >
                <MoreOutlined />
              </button>
            </Dropdown>
          </div>
        </div>

        {/* hover 操作：右下小胶囊「继续写」（三点菜单在右上），不遮封面主体 */}
        {!batchMode && (
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); onViewNovel(novel.id); }}
            style={{
              position: 'absolute', right: 10, bottom: 10, height: 30, padding: '0 14px',
              borderRadius: 999, border: 'none', cursor: 'pointer',
              background: 'var(--ds-btn-primary-bg)', color: 'var(--ds-btn-primary-fg)',
              boxShadow: 'var(--ds-btn-primary-shadow)',
              fontSize: 12, fontWeight: 600,
              opacity: showActions ? 1 : 0,
              transform: showActions ? 'translateY(0)' : 'translateY(4px)',
              pointerEvents: showActions ? 'auto' : 'none',
              transition: 'opacity 0.18s ease, transform 0.18s ease',
            }}
          >
            继续写
          </button>
        )}
      </div>

      {/* 卡下信息（批3 小改）：书名两行省略 / 频道·分类 / 字数·章节 与 更新时间左右分列 */}
      <section
        style={{
          padding: '12px 2px 0',
          display: 'flex', flexDirection: 'column', gap: 2, flex: 1,
          cursor: 'pointer',
        }}
        onClick={batchMode ? () => onToggleSelect?.(novel.id) : () => onViewNovel(novel.id)}
      >
        {hasCover && (
          <div
            title={novel.title}
            style={{
              fontSize: 15, fontWeight: 650, lineHeight: 1.45,
              color: 'var(--ds-text-primary)',
              display: '-webkit-box', WebkitLineClamp: 2,
              WebkitBoxOrient: 'vertical', overflow: 'hidden',
              minHeight: '2.8em',
            }}
          >
            {novel.title}
          </div>
        )}
        <div
          style={{
            display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8,
            fontSize: 12, color: 'var(--ds-text-tertiary)', marginTop: 'auto', paddingTop: 2,
          }}
        >
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{statsLeft}</span>
          {statsRight && <span style={{ flexShrink: 0 }}>{statsRight}</span>}
        </div>
      </section>
    </div>
  );
});
