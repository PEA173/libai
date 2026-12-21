import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Input, Modal, Select, Spin, Tag, Tooltip } from 'antd';
import {
  ArrowLeftOutlined,
  CompassOutlined,
  GlobalOutlined,
  ReloadOutlined,
  RiseOutlined,
  SearchOutlined,
  SwapOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { client } from '@/api/client';
import { openWorkspaceTab } from '@/utils/openWorkspaceTab';
import { DS_Z } from '@/design-system/tokens/layers';
import { panelWidth } from '@/design-system/layout/panelBounds';
import { bookCoverSrc } from '@/utils/cover';
import { isPlatformAvailable } from '@/lib/platformAvailability';
import { triggerLiveSync } from '@/services/rankingApi';
import { EmptyState } from '@/design-system/feedback';

interface PlatformItem {
  platform: string;
  platformName: string;
  platformShort: string;
  role: string;
  title: string;
  author: string;
  rank: number;
  heat: number;
  words: number;
  category: string;
  rankType: string;
  coverUrl: string;
}

interface TrendPoint {
  date: string;
  value: number;
}

interface IPEntity {
  canonicalId: string;
  canonicalTitle: string;
  author: string;
  matchType: string;
  matchTypeLabel: string;
  originPlatform: string;
  originPlatformName: string;
  platformCount: number;
  totalMatchedBooks: number;
  breakoutScore: number;
  lifecycleStage: string;
  synergyInsight: string;
  platforms: PlatformItem[];
  trend90d: number[];
  trendPoints: TrendPoint[];
}

interface MacroTrajectoryPoint {
  date: string;
  share: number;
  count: number;
}

interface MacroTopBook {
  title: string;
  author: string;
  platform: string;
  platformShort: string;
  rank: number;
  category: string;
}

interface PlatformShareItem {
  platform: string;
  name: string;
  short: string;
  share: number;
  count: number;
}

interface MacroGenreItem {
  genre: string;
  bookCount: number;
  share30d: number;
  share90d: number;
  activeShare: number;
  deltaPct: number;
  trendDirection: string;
  momentumLabel: string;
  trajectoryPoints: number[];
  trajectory: MacroTrajectoryPoint[];
  platformDistribution: Record<string, number>;
  platformDistributionNamed: PlatformShareItem[];
  topBooks: MacroTopBook[];
  strategicAdvice: string;
}

interface DatasetMeta {
  totalBooks: number;
  platformCount: number;
  platforms: Array<{ id: string; name: string; short: string; count: number }>;
  snapshotDays: number;
  dateRange: string;
}

interface MigrationBookSample {
  title: string;
  author: string;
  rank: number;
  category: string;
}

interface MigrationOpportunity {
  id: string;
  trope: string;
  sourcePlatform: string;
  sourcePlatformName: string;
  sourcePlatformShort: string;
  targetPlatform: string;
  targetPlatformName: string;
  targetPlatformShort: string;
  sourceCount: number;
  sourceShare: number;
  targetCount: number;
  targetShare: number;
  stageCode: 'blue_ocean' | 'emerging' | 'high_momentum' | string;
  stageLabel: string;
  opportunityScore: number;
  adaptationTip: string;
  dramaScore?: number;
  dramaTier?: string;
  dramaCostLevel?: string;
  dramaAudienceFit?: string;
  dramaSelectionReason?: string;
  dramaRoiRisk?: string;
  dramaTip?: string;
  sourceBooks: MigrationBookSample[];
  targetBooks: MigrationBookSample[];
}

const MIGRATION_PLATFORM_OPTIONS = [
  { label: '全部平台', value: '' },
  { label: '番茄小说', value: 'fanqie' },
  { label: '七猫小说', value: 'qimao' },
  { label: '起点中文网', value: 'qidian' },
  { label: '飞卢小说', value: 'faloo' },
  { label: '晋江文学城', value: 'jjwxc' },
  { label: '盐言故事', value: 'zhihu_yanyan' },
  { label: '红果短剧', value: 'hongguo' },
].filter((opt) => !opt.value || isPlatformAvailable(opt.value));


// ---- 空因诊断（后端 diagnostics）：空态按真因说话，真没同步才提示同步 ----
export interface MigrationDiagnostics {
  reason: string;
  sourcePlatform?: string;
  targetPlatform?: string;
  sourceBookCount?: number;
  targetBookCount?: number;
  activePlatformCount?: number;
  evaluatedTermCount?: number;
  nearestCandidates?: Array<{
    trope: string; sourceCount: number; sourceShare: number;
    targetCount: number; targetShare: number; shareRatio: number;
  }>;
}

export interface SimpleDiagnostics {
  reason: string;
  totalBooks?: number;
  platformCount?: number;
  search?: string;
  searchMatchedBooks?: number;
  snapshotDays?: number;
}

const PLATFORM_LABELS: Record<string, string> = {
  fanqie: '番茄小说', qimao: '七猫小说', qidian: '起点中文网',
  faloo: '飞卢小说', jjwxc: '晋江文学城', zhihu_yanyan: '盐言故事',
  hongguo: '红果短剧',
};

export function migrationEmptyText(
  diag: MigrationDiagnostics | null,
  meta: DatasetMeta | null,
): string {
  if (!diag) {
    return meta && meta.totalBooks > 0
      ? `已聚合 ${meta.platformCount} 个平台、${meta.totalBooks} 本在榜，但当前筛选下没有达到门槛的跨平台机会，换一组来源/目标平台试试`
      : '暂无跨平台机会数据，请先同步至少 2 个平台的排行榜';
  }
  const src = PLATFORM_LABELS[diag.sourcePlatform || ''] || '来源平台';
  const tgt = PLATFORM_LABELS[diag.targetPlatform || ''] || '目标平台';
  switch (diag.reason) {
    case 'no_database':
    case 'no_books':
      return '本地还没有已同步的榜单数据，请先在排行榜页面同步至少 2 个平台的排行榜';
    case 'insufficient_active_platforms':
      return `当前只有 ${diag.activePlatformCount ?? 0} 个平台样本足够（每平台至少 5 本），请再同步一个平台的排行榜`;
    case 'source_not_active':
      return `${src}在榜样本只有 ${diag.sourceBookCount ?? 0} 本（不足 5 本），先同步${src}排行榜再看迁移机会`;
    case 'target_not_active':
      return `${tgt}在榜样本只有 ${diag.targetBookCount ?? 0} 本（不足 5 本），先同步${tgt}排行榜再看迁移机会`;
    case 'same_platform':
      return '来源与目标是同一个平台，换一个目标平台再看跨平台机会';
    case 'no_evaluated_terms':
      return `${src}样本 ${diag.sourceBookCount ?? 0} 本，但没有出现至少 2 本同题材/热梗的候选词，暂时算不出迁移机会；同步更多${src}榜单后再试`;
    case 'below_threshold': {
      const near = diag.nearestCandidates?.[0];
      const nearText = near
        ? `最接近的是「${near.trope}」：${src} ${near.sourceCount} 本（${near.sourceShare}%） vs ${tgt} ${near.targetCount} 本（${near.targetShare}%），占比差 ${near.shareRatio} 倍，还没到机会门槛。`
        : '';
      return `${src}（${diag.sourceBookCount ?? 0} 本）→ ${tgt}（${diag.targetBookCount ?? 0} 本）已评估 ${diag.evaluatedTermCount ?? 0} 个题材/热梗，暂无达到蓝海/萌芽/高势能差门槛的机会——不是没同步，是两边密度太接近。${nearText}换一组来源/目标平台试试`;
    }
    default:
      return '暂无跨平台机会数据，换一组来源/目标平台试试';
  }
}

export function entitiesEmptyText(
  diag: SimpleDiagnostics | null,
  meta: DatasetMeta | null,
): string {
  if (!diag) {
    return meta && meta.totalBooks === 0
      ? '本地还没有已同步的榜单数据，请先在排行榜页面同步各平台榜单'
      : '未在已同步的榜单中匹配到相关跨平台作品，换个关键词试试';
  }
  switch (diag.reason) {
    case 'no_books':
      return '本地还没有已同步的榜单数据，请先在排行榜页面同步各平台榜单';
    case 'search_no_match':
      return `已同步 ${diag.totalBooks ?? 0} 本在榜书里没有「${diag.search || ''}」相关作品，换个关键词试试`;
    case 'search_no_cross_platform':
      return `找到 ${diag.searchMatchedBooks ?? 0} 本「${diag.search || ''}」相关作品，但都只在单个平台上榜，没有跨平台对齐结果`;
    case 'filtered_by_match_type':
      return '当前类型筛选下没有结果，切回「全部」看看';
    default:
      return `已聚合 ${diag.platformCount ?? 0} 个平台、${diag.totalBooks ?? 0} 本在榜，但暂未发现同书/同作者/热点概念的跨平台对齐，同步更多平台榜单后再试`;
  }
}

export function macroEmptyText(
  diag: SimpleDiagnostics | null,
  meta: DatasetMeta | null,
): string {
  if (!diag) {
    return meta && meta.totalBooks > 0
      ? `已聚合 ${meta.platformCount} 个平台、${meta.totalBooks} 本在榜，但当前周期暂无宏观题材聚合结果`
      : '暂无宏观大盘统计数据，请先同步排行榜数据';
  }
  if (diag.reason === 'no_books') {
    return '本地还没有已同步的榜单数据，请先在排行榜页面同步排行榜数据';
  }
  return `已聚合 ${diag.platformCount ?? 0} 个平台、${diag.totalBooks ?? 0} 本在榜（${diag.snapshotDays ?? 0} 天快照），但当前周期暂无宏观题材聚合结果，同步更多榜单后再试`;
}

/** 空态文案在喊「去同步」时，空态就必须给得出同步入口（边角批2 第12项：
 * 原 antd Empty 只有一句话、无按钮，加载失败 diag 为空时自动同步也不触发，
 * 用户被晾在近隐形的大白卡前）。below_threshold 明说「不是没同步」，不给。 */
export function emptyNeedsSync(text: string): boolean {
  /* 只认祈使式「去同步」短语：「已同步 3004 本里没有…」「不是没同步」不算。 */
  return /请先同步|先同步|再同步|同步至少|同步更多|同步各平台|同步排行榜/.test(text);
}

interface Props {
  open: boolean;
  onClose: () => void;
  /** 以独立工作区标签页（Tab）形态渲染，不再套外层 Modal */
  asPage?: boolean;
}

const MATCH_FILTERS: Array<{ key: string; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'exact_book', label: '同书跨端' },
  { key: 'same_author', label: '同作者跨端' },
  { key: 'concept_ip', label: 'IP / 概念联动' },
  { key: 'multi_board', label: '多榜霸榜' },
];

