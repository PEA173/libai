import { bookCoverSrc } from '../../utils/cover';
import { projectDisplayName } from '../../components/incubation/projectDelete';
import { useState, useEffect, useCallback, useRef, useMemo, memo, type ReactNode, type MouseEvent as ReactMouseEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { openBookReadTab } from '@/utils/openBookReadTab';
import { usePageCapability } from '../../hooks/usePageCapability';
import { useScreenRegistration } from '../../stores/useScreenRegistryStore';
import {
  Typography, Card, Row, Col, Tag, Space, Button, Spin,
  Segmented, Select, Tooltip, Modal, Statistic, message, Alert, Popover,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import { EmptyState, LoadingSkeleton } from '../../design-system/feedback';
import { DS_Z } from '@/design-system/tokens/layers';
import { showGuidance } from '../../utils/guidance';
import {
  CopyOutlined,
  FireOutlined,
  BookOutlined, EyeOutlined, ReadOutlined,
  ClockCircleOutlined, ReloadOutlined, ThunderboltOutlined,
  StarOutlined, RobotOutlined, ExperimentOutlined,
  DownloadOutlined,
  RiseOutlined, DatabaseOutlined, EllipsisOutlined,
} from '@ant-design/icons';
import { getRanking, convertToFrontendBook, clearRankingCache, getRankingSources, getBookImitation, triggerLiveSync } from '../../services/rankingApi';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { useDownloadStore } from '../../stores/useNovelDownloadStore';
import { useInspirationBoxStore } from '../../stores/useInspirationBoxStore';
import { useRankingStore } from '../../stores/useRankingStore';
import { useIncubationStore } from '../../stores/useIncubationStore';
import { fetchPoolSource } from '@/api/incubate';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { deconstructFull } from '@/api/inspiration';
import { coverageReportMarkdown } from '@/utils/deconstructReport';
import { createInspiration } from '@/api/inspirationBox';
import { DECONSTRUCT_DEPTHS, findDeconstructDepth, loadDeconstructDepthKey, saveDeconstructDepthKey } from '@/constants/deconstructDepth';
import { downloadWithProgress, getRuleBookSources } from '@/api/downloader';
import { client } from '@/api/client';
import type { MicroNarrativeGenes } from '@/api/inspiration';
import { ensureModelReady } from '../../lib/modelReadyGuard';
import { openWorkspaceTab } from '@/utils/openWorkspaceTab';

import { getScrollContainer, scrollPageToTop } from '../../lib/scroll';
import BookCoverPrompt from '../../components/ranking/BookCoverPrompt';
import { PlatformLogo } from '../../components/ranking/PlatformLogo';
import HongguoAuthModal from '../../components/ranking/HongguoAuthModal';
import HongguoSignalPanel from '../../components/ranking/HongguoSignalPanel';
import { isPlatformAvailable, normalizeAvailablePlatform } from '@/lib/platformAvailability';
import { RANKING_PLATFORMS } from '@/constants/rankingBoards';
import SyncProgressPanel from '../../components/ranking/SyncProgressPanel';
import { useWindowedList } from '../../hooks/useWindowedList';
import './ranking-row.css';
import { UnifiedSearchBar } from '../../components/UnifiedSearchBar';
import SkillSettingButton from '../../components/skill/SkillSettingButton';
import { DeconExportButton, type DeconExportSource } from '../../components/DeconExportButton';

const { Title, Text } = Typography;

// ===== 主题感知样式 =====
function getStyles(_isDark: boolean) {
  return {
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
    cardBg: 'var(--ds-surface)',
    cardBorder: 'var(--ds-border)',
    tagBg: 'var(--ds-canvas)',
    tagBorder: 'var(--ds-border)',
    modalBg: 'var(--ds-canvas)',
    modalBorder: 'var(--ds-border)',
    accent: 'var(--ds-success)',
    platformBarBg: 'var(--ds-surface)',
  };
}

// ===== 榜单浏览位置持久化（跨刷新保留） =====
const SCROLL_POS_KEY = 'ranking-scroll-pos';

/**
 * V27.1：番茄榜单接口并不返回「收藏」，历史上这一列写的是 `在读 / 2` 的推算值，
 * 评分写的是 `8.0 + (20 - 名次) × 0.05`——都是拿名次换算出来的假平台数据。
 * 采集侧已改为留空，界面与喂给 AI 的文本一律显示"平台未提供"。
 */
/* 帧率第三轮：Intl 格式化器缓存复用。toLocaleString 每调用新建格式化器，
   行渲染每行调 3 次，滚动现挂时是可观的 JS 成本。 */
const ZH_NUMBER_FORMAT = new Intl.NumberFormat('zh-CN');
function unavailableNumber(n?: number): string {
  return n && n > 0 ? ZH_NUMBER_FORMAT.format(n) : '平台未提供';
}
function loadScrollPos(): Record<string, { top: number; loadedCount: number }> {
  try {
    const raw = localStorage.getItem(SCROLL_POS_KEY);
    return raw ? (JSON.parse(raw) as Record<string, { top: number; loadedCount: number }>) : {};
  } catch { return {}; }
}
function saveScrollPos(rec: Record<string, { top: number; loadedCount: number }>): void {
  try { localStorage.setItem(SCROLL_POS_KEY, JSON.stringify(rec)); } catch { /* ignore */ }
}

// ===== 上次浏览的榜单(tab)持久化：进入排行榜页面时自动恢复 =====
const ACTIVE_TAB_KEY = 'ranking-active-tab';
const RANKING_TAB_KEYS = ['male_reading', 'male_new', 'male_completed', 'female_reading', 'female_new', 'female_completed', 'short_story'];

/**
 * 拆书深度档位：统一引用 constants/deconstructDepth（单一事实来源），
 * 与孵化中心「AI 扫榜」面板共用同一份档位/超时定义。
 * 拆书深度档位：50-100 章对拆书已足够（用户确认 2026-09-17），全本仅作选项不默认。
 */
function loadActiveTab(): string {
  try {
    const v = localStorage.getItem(ACTIVE_TAB_KEY);
    return v && RANKING_TAB_KEYS.includes(v) ? v : 'male_reading';
  } catch { return 'male_reading'; }
}
function saveActiveTab(v: string): void {
  try { localStorage.setItem(ACTIVE_TAB_KEY, v); } catch { /* ignore */ }
}

// ===== 封面颜色生成 =====
function getCoverGradient(rank: number) {
  const gradients = [
    'linear-gradient(135deg, var(--ds-accent-soft) 0%, var(--ds-surface-secondary) 100%)',
    'linear-gradient(135deg, var(--ds-warning-soft) 0%, var(--ds-surface-secondary) 100%)',
    'linear-gradient(135deg, var(--ds-info-soft) 0%, var(--ds-surface-secondary) 100%)',
    'linear-gradient(135deg, var(--ds-success-soft) 0%, var(--ds-surface-secondary) 100%)',
    'linear-gradient(135deg, var(--ds-error-soft) 0%, var(--ds-surface-secondary) 100%)',
    'linear-gradient(135deg, var(--ds-accent-soft) 0%, var(--ds-surface-hover) 100%)',
    'linear-gradient(135deg, var(--ds-warning-soft) 0%, var(--ds-surface-hover) 100%)',
    'linear-gradient(135deg, var(--ds-info-soft) 0%, var(--ds-surface-hover) 100%)',
  ];
  return gradients[(rank - 1) % gradients.length];
}

// ===== 基因格式化 =====
export function formatGenesAsMarkdown(genes: MicroNarrativeGenes): string {
  const sections: string[] = [];

  if (genes.persona) {
    sections.push(`## 人设基因 (Persona)\n- 核心欲望与恐惧: ${genes.persona.drive_and_fear || '-'}\n- 面具与矛盾: ${genes.persona.mask_and_contradiction || '-'}\n- 道德带宽: ${genes.persona.moral_bandwidth || '-'}\n- 社交引力: ${genes.persona.social_gravity || '-'}`);
  }

  if (genes.dialogue) {
    sections.push(`## 对话基因 (Dialogue)\n- 权力关系: ${genes.dialogue.power_dynamic || '-'}\n- 潜台词密度: ${genes.dialogue.subtext_density || '-'}\n- 语言风格: ${genes.dialogue.tone_token || '-'}`);
  }

  if (genes.emotion) {
    sections.push(`## 情绪基因 (Emotion)\n- 剥夺感节奏: ${genes.emotion.deprivation_pace || '-'}\n- 高潮触发: ${genes.emotion.climax_trigger || '-'}\n- 共情抓手: ${genes.emotion.empathy_hook || '-'}\n- 生理感受: ${genes.emotion.somatic_marker || '-'}`);
  }

  if (genes.action) {
    sections.push(`## 动作基因 (Action)\n- 动作密度: ${genes.action.action_density || '-'}\n- 物理硬度: ${genes.action.physics_hardness || '-'}\n- 肢体语言: ${genes.action.body_language_reflection || '-'}`);
  }

  if (genes.trope_tags && genes.trope_tags.length > 0) {
    sections.push(`## 套路标签\n- ${genes.trope_tags.map(t => t.label).join(', ')}`);
  }

  return sections.join('\n\n');
}

// 7天排位走势微缩折线图 (Sparkline SVG)
const renderRankTrendSparkline = (ranks: number[] = [], width = 140, height = 36) => {
  if (!Array.isArray(ranks) || ranks.length === 0) return null;
  const minVal = Math.min(...ranks);
  const maxVal = Math.max(...ranks);
  const range = maxVal - minVal || 1;
  const paddingY = 4;
  const innerH = height - paddingY * 2;
  const pts = ranks.map((r, i) => {
    const x = Math.round((i / Math.max(1, ranks.length - 1)) * (width - 12)) + 6;
    const y = Math.round(paddingY + ((r - minVal) / range) * innerH);
    return { x, y, r };
  });
  const pathD = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');

  return (
    <svg width={width} height={height} style={{ overflow: 'visible', verticalAlign: 'middle', display: 'block' }}>
      <path d={pathD} fill="none" stroke="var(--ds-success)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      {pts.map((p, i) => (
        <circle key={i} cx={p.x} cy={p.y} r={i === pts.length - 1 ? 3.5 : 2} fill={i === pts.length - 1 ? 'var(--ds-warning)' : 'var(--ds-success)'} />
      ))}
    </svg>
  );
};

const formatNumber = (n: number) => {
  if (n >= 10000) return (n / 10000).toFixed(1) + '万';
  if (n >= 1000) return (n / 1000).toFixed(1) + '千';
  return String(n);
};


/* 帧率第二轮（2026-12-23）：榜单行抽成 memo 组件 + 窗口化渲染。
   旧实现 30+ 行全量挂载（DOM~1800）滚动 35.5fps，同步进度/工具条等
   父级状态变化还会整表重跑 JSX。现在只挂载可见行 ± 缓冲，行 props
   不变（book 引用/主题/平台）就不重渲染，同步重渲染与列表隔离。
   actions 经 ref 转发保持引用稳定，回调里读到的永远是最新闭包。 */
interface RankingRowActions {
  openBookDeconstruct: (book: any) => void;
  handlePreviewRead: (bookId: string, bookName: string, author?: string) => Promise<void>;
  handleSaveBenchmark: (book: any) => Promise<void>;
  createProject: () => Promise<any>;
  updateProject: (id: string, patch: any) => Promise<any>;
  appendSourceCards: (id: string, cards: any[]) => Promise<any>;
  navigate: (to: string) => void;
}

