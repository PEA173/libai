import { EmptyState } from '@/design-system/feedback';
import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { openBookReadTab } from '@/utils/openBookReadTab';
import { bookCoverSrc } from '@/utils/cover';
import { PlatformLogo } from '@/components/ranking/PlatformLogo';
import { useDownloadStore } from '../../stores/useNovelDownloadStore';
import { usePageCapability } from '../../hooks/usePageCapability';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
dayjs.locale('zh-cn');
import {
  Typography,
  Card,
  Row,
  Col,
  Tag,
  Input,
  Button,
  Space,
  Modal,
  Divider,
  Tooltip,
  Spin,
  Segmented,
  Alert,
  Select,
  Switch,
  message,
  Avatar,
  Checkbox,
  Popover,
} from 'antd';
import { showGuidance } from '../../utils/guidance';
import { DECONSTRUCT_DEPTHS, findDeconstructDepth, loadDeconstructDepthKey, saveDeconstructDepthKey } from '../../constants/deconstructDepth';
import {
  SearchOutlined,
  RobotOutlined,
  BookOutlined,
  UserOutlined,
  EyeOutlined,
  ReadOutlined,
  RightOutlined,
  LeftOutlined,
  CopyOutlined,
  FileTextOutlined,
  ThunderboltOutlined,
  BulbOutlined,
  ClockCircleOutlined,
  ReloadOutlined,
  SettingOutlined,
  FireOutlined,
  ExperimentOutlined,
  DownloadOutlined,
  PictureOutlined,
  DeleteOutlined,
  LoginOutlined,
} from '@ant-design/icons';
import {
  getFanqieSearchHistory,
  addFanqieSearchHistory,
  removeFanqieSearchHistory,
  clearFanqieSearchHistory,
} from '../../utils/fanqieSearchHistory';
import { useSettingsStore, switchAndWakeModel } from '../../stores/useSettingsStore';
import { useRankingStore } from '../../stores/useRankingStore';
import { useInspirationBoxStore } from '../../stores/useInspirationBoxStore';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { aiChat } from '@/api/ai';
import { deconstructFull } from '@/api/inspiration';
import { coverageReportMarkdown } from '@/utils/deconstructReport';
import { createInspiration } from '@/api/inspirationBox';
import { downloadWithProgress } from '@/api/downloader';
import { client, clientV1 } from '@/api/client';
import { getCoverPrompt, clearRankingCache, type CoverPromptResult } from '../../services/rankingApi';
import type { RankedBook } from '../../stores/useRankingStore';
import { ensureModelReady, withTimeout } from '../../lib/modelReadyGuard';
import HongguoAuthModal from '../../components/ranking/HongguoAuthModal';
import { getScrollContainer } from '../../lib/scroll';
import { KeepAlive } from 'react-activation';
import CreationTrendPanel from '../../components/ranking/CreationTrendPanel';
import TopicHotspotRadarPanel from '../../components/ranking/TopicHotspotRadarPanel';
import { openWorkspaceTab } from '@/utils/openWorkspaceTab';
import { useIncubationStore } from '../../stores/useIncubationStore';
import { useGlobalAIAssistantStore } from '../../stores/useGlobalAIAssistantStore';
import { buildTopicProjectPatch, buildTopicSeedPrompt, buildTopicSourceCard } from './topicIncubation';
import SyncProgressPanel from '../../components/ranking/SyncProgressPanel';
import SyncOutcomeNotice from '../../components/ranking/SyncOutcomeNotice';
import { resolveNextSyncAt, formatNextSyncLabel, judgeSyncNotice, describeSyncFinish } from '../../components/ranking/syncProgressModel';
import { useRankingSyncStatus } from '../../components/ranking/useRankingSyncStatus';
import { startRankingSyncWatch } from '../../components/ranking/rankingSyncWatch';
import type { SyncProgressPoller } from '../../components/ranking/syncProgressPoller';
import { SYNC_NEVER_RUN_HINT, SYNC_UPDATING_AFTER } from '../../design-system/copy/plainCopy';
import { UnifiedSearchBar } from '../../components/UnifiedSearchBar';
import SkillSettingButton from '../../components/skill/SkillSettingButton';

const { Title, Text } = Typography;
const { Search } = Input;

// ===== 主题感知样式 =====
function getStyles(_isDark?: boolean) {
  return {
    container: { padding: '16px 24px', minHeight: '100%', background: 'var(--ds-canvas)', width: '100%', boxSizing: 'border-box' as const },
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
    textTertiary: 'var(--ds-text-tertiary)',
    cardBg: 'var(--ds-surface)',
    cardBorder: 'var(--ds-border)',
    tagBg: 'var(--ds-surface-hover)',
    tagBorder: 'var(--ds-border)',
    hoverBg: 'var(--ds-surface-hover)',
    divider: 'var(--ds-border)',
    modalBg: 'var(--ds-canvas)',
    modalBorder: 'var(--ds-border)',
    /* 批3 旧色收敛：市场页主色回归全站 accent，success 只表状态 */
    accent: 'var(--ds-accent)',
    accentHover: 'var(--ds-accent)',
    platformBarBg: 'var(--ds-surface)',
  };
}

// ===== 排名徽章颜色 =====
function getRankColor(rank: number) {
  if (rank === 1) return 'var(--ds-error)';
  if (rank === 2) return 'var(--ds-warning)';
  if (rank === 3) return 'var(--ds-accent)';
  if (rank <= 5) return 'var(--ds-info)';
  if (rank <= 10) return 'var(--ds-accent)';
  return 'var(--ds-text-secondary)';
}



// ===== 封面颜色生成 =====
function getCoverGradient(rank: number, isDark = true) {
  const gradients = isDark ? [
    'linear-gradient(135deg, var(--ds-accent) 0%, var(--ds-accent-soft) 100%)',
    'linear-gradient(135deg, var(--ds-error-soft) 0%, var(--ds-error) 100%)',
    'linear-gradient(135deg, var(--ds-info) 0%, var(--ds-info-soft) 100%)',
    'linear-gradient(135deg, var(--ds-success) 0%, var(--ds-success-soft) 100%)',
    'linear-gradient(135deg, var(--ds-warning-soft) 0%, var(--ds-warning) 100%)',
    'linear-gradient(135deg, var(--ds-accent-soft) 0%, var(--ds-accent) 100%)',
    'linear-gradient(135deg, var(--ds-warning) 0%, var(--ds-accent) 100%)',
    'linear-gradient(135deg, var(--ds-info-soft) 0%, var(--ds-accent-soft) 100%)',
  ] : [
    'linear-gradient(145deg, var(--ds-accent-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-error-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-info-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-success-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-warning-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-accent-soft) 0%, var(--ds-surface) 100%)',
    'linear-gradient(145deg, var(--ds-brand-pear-soft) 0%, var(--ds-canvas-secondary) 100%)',
    'linear-gradient(145deg, var(--ds-info-soft) 0%, var(--ds-surface) 100%)',
  ];
  return gradients[(rank - 1) % gradients.length];
}

// ===== 书籍热度徽章（T-096：相对门槛，不再写死 10 万/50 万）=====
// 口径：以「本次榜单」的在读数分布为准——排在前 5% → 爆款，前 20% → 热门，
// 剩下的不发徽章（只显示在读人数）。
// 为什么不用绝对值：写死的 10 万/50 万在 30 本的榜单里几乎没人达标（全员无徽章），
// 换成另一条量级的榜单又会全员爆款；相对口径只陈述"这本书在本次榜单里排哪个位置"，
// 不额外编造绝对热度，也不会跨榜漂移。
// 另外删掉了那个"低于门槛"的负面标签：给 5 万在读的书打负面标签，与"热度≠作者实力"
// 的说明自相矛盾，而且那不是陈述事实，是下判断——低于门槛就是没有徽章、只显示在读人数。
export const HEAT_TOP_RATIO = 0.05;   // 前 5% → 爆款
export const HEAT_SECOND_RATIO = 0.2; // 前 20% → 热门

export interface HeatCutoffs {
  /** 爆款门槛：本次榜单降序第 ceil(N×5%) 位的在读人数 */
  hit: number;
  /** 热门门槛：本次榜单降序第 ceil(N×20%) 位的在读人数 */
  hot: number;
}

/** 由本次榜单的在读数算出两级门槛；没有有效读数就返回 null（= 不发任何徽章）。
 *  按"值"而不是按"位置"切：同分的书拿同一个徽章，不会出现同分一个爆款一个没徽章。 */
export function buildHeatCutoffs(readCounts: number[]): HeatCutoffs | null {
  const sorted = (readCounts || [])
    .filter((n) => Number.isFinite(n) && n > 0)
    .sort((a, b) => b - a);
  if (sorted.length === 0) return null;
  const at = (ratio: number) => sorted[Math.max(1, Math.ceil(sorted.length * ratio)) - 1];
  return { hit: at(HEAT_TOP_RATIO), hot: at(HEAT_SECOND_RATIO) };
}

/* ===== T-225：分类缺失就说"未标注分类"，不许写成一个具体分类 =====
 * 老写法用「|| 兜底」把"没取到分类"写成了「未知」这个字面分类（形如 book.category 或「未知」），
 * 它会流进 AI 提示词（分类：未知）与拆书请求体，等于告诉模型一个不存在的题材。
 * 口径：缺失就保持空（请求体里空着），提示词侧统一按「未标注分类」处理。
 */
export const CATEGORY_UNLABELED = '未标注分类';

/** 提示词里那一行分类：有就写真的，没有就说"未标注分类"，绝不编一个。 */
export function categoryForPrompt(category?: string | null): string {
  const text = String(category ?? '').trim();
  return text || CATEGORY_UNLABELED;
}

/** 拆书请求体（deconstructFull 的入参）：分类缺失就空着，不拿当前筛选分类冒充这本书的分类。 */
export function toDeconstructBook(book: RankedBook, gender: string) {
  return {
    book_id: (book as any).bookId || book.id || '',
    name: (book as any).title || book.name || '',
    author: book.author || '',
    category: book.category || '',
    gender,
    platform: book.platform || 'fanqie',
    heat: book.readCount || 0,
    cover_url: book.coverUrl || '',
    description: book.description || (book as any).intro || '',
  };
}

const HEAT_TOP_PERCENT = Math.round(HEAT_TOP_RATIO * 100);
const HEAT_SECOND_PERCENT = Math.round(HEAT_SECOND_RATIO * 100);

/** 单本在读 → 热度徽章。读数为 0（平台没回传）不发徽章，低于热门门槛也不发徽章。 */
export function getBookHeatBadge(
  readCount: number,
  cutoffs: HeatCutoffs | null,
): { text: string; color: string; tip: string } | null {
  if (!cutoffs || !readCount || readCount <= 0) return null;
  if (readCount >= cutoffs.hit) {
    return {
      text: '爆款',
      color: 'var(--ds-error)',
      tip: `在读人数在本次榜单里排前 ${HEAT_TOP_PERCENT}%（只说明这本书的热度，不是作者实力）`,
    };
  }
  if (readCount >= cutoffs.hot) {
    return {
      text: '热门',
      color: 'var(--ds-warning)',
      tip: `在读人数在本次榜单里排前 ${HEAT_SECOND_PERCENT}%（只说明这本书的热度，不是作者实力）`,
    };
  }
  return null;
}

// ===== 数据源标识 =====
/**
 * T-107：平台只留真采集的番茄，不再提供平台下拉（能用的才展示：一个选项的下拉
 * 是死控件）。名字取自 store 的 platforms，加回来的平台会直接渲染出来 → 测试可拦。
 */
const PLATFORM_BADGE_META: Record<string, { short: string; full: string; mark: string; bg: string; fg: string }> = {
  fanqie: { short: '番茄', full: '番茄小说', mark: '番', bg: 'var(--ds-warning)', fg: 'var(--ds-text-inverse)' },
  qimao: { short: '七猫', full: '七猫中文网', mark: '猫', bg: 'var(--ds-warning-hover, var(--ds-warning))', fg: 'var(--ds-text-inverse)' },
  qidian: { short: '起点', full: '起点中文网', mark: '起', bg: 'var(--ds-error)', fg: 'var(--ds-text-inverse)' },
  faloo: { short: '飞卢', full: '飞卢小说', mark: '飞', bg: 'var(--ds-success)', fg: 'var(--ds-text-inverse)' },
  jjwxc: { short: '晋江', full: '晋江文学城', mark: '晋', bg: 'var(--ds-success)', fg: 'var(--ds-text-inverse)' },
  zhihu_yanyan: { short: '盐言', full: '知乎盐言故事', mark: '盐', bg: 'var(--ds-error)', fg: 'var(--ds-text-inverse)' },
  hongguo: { short: '红果', full: '红果短剧', mark: '果', bg: 'var(--ds-error)', fg: 'var(--ds-text-inverse)' },
};

function renderPlatformOption(id: string, fallbackName: string) {
  const meta = PLATFORM_BADGE_META[id] || {
    short: fallbackName.slice(0, 2),
    full: fallbackName,
    mark: fallbackName.slice(0, 1),
    bg: 'var(--ds-accent)',
    fg: 'var(--ds-text-inverse)',
  };
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, width: '100%' }}>
      <PlatformLogo platformId={id} size={18} fallbackMark={meta.mark} />
      <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
        {meta.full}
      </span>
    </span>
  );
}

export function PlatformSourceBar() {
  const platforms = useRankingStore((s) => s.platforms);
  const selectedPlatform = useRankingStore((s) => s.selectedPlatform);
  const setSelectedPlatform = useRankingStore((s) => s.setSelectedPlatform);
  return (
    <Select
      size="small"
      value={selectedPlatform || (platforms[0]?.id || 'fanqie')}
      onChange={(v) => setSelectedPlatform && setSelectedPlatform(v)}
      style={{ minWidth: 168 }}
      popupMatchSelectWidth={200}
      options={platforms.map((p) => ({
        label: renderPlatformOption(p.id, p.name),
        value: p.id,
      }))}
    />
  );
}