const BAR_TOKENS = [
  'var(--ds-accent)',
  'var(--ds-info)',
  'var(--ds-success)',
  'var(--ds-warning)',
  'var(--ds-error)',
  'var(--ds-text-tertiary)',
];

const PLATFORM_TAG_COLOR: Record<string, string> = {
  fanqie: 'volcano',
  jjwxc: 'green',
  qimao: 'gold',
  qidian: 'blue',
  faloo: 'purple',
  zhihu_yanyan: 'cyan',
  hongguo: 'magenta',
};

const MATCH_TAG_COLOR: Record<string, string> = {
  exact_book: 'magenta',
  same_author: 'geekblue',
  concept_ip: 'cyan',
  multi_board: 'gold',
};

/** 轻量 SVG 趋势折线图（纯语义令牌，零外部图表依赖） */
const MiniSparkline: React.FC<{
  points: Array<{ date: string; value: number }>;
  unit?: string;
  width?: number;
  height?: number;
  strokeColor?: string;
}> = ({ points, unit = '', width = 148, height = 34, strokeColor = 'var(--ds-accent)' }) => {
  if (!points || points.length < 2) return null;

  const vals = points.map((p) => p.value);
  const minVal = Math.min(...vals);
  const maxVal = Math.max(...vals);
  const span = Math.max(1, maxVal - minVal);
  const padX = 4;
  const padY = 4;
  const innerW = width - padX * 2;
  const innerH = height - padY * 2;

  const coords = points.map((p, idx) => {
    const x = padX + (innerW * idx) / (points.length - 1);
    const y = padY + innerH - ((p.value - minVal) / span) * innerH;
    return { x, y, ...p };
  });

  const polylinePts = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');
  const first = coords[0];
  const last = coords[coords.length - 1];
  const tooltipText = points.map((p) => `${p.date}: ${p.value}${unit}`).join(' → ');

  return (
    <Tooltip title={tooltipText}>
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        style={{ display: 'block', flexShrink: 0, cursor: 'default' }}
      >
        <polyline
          fill="none"
          stroke={strokeColor}
          strokeWidth={1.8}
          strokeLinecap="round"
          strokeLinejoin="round"
          points={polylinePts}
        />
        <circle cx={first.x} cy={first.y} r={2.2} fill={strokeColor} opacity={0.6} />
        <circle cx={last.x} cy={last.y} r={3} fill={strokeColor} />
      </svg>
    </Tooltip>
  );
};

