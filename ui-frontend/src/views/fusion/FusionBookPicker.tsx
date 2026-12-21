import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { bookCoverSrc } from '@/utils/cover';
import { Alert, Button, Checkbox, Input, InputNumber, Modal, Select, Space, Spin, Tag, Tooltip, Typography, message } from 'antd';
import { ArrowLeftOutlined, BookOutlined, CheckCircleFilled, EyeOutlined, PlusOutlined, SearchOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { EmptyState } from '@/design-system/feedback';
import { getPlatforms, getRanking, type Book, type PlatformInfo } from '@/services/rankingApi';
import { RANKING_PLATFORMS, findRankingPlatform, defaultRankingTabKey, rankingTabCategories } from '@/constants/rankingBoards';
import { searchFanqieBooks } from '@/api/fanqieSiteSearch';
import {
  FUSION_SEARCH_NO_RESULT,
  FUSION_SEARCH_RETRY,
  FUSION_SEARCH_SCOPE_HINT,
  FUSION_SEARCH_UNAVAILABLE,
} from '@/design-system/copy/plainCopy';
import { useNovelStore } from '@/stores/useNovelStore';
import { useFusionStore } from '@/stores/useFusionStore';
import { skillApi, type BackendSkill } from '@/api/skill';
import { platformAuthApi, type PlatformIdentity } from '@/api/platformAuth';
import { openPlatformAuth } from '@/components/platform/PlatformAuthModal';
import { getChapterContent, getNovelChapters } from '@/api/downloader';
import { digestFusionSources, type FusionAssetPayload, type FusionSourceDigestItem } from '@/api/fusion';
import { splitBookText, type BookSegment } from './splitBookText';
import {
  dispatchFusionPreparing,
  FUSION_PREPARING_CANCEL_EVENT,
  FUSION_REOPEN_PICKER_EVENT,
} from './fusionLaunch';
import {
  FUSION_DEFAULT_CHAPTERS,
  FUSION_MAX_CHAPTERS,
  FUSION_TEXT_BUDGET,
  fusionNovelId,
  isFusionCreationSkill,
  normalizeChapterRange,
} from './fusionSourceScope';

const { Text, Title } = Typography;

type PickerBook = {
  id: string;
  title: string;
  author: string;
  category: string;
  description: string;
  cover?: string;
  /** 榜单内排名（搜索/本地/我的书籍没有，界面不编） */
  rank?: number;
  source: 'ranking' | 'mine' | 'local';
  /** 全站搜索结果才有：章节数（番茄没给就是 null，界面不编） */
  chapterCount?: number | null;
  /** 全站搜索结果才有：完本 / 连载中；未知就是空串 */
  statusText?: string;
  text?: string;
  segments?: BookSegment[];
  platform?: string;
  /** 榜单在读数（后端口径；对标卡片要用，不在界面当跨平台可比指标） */
  heat?: number;
  /** 榜单标签（对标时用来抽题材胶囊） */
  tags?: string[];
};

/** 对标模式回调出去的书：只要挑书要用的字段，不带章节正文与分段 */
export type PickedBenchmarkBook = {
  id: string;
  title: string;
  author: string;
  category: string;
  description: string;
  platform?: string;
  rank?: number;
  heat?: number;
  tags?: string[];
};

interface BookChapterScope {
  start: number;
  end: number;
  total?: number;
  loadingCatalog?: boolean;
  loadingText?: boolean;
  error?: string;
  loadedChars?: number;
  missing?: number[];
  truncated?: number[];
}

export interface FusionChapterAttachment {
  bookId: string;
  title: string;
  start: number;
  end: number;
  text: string;
  missing: number[];
  truncated: number[];
}

const FUSION_PICKER_STORAGE_KEY = 'libai_fusion_picker_draft_v1';

interface PickerPersistedDraft {
  selected: string[];
  data: Record<string, PickerBook>;
  chapterScopes: Record<string, { start: number; end: number; total?: number }>;
  introOnly: Record<string, boolean>;
  selectedSkillId?: string;
  customPrompt: string;
}

function loadPickerDraft(): PickerPersistedDraft {
  try {
    const raw = localStorage.getItem(FUSION_PICKER_STORAGE_KEY);
    if (!raw) {
      return { selected: [], data: {}, chapterScopes: {}, introOnly: {}, customPrompt: '' };
    }
    const parsed = JSON.parse(raw);
    return {
      selected: Array.isArray(parsed?.selected) ? parsed.selected.filter((x: unknown) => typeof x === 'string') : [],
      data: parsed?.data && typeof parsed.data === 'object' ? parsed.data : {},
      chapterScopes: parsed?.chapterScopes && typeof parsed.chapterScopes === 'object' ? parsed.chapterScopes : {},
      introOnly: parsed?.introOnly && typeof parsed.introOnly === 'object' ? parsed.introOnly : {},
      selectedSkillId: typeof parsed?.selectedSkillId === 'string' ? parsed.selectedSkillId : undefined,
      customPrompt: typeof parsed?.customPrompt === 'string' ? parsed.customPrompt : '',
    };
  } catch {
    return { selected: [], data: {}, chapterScopes: {}, introOnly: {}, customPrompt: '' };
  }
}

function savePickerDraft(draft: PickerPersistedDraft) {
  try {
    // 剔除超大本地整本正文，避免超出 localStorage 配额
    const compactData: Record<string, PickerBook> = {};
    for (const [k, v] of Object.entries(draft.data)) {
      if (!v) continue;
      compactData[k] = {
        ...v,
        text: v.text && v.text.length > 20000 ? v.text.slice(0, 20000) : v.text,
        segments: undefined,
      };
    }
    const compactScopes: Record<string, { start: number; end: number; total?: number }> = {};
    for (const [k, s] of Object.entries(draft.chapterScopes)) {
      if (!s) continue;
      compactScopes[k] = { start: s.start, end: s.end, ...(s.total ? { total: s.total } : {}) };
    }
    localStorage.setItem(
      FUSION_PICKER_STORAGE_KEY,
      JSON.stringify({
        selected: draft.selected,
        data: compactData,
        chapterScopes: compactScopes,
        introOnly: draft.introOnly,
        selectedSkillId: draft.selectedSkillId,
        customPrompt: draft.customPrompt,
      }),
    );
  } catch (err) {
    console.warn('[FusionBookPicker] 持久化选书草稿失败:', err);
  }
}

/**
 * 草稿已选书与新列表按 id 对账：后端修好书名错字（如「让我夫考试」→
 * 「让我去考试」）后，localStorage 草稿里固化的旧 title/author/description
 * 不能继续显示。新列表（榜单/全站搜索/我的书籍）里同 id（平台都已知时
 * 还须同平台，防跨平台 id 撞车）的书，用新元数据刷新已选书；本地导入的
 * text/segments 与 source 保留，空字段不覆盖已有值。无变化时返回原引用，
 * 避免 setState 循环。
 */
export function reconcilePickerSelectedData(
  selectedData: Record<string, PickerBook>,
  freshBooks: PickerBook[],
): Record<string, PickerBook> {
  if (!freshBooks.length || !Object.keys(selectedData).length) return selectedData;
  const freshByKey = new Map<string, PickerBook>();
  for (const book of freshBooks) {
    if (!book?.id) continue;
    const key = `${book.source || ''}:${book.id}`;
    if (!freshByKey.has(key)) freshByKey.set(key, book);
    if (!freshByKey.has(`:${book.id}`)) freshByKey.set(`:${book.id}`, book);
  }
  let changed = false;
  const next: Record<string, PickerBook> = {};
  for (const [id, old] of Object.entries(selectedData)) {
    const fresh = freshByKey.get(`${old.source || ''}:${id}`) ?? freshByKey.get(`:${id}`);
    if (
      !fresh
      || (old.source && fresh.source && old.source !== fresh.source)
      || (old.platform && fresh.platform && old.platform !== fresh.platform)
    ) {
      next[id] = old;
      continue;
    }
    const merged: PickerBook = { ...old };
    const refresh = <K extends keyof PickerBook>(key: K) => {
      const value = fresh[key];
      if (value === undefined || value === null || value === '') return;
      if (Array.isArray(value) && value.length === 0) return;
      if (JSON.stringify(merged[key]) !== JSON.stringify(value)) {
        merged[key] = value;
        changed = true;
      }
    };
    refresh('title');
    refresh('author');
    refresh('category');
    refresh('description');
    refresh('cover');
    refresh('rank');
    refresh('chapterCount');
    refresh('statusText');
    refresh('platform');
    refresh('heat');
    refresh('tags');
    next[id] = merged;
  }
  return changed ? next : selectedData;
}

// 跨孵化项目/刷新/重启持久化保留当前选书、章节范围、挂载技能与补充要求；只有用户点“清空已选”才重置。
let _pickerSelectionMemory: PickerPersistedDraft = loadPickerDraft();

const DEFAULT_PLATFORMS: PlatformInfo[] = [
  { id: 'fanqie', name: '番茄小说', rankTypes: ['阅读榜', '新书榜'] },
  { id: 'qidian', name: '起点中文网', rankTypes: ['畅销榜', '月票榜', '推荐榜'] },
  { id: 'jjwxc', name: '晋江文学城', rankTypes: ['总分榜', '季榜', '新晋作者榜'] },
  { id: 'qimao', name: '七猫中文网', rankTypes: ['大热榜', '新书榜', '完结榜'] },
  { id: 'faloo', name: '飞卢小说', rankTypes: ['鲜花榜', '月票榜', '新书榜'] },
];

/**
 * 榜单页签不再在熔炉里另写一套。
 *
 * 2026-12-11 用户要求「对齐成扫榜的完整页签」：七猫的女频五个榜、番茄的男频完本榜
 * 这些次级频道，扫榜一直有，熔炉以前只显示后端 rankTypes（各平台自己那一列），
 * 于是两边永远差几个榜。现在直接用 `@/constants/rankingBoards` 的同一张表：
 * 扫榜有什么，熔炉就有什么，请求参数（rank_type / gender）也逐字一致。
 *
 * 表外平台（后端以后新增、前端还没登记的）仍回落到 rankTypes，不会变成空白。
 */
/** 每页条数：与后端 le=600 的上限留余量，一屏 200 本足够，滚到底继续续页 */
const RANK_PAGE_SIZE = 200;

export interface FusionStartMeta {
  books: Array<{ id: string; title: string; author: string; category?: string }>;
  skillId?: string;
  skillTitle?: string;
  skillContent?: string;
  prompt: string;
  chapterAttachments?: FusionChapterAttachment[];
  /** 超长模式（>5万字）：原文已全量落库，采用方案 2 分批提炼 + 方案 4 按需翻书 */
  digestMode?: boolean;
  sourceDigests?: FusionSourceDigestItem[];
  totalSourceChars?: number;
}

export default function FusionBookPicker({
  open,
  defaultChannel,
  onClose,
  onCreated,
  mode = 'fusion',
  onPick,
}: {
  open: boolean;
  defaultChannel?: '' | 'male' | 'female';
  onClose: () => void;
  /** 内嵌在孵化项目时只打开当前会话，不跳独立 /fusion 路由。 */
  onCreated?: (sessionId: string, meta?: FusionStartMeta) => void;
  /**
   * benchmark：同一套榜单/搜索/选书面板，但只挑 1–5 本当「对标书」，
   * 不创建融合会话、不进章节范围与 Skill 那一步。
   */
  mode?: 'fusion' | 'benchmark';
  onPick?: (books: PickedBenchmarkBook[]) => void;
}) {
  const isBenchmark = mode === 'benchmark';
  const navigate = useNavigate();
  const createSession = useFusionStore((s) => s.createSession);
  const novels = useNovelStore((s) => s.novels);
  const loadNovels = useNovelStore((s) => s.loadNovels);
  const [step, setStep] = useState<0 | 1>(0);
  const [tab, setTab] = useState<'ranking' | 'mine'>('ranking');
  const [platforms, setPlatforms] = useState<PlatformInfo[]>(DEFAULT_PLATFORMS);
  const [platform, setPlatform] = useState<string>('fanqie');
  const [rankTab, setRankTab] = useState<string>(
    defaultRankingTabKey('fanqie', defaultChannel === 'female' ? 'female' : 'male') || 'male_reading'
  );
  const [otherRankType, setOtherRankType] = useState<string>('');
  const [category, setCategory] = useState('');
  const [query, setQuery] = useState('');
  const [books, setBooks] = useState<PickerBook[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  /** 榜单总条数（后端 total）；用来判断「还有没有下一页」，也用来对照 AI 扫榜的同一榜单 */
  const [boardTotal, setBoardTotal] = useState(0);
  const boardReqSeq = useRef(0);
  const gridRef = useRef<HTMLDivElement | null>(null);
  const [selected, setSelected] = useState<string[]>(_pickerSelectionMemory.selected);
  const [selectedData, setSelectedData] = useState<Record<string, PickerBook>>(_pickerSelectionMemory.data);
  const [creating, setCreating] = useState(false);
  const [creatingProgress, setCreatingProgress] = useState('');
  // 点「开始熔炼」立即收起弹窗、把进度交给 AI 面板；不用 onClose 收起，
  // 避免触发父级「无会话就关工作台」的副作用。失败后在面板点「重新选书」再展开。
  const [dismissed, setDismissed] = useState(false);
  // 已读完的书默认收起章节参数，只留一行摘要；点「改范围」才展开
  const [expandedScopes, setExpandedScopes] = useState<Record<string, boolean>>({});
  useEffect(() => {
    if (!open) setDismissed(false);
  }, [open]);
  useEffect(() => {
    const onReopen = () => setDismissed(false);
    window.addEventListener(FUSION_REOPEN_PICKER_EVENT, onReopen);
    return () => window.removeEventListener(FUSION_REOPEN_PICKER_EVENT, onReopen);
  }, []);
  /* 读取/提炼可取消 + 已耗时：单章最长 180s、提炼单请求最长 300s，
     没有取消与计时就等于假死（流程卡死排查）。 */
  const createAbortRef = useRef<AbortController | null>(null);
  const [creatingElapsed, setCreatingElapsed] = useState(0);
  useEffect(() => {
    if (!creating) { setCreatingElapsed(0); return; }
    const start = Date.now();
    const t = window.setInterval(() => setCreatingElapsed(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [creating]);
  const [error, setError] = useState('');
  const [localBooks, setLocalBooks] = useState<PickerBook[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  // ===== T-421 全站搜索状态：关键词一有内容就切到「番茄全站搜索」，清空则回榜单浏览 =====
  const [searchItems, setSearchItems] = useState<PickerBook[]>([]);
  const [searchHasMore, setSearchHasMore] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState('');
  const searchPageRef = useRef(0);
  const searchAbortRef = useRef<AbortController | null>(null);
  const searchKeywordRef = useRef('');

  /** 当前平台在扫榜页签表里的完整榜单；表外平台为 undefined（回落到后端 rankTypes） */
  const activePlatformTabs = useMemo(() => findRankingPlatform(platform)?.tabs, [platform]);
  const activeRank = useMemo(() => {
    if (!activePlatformTabs) return null;
    return activePlatformTabs[rankTab] ?? Object.values(activePlatformTabs)[0] ?? null;
  }, [activePlatformTabs, rankTab]);
  /** 当前看的是哪个频道：切平台时按它挑新平台同频道的榜（女频用户切到七猫仍是女频） */
  const activeChannel = activeRank?.gender === 'female' || activeRank?.gender === 'male' ? activeRank.gender : undefined;
  /** 平台按钮顺序与扫榜一致：表内平台按表序，表外平台（后端新加）排后面 */
  const orderedPlatforms = useMemo(() => {
    const order = new Map(RANKING_PLATFORMS.map((p, i) => [p.id, i]));
    return [...platforms].sort((a, b) => (order.get(a.id) ?? 999) - (order.get(b.id) ?? 999));
  }, [platforms]);
  const activePlatformInfo = useMemo(
    () => platforms.find((p) => p.id === platform) ?? platforms[0],
    [platforms, platform],
  );
  const activePlatformRankTypes = useMemo(
    () => (Array.isArray(activePlatformInfo?.rankTypes) && activePlatformInfo.rankTypes.length > 0 ? activePlatformInfo.rankTypes : ['热榜']),
    [activePlatformInfo],
  );
  const effectiveOtherRankType = activePlatformRankTypes.includes(otherRankType)
    ? otherRankType
    : activePlatformRankTypes[0];

  useEffect(() => {
    if (!open) return;
    let alive = true;
    void getPlatforms()
      .then((list) => {
        if (!alive || !Array.isArray(list) || list.length === 0) return;
        // 后端 PLATFORMS 含兼容别名（如 faloo/feilu、zhihu_yanyan/yanyue），按展示名去重避免重名按钮
        const seenNames = new Set<string>();
        const deduped = list.filter((p) => {
          const label = String(p?.name || p?.id || '').trim();
          if (!label || seenNames.has(label)) return false;
          seenNames.add(label);
          return true;
        });
        if (deduped.length > 0) setPlatforms(deduped);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [open]);

  /** 短故事没有「全部分类」频道：未选分类时与 AI 扫榜同口径落「婚姻家庭」；选了分类就按它取 */
  const isShortStoryBoard = platform === 'fanqie' && activeRank?.rankType === '短故事';
  const rankCategory = isShortStoryBoard ? (category || '婚姻家庭') : undefined;

  /**
   * 分页取榜单。此前固定只取 200 条、界面还只渲染前 80 条，
   * 而 AI 扫榜是「滚到底继续续页到 total」—— 同一张番茄男频阅读榜（total 570）
   * 就在这里被砍成 80 本，用户看到的两处数量自然对不上。
   */
  const fetchRanking = useCallback(async (offset: number, append: boolean) => {
    const seq = ++boardReqSeq.current;
    if (append) setLoadingMore(true);
    else setLoading(true);
    setError('');
    try {
      // 表内平台：rank_type / gender 与扫榜逐字一致；表外平台：回落到后端 rankTypes
      const res = activeRank
        ? await getRanking(platform, activeRank.rankType, rankCategory, activeRank.gender, undefined, RANK_PAGE_SIZE, offset)
        : await getRanking(platform, effectiveOtherRankType, undefined, undefined, undefined, RANK_PAGE_SIZE, offset);
      if (seq !== boardReqSeq.current) return; // 已切平台/切榜，旧页别再写入
      const list: PickerBook[] = (res?.books ?? []).map((b: Book) => ({
        id: b.bookId || b.id,
        title: b.name,
        author: b.author || '未知作者',
        category: b.category || '',
        description: b.description || '',
        cover: b.coverUrl,
        rank: Number(b.rank) || undefined,
        source: 'ranking',
        platform: b.platform || platform,
        heat: Number(b.heat) || undefined,
        tags: Array.isArray(b.tags) ? b.tags : [],
      }));
      setBooks((prev) => {
        if (!append) return list;
        const seen = new Set(prev.map((x) => x.id));
        return [...prev, ...list.filter((x) => !seen.has(x.id))];
      });
      const total = Number(res?.total);
      setBoardTotal(Number.isFinite(total) && total > 0 ? total : offset + list.length);
    } catch (e: any) {
      if (seq !== boardReqSeq.current) return;
      // 不把英文原始报错甩给用户；失败与「没有匹配」严格分开（见空态分支）
      setError('榜单加载失败，请检查网络后重试');
      if (!append) {
        setBooks([]);
        setBoardTotal(0);
      }
    } finally {
      if (seq === boardReqSeq.current) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [platform, activeRank, rankCategory, effectiveOtherRankType]);

  const loadRanking = useCallback(() => fetchRanking(0, false), [fetchRanking]);

  const loadMoreRanking = useCallback(() => {
    if (loading || loadingMore) return;
    if (books.length === 0 || books.length >= boardTotal) return;
    void fetchRanking(books.length, true);
  }, [fetchRanking, loading, loadingMore, books.length, boardTotal]);

  // 平台切换后不能沿用前一平台的 ID/能力；已选书按各自 platform 保留。

  /**
   * 从孵化项目进来时按项目频道校准一次页签（女频项目不该落在男频榜）。
   * 不依赖 platform：用户自己切过频道后再换平台，按「当前频道」走（见平台按钮）。
   */
  useEffect(() => {
    if (!open || !defaultChannel) return;
    setRankTab((cur) => {
      const tabs = findRankingPlatform(platform)?.tabs;
      if (tabs && tabs[cur]?.gender === defaultChannel) return cur;
      return defaultRankingTabKey(platform, defaultChannel) || cur;
    });
    setCategory('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, defaultChannel]);

  useEffect(() => {
    if (!open) return;
    if (tab === 'ranking') void loadRanking();
    else if (novels.length === 0) void loadNovels();
  }, [open, tab, loadRanking, loadNovels, novels.length]);

  // 换平台/换榜/换频道/切到搜索时列表回顶：否则会停在上一次的滚动位置，像是书「没了」
  useEffect(() => {
    if (gridRef.current) gridRef.current.scrollTop = 0;
  }, [platform, rankTab, effectiveOtherRankType, tab, category, query.trim().length > 0]);

  /** 关键词非空 = 全站搜索模式（榜单浏览只在关键词为空时出现） */
  const searching = tab === 'ranking' && query.trim().length > 0;

  const runSearch = useCallback(async (keyword: string, page: number, append: boolean) => {
    const kw = keyword.trim();
    if (!kw) return;
    searchAbortRef.current?.abort();
    const ac = new AbortController();
    searchAbortRef.current = ac;
    setSearchLoading(true);
    setSearchError('');
    try {
      const res = await searchFanqieBooks({ keyword: kw, page, signal: ac.signal });
      if (ac.signal.aborted) return;
      if (!res.ok) {
        // 抓不到 ≠ 没有这本书：按"搜索暂时不可用"上报，绝不写成"没有匹配"
        if (!append) setSearchItems([]);
        setSearchHasMore(false);
        setSearchError(FUSION_SEARCH_UNAVAILABLE);
        return;
      }
      const mapped: PickerBook[] = res.items.map((b) => ({
        id: b.bookId,
        title: b.title || '未命名书籍',
        author: b.author || '未知作者',
        category: b.category || '',
        description: b.description || '',
        cover: b.coverUrl,
        chapterCount: b.chapterCount,
        statusText: b.status,
        source: 'ranking' as const,
        platform: 'fanqie',
      }));
      setSearchItems((prev) => {
        if (!append) return mapped;
        const seen = new Set(prev.map((x) => x.id));
        return [...prev, ...mapped.filter((x) => !seen.has(x.id))];
      });
      searchPageRef.current = res.page;
      setSearchHasMore(res.hasMore);
    } catch (e: any) {
      if (ac.signal.aborted || e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError') return;
      if (!append) setSearchItems([]);
      setSearchHasMore(false);
      setSearchError(FUSION_SEARCH_UNAVAILABLE);
    } finally {
      if (!ac.signal.aborted) setSearchLoading(false);
    }
  }, []);

  const loadMoreResults = useCallback(() => {
    if (searchLoading || !searchHasMore) return;
    const kw = searchKeywordRef.current;
    if (!kw) return;
    void runSearch(kw, searchPageRef.current + 1, true);
  }, [runSearch, searchHasMore, searchLoading]);

  const retrySearch = useCallback(() => {
    const kw = searchKeywordRef.current;
    if (!kw) return;
    void runSearch(kw, 0, false);
  }, [runSearch]);

  // 关键词变化 → 防抖后搜第一页；清空 → 回到榜单浏览（清掉搜索态）
  useEffect(() => {
    if (!open || tab !== 'ranking') return;
    const kw = query.trim();
    searchKeywordRef.current = kw;
    if (!kw) {
      searchAbortRef.current?.abort();
      searchPageRef.current = 0;
      setSearchItems([]);
      setSearchHasMore(false);
      setSearchError('');
      setSearchLoading(false);
      return;
    }
    const timer = setTimeout(() => {
      void runSearch(kw, 0, false);
    }, 350);
    return () => clearTimeout(timer);
  }, [open, tab, query, runSearch]);

  const mineBooks = useMemo<PickerBook[]>(() => [...localBooks, ...novels.map((n: any) => ({
    id: String(n.id),
    title: n.title || '未命名作品',
    author: n.author || '我的作品',
    category: n.genre || n.category || '',
    description: n.description || n.summary || '',
    cover: n.coverUrl || n.cover_url || '',
    source: 'mine' as const,
  }))], [localBooks, novels]);

  const sourceBooks = tab === 'ranking' ? books : mineBooks;

  // 草稿对账：任一新列表（榜单/全站搜索/我的书籍）到达后，按 id 刷新
  // 已选书元数据，后端修好的书名不再被 localStorage 旧草稿盖住；
  // 对账结果经下方持久化 effect 写回草稿，旧错字就此消失。
  useEffect(() => {
    const fresh = [...books, ...searchItems, ...mineBooks];
    if (!fresh.length) return;
    setSelectedData((prev) => reconcilePickerSelectedData(prev, fresh));
  }, [books, searchItems, mineBooks]);
  const bookCategories = useMemo(() => {
    const set = new Set<string>();
    sourceBooks.forEach((b) => b.category && set.add(b.category));
    // 不再截断到 14 个：之前多出来的分类点不到，那些分类里的书就等于「消失」了
    return Array.from(set);
  }, [sourceBooks]);
  /**
   * 分类与 AI 扫榜同源：直接读扫榜频道表，而不是「从这一页已经取到的书里反推」。
   * 反推会自锁：短故事默认只取「婚姻家庭」的书 → 只剩婚姻家庭一个分类 → 永远点不到别的。
   * 表外平台（后端新接入、前端没登记频道）仍回落到书里反推的分类，不会变空白。
   */
  const canonicalCategories = useMemo(
    () => (activePlatformTabs ? rankingTabCategories(platform, rankTab) : []),
    [activePlatformTabs, platform, rankTab],
  );
  const categories = tab === 'ranking' && canonicalCategories.length > 0 ? canonicalCategories : bookCategories;
  // 搜索模式直接用全站搜索的结果（番茄已经匹配过，别再拿本地榜单过滤一遍）
  const visible = useMemo(() => {
    if (searching) return searchItems;
    // 短故事选了分类后由后端按分类取数，别再拿书上的分类二次过滤（后端回声可能不带该字段）
    const clientCategory = isShortStoryBoard ? '' : category;
    return sourceBooks.filter((b) => {
      if (clientCategory && b.category !== clientCategory) return false;
      const q = query.trim().toLowerCase();
      return !q || [b.title, b.author, b.category, b.description].some((x) => String(x).toLowerCase().includes(q));
    });
  }, [searching, searchItems, sourceBooks, category, query, isShortStoryBoard]);

  const importLocalTxt = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setError('');
    const added: PickerBook[] = [];
    for (const file of Array.from(files).slice(0, 8)) {
      if (!/\.txt$/i.test(file.name)) continue;
      try {
        const raw = await file.text();
        const text = raw.replace(/^\uFEFF/, '');
        if (!text.trim()) continue;
        const segments = splitBookText(text);
        const title = file.name.replace(/\.txt$/i, '').trim() || '本地书籍';
        added.push({
          id: `local:${title}:${file.size}`,
          title,
          author: '本地导入',
          category: '本地书籍',
          description: text.replace(/\s+/g, ' ').slice(0, 220),
          source: 'local',
          text,
          segments,
        });
      } catch (e: any) {
        setError(`读取 ${file.name} 失败：${e?.message || '未知错误'}`);
      }
    }
    if (added.length) {
      setLocalBooks((prev) => {
        const seen = new Set(prev.map((x) => x.id));
        return [...added.filter((x) => !seen.has(x.id)), ...prev];
      });
      setTab('mine');
      message.success(`已导入 ${added.length} 本本地书籍（已按章节分段）`);
    }
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const toggle = (book: PickerBook) => {
    if (selected.includes(book.id)) {
      setSelected((prev) => prev.filter((x) => x !== book.id));
      setSelectedData((prev) => {
        const next = { ...prev };
        delete next[book.id];
        return next;
      });
      return;
    }
    if (selected.length >= 5) return;
    setSelected((prev) => [...prev, book.id]);
    setSelectedData((prev) => ({ ...prev, [book.id]: book }));
  };

  // 保存书籍对象，而不是只保存 id：切榜单后原列表不在了，已选书也不能丢。
  const selectedBooks = useMemo(
    () => selected.map((id) => selectedData[id]).filter(Boolean),
    [selected, selectedData]
  );

  const [skills, setSkills] = useState<BackendSkill[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [selectedSkillId, setSelectedSkillId] = useState<string | undefined>(_pickerSelectionMemory.selectedSkillId);
  const [skillDetailOpen, setSkillDetailOpen] = useState(false);
  const [skillDetailLoading, setSkillDetailLoading] = useState(false);
  const [skillDetailContent, setSkillDetailContent] = useState('');
  const [customPrompt, setCustomPrompt] = useState(_pickerSelectionMemory.customPrompt);
  const [chapterScopes, setChapterScopes] = useState<Record<string, BookChapterScope>>(_pickerSelectionMemory.chapterScopes);
  const [introOnly, setIntroOnly] = useState<Record<string, boolean>>(_pickerSelectionMemory.introOnly);
  const [platformIdentities, setPlatformIdentities] = useState<Record<string, PlatformIdentity | null>>({});
  const catalogRequestedRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    _pickerSelectionMemory = {
      selected,
      data: selectedData,
      chapterScopes,
      introOnly,
      selectedSkillId,
      customPrompt,
    };
    savePickerDraft(_pickerSelectionMemory);
  }, [selected, selectedData, chapterScopes, introOnly, selectedSkillId, customPrompt]);

  useEffect(() => {
    if (!open || step !== 1 || skills.length > 0) return;
    let cancelled = false;
    setSkillsLoading(true);
    void skillApi
      .list()
      .then((res) => {
        if (cancelled) return;
        const list = (Array.isArray(res?.data?.skills) ? res.data.skills : []).filter(isFusionCreationSkill);
        setSkills(list);
        const preferred = list.find((s) => /fusion|熔|构思|孵化|大纲|拆书/i.test(`${s.id} ${s.name} ${s.display_name || ''} ${s.description || ''}`));
        if (preferred) setSelectedSkillId((cur) => cur ?? preferred.id);
      })
      .catch((err) => {
        console.warn('[FusionBookPicker] load skills failed:', err);
      })
      .finally(() => {
        if (!cancelled) setSkillsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, step, skills.length]);

  const openSkillDetail = useCallback(async () => {
    if (!selectedSkillId) return;
    setSkillDetailOpen(true);
    setSkillDetailLoading(true);
    setSkillDetailContent('');
    try {
      const res = await skillApi.builtinDetail(selectedSkillId);
      setSkillDetailContent(String(res?.data?.content || '（该技能没有可展示的正文）'));
    } catch (err: any) {
      setSkillDetailContent(`技能全文读取失败：${err?.message || '请稍后重试'}`);
    } finally {
      setSkillDetailLoading(false);
    }
  }, [selectedSkillId]);

  const novelIdForBook = useCallback((b: PickerBook) => fusionNovelId(b.id, b.platform), []);

  /** 已选书涉及的需要登录/会员的平台（去重）；熔炼前先让用户看到身份事实。 */
  const authPlatforms = useMemo(() => {
    const set = new Set<string>();
    for (const b of selectedBooks) {
      const p = String(b.platform || '').toLowerCase();
      if (p === 'zhihu_yanyan' || /^yanyan_|^zhihu_yanyan_/i.test(b.id)) set.add('zhihu_yanyan');
      else if (p === 'jjwxc' || /^jjwxc_/i.test(b.id)) set.add('jjwxc');
      else if (p === 'qidian' || /^qidian_/i.test(b.id)) set.add('qidian');
      else if (p === 'qimao' || /^qimao_/i.test(b.id)) set.add('qimao');
      else if (p === 'faloo' || /^faloo_/i.test(b.id)) set.add('faloo');
    }
    return Array.from(set);
  }, [selectedBooks]);

  useEffect(() => {
    if (!open || step !== 1 || authPlatforms.length === 0) return;
    let alive = true;
    void Promise.all(
      authPlatforms.map((p) =>
        platformAuthApi
          .status(p, true)
          .then((res) => [p, res?.identity ?? null] as const)
          .catch(() => [p, null] as const),
      ),
    ).then((pairs) => {
      if (!alive) return;
      setPlatformIdentities((prev) => ({ ...prev, ...Object.fromEntries(pairs) }));
    });
    return () => { alive = false; };
  }, [open, step, authPlatforms]);

  // 进入确认页后逐本读取官方目录；失败不阻塞“仅用简介”，但必须明确显示原因。
  useEffect(() => {
    if (!open || step !== 1) return;
    for (const b of selectedBooks) {
      if (b.source === 'local' || b.text || catalogRequestedRef.current.has(b.id)) continue;
      catalogRequestedRef.current.add(b.id);
      const novelId = novelIdForBook(b);
      setChapterScopes((prev) => {
        const existing = prev[b.id];
        return {
          ...prev,
          [b.id]: {
            start: existing?.start ?? 1,
            end: existing?.end ?? FUSION_DEFAULT_CHAPTERS,
            total: existing?.total,
            loadingCatalog: true,
          },
        };
      });
      void getNovelChapters(novelId, 1, 2000)
        .then((res: any) => {
          const data = res?.data ?? res;
          const chapters = Array.isArray(data?.chapters) ? data.chapters : [];
          const total = Number(data?.total || chapters.length || 0) || undefined;
          setChapterScopes((prev) => {
            const cur = prev[b.id] || { start: 1, end: FUSION_DEFAULT_CHAPTERS };
            const end = Math.max(cur.start, Math.min(cur.end, total || cur.end));
            return { ...prev, [b.id]: { ...cur, end, total, loadingCatalog: false } };
          });
        })
        .catch((err: any) => {
          setChapterScopes((prev) => ({
            ...prev,
            [b.id]: {
              ...(prev[b.id] || { start: 1, end: FUSION_DEFAULT_CHAPTERS }),
              loadingCatalog: false,
              error: err?.response?.data?.detail || '目录暂不可用，可直接输入章节号重试读取',
            },
          }));
        });
    }
  }, [open, step, selectedBooks, novelIdForBook]);

  const updateScope = (bookId: string, patch: Partial<BookChapterScope>) => {
    setChapterScopes((prev) => {
      const cur = prev[bookId] || { start: 1, end: FUSION_DEFAULT_CHAPTERS };
      return { ...prev, [bookId]: { ...cur, ...patch, error: undefined } };
    });
  };

  const loadChapterRange = useCallback(async (
    b: PickerBook,
    onChapterDone?: (done: number, total: number) => void,
    signal?: AbortSignal,
  ): Promise<FusionChapterAttachment | null> => {
    const cur = chapterScopes[b.id] || { start: 1, end: FUSION_DEFAULT_CHAPTERS };
    const range = normalizeChapterRange(cur.start, cur.end, cur.total);
    if (range.invalid) {
      updateScope(b.id, { error: `每本最多选择 ${FUSION_MAX_CHAPTERS} 章，请缩小范围` });
      return null;
    }
    const novelId = novelIdForBook(b);
    updateScope(b.id, { loadingText: true, error: undefined });
    try {
      const chNums: number[] = [];
      for (let n = range.start; n <= range.end; n += 1) chNums.push(n);
      const totalCh = chNums.length;
      const results: Array<{ n: number; para?: string; missing?: boolean; truncated?: boolean }> = [];
      let doneCh = 0;
      const CONCURRENCY = 4;
      for (let i = 0; i < chNums.length; i += CONCURRENCY) {
        const batch = chNums.slice(i, i + CONCURRENCY);
        const batchRes = await Promise.all(
          batch.map(async (n) => {
            try {
              const res: any = await getChapterContent(novelId, n, { silent: true, signal });
              const data = res?.data ?? res;
              const items = Array.isArray(data?.paragraphs) ? data.paragraphs : [];
              const text = items.length > 0
                ? items.map((p: any) => String(p?.text || '')).filter(Boolean).join('\n\n')
                : String(data?.content || '').trim();
              if (!text) return { n, missing: true };
              const para = `第 ${n} 章 ${String(data?.title || '').replace(/^第\s*\d+\s*章\s*/, '')}\n\n${text}`;
              const isTrunc = data?.is_truncated === true || data?.source === 'yanyan_protected';
              return { n, para, truncated: isTrunc };
            } catch {
              return { n, missing: true };
            } finally {
              doneCh += 1;
              onChapterDone?.(doneCh, totalCh);
            }
          }),
        );
        results.push(...batchRes);
        if (signal?.aborted) throw new Error('已取消读取');
      }
      results.sort((a, bItem) => a.n - bItem.n);
      const paragraphs: string[] = [];
      const missing: number[] = [];
      const truncated: number[] = [];
      for (const r of results) {
        if (r.missing || !r.para) {
          missing.push(r.n);
        } else {
          paragraphs.push(r.para);
          if (r.truncated) truncated.push(r.n);
        }
      }
      if (paragraphs.length === 0) throw new Error('所选章节没有获取到正文，可能需要登录、购买或尚未下载');
      const attachment: FusionChapterAttachment = {
        bookId: b.id,
        title: b.title,
        start: range.start,
        end: range.end,
        text: paragraphs.join('\n\n'),
        missing,
        truncated,
      };
      updateScope(b.id, { loadingText: false, loadedChars: attachment.text.length, missing, truncated });
      return attachment;
    } catch (err: any) {
      updateScope(b.id, { loadingText: false, error: signal?.aborted ? '已取消读取，可重新开始' : (err?.response?.data?.detail || err?.message || '正文读取失败') });
      return null;
    }
  }, [chapterScopes, novelIdForBook]);

  const create = async () => {
    if (selectedBooks.length < 2 || creating) return;
    const abort = new AbortController();
    createAbortRef.current = abort;
    setCreating(true);
    setError('');
    const bookTitles = selectedBooks.map((b) => b.title);
    // 进度双写：弹窗内（重开时可见）+ AI 面板（点击后立即打开显示）
    const report = (text: string, percent?: number) => {
      setCreatingProgress(text);
      dispatchFusionPreparing({ phase: 'preparing', text, percent, books: bookTitles });
    };
    const fail = (msg: string) => {
      setError(msg);
      dispatchFusionPreparing({ phase: 'failed', text: `${msg}熔炼未开始。`, books: bookTitles });
    };
    const onPanelCancel = () => abort.abort();
    window.addEventListener(FUSION_PREPARING_CANCEL_EVENT, onPanelCancel);
    // 点击瞬间：收起弹窗、打开 AI 面板显示进度；读章节/落库/提炼在后台继续
    setDismissed(true);
    report('准备读取源作品章节…', 0);
    try {
      // 先取用户确认的章节范围；任何一本失败都停止创建，避免又退化成“只看书名”。
      const needBooks = selectedBooks.filter((b) => !(b.source === 'local' || b.text || introOnly[b.id]));
      const totalChapters = needBooks.reduce((sum, b) => {
        const scope = chapterScopes[b.id] || { start: 1, end: FUSION_DEFAULT_CHAPTERS };
        return sum + Math.max(0, scope.end - scope.start + 1);
      }, 0);
      let doneChapters = 0;
      const chapterAttachments: FusionChapterAttachment[] = [];
      for (let bi = 0; bi < needBooks.length; bi += 1) {
        const b = needBooks[bi];
        report(
          `正在读取《${b.title}》（第 ${bi + 1}/${needBooks.length} 本）…`,
          totalChapters > 0 ? (doneChapters / totalChapters) * 80 : undefined,
        );
        const loaded = await loadChapterRange(b, (done, total) => {
          report(
            `正在读取《${b.title}》第 ${done}/${total} 章（第 ${bi + 1}/${needBooks.length} 本）`,
            totalChapters > 0 ? ((doneChapters + done) / totalChapters) * 80 : undefined,
          );
        }, abort.signal);
        if (!loaded) {
          if (abort.signal.aborted) {
            dispatchFusionPreparing({ phase: 'cancelled', text: '已取消读取，未开始熔炼。可重新选书调整后重试。', books: bookTitles });
            return;
          }
          const msg = `《${b.title}》的选定章节未就绪。请缩小/调整范围，或勾选“仅简介/已有样本”。`;
          fail(msg);
          message.warning(msg);
          return;
        }
        doneChapters += loaded.end - loaded.start + 1;
        chapterAttachments.push(loaded);
      }
      const missingItems = chapterAttachments
        .filter((item) => item.missing.length > 0)
        .map((item) => `《${item.title}》缺第 ${item.missing.join('、')} 章`);
      if (missingItems.length > 0) {
        const msg = `存在未获取到正文的章节（${missingItems.join('；')}），请调整章节范围或勾选「仅简介/已有样本」。`;
        fail(msg);
        message.warning(msg);
        return;
      }
      const totalChars = chapterAttachments.reduce((s, item) => s + item.text.length, 0);
      const useDigestMode = totalChars > FUSION_TEXT_BUDGET;
      report(
        useDigestMode
          ? `共约 ${(totalChars / 10000).toFixed(1)} 万字，正在写入会话库并准备分批提炼…`
          : '正在加载挂载技能并创建融合会话…',
        85,
      );
      const pickedSkill = skills.find((s) => s.id === selectedSkillId);
      const pickedSkillTitle = pickedSkill ? (pickedSkill.display_name || pickedSkill.name) : undefined;
      let skillContent = '';
      if (selectedSkillId) {
        try {
          const detailRes = await skillApi.builtinDetail(selectedSkillId);
          skillContent = String(detailRes?.data?.content || '');
        } catch (err) {
          console.warn('[FusionBookPicker] load skill detail failed:', err);
          fail('所选 Skill 全文读取失败，请重试或取消挂载后再开始。');
          return;
        }
        if (!skillContent.trim()) {
          const msg = '所选 Skill 正文为空，无法挂载；请换一个 Skill 或取消挂载后再开始。';
          fail(msg);
          message.warning(msg);
          return;
        }
      }
      const assets: FusionAssetPayload[] = selectedBooks.flatMap((b) => {
        const chapter = chapterAttachments.find((item) => item.bookId === b.id);
        if (chapter) {
          return [{
            source_type: 'book' as const,
            source_work_id: b.id,
            source_work_title: b.title,
            asset_type: 'overall_work' as const,
            title: `《${b.title}》第 ${chapter.start}-${chapter.end} 章`,
            content: chapter.text,
            source_excerpt: chapter.text.slice(0, 200),
            source_ref: `chapters:${chapter.start}-${chapter.end}`,
            selected: true,
          }];
        }
        if (b.segments?.length) {
          return b.segments.map((seg, idx) => ({
            source_type: 'book' as const,
            source_work_id: b.id,
            source_work_title: b.title,
            asset_type: 'overall_work' as const,
            title: `《${b.title}》· ${seg.title || `第 ${idx + 1} 段`}`,
            content: seg.text,
            source_excerpt: seg.text.slice(0, 120),
            selected: true,
          }));
        }
        return [{
          source_type: b.source === 'ranking' ? 'ranking' as const : 'book' as const,
          source_work_id: b.id,
          source_work_title: b.title,
          asset_type: 'overall_work' as const,
          title: `《${b.title}》整本样本`,
          content: b.text || [b.description, b.category ? `分类：${b.category}` : '', `作者：${b.author}`].filter(Boolean).join('\n\n'),
          source_excerpt: b.description.slice(0, 200),
          selected: true,
        }];
      });
      const session = await createSession(
        `百书熔炉 · ${selectedBooks.slice(0, 2).map((b) => b.title).join(' + ')}`,
        assets,
        selectedSkillId ? { skill_id: selectedSkillId, skill_title: pickedSkillTitle || selectedSkillId } : undefined,
      );
      if (!session) throw new Error('开始熔炼失败');
      let sourceDigests: FusionSourceDigestItem[] | undefined;
      if (useDigestMode) {
        report(`已将 ${(totalChars / 10000).toFixed(1)} 万字原文落库，正在分批提炼全书结构骨架（单次请求最长约 5 分钟，可取消）…`, 90);
        const digestRes = await digestFusionSources(session.id, 32000, { signal: abort.signal });
        sourceDigests = digestRes.digests;
      }
      const meta: FusionStartMeta = {
        books: selectedBooks.map((b) => ({
          id: b.id,
          title: b.title,
          author: b.author,
          category: b.category,
        })),
        skillId: selectedSkillId || undefined,
        skillTitle: pickedSkillTitle,
        skillContent,
        prompt: customPrompt.trim(),
        chapterAttachments: useDigestMode ? undefined : chapterAttachments,
        digestMode: useDigestMode,
        sourceDigests,
        totalSourceChars: totalChars,
      };
      onClose();
      if (onCreated) {
        onCreated(session.id, meta);
      } else {
        navigate(`/fusion/${session.id}`);
        window.dispatchEvent(
          new CustomEvent('global-ai:start-fusion-smelt', {
            detail: {
              sessionId: session.id,
              mode: 'smelt',
              books: meta.books,
              skillId: meta.skillId,
              skillTitle: meta.skillTitle,
              skillContent: meta.skillContent,
              chapterAttachments: meta.chapterAttachments,
              digestMode: meta.digestMode,
              sourceDigests: meta.sourceDigests,
              totalSourceChars: meta.totalSourceChars,
              prompt: meta.prompt,
            },
          }),
        );
      }
    } catch (e: any) {
      if (abort.signal.aborted) {
        setError('已取消：读取/提炼已停止，未开始熔炼，可调整后重新开始。');
        dispatchFusionPreparing({ phase: 'cancelled', text: '已取消：读取/提炼已停止，未开始熔炼。可重新选书调整后重试。', books: bookTitles });
      } else {
        const msg = e?.message || '开始熔炼失败';
        fail(msg);
        message.error(msg);
      }
    } finally {
      window.removeEventListener(FUSION_PREPARING_CANCEL_EVENT, onPanelCancel);
      createAbortRef.current = null;
      setCreating(false);
      setCreatingProgress('');
    }
  };

  return (
    <>
    <Modal
      open={open && !dismissed}
      onCancel={onClose}
      footer={null}
      centered
      width="min(980px, 92vw)"
      destroyOnClose
      style={{ maxWidth: '94vw', paddingBottom: 0 }}
      styles={{
        body: {
          padding: 0,
          maxHeight: 'calc(100vh - 150px)',
          overflow: 'hidden',
          display: 'flex',
          flexDirection: 'column',
        },
      }}
      title={null}
    >
      <div style={{ padding: '16px 20px 12px', borderBottom: '1px solid var(--ds-border)' }}>
        <Space align="center" style={{ width: '100%' }}>
          <Button type="text" icon={<ArrowLeftOutlined />} onClick={step === 1 ? () => setStep(0) : onClose} />
          <Title level={4} style={{ margin: 0 }}>{isBenchmark ? '选择对标作品' : '选择融合源作品'}</Title>
          {searching && (
            <Text type="secondary" style={{ fontSize: 12 }}>{FUSION_SEARCH_SCOPE_HINT}</Text>
          )}
          <div style={{ flex: 1 }} />
          <Text type="secondary" style={{ fontSize: 12 }}>{isBenchmark ? '选 1–5 本' : `第 ${step + 1}/2 步`}</Text>
        </Space>
      </div>

      {/* 第 2 步底部已有状态 Alert，顶部不再重复同一条错误 */}
      {error && step === 0 && <Alert type="error" showIcon message={error} style={{ margin: '10px 20px 0' }} />}

      {step === 0 ? (
        <div style={{ display: 'flex', flex: 1, minHeight: 0, height: 'min(540px, calc(100vh - 300px))' }}>
          <div style={{ width: 170, flexShrink: 0, borderRight: '1px solid var(--ds-border)', padding: '12px 10px', overflowY: 'auto' }}>
            {[
              { key: 'ranking' as const, label: '榜单选书' },
              { key: 'mine' as const, label: `我的书籍 ${(novels.length + localBooks.length) || ''}` },
            ].map((x) => (
              <Button
                key={x.key}
                block
                type={tab === x.key ? 'primary' : 'text'}
                onClick={() => setTab(x.key)}
                style={{ justifyContent: 'flex-start', marginBottom: 6 }}
              >
                {x.label}
              </Button>
            ))}
            <Button type="dashed" block icon={<PlusOutlined />} style={{ marginTop: 14 }} onClick={() => fileInputRef.current?.click()}>
              导入本地书籍
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".txt,text/plain"
              multiple
              style={{ display: 'none' }}
              onChange={(e) => void importLocalTxt(e.target.files)}
            />
            <Text type="secondary" style={{ display: 'block', fontSize: 11, marginTop: 8 }}>
              支持 .txt，可多选；导入后归入「我的书籍」，参与融合。
            </Text>
          </div>

          <div style={{ flex: 1, minWidth: 0, padding: '10px 14px', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
            {/* 榜单/分类是"逛"用的控件，全站搜索时不适用（搜的是番茄全站，不按榜单分类收窄） */}
            {tab === 'ranking' && !searching && (
              <>
                <Space wrap style={{ marginBottom: 8 }}>
                  {orderedPlatforms.map((p) => (
                    <Button
                      key={p.id}
                      size="small"
                      type={platform === p.id ? 'primary' : 'default'}
                      onClick={() => {
                        setPlatform(p.id);
                        setCategory('');
                        // 新平台若有同频道（男频/女频）的榜，就跟过去；否则落到该平台第一个榜
                        const sameChannelKey = defaultRankingTabKey(p.id, activeChannel);
                        if (sameChannelKey) {
                          setRankTab(sameChannelKey);
                        } else if (Array.isArray(p.rankTypes) && p.rankTypes.length > 0) {
                          setOtherRankType(p.rankTypes[0]);
                        }
                      }}
                    >
                      {p.name}
                    </Button>
                  ))}
                </Space>
                <Space wrap style={{ marginBottom: 8 }}>
                  {activePlatformTabs
                    ? Object.entries(activePlatformTabs).map(([key, x]) => (
                        <Button
                          key={key}
                          size="small"
                          type={rankTab === key ? 'primary' : 'default'}
                          onClick={() => {
                            setRankTab(key);
                            setCategory('');
                          }}
                        >
                          {x.label}
                        </Button>
                      ))
                    : activePlatformRankTypes.map((rt) => (
                        <Button
                          key={rt}
                          size="small"
                          type={effectiveOtherRankType === rt ? 'primary' : 'default'}
                          onClick={() => {
                            setOtherRankType(rt);
                            setCategory('');
                          }}
                        >
                          {rt}
                        </Button>
                      ))}
                </Space>
                {/* 分类单行横滚，不再铺三行墙挤占书单 */}
                <div style={{ display: 'flex', gap: 8, overflowX: 'auto', paddingBottom: 4, marginBottom: 6 }}>
                  <Button size="small" style={{ flexShrink: 0 }} type={!category ? 'primary' : 'default'} onClick={() => setCategory('')}>全部分类</Button>
                  {categories.map((c) => (
                    <Button key={c} size="small" style={{ flexShrink: 0 }} type={category === c ? 'primary' : 'default'} onClick={() => setCategory(c)}>{c}</Button>
                  ))}
                </div>
                {/* 数量口径与 AI 扫榜对齐：说清「整张榜多少本 / 已经取到多少本」；未知时不摆噪音 */}
                {boardTotal > 0 && (
                  <div data-testid="fusion-board-count" style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 6 }}>
                    {`当前榜单共 ${boardTotal} 本${books.length < boardTotal ? `，已载入 ${books.length} 本（滚到底自动继续）` : '，已全部载入'}`}
                  </div>
                )}
              </>
            )}
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder={tab === 'ranking' ? '搜番茄全站：书名 / 作者' : '书名 / 作者 / 标签 / 简介'}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              style={{ marginBottom: 12 }}
            />

            {/* 详情页翻页失败时留下的提示：有结果就只提示，不清空已经搜到的东西 */}
            {searching && searchError && searchItems.length > 0 && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 10 }}
                message={searchError}
                action={<Button size="small" onClick={retrySearch}>{FUSION_SEARCH_RETRY}</Button>}
              />
            )}

            {loading || (searching && searchLoading && searchItems.length === 0) ? (
              <div style={{ padding: 60, textAlign: 'center' }}><Spin /></div>
            ) : searching && searchError && searchItems.length === 0 ? (
              // 搜索失败：中性提示 + 重试，绝不写"没有匹配"（那是把故障说成没结果）
              <EmptyState size="compact" icon="search" title={searchError} action={<Button size="small" onClick={retrySearch}>{FUSION_SEARCH_RETRY}</Button>} />
            ) : visible.length === 0 && !searching && tab === 'ranking' && error ? (
              // 榜单请求失败 ≠ 没有匹配的书：明示失败 + 重试
              <EmptyState size="compact" icon="book" title="榜单加载失败" action={<Button size="small" onClick={() => void loadRanking()}>重试</Button>} />
            ) : visible.length === 0 ? (
              <EmptyState
                size="compact"
                icon="book"
                title={
                  searching
                    ? FUSION_SEARCH_NO_RESULT
                    : tab === 'mine'
                      ? '还没有我的作品'
                      : '没有匹配的榜单书籍'
                }
              />
            ) : (
              <div
                ref={gridRef}
                data-testid="fusion-book-grid"
                onScroll={(e) => {
                  const el = e.currentTarget;
                  if (el.scrollTop + el.clientHeight < el.scrollHeight - 80) return;
                  // 滚到底部自动续下一页（搜索续搜索结果，榜单续榜单，不加新控件）
                  if (searching) loadMoreResults();
                  else loadMoreRanking();
                }}
                style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10, flex: 1, minHeight: 0, overflowY: 'auto', paddingRight: 4 }}
              >
                {visible.map((b) => {
                  const checked = selected.includes(b.id);
                  const num = selected.indexOf(b.id) + 1;
                  return (
                    <button
                      key={b.id}
                      type="button"
                      onClick={() => toggle(b)}
                      style={{
                        display: 'flex', gap: 10, textAlign: 'left', cursor: 'pointer',
                        padding: 10, borderRadius: 10, background: 'var(--ds-bg-container)', color: 'var(--ds-text-primary)',
                        border: checked ? '2px solid var(--ds-primary)' : '1px solid var(--ds-border)',
                        position: 'relative',
                      }}
                    >
                      <div style={{ width: 58, height: 78, borderRadius: 6, overflow: 'hidden', flexShrink: 0, background: 'var(--ds-bg-subtle)', position: 'relative' }}>
                        {b.cover ? (
                          <img
                            src={bookCoverSrc(b.cover)}
                            alt=""
                            referrerPolicy="no-referrer"
                            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                            onError={(e) => { e.currentTarget.style.display = 'none'; }}
                          />
                        ) : null}
                        {/* 榜单排名角标：搜索/本地/我的书籍没有名次，不编一个出来 */}
                        {b.source === 'ranking' && Number(b.rank) > 0 && (
                          <span
                            data-testid={`fusion-rank-${b.id}`}
                            title={`榜单第 ${b.rank} 名`}
                            style={{
                              position: 'absolute', top: 0, left: 0,
                              minWidth: 20, height: 15, padding: '0 4px',
                              borderBottomRightRadius: 6,
                              background: Number(b.rank) <= 3 ? 'var(--ds-primary)' : 'var(--ds-bg-scrim)',
                              color: 'var(--ds-text-on-brand)',
                              fontSize: 10, fontWeight: 700, lineHeight: '15px',
                              textAlign: 'center', letterSpacing: -0.2,
                            }}
                          >
                            #{b.rank}
                          </span>
                        )}
                      </div>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                          <Text strong ellipsis style={{ maxWidth: 210, color: 'var(--ds-text-primary)' }}>{b.title}</Text>
                          {checked && <CheckCircleFilled style={{ color: 'var(--ds-primary)' }} />}
                        </div>
                        <Text style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>
                          {b.author} · {b.category || '未分类'}
                          {b.chapterCount ? ` · ${b.chapterCount} 章` : ''}
                          {b.statusText ? ` · ${b.statusText}` : ''}
                          {b.source === 'local' ? ` · 本地${b.segments?.length ? ` · ${b.segments.length} 段` : ''}` : ''}
                        </Text>
                        <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', marginTop: 4, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                          {b.description || '暂无简介'}
                        </div>
                      </div>
                      {checked && <span style={{ position: 'absolute', right: 8, bottom: 8, width: 20, height: 20, borderRadius: 10, background: 'var(--ds-primary)', color: 'var(--ds-text-inverse)', fontSize: 11, display: 'grid', placeItems: 'center' }}>{num}</span>}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      ) : (
        <div style={{ padding: '16px 24px 8px', flex: 1, minHeight: 0, overflowY: 'auto' }}>
          <Text type="secondary">确认每本读哪几章，点「开始熔炼」后进 AI 对话拆书讨论。</Text>
          <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 8 }}>
            {selectedBooks.map((b, i) => {
              const scope = chapterScopes[b.id] || { start: 1, end: FUSION_DEFAULT_CHAPTERS };
              const localFullText = b.source === 'local' || Boolean(b.text);
              return (
                <div key={b.id} style={{ padding: '9px 12px', border: '1px solid var(--ds-border)', borderRadius: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <Tag color="blue" style={{ margin: 0 }}>{i + 1}</Tag>
                    <Text strong>{b.title}</Text>
                    <Text type="secondary" style={{ fontSize: 12 }}>{b.author} · {b.category || '未分类'}</Text>
                    <div style={{ flex: 1 }} />
                    <Button size="small" type="text" title={`移除《${b.title}》`} style={{ color: 'var(--ds-text-secondary)' }} onClick={() => { setSelected((prev) => prev.filter((x) => x !== b.id)); setSelectedData((prev) => { const next = { ...prev }; delete next[b.id]; return next; }); }}>× 移除</Button>
                  </div>
                  {localFullText ? (
                    <Text type="secondary" style={{ display: 'block', fontSize: 12, marginTop: 5 }}>
                      已导入全文，拆书时直接用这份文本。
                    </Text>
                  ) : scope.loadedChars && !expandedScopes[b.id] && !introOnly[b.id] ? (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 7 }}>
                      <Tag color="green" style={{ margin: 0 }}>已读第 {scope.start}–{scope.end} 章 · 约 {scope.loadedChars} 字</Tag>
                      {scope.missing?.length ? <Tag color="orange" style={{ margin: 0 }}>缺 {scope.missing.length} 章</Tag> : null}
                      <Button size="small" type="link" style={{ padding: 0, fontSize: 12 }} onClick={() => setExpandedScopes((prev) => ({ ...prev, [b.id]: true }))}>改范围</Button>
                    </div>
                  ) : (
                    <div data-testid={`fusion-scope-${b.id}`} style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 7 }}>
                      <Text type="secondary" style={{ fontSize: 12 }}>AI 读取章节</Text>
                      <InputNumber
                        size="small"
                        min={1}
                        max={scope.total || undefined}
                        precision={0}
                        value={scope.start}
                        disabled={introOnly[b.id] || scope.loadingText}
                        style={{ width: 68 }}
                        aria-label={`${b.title}起始章`}
                        onChange={(v) => updateScope(b.id, { start: Number(v) || 1 })}
                      />
                      <Text type="secondary" style={{ fontSize: 12 }}>至</Text>
                      <InputNumber
                        size="small"
                        min={scope.start}
                        max={scope.total || undefined}
                        precision={0}
                        value={scope.end}
                        disabled={introOnly[b.id] || scope.loadingText}
                        style={{ width: 68 }}
                        aria-label={`${b.title}结束章`}
                        onChange={(v) => updateScope(b.id, { end: Number(v) || scope.start + FUSION_DEFAULT_CHAPTERS - 1 })}
                      />
                      <Text type="secondary" style={{ fontSize: 11 }}>
                        章{scope.total ? ` · 共 ${scope.total} 章` : ''} · 每本最多 {FUSION_MAX_CHAPTERS} 章
                      </Text>
                      {scope.loadingCatalog && <Text type="secondary" style={{ fontSize: 11 }}><Spin size="small" /> 读目录中…</Text>}
                      {scope.loadedChars ? <Tag color="green" style={{ margin: 0 }}>已读约 {scope.loadedChars} 字</Tag> : null}
                      {scope.missing?.length ? <Tag color="orange" style={{ margin: 0 }}>缺 {scope.missing.length} 章</Tag> : null}
                      {scope.truncated?.length ? <Tag color="red" style={{ margin: 0 }}>残章/摘要 {scope.truncated.length}</Tag> : null}
                      <Checkbox
                        checked={Boolean(introOnly[b.id])}
                        onChange={(e) => setIntroOnly((prev) => ({ ...prev, [b.id]: e.target.checked }))}
                      >
                        <Text style={{ fontSize: 11 }}>仅简介/已有样本</Text>
                      </Checkbox>
                      {scope.error ? <Text type="danger" style={{ fontSize: 11, flexBasis: '100%' }}>{scope.error}</Text> : null}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
          {authPlatforms.length > 0 && (
            <div data-testid="fusion-auth-row" style={{ marginTop: 12 }}>
              <Text strong style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
                账号与会员身份
              </Text>
              <Space size={8} wrap>
                {authPlatforms.map((p) => {
                  const identity = platformIdentities[p];
                  const label = identity?.label
                    || ({ zhihu_yanyan: '知乎盐言故事', jjwxc: '晋江文学城', qidian: '起点中文网', qimao: '七猫中文网', faloo: '飞卢小说' } as Record<string, string>)[p]
                    || p;
                  return (
                    <Space key={p} size={4}>
                      <Text style={{ fontSize: 12 }}>{label}</Text>
                      {identity?.loggedIn
                        ? <Tag color="success" style={{ margin: 0 }}>{identity.nickname || '已登录'}</Tag>
                        : <Tag style={{ margin: 0 }}>未连接</Tag>}
                      <Button
                        size="small"
                        type="link"
                        style={{ padding: 0, fontSize: 12 }}
                        onClick={() =>
                          openPlatformAuth(
                            p,
                            '需要登录或会员的章节，只有在平台官方确认已购买后才可读取；本机只检测身份，不绕过购买校验。',
                          )
                        }
                      >
                        {identity?.loggedIn ? '重新登录' : '登录 / 检测'}
                      </Button>
                    </Space>
                  );
                })}
              </Space>
              <Text type="secondary" style={{ display: 'block', fontSize: 11, marginTop: 4 }}>
                会员/已购章节以平台为准。
              </Text>
            </div>
          )}
          <div style={{ marginTop: 14 }}>
            <Text strong style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
              挂载创作 Skill（可选）
            </Text>
            <Space.Compact style={{ width: '100%' }}>
              <Select
                allowClear
                showSearch
                loading={skillsLoading}
                value={selectedSkillId}
                onChange={(v) => setSelectedSkillId(v)}
                placeholder="不挂载也可以，AI 按默认熔炼流程走"
                filterOption={(input, option) => {
                  const q = input.trim().toLowerCase();
                  if (!q) return true;
                  const s = skills.find((it) => it.id === option?.value);
                  const hay = `${option?.label || ''} ${s?.description || ''} ${s?.category || ''} ${(s?.keywords || []).join(' ')}`.toLowerCase();
                  return hay.includes(q);
                }}
                style={{ flex: 1, minWidth: 0 }}
                options={skills.map((s) => ({
                  value: s.id,
                  label: `${s.display_name || s.name}${s.category ? ` · ${s.category}` : ''}`,
                }))}
              />
              {selectedSkillId && (
                <Tooltip title="查看完整 Skill 正文">
                  <Button icon={<EyeOutlined />} onClick={() => void openSkillDetail()}>
                    全文
                  </Button>
                </Tooltip>
              )}
            </Space.Compact>
          </div>
          <div style={{ marginTop: 12 }}>
            <Text strong style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>补充要求（可选）</Text>
            <Input.TextArea
              rows={2}
              value={customPrompt}
              onChange={(e) => setCustomPrompt(e.target.value)}
              placeholder="例如：主角冷静果断、开篇三章节奏更快、融合第一本的设定氛围与第二本的爽点推进..."
            />
          </div>
          <Alert
            style={{ marginTop: 12 }}
            type={error ? 'error' : 'info'}
            showIcon
            description={
              error
                ? error
                : creating && creatingProgress
                  ? `${creatingProgress}（已耗时 ${creatingElapsed} 秒）`
                  : '点「开始熔炼」后立即进 AI 对话，读取进度在对话里显示，可随时取消。'
            }
          />
        </div>
      )}

      <div style={{ borderTop: '1px solid var(--ds-border)', padding: '10px 20px', display: 'flex', alignItems: 'center', gap: 12, minHeight: 64 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {isBenchmark
              ? `点选 1–5 本作为对标（已选 ${selected.length} 本）`
              : step === 0 ? `点选 2–5 本作为融合源（已选 ${selected.length} 本）` : `已选 ${selectedBooks.length} 本`}
          </Text>
          {selected.length > 0 && (
            <Button
              type="link"
              size="small"
              style={{ padding: 0, fontSize: 12 }}
              onClick={() => {
                setSelected([]);
                setSelectedData({});
                setChapterScopes({});
                setIntroOnly({});
                setCustomPrompt('');
                const emptyDraft: PickerPersistedDraft = {
                  selected: [],
                  data: {},
                  chapterScopes: {},
                  introOnly: {},
                  selectedSkillId,
                  customPrompt: '',
                };
                _pickerSelectionMemory = emptyDraft;
                savePickerDraft(emptyDraft);
              }}
            >
              清空已选
            </Button>
          )}
        </div>

        {/* 已选书籍封面缩略图：第 2 步列表已逐本展示，不再重复摆一排 */}
        {selectedBooks.length > 0 && step === 0 && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, overflowX: 'auto', padding: '2px 4px' }}>
            {selectedBooks.map((b, idx) => (
              <Tooltip
                key={b.id}
                title={
                  <div>
                    <div style={{ fontWeight: 600 }}>{b.title}</div>
                    <div style={{ fontSize: 11, opacity: 0.85 }}>{b.author} · {b.category || '未分类'}</div>
                  </div>
                }
              >
                <div
                  style={{
                    position: 'relative',
                    width: 32,
                    height: 44,
                    borderRadius: 4,
                    overflow: 'hidden',
                    border: '1px solid var(--ds-border-default)',
                    boxShadow: 'var(--ds-shadow-sm)',
                    flexShrink: 0,
                    background: 'var(--ds-bg-canvas-secondary)',
                  }}
                >
                  <div
                    style={{
                      position: 'absolute',
                      inset: 0,
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      padding: 2,
                      color: 'var(--ds-text-secondary)',
                      fontSize: 10,
                      textAlign: 'center',
                      lineHeight: 1.1,
                      background: 'var(--ds-bg-canvas-secondary)',
                    }}
                  >
                    <BookOutlined style={{ fontSize: 13, marginBottom: 2 }} />
                    <span
                      style={{
                        transform: 'scale(0.8)',
                        transformOrigin: 'center',
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        maxWidth: '100%',
                        display: 'block',
                      }}
                    >
                      {b.title.slice(0, 3)}
                    </span>
                  </div>
                  {b.cover ? (
                    <img
                      src={bookCoverSrc(b.cover)}
                      alt={b.title}
                      referrerPolicy="no-referrer"
                      style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }}
                      onError={(e) => {
                        e.currentTarget.style.display = 'none';
                      }}
                    />
                  ) : null}

                  {/* 序号角标 (左上角) */}
                  <span
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: 14,
                      height: 14,
                      borderBottomRightRadius: 4,
                      background: 'var(--ds-interactive-bg)',
                      color: 'var(--ds-text-on-brand)',
                      fontSize: 10,
                      fontWeight: 600,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      lineHeight: 1,
                    }}
                  >
                    {idx + 1}
                  </span>
                </div>
              </Tooltip>
            ))}
          </div>
        )}
        <div style={{ flex: 1 }} />
        {isBenchmark ? (
          <Button
            type="primary"
            size="large"
            disabled={selected.length < 1 || selected.length > 5}
            onClick={() => {
              onPick?.(selectedBooks.map((b) => ({
                id: b.id, title: b.title, author: b.author, category: b.category,
                description: b.description, platform: b.platform, rank: b.rank,
                heat: b.heat, tags: b.tags,
              })));
              onClose();
            }}
          >
            用这 {selected.length} 本做对标
          </Button>
        ) : step === 0 ? (
          <Button type="primary" size="large" disabled={selected.length < 2 || selected.length > 5} onClick={() => { setError(''); setStep(1); }}>
            下一步：确认融合源
          </Button>
        ) : (
          <>
            {creating && (
              <Button size="large" danger onClick={() => createAbortRef.current?.abort()}>
                取消读取/提炼
              </Button>
            )}
            <Button type="primary" size="large" loading={creating} disabled={creating} onClick={() => void create()}>
              {creating ? `处理中… ${creatingElapsed} 秒` : '开始熔炼'}
            </Button>
          </>
        )}
      </div>
    </Modal>
      <Modal
        title="Skill 完整内容（只读）"
        open={skillDetailOpen}
        onCancel={() => setSkillDetailOpen(false)}
        footer={<Button onClick={() => setSkillDetailOpen(false)}>关闭</Button>}
        width={760}
        styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}
      >
        {skillDetailLoading ? (
          <div style={{ textAlign: 'center', padding: 36 }}><Spin /></div>
        ) : (
          <pre
            data-testid="fusion-skill-full-content"
            style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 12.5, lineHeight: 1.75, margin: 0, fontFamily: 'inherit' }}
          >
            {skillDetailContent}
          </pre>
        )}
      </Modal>
    </>
  );
}