/* 帧率第三轮：行内 antd 组件轻量化。Tooltip/Tag/Text 每行各挂几个，
   滚动现挂一行要付多次 rc 组件成本（沙箱排行榜滚动 ~31fps，长任务
   1.3-1.5s/3s）。LazyTooltip 只在鼠标真正悬停时才挂 antd Tooltip 并
   计算内容（轨迹折线图），PlainTag/纯 span 替代 Tag/Text，样式同原。 */
function LazyTooltip({
  title,
  titleFactory,
  placement,
  children,
}: {
  title?: ReactNode;
  titleFactory?: () => ReactNode;
  placement?: 'right' | 'top';
  children: ReactNode;
}) {
  const [armed, setArmed] = useState(false);
  const [open, setOpen] = useState(false);
  if (!armed) {
    return (
      <span
        style={{ display: 'inline-flex' }}
        onMouseEnter={() => { setArmed(true); setOpen(true); }}
        onFocus={() => { setArmed(true); setOpen(true); }}
      >
        {children}
      </span>
    );
  }
  return (
    <Tooltip
      title={titleFactory ? titleFactory() : title}
      placement={placement}
      open={open}
      onOpenChange={setOpen}
    >
      {children}
    </Tooltip>
  );
}

const RankingRow = memo(function RankingRow({
  book, index, isLast, isDark, onMeasure,
}: {
  book: any;
  index: number;
  isLast: boolean;
  isDark: boolean;
  onMeasure: (bookKey: string, height: number) => void;
}) {
  const bookKey = String(book.id || index);
  const measureRef = useCallback((el: HTMLDivElement | null) => {
    if (el && el.offsetHeight > 0) onMeasure(bookKey, el.offsetHeight);
  }, [bookKey, onMeasure]);
  return (
                <div
                  ref={measureRef}
                  className="rk-row"
                  data-ranking-row={index}
                  style={{ borderBottom: !isLast ? '1px solid var(--ds-border)' : 'none' }}
                >
                  {/* 最左侧：大号排名编号与 7天动量 Sparkline */}
                  <div className="rk-rank">
                    <span
                      className="rk-rank-num"
                      style={{
                        fontSize: book.rank <= 3 ? 26 : 20,
                        color: book.rank === 1 ? 'var(--ds-warning)' : book.rank === 2 ? 'var(--ds-accent)' : book.rank === 3 ? 'var(--ds-info)' : 'var(--ds-text-secondary)',
                        opacity: book.rank <= 3 ? 1 : 0.6,
                      }}
                    >
                      {String(book.rank).padStart(2, '0')}
                    </span>
                    {/* 排位动量升降角标与悬停折线图 */}
                    {(() => {
                      const diff = book.rankPosDiff ?? 0;
                      // 批1B：轨迹/动量只认后端真实快照。后端没给 historyRanks
                      // 就明示暂无历史轨迹，绝不按当前名次公式编一条上升曲线，
                      // 动量也不再默认 85%。
                      const ranks = Array.isArray(book.historyRanks) && book.historyRanks.length >= 2
                        ? book.historyRanks
                        : null;
                      const tooltipFactory = () => (ranks ? (
                        <div style={{ padding: '6px 8px', minWidth: 160 }}>
                          <div style={{ fontSize: 11.5, fontWeight: 700, color: 'var(--ds-text-inverse)', marginBottom: 6, display: 'flex', justifyContent: 'space-between' }}>
                            <span>📈 排位轨迹（{ranks.length} 次快照）</span>
                            {book.momentumScore ? (
                              <span style={{ color: 'var(--ds-warning)' }}>动量 {book.momentumScore}%</span>
                            ) : null}
                          </div>
                          <div style={{ background: 'var(--ds-bg-subtle)', padding: '6px 4px', borderRadius: 4, display: 'flex', justifyContent: 'center' }}>
                            {renderRankTrendSparkline(ranks, 150, 36)}
                          </div>
                          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
                            <span>最早快照 #{ranks[0]}</span>
                            <span style={{ color: 'var(--ds-success)', fontWeight: 600 }}>今日 #{book.rank}</span>
                          </div>
                        </div>
                      ) : (
                        <div style={{ padding: '6px 8px', minWidth: 140, fontSize: 11.5 }}>
                          {diff >= 900
                            ? '新上榜，暂无历史排位轨迹'
                            : diff > 0
                              ? `较上次快照上升 ${diff} 位（暂无完整轨迹）`
                              : diff < 0
                                ? `较上次快照下降 ${Math.abs(diff)} 位（暂无完整轨迹）`
                                : '名次无变化（暂无历史排位轨迹）'}
                        </div>
                      ));

                      if (diff >= 900) {
                        return (
                          <LazyTooltip titleFactory={tooltipFactory} placement="right">
                            <span className="rk-badge rk-badge-new">
                              NEW
                            </span>
                          </LazyTooltip>
                        );
                      }
                      if (diff > 0) {
                        return (
                          <LazyTooltip titleFactory={tooltipFactory} placement="right">
                            <span className="rk-badge rk-badge-up">
                              ↑{diff}
                            </span>
                          </LazyTooltip>
                        );
                      }
                      if (diff < 0) {
                        return (
                          <LazyTooltip titleFactory={tooltipFactory} placement="right">
                            <span className="rk-badge rk-badge-down">
                              ↓{Math.abs(diff)}
                            </span>
                          </LazyTooltip>
                        );
                      }
                      return (
                        <LazyTooltip titleFactory={tooltipFactory} placement="right">
                          <span className="rk-badge rk-badge-flat">
                            -
                          </span>
                        </LazyTooltip>
                      );
                    })()}
                  </div>

                  {/* 左侧：封面图（底层渐变占位，加载失败无缝回退不塌陷；
                      帧率第三轮：有真封面时占位 visibility:hidden 跳过绘制，
                      img 加载失败再显回占位） */}
                  <div className="rk-cover" title="点击查看作品详情">
                    <div
                      className="rk-cover-ph"
                      style={{
                        background: getCoverGradient(book.rank || 1),
                        visibility: book.coverUrl ? 'hidden' : 'visible',
                      }}
                    >
                      <BookOutlined className="rk-cover-icon" />
                    </div>
                    {book.coverUrl ? (
                      <img
                        key={book.coverUrl}
                        src={bookCoverSrc(book.coverUrl)}
                        alt={book.name}
                        loading="lazy"
                        decoding="async"
                        referrerPolicy="no-referrer"
                        className="rk-cover-img"
                        onLoad={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'block'; }}
                        onError={(e) => {
                          const img = e.currentTarget as HTMLImageElement;
                          img.style.display = 'none';
                          const ph = img.previousElementSibling as HTMLDivElement | null;
                          if (ph) ph.style.visibility = 'visible';
                        }}
                      />
                    ) : null}
                  </div>

                  {/* 右侧：书籍信息 */}
                  <div className="rk-info">
                    {/* 第一行：书名 + 状态标签 */}
                    <div className="rk-title-row">
                      <span className="rk-title" title="点击查看作品详情">
                        {book.name}
                      </span>
                      {book.category && (
                        <span className="rk-tag rk-tag-pill rk-tag-info">
                          {book.category}
                        </span>
                      )}
                      <span className={`rk-tag rk-tag-pill${book.status === '连载中' ? ' rk-tag-info' : book.status === '已完结' ? ' rk-tag-success' : ''}`}>
                        {book.status}
                      </span>
                    </div>

                    {/* 第二行：作者 */}
                    <span className="rk-author">
                      {book.author}
                    </span>

                    {/* 第三行：标签 */}
                    {Array.isArray(book.tags) && book.tags.length > 0 && (
                      <div className="rk-tags">
                        {book.tags.slice(0, 3).map((tag: string, idx: number) => (
                          <span key={idx} className="rk-tag rk-tag-plain">
                            {tag}
                          </span>
                        ))}
                      </div>
                    )}

                    {/* 第四行：简介（截断显示） */}
                    {book.description && (
                      <span className="rk-desc">
                        {book.description}
                      </span>
                    )}

                    {/* 第四行：元数据 */}
                    <div className="rk-meta">
                      <span className="rk-meta-text">
                        {`${book.heatLabel || '热度'}: ${unavailableNumber(book.heat)} | ${formatNumber(book.words || 0)}字 | 收藏: ${unavailableNumber(book.collectionCount)}`}
                      </span>
                      {/* POSITION 6: 列表视图优化（大号热度条 + 精简三大核心按钮） */}
                      <div className="rk-actions">
                        <div className="rk-heat">
                          <div className="rk-heat-num">
                            {unavailableNumber(book.heat)}
                          </div>
                          <div className="rk-heat-label">{book.heatLabel || '热度'}</div>
                          <div className="rk-heat-track">
                            <div className="rk-heat-fill" style={{ width: `${Math.min(100, Math.max(15, 100 - (book.rank || 1) * 2))}%` }} />
                          </div>
                        </div>

                        <div className="rk-btns">
                          <button
                            type="button"
                            className="rk-btn"
                            data-act="detail"
                          >
                            详情与速读
                          </button>
                          <button
                            type="button"
                            className="rk-btn rk-btn-accent"
                            data-act="read"
                          >
                            阅读
                          </button>
                          <button
                            type="button"
                            className={isDark ? 'rk-btn rk-btn-primary rk-btn-primary-dark' : 'rk-btn rk-btn-primary'}
                            data-act="import"

                          >
                            ⚡ 导入孵化
                          </button>
                          <button
                            type="button"
                            className="rk-btn rk-btn-accent2"
                            data-act="bench"

                          >
                            +对标
                          </button>
                        <LazyTooltip title="下载全本小说到本地（与暂存箱保存路径一致）">
                          <button
                            type="button"
                            className="rk-btn rk-btn-download"
                            data-act="download"

                          >
                            <DownloadOutlined /> 下载
                          </button>
                        </LazyTooltip>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
  );
});

/* 帧率第二轮窗口化 + 第三轮隔离：行高先按内容估算（标题/作者/标签/
   简介/元数据各段定高，典型行约 202px），挂载后实测修正并缓存，
   占位总高与真实一致，滚动条不跳。窗口/实测状态收在本组件内，
   滚一行只重渲染列表，不拖整页（工具条/统计/弹窗 JSX）一起跑。 */