function formatWords(words: number): string {
  if (!words || words <= 0) return '';
  if (words >= 10000) return `${(words / 10000).toFixed(1)}万字`;
  return `${words}字`;
}

function formatHeat(heat: number): string {
  if (!heat || heat <= 0) return '';
  if (heat >= 10000) return `热度 ${(heat / 10000).toFixed(1)}万`;
  return `热度 ${heat}`;
}

export const CrossPlatformIPModal: React.FC<Props> = ({ open, onClose, asPage = false }) => {
  const navigate = useNavigate();
  const [activeTab, setActiveTab] = useState<'entities' | 'migration' | 'macro'>('migration');
  const [searchText, setSearchText] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [matchFilter, setMatchFilter] = useState<string>('all');
  const [period, setPeriod] = useState<'7d' | '30d' | '90d'>('30d');
  const [migSource, setMigSource] = useState<string>('');
  const [migTarget, setMigTarget] = useState<string>('');

  const [loading, setLoading] = useState(false);
  const [entities, setEntities] = useState<IPEntity[]>([]);
  const [hotKeywords, setHotKeywords] = useState<string[]>([]);
  const [macroTrends, setMacroTrends] = useState<MacroGenreItem[]>([]);
  const [migrations, setMigrations] = useState<MigrationOpportunity[]>([]);
  const [meta, setMeta] = useState<DatasetMeta | null>(null);
  const [migDiag, setMigDiag] = useState<MigrationDiagnostics | null>(null);
  const [entDiag, setEntDiag] = useState<SimpleDiagnostics | null>(null);
  const [macroDiag, setMacroDiag] = useState<SimpleDiagnostics | null>(null);
  // 批1B：加载失败明示；有旧数据时标注为上次数据，不冒充本次结果
  const [loadError, setLoadError] = useState<string>('');
  /* 批4B 类别1：样本不足时自动同步所需平台（每组平台每会话一次），
     不再只留一句「请先去排行榜页面手动同步」。 */
  const [autoSyncing, setAutoSyncing] = useState<string>('');
  const autoSyncTriedRef = useRef<Set<string>>(new Set());

  const loadEntities = useCallback(async (kw?: string, force = false) => {
    setLoading(true);
    try {
      const params: Record<string, unknown> = {};
      if (kw && kw.trim()) params.search = kw.trim();
      if (force) params.force = true;
      const res: any = await client.get('/ranking/cross-platform-ip-entities', { params });
      const payload = res?.entities ? res : res?.data ?? {};
      const list = Array.isArray(payload.entities) ? payload.entities : [];
      setEntities(list);
      if (Array.isArray(payload.hotKeywords) && payload.hotKeywords.length > 0) {
        setHotKeywords(payload.hotKeywords);
      }
      if (payload.meta) setMeta(payload.meta);
      setEntDiag(payload.diagnostics ?? null);
      setLoadError('');
    } catch (err) {
      console.warn('[CrossPlatformIPModal] 加载跨平台 IP 失败:', err);
      setLoadError('跨平台 IP 数据加载失败，下方为上次成功加载的数据（如有），请稍后重试');
    } finally {
      setLoading(false);
    }
  }, []);

  const loadMacroTrends = useCallback(async (p: '7d' | '30d' | '90d', force = false) => {
    setLoading(true);
    try {
      const params: Record<string, unknown> = { period: p };
      if (force) params.force = true;
      const res: any = await client.get('/ranking/macro-trend', { params });
      const payload = res?.trends ? res : res?.data ?? {};
      const trends = Array.isArray(payload.trends) ? payload.trends : [];
      setMacroTrends(trends);
      if (payload.meta) setMeta(payload.meta);
      setMacroDiag(payload.diagnostics ?? null);
      setLoadError('');
    } catch (err) {
      console.warn('[CrossPlatformIPModal] 加载宏观大盘失败:', err);
      setLoadError('宏观趋势数据加载失败，下方为上次成功加载的数据（如有），请稍后重试');
    } finally {
      setLoading(false);
    }
  }, []);

  const loadMigrations = useCallback(async (src: string, tgt: string) => {
    setLoading(true);
    try {
      const params: Record<string, unknown> = { limit: 24 };
      if (src) params.source_platform = src;
      if (tgt) params.target_platform = tgt;
      const res: any = await client.get('/ranking/cross-platform-migration', { params });
      const payload = res?.opportunities ? res : res?.data ?? {};
      const list = Array.isArray(payload.opportunities) ? payload.opportunities : [];
      setMigrations(list);
      if (payload.meta) setMeta(payload.meta);
      setMigDiag(payload.diagnostics ?? null);
      setLoadError('');
    } catch (err) {
      console.warn('[CrossPlatformIPModal] 加载跨平台机会失败:', err);
      setLoadError('跨平台机会数据加载失败，下方为上次成功加载的数据（如有），请稍后重试');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    if (activeTab === 'entities') {
      void loadEntities(appliedSearch);
    } else if (activeTab === 'migration') {
      void loadMigrations(migSource, migTarget);
    } else {
      void loadMacroTrends(period);
    }
  }, [open, activeTab, period, appliedSearch, migSource, migTarget, loadEntities, loadMigrations, loadMacroTrends]);

  useEffect(() => {
    if (!open || loading || autoSyncing) return;
    const need = new Set<string>();
    const migReason = migDiag?.reason;
    if (migReason === 'no_database' || migReason === 'no_books' || migReason === 'insufficient_active_platforms') {
      need.add('fanqie'); need.add('qidian');
    }
    if (migReason === 'source_not_active' && migDiag?.sourcePlatform) need.add(migDiag.sourcePlatform);
    if (migReason === 'target_not_active' && migDiag?.targetPlatform) need.add(migDiag.targetPlatform);
    if ((entDiag?.reason === 'no_books' || macroDiag?.reason === 'no_books') && need.size === 0) {
      need.add('fanqie'); need.add('qidian');
    }
    const targets = [...need].filter((id) => isPlatformAvailable(id) && !autoSyncTriedRef.current.has(id));
    if (targets.length === 0) return;
    targets.forEach((id) => autoSyncTriedRef.current.add(id));
    setAutoSyncing(targets.map((id) => PLATFORM_LABELS[id] || id).join('、'));
    void (async () => {
      for (const id of targets) {
        try { await triggerLiveSync(id); } catch { /* 单平台失败不阻塞其余，空态文案仍按真因说话 */ }
      }
      setAutoSyncing('');
      if (activeTab === 'entities') void loadEntities(appliedSearch, true);
      else if (activeTab === 'macro') void loadMacroTrends(period, true);
      else void loadMigrations(migSource, migTarget);
    })();
  }, [open, loading, autoSyncing, migDiag, entDiag, macroDiag, activeTab, appliedSearch, period, migSource, migTarget, loadEntities, loadMacroTrends, loadMigrations]);

  const handleOpenMigrationInsight = (op: MigrationOpportunity) => {
    const focus = `评估将「${op.trope}」热梗/题材从${op.sourcePlatformName}（已有 ${op.sourceCount} 本上榜）迁移到${op.targetPlatformName}（当前 ${op.targetCount} 本）的可行性，并给出针对${op.targetPlatformName}读者的本土化改写方案、书名方向、前三章钩子设计，以及微短剧改编深度评估（拆解为什么易被片方选中改编、改编后数据成败分化与低收益/扑街风险、前3集卡点与控成本策略）`;
    const defaultGender = op.targetPlatform === 'jjwxc' || op.targetPlatform === 'zhihu_yanyan' ? 'female' : 'male';
    const defaultRank = op.targetPlatform === 'fanqie' ? '新书榜' : op.targetPlatform === 'qidian' ? '月票榜' : '热度榜';
    const qs = new URLSearchParams({
      platform: op.targetPlatform,
      rankType: defaultRank,
      gender: defaultGender,
      category: '',
      focus,
    });
    if (!asPage) onClose();
    openWorkspaceTab(navigate, `/ranking/insight?${qs.toString()}`, 'AI 解读', 'page:/ranking/insight');
  };

  const handleSearch = (overrideKw?: string) => {
    const nextKw = typeof overrideKw === 'string' ? overrideKw : searchText;
    setSearchText(nextKw);
    setAppliedSearch(nextKw.trim());
    setMatchFilter('all');
  };

  const filteredEntities = useMemo(() => {
    if (matchFilter === 'all') return entities;
    return entities.filter((e) => e.matchType === matchFilter);
  }, [entities, matchFilter]);

  const matchCounts = useMemo(() => {
    const counts: Record<string, number> = { all: entities.length };
    for (const e of entities) {
      counts[e.matchType] = (counts[e.matchType] || 0) + 1;
    }
    return counts;
  }, [entities]);

  const getBreakoutTag = (score: number, stage: string) => {
    const color = score >= 90 ? 'error' : score >= 80 ? 'warning' : 'processing';
    return (
      <Tag color={color} style={{ margin: 0, borderRadius: 6, fontWeight: 600 }}>
        破圈 {score} · {stage}
      </Tag>
    );
  };

  const periodLabel = period === '7d' ? '近 7 天' : period === '30d' ? '近 30 天' : '近 90 天';

  /* 空态主行动：文案喊同步就给「去同步排行榜」跳 AI 扫榜页（顶栏一体化同步组在那）；
     自动同步进行中则按钮禁用明示，不再让人干等一句提示。 */
  const syncEmptyAction = (text: string) => (emptyNeedsSync(text) ? (
    <Button
      type="primary"
      loading={Boolean(autoSyncing)}
      disabled={Boolean(autoSyncing)}
      style={autoSyncing ? { color: 'var(--ds-text-secondary)' } : undefined}
      onClick={() => { if (!asPage) onClose(); navigate('/market'); }}
    >
      {autoSyncing ? '正在自动同步榜单…' : '去同步排行榜'}
    </Button>
  ) : undefined);

  const headerNode = (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, paddingRight: asPage ? 0 : 28, flexWrap: 'wrap' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 15.5, fontWeight: 700 }}>
        {asPage && (
          <Button
            size="small"
            type="text"
            icon={<ArrowLeftOutlined />}
            onClick={onClose}
            style={{ padding: '0 6px', color: 'var(--ds-text-secondary)', fontWeight: 400 }}
          >
            返回
          </Button>
        )}
        <GlobalOutlined style={{ color: 'var(--ds-accent)' }} />
        <span>全网趋势与跨平台机会</span>
      </div>
      {meta && meta.totalBooks > 0 && (
        <span
          style={{
            fontSize: 11.5,
            fontWeight: 400,
            color: 'var(--ds-text-secondary)',
            background: 'var(--ds-surface-subtle)',
            padding: '2px 10px',
            borderRadius: 99,
          }}
        >
          已聚合 {meta.platformCount} 平台 · {meta.totalBooks.toLocaleString()} 本在榜
          {meta.snapshotDays > 0 ? ` · ${meta.snapshotDays} 天快照` : ''}
        </span>
      )}
    </div>
  );

  const mainBody = (
    <>
      {autoSyncing && (
        <div style={{ marginBottom: 10, padding: '8px 12px', borderRadius: 8, fontSize: 12.5,
          color: 'var(--ds-accent)', border: '1px solid var(--ds-accent)', background: 'var(--ds-accent-soft)' }}>
          榜单样本不足，正在自动同步，同步完会自动刷新本页，不用去排行榜页手动同步。
        </div>
      )}
      {loadError && (
        <div style={{ marginBottom: 10, padding: '8px 12px', borderRadius: 8, fontSize: 12.5,
          color: 'var(--ds-warning)', border: '1px solid var(--ds-warning)', background: 'var(--ds-warning-soft)' }}>
          {loadError}
        </div>
      )}
      {/* 顶栏三功能胶囊切换（与 AI 扫榜统一视觉） */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          marginBottom: 12,
          flexWrap: 'wrap',
        }}
      >
        <div
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
            padding: 3,
            borderRadius: 8,
            background: 'var(--ds-surface-subtle)',
          }}
        >
          {[
            { key: 'migration' as const, label: '跨平台机会', icon: <SwapOutlined /> },
            { key: 'entities' as const, label: '跨平台 IP 对齐', icon: <CompassOutlined /> },
            { key: 'macro' as const, label: '宏观题材大盘', icon: <RiseOutlined /> },
          ].map((tab) => {
            const active = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setActiveTab(tab.key)}
                style={{
                  border: 'none',
                  borderRadius: 6,
                  padding: '5px 12px',
                  fontSize: 13,
                  cursor: 'pointer',
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  background: active ? 'var(--ds-surface)' : 'transparent',
                  color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
                  fontWeight: active ? 600 : 400,
                  boxShadow: active ? 'var(--ds-shadow-xs)' : 'none',
                  transition: 'all 0.15s ease',
                }}
              >
                {tab.icon}
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>

        {/* 右侧上下文操作：实体页显示刷新，大盘页显示周期切换 + 刷新 */}
        {activeTab === 'macro' ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <div
              style={{
                display: 'inline-flex',
                gap: 3,
                padding: 3,
                borderRadius: 8,
                background: 'var(--ds-surface-subtle)',
              }}
            >
              {(
                [
                  { key: '7d', label: '近 7 天' },
                  { key: '30d', label: '近 30 天' },
                  { key: '90d', label: '近 90 天' },
                ] as const
              ).map((opt) => {
                const active = period === opt.key;
                return (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => setPeriod(opt.key)}
                    style={{
                      border: 'none',
                      borderRadius: 6,
                      padding: '3px 10px',
                      fontSize: 12,
                      cursor: 'pointer',
                      background: active ? 'var(--ds-surface)' : 'transparent',
                      color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                      fontWeight: active ? 600 : 400,
                      boxShadow: active ? 'var(--ds-shadow-xs)' : 'none',
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
            <Button
              size="small"
              icon={<ReloadOutlined />}
              onClick={() => void loadMacroTrends(period, true)}
            >
              刷新
            </Button>
          </div>
        ) : (
          meta?.dateRange && (
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
              快照区间：{meta.dateRange}
            </span>
          )
        )}
      </div>

      {activeTab === 'migration' ? (
        <div>
          {/* 跨平台迁移筛选条 */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 10,
              padding: '10px 12px',
              marginBottom: 12,
              borderRadius: 10,
              background: 'var(--ds-surface-subtle)',
              border: '1px solid var(--ds-border)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>热梗来源：</span>
              <Select
                size="small"
                style={{ width: 124 }}
                value={migSource}
                onChange={setMigSource}
                options={MIGRATION_PLATFORM_OPTIONS}
              />
              <SwapOutlined style={{ color: 'var(--ds-text-tertiary)' }} />
              <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>目标平台：</span>
              <Select
                size="small"
                style={{ width: 124 }}
                value={migTarget}
                onChange={setMigTarget}
                options={MIGRATION_PLATFORM_OPTIONS}
              />
              <Button
                size="small"
                icon={<ReloadOutlined />}
                onClick={() => void loadMigrations(migSource, migTarget)}
              >
                刷新
              </Button>
            </div>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
              找出「来源平台已验证高热、目标平台尚属空白或早期」的题材套利机会
            </span>
          </div>

          <Spin spinning={loading}>
            {migrations.length === 0 ? (
              <EmptyState
                className="ds-empty-state-fill"
                icon="trending"
                title="暂无跨平台机会"
                description={migrationEmptyText(migDiag, meta)}
                action={syncEmptyAction(migrationEmptyText(migDiag, meta))}
              />
            ) : (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fill, minmax(420px, 1fr))',
                  gap: 12,
                }}
              >
                {migrations.map((op) => {
                  const stageColor =
                    op.stageCode === 'blue_ocean'
                      ? 'green'
                      : op.stageCode === 'emerging'
                        ? 'blue'
                        : 'gold';
                  return (
                    <div
                      key={op.id}
                      style={{
                        padding: '14px 16px',
                        borderRadius: 10,
                        border: '1px solid var(--ds-border)',
                        background: 'var(--ds-surface)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 10,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <span style={{ fontSize: 15, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                            {op.trope}
                          </span>
                          <Tag color={stageColor} style={{ margin: 0, fontWeight: 600 }}>
                            {op.stageLabel}
                          </Tag>
                        </div>
                        <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--ds-accent)' }}>
                          机会分 {op.opportunityScore}
                        </span>
                      </div>

                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 8,
                          flexWrap: 'wrap',
                          fontSize: 12,
                          color: 'var(--ds-text-secondary)',
                          padding: '6px 10px',
                          borderRadius: 8,
                          background: 'var(--ds-canvas)',
                        }}
                      >
                        <Tag color={PLATFORM_TAG_COLOR[op.sourcePlatform] || 'blue'} style={{ margin: 0 }}>
                          {op.sourcePlatformShort}
                        </Tag>
                        <span>
                          <strong>{op.sourceCount} 本</strong>（{op.sourceShare}%）
                        </span>
                        <span style={{ color: 'var(--ds-text-tertiary)' }}>→</span>
                        <Tag color={PLATFORM_TAG_COLOR[op.targetPlatform] || 'volcano'} style={{ margin: 0 }}>
                          {op.targetPlatformShort}
                        </Tag>
                        <span>
                          <strong>{op.targetCount} 本</strong>（{op.targetShare}%）
                        </span>
                      </div>

                      <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.65 }}>
                        <div>
                          <span style={{ color: 'var(--ds-text-tertiary)' }}>来源爆款：</span>
                          {op.sourceBooks.map((b, i) => (
                            <span key={`${op.id}_sb_${i}`}>
                              {i > 0 ? '、' : ''}《{b.title}》{b.rank > 0 ? `(#${b.rank})` : ''}
                            </span>
                          ))}
                        </div>
                        <div style={{ marginTop: 2 }}>
                          <span style={{ color: 'var(--ds-text-tertiary)' }}>目标竞品：</span>
                          {op.targetBooks.length > 0
                            ? op.targetBooks.map((b, i) => (
                                <span key={`${op.id}_tb_${i}`}>
                                  {i > 0 ? '、' : ''}《{b.title}》{b.rank > 0 ? `(#${b.rank})` : ''}
                                </span>
                              ))
                            : '当前榜单暂无同类上榜（空白窗口）'}
                        </div>
                      </div>

                      <div
                        style={{
                          fontSize: 12,
                          lineHeight: 1.6,
                          color: 'var(--ds-text-secondary)',
                          padding: '8px 10px',
                          borderRadius: 8,
                          borderLeft: '2px solid var(--ds-accent)',
                          background: 'var(--ds-surface-subtle)',
                        }}
                      >
                        {op.adaptationTip}
                      </div>

                      {typeof op.dramaScore === 'number' && (
                        <div
                          style={{
                            fontSize: 11.5,
                            lineHeight: 1.55,
                            color: 'var(--ds-text-secondary)',
                            padding: '7px 10px',
                            borderRadius: 8,
                            border: '1px dashed var(--ds-border)',
                            background: 'var(--ds-canvas)',
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 3 }}>
                            <Tag
                              color={op.dramaScore >= 85 ? 'magenta' : op.dramaScore >= 72 ? 'purple' : 'default'}
                              style={{ margin: 0, fontSize: 11, fontWeight: 600 }}
                            >
                              短剧适配 {op.dramaScore} · {op.dramaTier || '可评估'}
                            </Tag>
                            {op.dramaCostLevel && (
                              <Tag style={{ margin: 0, fontSize: 11 }}>{op.dramaCostLevel}</Tag>
                            )}
                            {op.dramaAudienceFit && (
                              <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>{op.dramaAudienceFit}</Tag>
                            )}
                          </div>
                          {op.dramaSelectionReason && (
                            <div style={{ marginTop: 2 }}>
                              <strong style={{ color: 'var(--ds-text-primary)' }}>选中逻辑：</strong>
                              {op.dramaSelectionReason}
                            </div>
                          )}
                          {op.dramaRoiRisk && (
                            <div style={{ marginTop: 2 }}>
                              <strong style={{ color: 'var(--ds-warning)' }}>数据与收益风险：</strong>
                              {op.dramaRoiRisk}
                            </div>
                          )}
                          {op.dramaTip && (
                            <div style={{ marginTop: 2 }}>
                              <strong style={{ color: 'var(--ds-text-primary)' }}>改编建议：</strong>
                              {op.dramaTip}
                            </div>
                          )}
                        </div>
                      )}

                      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                        <Button
                          size="small"
                          type="primary"
                          ghost
                          icon={<ThunderboltOutlined />}
                          onClick={() => handleOpenMigrationInsight(op)}
                        >
                          AI 拆解改写方案
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Spin>
        </div>
      ) : activeTab === 'entities' ? (
        <div>
          {/* 搜索栏 */}
          <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
            <Input
              placeholder="输入书名、作者、热门 IP 或题材关键词，跨 6 大平台实时检索对齐..."
              prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)' }} />}
              value={searchText}
              onChange={(e) => {
                const val = e.target.value;
                setSearchText(val);
                if (!val.trim() && appliedSearch) {
                  setAppliedSearch('');
                }
              }}
              onPressEnter={() => handleSearch()}
              allowClear
            />
            <Button type="primary" onClick={() => handleSearch()} icon={<SearchOutlined />}>
              跨端检索
            </Button>
            <Button
              icon={<ReloadOutlined />}
              onClick={() => void loadEntities(appliedSearch, true)}
            >
              刷新
            </Button>
          </div>

          {/* 快捷热词 + 匹配类型筛选 */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
              marginBottom: 12,
              flexWrap: 'wrap',
            }}
          >
            {!appliedSearch ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                {MATCH_FILTERS.map((f) => {
                  const active = matchFilter === f.key;
                  const cnt = matchCounts[f.key] || 0;
                  if (f.key !== 'all' && cnt === 0) return null;
                  return (
                    <button
                      key={f.key}
                      type="button"
                      onClick={() => setMatchFilter(f.key)}
                      style={{
                        border: `1px solid ${active ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                        borderRadius: 99,
                        padding: '2px 10px',
                        fontSize: 11.5,
                        cursor: 'pointer',
                        background: active ? 'var(--ds-interactive-bg-soft)' : 'var(--ds-surface)',
                        color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                        fontWeight: active ? 600 : 400,
                      }}
                    >
                      {f.label} ({cnt})
                    </button>
                  );
                })}
              </div>
            ) : (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                <span>当前检索：「{appliedSearch}」</span>
                <Button size="small" type="link" style={{ padding: 0, height: 'auto' }} onClick={() => handleSearch('')}>
                  返回全网总览
                </Button>
              </div>
            )}

            {hotKeywords.length > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>热门直达：</span>
                {hotKeywords.slice(0, 7).map((kw) => {
                  const isCur = appliedSearch === kw;
                  return (
                    <Tag
                      key={kw}
                      color={isCur ? 'blue' : undefined}
                      onClick={() => handleSearch(isCur ? '' : kw)}
                      style={{
                        margin: 0,
                        cursor: 'pointer',
                        borderRadius: 6,
                        fontSize: 11,
                        padding: '0 6px',
                      }}
                    >
                      {kw}
                    </Tag>
                  );
                })}
              </div>
            )}
          </div>

          <Spin spinning={loading}>
            {filteredEntities.length === 0 && !loading ? (
              <EmptyState
                className="ds-empty-state-fill"
                icon="trending"
                title="暂无跨平台对齐结果"
                description={entitiesEmptyText(entDiag, meta)}
                action={syncEmptyAction(entitiesEmptyText(entDiag, meta))}
              />
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10, maxHeight: 540, overflowY: 'auto', paddingRight: 4 }}>
                {filteredEntities.map((item) => {
                  const isBookTitle = item.matchType === 'exact_book' || item.matchType === 'multi_board';
                  return (
                    <div
                      key={item.canonicalId}
                      style={{
                        padding: '11px 14px',
                        background: 'var(--ds-surface)',
                        borderRadius: 10,
                        border: '1px solid var(--ds-border)',
                      }}
                    >
                      {/* 顶部信息行 */}
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          gap: 8,
                          marginBottom: 7,
                          flexWrap: 'wrap',
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', minWidth: 0 }}>
                          <Tag
                            color={MATCH_TAG_COLOR[item.matchType] || 'blue'}
                            style={{ margin: 0, borderRadius: 5, fontSize: 11 }}
                          >
                            {item.matchTypeLabel}
                          </Tag>
                          <span style={{ fontSize: 14.5, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                            {isBookTitle ? `《${item.canonicalTitle}》` : item.canonicalTitle}
                          </span>
                          <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                            {item.author}
                          </span>
                          <Tag style={{ margin: 0, borderRadius: 5, fontSize: 11 }}>
                            主阵地 · {item.originPlatformName}
                          </Tag>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                          {getBreakoutTag(item.breakoutScore, item.lifecycleStage)}
                        </div>
                      </div>

                      {/* 协同洞察 + 右侧真实快照趋势曲线 */}
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 12,
                          fontSize: 12,
                          color: 'var(--ds-text-secondary)',
                          background: 'var(--ds-surface-subtle)',
                          padding: '6px 10px',
                          borderRadius: 7,
                          marginBottom: 9,
                        }}
                      >
                        <div style={{ lineHeight: 1.5, minWidth: 0 }}>
                          <ThunderboltOutlined style={{ color: 'var(--ds-warning)', marginRight: 5 }} />
                          <span>{item.synergyInsight}</span>
                        </div>
                        {item.trendPoints && item.trendPoints.length >= 2 && (
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                            <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap' }}>
                              近期热度
                            </span>
                            <MiniSparkline
                              points={item.trendPoints}
                              width={108}
                              height={26}
                            />
                          </div>
                        )}
                      </div>

                      {/* 跨平台匹配作品卡片网格 */}
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(210px, 1fr))', gap: 7 }}>
                        {(Array.isArray(item.platforms) ? item.platforms : []).map((p, idx) => {
                          const metricText = formatWords(p.words) || formatHeat(p.heat) || p.category;
                          return (
                            <div
                              key={`${p.platform}-${p.title}-${idx}`}
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                gap: 8,
                                padding: '7px 9px',
                                background: 'var(--ds-canvas)',
                                borderRadius: 7,
                                border: '1px solid var(--ds-border)',
                                minWidth: 0,
                              }}
                            >
                              {p.coverUrl && (
                                <img
                                  src={bookCoverSrc(p.coverUrl)}
                                  alt={p.title}
                                  decoding="async"
                                  referrerPolicy="no-referrer"
                                  style={{
                                    width: 28,
                                    height: 38,
                                    objectFit: 'cover',
                                    borderRadius: 4,
                                    flexShrink: 0,
                                    border: '1px solid var(--ds-border)',
                                  }}
                                  onLoad={(e) => {
                                    (e.target as HTMLImageElement).style.display = '';
                                  }}
                                  onError={(e) => {
                                    (e.target as HTMLImageElement).style.display = 'none';
                                  }}
                                />
                              )}
                              <div style={{ flex: 1, minWidth: 0 }}>
                                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4, marginBottom: 2 }}>
                                  <Tag
                                    color={PLATFORM_TAG_COLOR[p.platform] || 'default'}
                                    style={{ margin: 0, fontSize: 10, lineHeight: '16px', padding: '0 5px', borderRadius: 4 }}
                                  >
                                    {p.platformShort || p.platformName}
                                  </Tag>
                                  <span
                                    style={{
                                      fontSize: 10.5,
                                      color: 'var(--ds-text-tertiary)',
                                      overflow: 'hidden',
                                      textOverflow: 'ellipsis',
                                      whiteSpace: 'nowrap',
                                    }}
                                  >
                                    {p.role}
                                  </span>
                                </div>
                                <div
                                  title={`${p.title} · ${p.author}`}
                                  style={{
                                    fontSize: 12,
                                    fontWeight: 600,
                                    color: 'var(--ds-text-primary)',
                                    whiteSpace: 'nowrap',
                                    overflow: 'hidden',
                                    textOverflow: 'ellipsis',
                                  }}
                                >
                                  {p.title}
                                </div>
                                <div
                                  style={{
                                    display: 'flex',
                                    justifyContent: 'space-between',
                                    gap: 6,
                                    fontSize: 10.5,
                                    color: 'var(--ds-text-tertiary)',
                                    marginTop: 2,
                                  }}
                                >
                                  <span>{p.rank > 0 ? `排位 #${p.rank}` : p.author}</span>
                                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                    {metricText}
                                  </span>
                                </div>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Spin>
        </div>
      ) : (
        <div>
          {/* 宏观大盘概况条 */}
          {meta && meta.platforms && meta.platforms.length > 0 && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                padding: '7px 12px',
                marginBottom: 10,
                borderRadius: 8,
                background: 'var(--ds-surface-subtle)',
                fontSize: 11.5,
                color: 'var(--ds-text-secondary)',
                flexWrap: 'wrap',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                  {periodLabel}各平台样本：
                </span>
                {meta.platforms.map((pl) => (
                  <span key={pl.id}>
                    {pl.short} <strong style={{ color: 'var(--ds-text-primary)' }}>{pl.count}</strong>本
                  </span>
                ))}
              </div>
              {meta.dateRange && (
                <span style={{ color: 'var(--ds-text-tertiary)' }}>快照区间：{meta.dateRange}</span>
              )}
            </div>
          )}

          <Spin spinning={loading}>
            {macroTrends.length === 0 && !loading ? (
              <EmptyState
                className="ds-empty-state-fill"
                icon="trending"
                title="暂无宏观题材数据"
                description={macroEmptyText(macroDiag, meta)}
                action={syncEmptyAction(macroEmptyText(macroDiag, meta))}
              />
            ) : (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(410px, 1fr))',
                  gap: 10,
                  maxHeight: 540,
                  overflowY: 'auto',
                  paddingRight: 4,
                }}
              >
                {macroTrends.map((t) => {
                  const deltaSign = t.deltaPct > 0 ? `+${t.deltaPct}%` : `${t.deltaPct}%`;
                  const deltaColor =
                    t.trendDirection === 'rising'
                      ? 'success'
                      : t.trendDirection === 'cooling'
                        ? 'warning'
                        : 'default';
                  const sparkPoints = (t.trajectory || []).map((pt) => ({
                    date: pt.date,
                    value: pt.share,
                  }));

                  return (
                    <div
                      key={t.genre}
                      style={{
                        padding: '11px 13px',
                        background: 'var(--ds-surface)',
                        borderRadius: 10,
                        border: '1px solid var(--ds-border)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 8,
                        minWidth: 0,
                      }}
                    >
                      {/* 顶部：题材名 + 占比 + 走势曲线 */}
                      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 10 }}>
                        <div style={{ minWidth: 0 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <span style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                              {t.genre}
                            </span>
                            <Tag color={deltaColor} style={{ margin: 0, fontSize: 10.5, borderRadius: 5 }}>
                              {t.momentumLabel} · {deltaSign}
                            </Tag>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 3 }}>
                            <span style={{ fontSize: 18, fontWeight: 700, color: 'var(--ds-accent)' }}>
                              {t.activeShare.toFixed(1)}%
                            </span>
                            <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                              {periodLabel}大盘份额 · 当前在榜 {t.bookCount} 本
                            </span>
                          </div>
                        </div>

                        {sparkPoints.length >= 2 && (
                          <div style={{ textAlign: 'right', flexShrink: 0 }}>
                            <MiniSparkline
                              points={sparkPoints}
                              unit="%"
                              width={118}
                              height={32}
                              strokeColor={
                                t.trendDirection === 'rising'
                                  ? 'var(--ds-success)'
                                  : t.trendDirection === 'cooling'
                                    ? 'var(--ds-warning)'
                                    : 'var(--ds-accent)'
                              }
                            />
                            <div style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }}>
                              {sparkPoints[0].date} ~ {sparkPoints[sparkPoints.length - 1].date}
                            </div>
                          </div>
                        )}
                      </div>

                      {/* 平台渗透率彩色堆叠条 + 中文图例 */}
                      {t.platformDistributionNamed && t.platformDistributionNamed.length > 0 && (
                        <div>
                          <div
                            style={{
                              display: 'flex',
                              height: 6,
                              borderRadius: 99,
                              overflow: 'hidden',
                              background: 'var(--ds-border)',
                              gap: 1.5,
                              marginBottom: 4,
                            }}
                          >
                            {t.platformDistributionNamed.map((pl, idx) => (
                              <Tooltip key={pl.platform} title={`${pl.name}：${pl.count} 本（${pl.share}%）`}>
                                <div
                                  style={{
                                    width: `${Math.max(2, pl.share)}%`,
                                    background: BAR_TOKENS[idx % BAR_TOKENS.length],
                                  }}
                                />
                              </Tooltip>
                            ))}
                          </div>
                          <div
                            style={{
                              display: 'flex',
                              gap: '2px 8px',
                              flexWrap: 'wrap',
                              fontSize: 11,
                              color: 'var(--ds-text-secondary)',
                            }}
                          >
                            {t.platformDistributionNamed.map((pl, idx) => (
                              <span key={pl.platform} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                                <span
                                  style={{
                                    width: 6,
                                    height: 6,
                                    borderRadius: '50%',
                                    background: BAR_TOKENS[idx % BAR_TOKENS.length],
                                    display: 'inline-block',
                                  }}
                                />
                                {pl.short} <strong>{pl.share}%</strong>
                              </span>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* 代表作品 */}
                      {t.topBooks && t.topBooks.length > 0 && (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>代表作：</span>
                          {t.topBooks.map((bk, i) => (
                            <Tag
                              key={`${bk.platform}-${bk.title}-${i}`}
                              style={{
                                margin: 0,
                                fontSize: 11,
                                borderRadius: 6,
                                maxWidth: 165,
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                              }}
                              title={`[${bk.platformShort} #${bk.rank}] 《${bk.title}》 - ${bk.author}`}
                            >
                              {bk.platformShort} #{bk.rank} · {bk.title}
                            </Tag>
                          ))}
                        </div>
                      )}

                      {/* 数据化建议 */}
                      <div
                        style={{
                          fontSize: 11.5,
                          color: 'var(--ds-text-secondary)',
                          lineHeight: 1.5,
                          background: 'var(--ds-surface-subtle)',
                          padding: '6px 9px',
                          borderRadius: 6,
                        }}
                      >
                        <strong style={{ color: 'var(--ds-accent)' }}>切入建议：</strong>
                        {t.strategicAdvice}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Spin>
        </div>
      )}
    </>
  );

  if (asPage) {
    return (
      <div
        style={{
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          background: 'var(--ds-canvas)',
        }}
      >
        <div
          style={{
            padding: '12px 20px',
            borderBottom: '1px solid var(--ds-border)',
            background: 'var(--ds-surface)',
            flexShrink: 0,
          }}
        >
          {headerNode}
        </div>
        <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: '14px 20px 24px' }}>
          {mainBody}
        </div>
      </div>
    );
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      width={panelWidth(960)}
      style={{ zIndex: DS_Z.modal, top: 36 }}
      styles={{ body: { paddingTop: 6 } }}
      title={headerNode}
    >
      {mainBody}
    </Modal>
  );
};
