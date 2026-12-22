/**
 * RankingSourceLink - 来源处理「AI 扫榜」面板
 *
 * AI 扫榜 ≠ 排行榜：
 * - 排行榜（/ranking 页）：四榜单 Tab（男/女频 × 阅读/新书榜），跨分类全局排行，带模型配置与每本书功能按钮；
 * - AI 扫榜（本面板）：按「性别频道 + 分类」筛选番茄真实榜单书籍，只保留「加入素材库」一个动作。
 *
 * 刻意去掉：模型配置、顶部导航、每本书的阅读/拆书/对标/下载等操作按钮。
 * 数据源：getCategories 取分类 → getRanking('fanqie', '阅读榜', 分类) 取该分类书籍。
 * 写入：点击「加入素材库」→ updateProject 写 source_cards(type: ranking)
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React, { useState, useCallback, useMemo, useRef, useEffect } from 'react';
import { Button, Card, Space, Typography, Tag, Spin, Empty, App as AntdApp, Segmented, Select, Popover, Popconfirm, Tooltip, Collapse, Modal, InputNumber, Radio, Checkbox, Input } from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import { DS_Z } from '@/design-system/tokens/layers';
import { RiseOutlined, BookOutlined, ExportOutlined, FolderOpenOutlined, DownloadOutlined } from '@ant-design/icons';
import SkillSettingButton from '@/components/skill/SkillSettingButton';
import { deconstructFull, fetchLatestDecon, exportDeconDetail, openDeconExportDir, type CartBookItem } from '@/api/inspiration';
import {
  findDeconstructDepth,
  depthRangeText,
  DEFAULT_DECONSTRUCT_DEPTH_KEY,
  type DeconstructDepth,
} from '@/constants/deconstructDepth';
import { DeconAssetsCards, deconAssetSummaryText } from '@/lib/deconAssets';
import { buildDeconExportBlocks, renderDeconDoc, type DeconExportFormat } from '@/lib/deconExport';
import { clipWithEllipsis } from '@/lib/textClip';
import ChapterCatalogPanel from '@/components/downloader/ChapterCatalogPanel';
import { getDownloadProgress, retryMissingChaptersApi, getNovelCatalog, downloadWithProgress, type NovelCatalog } from '@/api/downloader';
import { borrowOutlineDraft, cancelDeconstructByBook, DeconstructCancelledError } from '@/api/inspiration';
import { useDownloadStore } from '@/stores/useNovelDownloadStore';
import { ensureModelReady } from '@/lib/modelReadyGuard';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useIncubationProject } from '@/hooks/useIncubationProject';
import type { IncubationProject } from '@/types/incubation';
import { getRanking, getCategories, type Book } from '@/services/rankingApi';
import { convertToFrontendBook } from '@/services/rankingApi';
import { RankingBookCard, type RankingBook } from '@/components/ranking/RankingBookCard';

export interface DeconReport {
  genre_track?: string;
  genreTrack?: string;
  narrative_mode?: string;
  hook_types?: string[];
  core_clash?: string;
  audience?: string;
  summary?: string;
  characters?: Record<string, unknown>[];
  [key: string]: unknown;
}

export interface DeconCoverage {
  report?: DeconReport;
  outlineSegments?: Array<{ chapters?: unknown[]; [key: string]: unknown }>;
  outline_segments?: Array<{ chapters?: unknown[]; [key: string]: unknown }>;
  chunks?: number;
  range_end?: number;
  total_chunks?: number;
  chars?: number;
  chapters_local?: number;
  chapters_total?: number;
  chapter_no_last?: number;
  missing_chapters?: number[];
  pacing?: Record<string, unknown>;
  techniques?: unknown[];
  eventCards?: Record<string, unknown>[];
  event_cards?: Record<string, unknown>[];
  analyze_seconds?: number;
  cached_full?: boolean;
  cached_chunks?: number;
  degraded?: string[];
  [key: string]: unknown;
}

export interface DeconSourceCard {
  type: string;
  id?: string;
  book_id?: string;
  book_title?: string;
  book_author?: string;
  platform?: string;
  resolution?: string;
  origin?: string;
  range_label?: string;
  author?: string;
  category?: string;
  queued?: boolean;
  score?: number | string;
  word_count?: number | string;
  words?: number | string;
  heat?: number | string;
  desc?: string;
  description?: string;
  rank?: number;
  rank_type?: string;
  tags?: string[];
  added_at?: string;
  coverage?: DeconCoverage;
  genes?: Record<string, unknown>;
  [key: string]: unknown;
}

const { Text, Title } = Typography;

/**
 * 扫榜的榜单类型。后端 ranking_books 按 rank_type 分开入库
 * （实测男频两榜各 60 本、交集 0），所以这一档切的是真数据，不是换个标签。
 */
type RankType = '阅读榜' | '新书榜';

/**
 * V27: 逐本拆书范围（区间/抽样档）的持久化键前缀（projectId → { book_id → 范围}）。
 *
 * v1 把覆写按 book_id 平铺在一个全局键里，于是 A 项目给《开局地摊卖大力》设的
 * 「第 1-50 章」会静默变成 B 项目拆同一本书的范围——范围是"这次创作要读哪一段"，
 * 属于项目决策，不是书的固有属性。v2 按项目分键，不再读 v1。
 */
const RANGE_OVERRIDE_LS_PREFIX = 'decon_range_overrides_v2';
/** v1 的全局键：只用于一次性归位，之后删除 */
const RANGE_OVERRIDE_LS_KEY_V1 = 'decon_range_overrides_v1';

function rangeOverrideKey(projectId: string): string {
  return `${RANGE_OVERRIDE_LS_PREFIX}::${projectId}`;
}

function readRangeOverrides(projectId: string): Record<string, DeconScope> {
  if (!projectId) return {};
  try {
    const raw = localStorage.getItem(rangeOverrideKey(projectId));
    const obj = raw ? JSON.parse(raw) : null;
    return obj && typeof obj === 'object' && !Array.isArray(obj) ? obj : {};
  } catch (err) {
    console.warn('[拆书] 逐本范围读取失败，按默认档继续:', err);
    return {};
  }
}

/**
 * v1（全局、只按 book_id）→ v2（按项目）一次性归位。
 *
 * 不做这件事，老项目里用户设过的「第 1-50 章」会在改键的那一刻静默丢失。
 * 认领规则是「这本书在不在本项目卡池里」：认领得到的写进本项目，剩下的留在 v1
 * 给别的项目，v1 被认领空了就删。所以本项目拿到的是自己的，不是上一个项目的。
 */
function claimLegacyRangeOverrides(bookIds: Set<string>): Record<string, DeconScope> {
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(RANGE_OVERRIDE_LS_KEY_V1);
  } catch (err) {
    console.warn('[拆书] 旧版范围覆写读取失败:', err);
    return {};
  }
  if (!raw) return {};
  let legacy: unknown = null;
  try {
    legacy = JSON.parse(raw);
  } catch (err) {
    console.warn('[拆书] 旧版范围覆写不是合法 JSON，丢弃:', err);
    localStorage.removeItem(RANGE_OVERRIDE_LS_KEY_V1);
    return {};
  }
  if (!legacy || typeof legacy !== 'object' || Array.isArray(legacy)) {
    localStorage.removeItem(RANGE_OVERRIDE_LS_KEY_V1);
    return {};
  }
  const claimed: Record<string, DeconScope> = {};
  const rest: Record<string, DeconScope> = {};
  for (const [id, scope] of Object.entries(legacy as Record<string, DeconScope>)) {
    if (bookIds.has(id)) claimed[id] = scope;
    else rest[id] = scope;
  }
  try {
    if (Object.keys(rest).length) {
      localStorage.setItem(RANGE_OVERRIDE_LS_KEY_V1, JSON.stringify(rest));
    } else {
      localStorage.removeItem(RANGE_OVERRIDE_LS_KEY_V1);
    }
  } catch (err) {
    console.warn('[拆书] 旧版范围覆写清理失败（下次打开会再试一次）:', err);
  }
  return claimed;
}

/** 单次拆书最大章数：单段范围过长会让模型幻觉/漂移/遗忘，超长书请分批排队 */
const MAX_DECON_RANGE_CHAPTERS = 200;

/** 逐本拆书范围：start/end 为 1-based 闭区间；sampleWindows>0 时走长线抽样档 */
interface DeconScope {
  start: number;
  end: number;
  sampleWindows?: number;
}

/**
 * V27: 逐本拆书范围选择器——打开即读该书完整章节目录（官方目录 × 入库状态），
 * 支持预设档 + 任意章节区间（单段 ≤ MAX_DECON_RANGE_CHAPTERS 章防模型幻觉/漂移）。
 * 同一本书可先后设多个范围分别入队（排队标签在行内可见）；「续拆」一键接上
 * 已拆范围的止章，把 1-100 / 101-200 这类分批流程变成两次点击。
 */
const BookScopePicker: React.FC<{
  bookId: string;
  currentLabel: string;
  hasOverride: boolean;
  queuedLabels: string[];
  /** 本书已有拆书记录的最大止章（无则 0）——「续拆」从它 +1 起 */
  continueFrom: number;
  onApply: (s: DeconScope) => void;
  onClear: () => void;
}> = ({ bookId, currentLabel, hasOverride, queuedLabels, continueFrom, onApply, onClear }) => {
  const [open, setOpen] = useState(false);
  const [catalog, setCatalog] = useState<NovelCatalog | null>(null);
  const [loadingCat, setLoadingCat] = useState(false);
  const [catErr, setCatErr] = useState<string | null>(null);
  const [start, setStart] = useState<number>(1);
  const [end, setEnd] = useState<number>(100);

  // 首次展开拉完整目录；失败不阻塞手动输入
  useEffect(() => {
    if (!open || catalog || loadingCat || catErr) return;
    setLoadingCat(true);
    getNovelCatalog(bookId)
      .then((c) => {
        setCatalog(c || null);
        if (!c?.total) setCatErr('在线目录不可达，可手动输入章号');
      })
      .catch((e: unknown) => {
        const msg = e instanceof Error ? e.message : String(e || '未知错误');
        setCatErr(`目录获取失败：${msg}，可手动输入章号`);
      })
      .finally(() => setLoadingCat(false));
  }, [open, bookId]); // eslint-disable-line react-hooks/exhaustive-deps

  const total = catalog?.total || 0;
  const rangeLen = Math.max(0, (end || 0) - (start || 1) + 1);
  const invalid = !start || !end || end < start || rangeLen > MAX_DECON_RANGE_CHAPTERS;
  const maxEnd = total ? Math.min(total, start + MAX_DECON_RANGE_CHAPTERS - 1) : start + MAX_DECON_RANGE_CHAPTERS - 1;

  const preset = (n: number) => {
    setStart(1);
    setEnd(total ? Math.min(n, total) : n);
  };

  const inputStyle: React.CSSProperties = { width: 76 };

  return (
    <Popover
      trigger="click"
      placement="left"
      open={open}
      onOpenChange={setOpen}
      title="本书拆书范围"
      content={
        <div style={{ width: 316 }}>
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 6, whiteSpace: 'nowrap' }}>
            当前：{currentLabel}
            {total ? ` · 共 ${total} 章（已入库 ${catalog?.downloaded ?? '?'}）` : ''}
            {loadingCat ? ' · 目录加载中…' : ''}
          </div>
          {catErr && (
            <div style={{ fontSize: 11.5, color: 'var(--ds-warning)', marginBottom: 6 }}>{catErr}</div>
          )}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: 8 }}>
            {[10, 50, 100, 200].map((n) => (
              <Button key={n} size="small" style={{ padding: '0 8px' }} onClick={() => preset(n)}>前{n}</Button>
            ))}
            <Button size="small" style={{ padding: '0 8px' }} onClick={() => { onApply({ start: 1, end: 0 }); setOpen(false); }}>全本</Button>
            <Button size="small" style={{ padding: '0 8px' }} onClick={() => { onApply({ start: 1, end: 0, sampleWindows: 6 }); setOpen(false); }}>抽样</Button>
            {continueFrom > 1 && (
              <Button
                size="small"
                type="primary"
                ghost
                style={{ padding: '0 8px' }}
                onClick={() => {
                  const s = continueFrom;
                  setStart(s);
                  setEnd(total ? Math.min(s + MAX_DECON_RANGE_CHAPTERS - 1, total) : s + MAX_DECON_RANGE_CHAPTERS - 1);
                }}
              >
                续拆 {continueFrom} 起
              </Button>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6, whiteSpace: 'nowrap' }}>
            <Text type="secondary" style={{ fontSize: 12, flexShrink: 0 }}>起</Text>
            <InputNumber
              size="small"
              min={1}
              max={total || undefined}
              value={start || undefined}
              onChange={(v) => {
                const s = Number(v) || 1;
                setStart(s);
                if (end && end < s) setEnd(Math.min(s + MAX_DECON_RANGE_CHAPTERS - 1, total || s + MAX_DECON_RANGE_CHAPTERS - 1));
              }}
              style={inputStyle}
            />
            <Text type="secondary" style={{ fontSize: 12, flexShrink: 0 }}>章 ~ 止</Text>
            <InputNumber
              size="small"
              min={start || 1}
              max={maxEnd}
              value={end || undefined}
              onChange={(v) => setEnd(Number(v) || 0)}
              style={inputStyle}
            />
            <Text type="secondary" style={{ fontSize: 12, flexShrink: 0 }}>章</Text>
          </div>
          <div style={{ fontSize: 11.5, color: invalid ? 'var(--ds-error)' : 'var(--ds-text-muted)', marginBottom: 8 }}>
            {invalid
              ? `范围无效：起≤止，单段 ≤ ${MAX_DECON_RANGE_CHAPTERS} 章（当前 ${rangeLen || 0}）——超长会让模型幻觉/漂移，请分批`
              : `本段 ${rangeLen} 章 / 上限 ${MAX_DECON_RANGE_CHAPTERS} · 分批示例：1-100、101-200`}
          </div>
          {queuedLabels.length > 0 && (
            <div style={{ fontSize: 11.5, color: 'var(--ds-accent)', marginBottom: 8 }}>
              排队中：{queuedLabels.join('、')}
            </div>
          )}
          <div style={{ display: 'flex', gap: 6 }}>
            <Button
              size="small"
              type="primary"
              disabled={invalid}
              onClick={() => { onApply({ start: start || 1, end: end || 0 }); setOpen(false); }}
            >
              设为本书范围
            </Button>
            {hasOverride && (
              <Button size="small" onClick={() => { onClear(); setOpen(false); }}>
                恢复默认
              </Button>
            )}
          </div>
        </div>
      }
    >
      <Button size="small" style={{ fontSize: 12 }}>
        范围: {currentLabel}
      </Button>
    </Popover>
  );
};