const RankingList = memo(function RankingList({
  books,
  isDark,
  platformId,
  actions,
}: {
  books: any[];
  isDark: boolean;
  platformId: string;
  actions: RankingRowActions;
}) {
  const [rankingMeasured, setRankingMeasured] = useState<Record<string, number>>({});
  const handleRowMeasure = useCallback((bookKey: string, height: number) => {
    setRankingMeasured((prev) => (Math.abs((prev[bookKey] || 0) - height) > 1
      ? { ...prev, [bookKey]: height }
      : prev));
  }, []);
  const [rankingListWidth, setRankingListWidth] = useState(1400);
  const rankingRowHeights = useMemo(() => books.map((book: any, index: number) => {
    const measured = rankingMeasured[String(book.id || index)];
    if (measured) return measured;
    let h = 32 + 24 + 4 + 20 + 4 + 44; // 上下 padding + 标题 + 作者 + 元数据行
    if (Array.isArray(book.tags) && book.tags.length > 0) h += 30;
    if (book.description) h += String(book.description).length > 55 ? 44 : 26;
    if (rankingListWidth > 0 && rankingListWidth < 1000) h += 30; // 窄宽元数据换行
    return h;
  }), [books, rankingMeasured, rankingListWidth]);
  const {
    containerRef: rankingListRef,
    range: rankingRange,
    width: rankingMeasuredWidth,
  } = useWindowedList(rankingRowHeights, 450);
  useEffect(() => {
    if (rankingMeasuredWidth > 0 && Math.abs(rankingMeasuredWidth - rankingListWidth) > 1) {
      setRankingListWidth(rankingMeasuredWidth);
    }
  }, [rankingMeasuredWidth, rankingListWidth]);
  /* 帧率第三轮：行内按钮事件委托。原每行建 5 个 onClick 闭包，滚动现挂
     分配/GC 成本高；改 data-act 标记 + 列表统一分发，逻辑与原按钮一致。 */
  const handleListClick = useCallback(async (e: ReactMouseEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    const rowEl = target.closest('[data-ranking-row]') as HTMLElement | null;
    if (!rowEl) return;
    const index = Number(rowEl.getAttribute('data-ranking-row'));
    const book = books[index];
    if (!book) return;
    const act = (target.closest('[data-act]') as HTMLElement | null)?.getAttribute('data-act');
    if (!act || act === 'detail') {
      actions.openBookDeconstruct(book);
      return;
    }
    if (act === 'read') {
      void actions.handlePreviewRead(book.id || book.book_id, book.name, book.author);
      return;
    }
    if (act === 'import') {
      const fullTitle = book.name.trim();
      try {
        const project = await actions.createProject();
        await actions.updateProject(project.project_id, {
          project_name: fullTitle,
          blueprint: {
            title: fullTitle,
            author: book.author || '',
            intro: book.description || '',
            key_tags: book.tags || [],
          },
        });
        const appended = await actions.appendSourceCards(project.project_id, [{
          id: `card_bench_${Date.now()}`,
          title: fullTitle,
          author: book.author || '',
          summary: book.description || '',
          tags: book.tags || [],
          type: 'benchmark',
        }]);
        if (!appended.ok) throw new Error(appended.reason || '素材卡未写入项目');
        message.success(`已将《${fullTitle}》导入孵化项目`);
        actions.navigate(`/incubate?project_id=${project.project_id}`);
      } catch (err: any) {
        message.error(`导入失败：${err?.message || '未知错误'}`);
      }
      return;
    }
    if (act === 'bench') {
      void actions.handleSaveBenchmark({
        book_id: book.id || book.book_id,
        name: book.name,
        author: book.author || '',
        category: book.category || '',
        platform: platformId || 'fanqie',
        heat: book.heat ?? null,
        description: book.description || '',
      });
      return;
    }
    if (act === 'download') {
      const rawId = (book.id || book.book_id || '').replace(/^fanqie_/, '');
      const isExternal = /^(qidian|faloo|jjwxc|yanyan|qimao)_[A-Za-z0-9_-]+$/.test(rawId);
      if (!isExternal && rawId.length < 10) {
        message.warning('该书籍缺少有效的平台ID，无法下载');
        return;
      }
      // 检查是否有可用书源（若无则提示优先下载免费章节）
      try {
        const sourcesRes = await getRuleBookSources();
        const sd = sourcesRes as any;
        const rules = sd?.success && Array.isArray(sd.rules) ? sd.rules : [];
        const enabledRules = rules.filter((r: any) => r.enabled);
        if (enabledRules.length === 0) {
          message.info('未配置第三方书源，将优先通过官方通道下载试读章节；全本 VIP 请在「设置 → 下载设置」导入书源');
        }
      } catch {
        // 忽略检查错误，直接尝试启动
      }
      try {
        await downloadWithProgress(rawId, book.name, book.author, book.description);
        message.success(`已启动下载：《${book.name}》，请在下载管理中查看进度`);
      } catch {
        showGuidance('下载启动失败，请检查书源配置');
      }
    }
  }, [books, platformId, actions]);
  return (
    <div
      ref={rankingListRef}
      onClick={handleListClick}
      data-testid="ranking-virtual-list"
      style={{ position: 'relative', height: rankingRange.total }}
    >
      {/* willChange 合成层：滚动复用已光栅瓦片（帧率第三轮 A/B +2-4fps） */}
      <div style={{ position: 'absolute', top: rankingRange.topSpacer, left: 0, right: 0, display: 'flex', flexDirection: 'column', willChange: 'transform' }}>
        {books.slice(rankingRange.start, rankingRange.end).map((book: any, i: number) => {
          const index = rankingRange.start + i;
          return (
            <RankingRow
              key={book.id || index}
              book={book}
              index={index}
              isLast={index >= books.length - 1}
              isDark={isDark}
              onMeasure={handleRowMeasure}
            />
          );
        })}
      </div>
    </div>
  );
});

