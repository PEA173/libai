import { useState, useMemo, memo } from 'react';
import { Dropdown } from 'antd';
import { MoreOutlined } from '@ant-design/icons';
import './novel-card.css';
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
      className={batchMode ? 'nc-root nc-batch' : 'nc-root'}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
      onFocus={() => setIsHovered(true)}
      onBlur={() => setIsHovered(false)}
    >
      {/* 批量选择复选框 */}
      {batchMode && (
        <div
          className="nc-check"
          onClick={(e) => { e.stopPropagation(); onToggleSelect?.(novel.id); }}
          style={{
            border: selected ? '2px solid var(--ds-accent)' : '2px solid var(--ds-border-hover)',
            background: selected ? 'var(--ds-accent)' : 'var(--ds-surface)',
          }}
        >
          {selected && <span className="nc-check-mark">✓</span>}
        </div>
      )}

      {/* 封面做主角（批3 小改）：3:4 封面独立成卡，信息移到卡下，不再有卡内白信息区。
          无封面用深色排版占位（令牌随主题：亮色深底、深色反转为浅底），书名衬线排版。
          帧率第三轮：静态样式走 novel-card.css 类，hover 视觉纯 CSS，
          isHovered state 只负责 hover 时挂载更多菜单 Dropdown。 */}
      <div
        className="nc-cover"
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
          border: selected ? '1px solid var(--ds-accent)' : undefined,
          background: `var(--ds-cover-${coverPalette}-bg)`,
        }}
      >
        {/* 真封面用 img 渲染：加载失败回退排版占位，不再 background 静默空白 */}
        {hasCover && (
          <img
            className="nc-cover-img"
            src={coverUrl}
            alt=""
            loading="lazy"
            decoding="async"
            onError={() => setCoverBroken(true)}
          />
        )}
        {/* 左侧书脊折痕 */}
        <div className="nc-spine" />

        {!hasCover && (
          <>
            {/* 水印大字：书名首字衬线巨字，低透明压底 */}
            <div className="nc-watermark" aria-hidden>
              {titleText.charAt(0)}
            </div>
            {/* 内框线 */}
            <div className="nc-frame" aria-hidden />
            <div className="nc-cover-inner">
              <div className="nc-genre" style={{ color: `var(--ds-cover-${coverPalette}-accent)` }}>
                {displayGenre}
              </div>
              <div className="nc-cover-title" style={{ fontSize: titleFontSize }}>
                {titleText}
              </div>
              <div className="nc-divider" aria-hidden>
                <span className="nc-divider-line" style={{ background: `var(--ds-cover-${coverPalette}-accent)` }} />
                <span className="nc-divider-dot" style={{ background: `var(--ds-cover-${coverPalette}-accent)` }} />
                <span className="nc-divider-line" style={{ background: `var(--ds-cover-${coverPalette}-accent)` }} />
              </div>
              {/* 没填作者就不印署名，原「梨白出品」是编造署名 */}
              {novel.author ? (
                <div className="nc-author">
                  {`${novel.author} 著`}
                </div>
              ) : null}
            </div>
          </>
        )}

        {/* 顶部行：状态胶囊（左）+ 更多菜单（右，hover/焦点时出现） */}
        <div className="nc-toprow">
          <span className="nc-chip">
            {statusConfig.text}
          </span>
          <div
            className="nc-more-wrap"
            onClick={(e) => e.stopPropagation()}
          >
            {/* 帧率第三轮：antd Dropdown 只在 hover/焦点时挂载，滚动现挂的卡
                不再每张付 rc-trigger 成本；菜单项也只在此时计算。鼠标先
                hover 才点、键盘先 focus（onFocus 置 hover）才回车，入口不变。 */}
            {showActions ? (
              <Dropdown menu={{ items: getMoreMenuItems(novel.id) }} trigger={['click']}>
                <button
                  type="button"
                  className="nc-more-btn"
                  title="更多操作"
                  aria-label="更多操作"
                >
                  <MoreOutlined />
                </button>
              </Dropdown>
            ) : (
              <button
                type="button"
                className="nc-more-btn"
                title="更多操作"
                aria-label="更多操作"
                tabIndex={-1}
              >
                <MoreOutlined />
              </button>
            )}
          </div>
        </div>

        {/* hover 操作：右下小胶囊「继续写」（三点菜单在右上），不遮封面主体 */}
        {!batchMode && (
          <button
            type="button"
            className="nc-continue"
            onClick={(e) => { e.stopPropagation(); onViewNovel(novel.id); }}
          >
            继续写
          </button>
        )}
      </div>

      {/* 卡下信息（批3 小改）：书名两行省略 / 频道·分类 / 字数·章节 与 更新时间左右分列 */}
      <section
        className="nc-info"
        onClick={batchMode ? () => onToggleSelect?.(novel.id) : () => onViewNovel(novel.id)}
      >
        {hasCover && (
          <div className="nc-info-title" title={novel.title}>
            {novel.title}
          </div>
        )}
        <div className="nc-stats">
          <span className="nc-stats-left">{statsLeft}</span>
          {statsRight && <span className="nc-stats-right">{statsRight}</span>}
        </div>
      </section>
    </div>
  );
});
