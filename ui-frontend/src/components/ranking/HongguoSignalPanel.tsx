/**
 * HongguoSignalPanel — 红果短剧信号源 + 灵感篮。
 *
 * 红果榜没有公开免登录数据：必须先连接短剧创作者账号，后端
 * /ranking/hongguo-signal/* 才有快照可读。未连接 / 无快照时这里只显示
 * 诚实空态，绝不拿示例数据冒充榜单。
 *
 * 对接契约（后端另一线在建，字段做 camel/snake + 中英文键名防御性兼容）：
 *   GET  /ranking/hongguo-signal/boards        -> { boards:[{key,name}], auth_required?, snapshot_date?, baseline? }
 *   GET  /ranking/hongguo-signal/{board_key}   -> { items:[...], snapshot_date, baseline, auth_required, message }
 *   POST /ranking/hongguo-signal/sync          -> { success, auth_required, message, boards:{key:count} }
 *   POST /ranking/hongguo-signal/basket        -> { card:{...}, differentiation:[...], similarity:{...warnings} }
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Spin, Tag } from 'antd';
import { FireOutlined, ReloadOutlined, ShoppingCartOutlined } from '@ant-design/icons';
import client from '../../api/client';
import { PlatformLogo } from './PlatformLogo';

type Raw = Record<string, unknown>;

export const BASKET_MIN = 2;
export const BASKET_MAX = 3;

export interface HongguoBoard {
  key: string;
  name: string;
}

/** boards 端点不可用时的兜底榜单（key 与 rankingChannels 既有红果频道对齐）。 */
export const FALLBACK_BOARDS: HongguoBoard[] = [
  { key: 'manju_hot', name: '漫剧热播' },
  { key: 'ai_hot', name: 'AI剧热播' },
  { key: 'real_hot', name: '真人热播' },
  { key: 'hg_all_hot', name: '红果全站热播' },
  { key: 'dy_hot', name: '抖音热播' },
];

export interface HongguoItem {
  id: string;
  title: string;
  rank: number | null;
  heat: number | null;
  isNew: boolean;
  heatDelta: number | null;
  heatGrowthPct: number | null;
  rankDelta: number | null;
  originalBook: string;
  tags: string[];
  category: string;
  genreLabel: string;
  episodes: number | null;
  releaseDate: string;
  gender: 'male' | 'female' | 'unknown';
  coverUrl: string;
  description: string;
  raw: Raw;
}

export type GenderFilter = 'all' | 'male' | 'female';
export type SortMode = 'heat' | 'growth' | 'rank';

function asRaw(v: unknown): Raw {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {};
}

function pick(obj: Raw, keys: string[]): unknown {
  for (const k of keys) {
    if (obj[k] !== undefined && obj[k] !== null && obj[k] !== '') return obj[k];
  }
  return undefined;
}