export default function Ranking() {
  const { theme: currentTheme, models, fetchModels } = useSettingsStore();
  const isDark = currentTheme === 'dark';
  const styles = useMemo(() => getStyles(isDark), [isDark]);
  const saveRankingBook = useInspirationBoxStore((s) => s.saveRankingBook);
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const createProject = useIncubationStore((s) => s.createProject);
  const updateProject = useIncubationStore((s) => s.updateProject);
  const appendSourceCards = useIncubationStore((s) => s.appendSourceCards);
  const getProject = useIncubationStore((s) => s.getProject);
  const loadProjects = useIncubationStore((s) => s.loadProjects);
  const projectsLoaded = useIncubationStore((s) => s.isLoaded);

  // 孵化上下文：从 URL 参数读取 incubate_project_id，感知当前来自哪个孵化项目的扫榜入口
  const incubateProjectId = searchParams.get('incubate_project_id') || '';
  const incubateReturnUrl = decodeURIComponent(searchParams.get('incubate_return_url') || '/incubate');
  const [incubationProject, setIncubationProject] = useState<any>(null);
  const [poolGenerating, setPoolGenerating] = useState(false);
  // 宁缺毋滥阻断：LLM 不可用或无真实数据时，明确告知原因，不产占位内容
  const [poolBlocked, setPoolBlocked] = useState<any>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (!incubateProjectId) { setIncubationProject(null); return; }
      // 直接刷新 /ranking 时 store 为空，需先从 IndexedDB 加载，否则横幅无法恢复
      if (!getProject(incubateProjectId) && !projectsLoaded) {
        try { await loadProjects(); } catch { /* 保持空态 */ }
        if (cancelled) return;
      }
      const existing = getProject(incubateProjectId);
      if (existing) setIncubationProject(existing);
    })();
    return () => { cancelled = true; };
  }, [incubateProjectId, getProject, loadProjects, projectsLoaded]);

  // +对标 收藏反馈 + 引导：成功后提示并给出「前往灵感箱」入口（收藏≠进融合工作台，去向由作者在灵感箱主动选择）
  const handleSaveBenchmark = useCallback(async (book: Parameters<typeof saveRankingBook>[0]) => {
    const r = await saveRankingBook(book);
    if (r === 'saved') {
      message.success({
        content: (
          <span>
            已收藏到灵感暂存箱
            <Button size="small" type="primary" style={{ marginLeft: 8 }} onClick={() => { message.destroy('bench-saved'); navigate('/inspirations'); }}>
              前往灵感箱
            </Button>
          </span>
        ),
        duration: 5,
        key: 'bench-saved',
      });
    } else if (r === 'exists') {
      message.info('该书已在灵感暂存箱中');
    }
  }, [saveRankingBook, navigate]);
  // 监听全局同步状态，用于在同步进行中显示"同步中"提示而非"暂无数据"
  const isSyncRunning = useRankingStore((s) => s.isSyncRunning);
  // 孵化来源模式：从榜单数据构建素材并生成卡片写入当前孵化项目
  const rankedBooks = useRankingStore((s) => s.rankedBooks);
  const hotTags = useRankingStore((s) => s.hotTags);

  const handleAddToIncubationPool = useCallback(async () => {
    if (!incubationProject || !incubateProjectId) return;
    setPoolGenerating(true);
    try {
      const materials: string[] = [];
      rankedBooks.slice(0, 10).forEach((b) => {
        materials.push(
          `《${b.name}》${b.status ?? ''} · 分类：${b.category ?? ''} · 热度：${b.readCount ?? ''}` +
            (b.description ? `\n${b.description.slice(0, 120)}` : '')
        );
      });
      hotTags.slice(0, 10).forEach((t) => {
        materials.push(`热门标签：${t.name}（热度 ${t.heat}${t.trend ? `，${t.trend}` : ''}）`);
      });
      const market: Record<string, number> = {};
      hotTags.slice(0, 10).forEach((t) => {
        if (t.name) market[t.name] = t.heat;
      });
      // 扫榜必须针对「当前孵化项目的目标分类」，而非活跃榜单标签页；
      // 后端会据此在真实榜单素材内做分类过滤与差异化创新提炼。
      const bp = incubationProject.blueprint || {};
      const anchors = {
        channel: bp.channel || '',
        category: bp.category || '',
        genres: bp.core_genres ? bp.core_genres.split(',').map((g: string) => g.trim()).filter(Boolean) : [],
        tags: bp.key_tags ? bp.key_tags.split(',').map((t: string) => t.trim()).filter(Boolean) : [],
      };
      const res = await fetchPoolSource('scan_ranking', anchors, market, materials);
      // 宁缺毋滥：LLM 不可用 / 无真实数据时，明确阻断并展示原因，不产占位卡片
      if (res && res.blocked) {
        const reason = res.reason;
        const blockedMsg = reason?.msg || 'AI 扫榜暂不可用';
        setPoolBlocked({ msg: blockedMsg, suggestion: reason?.suggestion });
        message.error(blockedMsg);
        return;
      }
      if (res && res.cards.length > 0) {
        setPoolBlocked(null);
        const preview = res.cards.map((c) => c.title).join('、');
        let appendedText = `\n\n[AI扫榜] ${preview}`;
        // 数据实证：把本次扫榜基于的真实榜单书在同一次 updateProject 中一并写入，防止第二次调用用旧闭包覆盖第一次写入
        if (res.evidence && res.evidence.length > 0) {
          const evText = res.evidence.slice(0, 12).map((b) => `《${b.name}》(${b.author})${b.words ? ` ${Math.round(b.words / 10000)}万字` : ''}`).join('、');
          appendedText += `\n[扫榜数据实证] 基于真实榜单书：${evText}`;
        }
        const updatedPool = await updateProject(incubateProjectId, {
          ai_content: {
            ...incubationProject.ai_content,
            sources_text: (incubationProject.ai_content?.sources_text || '') + appendedText,
          },
        });
        if (!updatedPool) throw new Error('项目不在当前数据源中，扫榜卡片未写入');
        message.success(`已生成 ${res.cards.length} 张扫榜卡片（基于 ${res.evidence?.length || 0} 本真实榜单书），加入孵化卡池`);
      } else {
        setPoolBlocked(null);
        message.warning('未生成卡片，请重试或跳过');
      }
    } catch (e: any) {
      message.error(`加入卡池失败: ${e?.message || '未知错误'}`);
    } finally {
      setPoolGenerating(false);
    }
  }, [incubationProject, incubateProjectId, rankedBooks, hotTags, updateProject, fetchPoolSource]);

  const handleReturnToIncubation = useCallback(() => {
    navigate(incubateReturnUrl);
  }, [navigate, incubateReturnUrl]);

  // 状态
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selectedTab, setSelectedTab] = useState<string>(loadActiveTab());  // 四榜单：male_reading/male_new/female_re...
  const [books, setBooks] = useState<any[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [lastUpdate, setLastUpdate] = useState<string>('');
  // 质量环 P0-3：后端 stale 明示（过期快照保留展示 + 横幅，不藏成空榜）
  const [staleNotice, setStaleNotice] = useState<string>('');
  const [emptyHint, setEmptyHint] = useState<string>('');
  const [, setPlatformTimestamps] = useState<Record<string, string>>({});
  const PAGE_SIZE = 30;

  const PLATFORM_KEY = 'ranking-active-platform';
  const SUPPORTED_PLATFORMS = RANKING_PLATFORMS.filter((p) => isPlatformAvailable(p.id));

  const [selectedPlatformId, setSelectedPlatformId] = useState<string>(() => {
    try { return normalizeAvailablePlatform(localStorage.getItem(PLATFORM_KEY) || 'fanqie'); } catch { return 'fanqie'; }
  });
  // 红果短剧创作者中心登录状态（needs_relogin 时按未连接展示，引导重新登录）
  const [hongguoLoggedIn, setHongguoLoggedIn] = useState(false);
  const [hongguoAuthOpen, setHongguoAuthOpen] = useState(false);

  useEffect(() => {
    if (selectedPlatformId !== 'hongguo') return;
    let alive = true;
    client
      .get('/ranking/hongguo-auth/status')
      .then((res: any) => {
        const body = res?.data ?? res;
        if (alive) {
          setHongguoLoggedIn(
            Boolean(body?.loggedIn ?? body?.logged_in)
            && !Boolean(body?.needsRelogin ?? body?.needs_relogin),
          );
        }
      })
      .catch(() => {
        if (alive) setHongguoLoggedIn(false);
      });
    return () => {
      alive = false;
    };
  }, [selectedPlatformId]);

  const currentPlatform = SUPPORTED_PLATFORMS.find(p => p.id === selectedPlatformId) || SUPPORTED_PLATFORMS[0];
  const RANKING_TABS = currentPlatform.tabs;

  // AI 仿写状态
  const [imitateLoading, setImitateLoading] = useState(false);
  const [imitateType, setImitateType] = useState<string>('');
  const [imitateContent, setImitateContent] = useState<string>('');

  const handleImitate = async (type: 'title' | 'intro' | 'brainstorm') => {
    if (!selectedBook) return;
    setImitateType(type);
    setImitateLoading(true);
    setImitateContent('');
    try {
      const res = await getBookImitation({
        name: selectedBook.name,
        category: selectedBook.category,
        description: selectedBook.description,
        tags: selectedBook.tags || [],
        platform: selectedPlatformId || 'fanqie',
        imitateType: type,
      });
      if (res && res.success !== false && res.content) {
        setImitateContent(res.content);
      } else {
        message.error(res?.error || 'AI 仿写失败：模型未返回内容，请检查模型配置后重试');
      }
    } catch (e: any) {
      message.error(`仿写请求失败: ${e?.message || '未知错误'}`);
    } finally {
      setImitateLoading(false);
    }
  };

  // AI拆书弹窗
  const [bookModalOpen, setBookModalOpen] = useState(false);
  const [selectedBook, setSelectedBook] = useState<any>(null);
  void setSelectedBook;


  const [, setSourceName] = useState('');

  // 批3C：试读抽屉/官方详情弹窗的兼容状态已删——阅读走 openBookReadTab 独立标签页，
  // 原状态恒为 null/false/''，两个弹窗永不打开。

  const handlePreviewRead = useCallback(
    async (bookId: string, bookName: string, _author?: string, _coverUrl?: string) => {
      const cleanId = (bookId || '').replace(/^fanqie_/, '');
      const isValidId =
        /^(qidian|faloo|jjwxc|yanyan|zhihu_yanyan|qimao)_[A-Za-z0-9_-]+$/.test(cleanId) || /^\d{10,}$/.test(cleanId);
      if (!cleanId || !isValidId) {
        message.warning('该书籍缺少有效的平台ID，已为你打开原平台搜索页');
        const q = encodeURIComponent(bookName || '');
        const fallbackSearch =
          selectedPlatformId === 'qidian'
            ? `https://www.qidian.com/so/${q}.html`
            : selectedPlatformId === 'jjwxc'
              ? `https://www.jjwxc.net/search.php?kw=${q}`
              : selectedPlatformId === 'faloo'
                ? `https://b.faloo.com/l/0/1.html?k=${q}`
                : selectedPlatformId === 'qimao'
                  ? `https://www.qimao.com/search/index/?keyword=${q}`
                  : selectedPlatformId === 'zhihu_yanyan'
                    ? `https://www.zhihu.com/search?type=content&q=${q}`
                    : `https://fanqienovel.com/search?query=${q}`;
        window.open(fallbackSearch, '_blank');
        return;
      }
      setSelectedBook(null);
      openBookReadTab(navigate, { bookId: cleanId, title: bookName });
    },
    [message, navigate, selectedPlatformId]
  );


  usePageCapability(
    '/ranking',
    'Ranking',
    'ranking',
    [
      { id: 'ranking.view_list', description: '查看排行榜', type: 'query', permission: 'auto' },
      { id: 'ranking.switch_type', description: '切换排行类型', type: 'ui_control', permission: 'auto' },
      { id: 'ranking.refresh', description: '刷新数据', type: 'mutation', permission: 'auto' },
      { id: 'ranking.view_detail', description: '查看详情', type: 'navigation', permission: 'auto' },
    ],
    () => []
  );

  // Aris 画面登记：在看哪个平台哪个榜、加载了几本（只记状态，不记书单内容）
  useScreenRegistration('ranking-board', {
    label: '榜单',
    detail: `${currentPlatform.label} · ${RANKING_TABS[selectedTab]?.label || '当前榜单'} · 已加载${rankedBooks.length}本`,
  });

  /* ===== 顶部工具条：下滑自动向上收起，鼠标触碰/悬停时展开 ===== */
  const toolRef = useRef<HTMLDivElement>(null);
  const [toolVisible, setToolVisibleState] = useState(true);
  /* 帧率批：滚动回调每帧触发，原 setState 同值也让整页（长列表 JSX）重跑一遍；
     ref 守卫只在真翻转时 setState。所有改 toolVisible 处都走这个函数。 */
  const toolVisibleRef = useRef(true);
  const setToolVisible = (v: boolean) => {
    if (toolVisibleRef.current === v) return;
    toolVisibleRef.current = v;
    setToolVisibleState(v);
  };
  const mouseInTool = useRef(false);
  useEffect(() => {
    const sc = getScrollContainer();
    if (!sc) return;
    let last = sc.scrollTop;
    const onScroll = () => {
      const now = sc.scrollTop;
      if (now <= 2) setToolVisible(true);            // 回到顶部强制展开
      else if (now > last && !mouseInTool.current && !incubationProject) setToolVisible(false); // 下滑且未悬停 → 收起（孵化模式下工具栏恒展开）
      last = now;
    };
    sc.addEventListener('scroll', onScroll, { passive: true });
    return () => sc.removeEventListener('scroll', onScroll);
  }, []);

  /* ===== 右下角「回到顶部」按钮：滚动较深时显示 ===== */
  const [showBackTop, setShowBackTop] = useState(false);
  const showBackTopRef = useRef(false);
  useEffect(() => {
    const sc = getScrollContainer();
    if (!sc) return;
    /* 帧率批：同上，值没翻转不 setState，避免滚动中整页重渲染 */
    const onScrollBt = () => {
      const v = sc.scrollTop > 400;
      if (showBackTopRef.current === v) return;
      showBackTopRef.current = v;
      setShowBackTop(v);
    };
    onScrollBt();
    sc.addEventListener('scroll', onScrollBt, { passive: true });
    return () => sc.removeEventListener('scroll', onScrollBt);
  }, []);

  // 跨平台物理快照更新时间戳获取（不足 D 闭环）
  useEffect(() => {
    client.get('/ranking/platform-timestamps').then((res: any) => {
      if (res?.data?.timestamps) {
        setPlatformTimestamps(res.data.timestamps);
      }
    }).catch(() => {});
  }, []);

  /* ===== 每个榜单记住上次浏览位置（含已加载行数），切回时自动补加载再定位 ===== */
  const scrollPosRef = useRef<Record<string, { top: number; loadedCount: number }>>(loadScrollPos());
  const pendingRestoreRef = useRef<{ top: number; loadedCount: number } | null>(null);
  const prevTabRef = useRef<string>(selectedTab);
  const firstTabEffect = useRef(true);
  useEffect(() => {
    const sc = getScrollContainer();
    if (firstTabEffect.current) {
      firstTabEffect.current = false;
      prevTabRef.current = selectedTab;
      // 进入页面：若上次在该榜单有浏览位置，数据就绪后自动把滚动条恢复到位
      const saved = scrollPosRef.current[selectedTab];
      if (saved) pendingRestoreRef.current = { ...saved };
      return;
    }
    // 切走前：记录当前榜单位置与已加载行数（books 为切换瞬间的旧榜单闭包）
    const rec = { top: sc ? sc.scrollTop : 0, loadedCount: books.length };
    scrollPosRef.current[prevTabRef.current] = rec;
    saveScrollPos(scrollPosRef.current);
    prevTabRef.current = selectedTab;
    // 目标榜单若有历史位置，记住需补齐的行数，数据就绪后再定位
    const saved = scrollPosRef.current[selectedTab];
    pendingRestoreRef.current = saved ? { ...saved } : null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTab, selectedPlatformId]);

  // 会话级内存板缓存：切换平台/榜单再切回来 0ms 秒出，仅点「刷新/同步」时清空重拉
  const boardCacheRef = useRef<Map<string, { books: any[]; totalCount: number; lastUpdate: string; ts: number }>>(new Map());
  /* 批4B 类别1：榜单过期/无快照时进页后台自动同步一次（每平台每会话一次），
     不再等用户发现数据旧了再手动点刷新；fetch_failed 不自动重试，避免打失败的源。 */
  const autoSyncTriedRef = useRef<Set<string>>(new Set());

  const fetchBooksRef = useRef<(() => Promise<void>) | null>(null);
  // 切平台/切榜竞态守卫：旧榜请求晚到不许覆盖新榜（原无守卫，
  // 慢平台的空结果会盖掉已显示的新榜，界面名实不符）
  const fetchSeqRef = useRef(0);
  // 加载榜单数据（跨分类全局排行，不传 category）
  const fetchBooks = useCallback(async (forceRefresh = false) => {
    const seq = ++fetchSeqRef.current;
    const cacheKey = `${selectedPlatformId}|${selectedTab}`;
    if (forceRefresh) {
      boardCacheRef.current.delete(cacheKey);
      clearRankingCache();
      try {
        const _tab = RANKING_TABS[selectedTab];
        const _syncRes = await triggerLiveSync(selectedPlatformId, _tab?.rankType, _tab?.rankType === '短故事' ? '婚姻家庭' : undefined, _tab?.gender);
        if (_syncRes && _syncRes.success === false) throw new Error(_syncRes.message || '同步失败');
      } catch (liveErr) {
        console.warn('实时探测同步降级读取快照:', liveErr);
      }
    } else {
      const cached = boardCacheRef.current.get(cacheKey);
      if (cached && cached.books.length > 0 && Date.now() - cached.ts < 15 * 60 * 1000) {
        setBooks(cached.books);
        setTotalCount(cached.totalCount);
        setLastUpdate(cached.lastUpdate);
        setLoading(false);
        return;
      }
    }
    setLoading(true);
    try {
      const tab = RANKING_TABS[selectedTab] || Object.values(RANKING_TABS)[0];
      if (!tab) return;
      const category = tab.rankType === '短故事' ? '婚姻家庭' : undefined;
      const data = await getRanking(selectedPlatformId, tab.rankType, category, tab.gender, undefined, PAGE_SIZE, 0);
      if (seq !== fetchSeqRef.current) return; // 已切走，迟到结果丢弃
      const rawBooks = Array.isArray(data?.books) ? data.books : [];
      const converted = rawBooks.map((b) => convertToFrontendBook(b, data?.dataAsOf));
      const nextTotal = data?.total || rawBooks.length;
      const nextUpdate = data.dataAsOf
        ? new Date(data.dataAsOf).toLocaleString('zh-CN')
        : '';
      setBooks(converted);
      setTotalCount(nextTotal);
      setLastUpdate(nextUpdate);
      setStaleNotice(
        data.stale === true && converted.length > 0
          ? `这份榜单是 ${nextUpdate || '此前'} 的快照，已超过 24 小时${data.stale_reason === 'fetch_failed' ? '，最近一次更新失败' : ''}；同步前请勿当今日榜单用，点「立即同步」更新。`
          : '',
      );
      setEmptyHint(
        converted.length === 0
          ? ((data as any)?.errorHint || (data as any)?.error_hint
            || (data.stale_reason === 'no_snapshot'
              ? '本地还没有这一榜的快照，实时抓取也未成功。点「同步榜单」重试。'
              : '同步一次榜单后，这里就会列出在榜作品。'))
          : '',
      );
      if (!forceRefresh && data.stale === true
        && (data.stale_reason === 'stale_snapshot' || data.stale_reason === 'no_snapshot')
        && !autoSyncTriedRef.current.has(selectedPlatformId)) {
        autoSyncTriedRef.current.add(selectedPlatformId);
        message.info('这份榜单已超过一天，正在后台自动同步，同步完会自动刷新');
        void triggerLiveSync(selectedPlatformId, tab.rankType, category, tab.gender)
          .then((res) => {
            if (res && res.success === false) throw new Error(res.message || '同步失败');
            return fetchBooksRef.current?.();
          })
          .catch((e) => {
            setStaleNotice(`这份榜单是 ${nextUpdate || '此前'} 的快照，后台同步失败（${e?.message || '未知原因'}），仍显示旧数据，点「立即同步」重试。`);
          });
      }
      if (converted.length > 0 && data.stale !== true) {
        boardCacheRef.current.set(cacheKey, {
          books: converted,
          totalCount: nextTotal,
          lastUpdate: nextUpdate,
          ts: Date.now(),
        });
      }
    } catch (err) {
      if (seq !== fetchSeqRef.current) return;
      console.error('获取榜单失败:', err);
      showGuidance('获取榜单数据失败');
    } finally {
      if (seq === fetchSeqRef.current) setLoading(false);
    }
  }, [selectedTab, selectedPlatformId]);

  // 加载更多
  const loadMoreInFlightRef = useRef(false);
  const loadMore = useCallback(async () => {
    if (loadMoreInFlightRef.current) return; // 双击/恢复定位连发不重复拉同一页
    loadMoreInFlightRef.current = true;
    setLoadingMore(true);
    try {
      const tab = RANKING_TABS[selectedTab] || Object.values(RANKING_TABS)[0];
      if (!tab) return;
      const category = tab.rankType === '短故事' ? '婚姻家庭' : undefined;
      const data = await getRanking(selectedPlatformId, tab.rankType, category, tab.gender, undefined, PAGE_SIZE, books.length);
      const rawBooks = Array.isArray(data?.books) ? data.books : [];
      const newBooks = rawBooks.map((b) => convertToFrontendBook(b, data?.dataAsOf));
      // 按书号去重追加：重复页/榜单变动时同一本书不许在列表里出现两次
      setBooks(prev => {
        const seen = new Set(prev.map((b: any) => String(b.id || b.bookId || `${b.name}-${b.author}`)));
        return [...prev, ...newBooks.filter((b: any) => !seen.has(String(b.id || b.bookId || `${b.name}-${b.author}`)))];
      });
    } catch (err) {
      console.error('加载更多失败:', err);
      showGuidance('加载更多数据失败');
    } finally {
      loadMoreInFlightRef.current = false;
      setLoadingMore(false);
    }
  }, [selectedTab, selectedPlatformId, books.length]);

  useEffect(() => { fetchBooksRef.current = () => fetchBooks(); }, [fetchBooks]);
  useEffect(() => {
    fetchBooks();
  }, [fetchBooks]);

  // 榜单数据就绪后：若历史加载多于当前，自动补齐加载；补齐完成后滚动定位到上次位置
  useEffect(() => {
    if (!pendingRestoreRef.current) return;
    if (loading || loadingMore) return;
    const need = pendingRestoreRef.current.loadedCount;
    if (books.length < need && books.length < totalCount) {
      loadMore();
      return;
    }
    const savedTop = pendingRestoreRef.current.top;
    const tabLabel = RANKING_TABS[selectedTab]?.label || '当前榜单';
    pendingRestoreRef.current = null;
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        const container = getScrollContainer();
        if (container) container.scrollTop = savedTop;
        message.success(`已定位到《${tabLabel}》上次浏览位置`);
      });
    });
  }, [books, loading, loadingMore, loadMore, totalCount]);

  // 加载 AI 模型列表
  useEffect(() => {
    if (models.length === 0) fetchModels();
  }, []);

  // 平台来源注册表：标签由后端 /ranking/sources 驱动，只显示过健康门的来源；读不到就不渲染
  useEffect(() => {
    let cancelled = false;
    getRankingSources()
      .then((r) => {
        if (cancelled) return;
        const active = (r?.sources || []).find((s) => s.status === 'active');
        if (active) setSourceName(active.name);
      })
      .catch(() => { /* 来源注册表读不到：不渲染来源标签，不猜名字 */ });
    return () => { cancelled = true; };
  }, []);

  // 排行榜主入口叫「趋势」（2026-12-23 用户纠正：AI 解读在 AI 扫榜页，
  // 两处同开一个解读工作台是重复入口；排行榜开全网趋势与机会）。
  const openTrendTab = () => {
    openWorkspaceTab(navigate, '/ranking/cross-platform', '全网趋势与机会', 'page:/ranking/cross-platform');
  };

  // V26.8: 卡片「拆书解构」仅打开详情弹窗——用户在弹窗内选择拆书范围后开始（不自动开始）
  const openBookDeconstruct = (book: any) => {
    setSelectedBook(book);
    setBookAnalysis(null);
    setBookAnalysisRaw(null);
    setBookAnalysisLoading(false);
    setBookModalOpen(true);
  };

  /* 帧率第三轮：窗口化列表抽成 RankingList 独立组件（见 RankingRow 下方），
     滚动窗口/实测行高状态收在列表内部，不再让整页跟着滚一行重渲染。 */
  // 统计概览只随 books 变，不随同步/滚动等父级重渲染重算
  const rankingStats = useMemo(() => ({
    avgCollection: Math.round(books.reduce((sum: number, b: any) => sum + (b.collectionCount || 0), 0) / (books.length || 1)),
    serialRatio: books.length ? Math.round(books.filter((b: any) => b.status === '连载中').length / books.length * 100) : 0,
  }), [books]);
  const rowActionsRef = useRef<RankingRowActions | null>(null);
  rowActionsRef.current = {
    openBookDeconstruct,
    handlePreviewRead,
    handleSaveBenchmark,
    createProject,
    updateProject,
    appendSourceCards,
    navigate: (to: string) => navigate(to),
  };
  const rowActions = useMemo<RankingRowActions>(() => ({
    openBookDeconstruct: (book) => rowActionsRef.current?.openBookDeconstruct(book),
    handlePreviewRead: (id, name, author) => rowActionsRef.current!.handlePreviewRead(id, name, author),
    handleSaveBenchmark: (book) => rowActionsRef.current!.handleSaveBenchmark(book),
    createProject: () => rowActionsRef.current!.createProject(),
    updateProject: (id, patch) => rowActionsRef.current!.updateProject(id, patch),
    appendSourceCards: (id, cards) => rowActionsRef.current!.appendSourceCards(id, cards),
    navigate: (to) => rowActionsRef.current?.navigate(to),
  }), []);

  // ===== AI拆书弹窗 =====
  const [bookAnalysis, setBookAnalysis] = useState<any>(null);
  // 拆书包导出原始数据（genes/cov），与展示 markdown 同源，不另查一遍
  const [bookAnalysisRaw, setBookAnalysisRaw] = useState<DeconExportSource | null>(null);
  const [bookAnalysisLoading, setBookAnalysisLoading] = useState(false);
  // 拆书深度档位：50-100 章对拆书已足够（用户确认），全本仅作选项不默认
  const [depthMode, setDepthModeState] = useState<string>(() => loadDeconstructDepthKey());
  const setDepthMode = (v: string) => { setDepthModeState(v); saveDeconstructDepthKey(v); };

  const handleAiBookAnalysis = async (book: any) => {
    void handleAiBookAnalysis;
    // 模型守卫：放在任何 UI 状态变更之前。下载任务只在 runBookAnalysis
    // 真开跑时登记——原先守卫/确认弹窗之前就登记，取消或模型未就绪会留
    // 一行永远「下载中」的幽灵任务（25 秒后被对账成已中断）。
    if (!ensureModelReady('AI 拆书解构')) return;
    // 方案 A：全本档 + 超大书 → 确认警告（下载+全量分析可达小时级；异步化后不会失败，但耗时可观）
    // 长线抽样档虽然 max=null，但只拆 6 个窗口，不适用全本耗时警告
    const depth = findDeconstructDepth(depthMode);
    const wordCount = Number(book.words) || 0;
    if (depth.max === null && !depth.sampleWindows && wordCount > 1_500_000) {
      const wn = (wordCount / 10000).toFixed(0);
      Modal.confirm({
        title: `全本拆书《${book.name || book.title}》（约 ${wn} 万字）？`,
        content:
          '超大体量全本：下载 + 全量章纲分析预计需要 30~60 分钟（后台任务，可随时关闭页面，' +
          '重新提交会直接复用已完成部分的缓存）。若只拆套路，建议选「深度 · 前 100 章」。',
        okText: '仍要全本拆书',
        cancelText: '取消',
        onOk: () => runBookAnalysis(book, depth),
      });
      return;
    }
    await runBookAnalysis(book, depth);
  };

  const runBookAnalysis = async (book: any, depth: ReturnType<typeof findDeconstructDepth>) => {
    // V26.8: 走孵化中心异步管线（持久化+流式进度）——
    // 打开详情面板显示进度→完成后显示拆书报告；registerTask 自动展开下载管理面板
    setSelectedBook(book);
    setBookAnalysis(null);
    setBookAnalysisRaw(null);
    setBookModalOpen(true);
    setBookAnalysisLoading(true);
    try {
      const bookId = book.id || book.book_id || '';
      // 注册下载管理跟踪（registerTask 内自动触发面板展开信号）
      try { useDownloadStore.getState().registerTask(bookId, book.name || book.title || ''); } catch { /* 忽略 */ }
      const res = await deconstructFull(
        [{
          book_id: bookId,
          name: book.name || book.title || '',
          author: book.author || '',
          category: book.category || '',
          description: book.description || '',
          platform: book.platform || selectedPlatformId || 'fanqie',
          gender: '',
          heat: book.heat ?? null,
          cover_url: book.coverUrl || '',
        }],
        undefined, /* 提示词统一由 skills/deconstruct_prompt 提供 */
        depth.channel,
        depth.max,
        depth.timeout,
        undefined,
        undefined,
        depth.sampleWindows,
      );
      // 只认本书结果：拿别本的基因顶替本书报告是串台（与孵化拆书同口径）
      const genes = res.results?.[bookId];
      if (genes) {
        // 覆盖率如实展示：区分「全书就这么多已全下」「按计划取前 N 章」「计划内缺章」
        const cov = res.coverage?.[bookId];
        let covNote = '';
        if (cov) {
          const catalog = cov.chapters_catalog ?? cov.chapters_total ?? null;
          const local = cov.chapters_local;
          const planned =
            cov.requested_max && catalog ? Math.min(cov.requested_max, catalog) : catalog;
          const wan = (cov.chars / 10000).toFixed(1);
          if (planned && local !== undefined && local < planned) {
            covNote =
              `\n\n> ⚠️ 正文覆盖 ${local}/${planned} 章（计划内缺章）` +
              (catalog && local < catalog ? `，全书共 ${catalog} 章` : '') +
              '。结论可能偏向已下载部分，可到「下载管理器」补齐后重新拆书。';
          } else if (catalog && local !== undefined && local >= catalog) {
            covNote = `\n\n> ✅ 已下载全书全部 ${catalog} 章（${wan} 万字）`;
          } else if (catalog) {
            covNote = `\n\n> ✅ 按计划覆盖前 ${local ?? planned} 章 / 全书 ${catalog} 章（${wan} 万字）`;
          } else {
            covNote = `\n\n> 正文 ${wan} 万字`;
          }
        }
        const reportMd = coverageReportMarkdown(cov);
        setBookAnalysis(formatGenesAsMarkdown(genes) + (reportMd ? `\n\n${reportMd}` : '') + covNote);
        setBookAnalysisRaw({ title: book.name || book.title || '未命名', cov: (cov || null) as Record<string, unknown> | null, genes: genes as unknown as Record<string, unknown> });
      } else {
        setBookAnalysis(`拆书失败：${res.errors?.[bookId] || '后端未返回本书拆解结果（正文残缺或模型无有效输出）'}`);
      }
    } catch (e: any) {
      console.error('AI拆书失败:', e);
      const msg = e?.message ? `失败：${e.message}` : '分析失败，请检查模型配置后重试。';
      setBookAnalysis(msg);
      showGuidance(msg);
    } finally {
      setBookAnalysisLoading(false);
    }
  };




  const renderBookModal = () => {
    if (!selectedBook) return null;

    return (
      <Modal
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 16, fontWeight: 600, color: styles.textPrimary }}>
            <BookOutlined style={{ color: styles.accent }} />
            <span>作品详情</span>
          </div>
        }
        open={bookModalOpen}
        onCancel={() => { setBookModalOpen(false); }}
        width={panelWidth(800)}
        footer={null}
        styles={{
          header: { background: styles.modalBg, borderBottom: `1px solid ${styles.modalBorder}`, padding: '16px 24px' },
          body: { background: styles.modalBg, padding: 0 },
        }}
      >
        {/* 书籍信息头部 */}
        <div style={{
          padding: 24,
          background: isDark ? 'linear-gradient(135deg, var(--ds-accent-soft) 0%, var(--ds-info-soft) 100%)' : 'var(--ds-surface)',
          borderBottom: `1px solid ${styles.modalBorder}`,
        }}>
          <Row gutter={20} align="top">
            <Col>
              <div style={{ position: 'relative', width: 80, height: 110 }}>
                <div style={{
                  width: 80, height: 110, borderRadius: 8,
                  background: getCoverGradient(selectedBook.rank),
                  display: 'flex',
                  alignItems: 'center', justifyContent: 'center',
                  boxShadow: 'var(--ds-shadow-card)',
                }}>
                  <BookOutlined style={{ color: 'var(--ds-text-inverse)', fontSize: 32 }} />
                </div>
                {selectedBook.coverUrl ? (
                  <img
                    key={selectedBook.coverUrl}
                    src={bookCoverSrc(selectedBook.coverUrl)}
                    alt={selectedBook.name}
                    referrerPolicy="no-referrer"
                    style={{ position: 'absolute', inset: 0, width: 80, height: 110, borderRadius: 8, objectFit: 'cover', boxShadow: 'var(--ds-shadow-card)' }}
                    onLoad={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'block'; }}
                    onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'none'; }}
                  />
                ) : null}
              </div>
            </Col>
            <Col flex={1}>
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                <Space align="center">
                  <Title level={4} style={{ color: styles.textPrimary, margin: 0 }}>{selectedBook.name}</Title>
                  <Tag color={selectedBook.status === '连载中' ? 'processing' : selectedBook.status === '已完结' ? 'success' : 'default'} style={{ borderRadius: 12 }}>
                    {selectedBook.status}
                  </Tag>
                </Space>
                <Text type="secondary" style={{ fontSize: 13 }}>
                  作者：{selectedBook.author} · {selectedBook.category || ''} · 第{selectedBook.rank}名
                </Text>
                <Space size={16}>
                  <Text type="secondary" style={{ fontSize: 13 }}>
                    <EyeOutlined style={{ marginRight: 4 }} />
                    {unavailableNumber(selectedBook.heat)}{selectedBook.heatLabel || '热度'}
                  </Text>
                  <Text type="secondary" style={{ fontSize: 13 }}>
                    <StarOutlined style={{ marginRight: 4 }} />
                    {unavailableNumber(selectedBook.collectionCount)}收藏
                  </Text>
                  <Text type="secondary" style={{ fontSize: 13 }}>
                    <ReadOutlined style={{ marginRight: 4 }} />
                    {formatNumber(selectedBook.words || 0)}字
                  </Text>
                </Space>
                {/* 快捷操作栏 */}
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 4 }}>
                  <Button
                    type="primary"
                    size="small"
                    icon={<ReadOutlined />}
                    style={{ background: styles.accent, borderColor: styles.accent, borderRadius: 4 }}
                    onClick={() => handlePreviewRead(selectedBook.id || selectedBook.book_id, selectedBook.name, selectedBook.author)}
                  >
                    阅读
                  </Button>
                  <Button
                    size="small"
                    icon={<ExperimentOutlined />}
                    style={{ borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)', borderRadius: 4 }}
                    onClick={() => {
                      void handleSaveBenchmark({
                        book_id: selectedBook.id || selectedBook.book_id,
                        name: selectedBook.name,
                        author: selectedBook.author || '',
                        category: selectedBook.category || '',
                        platform: selectedPlatformId || 'fanqie',
                        heat: selectedBook.heat ?? null,
                        description: selectedBook.description || '',
                      });
                    }}
                  >
                    +保存对标
                  </Button>
                  <Button
                    size="small"
                    icon={<ThunderboltOutlined />}
                    style={{
                      background: isDark ? 'linear-gradient(135deg, var(--ds-warning) 0%, var(--ds-accent) 100%)' : 'var(--ds-accent)',
                      borderColor: isDark ? 'var(--ds-warning)' : 'var(--ds-accent)',
                      color: 'var(--ds-text-inverse)',
                      fontWeight: 600,
                      borderRadius: 4,
                    }}
                    onClick={async () => {
                      const fullTitle = selectedBook.name.trim();
                      try {
                        const project = await createProject();
                        await updateProject(project.project_id, {
                          project_name: fullTitle,
                          blueprint: {
                            title: fullTitle,
                            author: selectedBook.author || '',
                            intro: selectedBook.description || '',
                            one_liner: selectedBook.description ? selectedBook.description.slice(0, 100) : '',
                            core_genres: selectedBook.category ? [selectedBook.category] : [],
                            key_tags: selectedBook.tags || [],
                          },
                        });
                        const appended = await appendSourceCards(project.project_id, [{
                          id: `card_bench_${Date.now()}`,
                          title: fullTitle,
                          author: selectedBook.author || '',
                          category: selectedBook.category || '',
                          summary: selectedBook.description || '',
                          tags: selectedBook.tags || [],
                          type: 'benchmark',
                        }]);
                        if (!appended.ok) throw new Error(appended.reason || '素材卡未写入项目');
                        message.success(`已将《${fullTitle}》作为对标作品导入孵化中心`);
                        navigate(`/incubate?project_id=${project.project_id}`);
                      } catch (e: any) {
                        message.error(`导入孵化失败：${e?.message || '未知错误'}`);
                      }
                    }}
                  >
                    ⚡ 导入孵化项目
                  </Button>
                  <Button
                    size="small"
                    icon={<DownloadOutlined />}
                    style={{ borderColor: 'var(--ds-success)', color: 'var(--ds-success)', borderRadius: 4 }}
                    onClick={async () => {
                      const rawId = (selectedBook.id || selectedBook.book_id || '').replace(/^fanqie_/, '');
                      const isExternal = /^(qidian|faloo|jjwxc|yanyan|qimao)_[A-Za-z0-9_-]+$/.test(rawId);
                      if (!isExternal && rawId.length < 10) {
                        message.warning('该书籍缺少有效的平台ID，无法下载');
                        return;
                      }
                      try {
                        await downloadWithProgress(rawId, selectedBook.name, selectedBook.author, selectedBook.description);
                        message.success(`已启动下载：《${selectedBook.name}》，请在下载管理中查看进度`);
                      } catch {
                        showGuidance('下载启动失败，请稍后重试');
                      }
                    }}
                  >
                    下载全本
                  </Button>
                </div>
                {selectedBook.description && (
                  <div style={{
                    marginTop: 8, padding: '10px 14px',
                    background: 'var(--ds-surface-hover)',
                    borderRadius: 8,
                    border: `1px solid var(--ds-border)`,
                  }}>
                    <div style={{ fontSize: 12, fontWeight: 600, color: styles.accent, marginBottom: 4 }}>
                      作品简介
                    </div>
                    <Text style={{ fontSize: 13, color: styles.textSecondary, lineHeight: 1.6, display: 'block', whiteSpace: 'pre-wrap' }}>
                      {selectedBook.description}
                    </Text>
                  </div>
                )}
                {Array.isArray(selectedBook?.historyRanks) && selectedBook.historyRanks.length >= 2 && (
                  <div style={{
                    marginTop: 8,
                    padding: '10px 14px',
                    background: 'var(--ds-bg-subtle)',
                    borderRadius: 8,
                    border: '1px solid var(--ds-border)',
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
                      <div style={{ fontSize: 12, fontWeight: 700, color: styles.textPrimary, display: 'flex', alignItems: 'center', gap: 6 }}>
                        <span>📈</span>
                        <span>排位轨迹（{selectedBook.historyRanks.length} 次快照）</span>
                      </div>
                      {selectedBook?.momentumLabel && (
                        <Tag color="cyan" style={{ margin: 0, fontSize: 10, borderRadius: 6 }}>
                          {selectedBook.momentumLabel}{selectedBook.momentumScore ? ` · 动量指数: ${selectedBook.momentumScore}%` : ''}
                        </Tag>
                      )}
                    </div>
                    <div>
                      {renderRankTrendSparkline(selectedBook.historyRanks, 360, 42)}
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: styles.textSecondary, marginTop: 4 }}>
                        <span>起点 (#{selectedBook.historyRanks[0]})</span>
                        <span style={{ color: 'var(--ds-warning)', fontWeight: 700 }}>当前 (#{selectedBook.rank || 1})</span>
                      </div>
                    </div>
                  </div>
                )}
              </Space>
            </Col>
          </Row>
        </div>

        {/* 原生 AI 创作仿写与拆书工具区（全量保留，紧凑排版） */}
        <div style={{
          padding: '14px 24px',
          background: styles.cardBg,
          borderBottom: `1px solid ${styles.modalBorder}`,
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, fontWeight: 700, color: styles.textPrimary }}>
              <RobotOutlined style={{ color: 'var(--ds-success)' }} />
              <span>AI 创作仿写与拆书（全量保留原生功能）</span>
            </div>
            {/* 深度档位 + 开始拆书 */}
            <Space size={8}>
              <Select
                size="small"
                value={depthMode}
                onChange={(v) => setDepthMode(v)}
                disabled={bookAnalysisLoading}
                options={DECONSTRUCT_DEPTHS.map((d) => ({ value: d.key, label: d.label }))}
                style={{ width: 175 }}
              />
              <Button
                type="primary"
                size="small"
                icon={<ThunderboltOutlined />}
                loading={bookAnalysisLoading}
                style={{ background: 'var(--ds-success)', borderColor: 'var(--ds-success)', fontWeight: 600 }}
                onClick={() => void handleAiBookAnalysis(selectedBook)}
              >
                ⚡ 开始拆书
              </Button>
            </Space>
          </div>

          {/* 4 大原生 AI 仿写按钮组 */}
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <Button
              size="small"
              type={imitateType === 'title' ? 'primary' : 'default'}
              icon={<span>📄</span>}
              loading={imitateType === 'title' && imitateLoading}
              onClick={() => void handleImitate('title')}
              style={{ borderRadius: 6 }}
            >
              AI 标题仿写
            </Button>
            <Button
              size="small"
              type={imitateType === 'intro' ? 'primary' : 'default'}
              icon={<span>📋</span>}
              loading={imitateType === 'intro' && imitateLoading}
              onClick={() => void handleImitate('intro')}
              style={{ borderRadius: 6 }}
            >
              AI 简介仿写
            </Button>
            <Button
              size="small"
              type={imitateType === 'brainstorm' ? 'primary' : 'default'}
              icon={<span>💡</span>}
              loading={imitateType === 'brainstorm' && imitateLoading}
              onClick={() => void handleImitate('brainstorm')}
              style={{ borderRadius: 6 }}
            >
              AI 核心脑洞
            </Button>
            <div style={{ display: 'inline-block' }}>
              <BookCoverPrompt
                book={{
                  name: selectedBook.name,
                  author: selectedBook.author,
                  description: selectedBook.description,
                  tags: selectedBook.tags,
                  category: selectedBook.category,
                  platform: selectedPlatformId || 'fanqie',
                  coverUrl: selectedBook.coverUrl,
                }}
              />
            </div>
          </div>

          {/* 仿写结果展示与一键完整书名立项孵化 */}
          {imitateContent && (
            <div style={{
              background: 'var(--ds-bg-subtle)',
              borderRadius: 8,
              padding: '12px 16px',
              border: `1px solid ${styles.modalBorder}`,
            }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--ds-accent)' }}>
                  {imitateType === 'title' ? '📄 AI 爆款标题推荐' : imitateType === 'intro' ? '📋 AI 爆款简介生成' : '💡 AI 核心脑洞拆解'}
                </span>
                <Space size={8}>
                  <Button
                    size="small"
                    icon={<CopyOutlined />}
                    onClick={() => {
                      navigator.clipboard.writeText(imitateContent);
                      message.success('已复制到剪贴板');
                    }}
                  >
                    复制
                  </Button>
                  <Button
                    size="small"
                    type="primary"
                    style={{ background: isDark ? 'linear-gradient(135deg, var(--ds-warning) 0%, var(--ds-accent) 100%)' : 'var(--ds-accent)', borderColor: isDark ? 'var(--ds-warning)' : 'var(--ds-accent)' }}
                    onClick={async () => {
                      const fullTitle = selectedBook.name.trim();
                      try {
                        const project = await createProject();
                        await updateProject(project.project_id, {
                          project_name: fullTitle,
                          blueprint: {
                            title: fullTitle,
                            author: selectedBook.author || '',
                            intro: selectedBook.description || '',
                            one_liner: selectedBook.description ? selectedBook.description.slice(0, 100) : '',
                            core_genres: selectedBook.category ? [selectedBook.category] : [],
                            key_tags: selectedBook.tags || [],
                          },
                        });
                        const appended = await appendSourceCards(project.project_id, [{
                          id: `card_imitate_${Date.now()}`,
                          title: fullTitle,
                          summary: imitateContent,
                          tags: selectedBook.tags || [],
                          type: 'inspiration',
                        }]);
                        if (!appended.ok) throw new Error(appended.reason || '素材卡未写入项目');
                        message.success(`已携带仿写灵感完整立项至孵化中心`);
                        navigate(`/incubate?project_id=${project.project_id}`);
                      } catch (e: any) {
                        message.error(`立项失败: ${e?.message || '未知错误'}`);
                      }
                    }}
                  >
                    ⚡ 基于此立项孵化
                  </Button>
                </Space>
              </div>
              <div className="markdown-body" style={{ fontSize: 12.5, lineHeight: 1.6, color: styles.textPrimary }}>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{imitateContent}</ReactMarkdown>
              </div>
            </div>
          )}
        </div>

        {/* 分析结果 */}
        <div style={{ padding: '16px 24px 24px' }}>
          {bookAnalysisLoading && (
            <div style={{ textAlign: 'center', padding: '40px 0', color: styles.textSecondary }}>
              <Spin size="large" />
              <div style={{ marginTop: 12 }}>
                {(() => {
                  const d = findDeconstructDepth(depthMode);
                  if (d.key === 'quick') return 'AI 正在拆书分析中（下载前 10 章免费正文 + L2 深度解构）…';
                  if (d.key === 'full') return '全本拆书中：通过书源下载全部章节（耗时可能很久）+ L2 深度解构…';
                  return `AI 正在拆书分析中（下载前 ${d.max} 章 + L2 深度解构，请保持页面打开）…`;
                })()}
              </div>
            </div>
          )}
          {!bookAnalysisLoading && bookAnalysis && (
            <div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginBottom: 8 }}>
                <DeconExportButton source={bookAnalysisRaw} />
                <Button
                  size="small"
                  type="primary"
                  onClick={async () => {
                    try {
                      const platform = selectedBook.platform || selectedPlatformId || 'fanqie';
                      const res = await createInspiration({
                        title: `拆书报告：《${selectedBook.name}》`,
                        source_type: 'book_analysis',
                        usage: 'fusion',
                        source_work: selectedBook.name,
                        external_id: `deconstruct:${platform}:${selectedBook.id || selectedBook.bookId || selectedBook.name}`,
                        user_note: String(bookAnalysis),
                      });
                      message.success(res.exists ? '该拆书报告已在灵感箱中' : '拆书报告已存入灵感箱');
                    } catch (e: any) {
                      message.error(`存入灵感箱失败：${e?.message || '请稍后重试'}`);
                    }
                  }}
                >
                  存拆书报告到灵感箱
                </Button>
              </div>
              <div className="markdown-body" style={{ color: styles.textPrimary, lineHeight: 1.8, fontSize: 14, padding: '8px 0', maxHeight: '50vh', overflow: 'auto' }}>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{bookAnalysis}</ReactMarkdown>
              </div>
            </div>
          )}
        </div>
      </Modal>
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10, minHeight: '100%' }}>
      {/* 孵化来源模式横幅（页面内 sticky，不遮挡壳体顶栏） */}
      {incubationProject && (
        <div style={{
          position: 'sticky', top: 0, zIndex: DS_Z.sticky,
          /* 帧率批：sticky 横幅去 backdrop blur（压在滚动列表上逐帧重绘），
             改不透明的同色混色，视觉等同 accent-soft 叠在卡面色上 */
          background: 'color-mix(in srgb, var(--ds-accent) 8%, var(--ds-surface))',
          border: '1px solid var(--ds-border)',
          borderRadius: 10,
          padding: '10px 16px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
          boxShadow: 'var(--ds-shadow-floating)',
        }}>
          <Space>
            <RiseOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
            <Text strong style={{ color: 'var(--ds-accent)' }}>AI 扫榜 · 孵化来源模式</Text>
            <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>
              {projectDisplayName(incubationProject)}
            </Tag>
            <Text type="secondary" style={{ fontSize: 12 }}>
              选中标对书籍后点击「加入孵化卡池」，素材将写入当前项目
            </Text>
          </Space>
          <Space>
            <Button
              size="small"
              type="primary"
              icon={<DatabaseOutlined />}
              loading={poolGenerating}
              onClick={handleAddToIncubationPool}
              style={{ background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
            >
              加入孵化卡池
            </Button>
            <Button size="small" onClick={handleReturnToIncubation}>
              完成扫榜并返回
            </Button>
          </Space>
        </div>
      )}
      {poolBlocked && (
        <Alert
          type="error"
          showIcon
          style={{ borderRadius: 10, marginTop: 8 }}
          message="扫榜未能生成：AI 或数据不可用（宁缺毋滥，不产出占位内容）"
          description={`${poolBlocked.msg || 'AI 服务暂不可用'}。${poolBlocked.suggestion ? `建议：${poolBlocked.suggestion}` : '建议：稍后点击「加入孵化卡池」重试，或前往「AI 工具箱 → 模型配置」检查默认模型已连接。'}`}
        />
      )}
      {/* 顶部工具条：页面级滚动吸顶固定悬浮；卡片式背景与「AI 扫榜」平台栏风格统一。
          滚动下滑时向上收起不遮挡内容；鼠标悬停或触碰顶缘细条时自动展开。 */}
      <div
        ref={toolRef}
        onMouseEnter={() => { mouseInTool.current = true; setToolVisible(true); }}
        onMouseLeave={() => { mouseInTool.current = false; }}
        style={{
          position: 'sticky', top: incubationProject ? 56 : 0, zIndex: DS_Z.sticky,
          background: styles.platformBarBg,
          borderRadius: 10,
          border: `1px solid ${styles.cardBorder}`,
          padding: '8px 12px',
          boxShadow: 'var(--ds-shadow-floating)',
          transform: incubationProject ? 'translateY(0)' : (toolVisible ? 'translateY(0)' : 'translateY(-112%)'),
          transition: 'transform 0.28s ease',
        }}
      >
      {/* 顶部触碰展开细条：工具条收起时，鼠标移到视口顶部边缘即可唤出 */}
      {!toolVisible && !incubationProject && (
        <div
          style={{
            position: 'fixed', top: 56, left: 0, right: 0, height: 14, zIndex: DS_Z.sticky,
          }}
          onMouseEnter={() => setToolVisible(true)}
        />
      )}
      {/* 顶栏：页面切换 + 标题 + 工具（搜索/模型/刷新）单行紧凑
          与 /market 的命令条同规格（48px、同背景/边框/圆角）：
          两页是同一功能的两个 tab，此前一页裸排 28px、一页带底 46px，视觉割裂 */}
      <div style={{
        display: 'flex', alignItems: 'flex-start', flexWrap: 'wrap',
        gap: '8px 16px',
      }}>
        {/* 左组「看什么」：模式 + 平台 + 榜单分类（分类原先独占第二行，现并入本组） */}
        <div role="group" aria-label="看什么" style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8, flex: '1 1 420px', minWidth: 0 }}>
          <Segmented
            value="ranking"
            size="small"
            onChange={(v) => { if (v === 'market') navigate('/market'); }}
            options={[
              { label: 'AI 扫榜', value: 'market' },
              { label: <span style={{ fontWeight: 600 }}>排行榜</span>, value: 'ranking' },
            ]}
          />
          {/* ===== 平台选择器（原地升级，不动骨架）===== */}
          <Select
            value={selectedPlatformId}
            size="small"
            style={{ minWidth: 160 }}
            popupMatchSelectWidth={200}
            onChange={(val) => {
              setSelectedPlatformId(val);
              try { localStorage.setItem(PLATFORM_KEY, val); } catch { /* ignore */ }
              const plat = SUPPORTED_PLATFORMS.find(p => p.id === val);
              if (plat) {
                const firstTab = Object.keys(plat.tabs)[0];
                setSelectedTab(firstTab);
                saveActiveTab(firstTab);
              }
              clearRankingCache();
            }}
            options={SUPPORTED_PLATFORMS.map(p => {
              const short = p.label.replace(/(小说|中文网|文学城|故事|短剧)$/g, '') || p.label;
              const full = p.id === 'zhihu_yanyan' ? '知乎盐言故事' : p.label;
              return {
                value: p.id,
                label: (
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                    <PlatformLogo platformId={p.id} size={18} fallbackMark={short.slice(0, 1)} />
                    <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>{full}</span>
                  </span>
                ),
              };
            })}
          />
          {selectedPlatformId === 'hongguo' && (
            <Button
              size="small"
              type={hongguoLoggedIn ? 'default' : 'primary'}
              onClick={() => setHongguoAuthOpen(true)}
            >
              {hongguoLoggedIn ? '✓ 短剧创作者已连接' : '连接短剧创作者账号'}
            </Button>
          )}
          <Segmented
            size="small"
            value={selectedTab}
            onChange={(v) => { setSelectedTab(v as string); saveActiveTab(v as string); }}
            options={Object.entries(RANKING_TABS || {}).map(([key, val]) => ({
              label: val.label,
              value: key,
            }))}
          />
        </div>
        {/* 右组主操作一行：趋势（主）+ 刷新；低频的更新时间收进「更多」。
            AI 解读只在 AI 扫榜页一处，本页主按钮是趋势。 */}
        <div
          role="group"
          aria-label="怎么分析"
          style={{
            display: 'flex', alignItems: 'center', flexWrap: 'nowrap', gap: 8,
            marginLeft: 'auto', paddingLeft: 16,
            borderLeft: '1px solid var(--ds-border)',
          }}
        >
          {/* 搜榜单 + 本页技能（2026-12-19 自顶栏移回页内）：顶栏只留标签+全局图标；
              搜索逻辑原样迁移（UnifiedSearchBar → 作品/作者检索弹窗），
              技能入口仍是全站唯一 SkillSettingButton，一页只挂这一处。 */}
          <UnifiedSearchBar />
          <SkillSettingButton featureKey="ranking" variant="header" />
          <Button
            size="small"
            type="primary"
            icon={<RobotOutlined />}
            onClick={openTrendTab}
          >
            趋势
          </Button>
          <Popover
            trigger="click"
            placement="bottomRight"
            arrow={false}
            content={(
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10, width: 220 }}>
                {/* 模型走全局默认/自适应，不在本页让用户选（2026-12-23 用户要求删） */}
                {lastUpdate && (
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    <ClockCircleOutlined style={{ marginRight: 4 }} />
                    榜单更新于 {lastUpdate}
                  </Text>
                )}
                {/* 批4B 类别4：原趋势链接与左上「AI 扫榜」同落 /market，重复入口删一处 */}
              </div>
            )}
          >
            <Button size="small" type="text" icon={<EllipsisOutlined />} aria-label="更多分析设置">
              更多
            </Button>
          </Popover>
          {/* T-239：排行榜页也显示同步进度（数据从 /ranking/sync/progress 来，同步中才有） */}
          <SyncProgressPanel compact />
          {(books.length > 0 || loading) && (
            <Tooltip title="刷新当前榜单">
              <Button
                type="text"
                size="small"
                icon={<ReloadOutlined spin={loading} />}
                onClick={() => fetchBooks(true)}
                aria-label="刷新排行榜数据"
              />
            </Tooltip>
          )}
        </div>
      </div>
      </div>

      {/* 红果信号源 + 灵感篮：只在红果平台挂在列表上方，不动其它平台骨架 */}
      {selectedPlatformId === 'hongguo' && (
        <HongguoSignalPanel />
      )}

      {selectedPlatformId !== 'hongguo' && staleNotice && books.length > 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="榜单快照已过期"
          description={staleNotice}
          action={(
            <Button size="small" onClick={() => fetchBooks(true)}>
              立即同步
            </Button>
          )}
        />
      )}

      {/* 书籍排行榜列表（从上往下垂直排列）。
          P0-4 补完：真空态不再套大白卡，紧凑空态直接贴画布、高度随内容收；
          加载骨架与有数据列表仍在卡内（轮廓与真实列表一致）。 */}
      {/* 红果是短剧榜：只展示上方剧集信号面板，不再混排小说书籍列表 */}
      {selectedPlatformId !== 'hongguo' && (books.length === 0 && !loading ? (
        <EmptyState
          className="ds-empty-state-fill"
          icon="trending"
          title={isSyncRunning ? '数据同步中，请稍候…' : '这个榜还没有数据'}
          description={isSyncRunning ? undefined : (emptyHint || '同步一次榜单后，这里就会列出在榜作品。')}
          action={isSyncRunning ? undefined : (
            <Button type="primary" icon={<ReloadOutlined />} onClick={() => fetchBooks(true)}>
              同步榜单
            </Button>
          )}
        />
      ) : books.length === 0 && loading ? (
        <LoadingSkeleton variant="list" thumb count={3} />
      ) : (
      <Card
        style={{ borderRadius: 10, background: styles.cardBg, overflow: 'hidden' }}
        styles={{ body: { padding: 0 } }}
      >
        <Spin spinning={loading && books.length > 0}>
          {(
            <div style={{ display: 'flex', flexDirection: 'column' }}>
              {/* 统计概览 - 随榜单一起滚动 */}
              {books.length > 0 && (
                <div style={{
                  padding: '12px 16px',
                  borderBottom: `1px solid var(--ds-border)`,
                  background: 'var(--ds-canvas)',
                  flexShrink: 0,
                }}>
                  <Row gutter={12}>
                    <Col span={6}>
                      <Statistic
                        title="榜单书籍"
                        value={totalCount}
                        suffix={`（已加载 ${books.length}）`}
                        prefix={<BookOutlined />}
                        styles={{ content: { fontSize: 20 } }}
                      />
                    </Col>
                    <Col span={6}>
                      <Statistic
                        title="最高热度"
                        value={unavailableNumber(books[0]?.heat)}
                        prefix={<FireOutlined />}
                        styles={{ content: { fontSize: 20, color: 'var(--ds-error)' } }}
                      />
                    </Col>
                    <Col span={6}>
                      <Statistic
                        title="平均收藏"
                        value={unavailableNumber(rankingStats.avgCollection)}
                        prefix={<StarOutlined />}
                        styles={{ content: { fontSize: 20, color: 'var(--ds-warning)' } }}
                      />
                    </Col>
                    <Col span={6}>
                      <Statistic
                        title="连载占比"
                        value={rankingStats.serialRatio}
                        suffix="%"
                        prefix={<ThunderboltOutlined />}
                        styles={{ content: { fontSize: 20, color: 'var(--ds-success)' } }}
                      />
                    </Col>
                  </Row>
                </div>
              )}

              {/* 书籍列表：窗口化渲染，只挂载可见行 ± 缓冲（RankingList 隔离滚动状态） */}
              <RankingList
                books={books}
                isDark={isDark}
                platformId={selectedPlatformId}
                actions={rowActions}
              />
            {/* 加载更多按钮 */}
            {books.length < totalCount && (
              <div style={{ textAlign: 'center', padding: '20px 0' }}>
                <Button
                  type="default"
                  icon={<ReloadOutlined spin={loadingMore} />}
                  loading={loadingMore}
                  onClick={loadMore}
                  style={{
                    borderRadius: 20,
                    padding: '8px 32px',
                    height: 36,
                    borderColor: styles.accent,
                    color: styles.accent,
                  }}
                >
                  {loadingMore ? '加载中...' : `加载更多（还有 ${totalCount - books.length} 本）`}
                </Button>
              </div>
            )}
            </div>
          )}
        </Spin>
      </Card>
      ))}





      {/* AI拆书弹窗 */}
      {renderBookModal()}

      {/* AI 提示词统一配置弹窗 */}


      {/* 右下角「回到顶部」按钮（滚动较深时显示，置于悬浮球上方避免重叠） */}
      {showBackTop && (
        <div
          onClick={scrollPageToTop}
          title="回到顶部"
          aria-label="回到顶部"
          style={{
            position: 'fixed',
            right: 24,
            bottom: 92,
            width: 38,
            height: 38,
            borderRadius: '50%',
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-surface)',
            color: 'var(--ds-text-primary)',
            boxShadow: 'var(--ds-shadow-floating)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            cursor: 'pointer',
            zIndex: DS_Z.fab,
            fontSize: 16,
            lineHeight: 1,
            opacity: 0.92,
          }}
        >
          ↑
        </div>
      )}

      {/* 红果短剧（短剧创作者中心 shortdramas.com）官方登录弹窗 */}
      <HongguoAuthModal
        open={hongguoAuthOpen}
        onClose={() => setHongguoAuthOpen(false)}
        onStatusChange={(loggedIn) => {
          setHongguoLoggedIn(loggedIn);
          if (loggedIn) {
            clearRankingCache();
            void fetchBooks(true);
          }
        }}
      />
    </div>
  );
}