export default function MarketRadar() {
  // 主题
  const { theme: currentTheme, models, currentModelId, fetchModels } = useSettingsStore();
  const isDark = currentTheme === 'dark';
  const styles = getStyles(isDark);
  const saveRankingBook = useInspirationBoxStore((s) => s.saveRankingBook);
  const navigate = useNavigate();
  const createProject = useIncubationStore((s) => s.createProject);
  const updateProject = useIncubationStore((s) => s.updateProject);
  const appendSourceCards = useIncubationStore((s) => s.appendSourceCards);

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

  // 数字格式化：>=1亿 显示 "X.XX亿"，>=1万 显示 "X万"
  const formatNumber = (n: number) => {
    if (!n || n <= 0) return '0';
    if (n >= 100000000) {
      const val = (n / 100000000).toFixed(2);
      return val.replace(/\.?0+$/, '') + '亿';
    }
    if (n >= 10000) return (n / 10000).toFixed(0) + '万';
    return String(n);
  };

  // 作者实力段位 → 徽章样式（对齐后端 weight_to_tier 输出）
  const TIER_COLORS: Record<string, string> = {
    '白金大神': 'var(--ds-accent)',
    '头部作者': 'var(--ds-error)',
    '实力作者': 'var(--ds-warning)',
    '潜力作者': 'var(--ds-info)',
    '新锐作者': 'var(--ds-success)',
  };
  const getTierBadge = (tier?: string): { text: string; color: string } | null => {
    if (!tier) return null;
    const short = tier.replace('作者', '').replace('大神', '');
    return { text: short || tier, color: TIER_COLORS[tier] || 'var(--ds-success)' };
  };
  // 单本在读热度 → 书籍热度徽章：判定逻辑在模块级 getBookHeatBadge（相对门槛），
  // 门槛由本次榜单的在读数分布在下面算出来。
  // 在读人数显示：0 是"平台没回传"，不是"零个人读"（实测修复前有 2222 本 heat=0）
  const formatReadCount = (readCount?: number | null): string =>
    (readCount && readCount > 0) ? formatNumber(readCount) : '未取到';

  // 本地状态
  const [searchText, setSearchText] = useState('');
  const [onlyDarkHorse, setOnlyDarkHorse] = useState(false);
  const [currentPage, setCurrentPage] = useState(1);
  // 搜索抽屉状态 + 搜索历史记录
  const [searchDrawerOpen, setSearchDrawerOpen] = useState(false);
  const [searchHistory, setSearchHistory] = useState<string[]>(() => getFanqieSearchHistory());
  // 红果短剧创作者中心官方登录（选中红果平台时给出入口）
  const [hongguoLoggedIn, setHongguoLoggedIn] = useState(false);
  const [hongguoAuthOpen, setHongguoAuthOpen] = useState(false);

  // 打开独立「AI 解读」工作区标签页（带入当前平台/榜单/分类上下文）
  const openInsightTab = () => {
    const isShortChannel =
      selectedPlatform === 'fanqie'
      && (currentChannelData?.rankType === '短故事' || currentChannelData?.gender === 'short');
    const rankType =
      selectedPlatform === 'fanqie'
        ? (isShortChannel ? '短故事' : (currentChannelData?.rankType === 'new' ? '新书榜' : '阅读榜'))
        : (currentChannelData?.rankType || currentChannelData?.name || '月票榜');
    const gender = isShortChannel
      ? 'short'
      : String((currentChannelData as any)?.key || currentChannelData?.gender || 'male');
    const category = selectedSubCategory === '全部分类' ? '' : selectedSubCategory;
    const qs = new URLSearchParams({
      platform: selectedPlatform || 'fanqie',
      rankType,
      gender,
      category,
    });
    openWorkspaceTab(navigate, `/ranking/insight?${qs.toString()}`, 'AI 解读', 'page:/ranking/insight');
  };
  // 预测训练状态
  const [bookModalOpen, setBookModalOpen] = useState(false);
  const [selectedBook, setSelectedBook] = useState<RankedBook | null>(null);
  const [depthMode, setDepthModeState] = useState(() => loadDeconstructDepthKey());
  const setDepthMode = (v: string) => { setDepthModeState(v); saveDeconstructDepthKey(v); };
  const [bookAnalysis, setBookAnalysis] = useState<string | null>(null);
  const [bookAnalysisMode, setBookAnalysisMode] = useState<'all' | 'title' | 'intro' | 'brain'>('all');
  const [bookAnalysisLoading, setBookAnalysisLoading] = useState(false);
  // 书籍详情 → AI 封面词
  const [coverPrompt, setCoverPrompt] = useState<CoverPromptResult | null>(null);
  const [coverPromptText, setCoverPromptText] = useState('');
  const [coverPromptNegative, setCoverPromptNegative] = useState('');
  const [coverPromptLoading, setCoverPromptLoading] = useState(false);

  // 同步设置弹窗
  const [syncSettingsOpen, setSyncSettingsOpen] = useState(false);
  const [tempSyncFrequency, setTempSyncFrequency] = useState('daily');
  const [tempIsAutoSync, setTempIsAutoSync] = useState(false);

  // 多选作品状态
  const [selectedBookIds, setSelectedBookIds] = useState<Set<string>>(new Set());
  const [batchLoading, setBatchLoading] = useState(false);

  // 批3C：试读抽屉/官方详情弹窗兼容状态已删（恒 null/false/''，永不打开；阅读走独立标签页）。

  const handlePreviewRead = useCallback(
    async (bookId: string, bookName: string, _author?: string, _coverUrl?: string) => {
      const cleanId = (bookId || '').replace(/^fanqie_/, '');
      const isValidId =
        /^(qidian|faloo|jjwxc|qimao|yanyan|zhihu_yanyan)_[A-Za-z0-9_-]+$/.test(cleanId) || /^\d{10,}$/.test(cleanId);
      if (!cleanId || !isValidId) {
        message.warning('该书籍缺少有效的平台ID，已为你打开搜索页');
        window.open(`https://fanqienovel.com/search?query=${encodeURIComponent(bookName || '')}`, '_blank');
        return;
      }
      // 直接打开独立阅读标签页，不再先弹下载弹窗再点阅读
      setSelectedBook(null);
      openBookReadTab(navigate, { bookId: cleanId, title: bookName });
    },
    [message, navigate]
  );


  // 阅读量统计（实时从后端聚合）
  const [readerStats, setReaderStats] = useState<{ total: number; channels: { gender: string; rank_type: string; total_readers: number; book_count: number }[] }>({ total: 0, channels: [] });
  useEffect(() => {
    clientV1.get('/ranking/fanqie/reader-stats').then((res: any) => {
      const data = res?.data ?? res;
      if (data && typeof data.total === 'number') setReaderStats(data);
    }).catch(() => {});
  }, []);

  // AI 分析结果缓存（按 作品id 缓存，避免重复调用 AI 浪费 token）
  const bookAnalysisCacheRef = useRef<Record<string, { mode: 'all' | 'title' | 'intro' | 'brain'; content: string }>>({});
  const getBookCacheKey = (book: RankedBook) => String((book as any)?.id || book?.name || '');
  const getCachedBookAnalysis = (book: RankedBook) => bookAnalysisCacheRef.current[getBookCacheKey(book)];
  const cacheBookAnalysis = (book: RankedBook, mode: 'all' | 'title' | 'intro' | 'brain', content: string) => {
    const key = getBookCacheKey(book);
    if (key) bookAnalysisCacheRef.current[key] = { mode, content };
  };

  usePageCapability(
    '/market',
    'MarketRadar',
    'market',
    [
      { id: 'market.view_radar_data', description: '查看扫榜数据', type: 'query', permission: 'auto' },
      { id: 'market.refresh_data', description: '刷新数据', type: 'mutation', permission: 'auto' },
      { id: 'market.filter_ranking', description: '筛选排行', type: 'ui_control', permission: 'auto' },
      { id: 'market.view_detail', description: '查看详情', type: 'navigation', permission: 'auto' },
    ],
    () => []
  );

  // T-239：同步进度轮询（2s 一次，跑完即停；连点/多入口复用同一个，不重复发请求）
  const syncPollerRef = useRef<SyncProgressPoller | null>(null);
  // T-241：本轮（这次挂载后）用户点过同步吗 —— 只有"发起过"才有资格对结果下结论，
  // 否则 phase==='idle'（从没跑过）会被误判成"跑失败"。
  const [syncRequestedThisRound, setSyncRequestedThisRound] = useState(false);

  // Store
  const {
    platforms,
    rankedBooks,
    selectedPlatform,
    selectedChannel,
    selectedSubCategory,
    isLoading,
    dataAsOf,
    dataIsFresh,
    lastError,
    isAutoSync,
    syncFrequency,
    syncFrequencyOptions,
    isSyncRunning,
    nextSyncAt,
    lastFullSyncAt,
    lastSyncDurationSeconds,
    // V10 搜索状态隔离
    searchResults,
    searchLoading,
    searchBooks,
    authorMetadata,
    // V10 作者搜索
    authorSearchResults,
    authorSearchLoading,
    searchedAuthorInfo,
    searchAuthor,
    setSelectedChannel,
    setSelectedSubCategory,
    fetchRankingData,
    startAutoSync,
    stopAutoSync,
    fetchSyncConfig,
    updateSyncFrequency,
    triggerManualSync,
    fetchSyncProgress,
    syncProgress,
    lastSyncError,
  } = useRankingStore();

  // 红果平台：进来就查一次创作者中心登录态（决定按钮文案；登录后数据才同步得下来）
  useEffect(() => {
    if (selectedPlatform !== 'hongguo') return;
    let alive = true;
    client
      .get('/ranking/hongguo-auth/status', { headers: { 'X-Silent-Error': '1' } })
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
  }, [selectedPlatform]);

  // 「需要登录」是预期状态，不是加载失败：这类提示不挂红字
  const authRequiredHint =
    selectedPlatform === 'hongguo' && /登录|创作者|Cookie/i.test(String(lastError || ''));

  // 获取当前平台数据
  const currentPlatform = platforms.find(p => p.id === selectedPlatform) || platforms[0];
  const currentChannels = currentPlatform?.channels || [];

  // 获取当前频道的二级分类
  const currentChannelData = currentChannels.find(ch => ch.id === selectedChannel);
  const subCategories = currentChannelData?.subCategories || [];
  /* 展示顺序按热度：榜单按在读总数降序、分类按在读数降序（无统计时保持原序，
     不动共享频道数据本身，融合选书等其它消费方不受影响）。 */
  const channelHeat = (ch: (typeof currentChannels)[number]) => {
    const rankTypeMap: Record<string, string> = { read: '阅读榜', new: '新书榜' };
    const statRankType = ch.rankType === '短故事' ? '短故事' : rankTypeMap[ch.rankType];
    return readerStats.channels.find(
      (c) => c.gender === ch.gender && c.rank_type === statRankType,
    )?.total_readers ?? 0;
  };
  const displayChannels = [...currentChannels].sort((a, b) => channelHeat(b) - channelHeat(a));
  const displaySubCategories = [...subCategories].sort(
    (a, b) => (b.readerCount ?? -1) - (a.readerCount ?? -1),
  );

  // ===== V21.0: 分类自动进入 =====
  // 需求：进入 AI 扫榜页面必须自动进入一个分类；重启/切页后恢复用户上次所在分类。
  // store 的 onRehydrateStorage 已做「空/无效 → 首分类」回退，这里组件层兜底
  // （覆盖 hydration 完成前首帧、频道结构变化等 store 时序外的场景）。
  // 注：setSelectedSubCategory 内部已级联 fetchRankingData + fetchHistoricalReports，
  //     故此处仅修正选中状态，不重复发请求。
  useEffect(() => {
    if (!subCategories.length) return;
    const firstCategory = subCategories[0]?.name || '';
    // 当前分类为空，或不在当前频道子分类列表中 → 自动进入第一个分类
    if (!selectedSubCategory || !subCategories.some((c) => c.name === selectedSubCategory)) {
      setSelectedSubCategory(firstCategory);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedChannel, currentPlatform?.id]);

  // ===== 将 MicroNarrativeGenes 格式化为可读 Markdown =====
  const formatGenesAsMarkdown = (genes: any): string => {
    if (!genes) return '未获取到解构数据。';
    const lines: string[] = [];

    if (genes.persona) {
      lines.push('## 人设基因 (Persona)');
      lines.push(`- 核心欲望与恐惧: ${genes.persona.drive_and_fear || '-'}`);
      lines.push(`- 面具与矛盾: ${genes.persona.mask_and_contradiction || '-'}`);
      lines.push(`- 道德带宽: ${genes.persona.moral_bandwidth || '-'}`);
      lines.push(`- 社交引力: ${genes.persona.social_gravity || '-'}`);
      lines.push('');
    }

    if (genes.dialogue) {
      lines.push('## 对话基因 (Dialogue)');
      lines.push(`- 权力关系: ${genes.dialogue.power_dynamic || '-'}`);
      lines.push(`- 潜台词密度: ${genes.dialogue.subtext_density || '-'}`);
      lines.push(`- 语言风格: ${genes.dialogue.tone_token || '-'}`);
      lines.push('');
    }

    if (genes.emotion) {
      lines.push('## 情绪基因 (Emotion)');
      lines.push(`- 剥夺感节奏: ${genes.emotion.deprivation_pace || '-'}`);
      lines.push(`- 高潮触发: ${genes.emotion.climax_trigger || '-'}`);
      lines.push(`- 共情抓手: ${genes.emotion.empathy_hook || '-'}`);
      lines.push(`- 生理感受: ${genes.emotion.somatic_marker || '-'}`);
      lines.push('');
    }

    if (genes.action) {
      lines.push('## 动作基因 (Action)');
      lines.push(`- 动作密度: ${genes.action.action_density || '-'}`);
      lines.push(`- 物理硬度: ${genes.action.physics_hardness || '-'}`);
      lines.push(`- 肢体语言: ${genes.action.body_language_reflection || '-'}`);
      lines.push('');
    }

    if (genes.trope_tags && genes.trope_tags.length > 0) {
      lines.push('## 套路标签');
      lines.push(`- ${genes.trope_tags.map((t: any) => t.label || t).join(', ')}`);
      lines.push('');
    }

    return lines.join('\n') || '未获取到解构数据。';
  };

  void formatGenesAsMarkdown; // 保留：拆书 Markdown 渲染备用（V26.8 起走异步管线）
  // ===== AI拆书分析（仅用户主动点击"AI 一键拆书"时触发，使用全本解构） =====
  const handleAiBookAnalysis = async (book: RankedBook): Promise<boolean> => {
    // 前置守卫：模型未就绪直接 return，避免无意义 loading 转圈
    if (!ensureModelReady('AI 拆书解构')) return false;
    // V26.8: 走孵化中心异步管线——详情面板显示进度→完成后显示拆书报告；registerTask 自动展开下载管理
    setSelectedBook(book);
    setBookModalOpen(true);
    setBookAnalysisMode('all');
    setBookAnalysisLoading(true);
    setBookAnalysis(null);
    try {
      const bookId = (book as any).bookId || book.id || '';
      const gender = currentChannelData?.gender === 'short'
        ? 'short'
        : ((currentChannelData as any)?.key || currentChannelData?.gender || 'male');
      try { useDownloadStore.getState().registerTask(bookId, (book as any).title || book.name || ''); } catch { /* 忽略 */ }
      // V26.8: 使用弹窗内选择的拆书范围档位（选定后下载也仅下选定章节数）
      const depth = findDeconstructDepth(depthMode);
      // 批1B：sampleWindows 是第 9 个参数，原少传一位落进 chunkConcurrency，
      // 「长线抽样」档从题材雷达发起时根本不生效。
      const res = await deconstructFull([
        toDeconstructBook(book, gender),
      ], undefined /* 提示词统一由 skills/deconstruct_prompt 提供 */, depth.channel, depth.max, depth.timeout, undefined, undefined, undefined, depth.sampleWindows);

      // 只认本书结果，失败明说原因（原拿别本基因顶替 + 批量无条件报完成）
      const genes = res?.results?.[bookId];
      if (!genes) {
        setBookAnalysis(`拆书失败：${res?.errors?.[bookId] || '后端未返回本书拆解结果（正文残缺或模型无有效输出）'}`);
        return false;
      }
      const reportMd = coverageReportMarkdown(res?.coverage?.[bookId]);
      const content = formatGenesAsMarkdown(genes) + (reportMd ? `\n\n${reportMd}` : '');
      setBookAnalysis(content);
      cacheBookAnalysis(book, 'all', content);
      return true;
    } catch (e) {
      console.error('AI拆书分析失败:', e);
      setBookAnalysis('AI分析失败，请检查模型配置后重试。');
      return false;
    } finally {
      setBookAnalysisLoading(false);
    }
  };

  // ===== 展示书籍详情（不触发AI分析；若该作品已分析过则直接展示缓存结果） =====
  const showBookDetail = (book: RankedBook) => {
    setSelectedBook(book);
    setBookModalOpen(true);
    setBookAnalysisLoading(false);
    setCoverPrompt(null);
    setCoverPromptText('');
    setCoverPromptNegative('');
    const cached = getCachedBookAnalysis(book);
    if (cached) {
      setBookAnalysis(cached.content);
      setBookAnalysisMode(cached.mode);
    } else {
      setBookAnalysis(null);
      setBookAnalysisMode('all');
    }
  };

  const handleGenerateCoverPrompt = async (book: RankedBook) => {
    setCoverPromptLoading(true);
    try {
      const res = await getCoverPrompt({
        name: book.name,
        author: book.author,
        description: book.description,
        tags: book.tags,
        category: book.category,
        platform: book.platform,
      });
      if (!res?.success) {
        showGuidance(res?.prompt || '封面词生成失败，请重试');
        return;
      }
      setCoverPrompt(res);
      setCoverPromptText(res.prompt);
      setCoverPromptNegative(res.negative_prompt);
    } catch (e: any) {
      showGuidance(`封面词生成失败：${e?.message || '未知错误'}`);
    } finally {
      setCoverPromptLoading(false);
    }
  };

  const copyCoverPrompt = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      message.success(`${label}已复制`);
    } catch {
      showGuidance('复制失败，请手动选中文本');
    }
  };

  const openCoverStudio = (useReference = false) => {
    if (!coverPromptText.trim() && !(useReference && selectedBook?.coverUrl)) return;
    try {
      sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({
        prompt: coverPromptText,
        negative_prompt: coverPromptNegative,
        title: selectedBook?.name || '',
        author: selectedBook?.author || '',
        cover_url: selectedBook?.coverUrl || '',
        use_reference: useReference,
      }));
    } catch { /* sessionStorage 不可用时只复制 */ }
    if (coverPromptText.trim()) {
      void copyCoverPrompt(coverPromptText, '正向提示词');
    }
    navigate('/cover');
  };

  // ===== 书籍弹窗：AI 标题仿写 =====
  const handleAiTitleRewrite = async (book: RankedBook) => {
    // 前置守卫：模型未就绪直接 return，避免无意义 loading
    if (!ensureModelReady('AI 标题仿写')) return;
    setBookAnalysisMode('title');
    setBookAnalysisLoading(true);
    setBookAnalysis(null);
    try {
      const result = await withTimeout(
        aiChat([
          { role: 'system', content: '你是网文标题优化专家。根据原书名和简介，生成5个具有爆款潜力的替代标题。要求：1）吸引眼球但不低俗 2）体现核心卖点 3）符合番茄小说平台调性。直接输出5个标题，每行一个，不要编号。' },
          { role: 'user', content: `原书名：${book.name}\n作者：${book.author}\n简介：${book.description || '暂无简介'}\n分类：${categoryForPrompt(book.category)}\n热度（${book.heatLabel || '口径未知'}）：${book.readCount && book.readCount > 0 ? formatNumber(book.readCount) : '未取到（禁止臆造该数值）'}` },
        ]),
        60_000,
        'AI 标题仿写',
      );
      const content = result || '生成完成';
      setBookAnalysis(content);
      cacheBookAnalysis(book, 'title', content);
    } catch (e: any) {
      const msg = e?.message ? `失败：${e.message}` : 'AI分析失败，请检查模型配置后重试。';
      setBookAnalysis(msg);
      showGuidance(msg);
    } finally {
      setBookAnalysisLoading(false);
    }
  };
  
  // ===== 书籍弹窗：AI 简介仿写 =====
  const handleAiIntroRewrite = async (book: RankedBook) => {
    if (!ensureModelReady('AI 简介仿写')) return;
    setBookAnalysisMode('intro');
    setBookAnalysisLoading(true);
    setBookAnalysis(null);
    try {
      const result = await withTimeout(
        aiChat([
          { role: 'system', content: '你是网文简介优化专家。根据原简介和书名，重写一个更具吸引力的简介。要求：1）开头3秒抓住读者 2）设置悬念 3）突出金手指/核心卖点 4）150-300字。直接输出简介内容，不要加标题或解释。' },
          { role: 'user', content: `书名：${book.name}\n作者：${book.author}\n原简介：${book.description || '暂无简介'}\n分类：${categoryForPrompt(book.category)}` },
        ]),
        60_000,
        'AI 简介仿写',
      );
      const content = result || '生成完成';
      setBookAnalysis(content);
      cacheBookAnalysis(book, 'intro', content);
    } catch (e: any) {
      const msg = e?.message ? `失败：${e.message}` : 'AI分析失败，请检查模型配置后重试。';
      setBookAnalysis(msg);
      showGuidance(msg);
    } finally {
      setBookAnalysisLoading(false);
    }
  };
  
  // ===== 书籍弹窗：AI 脑洞仿写 =====
  const handleAiBrainRewrite = async (book: RankedBook) => {
    if (!ensureModelReady('AI 脑洞仿写')) return;
    setBookAnalysisMode('brain');
    setBookAnalysisLoading(true);
    setBookAnalysis(null);
    try {
      const result = await withTimeout(
        aiChat([
          { role: 'system', content: '你是网文创意策划专家。根据给定书籍信息，生成3个同类型但有差异化创新的脑洞方案。每个方案包含：1）What-If核心假设 2）金手指设计 3）人设核心 4）一句话简介。直接输出3个方案，用---分隔。' },
          { role: 'user', content: `参考书籍：${book.name}\n作者：${book.author}\n简介：${book.description || '暂无简介'}\n分类：${categoryForPrompt(book.category)}\n热度（${book.heatLabel || '口径未知'}）：${book.readCount && book.readCount > 0 ? formatNumber(book.readCount) : '未取到（禁止臆造该数值）'}\n\n请基于此书的类型和卖点，生成3个去同质化的创新脑洞。` },
        ]),
        60_000,
        'AI 脑洞仿写',
      );
      const content = result || '生成完成';
      setBookAnalysis(content);
      cacheBookAnalysis(book, 'brain', content);
    } catch (e: any) {
      const msg = e?.message ? `失败：${e.message}` : 'AI分析失败，请检查模型配置后重试。';
      setBookAnalysis(msg);
      showGuidance(msg);
    } finally {
      setBookAnalysisLoading(false);
    }
  };

  // ===== 多选：切换选中状态 =====
  const toggleBookSelection = (bookId: string) => {
    setSelectedBookIds(prev => {
      const next = new Set(prev);
      if (next.has(bookId)) {
        next.delete(bookId);
      } else {
        next.add(bookId);
      }
      return next;
    });
  };

  // ===== 多选：全选/取消全选 =====
  const toggleSelectAll = () => {
    if (selectedBookIds.size === authorSearchResults.length && authorSearchResults.length > 0) {
      setSelectedBookIds(new Set());
    } else {
      const allIds = new Set(
        authorSearchResults.map((b: any) => b.platform_book_id || '')
      );
      setSelectedBookIds(allIds);
    }
  };

  // ===== 批量拆书解构 =====
  const handleBatchDeconstruction = async () => {
    const selectedBooks = authorSearchResults.filter((b: any) =>
      selectedBookIds.has(b.platform_book_id || '')
    );
    if (selectedBooks.length === 0) return;
    setBatchLoading(true);
    let batchOk = 0;
    try {
      for (let i = 0; i < selectedBooks.length; i++) {
        const book = selectedBooks[i];
        const rankedBook: RankedBook = {
          id: book.platform_book_id || '',
          rank: i + 1,
          name: book.title || '',
          author: book.author || '',
          category: book.category || '',
          wordCount: book.word_count ? `${(book.word_count / 10000).toFixed(1)}万` : '0',
          status: (book.status === '完本' ? '已完结' : '连载中') as '连载中' | '已完结',
          platform: book.platform || selectedPlatform,
          readCount: book.heat || book.read_count || 0,
          heatLabel: book.heat_label || book.heatLabel || undefined,
          rankChange: 0,
          lastChapter: book.last_chapter_title || '',
          coverUrl: book.cover_url
            ? `/api/ranking/proxy-image?url=${encodeURIComponent(book.cover_url)}`
            : '',
          description: book.synopsis || '',
          lastUpdated: book.updated_at || new Date().toISOString(),
        };
        // 批1B：逐本等拆完再下一本（原不 await 连发、立刻报已开始，
        // 弹窗结果互相覆盖看不到）。失败由 handleAiBookAnalysis 内明示。
        if (await handleAiBookAnalysis(rankedBook)) batchOk += 1;
      }
      // 逐本成败如实报：原无条件「完成 N 本」，全失败也报成功
      if (batchOk === selectedBooks.length) {
        message.success(`批量拆书解构完成 ${batchOk} 本作品（结果见弹窗，最后一本）`);
      } else if (batchOk > 0) {
        message.warning(`批量拆书部分完成：成功 ${batchOk}/${selectedBooks.length} 本，失败原因见弹窗/下载管理`);
      } else {
        message.error(`批量拆书全部失败（${selectedBooks.length} 本），原因见弹窗/下载管理`);
      }
    } catch (e) {
      showGuidance('批量拆书解构失败');
    } finally {
      setBatchLoading(false);
    }
  };

  // ===== 批量评级（去重作者） =====
  const handleBatchProfile = async () => {
    const selectedBooks = authorSearchResults.filter((b: any) =>
      selectedBookIds.has(b.platform_book_id || '')
    );
    if (selectedBooks.length === 0) return;
    const uniqueAuthors = [...new Set(
      selectedBooks.map((b: any) => b.author).filter(Boolean)
    )];
    if (uniqueAuthors.length === 0) return;
    setBatchLoading(true);
    try {
      // 批1B：原实现不 await 连发 searchAuthor，结果互相覆盖、请求还没回来
      // 就报「已开始批量评级」。现在逐个等结果、收集真实段位再汇报。
      const rated: string[] = [];
      const failed: string[] = [];
      for (const author of uniqueAuthors) {
        await searchAuthor(author, selectedPlatform);
        const info = useRankingStore.getState().searchedAuthorInfo;
        if (info && (info.name === author || info.tier)) {
          rated.push(`${author}：${info.tier || '未评级'}`);
        } else {
          failed.push(author);
        }
      }
      if (rated.length) {
        message.success(`批量评级完成 ${rated.length}/${uniqueAuthors.length} 位：${rated.join('；')}`);
      }
      if (failed.length) {
        message.warning(`以下作者评级失败（未查到）：${failed.join('、')}`);
      }
    } catch (e) {
      showGuidance('批量评级失败');
    } finally {
      setBatchLoading(false);
      setSelectedBookIds(new Set());
    }
  };

  // ===== 预测训练 API =====
  // 频道切换处理
  const handleChannelChange = useCallback((channelId: string) => {
    setSelectedChannel(channelId);
    const channel = currentChannels.find(ch => ch.id === channelId);
    const firstCategory = channel?.subCategories[0]?.name || '';
    setSelectedSubCategory(firstCategory);
    setCurrentPage(1);
    fetchRankingData(selectedPlatform, channelId);
  }, [selectedPlatform, currentChannels, setSelectedChannel, setSelectedSubCategory, fetchRankingData]);

  // 二级分类切换
  const handleSubCategoryChange = useCallback((catName: string) => {
    setSelectedSubCategory(catName);
    setCurrentPage(1);
  }, [setSelectedSubCategory]);

  // 自动同步
  useEffect(() => {
    startAutoSync();
    return () => { stopAutoSync(); };
  }, [startAutoSync, stopAutoSync]);

  // 加载同步配置
  useEffect(() => {
    fetchSyncConfig(selectedPlatform);
  }, [fetchSyncConfig, selectedPlatform]);

  // T-242：同步状态（上次同步 / 连续失败 / 最后错误）**进页面立即拉一次**，
  // 之后维持 30 秒一轮，切回标签页再补拉一次。原来这里只有 setInterval，
  // 首屏 30 秒内读到的是 store 初始值，界面把「还没拉到」显示成「暂无记录」。
  // 轮询器是共享的（本页与 RankingSyncStamp 共用一个），不会叠加成两条轮询。
  useRankingSyncStatus();

  // 加载 AI 模型列表
  useEffect(() => {
    if (models.length === 0) fetchModels();
  }, []);

  // 切换到本页面时自动回顶（进入 AI 扫榜始终从页面顶部开始浏览）
  useEffect(() => {
    const sc = getScrollContainer();
    if (sc) sc.scrollTop = 0;
  }, []);

  // 筛选后的书籍（V18.7: 搜索框不影响分类书籍列表，只影响 Drawer 搜索结果）
  // 黑马口径：同分类内名次上升 >= 5 位（按涨幅从高到低排序）；无黑马且未开启时自动隐藏，不摆空按钮
  const hasRankDiffData = rankedBooks.some(b => typeof b.rankChange === 'number' && b.rankChange !== 0);
  const matchesSubCategory = (book: RankedBook) =>
    !selectedSubCategory || selectedSubCategory === '全部分类' || book.category === selectedSubCategory;
  const darkHorseMatches = rankedBooks
    .filter(book => matchesSubCategory(book) && (book.rankChange ?? 0) >= 5)
    .sort((a, b) => (b.rankChange ?? 0) - (a.rankChange ?? 0));
  const filteredBooks = onlyDarkHorse
    ? darkHorseMatches
    : rankedBooks.filter(matchesSubCategory);

  // T-096：热度徽章的两级门槛按"本次榜单"的在读数分布算（每个列表各自一套）。
  // 列表最长 600 本，一次排序的开销可以忽略，所以不做 memo。
  const heatCutoffs = buildHeatCutoffs(filteredBooks.map((b) => b.readCount || 0));
  const searchHeatCutoffs = buildHeatCutoffs(
    (searchResults || []).map((b: any) => b?.heat || b?.read_count || 0),
  );
  const authorHeatCutoffs = buildHeatCutoffs(
    (authorSearchResults || []).map((b: any) => b?.heat || b?.read_count || 0),
  );

  // 每页显示数量（番茄榜单有30本书）
  const pageSize = 30;
  const pagedBooks = filteredBooks.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  // ===== 作品详情与 AI 拆书弹窗 =====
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
        centered
        onCancel={() => setBookModalOpen(false)}
        width="min(860px, 94vw)"
        footer={null}
        styles={{
          header: { background: styles.modalBg, borderBottom: `1px solid ${styles.modalBorder}`, padding: '16px 24px' },
          body: { background: styles.modalBg, padding: 0, overflowY: 'auto' },
        }}
      >
        {/* 书籍信息头部：封面左 + 信息右 */}
        <div style={{
          padding: 24,
          flexShrink: 0,
          background: 'var(--ds-surface-elevated)',
          borderBottom: `1px solid ${styles.modalBorder}`,
        }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            {/* 上部：封面左 + 基本信息右 */}
            <div style={{ display: 'flex', gap: 20, alignItems: 'flex-start' }}>
              {/* 左侧：封面 */}
              <div style={{ flexShrink: 0, position: 'relative' }}>
                {selectedBook.coverUrl ? (
                  <img
                    src={selectedBook.coverUrl}
                    alt={selectedBook.name}
                    style={{
                      width: 90, height: 124, borderRadius: 'var(--ds-radius-small)',
                      objectFit: 'cover',
                      boxShadow: 'var(--ds-shadow-card)',
                    }}
                    onError={(e) => {
                      (e.target as HTMLImageElement).style.display = 'none';
                      (e.target as HTMLImageElement).nextElementSibling?.classList.remove('hide-fallback');
                    }}
                  />
                ) : null}
                <div style={{
                  width: 90, height: 124, borderRadius: 'var(--ds-radius-small)',
                  background: getCoverGradient(selectedBook.rank, isDark),
                  display: selectedBook.coverUrl ? 'none' : 'flex',
                  alignItems: 'center', justifyContent: 'center',
                  boxShadow: 'var(--ds-shadow-card)',
                }}>
                  <BookOutlined style={{ color: 'var(--ds-text-inverse)', fontSize: 32 }} />
                </div>
                {/* 排名徽章 */}
                <div style={{
                  position: 'absolute', top: -6, left: -6,
                  width: 24, height: 24, borderRadius: '50%',
                  background: getRankColor(selectedBook.rank),
                  color: 'var(--ds-text-inverse)', fontSize: 11, fontWeight: 700,
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  boxShadow: 'var(--ds-shadow-subtle)',
                }}>
                  {selectedBook.rank}
                </div>
              </div>

              {/* 右侧：书名/状态/作者/分类/排名/在读/字数 */}
              <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Title level={4} style={{ color: styles.textPrimary, margin: 0 }}>{selectedBook.name}</Title>
                  <Tag color={selectedBook.status === '连载中' ? 'processing' : 'success'} style={{ borderRadius: 12 }}>
                    {selectedBook.status}
                  </Tag>
                  {selectedBook.category && (
                    <Tag style={{ borderRadius: 12, background: styles.tagBg, borderColor: styles.tagBorder, color: styles.textSecondary }}>
                      {selectedBook.category}
                    </Tag>
                  )}
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 13, color: styles.textSecondary }}>
                  <span>作者：<Text strong style={{ color: styles.textPrimary }}>{selectedBook.author}</Text></span>
                  <span>·</span>
                  <span>排名：第 <Text strong style={{ color: styles.accent }}>{selectedBook.rank}</Text> 名</span>
                </div>

                <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'center', fontSize: 13 }}>
                  <Text type="secondary">
                    <EyeOutlined style={{ marginRight: 4, color: 'var(--ds-accent)' }} />
                    <strong style={{ color: styles.textPrimary }}>{formatReadCount(selectedBook.readCount)}</strong>{selectedBook.heatLabel || '热度'}
                  </Text>
                  <Text type="secondary">
                    <ReadOutlined style={{ marginRight: 4, color: 'var(--ds-info)' }} />
                    <strong style={{ color: styles.textPrimary }}>{selectedBook.wordCount}</strong>
                  </Text>
                  {selectedBook.lastChapter && (
                    <Text type="secondary">
                      <ClockCircleOutlined style={{ marginRight: 4 }} />
                      最新：{selectedBook.lastChapter}
                    </Text>
                  )}
                </div>

                {/* 标签列表 */}
                {selectedBook.tags && selectedBook.tags.length > 0 && (
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 2 }}>
                    {selectedBook.tags.map((tag: string, idx: number) => (
                      <Tag key={idx} style={{ borderRadius: 4, fontSize: 11, margin: 0 }}>
                        {tag}
                      </Tag>
                    ))}
                  </div>
                )}

                {/* 快捷操作栏（试读 / 对标 / 下载） */}
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
                  <Button
                    type="primary"
                    icon={<ReadOutlined />}
                    style={{ background: styles.accent, borderColor: styles.accent, borderRadius: 6 }}
                    onClick={() => handlePreviewRead(selectedBook.id, selectedBook.name, selectedBook.author)}
                  >
                    阅读
                  </Button>
                  <Button
                    icon={<ExperimentOutlined />}
                    style={{ borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)', borderRadius: 6 }}
                    onClick={() => {
                      void handleSaveBenchmark({
                        book_id: selectedBook.id,
                        name: selectedBook.name,
                        author: selectedBook.author || '',
                        category: selectedBook.category || '',
                        platform: selectedBook.platform || selectedPlatform || 'fanqie',
                        heat: selectedBook.readCount || 0,
                        description: selectedBook.description || '',
                      });
                    }}
                  >
                    +保存为对标作品
                  </Button>
                  <Button
                    icon={<ThunderboltOutlined />}
                    style={{
                      background: isDark ? 'linear-gradient(135deg, var(--ds-warning) 0%, var(--ds-accent) 100%)' : 'var(--ds-accent)',
                      borderColor: 'var(--ds-warning)',
                      color: 'var(--ds-text-inverse)',
                      fontWeight: 600,
                      borderRadius: 6,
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
                        await appendSourceCards(project.project_id, [{
                          id: `card_bench_${Date.now()}`,
                          title: fullTitle,
                          author: selectedBook.author || '',
                          category: selectedBook.category || '',
                          summary: selectedBook.description || '',
                          tags: selectedBook.tags || [],
                          type: 'benchmark',
                        }]);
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
                    icon={<DownloadOutlined />}
                    style={{ borderColor: 'var(--ds-success)', color: 'var(--ds-success)', borderRadius: 6 }}
                    onClick={async () => {
                      const rawId = (selectedBook.id || '').replace(/^fanqie_/, '');
                      const isExternal = /^(qidian|faloo|jjwxc|yanyan)_[A-Za-z0-9_-]+$/.test(rawId);
                      if (!isExternal && rawId.length < 10) {
                        message.warning('该书籍缺少有效的平台ID，无法下载');
                        return;
                      }
                      try {
                        await downloadWithProgress(rawId, selectedBook.name, selectedBook.author, selectedBook.description);
                      } catch {
                        showGuidance('下载启动失败，请稍后重试');
                      }
                    }}
                  >
                    下载全本
                  </Button>
                </div>
              </div>
            </div>

            {/* 下部：书籍简介（整行铺满） */}
            {selectedBook.description && (
              <div style={{
                padding: '14px 18px',
                background: 'var(--ds-surface-elevated)',
                borderRadius: 'var(--ds-radius-small)',
                border: '1px solid var(--ds-border)',
              }}>
                <div style={{ fontSize: 12, fontWeight: 600, color: styles.accent, marginBottom: 6 }}>
                  作品简介
                </div>
                <Text style={{
                  fontSize: 13,
                  color: styles.textSecondary,
                  lineHeight: 1.8,
                  display: 'block',
                  whiteSpace: 'pre-wrap',
                }}>
                  {selectedBook.description}
                </Text>
              </div>
            )}
          </div>
        </div>

        {/* AI分析控制台 */}
        <div style={{
          padding: '14px 24px',
          background: styles.cardBg,
          borderBottom: `1px solid ${styles.modalBorder}`,
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 12,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <RobotOutlined style={{ color: styles.accent }} />
            <span style={{ fontWeight: 600, fontSize: 13, color: styles.textPrimary }}>AI 创作仿写与拆书</span>
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <Button
              size="small"
              icon={<FileTextOutlined />}
              loading={bookAnalysisLoading && bookAnalysisMode === 'title'}
              onClick={() => handleAiTitleRewrite(selectedBook)}
              style={{ borderColor: styles.accent, color: styles.accent }}
            >
              AI 标题仿写
            </Button>
            <Button
              size="small"
              icon={<CopyOutlined />}
              loading={bookAnalysisLoading && bookAnalysisMode === 'intro'}
              onClick={() => handleAiIntroRewrite(selectedBook)}
              style={{ borderColor: styles.accent, color: styles.accent }}
            >
              AI 简介仿写
            </Button>
            <Button
              size="small"
              icon={<BulbOutlined />}
              loading={bookAnalysisLoading && bookAnalysisMode === 'brain'}
              onClick={() => handleAiBrainRewrite(selectedBook)}
              style={{ borderColor: styles.accent, color: styles.accent }}
            >
              AI 脑洞仿写
            </Button>
            <Button
              size="small"
              icon={<PictureOutlined />}
              loading={coverPromptLoading}
              onClick={() => handleGenerateCoverPrompt(selectedBook)}
              style={{ borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)' }}
            >
              AI 封面词
            </Button>
            <Select
              size="small"
              value={depthMode}
              onChange={(v) => setDepthMode(v)}
              disabled={bookAnalysisLoading && bookAnalysisMode === 'all'}
              options={DECONSTRUCT_DEPTHS.map((d) => ({ value: d.key, label: d.label }))}
              style={{ minWidth: 160 }}
            />
            <Button
              type="primary"
              size="small"
              icon={<ThunderboltOutlined />}
              loading={bookAnalysisLoading && bookAnalysisMode === 'all'}
              onClick={() => handleAiBookAnalysis(selectedBook)}
              style={{ background: styles.accent, borderColor: styles.accent }}
            >
              开始拆书
            </Button>
          </div>
        </div>

        {/* AI 封面词：可编辑/可复制/可带去封面工坊 */}
        {coverPrompt && (
          <div style={{
            margin: '0 24px 18px',
            padding: 16,
            borderRadius: 12,
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-accent-soft)',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
              <Text strong style={{ fontSize: 14 }}>
                <PictureOutlined style={{ color: 'var(--ds-accent)', marginRight: 6 }} />
                AI 封面提示词
              </Text>
              <Space size={6} wrap>
                <Tag color="purple" style={{ margin: 0 }}>{coverPrompt.genre}</Tag>
                <Tag style={{ margin: 0 }}>{coverPrompt.source === 'llm' ? 'AI 生成' : '模板生成'}</Tag>
                <Tag color="blue" style={{ margin: 0 }}>生图：agnes-image-2.5-flash</Tag>
              </Space>
            </div>
            <Text type="secondary" style={{ display: 'block', margin: '8px 0 4px', fontSize: 11 }}>
              正向提示词（英文更适合图像模型；可直接改）
            </Text>
            <Input.TextArea
              value={coverPromptText}
              onChange={(e) => setCoverPromptText(e.target.value)}
              autoSize={{ minRows: 5, maxRows: 9 }}
              style={{ fontSize: 12, lineHeight: 1.7 }}
            />
            <Text type="secondary" style={{ display: 'block', margin: '8px 0 4px', fontSize: 11 }}>
              负向提示词
            </Text>
            <Input.TextArea
              value={coverPromptNegative}
              onChange={(e) => setCoverPromptNegative(e.target.value)}
              autoSize={{ minRows: 2, maxRows: 4 }}
              style={{ fontSize: 12, lineHeight: 1.7 }}
            />
            <Space size={8} wrap style={{ marginTop: 10 }}>
              <Button size="small" icon={<CopyOutlined />} onClick={() => copyCoverPrompt(coverPromptText, '正向提示词')}>
                复制正向
              </Button>
              <Button size="small" icon={<CopyOutlined />} onClick={() => copyCoverPrompt(coverPromptNegative, '负向提示词')}>
                复制负向
              </Button>
              <Button type="primary" size="small" icon={<PictureOutlined />} onClick={() => openCoverStudio(false)}>
                复制并去封面工坊
              </Button>
              {selectedBook?.coverUrl && (
                <Button size="small" icon={<PictureOutlined />} onClick={() => openCoverStudio(true)}>
                  带原封面作参考去工坊
                </Button>
              )}
              <Button
                size="small"
                icon={<ReloadOutlined />}
                loading={coverPromptLoading}
                onClick={() => handleGenerateCoverPrompt(selectedBook)}
              >
                重新生成
              </Button>
            </Space>
            <Text type="secondary" style={{ display: 'block', marginTop: 8, fontSize: 11 }}>
              依据：书名/作者/简介/标签/分类；这里只生成 prompt。去封面工坊后默认用 agnes-image-2.5-flash 生图，并从 sessionStorage 预填。
            </Text>
          </div>
        )}

        {/* 分析结果 */}
        <div style={{ padding: '20px 24px 28px' }}>
          {(bookAnalysisLoading || (coverPromptLoading && !bookAnalysis)) ? (
            <div style={{ textAlign: 'center', padding: '40px 0' }}>
              <Spin size="large" />
              <div style={{ marginTop: 12, color: styles.textSecondary }}>
                {coverPromptLoading && !bookAnalysis ? 'AI 正在生成封面提示词，请稍候...' : 'AI 正在分析中，请稍候...'}
              </div>
            </div>
          ) : bookAnalysis === null ? (
            coverPrompt ? null : (
              <div style={{ textAlign: 'center', padding: '36px 0', color: styles.textSecondary }}>
                <BulbOutlined style={{ fontSize: 28, marginBottom: 10, opacity: 0.5, display: 'block' }} />
                <div>点击上方按钮启动 AI 分析（拆书 / 标题 / 简介 / 脑洞仿写）</div>
              </div>
            )
          ) : (
            <div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginBottom: 8 }}>
                <Button
                  size="small"
                  icon={<CopyOutlined />}
                  onClick={() => {
                    navigator.clipboard.writeText(bookAnalysis || '');
                    message.success('已复制分析内容到剪贴板');
                  }}
                >
                  复制分析内容
                </Button>
                <Button
                  size="small"
                  onClick={async () => {
                    try {
                      const platform = selectedBook.platform || selectedPlatform || 'fanqie';
                      const res = await createInspiration({
                        title: `拆书报告：《${selectedBook.name}》`,
                        source_type: 'book_analysis',
                        usage: 'fusion',
                        source_work: selectedBook.name,
                        external_id: `deconstruct:${platform}:${selectedBook.id || selectedBook.name}`,
                        user_note: bookAnalysis || '',
                      });
                      message.success(res.exists ? '该拆书报告已在灵感箱中' : '拆书报告已存入灵感箱');
                    } catch (e: any) {
                      message.error(`存入灵感箱失败：${e?.message || '请稍后重试'}`);
                    }
                  }}
                >
                  存拆书报告到灵感箱
                </Button>
                <Button
                  size="small"
                  type="primary"
                  icon={<ThunderboltOutlined />}
                  style={{ background: 'var(--ds-success)', borderColor: 'var(--ds-success)' }}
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
                          one_liner: bookAnalysis ? bookAnalysis.slice(0, 120) : '',
                          core_genres: selectedBook.category ? [selectedBook.category] : [],
                          key_tags: selectedBook.tags || [],
                        },
                      });
                      await appendSourceCards(project.project_id, [{
                        id: `card_imitation_${Date.now()}`,
                        title: `【对标仿写】${fullTitle}`,
                        summary: bookAnalysis || '',
                        tags: selectedBook.tags || [],
                        type: 'inspiration',
                      }]);
                      message.success(`已基于《${fullTitle}》生成立项并导入孵化中心`);
                      navigate(`/incubate?project_id=${project.project_id}`);
                    } catch (e: any) {
                      message.error(`立项失败：${e?.message || '未知错误'}`);
                    }
                  }}
                >
                  ⚡ 基于此立项孵化
                </Button>
              </div>
              <div className="markdown-body" style={{
                color: styles.textPrimary,
                lineHeight: 1.8,
                fontSize: 14,
                padding: '8px 0',
              }}>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{bookAnalysis}</ReactMarkdown>
              </div>
            </div>
          )}
        </div>
      </Modal>
    );
  };

  // 格式化同步时间
  const formatSyncTime = (isoTime: string | null) => {
    if (!isoTime) return '未同步';
    const date = new Date(isoTime);
    const now = new Date();
    const diffMs = now.getTime() - date.getTime();
    const diffSec = Math.floor(diffMs / 1000);
    if (diffSec < 60) return `${diffSec}秒前`;
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return `${diffMin}分钟前`;
    const diffHour = Math.floor(diffMin / 60);
    if (diffHour < 24) return `${diffHour}小时前`;
    const diffDay = Math.floor(diffHour / 24);
    return `${diffDay}天前`;
  };

  // 下次同步：以「上次全量 + 频率周期」确定性换算（T-239）。
  // 删掉原来那张自造键表（hourly/every6h/daily/...）和“?? FREQ_MS.daily”的静默兜底：
  // 后端枚举是 realtime|hourly|6hours|daily|weekly|manual，6hours 永远命中兜底，
  // 于是“6 小时后”被显示成“24 小时后”。未知键现在显式写“未知”，不假装 daily。
  const nextSyncReadout = useMemo(
    () => resolveNextSyncAt({ lastFullSyncAt, nextSyncAt, frequency: syncFrequency }),
    [lastFullSyncAt, nextSyncAt, syncFrequency],
  );
  const nextSyncLabel = useMemo(() => formatNextSyncLabel(nextSyncReadout), [nextSyncReadout]);

  // 获取当前频率标签
  const getFrequencyLabel = (value: string) => {
    const option = syncFrequencyOptions.find(opt => opt.value === value);
    return option?.label || value;
  };

  // 打开同步设置
  const handleOpenSyncSettings = () => {
    setTempSyncFrequency(syncFrequency);
    setTempIsAutoSync(isAutoSync);
    setSyncSettingsOpen(true);
  };

  // 轻量下拉即时保存同步设置（无需额外点“保存”按钮）
  const handleQuickUpdateSync = async (nextFreq: string, nextAuto: boolean) => {
    setTempSyncFrequency(nextFreq);
    setTempIsAutoSync(nextAuto);
    try {
      const success = await updateSyncFrequency(nextFreq, nextAuto, selectedPlatform);
      if (success) {
        message.success(nextAuto ? `已设为自动同步（${getFrequencyLabel(nextFreq)}）` : '已切换为手动同步');
      } else {
        showGuidance('保存失败，请重试');
      }
    } catch (error) {
      console.error('[同步设置] 保存异常:', error);
      showGuidance('保存失败: ' + String(error));
    }
  };
  void handleOpenSyncSettings;

  // 立即同步（T-239：进度走统一轮询；“已有任务在跑”是正常态，不弹红）
  const handleTriggerSync = async () => {
    // T-241：用户本轮确实点了同步（后面才允许说"没有推进"）
    setSyncRequestedThisRound(true);
    // 已经有进度轮询在跑 ⇒ 复用它的视图，不重复触发、不重复发请求
    if (syncPollerRef.current?.isActive()) {
      try {
        await fetchSyncProgress();
      } catch (refreshError) {
        console.warn('[同步] 刷新当前进度失败，交给轮询重试:', refreshError);
      }
      return;
    }

    const startWatch = () => {
      const poller = startRankingSyncWatch({
        intervalMs: 2000,
        maxFails: 5,
        onFinished: (progress) => {
          syncPollerRef.current = null;
          const completed = progress?.completed ?? 0;
          const skipped = progress?.skipped ?? 0;
          // 真推进过或全部最新 ⇒ 本轮"发起未推进"的嫌疑解除（黄条不再挂着）
          if (completed > 0 || skipped > 0) setSyncRequestedThisRound(false);
          // T-241：一个分类都没推进时不许编原因，也不许报"成功 0/0"这种假账
          const notice = judgeSyncNotice({
            isRunning: false,
            progress,
            requestedThisRound: true,
            lastSyncError,
          });
          if (notice.kind !== 'none') {
            // 页面内黄条已经播报同一件事，不再叠 toast 压标签栏
            return;
          }
          setSyncRequestedThisRound(false);
          // T-242：收尾那句由纯函数统一判（唯一口径）。
          // phase 不是 done 就停了 ⇒ 只能说「可能没跑完」，不许说「同步结束了（成功 X/Y）」冒充跑完。
          const finish = describeSyncFinish({
            phase: progress?.phase,
            // 走到 onFinished 就是「已经停下了」（轮到下一次轮询才算在跑）
            isRunning: false,
            success: progress?.success ?? 0,
            total: progress?.total ?? 0,
            failed: progress?.failed ?? 0,
            skipped: progress?.skipped ?? 0,
          });
          if (finish.level === 'success') {
            message.success({ content: finish.text, key: 'sync', duration: 3 });
          } else {
            message.warning({ content: finish.text, key: 'sync', duration: 5 });
          }
        },
        onError: (error, fails) => {
          console.error('[轮询] 进度检查异常 (' + fails + '/5):', error);
          if (fails >= 5) {
            syncPollerRef.current = null;
            useRankingStore.setState({ isSyncRunning: false });
            // 读不到进度 ⇒ 不知道这次跑没跑，不许冒充"没有推进"（B 类：不知道就说不知道）
            setSyncRequestedThisRound(false);
            showGuidance({ content: '同步状态暂时读不到，请稍后再试', key: 'sync', duration: 5 });
          }
        },
      });
      syncPollerRef.current = poller;
      poller.start();
    };

    try {
      // 传入当前浏览分类作为优先级最高的同步目标
      const result = await triggerManualSync(selectedPlatform, selectedSubCategory || undefined);
      if (result.alreadyRunning) {
        // 正常态：后台真有一个同步在跑 ⇒ 接上它的进度，不弹红
        message.info({ content: '同步正在进行', key: 'sync', duration: 2 });
      } else if (!result.success) {
        message.warning({ content: '这次没同步起来，请稍后再试', key: 'sync', duration: 3 });
        setSyncRequestedThisRound(false);
        return;
      }
      startWatch();
    } catch (error) {
      console.error('[同步] 触发失败:', error);
      showGuidance({ content: '这次没同步起来，请稍后再试', key: 'sync', duration: 3 });
      syncPollerRef.current?.stop();
      syncPollerRef.current = null;
      // 请求本身就没发出去：这条路径已经说过话了，别再叠一句"没有推进"
      setSyncRequestedThisRound(false);
    }
  };

  // 组件卸载时清理进度轮询
  useEffect(() => {
    return () => {
      syncPollerRef.current?.stop();
      syncPollerRef.current = null;
    };
  }, []);

  // T-241：黄条三态判据（唯一口径在 syncProgressModel.judgeSyncNotice）
  const syncNotice = judgeSyncNotice({
    isRunning: isSyncRunning,
    progress: syncProgress,
    requestedThisRound: syncRequestedThisRound,
    lastSyncError,
  });
  // "从没同步过"：没在跑、没有上次全量同步、进度还是 idle 且零推进 —— 只给一句引导，不报错
  const neverSynced = !isSyncRunning
    && !lastFullSyncAt
    && (syncProgress?.phase ?? 'idle') === 'idle'
    && (syncProgress?.completed ?? 0) === 0;

  return (
    <KeepAlive id="market-radar" saveScrollPosition>
    <div style={styles.container}>
      {/* ===== 平台切换栏 + 页面切换 + 同步状态（合并为单行紧凑）
           命令条标准高度 48px（与 /ranking 同规格） ===== */}
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        marginBottom: 10, flexWrap: 'wrap', gap: 10,
        minHeight: 48,
        padding: '8px 12px',
        background: styles.platformBarBg,
        borderRadius: 'var(--ds-radius-control)',
        border: `1px solid ${styles.cardBorder}`,
      }}>
        <Space size={12} align="center" wrap>
          <Segmented
            value="market"
            size="small"
            onChange={(v) => { if (v === 'ranking') navigate('/ranking'); }}
            options={[
              { label: <span style={{ fontWeight: 600 }}>AI 扫榜</span>, value: 'market' },
              { label: '排行榜', value: 'ranking' },
            ]}
          />
          <Button
            type="primary"
            size="small"
            icon={<BulbOutlined />}
            disabled={rankedBooks.length === 0}
            title={rankedBooks.length === 0 ? '榜单有数据后才能解读' : undefined}
            style={{ background: styles.accent, borderColor: styles.accent, borderRadius: 6 }}
            onClick={openInsightTab}
          >
            AI 解读
          </Button>
          <PlatformSourceBar />
          {selectedPlatform === 'hongguo' && (
            <Button
              size="small"
              type={hongguoLoggedIn ? 'default' : 'primary'}
              icon={<LoginOutlined />}
              onClick={() => setHongguoAuthOpen(true)}
            >
              {hongguoLoggedIn ? '✓ 短剧创作者已连接' : '连接短剧创作者'}
            </Button>
          )}
        </Space>

        {/* AI 模型选择器 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <RobotOutlined style={{ fontSize: 14, color: 'var(--ds-accent)' }} />
          <Select
            value={currentModelId}
            onChange={switchAndWakeModel}
            style={{ width: 180 }}
            size="small"
            placeholder="选择分析模型"
            options={models.map(m => ({
              label: m.name,
              value: m.id,
            }))}
            popupMatchSelectWidth={false}
          />
        </div>

        {/* 同步状态与一体化同步按钮组（立即同步 + 轻量下拉设置面板） */}
        <Space size={10} align="center">
          <SyncProgressPanel compact onRetry={handleTriggerSync} />
          {(isSyncRunning || dataAsOf) && (
            <Text type="secondary" style={{ fontSize: 11 }}>
              <ClockCircleOutlined style={{ marginRight: 4 }} />
              {isSyncRunning ? SYNC_UPDATING_AFTER : ('更新: ' + formatSyncTime(dataAsOf as string))}
              {!isSyncRunning && dataAsOf && !dataIsFresh && (
                <Tooltip title="这批数据已超过 24 小时，正在后台补同步">
                  <Tag color="warning" style={{ marginLeft: 6, fontSize: 11, lineHeight: '16px' }}>旧榜</Tag>
                </Tooltip>
              )}
            </Text>
          )}
          <Space.Compact size="small">
            <Tooltip title={neverSynced ? SYNC_NEVER_RUN_HINT : '立即同步所有分类'}>
              <Button
                data-testid="market-sync-now"
                size="small"
                icon={<ReloadOutlined spin={isSyncRunning} />}
                onClick={handleTriggerSync}
                loading={isSyncRunning}
                style={{ fontSize: 12 }}
              >
                {isSyncRunning ? '同步中' : '同步'}
              </Button>
            </Tooltip>
            <Popover
              open={syncSettingsOpen}
              onOpenChange={(nextOpen) => {
                if (nextOpen) {
                  setTempSyncFrequency(syncFrequency);
                  setTempIsAutoSync(isAutoSync);
                }
                setSyncSettingsOpen(nextOpen);
              }}
              trigger="click"
              placement="bottomRight"
              arrow={false}
              styles={{ content: { padding: 14, width: 268 } }}
              content={
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <Space size={6}>
                      <SettingOutlined style={{ color: styles.accent, fontSize: 13 }} />
                      <Text strong style={{ fontSize: 13 }}>自动同步</Text>
                    </Space>
                    <Switch
                      size="small"
                      checked={tempIsAutoSync}
                      onChange={(checked) => void handleQuickUpdateSync(tempSyncFrequency, checked)}
                    />
                  </div>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 10,
                      opacity: tempIsAutoSync ? 1 : 0.45,
                      pointerEvents: tempIsAutoSync ? 'auto' : 'none',
                    }}
                  >
                    <Text type="secondary" style={{ fontSize: 12, flexShrink: 0 }}>同步频率</Text>
                    <Select
                      size="small"
                      value={tempSyncFrequency}
                      onChange={(freq) => void handleQuickUpdateSync(freq, tempIsAutoSync)}
                      style={{ width: 146 }}
                      options={syncFrequencyOptions.map((opt) => ({
                        value: opt.value,
                        label: opt.label,
                      }))}
                    />
                  </div>
                  <div
                    style={{
                      padding: '8px 10px',
                      borderRadius: 'var(--ds-radius-small)',
                      background: 'var(--ds-surface-hover)',
                      fontSize: 11.5,
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 4,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <Text type="secondary" style={{ fontSize: 11.5 }}>上次全量同步</Text>
                      <Text style={{ fontSize: 11.5 }}>
                        {lastFullSyncAt ? formatSyncTime(lastFullSyncAt) : '尚未同步'}
                      </Text>
                    </div>
                    {isAutoSync && nextSyncLabel && (
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <Text type="secondary" style={{ fontSize: 11.5 }}>下次自动同步</Text>
                        <Text style={{ fontSize: 11.5, color: styles.accent }}>{nextSyncLabel}</Text>
                      </div>
                    )}
                    {typeof lastSyncDurationSeconds === 'number' && lastSyncDurationSeconds > 0 && (
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <Text type="secondary" style={{ fontSize: 11.5 }}>上次用时</Text>
                        <Text style={{ fontSize: 11.5 }}>
                          {lastSyncDurationSeconds >= 60
                            ? `${Math.floor(lastSyncDurationSeconds / 60)}分${Math.round(lastSyncDurationSeconds % 60)}秒`
                            : `${lastSyncDurationSeconds.toFixed(1)}秒`}
                        </Text>
                      </div>
                    )}
                  </div>
                  {isSyncRunning && <SyncProgressPanel onRetry={handleTriggerSync} />}
                  <Button
                    type="primary"
                    size="small"
                    block
                    icon={<ReloadOutlined spin={isSyncRunning} />}
                    onClick={() => {
                      void handleTriggerSync();
                      setSyncSettingsOpen(false);
                    }}
                    style={{ background: styles.accent, borderColor: styles.accent, borderRadius: 6 }}
                  >
                    {isSyncRunning ? '查看同步进度' : '立即同步所有分类'}
                  </Button>
                </div>
              }
            >
              <Button
                size="small"
                style={{
                  fontSize: 11.5,
                  color: isAutoSync ? styles.accent : styles.textSecondary,
                  padding: '0 8px',
                }}
              >
                {isAutoSync ? getFrequencyLabel(syncFrequency) : '手动'} ▾
              </Button>
            </Popover>
          </Space.Compact>
        </Space>
      </div>

      {/* T-241：同步黄条 —— 只有"发起过但没推进"才出现；idle（从没跑过）什么都不显示；可关闭 */}
      {rankedBooks.length > 0 && (
        <SyncOutcomeNotice
          notice={syncNotice}
          onRetry={handleTriggerSync}
          onClose={() => setSyncRequestedThisRound(false)}
        />
      )}

      {/* ===== 一级分类栏 + 搜索（次级筛选条标准 40px，与 /ranking 榜单条同档） ===== */}
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        marginBottom: 10, flexWrap: 'wrap', gap: 12, minHeight: 40,
      }}>
        <Space size={4} wrap>
          {displayChannels.map(ch => {
            const rankTypeMap: Record<string, string> = { read: '阅读榜', new: '新书榜' };
            const statRankType = ch.rankType === '短故事' ? '短故事' : rankTypeMap[ch.rankType];
            const chStat = readerStats.channels.find(
              c => c.gender === ch.gender && c.rank_type === statRankType
            );
            return (
              <Button
                key={ch.id}
                type={selectedChannel === ch.id ? 'primary' : 'text'}
                style={{
                  background: selectedChannel === ch.id ? 'var(--ds-surface-raised)' : 'transparent',
                  borderColor: selectedChannel === ch.id ? 'var(--ds-border)' : 'transparent',
                  color: selectedChannel === ch.id ? styles.textPrimary : styles.textSecondary,
                  fontWeight: selectedChannel === ch.id ? 600 : 400,
                  borderRadius: 'var(--ds-radius-small)',
                  boxShadow: selectedChannel === ch.id ? 'var(--ds-shadow-card)' : 'none',
                }}
                onClick={() => handleChannelChange(ch.id)}
              >
                {ch.name}
                {chStat && chStat.total_readers > 0 && (
                  <span style={{ fontSize: 11, opacity: 0.6, marginLeft: 4 }}>
                    {formatNumber(chStat.total_readers)}
                  </span>
                )}
              </Button>
            );
          })}
        </Space>
        <Space size={8} align="center">
          {/* 搜榜单 + 本页技能（2026-12-19 自顶栏移回页内）：顶栏只留标签+全局图标；
              技能入口仍是全站唯一 SkillSettingButton，一页只挂这一处。
              边角批2 第14项：原搜索框与「作品/作者检索」按钮并排是双入口且同查
              searchBooks/searchAuthor，现只留搜索框，提交打开本页检索弹窗
              （批量拆书/批量评级只在这个弹窗里，不丢功能）。 */}
          <UnifiedSearchBar
            onSearch={(keyword) => {
              setSearchText(keyword);
              setSearchHistory(addFanqieSearchHistory(keyword));
              setSelectedBookIds(new Set());
              /* 延迟一帧再开弹窗：同一次回车/点击若与弹窗挂载同帧，
                 antd mask 会把这次点击当成点遮罩立刻关掉（实测开后 500ms 内自关）。 */
              requestAnimationFrame(() => setSearchDrawerOpen(true));
              searchBooks(keyword, selectedPlatform);
              searchAuthor(keyword, selectedPlatform);
            }}
          />
          <SkillSettingButton featureKey="market" variant="header" />
          {(hasRankDiffData && (darkHorseMatches.length > 0 || onlyDarkHorse)) && (
            <Tooltip title="同分类内名次上升 ≥5 位的作品（按涨幅从高到低排序）">
              <Button
                size="small"
                icon={<ThunderboltOutlined />}
                onClick={() => setOnlyDarkHorse(!onlyDarkHorse)}
                style={{
                  borderRadius: 14,
                  fontSize: 12,
                  fontWeight: onlyDarkHorse ? 600 : 400,
                  background: onlyDarkHorse ? 'var(--ds-warning)' : 'var(--ds-surface-secondary)',
                  borderColor: onlyDarkHorse ? 'var(--ds-warning)' : 'var(--ds-border)',
                  color: onlyDarkHorse ? 'var(--ds-text-inverse)' : 'var(--ds-text-secondary)',
                }}
              >
                只看黑马 ({darkHorseMatches.length})
              </Button>
            </Tooltip>
          )}
        </Space>
      </div>

      {/* ===== 二级分类标签 + AI分析入口 ===== */}
      <div style={{
        display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between',
        marginBottom: 10, gap: 12,
      }}>
        <div
          role="tablist"
          aria-label="分类（横向滚动）"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            flexWrap: 'nowrap',
            overflowX: 'auto',
            scrollbarWidth: 'thin',
            /* 右缘渐隐提示还能横滚（19 个分类 pill 排满时看不出可滚） */
            maskImage: 'linear-gradient(90deg, black calc(100% - 24px), transparent)',
            WebkitMaskImage: 'linear-gradient(90deg, black calc(100% - 24px), transparent)',
            flex: '1 1 auto',
            minWidth: 0,
            paddingBottom: 4,
          }}
        >
          {displaySubCategories.map(cat => (
            <Button
              key={cat.name}
              type="text"
              size="small"
              style={{
                flexShrink: 0,
                color: selectedSubCategory === cat.name ? styles.accent : styles.textSecondary,
                fontWeight: selectedSubCategory === cat.name ? 600 : 400,
                border: `1px solid ${selectedSubCategory === cat.name ? styles.accent : styles.cardBorder}`,
                background: selectedSubCategory === cat.name ? 'var(--ds-accent-soft)' : 'transparent',
                borderRadius: 999,
                padding: '2px 10px',
                fontSize: 13,
              }}
              onClick={() => handleSubCategoryChange(cat.name)}
            >
              {cat.name}
              {cat.readerCount !== undefined && (
                <Text type="secondary" style={{ fontSize: 11, marginLeft: 2 }}>
                  ({cat.readerCount}万)
                </Text>
              )}
            </Button>
          ))}
        </div>
      </div>

      {/* ===== 今日创作风向标：榜单数据 → 市场简报 / 热词 / 灵感 =====
          边角批2 第14项：当前榜一本没同步下来时风向标只能报错，与题材潜力折叠条、
          榜单空态三条堆叠。无书且非加载中时不渲染风向标，空态只留榜单一条；
          同步出书后自动恢复（组件重新挂载自会拉数）。 */}
      {(isLoading || rankedBooks.length > 0) && (
      <CreationTrendPanel
        platform={selectedPlatform}
        rankType={
          selectedPlatform === 'fanqie'
            ? ((currentChannelData?.rankType === '短故事' || currentChannelData?.gender === 'short')
                ? '短故事'
                : (currentChannelData?.rankType === 'new' ? '新书榜' : '阅读榜'))
            : (currentChannelData?.rankType || currentChannelData?.name || '月票榜')
        }
        gender={currentChannelData?.gender === 'short'
          ? 'short'
          : String((currentChannelData as any)?.key || currentChannelData?.gender || 'male')}
        category={selectedSubCategory === '全部分类' ? '' : selectedSubCategory}
        dataAsOf={dataAsOf || undefined}
        modelId={currentModelId || undefined}
        onOpenFullInsight={openInsightTab}
      />
      )}

      {/* ===== 题材潜力差额雷达：网文蓝海挖掘 + 全网热点研究双视角 ===== */}
      <TopicHotspotRadarPanel
        books={filteredBooks}
        onOpenCrossPlatform={() => openWorkspaceTab(navigate, '/ranking/cross-platform', '全网趋势与机会', 'page:/ranking/cross-platform')}
        modelId={currentModelId || undefined}
        onSendToIncubation={async (card) => {
          // 旧实现跳 /incubation（不存在）且 seedPrompt 没有任何接收方 ⇒ 404 + 上下文丢失。
          // 现在真实创建项目、保存题材卡，再进入 /incubate/:id/workspace，
          // 同时把完整需求放进统一 AI 助手的 pendingPrompt。
          try {
            const project = await createProject();
            await updateProject(project.project_id, buildTopicProjectPatch(card));
            const sourceResult = await appendSourceCards(project.project_id, [buildTopicSourceCard(card)]);
            if (sourceResult && sourceResult.ok === false) {
              message.warning('项目已创建，但题材卡保存失败；请在 AI 对话中重新发送题材信息');
            }
            useGlobalAIAssistantStore.getState().setPendingPrompt(buildTopicSeedPrompt(card));
            message.success(`已将「${card.topic}」送入孵化项目`);
            navigate(`/incubate/${project.project_id}/workspace`);
          } catch (e: any) {
            message.error(`送入孵化失败：${e?.message || '请稍后重试'}`);
          }
        }}
      />

      {/* ===== 作品卡片网格 ===== */}
      <Spin spinning={isLoading}>
        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))',
          gap: 12,
          alignContent: 'start',
        }}>
          {pagedBooks.map(book => (
            <div key={book.id}>
              <Card
                hoverable
                styles={{ body: { padding: 0 } }}
                style={{
                  borderRadius: 'var(--ds-radius-control)',
                  border: `1px solid ${styles.cardBorder}`,
                  background: styles.cardBg,
                  height: '100%',
                  overflow: 'hidden',
                  cursor: 'pointer',
                  transition: 'border-color 0.2s, box-shadow 0.2s',
                }}
                onClick={() => showBookDetail(book)}
              >
                {/* 卡片主体 */}
                <div style={{ display: 'flex', flexDirection: 'column', padding: 12, gap: 10 }}>
                  {/* 左右分布：封面 + 信息 */}
                  <div style={{ display: 'flex', gap: 12 }}>
                  {/* 左侧：封面图 + 排名 */}
                  <div style={{ display: 'flex', flexDirection: 'column', flexShrink: 0 }}>
                    <div
                      style={{ position: 'relative', width: 85, height: 114, cursor: 'pointer' }}
                      title="点击查看作品详情"
                      onClick={(e) => { e.stopPropagation(); showBookDetail(book); }}
                    >
                      {/* 底层常驻渐变占位图：无封面或图片加载失败时自动露出，避免卡片左侧塌陷 */}
                      <div style={{
                        width: 85, height: 114, borderRadius: 6,
                        background: getCoverGradient(book.rank, isDark),
                        display: 'flex', alignItems: 'center', justifyContent: 'center',
                        boxShadow: 'var(--ds-shadow-card)',
                        transition: 'transform 0.2s',
                      }}>
                        <BookOutlined style={{ color: 'var(--ds-text-inverse)', fontSize: 28 }} />
                      </div>
                      {book.coverUrl ? (
                        <img
                          key={book.coverUrl}
                          src={bookCoverSrc(book.coverUrl)}
                          alt={book.name}
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          style={{
                            position: 'absolute', inset: 0,
                            width: 85, height: 114, objectFit: 'cover',
                            borderRadius: 6,
                            boxShadow: 'var(--ds-shadow-card)',
                            transition: 'transform 0.2s',
                          }}
                          onMouseEnter={(e) => { (e.currentTarget as HTMLElement).style.transform = 'scale(1.03)'; }}
                          onMouseLeave={(e) => { (e.currentTarget as HTMLElement).style.transform = 'scale(1)'; }}
                          onLoad={(e) => {
                            (e.currentTarget as HTMLImageElement).style.display = 'block';
                          }}
                          onError={(e) => {
                            (e.currentTarget as HTMLImageElement).style.display = 'none';
                          }}
                        />
                      ) : null}
                      {/* 排名徽章 */}
                      <div style={{
                        position: 'absolute', top: -6, left: -6,
                        width: 24, height: 24, borderRadius: '50%',
                        background: getRankColor(book.rank),
                        color: 'var(--ds-text-inverse)', fontSize: 11, fontWeight: 700,
                        display: 'flex', alignItems: 'center', justifyContent: 'center',
                        boxShadow: 'var(--ds-shadow-subtle)',
                        border: '2px solid ' + styles.cardBg,
                      }}>
                        {book.rank}
                      </div>
                    </div>
                  </div>

                  {/* 右侧：书名 + 纵向信息 */}
                  <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}>
                    {/* 状态标签行 */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4, flexWrap: 'wrap' }}>
                      {book.category && (
                        <Tag
                          style={{
                            borderRadius: 'var(--ds-radius-control)',
                            fontSize: 11,
                            background: styles.tagBg,
                            borderColor: styles.tagBorder,
                            color: styles.textSecondary,
                            margin: 0,
                          }}
                        >
                          {book.category}
                        </Tag>
                      )}
                      <Tag
                        color={book.status === '连载中' ? 'processing' : 'success'}
                        style={{ borderRadius: 'var(--ds-radius-control)', fontSize: 11, margin: 0 }}
                      >
                        {book.status}
                      </Tag>
                      {book.rankChange !== 0 ? (
                        <Tag color={book.rankChange > 0 ? 'success' : 'error'} style={{ fontSize: 11, margin: 0 }}>
                          {book.rankChange > 0 ? `↑${book.rankChange}` : `↓${Math.abs(book.rankChange)}`}
                        </Tag>
                      ) : (book.heatTrend === 'up' || book.heatTrend === 'down') ? (
                        <Tag color={book.heatTrend === 'up' ? 'success' : 'error'} style={{ fontSize: 11, margin: 0 }}>
                          {book.heatTrend === 'up' ? '↑上升' : '↓下降'}
                        </Tag>
                      ) : null}
                    </div>

                    {/* 书名 - 可点击查看详情 */}
                    <div
                      style={{
                        color: styles.textPrimary,
                        fontSize: 14,
                        fontWeight: 600,
                        lineHeight: '20px',
                        marginBottom: 4,
                        wordBreak: 'break-all',
                        cursor: 'pointer',
                        transition: 'color 0.2s',
                      }}
                      onMouseEnter={(e) => { (e.currentTarget as HTMLElement).style.color = styles.accent; }}
                      onMouseLeave={(e) => { (e.currentTarget as HTMLElement).style.color = styles.textPrimary; }}
                      onClick={(e) => { e.stopPropagation(); showBookDetail(book); }}
                      title="点击查看作品详情与完整简介"
                    >
                      {book.name}
                    </div>

                    {/* 作品简介（点击查看详情弹窗） */}
                    {book.description && (
                      <Text
                        type="secondary"
                        style={{
                          fontSize: 12, lineHeight: '18px',
                          display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical',
                          overflow: 'hidden', textOverflow: 'ellipsis',
                          maxHeight: 37,
                          marginBottom: 6,
                          color: styles.textSecondary,
                          cursor: 'pointer',
                        }}
                        onClick={(e) => { e.stopPropagation(); showBookDetail(book); }}
                        title="点击查看作品详情与完整简介"
                      >
                        {book.description}
                      </Text>
                    )}

                    {/* 纵向排列信息 */}
                    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', justifyContent: 'flex-end', gap: 3 }}>
                      {/* 作者 + 权重徽章 */}
                      <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          <UserOutlined style={{ marginRight: 4 }} />
                          {book.author}
                        </Text>
                        {(() => {
                          const badge = getBookHeatBadge(book.readCount || 0, heatCutoffs);
                          if (!badge) return null;
                          return (
                            <Tooltip title={badge.tip}>
                              <Tag style={{
                                fontSize: 11, lineHeight: '14px', padding: '0 4px',
                                borderRadius: 4, margin: 0,
                                background: badge.color + '15', color: badge.color,
                                border: `1px solid ${badge.color}30`,
                              }}>
                                <FireOutlined style={{ marginRight: 2 }} />{badge.text}
                              </Tag>
                            </Tooltip>
                          );
                        })()}
                      </div>

                      {/* 在读人数（万） */}
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        <EyeOutlined style={{ marginRight: 4 }} />
                        {formatReadCount(book.readCount)}{book.heatLabel || '热度'}
                      </Text>

                      {/* 字数（万） */}
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        <ReadOutlined style={{ marginRight: 4 }} />
                        {book.wordCount}
                      </Text>
                    </div>
                  </div>
                </div>

                {/* 操作按钮栏 */}
                <div style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 4,
                  marginTop: 2,
                  paddingTop: 8,
                  borderTop: '1px solid var(--ds-border)',
                  flexWrap: 'wrap',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 2 }}>
                    <Tooltip title="查看作品详情、完整简介与AI解构">
                      <Button
                        type="link"
                        size="small"
                        style={{ fontSize: 11, color: styles.accent, padding: '0 4px', fontWeight: 600 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          showBookDetail(book);
                        }}
                      >
                        详情
                      </Button>
                    </Tooltip>
                    <Button
                      type="link"
                      size="small"
                      style={{ fontSize: 11, color: styles.accent, padding: '0 4px' }}
                      onClick={(e) => {
                        e.stopPropagation();
                        void handlePreviewRead(book.id, book.name, book.author);
                      }}
                    >
                      阅读
                    </Button>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                    {(book.platform || 'fanqie') === 'fanqie' && (
                    <Tooltip title="拆书解构：AI 拆书解构本书的爆款结构（卖点 / 爽点 / 节奏）">
                      <Button
                        type="primary"
                        size="small"
                        icon={<RobotOutlined />}
                        style={{
                          background: styles.accent, borderColor: styles.accent,
                          borderRadius: 4, fontSize: 11, height: 22, padding: '0 6px',
                        }}
                        onClick={(e) => { e.stopPropagation(); handleAiBookAnalysis(book); }}
                      >
                        拆书
                      </Button>
                    </Tooltip>
                    )}
                    <Tooltip title="保存为「对标作品」资产到灵感暂存箱">
                      <Button
                        size="small"
                        icon={<ExperimentOutlined />}
                        style={{
                          borderRadius: 4, fontSize: 11, height: 22, padding: '0 6px',
                          borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)',
                        }}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleSaveBenchmark({
                            book_id: book.id,
                            name: book.name,
                            author: book.author || '',
                            category: book.category || '',
                            platform: selectedPlatform || 'fanqie',
                            heat: book.readCount || 0,
                            description: book.description || '',
                          });
                        }}
                      >
                        +对标
                      </Button>
                    </Tooltip>
                    <Tooltip title="下载全本小说到本地（与暂存箱保存路径一致）">
                      <Button
                        size="small"
                        icon={<DownloadOutlined />}
                        style={{
                          borderRadius: 4, fontSize: 11, height: 22, padding: '0 6px',
                          borderColor: 'var(--ds-success)', color: 'var(--ds-success)',
                        }}
                        onClick={async (e) => {
                          e.stopPropagation();
                          const rawId = (book.id || '').replace(/^fanqie_/, '');
                          const isExternal = /^(qidian|faloo|jjwxc|yanyan)_[A-Za-z0-9_-]+$/.test(rawId);
                          if (!isExternal && rawId.length < 10) {
                            message.warning('该书籍缺少有效的平台ID，无法下载');
                            return;
                          }
                          try {
                            await downloadWithProgress(rawId, book.name, book.author, book.description);
                          } catch {
                            showGuidance('下载启动失败，请稍后重试');
                          }
                        }}
                      >
                        下载
                      </Button>
                    </Tooltip>
                  </div>
                </div>
              </div>
            </Card>
            </div>
          ))}
        </div>
        {pagedBooks.length === 0 && (
          <div style={{ padding: '24px 0' }}>
            {/* V27.0：三种"空"分开说。原来一律「暂无数据」，
                后端挂了、这个榜确实没书、搜索没匹配上，看起来是同一件事。 */}
            {lastError ? (
              authRequiredHint ? (
                // 「需要登录」是预期状态，不是加载失败：用提示卡 + 连接入口，不挂红字
                <Alert
                  type="info"
                  showIcon
                  icon={<LoginOutlined />}
                  style={{ textAlign: 'left' }}
                  message="还没有连接红果短剧创作者中心"
                  description="点页面顶栏「连接短剧创作者」登录一次，榜单会自动同步到这里。"
                />
              ) : (
                <Alert
                  type="warning"
                  showIcon
                  style={{ textAlign: 'left' }}
                  message="榜单还没同步下来"
                  description="本地还没有这个榜的数据，点页面右上角「同步」同步一次就会有。"
                />
              )
            ) : rankedBooks.length === 0 ? (
              <EmptyState icon="trending" title={`「${selectedSubCategory || '当前'}」这个榜还没有书目`} description="通常是还没同步过，点页面右上角「同步」同步一次就会有。" />
            ) : (
              <EmptyState icon="trending" title={`没有匹配「${searchText}」的书目`} description={`当前榜共 ${rankedBooks.length} 本。`} size="compact" />
            )}
          </div>
        )}
      </Spin>

      {/* ===== 分页 ===== */}
      {filteredBooks.length > pageSize && (
        <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 12, marginTop: 24 }}>
          <Button
            disabled={currentPage <= 1}
            onClick={() => setCurrentPage(p => p - 1)}
            icon={<LeftOutlined />}
            style={{ borderRadius: '50%' }}
          />
          <Space size={4}>
            {Array.from({ length: Math.min(Math.ceil(filteredBooks.length / pageSize), 7) }, (_, i) => {
              const page = i + 1;
              return (
                <Button
                  key={page}
                  type={currentPage === page ? 'primary' : 'text'}
                  size="small"
                  style={{
                    width: 32, height: 32,
                    borderRadius: '50%',
                    background: currentPage === page ? styles.accent : 'transparent',
                    borderColor: currentPage === page ? styles.accent : styles.cardBorder,
                    color: currentPage === page ? 'var(--ds-text-inverse)' : styles.textSecondary,
                  }}
                  onClick={() => setCurrentPage(page)}
                >
                  {page}
                </Button>
              );
            })}
          </Space>
          <Button
            disabled={currentPage >= Math.ceil(filteredBooks.length / pageSize)}
            onClick={() => setCurrentPage(p => p + 1)}
            icon={<RightOutlined />}
            style={{ borderRadius: '50%' }}
          />
          <Text type="secondary" style={{ fontSize: 12, marginLeft: 8 }}>
            共 {filteredBooks.length} 部
          </Text>
        </div>
      )}

      {/* ===== 弹窗 ===== */}
      {renderBookModal()}

      {/* AI 提示词统一配置弹窗 */}

      {/* V10 搜索结果独立弹窗 — 不影响底层分类书籍列表 */}
      <Modal
        destroyOnClose={true}
        centered
        footer={null}
        width={620}
        title={
          <Space>
            <SearchOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>搜索结果</span>
            {(searchResults.length > 0 || authorSearchResults.length > 0) && (
              <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                共 {searchResults.length + authorSearchResults.length} 条
              </span>
            )}
          </Space>
        }
        open={searchDrawerOpen}
        onCancel={() => setSearchDrawerOpen(false)}
        styles={{ body: { padding: '12px 4px', maxHeight: '72vh', overflowY: 'auto' } }}
      >
        {/* 抽屉顶部内置搜索框 + 搜索历史记录 */}
        <div
          style={{
            marginBottom: 12,
            paddingBottom: 10,
            borderBottom: '1px solid var(--ds-border)',
          }}
        >
          <Search
            placeholder="输入作品名或作者名搜索..."
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            onSearch={(value) => {
              const keyword = (value || '').trim();
              if (!keyword) return;
              setSearchText(keyword);
              setSearchHistory(addFanqieSearchHistory(keyword));
              setSelectedBookIds(new Set());
              searchBooks(keyword, selectedPlatform);
              searchAuthor(keyword, selectedPlatform);
            }}
            enterButton="搜索"
            loading={searchLoading || authorSearchLoading}
            allowClear
          />
          {searchHistory.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>搜索记录：</Text>
              {searchHistory.slice(0, 10).map((item) => (
                <Tag
                  key={item}
                  closable
                  onClose={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setSearchHistory(removeFanqieSearchHistory(item));
                  }}
                  onClick={() => {
                    setSearchText(item);
                    setSearchHistory(addFanqieSearchHistory(item));
                    setSelectedBookIds(new Set());
                    searchBooks(item, selectedPlatform);
                    searchAuthor(item, selectedPlatform);
                  }}
                  style={{ cursor: 'pointer', margin: 0, fontSize: 12 }}
                >
                  {item}
                </Tag>
              ))}
              <Button
                type="link"
                size="small"
                icon={<DeleteOutlined />}
                onClick={() => setSearchHistory(clearFanqieSearchHistory())}
                style={{ padding: '0 4px', fontSize: 12, height: 20 }}
              >
                清空
              </Button>
            </div>
          )}
        </div>

        <Spin spinning={searchLoading || authorSearchLoading} tip="正在检索本地数据库与源站...">
          <div
            style={{
              minHeight:
                (searchLoading || authorSearchLoading) &&
                searchResults.length === 0 &&
                authorSearchResults.length === 0
                  ? 'calc(100vh - 220px)'
                  : 240,
            }}
          >
          {/* ===== 作者信息卡片 ===== */}
          {searchedAuthorInfo && (
            <Card
              size="small"
              style={{
                marginBottom: 12,
                borderRadius: 'var(--ds-radius-control)',
                background: isDark
                  ? 'var(--ds-surface-elevated)'
                  : 'var(--ds-surface-elevated)',
                border: '1px solid var(--ds-accent-soft)',
              }}
            >
              <div style={{ display: 'flex', gap: 14, alignItems: 'flex-start' }}>
                {/* 作者头像 */}
                <div style={{ position: 'relative', flexShrink: 0 }}>
                  {searchedAuthorInfo.avatar_url && !searchedAuthorInfo.avatar_url.endsWith('url=') ? (
                    <Avatar
                      size={64}
                      src={searchedAuthorInfo.avatar_url}
                      style={{ background: styles.accent }}
                      icon={<UserOutlined style={{ fontSize: 28 }} />}
                    >
                      {searchedAuthorInfo.name?.charAt(0) || '?'}
                    </Avatar>
                  ) : (
                    <Avatar
                      size={64}
                      style={{ background: styles.accent }}
                      icon={<UserOutlined style={{ fontSize: 28 }} />}
                    >
                      {searchedAuthorInfo.name?.charAt(0) || '?'}
                    </Avatar>
                  )}
                  {/* 作者实力评级徽章（多维评分：字数/产出/上榜/人气） */}
                  <Tooltip title={`作者实力评级：${searchedAuthorInfo.tier || '新锐作者'}（综合字数、产出、上榜、人气多维评分）`}>
                  <div style={{
                    position: 'absolute', bottom: -4, right: -4,
                    background: styles.accent, color: 'var(--ds-text-inverse)',
                    fontSize: 11, fontWeight: 700,
                    padding: '2px 6px', borderRadius: 'var(--ds-radius-small)',
                    boxShadow: 'var(--ds-shadow-subtle)',
                    whiteSpace: 'nowrap',
                  }}>
                    <FireOutlined style={{ marginRight: 2 }} />
                    {searchedAuthorInfo.tier || '新锐作者'}
                  </div>
                  </Tooltip>
                </div>
                {/* 作者信息 */}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                    <Text strong style={{ fontSize: 16, color: styles.textPrimary }}>
                      {searchedAuthorInfo.name}
                    </Text>
                    <Tag color="blue" style={{ fontSize: 11 }}>
                      {searchedAuthorInfo.platform || selectedPlatform}
                    </Tag>
                  </div>
                  <Row gutter={16} style={{ marginBottom: 6 }}>
                    <Col span={6}>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        <BookOutlined style={{ marginRight: 4 }} />
                        {searchedAuthorInfo.works_count || 0} 本
                      </Text>
                    </Col>
                    <Col span={6}>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        <ReadOutlined style={{ marginRight: 4 }} />
                        {((searchedAuthorInfo.total_words || 0) / 10000).toFixed(1)}万字
                      </Text>
                    </Col>
                    <Col span={6}>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        <UserOutlined style={{ marginRight: 4 }} />
                        {((searchedAuthorInfo.fans_count || 0) / 10000).toFixed(1)}万粉
                      </Text>
                    </Col>
                    <Col span={6}>
                      <Tag color="success" style={{ fontSize: 11 }}>
                        已完结 {searchedAuthorInfo.completed_count || 0} 本
                      </Tag>
                    </Col>
                  </Row>
                  {searchedAuthorInfo.introduction && (
                    <Text type="secondary" style={{ fontSize: 12, display: '-webkit-box',
                      WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                      {searchedAuthorInfo.introduction}
                    </Text>
                  )}
                </div>
              </div>
            </Card>
          )}

          {/* ===== 作者搜索结果书籍列表 ===== */}
          {authorSearchResults.length > 0 && (
            <div style={{ marginBottom: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', margin: '8px 0', flexWrap: 'wrap', gap: 8 }}>
                <Text style={{ fontSize: 12, color: styles.textSecondary }}>
                  作者作品 ({authorSearchResults.length} 本){selectedBookIds.size > 0 ? ` · 已选 ${selectedBookIds.size} 本` : ''}
                </Text>
                <Space size={4}>
                  <Tooltip title="批量拆书解构：对选中作品逐一做爆款结构拆书解构（卖点 / 爽点 / 节奏）">
                  <Button
                    size="small"
                    icon={<RobotOutlined />}
                    disabled={selectedBookIds.size === 0 || batchLoading}
                    loading={batchLoading}
                    onClick={handleBatchDeconstruction}
                    style={{ fontSize: 11, height: 24, padding: '0 6px', borderRadius: 4 }}
                  >
                    批量拆书解构
                  </Button>
                  </Tooltip>
                  <Tooltip title="批量评级：对选中作品的作者做实力评级（多维评分给出段位）">
                  <Button
                    size="small"
                    icon={<UserOutlined />}
                    disabled={selectedBookIds.size === 0 || batchLoading}
                    loading={batchLoading}
                    onClick={handleBatchProfile}
                    style={{ fontSize: 11, height: 24, padding: '0 6px', borderRadius: 4, color: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
                  >
                    批量评级
                  </Button>
                  </Tooltip>
                  <Button
                    size="small"
                    disabled={authorSearchResults.length === 0 || batchLoading}
                    onClick={toggleSelectAll}
                    style={{ fontSize: 11, height: 24, padding: '0 6px', borderRadius: 4 }}
                  >
                    {selectedBookIds.size === authorSearchResults.length && authorSearchResults.length > 0 ? '取消全选' : '全选'}
                  </Button>
                </Space>
              </div>
              <Row gutter={[8, 8]}>
                {authorSearchResults.map((book: any, idx: number) => {
                  const rankedBook: RankedBook = {
                    id: book.platform_book_id || '',
                    rank: book.current_rank || book.rank || (idx + 1),
                    name: book.title || '',
                    author: book.author || '',
                    category: book.category || '',
                    wordCount: book.word_count ? `${(book.word_count / 10000).toFixed(1)}万` : '0',
                    status: (book.status === '完本' ? '已完结' : '连载中') as '连载中' | '已完结',
                    platform: book.platform || selectedPlatform,
                    readCount: book.heat || book.read_count || 0,
                    heatLabel: book.heat_label || book.heatLabel || undefined,
                    rankChange: 0,
                    lastChapter: book.last_chapter_title || '',
                    coverUrl: book.cover_url
                      ? `/api/ranking/proxy-image?url=${encodeURIComponent(book.cover_url)}`
                      : '',
                    description: book.synopsis || '',
                    lastUpdated: book.updated_at || new Date().toISOString(),
                  };
                  const bookId = book.platform_book_id || '';
                  const isSelected = selectedBookIds.has(bookId);
                  return (
                    <Col span={24} key={`author_${book.platform_book_id || idx}`}>
                      <Card
                        size="small"
                        hoverable
                        onClick={() => showBookDetail(rankedBook)}
                        style={{
                          borderRadius: 'var(--ds-radius-small)',
                          border: isSelected ? '2px solid var(--ds-accent)' : '1px solid var(--ant-color-border)',
                          background: isSelected ? 'var(--ds-accent-soft)' : 'var(--ant-color-bg-container)',
                          position: 'relative',
                          cursor: 'pointer',
                        }}
                      >
                        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
                          {/* 多选 Checkbox — 左侧，不遮挡内容 */}
                          <div style={{ paddingTop: 10, flexShrink: 0 }} onClick={(e) => e.stopPropagation()}>
                            <Checkbox
                              checked={isSelected}
                              onChange={() => toggleBookSelection(bookId)}
                            />
                          </div>
                          <div style={{ display: 'flex', gap: 10, flex: 1, minWidth: 0 }}>
                          {/* 封面图 */}
                          <div style={{ position: 'relative', flexShrink: 0 }}>
                            {rankedBook.coverUrl ? (
                              <img
                                src={rankedBook.coverUrl}
                                alt=""
                                style={{ width: 50, height: 68, borderRadius: 4, objectFit: 'cover' }}
                                onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                              />
                            ) : (
                              <div style={{
                                width: 50, height: 68, borderRadius: 4,
                                background: getCoverGradient(rankedBook.rank, isDark),
                                display: 'flex', alignItems: 'center', justifyContent: 'center',
                                color: 'var(--ds-text-inverse)', fontWeight: 'bold', fontSize: 18,
                              }}>
                                {rankedBook.rank}
                              </div>
                            )}
                            {/* 排名徽章 */}
                            <div style={{
                              position: 'absolute', top: -4, left: -4,
                              width: 20, height: 20, borderRadius: '50%',
                              background: getRankColor(rankedBook.rank),
                              color: 'var(--ds-text-inverse)', fontSize: 11, fontWeight: 700,
                              display: 'flex', alignItems: 'center', justifyContent: 'center',
                              border: '1px solid var(--ant-color-bg-container)',
                            }}>
                              {rankedBook.rank}
                            </div>
                          </div>
                          {/* 书籍信息 */}
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4,
                              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: styles.textPrimary }}>
                              {book.title}
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 2 }}>
                              <span style={{ fontSize: 12, color: styles.textSecondary }}>
                                {book.author} · {book.category}
                              </span>
                              {/* 作者实力段位徽章（同一作者，取评级结果） */}
                              {(() => {
                                const tierBadge = getTierBadge(searchedAuthorInfo?.tier);
                                const heatBadge = getBookHeatBadge(rankedBook.readCount || 0, authorHeatCutoffs);
                                const badge = tierBadge || heatBadge;
                                // V27.0：在读没取到且作者无评级 → 不发徽章（原来会拿 null.color 崩）
                                if (!badge) return null;
                                return (
                                  <Tooltip title={tierBadge ? `作者实力评级：${searchedAuthorInfo?.tier}（综合字数/产出/上榜/人气多维评分）` : heatBadge?.tip}>
                                    <Tag style={{
                                      fontSize: 11, lineHeight: '14px', padding: '0 4px',
                                      borderRadius: 4, margin: 0,
                                      background: badge.color + '15', color: badge.color,
                                      border: `1px solid ${badge.color}30`,
                                    }}>
                                      <FireOutlined style={{ marginRight: 2 }} />{badge.text}
                                    </Tag>
                                  </Tooltip>
                                );
                              })()}
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 4 }}>
                              <span><EyeOutlined style={{ marginRight: 2 }} />{rankedBook.readCount ? `${formatReadCount(rankedBook.readCount)}${rankedBook.heatLabel || '热度'}` : '暂无热度数据'}</span>
                              <span><ReadOutlined style={{ marginRight: 2 }} />{rankedBook.wordCount}</span>
                              <Tag style={{ fontSize: 11, lineHeight: '14px', padding: '0 4px', borderRadius: 4, margin: 0,
                                color: rankedBook.status === '已完结' ? 'var(--ds-success)' : 'var(--ds-info)',
                                borderColor: rankedBook.status === '已完结' ? 'var(--ds-success)' : 'var(--ds-info)',
                                background: rankedBook.status === '已完结' ? 'var(--ds-success-soft)' : 'var(--ds-info-soft)',
                              }}>{rankedBook.status}</Tag>
                            </div>
                            {/* 操作按钮 */}
                            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                              <Button
                                type="link"
                                size="small"
                                style={{ fontSize: 11, color: styles.accent, padding: '0 4px', fontWeight: 600 }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  showBookDetail(rankedBook);
                                }}
                              >
                                详情
                              </Button>
                              <Button
                                type="link"
                                size="small"
                                style={{ fontSize: 11, color: styles.textSecondary, padding: '0 4px' }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  // 应用内试读前十章（不直接跳番茄）
                                  void handlePreviewRead(book.platform_book_id || book.id, book.title || rankedBook.name, book.author);
                                }}
                              >
                                阅读
                              </Button>
                              <Tooltip title="拆书解构：AI 拆书解构本书的爆款结构（卖点 / 爽点 / 节奏）">
                              <Button
                                type="primary"
                                size="small"
                                icon={<RobotOutlined />}
                                style={{ background: styles.accent, borderColor: styles.accent, fontSize: 11, height: 22, padding: '0 6px', borderRadius: 4 }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleAiBookAnalysis(rankedBook);
                                  setSearchDrawerOpen(false);
                                }}
                              >
                                拆书解构
                              </Button>
                              </Tooltip>
                              <Tooltip title="评级：对该作者做实力评级（多维评分给出段位）">
                              <Button
                                size="small"
                                icon={<UserOutlined />}
                                style={{ borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)', fontSize: 11, height: 22, padding: '0 6px', borderRadius: 4 }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setSelectedBookIds(new Set());
                                  searchAuthor(book.author, selectedPlatform);
                                }}
                              >
                                评级
                              </Button>
                              </Tooltip>
                              <Tooltip title="保存为「对标作品」资产到灵感暂存箱（收藏≠进融合工作台，去向由作者在灵感箱主动选择）">
                              <Button
                                size="small"
                                icon={<ExperimentOutlined />}
                                style={{
                                  borderRadius: 4, fontSize: 11, height: 22, padding: '0 6px',
                                  borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)',
                                }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  // +对标 = 保存为「对标作品」资产到灵感暂存箱（收藏≠进融合工作台，去向由作者在灵感箱主动选择）
                                  void handleSaveBenchmark({
                                    book_id: rankedBook.id,
                                    name: rankedBook.name,
                                    author: rankedBook.author || '',
                                    category: rankedBook.category || '',
                                    platform: selectedPlatform || 'fanqie',
                                    heat: rankedBook.readCount || 0,
                                    description: rankedBook.description || '',
                                  });
                                }}
                              >
                                +对标
                              </Button>
                              </Tooltip>
                            </div>
                          </div>
                          </div>
                        </div>
                      </Card>
                    </Col>
                  );
                })}
              </Row>
            </div>
          )}

          {/* ===== 搜索结果书籍列表 ===== */}
          {searchResults.length > 0 && (
            <div>
              <Divider style={{ margin: '8px 0', fontSize: 12, color: styles.textSecondary }}>
                相关作品 ({searchResults.length} 本)
              </Divider>
              <Row gutter={[8, 8]}>
                {searchResults.map((book: any, idx: number) => {
                  const rankedBook: RankedBook = {
                    id: book.platform_book_id || '',
                    rank: book.current_rank || book.rank || (idx + 1),
                    name: book.title || '',
                    author: book.author || '',
                    category: book.category || '',
                    wordCount: book.word_count ? `${(book.word_count / 10000).toFixed(1)}万` : '0',
                    status: (book.status === '完本' ? '已完结' : '连载中') as '连载中' | '已完结',
                    platform: book.platform || selectedPlatform,
                    readCount: book.heat || 0,
                    heatLabel: book.heat_label || book.heatLabel || undefined,
                    rankChange: 0,
                    lastChapter: book.last_chapter_title || '',
                    coverUrl: book.cover_url
                      ? `/api/ranking/proxy-image?url=${encodeURIComponent(book.cover_url)}`
                      : '',
                    description: book.synopsis || '',
                    lastUpdated: book.updated_at || new Date().toISOString(),
                  };
                  const bookId = book.platform_book_id || '';
                  const isSelected = selectedBookIds.has(bookId);
                  return (
                    <Col span={24} key={`search_${book.platform_book_id || idx}`}>
                      <Card
                        size="small"
                        hoverable
                        onClick={() => showBookDetail(rankedBook)}
                        style={{
                          borderRadius: 'var(--ds-radius-small)',
                          border: isSelected ? '2px solid var(--ds-accent)' : '1px solid var(--ant-color-border)',
                          background: isSelected ? 'var(--ds-accent-soft)' : 'var(--ant-color-bg-container)',
                          position: 'relative',
                          cursor: 'pointer',
                        }}
                      >
                        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
                          {/* 多选 Checkbox — 左侧，不遮挡内容 */}
                          <div style={{ paddingTop: 10, flexShrink: 0 }} onClick={(e) => e.stopPropagation()}>
                            <Checkbox
                              checked={isSelected}
                              onChange={() => toggleBookSelection(bookId)}
                            />
                          </div>
                          <div style={{ display: 'flex', gap: 10, flex: 1, minWidth: 0 }}>
                          {/* 封面图 */}
                          <div style={{ position: 'relative', flexShrink: 0 }}>
                            {rankedBook.coverUrl ? (
                              <img
                                src={rankedBook.coverUrl}
                                alt=""
                                style={{ width: 50, height: 68, borderRadius: 4, objectFit: 'cover' }}
                                onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                              />
                            ) : (
                              <div style={{
                                width: 50, height: 68, borderRadius: 4,
                                background: getCoverGradient(rankedBook.rank, isDark),
                                display: 'flex', alignItems: 'center', justifyContent: 'center',
                                color: 'var(--ds-text-inverse)', fontWeight: 'bold', fontSize: 18,
                              }}>
                                {rankedBook.rank}
                              </div>
                            )}
                            {/* 排名徽章 */}
                            <div style={{
                              position: 'absolute', top: -4, left: -4,
                              width: 20, height: 20, borderRadius: '50%',
                              background: getRankColor(rankedBook.rank),
                              color: 'var(--ds-text-inverse)', fontSize: 11, fontWeight: 700,
                              display: 'flex', alignItems: 'center', justifyContent: 'center',
                              border: '1px solid var(--ant-color-bg-container)',
                            }}>
                              {rankedBook.rank}
                            </div>
                          </div>
                          {/* 书籍信息 */}
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4,
                              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: styles.textPrimary }}>
                              {book.title}
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 2 }}>
                              <span style={{ fontSize: 12, color: styles.textSecondary }}>
                                {book.author} · {book.category}
                              </span>
                              {/* 作者实力段位徽章（按作者聚合评级） */}
                              {(() => {
                                const tier = authorMetadata?.[book.author]?.tier;
                                const tierBadge = getTierBadge(tier);
                                const heatBadge = getBookHeatBadge(rankedBook.readCount || 0, searchHeatCutoffs);
                                const badge = tierBadge || heatBadge;
                                if (!badge) return null;
                                return (
                                  <Tooltip title={tierBadge ? `作者实力评级：${tier}（综合字数/产出/上榜/人气多维评分）` : heatBadge?.tip}>
                                    <Tag style={{
                                      fontSize: 11, lineHeight: '14px', padding: '0 4px',
                                      borderRadius: 4, margin: 0,
                                      background: badge.color + '15', color: badge.color,
                                      border: `1px solid ${badge.color}30`,
                                    }}>
                                      <FireOutlined style={{ marginRight: 2 }} />{badge.text}
                                    </Tag>
                                  </Tooltip>
                                );
                              })()}
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 4 }}>
                              <span><EyeOutlined style={{ marginRight: 2 }} />{rankedBook.readCount ? `${formatReadCount(rankedBook.readCount)}${rankedBook.heatLabel || '热度'}` : '暂无热度数据'}</span>
                              <span><ReadOutlined style={{ marginRight: 2 }} />{rankedBook.wordCount}</span>
                              <Tag style={{ fontSize: 11, lineHeight: '14px', padding: '0 4px', borderRadius: 4, margin: 0,
                                color: rankedBook.status === '已完结' ? 'var(--ds-success)' : 'var(--ds-info)',
                                borderColor: rankedBook.status === '已完结' ? 'var(--ds-success)' : 'var(--ds-info)',
                                background: rankedBook.status === '已完结' ? 'var(--ds-success-soft)' : 'var(--ds-info-soft)',
                              }}>{rankedBook.status}</Tag>
                            </div>
                            {/* 操作按钮 */}
                            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                              <Button
                                type="link"
                                size="small"
                                style={{ fontSize: 11, color: styles.accent, padding: '0 4px', fontWeight: 600 }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  showBookDetail(rankedBook);
                                }}
                              >
                                详情
                              </Button>
                              <Button
                                type="link"
                                size="small"
                                style={{ fontSize: 11, color: styles.textSecondary, padding: '0 4px' }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  // 应用内试读前十章（不直接跳番茄）
                                  void handlePreviewRead(book.platform_book_id || rankedBook.id, rankedBook.name, rankedBook.author);
                                }}
                              >
                                阅读
                              </Button>
                              <Tooltip title="拆书解构：AI 拆书解构本书的爆款结构（卖点 / 爽点 / 节奏）">
                              <Button
                                type="primary"
                                size="small"
                                icon={<RobotOutlined />}
                                style={{ background: styles.accent, borderColor: styles.accent, fontSize: 11, height: 22, padding: '0 6px', borderRadius: 4 }}
                                onClick={() => {
                                  handleAiBookAnalysis(rankedBook);
                                  setSearchDrawerOpen(false);
                                }}
                              >
                                拆书解构
                              </Button>
                              </Tooltip>
                              <Tooltip title="评级：对该作者做实力评级（多维评分给出段位）">
                              <Button
                                size="small"
                                icon={<UserOutlined />}
                                style={{ borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)', fontSize: 11, height: 22, padding: '0 6px', borderRadius: 4 }}
                                onClick={() => {
                                  setSelectedBookIds(new Set());
                                  searchAuthor(book.author, selectedPlatform);
                                }}
                              >
                                评级
                              </Button>
                              </Tooltip>
                              <Tooltip title="保存为「对标作品」资产到灵感暂存箱（收藏≠进融合工作台，去向由作者在灵感箱主动选择）">
                              <Button
                                size="small"
                                icon={<ExperimentOutlined />}
                                style={{
                                  borderRadius: 4, fontSize: 11, height: 22, padding: '0 6px',
                                  borderColor: 'var(--ds-accent)', color: 'var(--ds-accent)',
                                }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  // +对标 = 保存为「对标作品」资产到灵感暂存箱（收藏≠进融合工作台，去向由作者在灵感箱主动选择）
                                  void handleSaveBenchmark({
                                    book_id: rankedBook.id,
                                    name: rankedBook.name,
                                    author: rankedBook.author || '',
                                    category: rankedBook.category || '',
                                    platform: selectedPlatform || 'fanqie',
                                    heat: rankedBook.readCount || 0,
                                    description: rankedBook.description || '',
                                  });
                                }}
                              >
                                +对标
                              </Button>
                              </Tooltip>
                            </div>
                          </div>
                          </div>
                        </div>
                      </Card>
                    </Col>
                  );
                })}
              </Row>
            </div>
          )}

          {/* ===== 空状态 ===== */}
          {searchResults.length === 0 && authorSearchResults.length === 0 && !searchLoading && !authorSearchLoading && (
            <div style={{ textAlign: 'center', padding: '80px 0', color: 'var(--ds-text-tertiary)' }}>
              <SearchOutlined style={{ fontSize: 32, marginBottom: 8, display: 'block' }} />
              未找到相关作品，请尝试其他关键词
            </div>
          )}
          </div>
        </Spin>
      </Modal>


      {/* 红果短剧官方登录：连上后刷新当前榜并触发一次同步，把红果数据入库 */}
      <HongguoAuthModal
        open={hongguoAuthOpen}
        onClose={() => setHongguoAuthOpen(false)}
        onStatusChange={(loggedIn) => {
          setHongguoLoggedIn(loggedIn);
          if (loggedIn) {
            clearRankingCache();
            void fetchRankingData(selectedPlatform, selectedChannel, true);
            void handleTriggerSync();
          }
        }}
      />
    </div>
    </KeepAlive>
  );
}