interface RankingSourceLinkProps {
  onComplete: () => void;
  project: IncubationProject;
}

export const RankingSourceLink: React.FC<RankingSourceLinkProps> = ({ onComplete, project }) => {
  const { message, modal } = AntdApp.useApp();
  const { project: currentProject } = useIncubationProject(project.project_id);
  const appendSourceCards = useIncubationStore((s) => s.appendSourceCards);
  const removeSourceCard = useIncubationStore((s) => s.removeSourceCard);
  const updateProject = useIncubationStore((s) => s.updateProject);
  const isDark = false;

  // message 下移避开 Drawer 头部（默认顶部居中会盖住面板右上角关闭按钮）
  const MSG_OFFSET = { marginTop: '12vh' } as const;

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [books, setBooks] = useState<RankingBook[]>([]);
  const [loadedIds, setLoadedIds] = useState<Set<string>>(new Set());
  // 正在拆书的 book_id 集合（拆书耗时数分钟，按钮转 loading）
  const [deconstructingIds, setDeconstructingIds] = useState<Set<string>>(new Set());
  // 拆书实时进度文案（按 book_id）：「下载正文 i/N 章」/「AI 深度分析中…已进行 N 秒」
  const [deconStatus, setDeconStatus] = useState<Record<string, string>>({});
  // 拆书过程日志（按 book_id 追加，小框只显示最新一条，详情抽屉里完整回看）
  const [deconLogs, setDeconLogs] = useState<Record<string, string[]>>({});
  // 拆书详情抽屉当前打开的 book_id（进行中可看实时过程，拆完可看完整记录全文）
  const [detailBookId, setDetailBookId] = useState<string | null>(null);
  // V26.4: 章节目录弹窗（点书籍图标 → 官方目录 × 下载状态）
  const [catalogBook, setCatalogBook] = useState<{ id: string; title: string } | null>(null);
  // V26.6: 拆书详情抽屉宽度可拖拽（localStorage 持久化；420 ~ 屏宽-60）
  const [detailWidth, setDetailWidth] = useState<number>(() => {
    const v = Number(localStorage.getItem('decon_drawer_width'));
    return v >= 420 ? v : 680;
  });
  const detailWidthRef = useRef(detailWidth);
  const startDetailResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = detailWidthRef.current;
    const onMove = (ev: MouseEvent) => {
      const w = Math.min(Math.max(startW + (startX - ev.clientX), 420), window.innerWidth - 60);
      detailWidthRef.current = w;
      setDetailWidth(w);
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      localStorage.setItem('decon_drawer_width', String(detailWidthRef.current));
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };
  const deconStartRef = useRef<Record<string, number>>({});
  // 拆书详情导出（格式 txt/md/html + 目录路径，后端落盘）：弹窗状态与上次导出结果
  const [exportOpen, setExportOpen] = useState(false);
  const [exportFmt, setExportFmt] = useState<DeconExportFormat>('md');
  const [exportDir, setExportDir] = useState('');
  const [exportInclLogs, setExportInclLogs] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [lastExportPath, setLastExportPath] = useState('');
  // 目录只回填一次：用户清空输入框后不该被默认值再灌回来
  const exportDirLoadedRef = useRef(false);
  // 拆书过程记录（按 book_id）：后端随结果返回的逐段明细，拆完可展开回看
  const [deconCoverage, setDeconCoverage] = useState<Record<string, DeconCoverage>>({});
  // V27: 阶段性拆书——全局「拆书范围」下拉已删，范围一律逐本书设定；
  // 未单独设定的书按默认档（前 100 章）走
  const defaultDepth = useMemo(() => findDeconstructDepth(DEFAULT_DECONSTRUCT_DEPTH_KEY), []);
  // 逐本范围覆写（book_id → 区间/抽样档），按**当前项目**持久化。
  // 同一本书可多次设不同范围入队（如 1-100、101-200 分两批排队拆）
  const projectId = String(project?.project_id ?? '');
  const [rangeOverrides, setRangeOverrides] = useState<Record<string, DeconScope>>(
    () => readRangeOverrides(projectId),
  );
  // rangeOverrides 属于哪个项目——切项目时 useState 初始化不会重跑，必须显式重读，
  // 否则会把上一个项目的覆写显示（并写盘）到当前项目上
  const rangeOwner = useRef(projectId);
  useEffect(() => {
    if (rangeOwner.current === projectId) return;
    rangeOwner.current = projectId;
    setRangeOverrides(readRangeOverrides(projectId));
  }, [projectId]);
  useEffect(() => {
    if (rangeOwner.current !== projectId) return;  // 刚切项目、state 还是旧的，别写脏
    if (!projectId) return;
    try {
      localStorage.setItem(rangeOverrideKey(projectId), JSON.stringify(rangeOverrides));
    } catch (err) {
      console.warn('[拆书] 逐本范围持久化失败:', err);
    }
  }, [rangeOverrides, projectId]);
  /** 某本书实际生效的拆书范围：本书区间覆写 > 默认档 */
  const bookScope = (bookId: string): DeconScope & { label: string; depth: DeconstructDepth } => {
    const r = rangeOverrides[bookId];
    if (r) {
      const depth = findDeconstructDepth(r.sampleWindows ? 'sample' : 'full');
      const label = r.sampleWindows
        ? `全书抽样 ${r.sampleWindows} 窗`
        : `第 ${r.start}-${r.end} 章`;
      return { ...r, label, depth };
    }
    return {
      start: 1,
      end: defaultDepth.max ?? 0,
      label: depthRangeText(defaultDepth),
      depth: defaultDepth,
    };
  };
  // V26.5: 拆书参数暴露（分片字数/并发数，localStorage 持久化；0=用环境默认）
  const [chunkChars, setChunkChars] = useState<number>(() => Number(localStorage.getItem('decon_chunk_chars') || 0));
  // V26.9: 并发默认改为 1（原 0 = 走后端环境默认 5）。
  // 实证：5 路并发 × 单段 3 万字打 agnes-2.0-flash 触发 429 Too Many Requests，
  // 一次拆书固定丢 3/8 段章纲 + 开篇精拆 + 事件卡。
  // 持久化键升 v2：旧值 0 若继续沿用，改默认值对已有用户不生效。
  const [chunkConcurrency, setChunkConcurrency] = useState<number>(() => {
    const stored = localStorage.getItem('decon_chunk_concurrency_v2');
    return stored === null ? 1 : Number(stored) || 0;
  });
  useEffect(() => {
    localStorage.setItem('decon_chunk_chars', String(chunkChars || 0));
    localStorage.setItem('decon_chunk_concurrency_v2', String(chunkConcurrency || 0));
  }, [chunkChars, chunkConcurrency]);

  // 拆书期间轮询下载进度接口：下载阶段显示真实章节数，下载完进入 AI 分析阶段显示已耗时
  useEffect(() => {
    if (deconstructingIds.size === 0) return;
    let cancelled = false;
    // 过程日志：只记语义有变化的条目（含秒数的展示文案不重复入库）
    const pushLog = (id: string, logText: string) => {
      setDeconLogs((prev) => {
        const arr = prev[id] || [];
        if (arr[arr.length - 1] === logText) return prev;
        return { ...prev, [id]: [...arr, logText].slice(-300) };
      });
    };
    const tick = async () => {
      for (const id of Array.from(deconstructingIds)) {
        if (cancelled) return;
        // 后端下载进度按裸 ID（无 fanqie_ 前缀）记录，与 deconstruct-full 内部一致
        const rawId = id.replace(/^fanqie_/, '');
        try {
          const res = await getDownloadProgress(rawId);
          const p = ((res as { data?: unknown })?.data || res || {}) as {
            status?: string;
            currentChapter?: number;
            totalChapters?: number;
            percent?: number;
            message?: string;
          };
          const st = String(p.status || 'idle');
          if (st === 'starting' || st === 'downloading') {
            const cur = p.currentChapter ?? 0;
            const tot = p.totalChapters ?? 0;
            const pct = p.percent != null ? Math.round(p.percent) : null;
            const text = `正在下载正文 ${cur}${tot ? `/${tot}` : ''} 章${pct != null ? `（${pct}%）` : ''}…`;
            setDeconStatus((prev) => ({ ...prev, [id]: text }));
            pushLog(id, text);
          } else if (st === 'analyzing') {
            // 后端逐段分析明细（message 含段数/段落区间/标签数/段耗时/预计剩余）
            const msg = String(p.message || 'AI 深度分析中');
            const start = deconStartRef.current[id];
            const elapsed = start ? Math.round((Date.now() - start) / 1000) : 0;
            setDeconStatus((prev) => ({
              ...prev,
              [id]: `${msg} · 已进行 ${elapsed} 秒`,
            }));
            pushLog(id, msg);
          } else if (st === 'completed' || st === 'failed') {
            // 终态：直接展示后端消息（拆书完成/失败），不再套「已进行 N 秒」
            const text = String(p.message || (st === 'completed' ? '拆书完成' : '拆书失败'));
            setDeconStatus((prev) => ({ ...prev, [id]: text }));
            pushLog(id, text);
          } else {
            const start = deconStartRef.current[id];
            const elapsed = start ? Math.round((Date.now() - start) / 1000) : 0;
            setDeconStatus((prev) => ({
              ...prev,
              [id]: `正在准备正文（匹配书源/下载中）…已进行 ${elapsed} 秒`,
            }));
            pushLog(id, '正在准备正文（匹配书源/下载中）…');
          }
        } catch {
          // 进度接口偶发失败不中断拆书，下一轮重试
        }
      }
    };
    tick();
    const timer = setInterval(tick, 2000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [deconstructingIds]);

  // AI 扫榜：按 性别频道 + 分类 选书
  const [gender, setGender] = useState<'male' | 'female'>('male');
  /** 当前看的是哪一榜：与频道/分类三个维度共同决定拉取的数据 */
  const [rankType, setRankType] = useState<RankType>('阅读榜');
  const [categories, setCategories] = useState<{ name: string; catId: number }[]>([]);
  const [selectedCategory, setSelectedCategory] = useState<string>('');
  const [categoryLoading, setCategoryLoading] = useState(false);

  const displayProject = currentProject || project;
  const sourceCards: DeconSourceCard[] = ((displayProject.ai_content as Record<string, unknown> | undefined)?.source_cards as DeconSourceCard[]) || [];
  // 只数「本项目卡池里真的设了单独范围」的书。持久化 map 会留着已移除的书，
  // 直接取它的长度会显示成"4 本已设范围"而卡池里其实一本都没有。
  const overrideCount = new Set(
    sourceCards
      .map((c: DeconSourceCard) => String(c.book_id ?? ''))
      .filter((id: string) => id && rangeOverrides[id]),
  ).size;
  // 归位必须在拿到卡池之后做（useState 初始化时还看不到 sourceCards）
  useEffect(() => {
    if (!projectId) return;
    const bookIds = new Set(sourceCards.map((c: DeconSourceCard) => String(c.book_id ?? '')));
    const claimed = claimLegacyRangeOverrides(bookIds);
    if (!Object.keys(claimed).length) return;
    // 本项目已经设过的，以本项目的为准
    setRangeOverrides((prev) => ({ ...claimed, ...prev }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, sourceCards.length]);
  const rankingCards = sourceCards.filter((c) => c.type === 'ranking');
  // 已有拆书结果的 book_id（book_analysis 卡）
  const analysisBookIds = useMemo(
    () => new Set(sourceCards.filter((c) => c.type === 'book_analysis').map((c) => String(c.book_id ?? ''))),
    [sourceCards],
  );

  // 旧版拆书记录自动升级：素材卡仅有文学四维基因（无 v3 章纲/商业拆解）时，
  // 若拆书引擎内存里已有该书的新版结果（此前引擎侧重拆过），零模型调用直接载入并替换旧卡。
  // 每本书只探测一次（失败/无新版则维持旧记录，仍可手动「重新拆书」）；后端重启后缓存为空，自动跳过。
  const healedBooksRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const legacyIds: string[] = [];
    for (const c of sourceCards) {
      if (c.type !== 'book_analysis') continue;
      const bookId = String(c.book_id ?? '');
      if (!bookId || healedBooksRef.current.has(bookId)) continue;
      const cov = c.coverage as DeconCoverage | undefined;
      const report = cov?.report || {};
      const outlines = Array.isArray(cov?.outlineSegments)
        ? cov.outlineSegments
        : Array.isArray(cov?.outline_segments)
          ? cov.outline_segments
          : [];
      if (!report.genre_track && !report.genreTrack && outlines.length === 0) {
        legacyIds.push(bookId);
      }
    }
    if (legacyIds.length === 0) return;
    legacyIds.forEach((id) => healedBooksRef.current.add(id));
    (async () => {
      try {
        const latestMap = await fetchLatestDecon(legacyIds);
        for (const bookId of legacyIds) {
          const latest = latestMap?.[bookId];
          if (!latest) continue;
          const cov = latest.coverage as DeconCoverage | undefined;
          const genes = latest.genes;
          const report = cov?.report || {};
          const outlines = Array.isArray(cov?.outlineSegments) ? cov.outlineSegments : [];
          if (!report.genre_track && outlines.length === 0) continue; // 引擎里也没有 v3 结果
          if (cov) setDeconCoverage((prev) => ({ ...prev, [bookId]: cov }));
          const oldCards = sourceCards.filter(
            (c) => c.type === 'book_analysis' && String(c.book_id ?? '') === bookId,
          );
          for (const oc of oldCards) {
            if (oc.id) await removeSourceCard(displayProject.project_id, oc.id);
          }
          const appended = await appendSourceCards(displayProject.project_id, [
            {
              type: 'book_analysis',
              id: `bk_${bookId}_${Date.now().toString(36)}`,
              book_id: bookId,
              book_title: oldCards[0]?.book_title ?? bookId,
              book_author: oldCards[0]?.book_author ?? '',
              platform: 'fanqie',
              resolution: 'L2',
              genes: genes ?? oldCards[0]?.genes,
              coverage: cov,
              added_at: new Date().toISOString(),
            },
          ]);
          // 后台找回路径不弹错误刷屏，但写不上就不许说「已自动载入」
          if (!appended.ok) continue;
          message.info({
            content: `《${oldCards[0]?.book_title ?? bookId}》已自动载入新版拆书结果（引擎侧此前已完成重拆，无需再跑 AI）`,
            style: MSG_OFFSET,
          });
        }
      } catch {
        /* 引擎缓存不可用（如后端重启过），静默跳过，旧记录保持原样 */
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceCards]);

  // 拆书结果找回：拆书完成后若页面刷新/白屏（响应随页面死亡丢失），素材卡从未写入——
  // 但结果已持久化在后端 llm_result_cache.db。对「有 ranking 卡但无 book_analysis 卡」
  // 的书批量探测持久化缓存，命中即零模型调用重建素材卡。每本书每次挂载只探测一次。
  const recoveredProbeRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const missingIds = rankingCards
      .map((c) => String(c.book_id ?? ''))
      .filter(
        (id) =>
          id &&
          !analysisBookIds.has(id) &&
          !deconstructingIds.has(id) &&
          !recoveredProbeRef.current.has(id),
      );
    if (missingIds.length === 0) return;
    missingIds.forEach((id) => recoveredProbeRef.current.add(id));
    (async () => {
      try {
        const latestMap = await fetchLatestDecon(missingIds);
        for (const bookId of missingIds) {
          const latest = latestMap?.[bookId];
          if (!latest) continue;
          const cov = latest.coverage as DeconCoverage | undefined;
          const genes = latest.genes;
          const report = cov?.report || {};
          const outlines = Array.isArray(cov?.outlineSegments) ? cov.outlineSegments : [];
          // 防污染同款判定：只认有真实 v3 成果（章纲或商业拆解）的缓存
          if (!report.genre_track && !report.genreTrack && outlines.length === 0) continue;
          const rc = rankingCards.find((c) => String(c.book_id ?? '') === bookId);
          const appended = await appendSourceCards(displayProject.project_id, [
            {
              type: 'book_analysis',
              id: `bk_${bookId}_${Date.now().toString(36)}`,
              book_id: bookId,
              book_title: rc?.book_title ?? bookId,
              book_author: rc?.book_author ?? '',
              platform: 'fanqie',
              resolution: 'L2',
              genes: genes ?? undefined,
              coverage: cov,
              added_at: new Date().toISOString(),
            },
          ]);
          if (!appended.ok) continue; // 同上：没落库就不报「找回」
          if (cov) setDeconCoverage((prev) => ({ ...prev, [bookId]: cov }));
          message.info({
            content: `《${rc?.book_title ?? bookId}》找回历史拆书结果（此前拆书已完成但页面刷新未写入记录，已从缓存恢复，无需重新拆书）`,
            style: MSG_OFFSET,
          });
        }
      } catch {
        /* 持久化缓存不可用时静默跳过 */
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rankingCards, analysisBookIds]);

  // 项目蓝图目标分类（用于默认选中）
  const bpCategory = useMemo(() => (displayProject.blueprint?.category || ''), [displayProject.blueprint]);

  // 打开面板时：加载分类列表 + 按项目分类默认拉取
  const handleOpenRanking = useCallback(async () => {
    setDrawerOpen(true);
    // 项目蓝图分类优先作为默认分类；若蓝图无分类，则拉男频「玄幻脑洞」等热门分类或全局
    const initialCategory = bpCategory || '';
    setSelectedCategory(initialCategory);
    await loadCategories(gender, initialCategory);
    await loadBooks(gender, initialCategory);
  }, [bpCategory]);

  // 拉取性别频道分类列表
  const loadCategories = async (g: 'male' | 'female', selectCategory: string) => {
    setCategoryLoading(true);
    try {
      const res = await getCategories(g);
      const list = Array.isArray(res?.categories) ? res.categories : [];
      setCategories(list);
      // 若 selectCategory 不在当前频道分类中，则清空选择（避免跨频道错位）
      if (selectCategory && !list.some((c) => c.name === selectCategory)) {
        setSelectedCategory('');
      }
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error({ content: `拉取分类失败: ${err?.response?.data?.detail || err?.message || '未知错误'}`, style: MSG_OFFSET });
      setCategories([]);
    } finally {
      setCategoryLoading(false);
    }
  };

  // 拉取指定分类的榜单书籍（榜单类型默认跟随当前选择）
  //
  // 请求序号守卫：后端对"没同步过的榜"会现拉（Playwright 十几秒），
  // 于是"切走再切回"时旧请求会后到。实测不加守卫：阅读榜 30 本先回来，
  // 新书榜的空结果几秒后到并覆盖 → 界面显示「阅读榜暂无数据」而名字明明是阅读榜。
  // 只有最后一次请求的结果允许落地，迟到的直接丢。
  const booksReqSeqRef = useRef(0);
  const loadBooks = async (g: 'male' | 'female', category: string, type: RankType = rankType) => {
    const seq = ++booksReqSeqRef.current;
    setLoading(true);
    try {
      const res = await getRanking('fanqie', type, category || undefined, g, undefined, 30);
      const list: RankingBook[] = (Array.isArray(res?.books) ? res.books : [])
        .map((b: Book) => convertToFrontendBook(b, res?.dataAsOf))
        .map((b) => ({
          id: b.id || (b as { bookId?: string }).bookId || `${b.name}-${b.author}`,
          book_id: (b as { bookId?: string }).bookId || b.id,
          name: b.name,
          author: b.author,
          category: b.category || '',
          words: Number(b.words) || 0,
          heat: Number(b.heat) || 0,
          collectionCount: Number(b.collectionCount) || 0,
          rank: b.rank || 0,
          status: b.status || '连载中',
          tags: Array.isArray(b.tags) ? b.tags : [],
          description: b.description || '',
          coverUrl: b.coverUrl || '',
        }));
      if (seq !== booksReqSeqRef.current) return;
      setBooks(list);
    } catch (e: unknown) {
      if (seq !== booksReqSeqRef.current) return;
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(`拉取榜单失败: ${err?.response?.data?.detail || err?.message || '未知错误'}`);
      setBooks([]);
    } finally {
      if (seq === booksReqSeqRef.current) setLoading(false);
    }
  };

  // 切换性别频道：重拉分类列表 + 清空书籍
  const handleGenderChange = async (g: 'male' | 'female') => {
    setGender(g);
    setSelectedCategory('');
    setBooks([]);
    await loadCategories(g, '');
    await loadBooks(g, '');
  };

  // 切换分类：重拉该分类书籍
  const handleCategoryChange = async (cat: string) => {
    setSelectedCategory(cat);
    await loadBooks(gender, cat);
  };

  // 切换榜单类型（阅读榜 / 新书榜）：频道与分类保持不变，只换这一榜的数据
  const handleRankTypeChange = async (t: RankType) => {
    setRankType(t);
    setBooks([]);
    await loadBooks(gender, selectedCategory, t);
  };

  // 关闭面板
  const handleCloseDrawer = () => {
    setDrawerOpen(false);
    setBooks([]);
  };

  // 加入素材库（纯书籍素材，结构化存储；走 store 原子追加防批量丢卡）
  const handleAddToPool = async (book: RankingBook) => {
    try {
      const sourceCard = {
        type: 'ranking' as const,
        id: `rank_${book.book_id || book.id}_${Date.now().toString(36)}`,
        book_id: book.book_id || book.id,
        book_title: book.name,
        book_author: book.author,
        platform: 'fanqie',
        category: book.category || '',
        words: book.words,
        heat: book.heat,
        rank: book.rank,
        /** 这张卡是从哪一榜收进来的：`rank` 单独存在时说不清"第几名"是哪榜的名次 */
        rank_type: rankType,
        tags: book.tags || [],
        description: book.description || '',
        added_at: new Date().toISOString(),
      };
      const appended = await appendSourceCards(project.project_id, [sourceCard as unknown as Record<string, unknown>]);
      if (!appended.ok) {
        message.error({ content: `「${book.name}」未加入素材库：${appended.reason ?? '写入失败'}`, style: MSG_OFFSET });
        return;
      }
      setLoadedIds((prev) => new Set(prev).add(book.id));
      message.success({ content: `「${book.name}」已加入素材库，AI 构思与来源提炼会参考它`, style: MSG_OFFSET });
    } catch (e: unknown) {
      const err = e as { message?: string };
      message.error({ content: `加入失败: ${err?.message || '未知错误'}`, style: MSG_OFFSET });
    }
  };

  // 移除已加入的扫榜书籍（原子移除，抽屉内卡片状态自动同步）
  const handleRemoveCard = async (cardId: string, bookTitle: string) => {
    try {
      const removed = await removeSourceCard(project.project_id, cardId);
      if (!removed.ok) {
        message.error({ content: `「${bookTitle}」未移除：${removed.reason ?? '写入失败'}`, style: MSG_OFFSET });
        return;
      }
      message.success({ content: `已移除「${bookTitle}」`, style: MSG_OFFSET });
    } catch (e: unknown) {
      const err = e as { message?: string };
      message.error({ content: `移除失败: ${err?.message || '未知错误'}`, style: MSG_OFFSET });
    }
  };

  // ── 拆书并发调度（V27: 并发语义 = 同时最多 2 本在拆，与每本书排了多少段无关） ──
  // 队列按「书」组织：一个书条目携带该书的全部待拆范围（段间串行消化），
  // 书占一个并发槽位直到它的范围全部跑完；新范围可随时追加进在途书的批次。
  // 这样「两本书同时在拆」由结构保证，而不是靠段级去重碰巧成立。
  const MAX_DECON_CONCURRENT = 2;
  type DeconScopeItem = { scope: DeconScope & { label: string; depth: DeconstructDepth }; force: boolean };
  interface BookQueueEntry {
    card: DeconSourceCard;
    scopes: DeconScopeItem[];
    /** 已消化到的下标（在途书的批次用游标续跑） */
    cursor: number;
    /** 用户取消：当前段被后端中断后，本书剩余段全部作废 */
    cancelled: boolean;
  }
  const deconQueueRef = useRef<BookQueueEntry[]>([]);
  const deconInFlightRef = useRef(0);
  /** 在途书的条目登记（book_id → entry）：追加范围时找到正在跑的批次 */
  const deconActiveRef = useRef<Map<string, BookQueueEntry>>(new Map());
  const [queuedIds, setQueuedIds] = useState<string[]>([]);
  // 排队中的范围标签（book_id → ['第 1-100 章', '第 101-200 章']），行内可见
  const [queuedScopeLabels, setQueuedScopeLabels] = useState<Record<string, string[]>>({});

  // 实际执行单本拆书（由并发调度器启动，单本内部逻辑与调度无关）
  const runDeconstruct = async (card: DeconSourceCard, force: boolean, scope: DeconScope & { label: string; depth: DeconstructDepth }) => {
    const bookId = String(card.book_id || '');
    if (!bookId) return;
    const rangeText = scope.label;
    setDeconstructingIds((prev) => new Set(prev).add(bookId));
    setQueuedScopeLabels((prev) => {
      const next = { ...prev };
      const arr = (next[bookId] || []).filter((l) => l !== scope.label);
      if (arr.length) next[bookId] = arr; else delete next[bookId];
      return next;
    });
    deconStartRef.current[bookId] = Date.now();
    setDeconStatus((prev) => ({ ...prev, [bookId]: force ? `准备重新拆书（${rangeText}）…` : `准备拆书（${rangeText}）…` }));
    setDeconLogs((prev) => ({ ...prev, [bookId]: [force ? `开始重新拆书（忽略缓存，范围：${rangeText}）` : `开始拆书（范围：${rangeText}）`] }));
    try {
      const bookItem: CartBookItem = {
        book_id: bookId,
        name: card.book_title || '',
        author: card.book_author || '',
        category: card.category || '',
        gender: '',
        platform: card.platform || 'fanqie',
        heat: Number(card.heat) || 0,
        cover_url: '',
        description: card.description || '',
      };
      // V27: 阶段性范围——自定义区间写入 decon_start/decon_end（后端按区间下载+截取）；
      // 抽样档走 sampleWindows；默认档（前 100 章）行为与历史一致
      if (!scope.sampleWindows) {
        if ((scope.start || 1) > 1) bookItem.decon_start = scope.start;
        if (scope.end > 0) bookItem.decon_end = scope.end;
      }
      // 通道/章节数/超时全部由范围定义给出；V26.5: 附用户可调的分片/并发
      // 注册到下载管理（拆书触发的整本下载在此可见、可查记录）
      const taskMax = scope.sampleWindows ? undefined : (scope.end > 0 ? scope.end : undefined);
      useDownloadStore.getState().registerTask(bookId, card.book_title || '未知书名', taskMax);
      const customDeconPrompt = useSettingsStore.getState().deconstructPrompt;
      const res = await deconstructFull([bookItem], customDeconPrompt || undefined, scope.depth.channel, scope.sampleWindows ? null : (scope.end || null), scope.depth.timeout, force, chunkChars, chunkConcurrency, scope.sampleWindows);
      // 只认本书结果：原先 `|| Object.values(res.results)[0]` 在批量拆书里会把
      // 别的书的基因写成本书的素材卡（A 失败 B 成功时静默串台）
      const genes = res.results?.[bookId];
      if (!genes) {
        throw new Error(
          res.errors?.[bookId]
          || '后端未返回本书拆解结果（正文残缺或模型无有效输出，详见下载管理面板的失败原因）',
        );
      }
      const covFull = ((res.coverage as Record<string, unknown> | undefined)?.[bookId] ?? null) as DeconCoverage | null;
      const cached = Boolean(covFull?.cached_full);
      // 拆书过程记录：会话内立即可看 + 写入素材卡（刷新后仍在）
      if (covFull) setDeconCoverage((prev) => ({ ...prev, [bookId]: covFull }));
      const sourceCard = {
        type: 'book_analysis' as const,
        id: `bk_${bookId}_${Date.now().toString(36)}`,
        book_id: bookId,
        book_title: card.book_title,
        book_author: card.book_author,
        platform: 'fanqie',
        resolution: 'L2',
        // V26.5: 来源标记——扫榜拆书产生的卡不进「拆书分析」面板（那是用户上传内容的工作台）
        origin: 'ranking',
        // V27: 拆书范围随卡记录——同一本书多段范围各自成卡，来源提炼里可区分
        range_label: scope.label,
        genes,
        coverage: covFull || undefined,
        added_at: new Date().toISOString(),
      };
      // V26.9: 先写新卡、再删旧卡。原顺序（先删后写）一旦写入这步失败，
      // 旧拆书记录已被删、新记录没写上——这本书的拆书成果直接丢失
      const appended = await appendSourceCards(project.project_id, [sourceCard as unknown as Record<string, unknown>]);
      // 新卡没落库就绝不能继续删旧卡、也不能报「拆书完成」：那等于把成果判给一次没发生的写入
      if (!appended.ok) {
        throw new Error(`拆书结果未能写入素材库：${appended.reason ?? '写入失败'}`);
      }
      if (force) {
        const oldCards = sourceCards.filter(
          (c) => c.type === 'book_analysis' && String(c.book_id ?? '') === bookId
            && c.id !== sourceCard.id,
        );
        for (const oc of oldCards) {
          if (!oc.id) continue;
          try {
            const removed = await removeSourceCard(project.project_id, oc.id);
            if (!removed.ok) {
              console.warn(`旧拆书卡清理未生效（新卡已写入）: ${removed.reason ?? '未知原因'}`);
            }
          } catch (rmE: unknown) {
            // 新卡已在，旧卡清理失败只是多留一份历史记录，不该把整次拆书判为失败
            const rmErr = rmE as { message?: string };
            console.warn(`旧拆书卡清理失败（新卡已写入）: ${rmErr?.message || String(rmE)}`);
          }
        }
      }
      const degraded: string[] = Array.isArray(covFull?.degraded) ? covFull.degraded : [];
      if (degraded.length) {
        message.warning({
          content: `《${card.book_title}》拆书完成，但有 ${degraded.length} 项降级：`
            + `${degraded[0]}${degraded.length > 1 ? ' 等（详见拆书记录）' : ''}`,
          duration: 8,
          style: MSG_OFFSET,
        });
      } else {
        message.success({
          content: cached
            ? `《${card.book_title}》此前已拆过，已直接载入既有拆书结果（未重新调用 AI）`
            : `《${card.book_title}》${force ? '重新拆书' : '拆书'}完成，拆解要点已${force ? '更新' : '加入'}素材库`,
          style: MSG_OFFSET,
        });
      }
    } catch (e: unknown) {
      if (e instanceof DeconstructCancelledError) {
        // 用户取消：不是失败——红色报错和 markFailed 都会把「已取消」渲染成故障，
        // 下载面板那一行也已由 cancelDeconstructFor 置为 cancelled
        return;
      }
      const errObj = e as { response?: { data?: { detail?: string } }; message?: string };
      const failMsg = String(
        errObj?.response?.data?.detail || errObj?.message || '未知错误',
      );
      message.error({ content: `拆书失败: ${failMsg}`, style: MSG_OFFSET });
      // 把真实原因写进下载面板那一行，否则它只会显示兜底的「下载任务丢失（服务器重启）」
      useDownloadStore.getState().markFailed(bookId, failMsg.slice(0, 160));
    } finally {
      setDeconstructingIds((prev) => {
        const next = new Set(prev);
        next.delete(bookId);
        return next;
      });
      setDeconStatus((prev) => {
        const next = { ...prev };
        delete next[bookId];
        return next;
      });
      delete deconStartRef.current[bookId];
    }
  };

  // 执行一本书的整批范围：段间串行（游标推进），执行中追加的范围也会被捡起来
  const runBookBatch = async (entry: BookQueueEntry) => {
    while (!entry.cancelled && entry.cursor < entry.scopes.length) {
      const item = entry.scopes[entry.cursor];
      entry.cursor += 1;
      try {
        await runDeconstruct(entry.card, item.force, item.scope);
      } catch {
        // runDeconstruct 内部已消化错误并展示，批继续下一段
      }
    }
  };

  // 并发调度器：空槽位就取一本书启动；书占槽直到它的范围全部跑完。
  // V27: 并发语义 = 同时最多 2 本在拆（书槽位），与每本书排了多少段无关
  const pumpDeconQueue = () => {
    while (deconInFlightRef.current < MAX_DECON_CONCURRENT && deconQueueRef.current.length > 0) {
      const next = deconQueueRef.current.shift()!;
      const bid = String(next.card.book_id ?? '');
      deconActiveRef.current.set(bid, next);
      deconInFlightRef.current += 1;
      setQueuedIds(deconQueueRef.current.map((q) => String(q.card.book_id ?? '')));
      runBookBatch(next).finally(() => {
        deconInFlightRef.current -= 1;
        const active = deconActiveRef.current.get(bid);
        deconActiveRef.current.delete(bid);
        // 批结束前一瞬又有新范围入队：把剩余范围放回队首，下一轮继续
        if (active && !active.cancelled && active.cursor < active.scopes.length) {
          deconQueueRef.current.unshift(active);
        }
        pumpDeconQueue();
      });
    }
    setQueuedIds(deconQueueRef.current.map((q) => String(q.card.book_id ?? '')));
  };

  /**
   * 取消某本书的拆书（V26.9）：队列 / 后端任务 / 下载面板行三处一并收口。
   * 原实现只调了两个后端接口，既不摘队列也不更新 store → 面板上一行永远「正在拆书」，
   * 且照样弹「后台任务与下载已停止」（当前在途的那段 LLM 调用其实拦不住）。
   */
  const cancelDeconstructFor = async (rawBookId: string, title: string) => {
    // V27: 书级条目整体摘除；在途书的批次标记 cancelled（当前段被后端中断后，
    // 本书剩余段在游标循环里全部作废），标签一并清空
    const wasQueued = deconQueueRef.current.some((q) => String(q.card.book_id ?? '') === rawBookId);
    const activeEntry = deconActiveRef.current.get(rawBookId);
    if (activeEntry) activeEntry.cancelled = true;
    if (wasQueued) {
      deconQueueRef.current = deconQueueRef.current.filter(
        (q) => String(q.card.book_id ?? '') !== rawBookId,
      );
      setQueuedIds(deconQueueRef.current.map((q) => String(q.card.book_id ?? '')));
    }
    if (wasQueued || activeEntry) {
      setQueuedScopeLabels((prev) => {
        const next = { ...prev };
        delete next[rawBookId];
        return next;
      });
    }
    const stopped = await cancelDeconstructByBook(rawBookId);
    // cancelTask 内部会调 /downloader/download/cancel 真中断下载，并置 cancelled 停轮询
    useDownloadStore.getState().cancelTask(rawBookId);
    setDeconstructingIds((prev) => {
      const next = new Set(prev);
      next.delete(rawBookId);
      return next;
    });
    setDeconStatus((prev) => {
      const next = { ...prev };
      delete next[rawBookId];
      return next;
    });
    message.info({
      content: stopped
        ? `《${title}》拆书已取消：排队中的段落不再调用 AI（正在输出的那一段会跑完，结果作废）。`
          + '已完成段落留在缓存里，重新拆书可零额度续上。'
        : wasQueued
          ? `《${title}》已从拆书队列移除（尚未开始，未消耗额度）`
          : `《${title}》未找到进行中的后端任务（后端可能重启过），已停止面板跟踪；若下载仍在继续，请在下载管理中取消`,
      duration: 8,
      style: MSG_OFFSET,
    });
  };

  // 入口：点击「拆书 / 重新拆书」→ 有空闲槽位立即并发执行，第 3 本起排队
  const handleDeconstruct = (card: DeconSourceCard, force: boolean = false) => {
    const bookId = String(card.book_id || '');
    if (!bookId) return;
    // V26.9: 与排行榜/雷达入口对齐的模型就绪守卫。此前唯独孵化中心这条入口没有，
    // 模型不可用时照样放行：后端先花几分钟下载几十万字正文，再在 AI 阶段逐段静默超时
    if (!ensureModelReady('AI 拆书')) return;
    // V27: 同一本书允许多个范围排队（1-100 + 101-200 分批拆同一本）；
    // 同 (bookId, 范围) 的去重在 enqueueDeconstruct 里做
    const scope = bookScope(bookId);
    // 方案 A：全本档 + 超大书（>150 万字）→ 确认警告（异步任务不会失败，但耗时可达小时级）
    // 长线抽样/区间档不适用全本耗时警告
    const wordCount = Number(card.words) || 0;
    if (!scope.sampleWindows && !scope.end && wordCount > 1_500_000) {
      const wn = (wordCount / 10000).toFixed(0);
      modal.confirm({
        title: `全本拆书《${card.book_title}》（约 ${wn} 万字）？`,
        content:
          '超大体量全本：下载 + 全量章纲分析预计需要 30~60 分钟（后台任务，可随时关闭页面，' +
          '重新提交会直接复用已完成部分的缓存）。若只拆套路，建议用「范围」选前 100-200 章或分批排队。',
        okText: '仍要全本拆书',
        cancelText: '取消',
        onOk: () => enqueueDeconstruct(card, force, scope),
      });
      return;
    }
    enqueueDeconstruct(card, force, scope);
  };

  // 入守卫后的实际入队动作（handleDeconstruct / 范围选择器 / 大书确认弹窗共用）。
  // V27: 按「书」组织队列——同书追加范围（含追加到在途书的批次里，游标续跑会捡起）；
  // 同书同范围去重；并发槽位按书占用，与本书排了几段无关
  const enqueueDeconstruct = (
    card: DeconSourceCard,
    force: boolean,
    scope: DeconScope & { label: string; depth: DeconstructDepth },
  ) => {
    const bookId = String(card.book_id || '');
    if (!bookId) return;
    let entry = deconActiveRef.current.get(bookId);
    if (entry) {
      // 本书正在跑：新范围直接追加进它的批次（游标循环会执行）
      if (entry.scopes.some((s) => s.scope.label === scope.label)) return;
      entry.scopes.push({ scope, force });
    } else {
      entry = deconQueueRef.current.find((q) => String(q.card.book_id ?? '') === bookId);
      if (entry) {
        if (entry.scopes.some((s) => s.scope.label === scope.label)) return;
        entry.scopes.push({ scope, force });
      } else {
        entry = { card, scopes: [{ scope, force }], cursor: 0, cancelled: false };
        deconQueueRef.current.push(entry);
      }
    }
    setQueuedIds(deconQueueRef.current.map((q) => String(q.card.book_id ?? '')));
    setQueuedScopeLabels((prev) => ({
      ...prev,
      [bookId]: [...(prev[bookId] || []), scope.label],
    }));
    pumpDeconQueue();
  };

  // 重新拆书确认：绕过缓存全量重拆，会覆盖旧记录（耗时约数分钟）
  const handleRedeconstruct = (card: DeconSourceCard) => {
    const scope = bookScope(String(card.book_id ?? ''));
    modal.confirm({
      title: `重新拆书《${card.book_title}》？`,
      content: `将忽略历史拆书缓存，按当前范围（${scope.label}）重新分析正文并覆盖旧的拆书记录（约需数分钟）。若该书此前缺章，建议先点「补缺章」。`,
      okText: '重新拆书',
      cancelText: '取消',
      onOk: () => handleDeconstruct(card, true),
    });
  };

  // V26.5: 缺章补齐——只补下载缺失/残缺章节（书源通道，不消耗 AI token），
  // 后台执行，进度复用 /downloader/download/progress/{book_id} 的既有轮询展示
  const [healingIds, setHealingIds] = useState<Set<string>>(new Set());
  const handleHealMissing = (card: DeconSourceCard) => {
    const bookId = String(card.book_id ?? '').replace(/^fanqie_/, '');
    if (!bookId) return;
    // V26.6 → V27: 只补到拆书范围内的章节——避免下载全书（太慢、耗额度），
    // 多本书依次补齐也不会把额度耗光。区间档补到区间止章
    const scope = bookScope(String(card.book_id ?? ''));
    const healMax = scope.end || 0;
    modal.confirm({
      title: `补齐《${card.book_title}》缺失章节？`,
      content: `走书源通道补下载缺失/残缺章节（不消耗 AI token），补齐范围 = 本书拆书范围（${scope.label}）。进度在下载管理中实时显示，完成后可点书籍图标查看目录核对。`,
      okText: '开始补齐',
      cancelText: '取消',
      onOk: async () => {
        setHealingIds((prev) => new Set(prev).add(bookId));
        // V26.5: 补缺章也注册进下载管理（进度/记录统一可见）
        useDownloadStore.getState().registerTask(bookId, card.book_title || '未知书名', healMax > 0 ? healMax : undefined);
        try {
          await retryMissingChaptersApi(bookId, healMax);
          // heal 端点是异步的（后台启动任务立即返回），不报 retry_count——
          // 只要 HTTP 200 就代表任务已启动，结果看下方进度框
          message.info('补缺章任务已启动，进度在下载管理中实时显示，完成后可点书籍图标查看目录核对');
        } catch (e: unknown) {
          const errObj = e as { response?: { status?: number; data?: { detail?: string } }; message?: string };
          const status = errObj?.response?.status;
          const detail = errObj?.response?.data?.detail || errObj?.message || '未知错误';
          if (status === 409) {
            // 该书有下载/拆书任务在跑：这是正常的临时状态，用提示不用报错
            message.info(String(detail));
          } else {
            message.error(`补齐任务启动失败：${detail}`);
          }
          // 启动失败时清理刚才注册的 pending 任务，防止面板出现 0 章假死转圈记录
          useDownloadStore.setState((s) => ({
            tasks: s.tasks.filter((t) => t.bookId !== bookId || t.status !== 'pending'),
          }));
        } finally {
          setHealingIds((prev) => {
            const next = new Set(prev);
            next.delete(bookId);
            return next;
          });
        }
      },
    });
  };

  // 取某本书的拆书过程记录：本次会话结果优先，否则回退已存素材卡里的（刷新后仍在）
  const getDeconCov = (bookId: string): DeconCoverage | null => {
    if (deconCoverage[bookId]) return deconCoverage[bookId];
    const card = sourceCards.find(
      (c) => c.type === 'book_analysis' && String(c.book_id ?? '') === bookId,
    ) as DeconSourceCard | undefined;
    return card?.coverage || null;
  };

  // 取某本书的拆书基因（book_analysis 卡里的最终结果；axios 拦截器已转 camelCase，兼容旧 snake_case）
  const getDeconGenes = (bookId: string): Record<string, unknown> | null => {
    const card = sourceCards.find(
      (c) => c.type === 'book_analysis' && String(c.book_id ?? '') === bookId,
    ) as DeconSourceCard | undefined;
    return card?.genes || null;
  };

  // 把缺失章节号压缩成「第11-20章、第31章」式区间表达
  const formatChapRanges = (nums: number[]): string => {
    if (!nums.length) return '';
    const parts: string[] = [];
    let start = nums[0];
    let prev = nums[0];
    for (let i = 1; i <= nums.length; i++) {
      const n = nums[i];
      if (n !== prev + 1) {
        parts.push(start === prev ? `第${start}章` : `第${start}-${prev}章`);
        start = n;
      }
      prev = n;
    }
    return parts.join('、');
  };

  // 拆书可复用手法的维度配色（v3 商业拆解维度）
  const DIM_LABELS: Record<string, string> = {
    开篇: '开篇', 节奏: '节奏', 人设: '人设', 金手指: '金手指', 情绪: '情绪', 对话: '对话', 其他: '其他',
  };
  const DIM_COLORS: Record<string, string> = {
    开篇: 'orange', 节奏: 'cyan', 人设: 'purple', 金手指: 'gold', 情绪: 'magenta', 对话: 'geekblue', 其他: 'default',
  };
  const HOOK_TYPE_COLORS: Record<string, string> = {
    危机式: 'red', 悬念式: 'orange', 揭秘式: 'purple', 威胁式: 'volcano', 选择式: 'geekblue', 期待式: 'cyan',
  };

  // 小节标题
  const SectionTitle = ({ text }: { text: string }) => (
    <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', margin: '10px 0 6px' }}>
      {text}
    </div>
  );
  // 键值行
  const KV = ({ k, v }: { k: string; v: React.ReactNode }) =>
    v ? (
      <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: '19px', marginTop: 2 }}>
        <Text strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>{k}：</Text>
        {String(v)}
      </div>
    ) : null;

  const cardBox: React.CSSProperties = {
    padding: '6px 8px', marginBottom: 6, border: '1px solid var(--ds-border)', borderRadius: 6, background: 'var(--ds-canvas)',
  };
  // axios 拦截器会把响应键转 camelCase；后端/缓存可能仍是 snake_case，双格式取值
  const pick = (o: Record<string, any> | undefined | null, camel: string, snake: string) => o?.[camel] ?? o?.[snake];

  // 拆书记录内容构建（① 全书商业拆解 ② 开篇精拆 ③ 逐段章纲）：
  // 折叠小卡（限高）与详情抽屉（全文）共用同一份 content
  const buildDeconDetail = (bookId: string): { summaryParts: string[]; content: React.ReactNode } | null => {
    const cov = getDeconCov(bookId);
    const genes = getDeconGenes(bookId);
    if (!cov && !genes) return null;
    const report: Record<string, any> = cov?.report || {};
    const opening: Record<string, any> = cov?.opening || {};
    const pacing: Record<string, any> = cov?.pacing || {};
    const outlines: Record<string, any>[] = Array.isArray(cov?.outlineSegments) ? cov.outlineSegments : Array.isArray(cov?.outline_segments) ? cov.outline_segments : [];
    const openingChapters: Record<string, any>[] = Array.isArray(opening.chapters) ? opening.chapters : [];
    const missing: number[] = Array.isArray(cov?.chapter_no_missing) ? cov.chapter_no_missing : [];
    const techniques: (string | Record<string, any>)[] = Array.isArray(report.reusableTechniques)
      ? report.reusableTechniques
      : Array.isArray(report.reusable_techniques)
        ? report.reusable_techniques
        : Array.isArray(genes?.tropeTags)
          ? genes.tropeTags
          : Array.isArray(genes?.trope_tags)
            ? genes.trope_tags
            : [];
    const gf: Record<string, any> | null = report.goldenFinger || report.golden_finger || null;
    const cpf: Record<string, any> | null = report.coolPointFormula || report.cool_point_formula || null;
    const charsList: Record<string, any>[] = Array.isArray(report.characters) ? report.characters : [];
    const hasV3 = !!(report.genre_track || report.genreTrack || outlines.length);
    const avgCool = pick(pacing, 'avgCoolInterval', 'avg_cool_interval');

    const summaryParts = [
      cov?.chars ? `${(cov.chars / 10000).toFixed(1)} 万字` : '',
      outlines.length ? `拆出 ${outlines.reduce((n: number, s) => n + (s.chapters?.length || 0), 0)} 章章纲` : (cov?.chunks ? `分 ${cov.chunks} 段分析` : ''),
      // 口径说明：入库 = 下载进库的章节数（相对下载计划）；正文拆至 = 原书章节编号（可能有跳号）
      cov?.chapters_local ? `入库 ${cov.chapters_local}${cov.chapters_total ? `/${cov.chapters_total}` : ''} 章` : '',
      cov?.chapter_no_last ? `正文已拆至 第${cov.chapter_no_last}章` : '',
      missing.length ? `编号缺 ${missing.length} 章（${formatChapRanges(missing)}，可补齐后重拆）` : '',
      pacing?.avgCoolInterval || pacing?.avg_cool_interval ? `爽点约每 ${avgCool} 章一次` : '',
      techniques.length ? `${techniques.length} 条可复用手法` : '',
      cov?.analyze_seconds ? `用时 ${Math.round(cov.analyze_seconds)} 秒` : '',
      cov?.cached_full ? '整体缓存命中' : (cov?.cached_chunks && cov.cached_chunks > 0 ? `${cov.cached_chunks} 段命中缓存` : ''),
      deconAssetSummaryText(cov),
    ].filter(Boolean);
    const content = (
      <>
                {!hasV3 && (
                  <Text type="warning" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>
                    本条为旧版拆书结果（只有粗略要点），点「重新拆书」可重拆出章纲与商业拆解。
                  </Text>
                )}

                {/* ── ① 全书商业拆解 ── */}
                {hasV3 && (
                  <>
                    <SectionTitle text="① 全书商业拆解" />
                    <div style={cardBox}>
                      <KV k="题材赛道" v={report.genre_track || report.genreTrack} />
                      <KV k="一句话主线" v={report.one_line_story || report.oneLineStory} />
                      <KV k="情绪价值" v={report.emotion_value || report.emotionValue} />
                    </div>
                    {gf && (
                      <div style={cardBox}>
                        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                          金手指逻辑卡{gf.name ? ` · ${gf.name}` : ''}
                        </div>
                        <KV k="登场时机" v={gf.debut} />
                        <KV k="运作方式" v={gf.mechanism} />
                        <KV k="限制代价" v={gf.cost_limit || gf.costLimit} />
                        <KV k="升级路径" v={gf.upgrade_path || gf.upgradePath} />
                        <KV k="如何服务剧情" v={gf.serves_plot || gf.servesPlot} />
                      </div>
                    )}
                    {charsList.length > 0 && (
                      <div style={cardBox}>
                        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 4 }}>
                          人设卡（表面 vs 实际）
                        </div>
                        {charsList.slice(0, 8).map((c: Record<string, any>, i: number) => (
                          <div key={i} style={{ fontSize: 12, lineHeight: '19px', marginTop: 2 }}>
                            <Tag color={c.role === '主角' ? 'purple' : c.role === '反派' ? 'red' : 'default'} style={{ margin: 0, fontSize: 11 }}>
                              {c.role || '角色'}·{c.name || '?'}
                            </Tag>
                            <Text style={{ fontSize: 12 }}>表面：{c.surface}</Text>
                            <Text type="secondary" style={{ fontSize: 12 }}>｜实际：{c.actual}</Text>
                            {c.function ? <Text type="secondary" style={{ fontSize: 12 }}>｜功能：{c.function}</Text> : null}
                          </div>
                        ))}
                      </div>
                    )}
                    {cpf && (
                      <div style={cardBox}>
                        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 4 }}>
                          爽点公式
                        </div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: 4 }}>
                          {(Array.isArray(cpf.types) ? cpf.types : []).slice(0, 8).map((t: string, i: number) => (
                            <Tag key={i} color="volcano" style={{ margin: 0, fontSize: 11 }}>{t}</Tag>
                          ))}
                        </div>
                        <KV k="触发公式" v={pick(cpf, 'triggerPattern', 'trigger_pattern')} />
                        <KV k="间隔规律" v={cpf.interval} />
                        {avgCool ? (
                          <KV k="机械统计" v={`本章库 ${pick(pacing, 'chaptersFound', 'chapters_found') || 0} 章中 ${(pick(pacing, 'coolPointChapters', 'cool_point_chapters') || []).length} 章有爽点，平均间隔 ${avgCool} 章（间隔基于 AI 自报的爽点标注计算，供参考，不宜当硬指标）`} />
                        ) : null}
                        {(pick(pacing, 'topEmotions', 'top_emotions') || []).length > 0 && (
                          <KV k="高频情绪" v={(pick(pacing, 'topEmotions', 'top_emotions') as [string, number][]).map(([e, n]) => `${e}×${n}`).join('、')} />
                        )}
                      </div>
                    )}
                    {report.pacing_summary || report.pacingSummary ? (
                      <div style={cardBox}>
                        <KV k="节奏规律" v={report.pacing_summary || report.pacingSummary} />
                      </div>
                    ) : null}
                    {(() => {
                      // 作者风格卡：报告级 author_style 四字段（签名/幽默/猎奇/借鉴），snake/camel 双格式
                      const as: Record<string, any> | null = report.authorStyle || report.author_style || null;
                      const sig = Array.isArray(as?.signature) ? as.signature.join('、') : as?.signature;
                      const hp = as?.humor_pattern || as?.humorPattern;
                      const wa = as?.weird_appetite || as?.weirdAppetite;
                      const ba = as?.borrow_advice || as?.borrowAdvice;
                      if (!as || (!sig && !hp && !wa && !ba)) return null;
                      return (
                        <div style={cardBox}>
                          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 4 }}>
                            作者风格卡
                          </div>
                          <KV k="签名风格" v={sig} />
                          <KV k="幽默规律" v={hp} />
                          <KV k="猎奇倾向" v={wa} />
                          <KV k="借鉴建议" v={ba} />
                        </div>
                      );
                    })()}
                    {techniques.length > 0 && (
                      <>
                        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', margin: '6px 0 4px' }}>
                          可复用手法（{techniques.length} 条 · 悬停看做法与原文依据）· 已供来源提炼与 AI 构思参考
                        </div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                          {techniques.map((t, i) => {
                            const obj = (typeof t === 'object' && t !== null ? t : { label: String(t) }) as Record<string, unknown>;
                            const dim = String(obj.dimension || '');
                            const label = String(obj.label || '');
                            const desc = String(obj.description || '');
                            return (
                              <Tooltip key={i} title={clipWithEllipsis(desc, 200) || '无说明'} placement="top">
                                <Tag color={DIM_COLORS[dim] || 'default'} style={{ margin: 0, fontSize: 12 }}>
                                  {DIM_LABELS[dim] || dim || '手法'} · {label}
                                </Tag>
                              </Tooltip>
                            );
                          })}
                        </div>
                      </>
                    )}
                  </>
                )}

                {/* ── ② 开篇精拆（黄金前五章） ── */}
                {openingChapters.length > 0 && (
                  <>
                    <SectionTitle text="② 开篇精拆（黄金前五章）" />
                    {opening.opening_summary || opening.openingSummary ? (
                      <div style={{ ...cardBox, background: 'var(--ds-surface)' }}>
                        <KV k="开篇设计" v={opening.opening_summary || opening.openingSummary} />
                      </div>
                    ) : null}
                    {openingChapters.map((c: Record<string, any>, i: number) => (
                      <div key={i} style={cardBox}>
                        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                          第{pick(c, 'chapterNo', 'chapter_no') ?? '?'}章 {c.title}
                          {(() => { const ht = pick(c, 'hookType', 'hook_type'); return ht && ht !== '无' ? (
                            <Tag color={HOOK_TYPE_COLORS[ht] || 'default'} style={{ margin: '0 0 0 6px', fontSize: 11 }}>{ht}钩子</Tag>
                          ) : null; })()}
                        </div>
                        <KV k="核心任务" v={pick(c, 'coreGoal', 'core_goal')} />
                        <KV k="开篇钩子" v={pick(c, 'openingHook', 'opening_hook')} />
                        <KV k="核心冲突" v={c.conflict} />
                        <KV k="爽点/情绪点" v={pick(c, 'coolPoint', 'cool_point')} />
                        <KV k="章末卡点" v={pick(c, 'endingHook', 'ending_hook')} />
                        <KV k="可复用技巧" v={c.reusable} />
                      </div>
                    ))}
                  </>
                )}

                {/* ── ③ 逐段章纲 ── */}
                {outlines.length > 0 && (
                  <>
                    <SectionTitle text="③ 逐段章纲（情节 → 情绪 → 读者反应 → 章末钩子）" />
                    {outlines.map((s: Record<string, any>, i: number) => (
                      <div key={i} style={{ marginBottom: 8 }}>
                        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                          第 {s.index}/{outlines.length} 段{s.chapter ? ` · ${s.chapter}` : ''}
                          {s.chapters?.length ? <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}> · {s.chapters.length} 章</Text> : null}
                        </div>
                        {s.segment_summary || s.segmentSummary ? (
                          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: '18px', margin: '2px 0 4px' }}>
                            本段剧情：{s.segment_summary || s.segmentSummary}
                          </div>
                        ) : null}
                        {(s.chapters || []).slice(0, 30).map((c: Record<string, any>, j: number) => {
                          const chNo = pick(c, 'chapterNo', 'chapter_no');
                          const chHookType = pick(c, 'hookType', 'hook_type');
                          const chEmotions: Record<string, any>[] = pick(c, 'emotionPoints', 'emotion_points') || [];
                          const chCool = pick(c, 'coolPoint', 'cool_point');
                          return (
                          <div key={j} style={{ ...cardBox, marginBottom: 4 }}>
                            <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                              {chNo ? `第${chNo}章` : ''} {c.title || ''}
                              {chCool ? <Tag color="volcano" style={{ margin: '0 0 0 6px', fontSize: 11 }}>爽点</Tag> : null}
                              {chHookType && chHookType !== '无' ? (
                                <Tag color={HOOK_TYPE_COLORS[chHookType] || 'default'} style={{ margin: '0 0 0 4px', fontSize: 11 }}>{chHookType}</Tag>
                              ) : null}
                            </div>
                            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: '18px', marginTop: 2 }}>
                              {c.summary}
                            </div>
                            {(() => {
                              const chGoal = pick(c, 'goal', 'goal');
                              return chGoal ? (
                                <div style={{ fontSize: 12, lineHeight: '18px', marginTop: 2 }}>
                                  <Text strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>叙事任务：</Text>
                                  <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>{chGoal}</Text>
                                </div>
                              ) : null;
                            })()}
                            {chEmotions.length > 0 && (
                              <div style={{ fontSize: 12, lineHeight: '18px', marginTop: 2 }}>
                                {chEmotions.slice(0, 5).map((ep: Record<string, any>, k: number) => {
                                  const epTech = pick(ep, 'technique', 'technique');
                                  return (
                                  <div key={k}>
                                    <Text type="secondary" style={{ fontSize: 12 }}>{ep.plot}</Text>
                                    <Tag color="magenta" style={{ margin: '0 4px', fontSize: 11 }}>{ep.emotion}</Tag>
                                    <Text style={{ fontSize: 12 }}>{pick(ep, 'readerReaction', 'reader_reaction')}</Text>
                                    {epTech ? (
                                      <div style={{ paddingLeft: 2 }}>
                                        <Text type="secondary" style={{ fontSize: 11.5 }}>└ 手法：{epTech}</Text>
                                      </div>
                                    ) : null}
                                  </div>
                                  );
                                })}
                              </div>
                            )}
                            {c.hook ? (
                              <div style={{ fontSize: 12, marginTop: 2 }}>
                                <Text strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>钩子：</Text>
                                <Text style={{ fontSize: 12 }}>{c.hook}</Text>
                              </div>
                            ) : null}
                            {(() => {
                              const chCoolDesc = pick(c, 'coolDesc', 'cool_desc');
                              return chCool && chCoolDesc ? (
                                <div style={{ fontSize: 12, lineHeight: '18px', marginTop: 1 }}>
                                  <Text strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>爽点链：</Text>
                                  <Text style={{ fontSize: 12 }}>{chCoolDesc}</Text>
                                </div>
                              ) : null;
                            })()}
                            {(() => {
                              const chMech = pick(c, 'hookMechanism', 'hook_mechanism');
                              return chMech ? (
                                <div style={{ fontSize: 12, lineHeight: '18px', marginTop: 1 }}>
                                  <Text type="secondary" style={{ fontSize: 11.5 }}>└ 为什么钩得住：{chMech}</Text>
                                </div>
                              ) : null;
                            })()}
                            {(() => {
                              const chTechs: Record<string, any>[] = Array.isArray(pick(c, 'techniques', 'techniques')) ? pick(c, 'techniques', 'techniques') : [];
                              if (!chTechs.length) return null;
                              return (
                                <div style={{ fontSize: 12, lineHeight: '18px', marginTop: 3, borderTop: '1px dashed var(--ds-border)', paddingTop: 3 }}>
                                  {chTechs.slice(0, 2).map((t: Record<string, any>, k: number) => (
                                    <div key={k}>
                                      <Tag color="geekblue" style={{ margin: '0 4px 0 0', fontSize: 11 }}>{t.name || '手法'}</Tag>
                                      <Text style={{ fontSize: 12 }}>{pick(t, 'how', 'how')}</Text>
                                      {pick(t, 'reuse', 'reuse') ? (
                                        <div style={{ paddingLeft: 2 }}>
                                          <Text type="secondary" style={{ fontSize: 11.5 }}>└ 可复用：{pick(t, 'reuse', 'reuse')}</Text>
                                        </div>
                                      ) : null}
                                    </div>
                                  ))}
                                </div>
                              );
                            })()}
                          </div>
                          );
                        })}
                      </div>
                    ))}
                  </>
                )}

                {/* ── ④⑤⑥ 知识资产：实体图谱 / 关系网 / 伏笔台账 / 角色出场轨迹（V26.3） ── */}
                <DeconAssetsCards cov={cov} />

                {outlines.length === 0 && cov?.cached_full && (
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    本书为整体缓存载入（此前已拆过）。
                  </Text>
                )}
      </>
    );
    return { summaryParts, content };
  };

  // 卡片内折叠版拆书记录（限高 420px；点「查看全文」打开详情抽屉看完整内容）
  const renderDeconRecord = (bookId: string) => {
    const detail = buildDeconDetail(bookId);
    if (!detail) return null;
    return (
      <Collapse
        size="small"
        ghost
        style={{ marginTop: 2 }}
        items={[
          {
            key: 'record',
            label: (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  拆书记录{detail.summaryParts.length ? `（${detail.summaryParts.join(' · ')}）` : ''}
                </Text>
                <Button
                  size="small"
                  type="link"
                  style={{ padding: 0, fontSize: 12, height: 'auto', flexShrink: 0 }}
                  onClick={(e) => {
                    e.stopPropagation();
                    setDetailBookId(bookId);
                  }}
                >
                  查看全文
                </Button>
              </div>
            ),
            children: <div style={{ maxHeight: 420, overflow: 'auto' }}>{detail.content}</div>,
          },
        ]}
      />
    );
  };

  // 拆书详情抽屉：书名 / 运行状态派生
  const detailBook = useMemo(() => {
    if (!detailBookId) return null;
    const rc = rankingCards.find((c) => String(c.book_id ?? '') === detailBookId) as DeconSourceCard | undefined;
    const ac = sourceCards.find(
      (c) => c.type === 'book_analysis' && String(c.book_id ?? '') === detailBookId,
    ) as DeconSourceCard | undefined;
    return {
      id: detailBookId,
      title: rc?.book_title || ac?.book_title || '未知书名',
      running: deconstructingIds.has(detailBookId),
      queued: queuedIds.includes(detailBookId) && !deconstructingIds.has(detailBookId),
    };
  }, [detailBookId, rankingCards, sourceCards, deconstructingIds, queuedIds]);

  // V26.6: 结构借鉴——把该书的剧情事件卡/爽点节奏映射为用户自己故事的大纲草案
  const [borrowing, setBorrowing] = useState(false);
  const handleBorrowOutline = async (evCards: Record<string, unknown>[], cov: DeconCoverage | null | undefined, bookTitle: string) => {
    const bp = (project?.blueprint ?? {}) as unknown as Record<string, unknown>;
    try {
      setBorrowing(true);
      const draft = await borrowOutlineDraft({
        book_title: bookTitle,
        event_cards: evCards,
        pacing: (cov?.pacing as Record<string, unknown>) || {},
        blueprint: {
          channel: String(bp.channel ?? ''),
          category: String(bp.category ?? ''),
          genres: Array.isArray(bp.core_genres) ? (bp.core_genres as string[]) : [],
          tags: Array.isArray(bp.key_tags) ? (bp.key_tags as string[]) : [],
          title: String(bp.title ?? ''),
        },
      });
      if (!draft.trim()) {
        message.error('大纲草案生成失败（AI 未返回内容）');
        return;
      }
      modal.confirm({
        title: `已生成《${bookTitle}》结构借鉴的大纲草案`,
        width: 'min(720px, 92vw)',
        content: (
          <div style={{ maxHeight: 420, overflow: 'auto', whiteSpace: 'pre-wrap', fontSize: 12.5, lineHeight: 1.7 }}>
            {draft}
          </div>
        ),
        okText: '写入主线大纲草稿',
        cancelText: '取消',
        onOk: async () => {
          const stageContents = (project?.stage_contents ?? {}) as Record<string, unknown>;
          const existing = (stageContents.outline ?? {}) as Record<string, unknown>;
          await updateProject(project.project_id, {
            stage_contents: {
              ...stageContents,
              outline: { ...existing, draft },
            },
          } as Partial<IncubationProject>);
          message.success('大纲草案已写入「主线大纲」草稿（可到该阶段查看与修改）');
        },
      });
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(`结构借鉴失败：${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      setBorrowing(false);
    }
  };

  // ── 拆书详情导出：格式（txt/md/html）+ 导出目录路径 → 后端落盘 ──
  // 目录回填优先级：上次用过的路径（localStorage）> 系统导出根目录（/api/reader/settings/export-root）
  useEffect(() => {
    if (!exportOpen || exportDirLoadedRef.current) return;
    exportDirLoadedRef.current = true;
    const saved = localStorage.getItem('decon_export_dir_v1');
    if (saved) {
      setExportDir(saved);
      return;
    }
    (async () => {
      try {
        const res = await fetch('/api/reader/settings/export-root');
        if (!res.ok) throw new Error(`查询导出根目录失败: ${res.status}`);
        const data = await res.json();
        const root = String(data?.root || '').replace(/[\\/]+$/, '');
        if (root) setExportDir(`${root}/拆书详情`);
      } catch (e) {
        console.warn('[拆书导出] 读取导出根目录失败，可手动填写目录路径:', e);
      }
    })();
  }, [exportOpen]);

  const exportDirPreview = () =>
    `${(detailBook?.title || '拆书详情').replace(/[\\/:*?"<>|]/g, '_')}_拆书详情.${exportFmt}`;

  const handleExportDetail = async () => {
    if (!detailBookId || !detailBook) return;
    const detail = buildDeconDetail(detailBookId);
    const cov = getDeconCov(detailBookId);
    if (!detail || !cov) {
      message.warning('本书暂无可导出的拆书记录，先点「拆书」生成');
      return;
    }
    setExporting(true);
    try {
      const blocks = buildDeconExportBlocks({
        title: detailBook.title,
        summaryParts: detail.summaryParts,
        cov,
        genes: getDeconGenes(detailBookId),
        logs: deconLogs[detailBookId] || [],
        includeLogs: exportInclLogs,
      });
      const content = renderDeconDoc(blocks, exportFmt);
      const dir = exportDir.trim();
      const res = await exportDeconDetail({
        filename: `《${detailBook.title}》拆书详情`,
        content,
        format: exportFmt,
        output_dir: dir || undefined,
      });
      setLastExportPath(res.filepath);
      if (dir) localStorage.setItem('decon_export_dir_v1', dir);
      const kb = res.size_bytes / 1024;
      message.success(`导出成功：${res.filename}（${kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb.toFixed(1)} KB`}）`);
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(err?.response?.data?.detail || err?.message || '导出失败');
    } finally {
      setExporting(false);
    }
  };

  const handleOpenExportDir = async () => {
    if (!lastExportPath) return;
    try {
      const dir = lastExportPath.replace(/[\\/][^\\/]+$/, '');
      const r = await openDeconExportDir(dir);
      if (!r.opened) message.info('导出目录打开失败');
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(err?.response?.data?.detail || err?.message || '打开目录失败');
    }
  };

  // V23.1: 过程日志区随内容自适应增高（不再固定 240px 小框），
  // 且不做 scrollIntoView 强制跳底——旧内容纹丝不动，新内容在下方追加，
  // 用户随时可回看完整过程（此前「新内容顶走旧内容」就是固定框+自动跳底导致）

  const handleComplete = () => {
    if (rankingCards.length === 0) {
      // 内嵌 WebView 会静默拦截 window.confirm（返回 undefined），必须用 antd Modal.confirm
      modal.confirm({
        title: '尚未加入任何扫榜书籍',
        content: '确定要在不加入任何书籍的情况下完成本阶段吗？',
        okText: '确定跳过',
        cancelText: '返回选书',
        onOk: () => {
          setDrawerOpen(false);
          onComplete();
        },
      });
      return;
    }
    setDrawerOpen(false);
    onComplete();
  };

  // 分类 Select 选项（含"全部"入口）
  const categoryOptions = useMemo(() => [
    { label: '全部（跨分类排行）', value: '' },
    ...categories.map((c) => ({ label: c.name, value: c.name })),
  ], [categories]);

  return (
    <div style={{ padding: '8px 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 16, flexWrap: 'wrap' }}>
        <RiseOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
        <Title level={4} style={{ margin: 0 }}>AI 扫榜</Title>
        <Tag color="cyan" style={{ margin: 0, fontSize: 11 }}>来源处理 · 按分类选书</Tag>
        {/* 名字与机制都走全站唯一入口（T-224）：名字 = plainCopy.SKILL_SETTINGS，
            机制 = openSkillPanel → 全局面板，本面板不再自带标题与弹窗 */}
        <SkillSettingButton featureKey="incubate" style={{ color: 'var(--ds-accent)' }} />
      </div>
      <Text type="secondary" style={{ fontSize: 13, display: 'block', marginBottom: 16 }}>
        AI 扫榜按「性别频道 + 分类」筛选番茄真实榜单书籍（不同于排行榜的跨分类全局排行）。
        点击书籍卡片右下角「加入素材库」即可把该书作为市场素材写入当前项目。
      </Text>

      {/* 已加入素材统计 */}
      <Card size="small" style={{ marginBottom: 16 }}>
        <Space>
          <Tag color={rankingCards.length > 0 ? 'success' : 'default'}>
            已加入素材库 {rankingCards.length} 本
          </Tag>
          <Text type="secondary" style={{ fontSize: 12 }}>
            点击书籍卡片即可加入，加入后该卡片显示"已加入"
          </Text>
        </Space>
      </Card>

      {/* 已选书籍清单：可见 + 可逐本移除 */}
      {rankingCards.length > 0 && (
        <div style={{ marginBottom: 16, display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Text strong style={{ fontSize: 13 }}>已选择的书籍</Text>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              {/* V27: 全局「拆书范围」下拉已删——范围一律逐本书在行内「范围」按钮里按目录选 */}
              {overrideCount > 0 && (
                <Tooltip title={`${overrideCount} 本书设了单独范围，点「重置」全部恢复默认（前 ${defaultDepth.max ?? '∞'} 章）`}>
                  <Button
                    size="small"
                    type="link"
                    onClick={() => setRangeOverrides({})}
                    style={{ padding: 0, fontSize: 12 }}
                  >
                    {overrideCount} 本已设范围·重置
                  </Button>
                </Tooltip>
              )}
              {/* V26.5: 拆书参数（分片字数/并发，localStorage 持久化；0=环境默认） */}
              <Tooltip title="【一般保持 0 不用改】每片正文接近该字数切给 AI，引擎自动按章边界切分（不会切断章节）。0=默认 30000 字≈15 章/片（模型单次调用甜点，输入远在 128K 稳定区内）。上限 60000≈30 章/片——章纲输出会逼近截断线且中段信息易丢，仅在章纲遗漏时短暂调小（如 20000），不建议调大">
                <InputNumber
                  size="small"
                  min={0}
                  max={60000}
                  step={2000}
                  value={chunkChars || 0}
                  onChange={(v) => setChunkChars(Number(v) || 0)}
                  addonBefore="分片"
                  style={{ width: 150 }}
                />
              </Tooltip>
              <Tooltip title="【一般保持 0 不用改】同时拆几片，0=默认 5 路。单本拆书保持默认；多本书同时拆时每本各占 5 路（2 本=10 路并发）——仅当出现限流/超时报错时调小到 2-3；云端 API 可保持默认">
                <InputNumber
                  size="small"
                  min={0}
                  max={6}
                  value={chunkConcurrency || 0}
                  onChange={(v) => setChunkConcurrency(Number(v) || 0)}
                  addonBefore="并发"
                  style={{ width: 118 }}
                />
              </Tooltip>
            </div>
          </div>
          {rankingCards.map((c) => (
            <div
              key={c.id}
              style={{
                display: 'flex', alignItems: 'center', gap: 10,
                padding: '8px 12px',
                border: '1px solid var(--ds-border)',
                borderRadius: 8,
                background: 'var(--ds-canvas)',
              }}
            >
              <Tooltip title="查看章节目录与下载状态">
                <BookOutlined
                  onClick={() => setCatalogBook({ id: String(c.book_id ?? ''), title: c.book_title || '未知书名' })}
                  style={{ color: 'var(--ds-accent)', flexShrink: 0, cursor: 'pointer', fontSize: 16 }}
                />
              </Tooltip>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 13, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {c.book_title || '未知书名'}
                </div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {c.book_author || '未知作者'}
                  {c.category ? ` · ${c.category}` : ''}
                  {/* 名次属于"哪一榜"必须跟着卡片走：老卡片没有这个字段，
                      它们全部来自阅读榜（此前只有这一榜），兜底才是诚实的 */}
                  {c.rank ? ` · ${c.rank_type || '阅读榜'}第 ${c.rank} 名` : ''}
                </Text>
                {queuedIds.includes(String(c.book_id ?? '')) && !deconstructingIds.has(String(c.book_id ?? '')) && (
                  <div
                    onClick={() => setDetailBookId(String(c.book_id ?? ''))}
                    style={{
                      marginTop: 4,
                      padding: '5px 8px',
                      background: 'var(--ds-surface)',
                      border: '1px solid var(--ds-border)',
                      borderRadius: 6,
                      cursor: 'pointer',
                    }}
                  >
                    <Text type="secondary" style={{ fontSize: 12, display: 'block' }}>
                      ⏳ 排队中：当前已有 2 本在同时拆书，有空闲槽位后自动开始
                    </Text>
                    <Text type="secondary" style={{ fontSize: 11, display: 'block', marginTop: 2 }}>
                      点击查看详情 ↓
                    </Text>
                  </div>
                )}
                {deconstructingIds.has(String(c.book_id ?? '')) && (
                  <div
                    onClick={() => setDetailBookId(String(c.book_id ?? ''))}
                    style={{
                      marginTop: 4,
                      padding: '5px 8px',
                      background: 'var(--ds-surface)',
                      border: '1px solid var(--ds-border)',
                      borderRadius: 6,
                      cursor: 'pointer',
                    }}
                  >
                    <Text
                      type="warning"
                      style={{ fontSize: 12, whiteSpace: 'pre-wrap', wordBreak: 'break-all', lineHeight: '18px', display: 'block' }}
                    >
                      ⏳ {deconStatus[String(c.book_id ?? '')] || '准备拆书…'}
                    </Text>
                    <Text type="secondary" style={{ fontSize: 11, display: 'block', marginTop: 2 }}>
                      点击查看完整拆书过程 ↓
                    </Text>
                  </div>
                )}
                {!deconstructingIds.has(String(c.book_id ?? '')) && renderDeconRecord(String(c.book_id ?? ''))}
              </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
        {/* V26.9: 逐本拆书范围。上面那排「拆书范围」是全局默认，这里只给本书覆写——
            有的书只想拆前 10 章看套路，有的要拆全本，不必为一本书把整批范围改掉 */}
        {/* V27: 逐本拆书范围——按完整目录选任意章节区间（单段限长），同一本书可多段排队 */}
        <BookScopePicker
          bookId={String(c.book_id ?? '')}
          currentLabel={bookScope(String(c.book_id ?? '')).label}
          hasOverride={Boolean(rangeOverrides[String(c.book_id ?? '')])}
          queuedLabels={queuedScopeLabels[String(c.book_id ?? '')] || []}
          continueFrom={sourceCards
            .filter((sc) => sc.type === 'book_analysis' && String(sc.book_id ?? '') === String(c.book_id ?? ''))
            .reduce((mx: number, sc) => Math.max(mx, Number(sc.coverage?.range_end) || 0), 0)}
          onApply={(sc) => setRangeOverrides((prev) => ({ ...prev, [String(c.book_id ?? '')]: sc }))}
          onClear={() => setRangeOverrides((prev) => {
            const next = { ...prev };
            delete next[String(c.book_id ?? '')];
            return next;
          })}
        />
        {(queuedScopeLabels[String(c.book_id ?? '')] || []).length > 0 && (
          <Tag color="processing" style={{ margin: 0, fontSize: 11 }}>
            队列 {(queuedScopeLabels[String(c.book_id ?? '')] || []).length}
          </Tag>
        )}
        {analysisBookIds.has(String(c.book_id ?? '')) && (
          <Tag color="success" style={{ margin: 0 }}>已拆书</Tag>
        )}
        {/* V26.6: 拆书进行中显示「取消」——停止后端任务+底层下载，立即释放 */}
        {deconstructingIds.has(String(c.book_id ?? '')) && (
          <Button
            size="small"
            danger
            onClick={() => cancelDeconstructFor(String(c.book_id ?? ''), String(c.book_title || ''))}
          >
            取消
          </Button>
        )}
        {/* 排队中（尚未起跑）也要能撤：这类取消零消耗 */}
        {queuedIds.includes(String(c.book_id ?? '')) && !deconstructingIds.has(String(c.book_id ?? '')) && (
          <Button
            size="small"
            onClick={() => cancelDeconstructFor(String(c.book_id ?? ''), String(c.book_title || ''))}
          >
            出队
          </Button>
        )}
        <Tooltip title={analysisBookIds.has(String(c.book_id ?? ''))
                  ? `重新拆书：忽略历史缓存按本书范围（${bookScope(String(c.book_id ?? '')).label}）重拆，覆盖旧记录（约数分钟）`
                  : `全本拆书引擎·按本书范围拆${bookScope(String(c.book_id ?? '')).label}（约数分钟），拆出的要点会大幅提升来源提炼与对标的深度`}>
                  <Button
                    size="small"
                    loading={deconstructingIds.has(String(c.book_id ?? ''))}
                    onClick={() => (analysisBookIds.has(String(c.book_id ?? '')) ? handleRedeconstruct(c) : handleDeconstruct(c))}
                  >
                    {analysisBookIds.has(String(c.book_id ?? '')) ? '重新拆书' : '拆书'}
                  </Button>
                </Tooltip>
                <Tooltip title="缺章补齐：走书源补下载缺失/残缺章节（不消耗 AI token），进度在下载管理中实时显示；该书正在拆书时不可用">
                  <Button
                    size="small"
                    loading={healingIds.has(String(c.book_id ?? '').replace(/^fanqie_/, ''))}
                    disabled={deconstructingIds.has(String(c.book_id ?? ''))}
                    onClick={() => handleHealMissing(c)}
                  >
                    补缺章
                  </Button>
                </Tooltip>
                <Tooltip title="下载小说到本地书库（可在顶部下载管理器查看进度）">
                  <Button
                    size="small"
                    icon={<DownloadOutlined />}
                    onClick={async () => {
                      const rawId = String(c.book_id ?? '').replace(/^fanqie_/, '');
                      if (!rawId) {
                        message.warning('缺少有效的书籍ID，无法下载');
                        return;
                      }
                      const scope = bookScope(String(c.book_id ?? ''));
                      const maxChapters = scope.sampleWindows ? undefined : (scope.end > 0 ? scope.end : undefined);
                      try {
                        await downloadWithProgress(rawId, c.book_title || '', c.book_author || '', c.description || '', maxChapters);
                        message.success(`已启动下载：《${c.book_title}》（${scope.label}），可在下载管理中查看进度`);
                      } catch (err: unknown) {
                        const errMsg = err instanceof Error ? err.message : String(err || '未知错误');
                        message.error(`下载启动失败: ${errMsg}`);
                      }
                    }}
                  >
                    下载
                  </Button>
                </Tooltip>
              </div>
              <Popconfirm
                title="移除这本书？"
                description="移除后 AI 构思与来源提炼不再参考它"
                okText="移除"
                cancelText="取消"
                okButtonProps={{ danger: true }}
                onConfirm={() => handleRemoveCard(String(c.id ?? ''), c.book_title || '未知书名')}
              >
                <Button size="small" type="text" danger>移除</Button>
              </Popconfirm>
            </div>
          ))}
        </div>
      )}

      {/* 操作按钮 */}
      <Space wrap style={{ marginBottom: 16 }}>
        <Button
          type="primary"
          icon={<RiseOutlined />}
          onClick={handleOpenRanking}
          loading={loading}
          disabled={drawerOpen}
        >
          选择书籍 · 打开扫榜面板
        </Button>
      </Space>

      <Modal
        title="AI 扫榜 · 按分类选书加入素材库"
        closable={true}
        onCancel={handleCloseDrawer}
        open={drawerOpen}
        footer={null}
        centered
        width={panelWidth(660)}
        keyboard={true}
        maskClosable={false}
        styles={{ body: { maxHeight: '74vh', overflowY: 'auto' } }}
      >
        {/* 分类选择区：性别频道 + 分类 */}
        <div style={{
          padding: '12px 16px',
          borderBottom: '1px solid var(--ds-border)',
          background: 'var(--ds-canvas)',
          display: 'flex', flexDirection: 'column', gap: 10,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <Text strong style={{ fontSize: 13, whiteSpace: 'nowrap' }}>扫榜范围</Text>
            <Segmented
              size="small"
              value={gender}
              onChange={handleGenderChange}
              options={[
                { label: '男频', value: 'male' },
                { label: '女频', value: 'female' },
              ]}
            />
            {/* 榜单类型：两榜分开入库，切了是真的换一批书（不是只换标题文字） */}
            <Segmented
              size="small"
              value={rankType}
              onChange={(v) => handleRankTypeChange(v as RankType)}
              options={[
                { label: '阅读榜', value: '阅读榜' },
                { label: '新书榜', value: '新书榜' },
              ]}
            />
            <Select
              size="small"
              style={{ minWidth: 180, flex: 1 }}
              placeholder={categoryLoading ? '加载分类中...' : '选择分类（默认跟随项目）'}
              value={selectedCategory}
              onChange={handleCategoryChange}
              loading={categoryLoading}
              options={categoryOptions}
              showSearch
              filterOption={pinyinFilterOption}
              popupMatchSelectWidth={false}
            />
          </div>
          {bpCategory && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              项目目标分类：<Tag color="geekblue" style={{ margin: 0 }}>{bpCategory}</Tag>
              （已默认选中，可手动切换）
            </Text>
          )}
        </div>

        {loading ? (
          <div style={{ textAlign: 'center', padding: '60px 0' }}>
            <Spin size="large" />
            <div style={{ marginTop: 12, color: 'var(--ds-text-muted)', fontSize: 13 }}>
              {selectedCategory ? `正在加载「${selectedCategory}」${rankType}...` : `正在加载全分类${rankType}...`}
            </div>
          </div>
        ) : books.length === 0 ? (
          <Empty description={`「${selectedCategory || '全分类'}」的${rankType}暂无数据——可换分类、换另一榜，或稍后等后台同步`} style={{ padding: '60px 0' }} />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', borderRadius: 10, overflow: 'hidden', background: 'var(--ds-surface)' }}>
            <div style={{
              padding: '12px 16px',
              borderBottom: '1px solid var(--ds-border)',
              background: 'var(--ds-canvas)',
              flexShrink: 0,
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
            }}>
              <Text type="secondary" style={{ fontSize: 13 }}>
                {gender === 'male' ? '男频' : '女频'} · {selectedCategory || '全分类'} {rankType} · 共 {books.length} 本
              </Text>
              <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>点击「加入素材库」收集素材</Tag>
            </div>
            {books.map((book) => {
              const added = loadedIds.has(book.id) || rankingCards.some((c) => c.book_id === (book.book_id || book.id));
              return (
                <RankingBookCard
                  key={book.id}
                  book={book}
                  isDark={isDark}
                  pooled={added}
                  onAddToPool={handleAddToPool}
                  showBorder={true}
                />
              );
            })}
          </div>
        )}
        {!loading && books.length > 0 && (
          <div style={{ marginTop: 16, paddingTop: 16, borderTop: '1px solid var(--ds-border)' }}>
            <Button
              type="primary"
              onClick={handleComplete}
              block
              style={{ background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
            >
              完成「AI 扫榜」处理 {rankingCards.length > 0 ? `(${rankingCards.length} 本)` : ''}
            </Button>
          </div>
        )}
      </Modal>

      {/* V26.4: 章节目录弹窗（点书籍图标 → 官方目录 × 下载状态） */}
      <Modal
        title={`《${catalogBook?.title ?? ''}》章节目录`}
        open={!!catalogBook}
        onCancel={() => setCatalogBook(null)}
        width={panelWidth(720)}
        footer={null}
      >
        {catalogBook && (
          <ChapterCatalogPanel novelId={catalogBook.id} subtitle="官方目录 × 拆书下载状态，缺失章可重新拆书补齐" />
        )}
      </Modal>

      {/* 拆书详情弹窗：过程日志实时回看 + 拆书记录全文 */}
      <Modal
        title={
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingRight: 28, gap: 8, flexWrap: 'wrap' }}>
            <span>{detailBook ? `《${detailBook.title}》拆书详情` : '拆书详情'}</span>
            <Space size={8}>
              {/* V26.6: 结构借鉴——把该书的剧情事件卡/爽点节奏映射为用户自己故事的大纲草案 */}
              {(() => {
                const covB = detailBookId ? getDeconCov(detailBookId) : null;
                const evB = covB?.eventCards ?? covB?.event_cards ?? [];
                if (!detailBookId || !evB.length || !detailBook) return null;
                return (
                  <Tooltip title="从该书的剧情事件+爽点节奏提取结构套路，套到你的设定上产出你自己故事的大纲草案（只借结构，不复用内容）">
                    <Button
                      size="small"
                      type="primary"
                      ghost
                      loading={borrowing}
                      onClick={() => handleBorrowOutline(evB, covB, detailBook.title)}
                    >
                      借鉴为大纲草案
                    </Button>
                  </Tooltip>
                );
              })()}
              <Button
                size="small"
                icon={<ExportOutlined />}
                loading={exporting}
                disabled={!detailBookId || !buildDeconDetail(detailBookId)}
                onClick={() => {
                  setLastExportPath('');
                  setExportOpen(true);
                }}
              >
                导出
              </Button>
            </Space>
          </div>
        }
        closable={true}
        onCancel={() => setDetailBookId(null)}
        open={!!detailBookId}
        footer={null}
        centered
        width={panelWidth(Math.max(720, detailWidth))}
        keyboard={true}
        maskClosable={true}
        styles={{ body: { maxHeight: '76vh', overflowY: 'auto' } }}
      >
        <style>{`.resizable-decon-drawer .ant-drawer-content { position: relative; }`}</style>
        {/* 左缘拖拽手柄：按住左右拖动调整抽屉宽度 */}
        <div
          onMouseDown={startDetailResize}
          title="←→ 拖拽调整宽度"
          style={{
            position: 'absolute', left: 0, top: 0, bottom: 0, width: 7,
            cursor: 'ew-resize', zIndex: DS_Z.control, background: 'transparent',
            transition: 'background 0.2s',
          }}
          onMouseEnter={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'var(--ds-accent)'; }}
          onMouseLeave={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'transparent'; }}
        />
        {detailBook && (
          <>
            {detailBook.queued && (
              <div style={{ ...cardBox, background: 'var(--ds-surface)' }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  ⏳ 排队中：当前已有 2 本在同时拆书，有空闲槽位后自动开始
                </Text>
              </div>
            )}

            {(deconLogs[detailBook.id]?.length ?? 0) > 0 && (
              <div
                style={{
                  ...cardBox,
                  background: 'var(--ds-surface)',
                }}
              >
                <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 4 }}>
                  拆书过程{detailBook.running ? '（实时更新中）' : ''}
                </div>
                {(deconLogs[detailBook.id] || []).map((t, i) => (
                  <div key={i} style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: '19px' }}>
                    · {t}
                  </div>
                ))}
              </div>
            )}

            {detailBook.running && (
              <Text type="warning" style={{ fontSize: 12, display: 'block', margin: '4px 0 8px' }}>
                AI 正在拆书，过程记录每 2 秒刷新；拆完后下方会展示完整拆书记录。
              </Text>
            )}

            {buildDeconDetail(detailBook.id)?.content || (
              detailBook.running || detailBook.queued ? (
                /* 首次拆书进行中：小卡说明本次将产出什么，替代大片空白的空态 */
                <div style={{ ...cardBox, background: 'var(--ds-surface)' }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 4 }}>
                    本次拆书将产出
                  </div>
                  <div style={{ fontSize: 12, lineHeight: '20px', color: 'var(--ds-text-secondary)' }}>
                    <div>· <Text style={{ fontSize: 12 }}>逐段章纲</Text>：每章剧情 / 情绪点 / 章末钩子 / 爽点</div>
                    <div>· <Text style={{ fontSize: 12 }}>全书商业拆解报告</Text>：题材赛道 / 金手指逻辑 / 爽点公式 / 可复用手法</div>
                    <div>· <Text style={{ fontSize: 12 }}>开篇精拆</Text>：黄金前五章逐章技巧</div>
                    <div>· <Text style={{ fontSize: 12 }}>拆解资料</Text>：人物与设定清单 / 关系网 / 伏笔记录 / 角色出场轨迹</div>
                    <div>· <Text style={{ fontSize: 12 }}>覆盖报告</Text>：入库章数 / 正文拆至 / 缺章清单</div>
                  </div>
                  {(deconStatus[detailBook.id] || detailBook.queued) && (
                    <div style={{ marginTop: 6 }}>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {detailBook.queued ? '⏳ 排队等待中，前方拆完自动开始' : `当前：${deconStatus[detailBook.id]}`}
                      </Text>
                    </div>
                  )}
                </div>
              ) : (
                <Empty
                  description="暂无拆书记录，点「拆书」开始"
                  style={{ padding: '24px 0' }}
                />
              )
            )}
          </>
        )}
      </Modal>

      {/* 拆书详情导出弹窗：格式三选一 + 导出目录路径（后端写盘，返回完整文件路径） */}
      <Modal
        title={detailBook ? `导出《${detailBook.title}》拆书详情` : '导出拆书详情'}
        open={exportOpen}
        onCancel={() => setExportOpen(false)}
        footer={null}
        width={560}
        maskClosable={true}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14, paddingTop: 4 }}>
          <div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 6 }}>导出格式</div>
            <Radio.Group
              value={exportFmt}
              onChange={(e) => setExportFmt(e.target.value as DeconExportFormat)}
            >
              <Radio.Button value="md">Markdown（.md）</Radio.Button>
              <Radio.Button value="txt">纯文本（.txt）</Radio.Button>
              <Radio.Button value="html">网页（.html）</Radio.Button>
            </Radio.Group>
            <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', marginTop: 6 }}>
              内容与本抽屉展示的拆书记录一致：商业拆解 / 开篇精拆 / 逐段章纲 / 拆解资料
            </div>
          </div>

          <div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 6 }}>导出目录路径</div>
            <Input
              size="small"
              value={exportDir}
              onChange={(e) => setExportDir(e.target.value)}
              placeholder={'如 D:\\novel-exports\\拆书详情（留空则写入系统导出根目录）'}
              allowClear
            />
            <div
              style={{
                fontSize: 11.5,
                color: 'var(--ds-text-secondary)',
                marginTop: 6,
                wordBreak: 'break-all',
              }}
            >
              文件名：{exportDirPreview()}
            </div>
          </div>

          {(deconLogs[detailBookId || ''] || []).length > 0 && (
            <Checkbox
              checked={exportInclLogs}
              onChange={(e) => setExportInclLogs(e.target.checked)}
              style={{ fontSize: 12 }}
            >
              附带拆书过程日志（{(deconLogs[detailBookId || ''] || []).length} 条，作为附录）
            </Checkbox>
          )}

          {lastExportPath && (
            <div
              style={{
                fontSize: 12,
                padding: '8px 10px',
                borderRadius: 6,
                background: 'var(--ds-surface)',
                border: '1px solid var(--ds-border)',
                wordBreak: 'break-all',
              }}
            >
              已写入：{lastExportPath}
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            {lastExportPath && (
              <Button icon={<FolderOpenOutlined />} onClick={handleOpenExportDir}>
                打开目录
              </Button>
            )}
            <Button
              type="primary"
              icon={<ExportOutlined />}
              loading={exporting}
              disabled={!detailBookId || !buildDeconDetail(detailBookId)}
              onClick={handleExportDetail}
            >
              导出到目录
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};

export default RankingSourceLink;