import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  Tabs,
  Input,
  Button,
  Tag,
  Space,
  Typography,
  Empty,
  Spin,
  Select,
  Tooltip,
  Checkbox,
  InputNumber,
  Progress,
  App as AntdApp,
} from 'antd';
import {
  ThunderboltOutlined,
  PlusOutlined,
} from '@ant-design/icons';
import EditorBottomDock from './EditorBottomDock';
import { CausalChainView } from './CausalChainView';
import { WorldMapView } from './WorldMapView';
import { TimelineLinearView } from './TimelineLinearView';
import { Icon } from '../../../design-system/icons';
import { novelApi } from '@/api/novel';
import type { WorldMapChange, WorldMapEdge, WorldMapLayer, WorldMapNode, WorldProposal, WorldSpatialGap } from '@/api/novel';
import { characterGraph3DApi, outlinesApi, storySandboxApi } from '@/api/creative';
import { useNovelStore } from '@/stores/useNovelStore';
import { zhErr } from '@/api/client';
import { fetchModelQueue, formatQueueAhead } from '@/api/modelQueue';
import type { ThemeColors } from '../editorTypes';

const { Text } = Typography;
const { TextArea } = Input;

export type WorldTimelineTab = 'timeline' | 'map' | 'causal';

export interface WorldTimelineDrawerProps {
  open: boolean;
  /** 打开时落到的页签（资料树「世界观地图/时间线」直达、工具菜单/深链默认 timeline） */
  requestedTab?: 'map' | 'timeline';
  /** 每次打开请求递增的信号：同页签重复直达（手动切走后再点）也要重新落位；
   *  信号不变时不拽回，用户手动切页签不受影响 */
  requestedTabSignal?: number;
  onClose: () => void;
  novelId: string;
  theme: ThemeColors;
  /** 当前编辑器所在章节号（1-based），用于自动绑定与一键 AI 提取 */
  currentChapterNo?: number;
  /** 当前编辑器章节实时正文（支持 HTML 或纯文本） */
  chapterContent?: string;
  onSendToChat?: (text: string) => void;
  onOpenFullMap?: () => void;
  /** 地图空态「从本章抽取设定」入口（关抽屉后触发编辑器抽取，确认回写后进图） */
  onExtractSettings?: () => void;
  /** 点击事件上的章节标签时直接跳转该章 */
  onJumpToChapter?: (chapterNo: number) => void;
  /** 外部定位信号（批5 完整度去修）：落到地图定位该地点 / 时间线定位该事件；
   *  seq 递增才重新定位，同信号不拽回 */
  focusTarget?: { kind: 'location' | 'event'; id: number; seq: number } | null;
}

interface TimelineItem {
  id: number;
  novelId: string;
  title: string;
  era: string;
  timeLabel: string;
  description: string;
  linkedEntities: string[];
  sortOrder: number;
  autoExtracted: boolean;
  isTurningPoint?: boolean;
  side?: string;
  storyYear?: number | null;
  causedBy?: string;
}

/** 待确认草稿（AI 提取 / 大纲生成）：先预览、人改完确认才入库 */
interface DraftEvent {
  key: string;
  title: string;
  description: string;
  chapterNo: number;
  era: string;
  timeLabel: string;
  characters: string[];
  locations: string[];
  checked: boolean;
  exists: boolean;
}

const ERA_PRESETS = ['主线', '回忆线', '暗线', '天元历', '星海纪元', '现代线'];

/** 时间线弹窗设计宽：给足大屏，EditorBottomDock 内部按视口收口（占满视口大部分） */
const TIMELINE_DOCK_WIDTH = 2400;

const CHAR_PREFIX = '角色:';
const LOC_PREFIX = '地点:';
const CHAP_PREFIX = '章节:';