function toNum(v: unknown): number | null {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string') {
    const n = Number(v.replace(/[,%\s]/g, ''));
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

function toBool(v: unknown): boolean {
  return v === true || v === 1 || v === '1' || v === 'true';
}

function toStr(v: unknown): string {
  if (typeof v === 'string') return v.trim();
  if (typeof v === 'number') return String(v);
  return '';
}

function toTags(v: unknown): string[] {
  if (Array.isArray(v)) return v.map((t) => toStr(asRaw(t).name ?? t)).filter(Boolean);
  if (typeof v === 'string') return v.split(/[,，、/|]/).map((s) => s.trim()).filter(Boolean);
  return [];
}

function normalizeGender(v: unknown): HongguoItem['gender'] {
  const s = toStr(v).toLowerCase();
  if (['male', 'man', '男', '男频', '男生'].includes(s)) return 'male';
  if (['female', 'woman', '女', '女频', '女生'].includes(s)) return 'female';
  return 'unknown';
}

/** 把后端一条条目（camel/snake 混排都认）归一成前端形状；raw 原样保留给篮子回传。 */
export function normalizeHongguoItem(input: unknown, index = 0): HongguoItem {
  const r = asRaw(input);
  const original = pick(r, ['original_book_name', 'original_book', 'originalBook', 'originalBookName', 'source_book', 'sourceBook', '关联原著', '原著']);
  const originalBook =
    typeof original === 'object' && original !== null
      ? toStr(pick(asRaw(original), ['title', 'name', 'book_name', 'bookName']))
      : toStr(original);
  const title = toStr(pick(r, ['title', 'name', 'book_name', 'bookName', '剧名', '书名'])) || '未命名条目';
  return {
    id: toStr(pick(r, ['book_id', 'bookId', 'id', 'work_id', 'workId'])) || `${title}-${index}`,
    title,
    rank: toNum(pick(r, ['rank', 'ranking', '排名'])),
    heat: toNum(pick(r, ['heat', 'heat_value', 'heatValue', 'hot_value', 'hotValue', '热度'])),
    isNew: toBool(pick(r, ['is_new', 'isNew', 'new_today', 'newToday', '今日新上榜'])),
    heatDelta: toNum(pick(r, ['heat_delta', 'heatDelta', '热度变化'])),
    heatGrowthPct: toNum(pick(r, ['heat_growth_pct', 'heatGrowthPct', 'growth_pct', 'growthPct', '增速'])),
    rankDelta: toNum(pick(r, ['rank_delta', 'rankDelta', '排名变化'])),
    originalBook,
    tags: toTags(pick(r, ['tags', 'tag_list', 'tagList', '标签'])),
    category: toStr(pick(r, ['category', '分类'])),
    genreLabel: toStr(pick(r, ['genre_label', 'genreLabel', 'genre', '题材'])),
    episodes: toNum(pick(r, ['episodes', 'episode_count', 'episodeCount', '集数'])),
    releaseDate: toStr(pick(r, ['online_date', 'release_date', 'releaseDate', '上架日期', '上线日期'])),
    gender: normalizeGender(pick(r, ['audience_gender', 'audienceGender', 'gender', '受众', '频道'])),
    coverUrl: toStr(pick(r, ['cover_url', 'coverUrl', 'cover', '封面'])),
    description: toStr(pick(r, ['description', 'desc', 'summary', '简介'])),
    raw: r,
  };
}

export interface HongguoFilters {
  gender: GenderFilter;
  minHeat: number | null;
  query: string;
  tag: string;
  onlyNew: boolean;
  sort: SortMode;
}

/**
 * 前端再过滤一遍（与服务端筛选同口径、幂等）：后端还没接筛选参数时界面也
 * 不说谎。受众未知条目在男/女频筛选下直接排除——未知不猜。
 */
export function filterHongguoItems(items: HongguoItem[], f: HongguoFilters): HongguoItem[] {
  const q = f.query.trim().toLowerCase();
  const tag = f.tag.trim().toLowerCase();
  const out = items.filter((it) => {
    if (f.gender !== 'all' && it.gender !== f.gender) return false;
    if (f.minHeat != null && (it.heat == null || it.heat < f.minHeat)) return false;
    if (f.onlyNew && !it.isNew) return false;
    if (tag && !it.tags.some((t) => t.toLowerCase().includes(tag))) return false;
    if (q) {
      const hay = [it.title, it.originalBook, it.category, it.genreLabel, it.description, ...it.tags]
        .join(' ')
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  const byNum = (get: (it: HongguoItem) => number | null, dir: 1 | -1) =>
    [...out].sort((a, b) => {
      const av = get(a);
      const bv = get(b);
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      return (av - bv) * dir;
    });
  if (f.sort === 'growth') return byNum((it) => it.heatGrowthPct ?? it.heatDelta, -1);
  if (f.sort === 'rank') return byNum((it) => it.rank, 1);
  return byNum((it) => it.heat, -1);
}

function unwrap(resp: unknown): Raw {
  const data = asRaw((resp as Raw)?.data ?? resp);
  const inner = asRaw(data.data);
  const looksLikePayload = ['items', 'boards', 'card', 'auth_required', 'authRequired', 'success'].some(
    (k) => k in data,
  );
  return !looksLikePayload && Object.keys(inner).length > 0 ? inner : data;
}

function authRequiredOf(payload: Raw): boolean {
  if (toBool(pick(payload, ['auth_required', 'authRequired', 'need_auth', 'needAuth']))) return true;
  if (toStr(payload.status) === 'auth_required') return true;
  const auth = asRaw(payload.auth);
  if (auth.logged_in === false) return true;
  return false;
}

export function formatHeat(heat: number | null): string {
  if (heat == null || heat === 0) return '热度未提供';
  if (Math.abs(heat) >= 10000) return `${(heat / 10000).toFixed(1)}万`;
  return String(Math.round(heat));
}

/** 选题卡已知字段：中英文键名都认，按这个顺序展示；其余字段随后原样补上。 */
const CARD_FIELDS: Array<{ label: string; keys: string[] }> = [
  { label: '选题', keys: ['title', 'name', 'topic', '选题', '选题名', '书名方向'] },
  { label: '一句话卖点', keys: ['selling_point', 'sellingPoint', 'hook_line', '一句话卖点', '卖点'] },
  { label: '母题', keys: ['motif', 'core_motif', 'coreMotif', 'theme', '母题', '核心母题'] },
  { label: '爽点结构', keys: ['pleasure_structure', 'pleasureStructure', 'shuangdian', '爽点结构', '爽点'] },
  { label: '节奏', keys: ['rhythm', 'pacing', 'rhythm_structure', '节奏', '节奏结构'] },
  { label: '目标读者', keys: ['target_reader', 'targetReader', 'audience', '目标读者', '读者'] },
  { label: '篇幅', keys: ['length', 'word_count', 'wordCount', '篇幅', '建议篇幅'] },
  { label: '前三章钩子', keys: ['first_three_chapters_hook', 'first_three_hooks', 'firstThreeHooks', 'first_three_chapter_hooks', 'hooks', '前三章钩子', '开篇钩子'] },
];

function renderValue(v: unknown): React.ReactNode {
  if (Array.isArray(v)) {
    const parts = v.map((x) => (typeof x === 'object' && x !== null ? renderValue(x) : toStr(x))).filter(Boolean);
    if (parts.length === 0) return null;
    if (parts.length === 1) return parts[0];
    return (
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {parts.map((p, i) => (
          <li key={i}>{p}</li>
        ))}
      </ul>
    );
  }
  if (v && typeof v === 'object') {
    const entries = Object.entries(v as Raw).filter(([, val]) => val !== null && val !== undefined && val !== '');
    if (entries.length === 0) return null;
    return entries.map(([k, val], i) => (
      <div key={k}>
        <span style={{ color: 'var(--ds-text-secondary)' }}>{k}：</span>
        {renderValue(val)}
        {i < entries.length - 1 ? null : null}
      </div>
    ));
  }
  const s = toStr(v);
  return s || null;
}

function textList(v: unknown): string[] {
  if (!Array.isArray(v)) {
    const s = toStr(v);
    return s ? [s] : [];
  }
  return v
    .map((x) => {
      if (typeof x === 'object' && x !== null) {
        const r = asRaw(x);
        const main = toStr(pick(r, ['text', 'content', 'point', 'title', 'name', '建议', '说明']));
        if (main) return main;
        return Object.entries(r)
          .map(([k, val]) => `${k}：${toStr(val)}`)
          .filter((s) => !s.endsWith('：'))
          .join('；');
      }
      return toStr(x);
    })
    .filter(Boolean);
}

interface BasketResult {
  card: Raw;
  differentiation: string[];
  similarityWarnings: string[];
  similarityNote: string;
}

function normalizeBasketResult(payload: Raw): BasketResult {
  const card = asRaw(pick(payload, ['card', 'topic_card', 'topicCard', '选题卡']) ?? payload);
  const diffRaw = pick(payload, ['differentiation_checklist', 'differentiation', 'differentiation_list', 'differentiationList', '差异化', '差异化清单']);
  const differentiation = Array.isArray(diffRaw)
    ? diffRaw.map((d) => {
        if (d && typeof d === 'object') {
          const r = asRaw(d);
          const dim = toStr(r.dimension);
          const req = toStr(r.requirement);
          const hint = toStr(r.hint);
          return [dim && req ? `${dim}：${req}` : req || dim, hint].filter(Boolean).join(' — ');
        }
        return toStr(d);
      }).filter(Boolean)
    : textList(diffRaw);
  const simRaw = pick(payload, ['similarity_checks', 'similarity', 'similarity_check', 'similarityCheck', '相似度']);
  const simNote = toStr(pick(payload, ['similarity_note', 'similarityNote']));
  const simWarnFlag = payload.similarity_warning === true;
  let warnings: string[] = [];
  let note = '';
  if (Array.isArray(simRaw)) {
    warnings = simRaw
      .filter((c) => c && typeof c === 'object' && (c as Raw).warning === true)
      .map((c) => {
        const r = asRaw(c);
        return `与《${toStr(r.title)}》文本重合 ${toStr(r.overlap)}，建议按差异化清单改写`;
      });
    if (simWarnFlag && warnings.length === 0) warnings = [simNote || '选题卡与源剧文本重合偏高'];
    note = simNote;
  } else if (simRaw && typeof simRaw === 'object') {
    const sim = asRaw(simRaw);
    warnings = textList(pick(sim, ['warnings', 'warning', 'alerts', '警告', '提醒']));
    const score = toNum(pick(sim, ['score', 'similarity_score', 'similarityScore', '相似度分数']));
    const level = toStr(pick(sim, ['risk_level', 'riskLevel', 'level', '风险等级']));
    note = [score != null ? `相似度 ${score}` : '', level ? `风险 ${level}` : ''].filter(Boolean).join(' · ');
  }
  return { card, differentiation, similarityWarnings: warnings, similarityNote: note };
}

const inputStyle: React.CSSProperties = {
  height: 28,
  padding: '0 8px',
  borderRadius: 6,
  border: '1px solid var(--ds-border)',
  background: 'var(--ds-surface)',
  color: 'var(--ds-text-primary)',
  fontSize: 12.5,
  outline: 'none',
};

function chipButton(active: boolean): React.CSSProperties {
  return {
    height: 28,
    padding: '0 10px',
    borderRadius: 999,
    border: `1px solid ${active ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
    background: active ? 'var(--ds-accent-soft, var(--ds-canvas))' : 'var(--ds-surface)',
    color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
    fontSize: 12.5,
    fontWeight: active ? 600 : 400,
    cursor: 'pointer',
  };
}

export const HongguoSignalPanel: React.FC = () => {
  const [boards, setBoards] = useState<HongguoBoard[]>(FALLBACK_BOARDS);
  const [boardKey, setBoardKey] = useState<string>(FALLBACK_BOARDS[0].key);
  const [items, setItems] = useState<HongguoItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [authRequired, setAuthRequired] = useState(false);
  const [snapshotDate, setSnapshotDate] = useState('');
  const [baseline, setBaseline] = useState('');
  const [serverMessage, setServerMessage] = useState('');
  const [loadError, setLoadError] = useState('');
  const [syncing, setSyncing] = useState(false);
  const [syncMessage, setSyncMessage] = useState('');
  /** 最近一次同步因 auth_required 被挡：同步提示旁给顶栏连接入口提示 */
  const [syncNeedsAuth, setSyncNeedsAuth] = useState(false);

  const [gender, setGender] = useState<GenderFilter>('all');
  const [minHeatText, setMinHeatText] = useState('');
  const [query, setQuery] = useState('');
  const [tag, setTag] = useState('');
  const [onlyNew, setOnlyNew] = useState(false);
  const [sort, setSort] = useState<SortMode>('heat');

  const [basket, setBasket] = useState<HongguoItem[]>([]);
  const [rhythmPreset, setRhythmPreset] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [basketError, setBasketError] = useState('');
  const [result, setResult] = useState<BasketResult | null>(null);
  const [savedCards, setSavedCards] = useState<Array<{ card_id: number; created_at: string; motif: string }>>([]);

  const reqSeq = useRef(0);

  const loadBoards = useCallback(async (): Promise<boolean> => {
    try {
      const payload = unwrap(await client.get('/ranking/hongguo-signal/boards', {
        headers: { 'X-Silent-Error': '1' },
      }));
      const rawBoards = Array.isArray(payload.boards) ? payload.boards : [];
      const parsed = rawBoards
        .map((b) => {
          const r = asRaw(b);
          return {
            key: toStr(pick(r, ['key', 'id', 'board_key', 'boardKey'])),
            name: toStr(pick(r, ['name', 'label', 'title'])) || toStr(pick(r, ['key', 'id'])),
          };
        })
        .filter((b) => b.key);
      if (parsed.length > 0) {
        setBoards(parsed);
        setBoardKey((prev) => (parsed.some((b) => b.key === prev) ? prev : parsed[0].key));
      }
      const latest = parsed.length ? '' : '';
      void latest;
      const needAuth = authRequiredOf(payload);
      setAuthRequired(needAuth);
      return !needAuth;
    } catch {
      // boards 端点未就绪/失败：保留兜底榜单，条目请求会再给出真实状态。
      return true;
    }
  }, []);

  const loadItems = useCallback(async () => {
    const seq = ++reqSeq.current;
    setLoading(true);
    setLoadError('');
    try {
      const params: Record<string, string> = { sort };
      if (gender !== 'all') params.gender = gender;
      const minHeat = toNum(minHeatText);
      if (minHeat != null) params.min_heat = String(minHeat);
      if (query.trim()) params.q = query.trim();
      if (tag.trim()) params.tag = tag.trim();
      if (onlyNew) params.only_new = '1';
      const payload = unwrap(
        await client.get(`/ranking/hongguo-signal/${encodeURIComponent(boardKey)}`, {
          params,
          headers: { 'X-Silent-Error': '1' },
        }),
      );
      if (seq !== reqSeq.current) return;
      if (authRequiredOf(payload)) setAuthRequired(true);
      const rawItems = Array.isArray(payload.items) ? payload.items : [];
      setItems(rawItems.map((it, i) => normalizeHongguoItem(it, i)));
      setSnapshotDate(toStr(pick(payload, ['date', 'snapshot_date', 'snapshotDate'])));
      setBaseline(toStr(pick(payload, ['prev_date', 'baseline_date', 'baselineDate'])));
      setServerMessage(toStr(pick(payload, ['note', 'message', 'msg'])));
    } catch (err) {
      if (seq !== reqSeq.current) return;
      setItems([]);
      const status = (err as { response?: { status?: number } })?.response?.status;
      setLoadError(
        status === 401 || status === 403
          ? '后端提示需要先连接短剧创作者账号，才能读取红果榜单。'
          : '红果信号源暂时读不到（后端端点可能还没就绪），没有数据可显示。',
      );
      if (status === 401 || status === 403) setAuthRequired(true);
    } finally {
      if (seq === reqSeq.current) setLoading(false);
    }
  }, [boardKey, gender, minHeatText, query, tag, onlyNew, sort]);

  // 首次：先拿榜单清单（顺带知道要不要登录），再拉条目。
  const bootedRef = useRef(false);
  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    void (async () => {
      await loadBoards();
      await loadItems();
      void loadSavedCards();
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 筛选/切榜变化后重新拉（轻防抖，避免打字逐字请求）。
  const firstFilterRef = useRef(true);
  useEffect(() => {
    if (firstFilterRef.current) {
      firstFilterRef.current = false;
      return;
    }
    const t = setTimeout(() => void loadItems(), 250);
    return () => clearTimeout(t);
  }, [loadItems]);

  const loadSavedCards = useCallback(async () => {
    try {
      const payload = unwrap(await client.get('/ranking/hongguo-signal/basket-cards', {
        headers: { 'X-Silent-Error': '1' },
      }));
      const cards = Array.isArray(payload.cards) ? payload.cards : [];
      setSavedCards(cards.map((c) => {
        const r = asRaw(c);
        return {
          card_id: Number(r.card_id) || 0,
          created_at: toStr(r.created_at),
          motif: toStr(asRaw(r.card).motif),
        };
      }).filter((c) => c.card_id > 0));
    } catch {
      // 读不到已存选题卡不许静默装作「没有卡」：明说读取失败（卡可能还在库里）
      setBasketError('已存灵感篮选题卡读取失败，暂时看不到已存的卡（不等于没有）；稍后刷新重试。');
    }
  }, []);

  const deleteSavedCard = useCallback(async (cardId: number) => {
    try {
      await client.delete(`/ranking/hongguo-signal/basket-cards/${cardId}`);
      setSavedCards((prev) => prev.filter((c) => c.card_id !== cardId));
    } catch {
      setBasketError('删除选题卡失败，请重试。');
    }
  }, []);

  const recheck = useCallback(async () => {
    setSyncMessage('');
    await loadBoards();
    await loadItems();
  }, [loadBoards, loadItems]);

  const handleSync = useCallback(async () => {
    setSyncing(true);
    setSyncMessage('');
    setSyncNeedsAuth(false);
    try {
      const payload = unwrap(await client.post('/ranking/hongguo-signal/sync', {}));
      const needAuth = authRequiredOf(payload);
      setAuthRequired(needAuth);
      setSyncNeedsAuth(needAuth);
      const boardResults = Array.isArray(payload.boards) ? payload.boards : [];
      const countText = boardResults
        .map((b) => {
          const r = asRaw(b);
          const name = boards.find((x) => x.key === toStr(r.board_key))?.name || toStr(r.board_key);
          return r.status === 'ok' ? `${name} ${toStr(r.count)} 条` : `${name} 未成（${toStr(r.message) || toStr(r.status)}）`;
        })
        .join('、');
      const msg = toStr(pick(payload, ['message', 'msg']));
      if (needAuth) {
        setSyncMessage(msg || '同步需要先登录短剧创作者账号，当前还没有可用的登录状态。登录后重新点「同步红果榜」即可。');
      } else if (payload.success === false) {
        setSyncMessage(msg || '同步未成功，后端没有返回原因。');
      } else {
        setSyncMessage([msg || '同步完成。', countText].filter(Boolean).join(' '));
        await loadItems();
      }
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401 || status === 403) {
        setAuthRequired(true);
        setSyncNeedsAuth(true);
        setSyncMessage('同步需要先登录短剧创作者账号，当前还没有可用的登录状态。登录后重新点「同步红果榜」即可。');
      } else {
        setSyncMessage('同步请求失败，后端信号源可能还没就绪；没有新数据写入。');
      }
    } finally {
      setSyncing(false);
    }
  }, [boards, loadItems]);

  const filters: HongguoFilters = useMemo(
    () => ({ gender, minHeat: toNum(minHeatText), query, tag, onlyNew, sort }),
    [gender, minHeatText, query, tag, onlyNew, sort],
  );
  const visible = useMemo(() => filterHongguoItems(items, filters), [items, filters]);
  const basketIds = useMemo(() => new Set(basket.map((b) => b.id)), [basket]);
  const basketFull = basket.length >= BASKET_MAX;

  const toggleBasket = (item: HongguoItem, checked: boolean) => {
    setBasketError('');
    setBasket((prev) => {
      if (!checked) return prev.filter((b) => b.id !== item.id);
      if (prev.some((b) => b.id === item.id) || prev.length >= BASKET_MAX) return prev;
      return [...prev, item];
    });
  };

  const generateCard = async () => {
    if (basket.length < BASKET_MIN) return;
    setGenerating(true);
    setBasketError('');
    try {
      const payload = unwrap(
        await client.post('/ranking/hongguo-signal/basket', {
          items: basket.map((b) => b.raw),
          rhythm_preset: rhythmPreset,
          rhythmPreset,
          manga_pacing: rhythmPreset,
        }),
      );
      if (authRequiredOf(payload)) {
        setAuthRequired(true);
        setBasketError(toStr(pick(payload, ['message', 'msg'])) || '生成选题卡需要先连接短剧创作者账号。');
        return;
      }
      setResult(normalizeBasketResult(payload));
      void loadSavedCards();
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401 || status === 403) {
        setAuthRequired(true);
        setBasketError('生成选题卡需要先登录短剧创作者账号。');
      } else {
        setBasketError('选题卡生成失败，后端篮子端点可能还没就绪；已勾选的条目还在篮子里，可以稍后重试。');
      }
    } finally {
      setGenerating(false);
    }
  };

  const cardRows = useMemo(() => {
    if (!result) return [];
    const consumed = new Set<string>();
    const rows: Array<{ label: string; value: React.ReactNode }> = [];
    for (const field of CARD_FIELDS) {
      const key = field.keys.find((k) => result.card[k] !== undefined && result.card[k] !== null && result.card[k] !== '');
      if (!key) continue;
      field.keys.forEach((k) => consumed.add(k));
      const value = renderValue(result.card[key]);
      if (value != null) rows.push({ label: field.label, value });
    }
    for (const [k, v] of Object.entries(result.card)) {
      if (consumed.has(k) || k === 'signal_basis' || k === 'heat_range' || v === null || v === undefined || v === '') continue;
      const value = renderValue(v);
      if (value != null) rows.push({ label: k, value });
    }
    return rows;
  }, [result]);

  return (
    <section
      aria-label="红果短剧信号源"
      style={{
        border: '1px solid var(--ds-border)',
        borderRadius: 12,
        background: 'var(--ds-surface)',
        padding: 14,
        marginBottom: 14,
        color: 'var(--ds-text-primary)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 14.5, fontWeight: 700, display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <PlatformLogo platformId="hongguo" size={24} fallbackMark="果" />
          红果短剧 · 剧集信号
          <Tag color="red" style={{ margin: 0 }}>短剧榜 · 不是小说榜</Tag>
        </span>
        <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          短剧热度是题材信号，不是小说榜单；挑 2–3 条进灵感篮，合成一张可写的选题卡。
        </span>
        <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: 8, alignItems: 'center' }}>
          {(snapshotDate || baseline) && (
            <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
              {snapshotDate ? `快照 ${snapshotDate}` : ''}
              {baseline ? ` · 对比 ${baseline}` : snapshotDate ? ' · 首个快照日（无上一日可比）' : ''}
            </span>
          )}
          <Button size="small" icon={<ReloadOutlined spin={syncing} />} loading={syncing} onClick={() => void handleSync()}>
            同步红果榜
          </Button>
        </span>
      </div>

      {syncMessage && (
        <div
          role="status"
          style={{
            marginTop: 10, fontSize: 12.5, color: 'var(--ds-text-secondary)',
            display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap',
          }}
        >
          <span>{syncMessage}</span>
          {syncNeedsAuth && (
            <span>连接入口在页面顶栏</span>
          )}
        </div>
      )}

      {/* 榜单切换 */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 12 }} role="group" aria-label="红果榜单">
        {boards.map((b) => (
          <button
            key={b.key}
            type="button"
            aria-pressed={boardKey === b.key}
            onClick={() => setBoardKey(b.key)}
            style={chipButton(boardKey === b.key)}
          >
            {b.name}
          </button>
        ))}
      </div>

      {/* 筛选 */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginTop: 10 }}>
        <span style={{ display: 'inline-flex', gap: 6 }} role="group" aria-label="受众筛选">
          {(
            [
              ['all', '全部'],
              ['male', '男频'],
              ['female', '女频'],
            ] as Array<[GenderFilter, string]>
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={gender === value}
              onClick={() => setGender(value)}
              style={chipButton(gender === value)}
            >
              {label}
            </button>
          ))}
        </span>
        <label style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', display: 'inline-flex', gap: 6, alignItems: 'center' }}>
          热度≥
          <input
            aria-label="热度阈值"
            type="number"
            min={0}
            value={minHeatText}
            onChange={(e) => setMinHeatText(e.target.value)}
            placeholder="不限"
            style={{ ...inputStyle, width: 96 }}
          />
        </label>
        <input
          aria-label="关键词搜索"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜剧名 / 原著 / 题材"
          style={{ ...inputStyle, width: 170 }}
        />
        <input
          aria-label="标签筛选"
          value={tag}
          onChange={(e) => setTag(e.target.value)}
          placeholder="标签"
          style={{ ...inputStyle, width: 110 }}
        />
        <label style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', display: 'inline-flex', gap: 6, alignItems: 'center', cursor: 'pointer' }}>
          <input type="checkbox" checked={onlyNew} onChange={(e) => setOnlyNew(e.target.checked)} />
          只看今日新上榜
        </label>
        <label style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', display: 'inline-flex', gap: 6, alignItems: 'center' }}>
          排序
          <select aria-label="排序" value={sort} onChange={(e) => setSort(e.target.value as SortMode)} style={inputStyle}>
            <option value="heat">热度</option>
            <option value="growth">增速</option>
            <option value="rank">排名</option>
          </select>
        </label>
      </div>
      {gender !== 'all' && (
        <div style={{ marginTop: 6, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          受众未知不猜：后端没标明男/女频的条目不会出现在{gender === 'male' ? '男频' : '女频'}筛选里。
        </div>
      )}

      {/* 条目 / 空态 */}
      <div style={{ marginTop: 12 }}>
        {loading ? (
          <div style={{ padding: '18px 0', textAlign: 'center', color: 'var(--ds-text-secondary)', fontSize: 13 }}>
            <Spin size="small" style={{ marginRight: 8 }} />
            正在读取红果信号…
          </div>
        ) : authRequired && items.length === 0 ? (
          <div
            style={{
              border: '1px dashed var(--ds-border)',
              borderRadius: 10,
              padding: 16,
              background: 'var(--ds-canvas)',
            }}
          >
            <div style={{ fontWeight: 600, fontSize: 13.5 }}>需要连接短剧创作者账号</div>
            <p style={{ margin: '6px 0 12px', fontSize: 12.5, lineHeight: 1.7, color: 'var(--ds-text-secondary)' }}>
              红果榜单没有公开免登录数据，必须用短剧创作者账号登录后才能同步。
              {serverMessage ? `后端提示：${serverMessage}` : ''}
              未连接前这里不会显示任何榜单条目，也不会拿示例数据充数。
            </p>
            <span style={{ display: 'inline-flex', gap: 8, alignItems: 'center' }}>
              <span style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                连接入口在页面顶栏「连接短剧创作者账号」
              </span>
              <Button size="small" onClick={() => void recheck()}>
                连接后点此重新检查
              </Button>
            </span>
          </div>
        ) : loadError ? (
          <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', padding: '8px 0' }}>
            {loadError}
            <Button size="small" type="link" onClick={() => void recheck()}>
              重试
            </Button>
          </div>
        ) : items.length === 0 ? (
          <div
            style={{
              border: '1px dashed var(--ds-border)',
              borderRadius: 10,
              padding: 16,
              background: 'var(--ds-canvas)',
              fontSize: 13,
              color: 'var(--ds-text-secondary)',
              lineHeight: 1.7,
            }}
          >
            <div style={{ fontWeight: 600, color: 'var(--ds-text-primary)', fontSize: 13.5 }}>暂无红果榜单数据</div>
            {serverMessage || '当前还没有同步到快照。点右上角「同步红果榜」拉取；若已连接账号仍为空，可能是今日快照还没生成。'}
          </div>
        ) : visible.length === 0 ? (
          <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', padding: '8px 0' }}>
            当前筛选下没有条目，试着放宽热度阈值或清掉关键词 / 标签。
          </div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill,minmax(340px,1fr))', gap: 10 }}>
            {visible.map((item) => {
              const inBasket = basketIds.has(item.id);
              const disabled = !inBasket && basketFull;
              return (
                <div
                  key={item.id}
                  style={{
                    display: 'flex',
                    gap: 10,
                    alignItems: 'flex-start',
                    padding: 10,
                    border: '1px solid var(--ds-border-subtle, var(--ds-border))',
                    borderRadius: 10,
                    background: 'var(--ds-canvas)',
                    opacity: disabled ? 0.62 : 1,
                  }}
                >
                  <input
                    type="checkbox"
                    aria-label={`加入灵感篮：${item.title}`}
                    checked={inBasket}
                    disabled={disabled}
                    onChange={(e) => toggleBasket(item, e.target.checked)}
                    style={{ marginTop: 3 }}
                  />
                  <span
                    style={{
                      minWidth: 30,
                      textAlign: 'center',
                      fontWeight: 700,
                      fontSize: 13,
                      color: item.rank != null && item.rank <= 3 ? 'var(--ds-error)' : 'var(--ds-text-secondary)',
                    }}
                  >
                    {item.rank ?? '—'}
                  </span>
                  <span style={{ position: 'relative', width: 54, height: 72, flexShrink: 0, borderRadius: 6, overflow: 'hidden', background: 'linear-gradient(160deg,#ff4030,#e61923)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>
                    {item.coverUrl ? (
                      <img src={item.coverUrl} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} loading="lazy" />
                    ) : (
                      <PlatformLogo platformId="hongguo" size={30} fallbackMark="果" />
                    )}
                    <span aria-hidden style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', fontSize: 16, textShadow: '0 1px 4px rgba(0,0,0,.55)' }}>▶</span>
                    {item.episodes != null && item.episodes > 0 && (
                      <span style={{ position: 'absolute', left: 0, right: 0, bottom: 0, background: 'rgba(0,0,0,.62)', color: '#fff', fontSize: 10.5, textAlign: 'center', padding: '1px 0' }}>共{item.episodes}集</span>
                    )}
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                      <span style={{ fontWeight: 600, fontSize: 13.5 }}>{item.title}</span>
                      <Tag color="red" style={{ margin: 0 }}>{/漫剧/.test(item.category+item.genreLabel) ? '漫剧' : /AI/.test(item.category+item.genreLabel) ? 'AI剧' : /真人/.test(item.category+item.genreLabel) ? '真人剧' : '短剧'}</Tag>
                      {item.isNew && <Tag color="success" style={{ margin: 0 }}>今日新上榜</Tag>}
                      {item.heatGrowthPct != null && (
                        <Tag color={item.heatGrowthPct >= 0 ? 'volcano' : 'default'} style={{ margin: 0 }}>
                          增速 {item.heatGrowthPct >= 0 ? '+' : ''}
                          {item.heatGrowthPct.toFixed(1)}%
                        </Tag>
                      )}
                      {item.heatGrowthPct == null && item.heatDelta != null && (
                        <Tag color={item.heatDelta >= 0 ? 'volcano' : 'default'} style={{ margin: 0 }}>
                          热度 {item.heatDelta >= 0 ? '+' : ''}
                          {formatHeat(item.heatDelta)}
                        </Tag>
                      )}
                      {item.rankDelta != null && item.rankDelta !== 0 && (
                        <Tag style={{ margin: 0 }}>
                          排名 {item.rankDelta > 0 ? `↑${item.rankDelta}` : `↓${Math.abs(item.rankDelta)}`}
                        </Tag>
                      )}
                    </div>
                    <div style={{ marginTop: 3, fontSize: 12, color: 'var(--ds-text-secondary)', display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                      <span>
                        <FireOutlined style={{ marginRight: 3 }} />
                        热度 {formatHeat(item.heat)}
                      </span>
                      {(item.genreLabel || item.category) && <span>{item.genreLabel || item.category}</span>}
                      <span>{item.gender === 'male' ? '男频' : item.gender === 'female' ? '女频' : '受众未知'}</span>
                      {item.episodes != null && item.episodes > 0 && <span>{item.episodes} 集</span>}
                      {item.releaseDate && <span>上线 {item.releaseDate}</span>}
                      {item.originalBook && <span>改编自原著小说《{item.originalBook}》</span>}
                    </div>
                    {item.tags.length > 0 && (
                      <div style={{ marginTop: 5, display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                        {item.tags.map((t) => (
                          <button
                            key={t}
                            type="button"
                            onClick={() => setTag(t)}
                            style={{
                              ...chipButton(tag === t),
                              height: 22,
                              padding: '0 8px',
                              fontSize: 11.5,
                            }}
                          >
                            {t}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 灵感篮 */}
      <div
        style={{
          marginTop: 14,
          borderTop: '1px solid var(--ds-border)',
          paddingTop: 12,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <span style={{ fontWeight: 700, fontSize: 13.5 }}>
            <ShoppingCartOutlined style={{ marginRight: 6 }} />
            灵感篮（{basket.length}/{BASKET_MAX}）
          </span>
          <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            勾选 {BASKET_MIN}–{BASKET_MAX} 条不同题材信号，合成一张选题卡；篮子满 {BASKET_MAX} 条后先移除一条才能再加。
          </span>
          <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: 12, alignItems: 'center' }}>
            <label style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', display: 'inline-flex', gap: 7, alignItems: 'center' }}>
              <button
                type="button"
                role="switch"
                aria-checked={rhythmPreset}
                aria-label="漫改节奏预设"
                onClick={() => setRhythmPreset((v) => !v)}
                style={{
                  width: 36,
                  height: 20,
                  borderRadius: 999,
                  border: '1px solid var(--ds-border)',
                  background: rhythmPreset ? 'var(--ds-accent)' : 'var(--ds-canvas)',
                  position: 'relative',
                  cursor: 'pointer',
                  padding: 0,
                }}
              >
                <span
                  style={{
                    position: 'absolute',
                    top: 2,
                    left: rhythmPreset ? 18 : 2,
                    width: 14,
                    height: 14,
                    borderRadius: '50%',
                    background: 'var(--ds-surface)',
                    transition: 'left .15s',
                  }}
                />
              </button>
              漫改节奏预设
            </label>
            <Button
              size="small"
              type="primary"
              loading={generating}
              disabled={basket.length < BASKET_MIN}
              onClick={() => void generateCard()}
            >
              生成选题卡
            </Button>
          </span>
        </div>

        {basket.length > 0 && (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 10 }}>
            {basket.map((b) => (
              <Tag
                key={b.id}
                closable
                onClose={(e) => {
                  e.preventDefault();
                  toggleBasket(b, false);
                }}
                style={{ margin: 0 }}
              >
                {b.title}
              </Tag>
            ))}
          </div>
        )}
        {basketError && (
          <div
            role="alert"
            style={{
              marginTop: 10, fontSize: 12.5, color: 'var(--ds-error)',
              display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap',
            }}
          >
            <span>{basketError}</span>
            {authRequired && (
              <span>连接入口在页面顶栏</span>
            )}
          </div>
        )}

        {savedCards.length > 0 && (
          <div style={{ marginTop: 12, fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
            <div style={{ fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 6 }}>
              已存选题卡（近 14 天的会被熔炼/对话采用，删掉即不再采用）
            </div>
            {savedCards.map((c) => (
              <div key={c.card_id} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '3px 0' }}>
                <span style={{ flex: 1, minWidth: 0 }}>#{c.card_id} {c.created_at} {c.motif}</span>
                <Button size="small" type="link" danger onClick={() => void deleteSavedCard(c.card_id)}>删除</Button>
              </div>
            ))}
          </div>
        )}

        {result && (
          <div
            style={{
              marginTop: 12,
              border: '1px solid var(--ds-border)',
              borderRadius: 10,
              background: 'var(--ds-canvas)',
              padding: 14,
            }}
          >
            <div style={{ fontWeight: 700, fontSize: 13.5, marginBottom: 10 }}>选题卡</div>
            {cardRows.length === 0 ? (
              <div style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                后端返回了结果，但选题卡字段为空，没有可展示的内容。
              </div>
            ) : (
              <dl style={{ margin: 0, display: 'grid', gridTemplateColumns: '92px 1fr', rowGap: 8, columnGap: 12 }}>
                {cardRows.map((row) => (
                  <React.Fragment key={row.label}>
                    <dt style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-secondary)' }}>{row.label}</dt>
                    <dd style={{ margin: 0, fontSize: 13, lineHeight: 1.65 }}>{row.value}</dd>
                  </React.Fragment>
                ))}
              </dl>
            )}

            {result.differentiation.length > 0 && (
              <div style={{ marginTop: 14 }}>
                <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>差异化清单</div>
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, lineHeight: 1.75, color: 'var(--ds-text-secondary)' }}>
                  {result.differentiation.map((d, i) => (
                    <li key={i}>{d}</li>
                  ))}
                </ul>
              </div>
            )}

            {(result.similarityWarnings.length > 0 || result.similarityNote) && (
              <div
                style={{
                  marginTop: 14,
                  border: '1px solid var(--ds-warning)',
                  borderRadius: 8,
                  padding: '10px 12px',
                  fontSize: 12.5,
                  lineHeight: 1.7,
                }}
              >
                <div style={{ fontWeight: 600 }}>
                  相似度提醒{result.similarityNote ? `（${result.similarityNote}）` : ''}
                </div>
                {result.similarityWarnings.length > 0 ? (
                  <ul style={{ margin: '4px 0 0', paddingLeft: 18, color: 'var(--ds-text-secondary)' }}>
                    {result.similarityWarnings.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                ) : (
                  <div style={{ color: 'var(--ds-text-secondary)' }}>后端未给出具体撞题警告。</div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
};

export default HongguoSignalPanel;