function stripHtml(raw: string): string {
  if (!raw) return '';
  if (!/<[a-z][\s\S]*>/i.test(raw)) return raw;
  return raw
    .replace(/<\/p>|<br\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function parseLinkedEntities(
  rawList: string[],
  knownChars: Set<string>,
  knownLocs: Set<string>,
): { characters: string[]; locations: string[]; chapterNos: number[]; others: string[] } {
  const characters: string[] = [];
  const locations: string[] = [];
  const chapterNos: number[] = [];
  const others: string[] = [];

  for (const item of rawList || []) {
    const s = String(item || '').trim();
    if (!s) continue;
    if (s.startsWith(CHAR_PREFIX)) {
      const v = s.slice(CHAR_PREFIX.length).trim();
      if (v && !characters.includes(v)) characters.push(v);
    } else if (s.startsWith(LOC_PREFIX)) {
      const v = s.slice(LOC_PREFIX.length).trim();
      if (v && !locations.includes(v)) locations.push(v);
    } else if (s.startsWith(CHAP_PREFIX)) {
      const m = s.match(/(\d+)/);
      if (m) {
        const n = Number(m[1]);
        if (n > 0 && !chapterNos.includes(n)) chapterNos.push(n);
      }
    } else if (/^第\s*(\d+)\s*章/.test(s)) {
      const m = s.match(/^第\s*(\d+)\s*章/);
      if (m) {
        const n = Number(m[1]);
        if (n > 0 && !chapterNos.includes(n)) chapterNos.push(n);
      }
    } else if (knownChars.has(s)) {
      if (!characters.includes(s)) characters.push(s);
    } else if (knownLocs.has(s)) {
      if (!locations.includes(s)) locations.push(s);
    } else {
      if (!others.includes(s)) others.push(s);
    }
  }
  return { characters, locations, chapterNos, others };
}

function buildLinkedEntities(
  characters: string[],
  locations: string[],
  chapterNos: number[],
  others: string[] = [],
): string[] {
  const out: string[] = [];
  for (const c of characters) {
    const v = c.trim();
    if (v) out.push(`${CHAR_PREFIX}${v}`);
  }
  for (const loc of locations) {
    const v = loc.trim();
    if (v) out.push(`${LOC_PREFIX}${v}`);
  }
  for (const ch of chapterNos) {
    if (Number.isFinite(ch) && ch > 0) out.push(`${CHAP_PREFIX}第${ch}章`);
  }
  for (const o of others) {
    const v = o.trim();
    if (v) out.push(v);
  }
  return Array.from(new Set(out));
}

export const WorldTimelineDrawer: React.FC<WorldTimelineDrawerProps> = ({
  open,
  requestedTab,
  requestedTabSignal,
  onClose,
  novelId,
  theme,
  currentChapterNo = 1,
  chapterContent = '',
  onSendToChat,
  // onOpenFullMap 已不用：完整地图改在地图页内进全屏大图（批3），不再跳卡片列表
  onExtractSettings,
  onJumpToChapter,
  focusTarget,
}) => {
  const { message } = AntdApp.useApp();
  const chapters = useNovelStore((s) => s.chapters);
  const novelChapters = useMemo(
    () => chapters.filter((c) => String(c.novelId) === String(novelId)),
    [chapters, novelId],
  );
  const currentChapObj = useMemo(
    () => novelChapters[Math.max(0, (currentChapterNo || 1) - 1)],
    [novelChapters, currentChapterNo],
  );

  const [activeTab, setActiveTab] = useState<WorldTimelineTab>(requestedTab ?? 'timeline');

  /* 直达落位：仅在打开/新信号时切到指定页签；用户手动切页签后信号不变，不会被反复拽回 */
  useEffect(() => {
    if (open && requestedTab) setActiveTab(requestedTab);
  }, [open, requestedTab, requestedTabSignal]);
  const [formOpen, setFormOpen] = useState(false);

  // 时间线列表 & 表单状态
  const [events, setEvents] = useState<TimelineItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [branches, setBranches] = useState<string[]>(['主线']);
  const [foreshadows, setForeshadows] = useState<Array<{
    id: string; title: string; plantChapter: number | null;
    resolveChapter: number | null; resolved: boolean;
  }>>([]);
  // 提取进度（分批跑：已跑几章/共几章、已等秒数、排队说明，可取消）
  const [extractState, setExtractState] = useState<{
    label: string; done: number; total: number; elapsed: number; queueNote: string;
  } | null>(null);
  const extractCancelRef = useRef(false);
  const extractAbortRef = useRef<AbortController | null>(null);
  const [drafts, setDrafts] = useState<DraftEvent[] | null>(null);
  const [draftSource, setDraftSource] = useState('');
  const [confirmingDrafts, setConfirmingDrafts] = useState(false);
  const formRef = useRef<HTMLDivElement | null>(null);
  const [eraDraft, setEraDraft] = useState('主线');
  const [timeLabelDraft, setTimeLabelDraft] = useState('');
  const [titleDraft, setTitleDraft] = useState('');
  const [descDraft, setDescDraft] = useState('');
  const [selectedChars, setSelectedChars] = useState<string[]>([]);
  const [selectedLocs, setSelectedLocs] = useState<string[]>([]);
  const [selectedChapters, setSelectedChapters] = useState<number[]>(() =>
    currentChapterNo ? [currentChapterNo] : [],
  );
  const [submitting, setSubmitting] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [sideDraft, setSideDraft] = useState<string>('');
  const [turningDraft, setTurningDraft] = useState(false);
  const [yearDraft, setYearDraft] = useState<number | null>(null);
  const [causedByDraft, setCausedByDraft] = useState('');

  // 本作真实角色与地理节点库（供自动绑定 + 下拉多选）
  const [knownCharNames, setKnownCharNames] = useState<string[]>([]);
  const [mapLoading, setMapLoading] = useState(false);
  const [mapNodes, setMapNodes] = useState<WorldMapNode[]>([]);
  const [mapEdges, setMapEdges] = useState<WorldMapEdge[]>([]);
  const [mapLayers, setMapLayers] = useState<WorldMapLayer[]>([]);
  const [spatialGaps, setSpatialGaps] = useState<WorldSpatialGap[]>([]);
  const [mapChangeLog, setMapChangeLog] = useState<WorldMapChange[]>([]);
  // 批3：完整地图进全屏大图（不再跳地理空间卡片列表）；空间提醒定位图钉
  const [mapExpandSignal, setMapExpandSignal] = useState(0);
  const [mapFocusNode, setMapFocusNode] = useState<{ id: string; seq: number } | null>(null);
  const [timelineFocusEvent, setTimelineFocusEvent] = useState<{ id: number; seq: number } | null>(null);
  // 批5 外部定位（完整度去修）：切到对应页签并定位到那一条；seq 递增才重定位
  const consumedFocusSeqRef = useRef(0);
  useEffect(() => {
    if (!open || !focusTarget || focusTarget.seq <= consumedFocusSeqRef.current) return;
    consumedFocusSeqRef.current = focusTarget.seq;
    if (focusTarget.kind === 'location') {
      setActiveTab('map');
      setMapFocusNode({ id: `entity:${focusTarget.id}`, seq: focusTarget.seq });
    } else {
      setActiveTab('timeline');
      setTimelineFocusEvent({ id: focusTarget.id, seq: focusTarget.seq });
    }
  }, [open, focusTarget]);
  // 待确认提案（批1：此前无确认入口堆死信，现在地图页可确认进图/拒绝/批量）
  const [proposals, setProposals] = useState<WorldProposal[]>([]);
  const [proposalBusy, setProposalBusy] = useState(false);
  // 提案默认折叠：入口常驻可处理，但不挤占地图大图（批3）
  const [proposalsExpanded, setProposalsExpanded] = useState(false);

  const knownLocNames = useMemo(
    () => Array.from(new Set(mapNodes.map((n) => (n.name || '').trim()).filter(Boolean))),
    [mapNodes],
  );
  const knownCharSet = useMemo(() => new Set(knownCharNames), [knownCharNames]);
  const knownLocSet = useMemo(() => new Set(knownLocNames), [knownLocNames]);

  const loadTimeline = useCallback(async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const list = await novelApi.listTimelineEvents(novelId);
      setEvents(Array.isArray(list) ? list : []);
    } catch (err) {
      console.error('[WorldTimelineDrawer] 加载时间线失败:', err);
      message.error(`加载时间线失败：${zhErr(err)}`);
    } finally {
      setLoading(false);
    }
    // 分支/伏笔单独拉：后端未重启时这两路可能 404，不拖垮时间线本身
    try {
      const names = await novelApi.listTimelineBranches(novelId);
      if (names.length > 0) setBranches(names);
    } catch {
      // 旧后端无分支接口：分支按事件 era 显示（轴组件内合并）
    }
    try {
      setForeshadows(await novelApi.listTimelineForeshadows(novelId));
    } catch {
      setForeshadows([]);
    }
  }, [novelId, message]);

  const loadMapOverview = useCallback(async () => {
    if (!novelId) return;
    setMapLoading(true);
    try {
      const overview = await novelApi.getWorldMapOverview(novelId);
      setMapNodes(Array.isArray(overview.nodes) ? overview.nodes : []);
      setMapEdges(Array.isArray(overview.edges) ? overview.edges : []);
      setMapLayers(Array.isArray(overview.layers) ? overview.layers : []);
      setSpatialGaps(Array.isArray(overview.spatialGaps) ? overview.spatialGaps : []);
      setMapChangeLog(Array.isArray(overview.changeLog) ? overview.changeLog : []);
      setProposals(Array.isArray(overview.pendingProposals) ? overview.pendingProposals : []);
    } catch (err) {
      console.error('[WorldTimelineDrawer] 加载地理概览失败:', err);
      message.error(`加载世界观地图失败：${zhErr(err)}（已保留上次的地图）`);
    } finally {
      setMapLoading(false);
    }
  }, [novelId, message]);

  const loadKnownCharacters = useCallback(async () => {
    if (!novelId) return;
    try {
      const res: any = await characterGraph3DApi.getGraph(novelId);
      const data = res?.data ?? res ?? {};
      const nodes: any[] = Array.isArray(data?.nodes)
        ? data.nodes
        : Array.isArray(data?.entities)
          ? data.entities
          : [];
      const names = Array.from(
        new Set(
          nodes
            .map((n) => String(n?.name || n?.label || '').trim())
            .filter(Boolean),
        ),
      );
      setKnownCharNames(names);
    } catch {
      setKnownCharNames([]);
    }
  }, [novelId]);

  useEffect(() => {
    if (!open || !novelId) return;
    void loadTimeline();
    void loadMapOverview();
    void loadKnownCharacters();
  }, [open, novelId, loadTimeline, loadMapOverview, loadKnownCharacters]);


  const handleProposalAction = async (proposal: WorldProposal, action: 'apply' | 'reject') => {
    setProposalBusy(true);
    try {
      if (action === 'apply') {
        await novelApi.applyWorldProposal(novelId, proposal.id);
        message.success(`已确认进图：${proposal.summary}`);
      } else {
        await novelApi.rejectWorldProposal(novelId, proposal.id);
        message.success(`已拒绝：${proposal.summary}`);
      }
      await loadMapOverview();
    } catch (err) {
      message.error(`处理提案失败：${zhErr(err)}`);
    } finally {
      setProposalBusy(false);
    }
  };

  const handleProposalBatch = async (action: 'apply' | 'reject') => {
    if (proposals.length === 0) return;
    setProposalBusy(true);
    try {
      const res = await novelApi.batchWorldProposals(novelId, proposals.map((p) => p.id), action);
      const done = Number(res?.done ?? 0);
      const failed = Array.isArray(res?.failed) ? res.failed.length : 0;
      if (failed > 0) {
        message.warning(`批量${action === 'apply' ? '确认' : '拒绝'}完成 ${done} 条，失败 ${failed} 条`);
      } else {
        message.success(`已批量${action === 'apply' ? '确认进图' : '拒绝'} ${done} 条提案`);
      }
      await loadMapOverview();
    } catch (err) {
      message.error(`批量处理提案失败：${zhErr(err)}`);
    } finally {
      setProposalBusy(false);
    }
  };

  // 切章时自动把新建表单默认章节号更新为当前章
  useEffect(() => {
    if (editingId === null && currentChapterNo > 0) {
      setSelectedChapters([currentChapterNo]);
    }
  }, [currentChapterNo, editingId]);

  const allEras = useMemo(() => {
    const names: string[] = [];
    for (const n of [...branches, ...events.map((e) => (e.era || '').trim() || '主线')]) {
      const v = (n || '').trim() || '主线';
      if (!names.includes(v)) names.push(v);
    }
    return names;
  }, [branches, events]);

  /** 根据输入的标题+描述自动识别本作已有角色与地点，减少手动勾选 */
  const autoMatchFromText = useCallback(
    (text: string) => {
      if (!text.trim()) return { chars: [] as string[], locs: [] as string[] };
      const chars = knownCharNames.filter((name) => name.length >= 2 && text.includes(name));
      const locs = knownLocNames.filter((loc) => loc.length >= 2 && text.includes(loc));
      return { chars, locs };
    },
    [knownCharNames, knownLocNames],
  );

  const resetForm = () => {
    setEditingId(null);
    setTimeLabelDraft('');
    setTitleDraft('');
    setDescDraft('');
    setSelectedChars([]);
    setSelectedLocs([]);
    setSelectedChapters(currentChapterNo > 0 ? [currentChapterNo] : []);
    setSideDraft('');
    setTurningDraft(false);
    setYearDraft(null);
    setCausedByDraft('');
  };

  /** 跳章关弹窗（批2）：跳过去就把时间线弹窗关掉，不挡正文 */
  const handleJump = useCallback(
    (chapterNo: number) => {
      onClose();
      onJumpToChapter?.(chapterNo);
    },
    [onClose, onJumpToChapter],
  );

  const markDrafts = useCallback(
    (raw: Array<Omit<DraftEvent, 'key' | 'checked' | 'exists'>>): DraftEvent[] => {
      const existing = new Set(
        events.map((e) => {
          const parsed = parseLinkedEntities(e.linkedEntities || [], knownCharSet, knownLocSet);
          return `${e.title.trim()}|${parsed.chapterNos[0] ?? ''}`;
        }),
      );
      const seen = new Set<string>();
      const out: DraftEvent[] = [];
      raw.forEach((d, i) => {
        const key = `${d.title.trim()}|${d.chapterNo}`;
        if (seen.has(key)) return;
        seen.add(key);
        const exists = existing.has(key);
        out.push({ ...d, key: `draft-${i}-${key}`, exists, checked: !exists });
      });
      return out;
    },
    [events, knownCharSet, knownLocSet],
  );

  /**
   * AI 提取（本章/全书共用）：分批逐章跑，有进度、可取消；
   * 耗模型明示排队/已等秒数，单章 120 秒无返回自动取消（全软件口径）；
   * 结果先进预览确认，绝不无确认直接入库。
   */
  const runExtract = async (
    chapters: Array<{ no: number; title: string; content: string }>,
    label: string,
  ) => {
    const usable = chapters.filter((c) => stripHtml(c.content).length >= 30);
    if (usable.length === 0) {
      message.warning('没有可提取的章节正文（每章至少 30 字），先写正文再提取');
      return;
    }
    if (extractState) {
      message.info('已有提取在跑，先等它跑完或取消');
      return;
    }
    extractCancelRef.current = false;
    const started = Date.now();
    const collected: Array<Omit<DraftEvent, 'key' | 'checked' | 'exists'>> = [];
    let failed = 0;
    let timedOut = 0;
    setExtractState({ label, done: 0, total: usable.length, elapsed: 0, queueNote: '' });
    const tick = window.setInterval(() => {
      setExtractState((prev) =>
        prev ? { ...prev, elapsed: Math.floor((Date.now() - started) / 1000) } : prev,
      );
    }, 1000);
    const pollQueue = () => {
      void fetchModelQueue().then((items) => {
        const note = formatQueueAhead(items, '时间线提取');
        setExtractState((prev) => (prev ? { ...prev, queueNote: note } : prev));
      });
    };
    pollQueue();
    const queueTimer = window.setInterval(pollQueue, 3000);
    try {
      for (let i = 0; i < usable.length; i += 1) {
        if (extractCancelRef.current) break;
        const ch = usable[i];
        const abort = new AbortController();
        extractAbortRef.current = abort;
        let timeoutHit = false;
        const timer = window.setTimeout(() => {
          timeoutHit = true;
          abort.abort();
        }, 120_000);
        try {
          const res = await storySandboxApi.extractTimeline(
            {
              novel_id: String(novelId),
              chapter_no: ch.no,
              chapter_title: ch.title,
              chapter_content: stripHtml(ch.content),
              known_characters: knownCharNames,
              known_locations: knownLocNames,
            },
            abort.signal,
          );
          for (const ev of res.events || []) {
            const chNo = Number(ev.chapterNo ?? ev.chapter_no ?? ch.no) || ch.no;
            collected.push({
              title: ev.title,
              description: ev.description || '',
              chapterNo: chNo,
              era: ev.era || '主线',
              timeLabel: ev.timeLabel || ev.time_label || `第${chNo}章`,
              characters: ev.characters || [],
              locations: ev.locations || [],
            });
          }
        } catch (err: any) {
          if (timeoutHit) timedOut += 1;
          else if (!extractCancelRef.current) failed += 1;
          if (usable.length === 1 && !extractCancelRef.current) {
            message.error(
              timeoutHit
                ? '提取超时：120 秒模型未返回，已自动取消。可稍后重试，或先确认模型没被后台任务占用'
                : err?.response?.data?.detail || err?.message || '提取失败，请检查模型连接',
            );
          }
        } finally {
          window.clearTimeout(timer);
          extractAbortRef.current = null;
        }
        setExtractState((prev) => (prev ? { ...prev, done: i + 1 } : prev));
        // 分批结果边跑边进预览，不用等全书跑完才看得见（确认入库等跑完/取消后）
        if (collected.length > 0) {
          setDraftSource(`${label}（进行中，已提取部分）`);
          setDrafts(markDrafts(collected));
        }
      }
    } finally {
      window.clearInterval(tick);
      window.clearInterval(queueTimer);
      setExtractState(null);
    }
    if (collected.length === 0) {
      if (!extractCancelRef.current && usable.length > 1) {
        message.info(
          failed + timedOut > 0
            ? `提取完成但没拿到事件（失败 ${failed} 章、超时 ${timedOut} 章），可稍后重试`
            : '全书暂未识别出需要记录的新时间线事件',
        );
      } else if (extractCancelRef.current) {
        message.info('已取消提取');
      }
      return;
    }
    setDraftSource(
      `${label}${extractCancelRef.current ? '（已取消，以下是已提取部分）' : ''}` +
        (failed + timedOut > 0 ? `，失败 ${failed} 章/超时 ${timedOut} 章已跳过` : ''),
    );
    setDrafts(markDrafts(collected));
    message.success(`提取出 ${collected.length} 条草稿，预览确认后才入库`);
  };

  const handleExtractCurrentChapter = () =>
    runExtract(
      [{ no: currentChapterNo || 1, title: currentChapObj?.title || '', content: chapterContent }],
      `AI 提取第 ${currentChapterNo} 章`,
    );

  const handleExtractWholeBook = async () => {
    // 章节正文优先用编辑器已加载的；没加载的逐章拉（不整本塞模型，分批跑）
    let chapters = novelChapters.map((c, idx) => ({
      no: idx + 1,
      title: c.title || '',
      content: (c as any).content || '',
      id: String(c.id),
    }));
    if (chapters.length === 0) {
      message.warning('还没有章节，先建章节再全书提取');
      return;
    }
    const missing = chapters.filter((c) => stripHtml(c.content).length < 30);
    if (missing.length > 0) {
      // 章节列表接口不带正文，未加载的章节逐章拉详情（5 章一批，不堵界面）
      for (let i = 0; i < missing.length; i += 5) {
        const batch = missing.slice(i, i + 5);
        const fetched = await Promise.all(
          batch.map(async (c) => {
            try {
              const resp: any = await novelApi.getChapter(novelId, c.id);
              const data = resp?.data ?? resp ?? {};
              return { id: c.id, content: String(data.content || '') };
            } catch {
              return { id: c.id, content: '' };
            }
          }),
        );
        const byId = new Map(fetched.map((f) => [f.id, f.content]));
        chapters = chapters.map((c) => ({ ...c, content: c.content || byId.get(c.id) || '' }));
      }
    }
    await runExtract(chapters, `AI 全书提取（${chapters.length} 章分批）`);
  };

  /** 从章节大纲自动生成事件草稿：优先大纲条目，没有再用章节标题/摘要；
   *  不耗模型，人只改不录，确认才入库 */
  const handleOutlineDrafts = async () => {
    const matchNames = (text: string) => ({
      characters: knownCharNames.filter((n) => n.length >= 2 && text.includes(n)),
      locations: knownLocNames.filter((n) => n.length >= 2 && text.includes(n)),
    });
    try {
      const res: any = await outlinesApi.list(novelId);
      const items: any[] = Array.isArray(res?.data) ? res.data : Array.isArray(res) ? res : [];
      const usable = items.filter((it) => String(it?.title || it?.content || '').trim());
      if (usable.length > 0) {
        const raw = usable.map((it, idx) => {
          const titleRaw = String(it.title || '').trim();
          const chMatch = titleRaw.match(/第\s*(\d+)\s*章/);
          const no = chMatch ? Number(chMatch[1]) : idx + 1;
          const title = titleRaw.replace(/^第\s*\d+\s*章\s*[·:：-]?\s*/, '').trim() || `第${no}章事件`;
          const description = String(it.content || it.description || '').trim().slice(0, 200);
          return {
            title, description, chapterNo: no, era: '主线', timeLabel: `第${no}章`,
            ...matchNames(`${titleRaw} ${description}`),
          };
        });
        setDraftSource('大纲草稿（从大纲条目生成，不耗模型；改好再确认入库）');
        setDrafts(markDrafts(raw));
        return;
      }
    } catch {
      // 大纲接口不可用时退到章节标题/摘要，不静默失败
    }
    if (novelChapters.length === 0) {
      message.warning('还没有章节大纲，先建章节或写大纲再生成草稿');
      return;
    }
    const raw = novelChapters.map((c, idx) => {
      const no = idx + 1;
      const title = (c.title || `第${no}章`).replace(/^第\s*\d+\s*章\s*[·:：-]?\s*/, '').trim();
      const description = String((c as any).summary || '').trim();
      return {
        title: title || `第${no}章事件`,
        description,
        chapterNo: no,
        era: '主线',
        timeLabel: `第${no}章`,
        ...matchNames(`${c.title} ${description}`),
      };
    });
    setDraftSource('大纲草稿（暂无大纲条目，从章节标题/摘要生成，不耗模型；改好再确认入库）');
    setDrafts(markDrafts(raw));
  };

  const handleConfirmDrafts = async () => {
    if (!drafts) return;
    const picked = drafts.filter((d) => d.checked && d.title.trim());
    if (picked.length === 0) {
      message.warning('先勾选要入库的草稿');
      return;
    }
    setConfirmingDrafts(true);
    let added = 0;
    try {
      for (const d of picked) {
        await novelApi.createTimelineEvent(novelId, {
          title: d.title.trim(),
          era: d.era || '主线',
          timeLabel: d.timeLabel || `第${d.chapterNo}章`,
          description: d.description.trim(),
          linkedEntities: buildLinkedEntities(d.characters, d.locations, [d.chapterNo]),
        });
        added += 1;
      }
      message.success(`已确认入库 ${added} 条时间线事件（按章节自动排位）`);
      setDrafts(null);
      await loadTimeline();
    } catch (err) {
      message.error(`入库失败（已入 ${added} 条）：${zhErr(err)}`);
      await loadTimeline();
    } finally {
      setConfirmingDrafts(false);
    }
  };

  const handleCreateBranch = async (name: string) => {
    try {
      await novelApi.createTimelineBranch(novelId, name);
      setBranches((prev) => (prev.includes(name) ? prev : [...prev, name]));
      message.success(`已新建分支「${name}」，点轴添加或编辑事件时可选它`);
    } catch (err) {
      message.error(`新建分支失败：${zhErr(err)}（后端未重启时分支接口不可用）`);
    }
  };

  const handleDeleteBranch = async (name: string) => {
    try {
      await novelApi.deleteTimelineBranch(novelId, name);
      setBranches((prev) => prev.filter((b) => b !== name));
      message.success(`已删除空分支「${name}」`);
    } catch (err) {
      message.error(`删除分支失败：${zhErr(err)}`);
    }
  };

  /** 点轴添加：落点章节/分支/上下预填进表单 */
  const handleAddAt = (spot: { chapterNo: number; branch: string; side: 'up' | 'down' }) => {
    resetForm();
    setEraDraft(spot.branch);
    setSelectedChapters([spot.chapterNo]);
    setSideDraft(spot.side);
    setFormOpen(true);
    window.setTimeout(() => formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50);
  };

  /** 拖拽微调保存：排位小数位落库，跨章拖拽同步改所属章节 */
  const handleMoveEvent = async (
    ev: { id: number },
    target: { chapterNo: number | null; sortOrder: number },
  ) => {
    const item = events.find((e) => e.id === ev.id);
    if (!item) return;
    const parsed = parseLinkedEntities(item.linkedEntities || [], knownCharSet, knownLocSet);
    const chapters =
      target.chapterNo && target.chapterNo !== parsed.chapterNos[0]
        ? [target.chapterNo, ...parsed.chapterNos.filter((c) => c !== target.chapterNo)]
        : parsed.chapterNos;
    // 乐观更新，失败回滚重拉
    setEvents((prev) =>
      prev.map((e) =>
        e.id === item.id
          ? {
              ...e,
              sortOrder: target.sortOrder,
              linkedEntities: buildLinkedEntities(parsed.characters, parsed.locations, chapters, parsed.others),
            }
          : e,
      ),
    );
    try {
      await novelApi.updateTimelineEvent(novelId, item.id, {
        sortOrder: target.sortOrder,
        linkedEntities: buildLinkedEntities(parsed.characters, parsed.locations, chapters, parsed.others),
        timeLabel:
          target.chapterNo && item.timeLabel === `第${parsed.chapterNos[0]}章`
            ? `第${target.chapterNo}章`
            : item.timeLabel,
      });
      message.success(
        target.chapterNo && target.chapterNo !== parsed.chapterNos[0]
          ? `「${item.title}」已挪到第${target.chapterNo}章`
          : `「${item.title}」顺序已保存`,
      );
      await loadTimeline();
    } catch (err) {
      message.error(`顺序保存失败：${zhErr(err)}`);
      await loadTimeline();
    }
  };

  const handleSubmit = async () => {
    const title = titleDraft.trim();
    if (!title) {
      message.warning('请填写事件标题');
      return;
    }
    // 保存前顺手自动补全文本中提及的本作角色与地点（零操作成本）
    const autoHit = autoMatchFromText(`${title} ${descDraft}`);
    const finalChars = Array.from(new Set([...selectedChars, ...autoHit.chars]));
    const finalLocs = Array.from(new Set([...selectedLocs, ...autoHit.locs]));
    const finalChaps = selectedChapters.length > 0
      ? selectedChapters
      : currentChapterNo > 0
        ? [currentChapterNo]
        : [];
    const linked = buildLinkedEntities(finalChars, finalLocs, finalChaps);

    setSubmitting(true);
    try {
      const payload = {
        title,
        era: eraDraft.trim() || '主线',
        timeLabel: timeLabelDraft.trim() || (finalChaps[0] ? `第${finalChaps[0]}章` : ''),
        description: descDraft.trim(),
        linkedEntities: linked,
        side: sideDraft,
        isTurningPoint: turningDraft,
        storyYear: yearDraft,
        causedBy: causedByDraft,
      };
      if (editingId !== null) {
        await novelApi.updateTimelineEvent(novelId, editingId, payload);
        message.success('已更新时间线事件');
      } else {
        await novelApi.createTimelineEvent(novelId, payload);
        message.success('已新增时间线事件');
      }
      resetForm();
      setFormOpen(false);
      await loadTimeline();
    } catch (err) {
      console.error('[WorldTimelineDrawer] 保存时间线失败:', err);
      message.error(`保存失败：${zhErr(err)}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await novelApi.deleteTimelineEvent(novelId, id);
      message.success('已删除事件');
      if (editingId === id) resetForm();
      await loadTimeline();
    } catch (err) {
      console.error('[WorldTimelineDrawer] 删除时间线失败:', err);
      message.error(`删除失败：${zhErr(err)}`);
    }
  };

  const handleStartEdit = (ev: TimelineItem) => {
    const parsed = parseLinkedEntities(ev.linkedEntities || [], knownCharSet, knownLocSet);
    setEditingId(ev.id);
    setEraDraft(ev.era || '主线');
    setTimeLabelDraft(ev.timeLabel || '');
    setTitleDraft(ev.title || '');
    setDescDraft(ev.description || '');
    setSelectedChars(parsed.characters);
    setSelectedLocs(parsed.locations);
    setSelectedChapters(parsed.chapterNos);
    setSideDraft(ev.side === 'up' || ev.side === 'down' ? ev.side : '');
    setTurningDraft(Boolean(ev.isTurningPoint));
    setYearDraft(typeof ev.storyYear === 'number' ? ev.storyYear : null);
    setCausedByDraft(ev.causedBy || '');
    setFormOpen(true);
    window.setTimeout(() => formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50);
  };

  const chapterOptions = useMemo(() => {
    const opts = novelChapters.map((c, idx) => {
      const num = idx + 1;
      return { value: num, label: `第${num}章${c.title ? ` · ${c.title.slice(0, 14)}` : ''}` };
    });
    if (opts.length === 0 && currentChapterNo > 0) {
      opts.push({ value: currentChapterNo, label: `第${currentChapterNo}章` });
    }
    return opts;
  }, [novelChapters, currentChapterNo]);

  /** 空态只留一个醒目入口区（大按钮一键提取），此时顶部操作行不重复出现 */
  const showEmptyHero = !loading && events.length === 0 && !formOpen && !drafts && !extractState;

  return (
    <EditorBottomDock
      dockId="world-timeline"
      open={open}
      onClose={onClose}
      /* 打开即大：设计宽给足，容器内部按 min(设计宽, 100vw-32px) 收口，实际占满视口宽 */
      width={TIMELINE_DOCK_WIDTH}
      bodyPadding="8px 14px 12px"
      bodyStyle={{
        height: 'calc(100vh - 88px)',
        maxHeight: 'calc(100vh - 88px)',
        overflowY: 'auto',
      }}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Icon name="clock" size={16} tone="accent" />
          <span style={{ fontWeight: 600, color: theme.textPrimary }}>时间线与世界观地图</span>
        </div>
      }
    >
      <Tabs
        activeKey={activeTab}
        onChange={(k) => setActiveTab(k as WorldTimelineTab)}
        items={[
          {
            key: 'timeline',
            label: `时间线 (${events.length})`,
            children: (
              <div
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                  height: 'calc(100vh - 266px)',
                  minHeight: 400,
                }}
              >
                {/* 可折叠新建/编辑表单（默认自动绑定当前章 + 角色/地点下拉多选 + 保存自动识别） */}
                {formOpen && (
                  <div
                    ref={formRef}
                    data-testid="timeline-event-form"
                    style={{
                      padding: 10,
                      borderRadius: 10,
                      border: '1px solid var(--ds-border)',
                      background: 'var(--ds-surface-elevated)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 7,
                      flexShrink: 0,
                      maxHeight: '46%',
                      overflowY: 'auto',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                      <Text strong style={{ fontSize: 12.5 }}>
                        {editingId !== null ? '编辑时间线事件' : `新增事件（默认关联第 ${currentChapterNo} 章，保存自动识别文中角色/地点）`}
                      </Text>
                      {editingId !== null && (
                        <Button size="small" type="link" onClick={() => { resetForm(); setFormOpen(false); }}>
                          取消编辑
                        </Button>
                      )}
                    </div>

                    <div style={{ display: 'grid', gridTemplateColumns: '120px 1fr', gap: 8 }}>
                      <Select
                        mode="tags"
                        size="small"
                        value={eraDraft ? [eraDraft] : []}
                        onChange={(v) => setEraDraft(v[v.length - 1] || '主线')}
                        options={Array.from(new Set([...allEras, ...ERA_PRESETS])).map((e) => ({ value: e, label: e }))}
                        placeholder="分支（主线/暗线，可输入新分支）"
                        maxCount={1}
                      />
                      <Input
                        size="small"
                        value={timeLabelDraft}
                        onChange={(e) => setTimeLabelDraft(e.target.value)}
                        placeholder={`时间刻度（留空默认「第${currentChapterNo}章」，如：天元历三年冬）`}
                      />
                    </div>

                    <Input
                      size="small"
                      value={titleDraft}
                      onChange={(e) => setTitleDraft(e.target.value)}
                      placeholder="事件标题（如：陈然在鬼门关密室首次识破谎言）"
                    />

                    <TextArea
                      rows={2}
                      value={descDraft}
                      onChange={(e) => setDescDraft(e.target.value)}
                      placeholder="事件简述与后果（可选；提及的本作角色与地点在保存时会自动关联）"
                    />

                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                      <Select
                        mode="tags"
                        size="small"
                        value={selectedChars}
                        onChange={setSelectedChars}
                        placeholder="关联角色（下拉多选或输入）"
                        options={knownCharNames.map((n) => ({ value: n, label: n }))}
                        maxTagCount="responsive"
                      />
                      <Select
                        mode="tags"
                        size="small"
                        value={selectedLocs}
                        onChange={setSelectedLocs}
                        placeholder="关联地点（下拉多选或输入）"
                        options={knownLocNames.map((n) => ({ value: n, label: n }))}
                        maxTagCount="responsive"
                      />
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                      <Space size={4}>
                        <Text type="secondary" style={{ fontSize: 12 }}>挂轴</Text>
                        <Select
                          size="small"
                          value={sideDraft}
                          onChange={setSideDraft}
                          style={{ width: 104 }}
                          options={[
                            { value: '', label: '自动交错' },
                            { value: 'up', label: '轴上方' },
                            { value: 'down', label: '轴下方' },
                          ]}
                        />
                      </Space>
                      <Checkbox checked={turningDraft} onChange={(e) => setTurningDraft(e.target.checked)}>
                        ◆ 关键转折
                      </Checkbox>
                      <Space size={4}>
                        <Text type="secondary" style={{ fontSize: 12 }}>故事年份</Text>
                        <InputNumber
                          size="small"
                          value={yearDraft}
                          onChange={(v) => setYearDraft(typeof v === 'number' ? v : null)}
                          placeholder="如 3"
                          style={{ width: 92 }}
                        />
                        <Text type="secondary" style={{ fontSize: 11 }}>年单位刻度用，可空</Text>
                      </Space>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <Text type="secondary" style={{ fontSize: 12, flexShrink: 0 }}>前因事件</Text>
                      <Select
                        size="small"
                        allowClear
                        showSearch
                        filterOption={pinyinFilterOption}
                        value={causedByDraft || undefined}
                        onChange={(v) => setCausedByDraft(v || '')}
                        placeholder="这件事是被哪件事引起的（可空，因果链页签据此连线）"
                        data-testid="timeline-caused-by"
                        options={events.filter((e) => e.id !== editingId).map((e) => ({ value: e.title, label: e.title }))}
                        style={{ flex: 1 }}
                      />
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <Select
                        mode="multiple"
                        size="small"
                        value={selectedChapters}
                        onChange={setSelectedChapters}
                        placeholder="关联章节号"
                        options={chapterOptions}
                        style={{ flex: 1 }}
                        maxTagCount="responsive"
                      />
                      <Button type="primary" size="small" loading={submitting} onClick={handleSubmit}>
                        {editingId !== null ? '保存修改' : '添加至时间线'}
                      </Button>
                    </div>
                  </div>
                )}

                {/* 操作行（工具栏第一行，单一入口）：提取/草稿/手动，提取结果先预览确认；
                    空态时由下方大按钮区承担入口，这里不重复 */}
                {!showEmptyHero && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', flexShrink: 0 }}>
                  <Tooltip title="读取当前章节正文提取事件，先预览确认再入库">
                    <Button
                      size="small"
                      loading={Boolean(extractState)}
                      onClick={() => void handleExtractCurrentChapter()}
                    >
                      AI 提取本章
                    </Button>
                  </Tooltip>
                  <Tooltip title="逐章分批提取全书事件，有进度可取消，先预览确认再入库">
                    <Button
                      size="small"
                      loading={Boolean(extractState)}
                      onClick={() => void handleExtractWholeBook()}
                      data-testid="timeline-extract-whole"
                    >
                      AI 全书提取
                    </Button>
                  </Tooltip>
                  <Tooltip title="从章节标题/摘要生成事件草稿，不耗模型，改好确认才入库">
                    <Button size="small" onClick={() => void handleOutlineDrafts()} data-testid="timeline-outline-drafts">
                      大纲生成草稿
                    </Button>
                  </Tooltip>
                  <Button
                    size="small"
                    onClick={() => {
                      if (formOpen && editingId !== null) resetForm();
                      setFormOpen((v) => !v);
                    }}
                  >
                    {formOpen ? '收起表单' : '手动记一条'}
                  </Button>
                  <Text type="secondary" style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                    事件按章节排成链，补提取旧章会自动落到正确位置
                  </Text>
                </div>
                )}

                {extractState && (
                  <div
                    data-testid="timeline-extract-progress"
                    style={{
                      padding: '10px 12px',
                      borderRadius: 10,
                      border: '1px solid var(--ds-accent)',
                      background: 'var(--ds-accent-soft)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 6,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <Text strong style={{ fontSize: 12.5 }}>
                        {extractState.label}：已跑 {extractState.done}/{extractState.total} 章
                      </Text>
                      <Button
                        size="small"
                        danger
                        data-testid="timeline-extract-cancel"
                        onClick={() => {
                          extractCancelRef.current = true;
                          extractAbortRef.current?.abort();
                        }}
                      >
                        取消提取
                      </Button>
                    </div>
                    <Progress
                      percent={extractState.total > 0 ? Math.round((extractState.done / extractState.total) * 100) : 0}
                      size="small"
                    />
                    <Text type="secondary" style={{ fontSize: 11.5 }}>
                      已等 {extractState.elapsed} 秒 · 单章 120 秒无返回自动取消
                      {extractState.queueNote ? ` · ${extractState.queueNote}` : ''}
                    </Text>
                  </div>
                )}

                {drafts && (
                  <div
                    data-testid="timeline-draft-preview"
                    style={{
                      padding: 12,
                      borderRadius: 10,
                      border: '1px solid var(--ds-warning)',
                      background: 'var(--ds-warning-soft)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                      <Text strong style={{ fontSize: 12.5 }}>
                        草稿预览（{draftSource}）：勾选并改好，确认才入库，不确认不会进时间线
                      </Text>
                      <Space size={6}>
                        <Button
                          size="small"
                          type="primary"
                          loading={confirmingDrafts}
                          disabled={Boolean(extractState)}
                          data-testid="timeline-draft-confirm"
                          onClick={() => void handleConfirmDrafts()}
                        >
                          确认入库选中（{drafts.filter((d) => d.checked).length}）
                        </Button>
                        <Button size="small" onClick={() => setDrafts(null)}>
                          全部不要
                        </Button>
                      </Space>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 240, overflow: 'auto' }}>
                      {drafts.map((d) => (
                        <div
                          key={d.key}
                          data-testid="timeline-draft-row"
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 8,
                            padding: '6px 8px',
                            borderRadius: 8,
                            background: 'var(--ds-surface)',
                          }}
                        >
                          <Checkbox
                            checked={d.checked}
                            disabled={d.exists}
                            onChange={(e) =>
                              setDrafts((prev) =>
                                prev?.map((x) => (x.key === d.key ? { ...x, checked: e.target.checked } : x)) ?? prev,
                              )
                            }
                          />
                          <InputNumber
                            size="small"
                            min={1}
                            value={d.chapterNo}
                            style={{ width: 76 }}
                            addonBefore="第"
                            addonAfter="章"
                            onChange={(v) =>
                              setDrafts((prev) =>
                                prev?.map((x) => (x.key === d.key ? { ...x, chapterNo: Number(v) || 1 } : x)) ?? prev,
                              )
                            }
                          />
                          <Input
                            size="small"
                            value={d.title}
                            style={{ flex: '0 1 220px' }}
                            onChange={(e) =>
                              setDrafts((prev) =>
                                prev?.map((x) => (x.key === d.key ? { ...x, title: e.target.value } : x)) ?? prev,
                              )
                            }
                          />
                          <Input
                            size="small"
                            value={d.description}
                            placeholder="说明（可改）"
                            style={{ flex: 1 }}
                            onChange={(e) =>
                              setDrafts((prev) =>
                                prev?.map((x) => (x.key === d.key ? { ...x, description: e.target.value } : x)) ?? prev,
                              )
                            }
                          />
                          {(d.characters.length > 0 || d.locations.length > 0) && (
                            <Text type="secondary" style={{ fontSize: 11, whiteSpace: 'nowrap' }}>
                              {[...d.characters, ...d.locations.map((l) => `@${l}`)].join('、')}
                            </Text>
                          )}
                          {d.exists && <Tag style={{ margin: 0, fontSize: 11 }}>已存在</Tag>}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {loading ? (
                  <div style={{ textAlign: 'center', padding: '40px 0' }}>
                    <Spin description="正在加载时间线…" />
                  </div>
                ) : events.length === 0 ? (
                  showEmptyHero ? (
                    <div
                      data-testid="timeline-empty-hero"
                      style={{
                        flex: '1 1 auto',
                        minHeight: 320,
                        display: 'flex',
                        flexDirection: 'column',
                        alignItems: 'center',
                        justifyContent: 'center',
                        gap: 14,
                        border: '1.5px dashed var(--ds-border)',
                        borderRadius: 14,
                        background: 'var(--ds-canvas)',
                        padding: '36px 24px',
                        textAlign: 'center',
                      }}
                    >
                      <Icon name="clock" size={34} tone="accent" />
                      <div>
                        <div style={{ fontSize: 18, fontWeight: 700, color: theme.textPrimary }}>
                          还没有时间线事件
                        </div>
                        <Text type="secondary" style={{ fontSize: 13 }}>
                          一键从正文提取，事件会按章节排成链；提取结果先预览、你确认后才入库。
                          {allEras.length > 1 ? `已有分支：${allEras.join('、')}。` : ''}
                        </Text>
                      </div>
                      <Button
                        type="primary"
                        size="large"
                        icon={<ThunderboltOutlined />}
                        data-testid="timeline-empty-extract"
                        onClick={() => void handleExtractCurrentChapter()}
                        style={{ height: 46, paddingInline: 28, fontSize: 15, fontWeight: 600 }}
                      >
                        AI 一键提取本章事件
                      </Button>
                      <Space size={8} wrap style={{ justifyContent: 'center' }}>
                        <Button size="middle" icon={<ThunderboltOutlined />} data-testid="timeline-extract-whole" onClick={() => void handleExtractWholeBook()}>
                          AI 全书提取
                        </Button>
                        <Button size="middle" data-testid="timeline-outline-drafts" onClick={() => void handleOutlineDrafts()}>
                          大纲生成草稿（不耗模型）
                        </Button>
                        <Button
                          size="middle"
                          icon={<PlusOutlined />}
                          onClick={() => setFormOpen(true)}
                        >
                          手动记一条
                        </Button>
                      </Space>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        记完 AI 助手也能看见；之后点轴任意位置就能补记事件。
                      </Text>
                    </div>
                  ) : (
                    <div style={{ flex: '1 1 auto', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        description="暂无时间线事件——提取确认或手动添加后，这里会按章节排成链"
                      />
                    </div>
                  )
                ) : (
                  <TimelineLinearView
                    events={events}
                    chapterCount={novelChapters.length}
                    branches={allEras}
                    foreshadows={foreshadows}
                    novelId={novelId}
                    onJumpToChapter={handleJump}
                    onSendToChat={onSendToChat}
                    focusEvent={timelineFocusEvent}
                    onAddAt={handleAddAt}
                    onEditEvent={(ev) => {
                      const item = events.find((e) => e.id === ev.id);
                      if (item) handleStartEdit(item);
                    }}
                    onDeleteEvent={(ev) => void handleDelete(ev.id)}
                    onMoveEvent={handleMoveEvent}
                    onCreateBranch={handleCreateBranch}
                    onDeleteBranch={handleDeleteBranch}
                    onToggleTurningPoint={async (ev, next) => {
                      await novelApi.updateTimelineEvent(novelId, ev.id, { isTurningPoint: next });
                      setEvents((prev) =>
                        prev.map((item) => (item.id === ev.id ? { ...item, isTurningPoint: next } : item)),
                      );
                      message.success(next ? '已标为关键转折' : '已取消关键转折');
                    }}
                  />
                )}
              </div>
            ),
          },
          {
            key: 'map',
            label: proposals.length > 0
              ? `世界观地图 (${mapNodes.length} · 待确认 ${proposals.length})`
              : `世界观地图 (${mapNodes.length})`,
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    本作已收录 {mapNodes.length} 个地点，左侧清单可增删改，图钉可拖动保存
                  </Text>
                  <Button
                    size="small"
                    type="primary"
                    data-testid="open-full-map"
                    onClick={() => setMapExpandSignal((v) => v + 1)}
                  >
                    打开完整世界观地图
                  </Button>
                </div>
                {proposals.length > 0 && (
                  <div
                    data-testid="world-proposals-panel"
                    style={{
                      padding: '10px 12px',
                      borderRadius: 10,
                      border: '1px solid var(--ds-warning)',
                      background: 'var(--ds-warning-soft)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <Text strong style={{ fontSize: 12.5 }}>
                        待确认提案 ({proposals.length})——确认后进图，拒绝后消失
                      </Text>
                      <Space size={6}>
                        <Button
                          size="small"
                          data-testid="world-proposals-toggle"
                          onClick={() => setProposalsExpanded((v) => !v)}
                        >
                          {proposalsExpanded ? '收起' : '展开逐条处理'}
                        </Button>
                        <Button size="small" type="primary" loading={proposalBusy} onClick={() => handleProposalBatch('apply')}>
                          全部确认
                        </Button>
                        <Button size="small" loading={proposalBusy} onClick={() => handleProposalBatch('reject')}>
                          全部拒绝
                        </Button>
                      </Space>
                    </div>
                    {proposalsExpanded && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 220, overflow: 'auto' }}>
                      {proposals.map((proposal) => (
                        <div
                          key={proposal.id}
                          data-testid={`world-proposal-${proposal.id}`}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: 8,
                            padding: '6px 8px',
                            borderRadius: 8,
                            background: 'var(--ds-surface)',
                            fontSize: 12.5,
                          }}
                        >
                          <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {proposal.summary}
                            <Text type="secondary" style={{ fontSize: 11 }}>
                              {` · 置信 ${Math.round(proposal.confidence * 100)}%`}
                            </Text>
                          </span>
                          <Space size={4}>
                            <Button size="small" type="primary" disabled={proposalBusy} onClick={() => handleProposalAction(proposal, 'apply')}>
                              确认进图
                            </Button>
                            <Button size="small" disabled={proposalBusy} onClick={() => handleProposalAction(proposal, 'reject')}>
                              拒绝
                            </Button>
                          </Space>
                        </div>
                      ))}
                    </div>
                    )}
                  </div>
                )}
                {mapLoading && mapNodes.length === 0 ? (
                  <div style={{ textAlign: 'center', padding: '40px 0' }}><Spin /></div>
                ) : (
                  <>
                    <WorldMapView
                      nodes={mapNodes}
                      edges={mapEdges}
                      layers={mapLayers}
                      novelId={String(novelId)}
                      changeLog={mapChangeLog}
                      expandSignal={mapExpandSignal}
                      focusNode={mapFocusNode}
                      onSendToChat={onSendToChat}
                      onJumpToChapter={onJumpToChapter}
                      onOpenEvent={(eventId) => {
                        setTimelineFocusEvent((prev) => ({
                          id: eventId,
                          seq: (prev?.seq ?? 0) + 1,
                        }));
                        setActiveTab('timeline');
                      }}
                      onChanged={() => void loadMapOverview()}
                    />
                    {mapNodes.length <= 2 && (
                      <div data-testid="map-sparse-hint" style={{
                        display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
                        padding: '8px 10px', borderRadius: 8, fontSize: 12.5,
                        background: 'var(--ds-warning-soft)',
                      }}>
                        <span>
                          地图里只有 {mapNodes.length} 个地点，数据太少。
                          {events.length === 0 ? '时间线也还是空的。' : ''}
                          从正文抽取设定，确认后地点和事件一起进图。
                        </span>
                        {onExtractSettings && (
                          <Button size="small" type="primary" onClick={onExtractSettings}>
                            一键从本章抽取设定
                          </Button>
                        )}
                      </div>
                    )}
                  </>
                )}
                {spatialGaps.length > 0 && (
                  <div
                    data-testid="spatial-gaps"
                    style={{ display: 'flex', flexDirection: 'column', gap: 6 }}
                  >
                    <Text strong style={{ fontSize: 12.5 }}>
                      空间连贯性提醒 ({spatialGaps.length})——点定位去给它选父级
                    </Text>
                    {spatialGaps.map((g, i) => (
                      <div
                        key={`${g.entityId ?? g.name}-${i}`}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          padding: '8px 10px',
                          borderRadius: 6,
                          background: 'var(--ds-warning-soft)',
                          fontSize: 12.5,
                          color: 'var(--ds-text-primary)',
                        }}
                      >
                        <span>
                          <b>{g.name}</b>
                          {g.reason ? `：${g.reason}` : ''}
                        </span>
                        {g.entityId ? (
                          <Button
                            size="small"
                            data-testid={`spatial-gap-locate-${g.entityId}`}
                            onClick={() =>
                              setMapFocusNode((prev) => ({
                                id: `entity:${g.entityId}`,
                                seq: (prev?.seq ?? 0) + 1,
                              }))
                            }
                          >
                            定位
                          </Button>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ),
          },
          {
            key: 'causal',
            label: '因果链',
            children: (
              <CausalChainView novelId={String(novelId)} active={open && activeTab === 'causal'} onGoTimeline={() => setActiveTab('timeline')} />
            ),
          },
        ]}
      />
    </EditorBottomDock>
  );
};

export default WorldTimelineDrawer;
