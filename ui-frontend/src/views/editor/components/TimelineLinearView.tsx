import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Empty, Input, Popconfirm, Space, Tag, Typography } from 'antd';

const { Text, Paragraph } = Typography;

export interface TimelineLinearEvent {
  id: number;
  title: string;
  era: string;
  timeLabel: string;
  description: string;
  linkedEntities: string[];
  sortOrder: number;
  chapterNos?: number[];
  /** 关键转折标记（后端 world_timeline_events.is_turning_point） */
  isTurningPoint?: boolean;
  /** 挂轴上/轴下，''/缺省=自动交错 */
  side?: string;
  /** 故事年份（年单位刻度） */
  storyYear?: number | null;
}

export interface TimelineForeshadow {
  id: string;
  title: string;
  plantChapter: number | null;
  resolveChapter: number | null;
  resolved: boolean;
}

export interface LinkedAssets {
  characters: string[];
  locations: string[];
  chapterNos: number[];
  others: string[];
}

/** 关联资产分组：角色:/地点:/章节: 前缀与「第N章」归类，其余明示为其他，不丢弃 */
export function parseLinkedAssets(ev: TimelineLinearEvent): LinkedAssets {
  const out: LinkedAssets = { characters: [], locations: [], chapterNos: chapterNosOf(ev), others: [] };
  for (const raw of ev.linkedEntities || []) {
    const text = String(raw || '').trim();
    if (!text) continue;
    if (text.startsWith('角色:')) {
      const v = text.slice(3).trim();
      if (v && !out.characters.includes(v)) out.characters.push(v);
    } else if (text.startsWith('地点:')) {
      const v = text.slice(3).trim();
      if (v && !out.locations.includes(v)) out.locations.push(v);
    } else if (text.startsWith('章节:') || /^第\s*\d+\s*章$/.test(text)) {
      // 章号已由 chapterNosOf 收齐，不重复进 others
    } else if (!out.others.includes(text)) {
      out.others.push(text);
    }
  }
  return out;
}

export function turningStorageKey(novelId: string): string {
  return `libai:timeline-turning:${novelId}`;
}

export function chapterNosOf(ev: TimelineLinearEvent): number[] {
  if (ev.chapterNos && ev.chapterNos.length > 0) return ev.chapterNos;
  const out: number[] = [];
  for (const s of ev.linkedEntities || []) {
    const m = String(s).match(/第\s*(\d+)\s*章/);
    if (m) {
      const n = Number(m[1]);
      if (n > 0 && !out.includes(n)) out.push(n);
    }
  }
  if (out.length === 0) {
    const m = String(ev.timeLabel || '').match(/第\s*(\d+)\s*章/);
    if (m) out.push(Number(m[1]));
  }
  return out;
}

export const primaryChapterOf = (ev: TimelineLinearEvent): number | null =>
  chapterNosOf(ev)[0] ?? null;

/** 章节轴排序：章节序优先，同章内 sortOrder（拖拽微调），无章节排最后 */
export function sortTimelineEvents<T extends TimelineLinearEvent>(events: T[]): T[] {
  return [...events].sort((a, b) => {
    const ca = primaryChapterOf(a);
    const cb = primaryChapterOf(b);
    if (ca === null && cb !== null) return 1;
    if (ca !== null && cb === null) return -1;
    if (ca !== null && cb !== null && ca !== cb) return ca - cb;
    return a.sortOrder - b.sortOrder || a.id - b.id;
  });
}

const CN_NUM: Record<string, number> = {
  零: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10,
};
function cnToNum(s: string): number | null {
  if (/^\d+$/.test(s)) return Number(s);
  if (s === '元') return 1;
  let total = 0;
  let cur = 0;
  for (const ch of s) {
    if (ch === '十') {
      total += (cur || 1) * 10;
      cur = 0;
    } else if (ch === '百') {
      total += (cur || 1) * 100;
      cur = 0;
    } else if (ch in CN_NUM) {
      cur = CN_NUM[ch];
    } else {
      return null;
    }
  }
  const v = total + cur;
  return v > 0 ? v : null;
}

/** 从时间刻度文本里读故事年份：天元历三年 / 第3年 / 2024年；读不出返回 null */
export function storyYearOf(ev: TimelineLinearEvent): number | null {
  if (typeof ev.storyYear === 'number' && Number.isFinite(ev.storyYear)) return ev.storyYear;
  const m = String(ev.timeLabel || '').match(/([零一二两三四五六七八九十百\d]+|元)\s*年/);
  if (m) return cnToNum(m[1]);
  return null;
}

/** 纪元名：天元历三年→天元历；没有就用分支名 */
export function eraNameOf(ev: TimelineLinearEvent): string {
  const m = String(ev.timeLabel || '').match(/^([^\d第·\s]{1,8}?(?:历|纪元|纪))/);
  if (m) return m[1];
  return (ev.era || '').trim() || '主线';
}

export type TimelineUnit = 'chapter' | 'node' | 'year' | 'era';
export const TIMELINE_UNITS: Array<{ key: TimelineUnit; label: string }> = [
  { key: 'chapter', label: '章节' },
  { key: 'node', label: '剧情节点' },
  { key: 'year', label: '年' },
  { key: 'era', label: '纪元' },
];

const LANE_LABEL_W = 96;
const CARD_W = 156;
const CARD_H = 54;
const TICK_H = 28;
const LEVEL_STEP = 60;
const AXIS_GAP = 10;
const MAX_LEVELS = 3;
/** 同分支同章事件数达到这个数就折叠（密集折叠 +N） */
export const FOLD_THRESHOLD = 4;
export const FOLD_KEEP = 2;
/** 章节间隔达到这个数标故事留白 */
export const GAP_MIN_CHAPTERS = 3;

/** 分支配色：主线沉稳蓝紫，其余分支各一色，链线/轴点/卡片左缘同色 */
const BRANCH_COLORS = ['#5b6478', '#4f7d7a', '#8a6d4b', '#6b6390', '#96604a', '#5d7a5a', '#8a5a6e', '#4f6d8a'];
const GOLD = '#a16207';
const GOLD_FILL = '#c99a2e';

export interface TimelineMoveTarget {
  chapterNo: number | null;
  sortOrder: number;
}

export interface TimelineLinearViewProps {
  events: TimelineLinearEvent[];
  /** 全书章节数（刻度范围；缺省按事件最大章） */
  chapterCount?: number;
  branches?: string[];
  foreshadows?: TimelineForeshadow[];
  onJumpToChapter?: (chapterNo: number) => void;
  onSendToChat?: (text: string) => void;
  /** 无后端回调时按 novel 存 localStorage 的兜底键；有回调（后端字段）优先走回调 */
  novelId?: string;
  /** 标/取消关键转折并持久化（后端字段）；抛错则回滚界面 */
  onToggleTurningPoint?: (event: TimelineLinearEvent, next: boolean) => Promise<void> | void;
  /** 点轴任意位置添加：带落点章节/分支/上下 */
  onAddAt?: (spot: { chapterNo: number; branch: string; side: 'up' | 'down' }) => void;
  onEditEvent?: (event: TimelineLinearEvent) => void;
  onDeleteEvent?: (event: TimelineLinearEvent) => void;
  /** 拖拽微调保存：新章节（跨章拖拽时）+ 新排位 */
  onMoveEvent?: (event: TimelineLinearEvent, target: TimelineMoveTarget) => Promise<void> | void;
  onCreateBranch?: (name: string) => Promise<void> | void;
  onDeleteBranch?: (name: string) => Promise<void> | void;
  /** 外部定位信号（批3：地图详情点事件跳过来选中该事件）；seq 递增才重新定位 */
  focusEvent?: { id: number; seq: number } | null;
}

interface Placement {
  left: number;
  level: number;
  side: 'up' | 'down';
}

interface LaneMetric {
  branch: string;
  color: string;
  top: number;
  height: number;
  axisY: number;
  collapsed: boolean;
  count: number;
  turningCount: number;
}

/**
 * 章节轴时间线（界面重做）：
 * - 打开即适宽看全貌；轴可拖拽平移、Ctrl+滚轮/按钮缩放，刻度行与分支名列常驻
 * - 同分支事件用同色链线串联成链，关键转折金色大菱形+光晕
 * - 卡片上下交错并按层堆叠（同侧挤不下就上一层），不互相盖字、不压轴
 * - 分支泳道按内容紧凑高度、可折叠；空分支只占一行
 * - 伏笔埋设/回收在底部条上连线标记，点标记/清单跳章
 * - 单位可换：章节（默认）/剧情节点/年/纪元；点轴添加、拖卡微调、密集折叠 +N、故事留白
 * 箭头只表示先后顺序、不是因果（因果看「因果链」页签），图上明示。
 */
export const TimelineLinearView: React.FC<TimelineLinearViewProps> = ({
  events,
  chapterCount,
  branches: branchProp,
  foreshadows = [],
  onJumpToChapter,
  onSendToChat,
  novelId,
  onToggleTurningPoint,
  onAddAt,
  onEditEvent,
  onDeleteEvent,
  onMoveEvent,
  onCreateBranch,
  onDeleteBranch,
  focusEvent,
}) => {
  const [selectedId, setSelectedId] = useState<number | null>(null);
  useEffect(() => {
    if (!focusEvent || focusEvent.seq <= 0) return;
    setSelectedId(focusEvent.id);
    const t = window.setTimeout(() => {
      const el = document.querySelector(`[data-testid="timeline-node-${focusEvent.id}"]`);
      if (el && typeof (el as HTMLElement).scrollIntoView === 'function') {
        (el as HTMLElement).scrollIntoView({ block: 'nearest', inline: 'center' });
      }
    }, 60);
    return () => window.clearTimeout(t);
  }, [focusEvent, events.length]);
  const [unit, setUnit] = useState<TimelineUnit>('chapter');
  const [zoom, setZoom] = useState(1);
  const [branchFilter, setBranchFilter] = useState<string>('ALL');
  const [expandedClusters, setExpandedClusters] = useState<Set<string>>(new Set());
  const [collapsedLanes, setCollapsedLanes] = useState<Set<string>>(new Set());
  const [newBranch, setNewBranch] = useState('');
  // 帧率（2026-12-23）：dragState 只记正在拖哪张（层级），位移直写 DOM transform，
  // 不再每个 pointermove setState 全量重渲染全部卡片+连接线
  const [dragState, setDragState] = useState<{ id: number } | null>(null);
  const cardElsRef = useRef(new Map<number, HTMLButtonElement>());
  const connectorElsRef = useRef(new Map<number, SVGPathElement>());
  const dragRafRef = useRef<number | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{ id: number; startX: number; moved: boolean } | null>(null);
  const panRef = useRef<{ startX: number; startY: number; scrollLeft: number; scrollTop: number; moved: boolean } | null>(null);
  const suppressClickRef = useRef(0);
  const userZoomRef = useRef(false);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;

  // 转折标记本地覆盖（乐观更新）；无后端回调时按 novel 落 localStorage 兜底
  const [turningOverrides, setTurningOverrides] = useState<Record<number, boolean>>({});
  const [storedTurningIds, setStoredTurningIds] = useState<number[]>(() => {
    if (!novelId || onToggleTurningPoint) return [];
    try {
      const raw = localStorage.getItem(turningStorageKey(novelId));
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.map(Number).filter((n) => Number.isFinite(n)) : [];
    } catch {
      return [];
    }
  });
  useEffect(() => {
    if (!novelId || onToggleTurningPoint) return;
    try {
      const raw = localStorage.getItem(turningStorageKey(novelId));
      const parsed = raw ? JSON.parse(raw) : [];
      setStoredTurningIds(Array.isArray(parsed) ? parsed.map(Number).filter((n) => Number.isFinite(n)) : []);
    } catch {
      setStoredTurningIds([]);
    }
  }, [novelId, onToggleTurningPoint]);

  const isTurning = (ev: TimelineLinearEvent): boolean => {
    if (ev.id in turningOverrides) return turningOverrides[ev.id];
    if (ev.isTurningPoint) return true;
    return storedTurningIds.includes(ev.id);
  };

  const toggleTurning = async (ev: TimelineLinearEvent) => {
    const next = !isTurning(ev);
    setTurningOverrides((prev) => ({ ...prev, [ev.id]: next }));
    try {
      if (onToggleTurningPoint) {
        await onToggleTurningPoint(ev, next);
      } else if (novelId) {
        const ids = next
          ? Array.from(new Set([...storedTurningIds, ev.id]))
          : storedTurningIds.filter((id) => id !== ev.id);
        setStoredTurningIds(ids);
        try {
          localStorage.setItem(turningStorageKey(novelId), JSON.stringify(ids));
        } catch {
          // 存储不可用时至少本会话内生效，不假装已持久化
        }
      }
    } catch {
      setTurningOverrides((prev) => ({ ...prev, [ev.id]: !next }));
    }
  };

  const sorted = useMemo(() => sortTimelineEvents(events), [events]);
  const maxChapter = useMemo(() => {
    const fromEvents = sorted.reduce((m, ev) => Math.max(m, primaryChapterOf(ev) ?? 0), 0);
    return Math.max(1, chapterCount ?? 0, fromEvents);
  }, [sorted, chapterCount]);

  const allBranches = useMemo(() => {
    const names: string[] = [];
    for (const n of ['主线', ...(branchProp ?? []), ...sorted.map((e) => (e.era || '').trim() || '主线')]) {
      const v = (n || '').trim() || '主线';
      if (!names.includes(v)) names.push(v);
    }
    return names;
  }, [branchProp, sorted]);
  const branchOf = (ev: TimelineLinearEvent) => (ev.era || '').trim() || '主线';
  const colorOfBranch = (branch: string) =>
    BRANCH_COLORS[Math.max(0, allBranches.indexOf(branch)) % BRANCH_COLORS.length];
  const visibleBranches = branchFilter === 'ALL' ? allBranches : allBranches.filter((b) => b === branchFilter);
  const visible = useMemo(
    () => sorted.filter((ev) => branchFilter === 'ALL' || branchOf(ev) === branchFilter),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [sorted, branchFilter],
  );

  // ---- 单位坐标：每种单位把事件映射到一个数值，刻度与卡片共用同一把尺 ----
  const eraOrder = useMemo(() => {
    const names: string[] = [];
    for (const ev of sorted) {
      const n = eraNameOf(ev);
      if (!names.includes(n)) names.push(n);
    }
    return names;
  }, [sorted]);

  const valueOf = useMemo(() => {
    const rank = new Map(sorted.map((ev, i) => [ev.id, i]));
    const intra = new Map<number, number>();
    const counters = new Map<string, number>();
    for (const ev of sorted) {
      const key = `${branchOf(ev)}|${primaryChapterOf(ev) ?? 'x'}`;
      const idx = counters.get(key) ?? 0;
      intra.set(ev.id, idx);
      counters.set(key, idx + 1);
    }
    const intraCount = new Map<string, number>();
    for (const ev of sorted) {
      const key = `${branchOf(ev)}|${primaryChapterOf(ev) ?? 'x'}`;
      intraCount.set(key, (intraCount.get(key) ?? 0) + 1);
    }
    return (ev: TimelineLinearEvent, u: TimelineUnit): number => {
      const ch = primaryChapterOf(ev);
      const key = `${branchOf(ev)}|${ch ?? 'x'}`;
      const frac = ((intra.get(ev.id) ?? 0) + 0.5) / Math.max(1, intraCount.get(key) ?? 1);
      if (u === 'node') return (rank.get(ev.id) ?? 0) + 1;
      if (u === 'year') {
        const y = storyYearOf(ev);
        return (y ?? ch ?? maxChapter + 1) + frac * 0.6;
      }
      if (u === 'era') {
        const idx = eraOrder.indexOf(eraNameOf(ev));
        const y = storyYearOf(ev);
        const within = y !== null ? Math.min(0.9, y / 20) : ((ch ?? 1) / Math.max(1, maxChapter)) * 0.9;
        return idx + 0.05 + within;
      }
      return (ch ?? maxChapter + 1) + frac * 0.8;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sorted, eraOrder, maxChapter]);

  const domain = useMemo(() => {
    if (unit === 'chapter') return { min: 1, max: maxChapter + (sorted.some((e) => primaryChapterOf(e) === null) ? 1 : 0) };
    if (unit === 'node') return { min: 1, max: Math.max(1, sorted.length) };
    if (unit === 'era') return { min: 0, max: Math.max(1, eraOrder.length) };
    const years = sorted.map((e) => storyYearOf(e) ?? primaryChapterOf(e) ?? 1);
    return { min: Math.min(1, ...years), max: Math.max(1, ...years) };
  }, [unit, maxChapter, sorted, eraOrder]);

  const span = Math.max(1, domain.max - domain.min + (unit === 'era' ? 0 : 1));
  const basePx = unit === 'era' ? 340 : unit === 'node' ? 124 : 150;
  const pxPerUnit = basePx * zoom;
  const cardW = zoom < 0.55 ? 124 : zoom < 0.9 ? 134 : CARD_W;
  const xOfValue = (v: number) => LANE_LABEL_W + 76 + (v - domain.min) * pxPerUnit;
  const valueAtX = (x: number) => domain.min + (x - LANE_LABEL_W - 76) / pxPerUnit;
  const centerOf = (ev: TimelineLinearEvent) => xOfValue(valueOf(ev, unit));

  // 打开/换单位即适宽看全貌（用户手动缩放过就不抢）；量不到宽度（测试环境）保持 100%
  const fitZoomValue = useCallback(() => {
    const el = scrollRef.current;
    if (!el || el.clientWidth < 500) return null;
    const avail = el.clientWidth - LANE_LABEL_W - 110;
    return Math.max(0.3, Math.min(1.5, avail / (span * basePx)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [span, basePx]);
  useEffect(() => {
    if (userZoomRef.current) return;
    const z = fitZoomValue();
    if (z !== null) setZoom(z);
  }, [fitZoomValue, sorted.length]);

  // Ctrl/⌘+滚轮缩放（以指针为锚），普通滚轮照常滚动
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      userZoomRef.current = true;
      const rect = el.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const factor = Math.exp(-e.deltaY * 0.0016);
      const next = Math.max(0.25, Math.min(3, zoomRef.current * factor));
      const ratio = next / zoomRef.current;
      setZoom(next);
      window.requestAnimationFrame(() => {
        el.scrollLeft = (el.scrollLeft + mx) * ratio - mx;
      });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [sorted.length]);


  // ---- 密集折叠：同分支同章 >=4 条只露前 2 条 + 「+N」 ----
  const clusters = useMemo(() => {
    const map = new Map<string, TimelineLinearEvent[]>();
    for (const ev of visible) {
      const ch = primaryChapterOf(ev);
      if (ch === null) continue;
      const key = `${branchOf(ev)}|${ch}`;
      const arr = map.get(key) ?? [];
      arr.push(ev);
      map.set(key, arr);
    }
    return map;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);
  const foldThreshold = zoom < 0.6 ? 3 : FOLD_THRESHOLD;
  const foldKeep = FOLD_KEEP;
  const foldedIds = useMemo(() => {
    const hidden = new Set<number>();
    for (const [key, arr] of clusters) {
      if (arr.length >= foldThreshold && !expandedClusters.has(key)) {
        for (const ev of arr.slice(foldKeep)) hidden.add(ev.id);
      }
    }
    return hidden;
  }, [clusters, expandedClusters, foldThreshold, foldKeep]);
  const shown = visible.filter((ev) => !foldedIds.has(ev.id));

  // ---- 卡片分层排布：同泳道按 x 贪心分层，挤不下上一层（最多 3 层），满层才轻微右推；
  //      没指定上/下的事件自动选更空的一侧（保持交错又不把泳道撑高）——
  //      卡片不重叠、位置仍对着自己的章节刻度 ----
  const placement = useMemo(() => {
    const map = new Map<number, Placement>();
    const byBranch = new Map<string, TimelineLinearEvent[]>();
    for (const ev of shown) {
      if (collapsedLanes.has(branchOf(ev))) continue;
      const arr = byBranch.get(branchOf(ev)) ?? [];
      arr.push(ev);
      byBranch.set(branchOf(ev), arr);
    }
    const levelFor = (levelRight: number[], ideal: number) => {
      const free = levelRight.findIndex((r) => r <= ideal - 8);
      if (free !== -1) return { level: free, left: ideal };
      if (levelRight.length < MAX_LEVELS) return { level: levelRight.length, left: ideal };
      const level = levelRight.indexOf(Math.min(...levelRight));
      return { level, left: Math.max(ideal, levelRight[level] + 8) };
    };
    for (const arr of byBranch.values()) {
      const ordered = [...arr].sort((a, b) => centerOf(a) - centerOf(b) || a.id - b.id);
      const rights: Record<'up' | 'down', number[]> = { up: [], down: [] };
      let prevAutoSide: 'up' | 'down' = 'down';
      for (const ev of ordered) {
        const ideal = Math.max(LANE_LABEL_W + 10, centerOf(ev) - cardW / 2);
        let side: 'up' | 'down';
        if (ev.side === 'up' || ev.side === 'down') {
          side = ev.side;
        } else {
          const up = levelFor(rights.up, ideal);
          const down = levelFor(rights.down, ideal);
          if (up.level !== down.level) side = up.level < down.level ? 'up' : 'down';
          else if (up.left !== down.left) side = up.left < down.left ? 'up' : 'down';
          else side = prevAutoSide === 'up' ? 'down' : 'up';
          prevAutoSide = side;
        }
        const { level, left } = levelFor(rights[side], ideal);
        while (rights[side].length <= level) rights[side].push(-Infinity);
        rights[side][level] = left + cardW;
        map.set(ev.id, { left, level, side });
      }
    }
    return map;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, collapsedLanes, unit, zoom, domain.min, pxPerUnit, cardW]);

  // ---- 泳道高度按实际层数紧凑计算；折叠后只剩轴线一行 ----
  const lanes = useMemo<LaneMetric[]>(() => {
    let top = TICK_H;
    return visibleBranches.map((branch) => {
      const branchEvents = sorted.filter((ev) => branchOf(ev) === branch);
      const collapsed = collapsedLanes.has(branch);
      let upLevels = 0;
      let downLevels = 0;
      if (!collapsed) {
        for (const ev of shown) {
          if (branchOf(ev) !== branch) continue;
          const p = placement.get(ev.id);
          if (!p) continue;
          if (p.side === 'up') upLevels = Math.max(upLevels, p.level + 1);
          else downLevels = Math.max(downLevels, p.level + 1);
        }
      }
      const axisOffset = collapsed ? 22 : upLevels > 0 ? upLevels * LEVEL_STEP + 6 : 22;
      const height = collapsed
        ? 44
        : axisOffset + (downLevels > 0 ? downLevels * LEVEL_STEP + 10 : 24);
      const metric: LaneMetric = {
        branch,
        color: colorOfBranch(branch),
        top,
        height,
        axisY: top + axisOffset,
        collapsed,
        count: branchEvents.length,
        turningCount: branchEvents.filter((ev) => isTurning(ev)).length,
      };
      top += height;
      return metric;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleBranches, sorted, shown, placement, collapsedLanes, turningOverrides, storedTurningIds]);
  const laneByBranch = useMemo(() => new Map(lanes.map((l) => [l.branch, l])), [lanes]);
  const lanesBottom = lanes.length > 0 ? lanes[lanes.length - 1].top + lanes[lanes.length - 1].height : TICK_H;

  const cardTopOf = (ev: TimelineLinearEvent): number => {
    const lane = laneByBranch.get(branchOf(ev));
    const p = placement.get(ev.id);
    if (!lane || !p) return TICK_H;
    return p.side === 'up'
      ? lane.axisY - AXIS_GAP - CARD_H - p.level * LEVEL_STEP
      : lane.axisY + AXIS_GAP + p.level * LEVEL_STEP;
  };
  const leftOf = (ev: TimelineLinearEvent) =>
    placement.get(ev.id)?.left ?? Math.max(LANE_LABEL_W + 10, centerOf(ev) - cardW / 2);

  // ---- 故事留白：相邻有事件章节间隔 >=3 章 ----
  const gaps = useMemo(() => {
    const chaptersWith = Array.from(
      new Set(sorted.map((e) => primaryChapterOf(e)).filter((c): c is number => c !== null)),
    ).sort((a, b) => a - b);
    const out: Array<{ from: number; to: number }> = [];
    for (let i = 0; i + 1 < chaptersWith.length; i += 1) {
      if (chaptersWith[i + 1] - chaptersWith[i] >= GAP_MIN_CHAPTERS) {
        out.push({ from: chaptersWith[i] + 1, to: chaptersWith[i + 1] - 1 });
      }
    }
    if (chaptersWith.length > 0 && chaptersWith[0] >= GAP_MIN_CHAPTERS + 1) {
      out.unshift({ from: 1, to: chaptersWith[0] - 1 });
    }
    return out;
  }, [sorted]);

  const ticks = useMemo(() => {
    const out: Array<{ value: number; label: string }> = [];
    if (unit === 'era') {
      eraOrder.forEach((name, i) => out.push({ value: i + 0.5, label: name }));
      return out;
    }
    const step = span > 60 ? 10 : span > 30 ? 5 : span > 16 ? 2 : 1;
    for (let v = Math.ceil(domain.min); v <= domain.max; v += step) {
      out.push({
        value: v,
        label:
          unit === 'chapter'
            ? v > maxChapter
              ? '未定章'
              : `第${v}章`
            : unit === 'node'
              ? `节点${v}`
              : `第${v}年`,
      });
    }
    return out;
  }, [unit, eraOrder, span, domain, maxChapter]);

  // ---- 伏笔条：埋设→回收连线，标题贴在埋设点旁，重叠时分行 ----
  const foreshadowX = (chapter: number | null, fallback: number) => {
    if (chapter === null) return fallback;
    if (unit === 'chapter') return xOfValue(chapter);
    const near = sorted.find((e) => primaryChapterOf(e) === chapter);
    return near ? centerOf(near) : fallback;
  };
  const foreshadowRows = useMemo(() => {
    const items = foreshadows.map((f) => ({
      f,
      plantX: foreshadowX(f.plantChapter, LANE_LABEL_W + 60),
      resolveX: f.resolveChapter !== null ? foreshadowX(f.resolveChapter, LANE_LABEL_W + 60) : null,
    }));
    const rowRight: number[] = [];
    return items.map((it) => {
      const labelW = it.f.title.length * 12 + 110;
      let row = rowRight.findIndex((r) => r <= it.plantX - 6);
      if (row === -1) {
        row = rowRight.length;
        rowRight.push(-Infinity);
      }
      rowRight[row] = it.plantX + labelW;
      return { ...it, row };
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [foreshadows, unit, zoom, domain.min, pxPerUnit, sorted]);
  const foreshadowStripH = foreshadows.length > 0
    ? 12 + (Math.max(0, ...foreshadowRows.map((r) => r.row)) + 1) * 20
    : 0;
  const foreshadowTop = lanesBottom;
  const height = lanesBottom + foreshadowStripH + 10;
  const width = Math.max(
    LANE_LABEL_W + 76 + Math.max(1, span - 1) * pxPerUnit + 180,
    ...shown.map((ev) => leftOf(ev) + cardW + 44),
    ...foreshadowRows.map((r) => Math.max(r.plantX + r.f.title.length * 12 + 130, (r.resolveX ?? 0) + 60)),
    LANE_LABEL_W + 620,
  );

  const selected = sorted.find((ev) => ev.id === selectedId);
  const yearFallbackCount =
    unit === 'year' ? sorted.filter((e) => storyYearOf(e) === null).length : 0;

  // 同分支链线：按章节序把轴点串起来（箭头=先后，不是因果）
  const chains = useMemo(
    () =>
      visibleBranches.map((branch) => ({
        branch,
        color: colorOfBranch(branch),
        events: shown.filter((ev) => branchOf(ev) === branch),
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [visibleBranches, shown, allBranches],
  );

  const fitWidth = () => {
    userZoomRef.current = false;
    const z = fitZoomValue();
    if (z !== null) setZoom(z);
    if (scrollRef.current) {
      scrollRef.current.scrollLeft = 0;
      scrollRef.current.scrollTop = 0;
    }
  };
  const resetView = () => {
    userZoomRef.current = true;
    setZoom(1);
    if (scrollRef.current) {
      scrollRef.current.scrollLeft = 0;
      scrollRef.current.scrollTop = 0;
    }
  };
  const zoomBy = (factor: number) => {
    userZoomRef.current = true;
    setZoom((z) => Math.max(0.25, Math.min(3, z * factor)));
  };

  /** 落点 x → 章节号（各单位都换算回章节，添加/拖拽落章用） */
  const chapterAtX = (x: number): number => {
    const v = valueAtX(x);
    if (unit === 'chapter') return Math.max(1, Math.min(maxChapter, Math.round(v)));
    let best: TimelineLinearEvent | null = null;
    let bestDist = Infinity;
    for (const ev of sorted) {
      const d = Math.abs(valueOf(ev, unit) - v);
      if (d < bestDist) {
        bestDist = d;
        best = ev;
      }
    }
    return Math.max(1, (best ? primaryChapterOf(best) : null) ?? 1);
  };

  const handleAxisClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!onAddAt) return;
    if (Date.now() - suppressClickRef.current < 250) return;
    if ((e.target as HTMLElement).closest('[data-timeline-card]')) return;
    const rect = (e.currentTarget as HTMLDivElement).getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    if (x < LANE_LABEL_W || y < TICK_H || y >= lanesBottom) return;
    const lane = lanes.find((l) => y >= l.top && y < l.top + l.height) ?? lanes[lanes.length - 1];
    if (!lane) return;
    const side: 'up' | 'down' = y < lane.axisY ? 'up' : 'down';
    onAddAt({ chapterNo: chapterAtX(x), branch: lane.branch, side });
  };

  /** 拖空白平移画布（卡片拖拽是另一条路，互不抢） */
  const startPan = (e: React.PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('[data-timeline-card],button,input')) return;
    const el = scrollRef.current;
    if (!el) return;
    panRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      scrollLeft: el.scrollLeft,
      scrollTop: el.scrollTop,
      moved: false,
    };
    const onMove = (me: PointerEvent) => {
      const pan = panRef.current;
      if (!pan) return;
      const dx = me.clientX - pan.startX;
      const dy = me.clientY - pan.startY;
      if (Math.abs(dx) + Math.abs(dy) > 5) pan.moved = true;
      if (pan.moved) {
        el.scrollLeft = pan.scrollLeft - dx;
        el.scrollTop = pan.scrollTop - dy;
      }
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      if (panRef.current?.moved) suppressClickRef.current = Date.now();
      panRef.current = null;
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  /** 拖拽落点 → 新排位：同章内取邻居中点，跨章则落到目标章段内对应位置 */
  const moveTargetFor = (ev: TimelineLinearEvent, dropX: number): TimelineMoveTarget => {
    const targetChapter = chapterAtX(dropX);
    const peers = sorted.filter(
      (p) => p.id !== ev.id && primaryChapterOf(p) === targetChapter,
    );
    if (peers.length === 0) {
      return { chapterNo: targetChapter, sortOrder: targetChapter * 1000 + 10 };
    }
    const before = peers.filter((p) => leftOf(p) + cardW / 2 <= dropX);
    const after = peers.filter((p) => leftOf(p) + cardW / 2 > dropX);
    if (before.length === 0) {
      return { chapterNo: targetChapter, sortOrder: after[0].sortOrder - 5 };
    }
    if (after.length === 0) {
      return { chapterNo: targetChapter, sortOrder: before[before.length - 1].sortOrder + 5 };
    }
    const lo = before[before.length - 1].sortOrder;
    const hi = after[0].sortOrder;
    return { chapterNo: targetChapter, sortOrder: lo + (hi - lo) / 2 };
  };

  const startDrag = (ev: TimelineLinearEvent) => (e: React.PointerEvent) => {
    if (!onMoveEvent) return;
    dragRef.current = { id: ev.id, startX: e.clientX, moved: false };
    // 连接线几何（与渲染处一致）：拖动中直写 path d 跟随卡片
    const lane = laneByBranch.get(branchOf(ev));
    const p = placement.get(ev.id);
    const cx = centerOf(ev);
    const cardCx0 = leftOf(ev) + cardW / 2;
    const edgeY = p && lane
      ? p.side === 'up'
        ? cardTopOf(ev) + CARD_H
        : cardTopOf(ev)
      : lane?.axisY ?? 0;
    const axisY = lane?.axisY ?? 0;
    const midY = (axisY + edgeY) / 2;
    const paint = (dx: number) => {
      const card = cardElsRef.current.get(ev.id);
      if (card) card.style.transform = `translateX(${dx}px)`;
      const path = connectorElsRef.current.get(ev.id);
      if (path && p) {
        path.setAttribute('d', `M ${cx} ${axisY} C ${cx} ${midY}, ${cardCx0 + dx} ${midY}, ${cardCx0 + dx} ${edgeY}`);
      }
    };
    const onMove = (me: PointerEvent) => {
      if (!dragRef.current) return;
      const dx = me.clientX - dragRef.current.startX;
      if (Math.abs(dx) > 6) {
        if (!dragRef.current.moved) setDragState({ id: ev.id });
        dragRef.current.moved = true;
        if (dragRafRef.current === null) {
          dragRafRef.current = requestAnimationFrame(() => {
            dragRafRef.current = null;
            paint(dx);
          });
        }
      }
    };
    const onUp = (me: PointerEvent) => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      if (dragRafRef.current !== null) {
        cancelAnimationFrame(dragRafRef.current);
        dragRafRef.current = null;
      }
      const wasMoved = dragRef.current?.moved;
      dragRef.current = null;
      // 先清直写 transform 再提交落点，避免新位置叠加旧位移
      paint(0);
      setDragState(null);
      if (wasMoved) {
        suppressClickRef.current = Date.now();
        const centerX = leftOf(ev) + cardW / 2 + (me.clientX - e.clientX);
        void onMoveEvent(ev, moveTargetFor(ev, centerX));
      }
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  /** 详情里前移/后移一位（拖拽的键盘/精确替代） */
  const nudge = (ev: TimelineLinearEvent, dir: -1 | 1) => {
    if (!onMoveEvent) return;
    const idx = sorted.findIndex((p) => p.id === ev.id);
    const swap = sorted[idx + dir];
    if (!swap) return;
    const targetChapter = primaryChapterOf(swap) ?? primaryChapterOf(ev);
    const peers = sorted.filter((p) => p.id !== ev.id && primaryChapterOf(p) === targetChapter);
    const pos = peers.findIndex((p) => p.id === swap.id);
    const insertAt = dir > 0 ? pos + 1 : pos;
    const lo = insertAt > 0 ? peers[insertAt - 1].sortOrder : (peers[0]?.sortOrder ?? (targetChapter ?? 1) * 1000) - 10;
    const hi = insertAt < peers.length ? peers[insertAt].sortOrder : lo + 10;
    void onMoveEvent(ev, {
      chapterNo: targetChapter,
      sortOrder: insertAt >= peers.length ? lo + 5 : lo + (hi - lo) / 2,
    });
  };

  const toggleLane = (branch: string) =>
    setCollapsedLanes((prev) => {
      const next = new Set(prev);
      if (next.has(branch)) next.delete(branch);
      else next.add(branch);
      return next;
    });

  if (sorted.length === 0 && allBranches.length <= 1) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无时间线事件" />;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, flex: '1 1 auto', minHeight: 0 }}>
      {/* 工具行（一行收敛）：单位 + 缩放 + 分支筛选/新建 + 留白 + 图例 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        <Space size={2} data-testid="timeline-unit-switch">
          {TIMELINE_UNITS.map((u) => (
            <Button
              key={u.key}
              size="small"
              type="text"
              data-testid={`timeline-unit-${u.key}`}
              style={{
                padding: '0 6px',
                fontSize: 12.5,
                color: unit === u.key ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
                fontWeight: unit === u.key ? 600 : 400,
                boxShadow: unit === u.key ? 'inset 0 -2px 0 var(--ds-accent)' : 'none',
                borderRadius: 0,
              }}
              onClick={() => {
                userZoomRef.current = false;
                setUnit(u.key);
              }}
            >
              {u.label}
            </Button>
          ))}
        </Space>
        <Space size={2}>
          <Button size="small" type="text" style={{ padding: '0 4px', color: 'var(--ds-text-secondary)' }} data-testid="timeline-zoom-out" onClick={() => zoomBy(1 / 1.4)} aria-label="缩小">
            −
          </Button>
          <Text type="secondary" style={{ fontSize: 11, minWidth: 34, textAlign: 'center', color: 'var(--ds-text-tertiary)' }}>
            {Math.round(zoom * 100)}%
          </Text>
          <Button size="small" type="text" style={{ padding: '0 4px', color: 'var(--ds-text-secondary)' }} data-testid="timeline-zoom-in" onClick={() => zoomBy(1.4)} aria-label="放大">
            +
          </Button>
          <Button size="small" type="text" style={{ padding: '0 4px', fontSize: 12, color: 'var(--ds-text-secondary)' }} data-testid="timeline-fit" onClick={fitWidth}>
            看全貌
          </Button>
          <Button size="small" type="text" style={{ padding: '0 4px', fontSize: 12, color: 'var(--ds-text-secondary)' }} data-testid="timeline-reset-view" onClick={resetView}>
            回原点
          </Button>
        </Space>
        <span style={{ width: 1, height: 18, background: 'var(--ds-border)' }} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }} data-testid="timeline-branch-list">
          {['ALL', ...allBranches].map((branch) => {
            const active = branchFilter === branch;
            const count = branch === 'ALL'
              ? sorted.length
              : sorted.filter((e) => branchOf(e) === branch).length;
            const color = branch === 'ALL' ? 'var(--ds-accent)' : colorOfBranch(branch);
            return (
              <span key={branch} style={{ display: 'inline-flex', alignItems: 'center', gap: 1 }}>
                <button
                  type="button"
                  data-testid={`timeline-branch-${branch}`}
                  onClick={() => setBranchFilter(branch)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
                    padding: '0 5px',
                    fontSize: 12,
                    fontWeight: active ? 600 : 400,
                    cursor: 'pointer',
                    lineHeight: '22px',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    boxShadow: active ? 'inset 0 -2px 0 var(--ds-accent)' : 'none',
                  }}
                >
                  {branch !== 'ALL' && (
                    <span style={{ width: 6, height: 6, borderRadius: '50%', background: color, flexShrink: 0 }} />
                  )}
                  {branch === 'ALL' ? `全部 (${count})` : `${branch} (${count})`}
                </button>
                {onDeleteBranch && branch !== 'ALL' && branch !== '主线' && count === 0 && (
                  <Popconfirm title={`删除空分支「${branch}」？`} onConfirm={() => void onDeleteBranch(branch)}>
                    <Button type="text" size="small" danger style={{ padding: 0, height: 18 }} aria-label={`删除分支${branch}`}>
                      ×
                    </Button>
                  </Popconfirm>
                )}
              </span>
            );
          })}
          {onCreateBranch && (
            <Space size={3}>
              <Input
                size="small"
                value={newBranch}
                onChange={(e) => setNewBranch(e.target.value)}
                placeholder="新分支名"
                style={{ width: 76 }}
                data-testid="timeline-new-branch-input"
                onPressEnter={() => {
                  const name = newBranch.trim();
                  if (name) {
                    void onCreateBranch(name);
                    setNewBranch('');
                  }
                }}
              />
              <Button
                size="small"
                type="text"
                style={{ padding: '0 4px', fontSize: 12, color: 'var(--ds-text-secondary)' }}
                data-testid="timeline-new-branch"
                onClick={() => {
                  const name = newBranch.trim();
                  if (name) {
                    void onCreateBranch(name);
                    setNewBranch('');
                  }
                }}
              >
                新建分支
              </Button>
            </Space>
          )}
        </div>
        {gaps.length > 0 && (
          <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }} data-testid="timeline-gaps">
            {gaps.map((g) => (
              <span key={`${g.from}-${g.to}`} style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                第{g.from}–{g.to}章无事件
              </span>
            ))}
          </span>
        )}
        <Text type="secondary" style={{ fontSize: 11, marginLeft: 'auto', color: 'var(--ds-text-tertiary)' }}>
          <span style={{ color: GOLD }}>◆</span> 关键转折 · 点轴加事件 · 拖动平移 · Ctrl+滚轮缩放
          {yearFallbackCount > 0 ? ` · ${yearFallbackCount} 条没填年份，年刻度下暂按章节定位` : ''}
        </Text>
      </div>

      <div
        ref={scrollRef}
        data-testid="timeline-linear-scroll"
        style={{
          flex: '1 1 auto',
          minHeight: 300,
          overflow: 'auto',
          border: '1px solid var(--ds-separator)',
          borderRadius: 8,
          background: 'var(--ds-surface)',
        }}
      >
        <div
          data-testid="timeline-axis-canvas"
          onClick={handleAxisClick}
          onPointerDown={startPan}
          style={{ position: 'relative', width, height, cursor: 'grab' }}
          title={onAddAt ? '点轴任意位置添加事件，拖空白平移' : '拖空白平移'}
        >
          {/* 刻度行：常驻顶部，横滚时跟着轴走 */}
          <div
            style={{
              position: 'sticky',
              top: 0,
              zIndex: 6,
              height: TICK_H,
              width,
              background: 'var(--ds-surface)',
              borderBottom: '1px solid var(--ds-separator)',
            }}
          >
            <div
              style={{
                position: 'sticky',
                left: 0,
                width: LANE_LABEL_W,
                height: TICK_H,
                background: 'var(--ds-surface)',
                borderRight: '1px solid var(--ds-separator)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                fontSize: 11,
                color: 'var(--ds-text-tertiary)',
                zIndex: 1,
              }}
            >
              {unit === 'chapter' ? '章节轴' : unit === 'node' ? '剧情节点轴' : unit === 'year' ? '故事年份轴' : '纪元轴'}
            </div>
            {ticks.map((t) => (
              <div
                key={`tick-${t.label}-${t.value}`}
                data-testid="timeline-tick"
                style={{
                  position: 'absolute',
                  left: xOfValue(t.value),
                  top: 0,
                  height: TICK_H,
                  transform: 'translateX(-50%)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'flex-end',
                  pointerEvents: 'none',
                }}
              >
                <span style={{ fontSize: 11, fontWeight: 500, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap' }}>
                  {t.label}
                </span>
                <span style={{ width: 1, height: 5, background: 'var(--ds-separator)' }} />
              </div>
            ))}
          </div>

          {/* 泳道行：只承载常驻左侧的分支名列与底色，卡片/链线在上方绝对定位 */}
          {lanes.map((lane) => (
            <div
              key={lane.branch}
              data-testid={`timeline-lane-${lane.branch}`}
              style={{
                height: lane.height,
                width,
                background: 'transparent',
                borderBottom: '1px solid var(--ds-separator)',
              }}
            >
              <div
                style={{
                  position: 'sticky',
                  left: 0,
                  width: LANE_LABEL_W,
                  height: lane.height,
                  background: 'var(--ds-surface)',
                  borderRight: '1px solid var(--ds-separator)',
                  zIndex: 5,
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 2,
                  padding: '4px 6px',
                  boxSizing: 'border-box',
                }}
              >
                <button
                  type="button"
                  data-testid={`timeline-lane-toggle-${lane.branch}`}
                  onClick={() => toggleLane(lane.branch)}
                  title={lane.collapsed ? `展开「${lane.branch}」` : `折叠「${lane.branch}」`}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: 'var(--ds-text-primary)',
                    padding: '1px 4px',
                    fontSize: 12,
                    fontWeight: 600,
                    cursor: 'pointer',
                    lineHeight: '18px',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    maxWidth: LANE_LABEL_W - 8,
                  }}
                >
                  <span style={{ width: 6, height: 6, borderRadius: '50%', background: lane.color, flexShrink: 0 }} />
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{lane.branch}</span>
                  <span style={{ fontSize: 9, color: 'var(--ds-text-tertiary)' }}>{lane.collapsed ? '▸' : '▾'}</span>
                </button>
                <Text type="secondary" style={{ fontSize: 10, whiteSpace: 'nowrap', color: 'var(--ds-text-tertiary)' }}>
                  {lane.count} 事件{lane.turningCount > 0 ? ` · ◆${lane.turningCount}` : ''}
                  {lane.collapsed && lane.count > 0 ? ' · 已折叠' : ''}
                </Text>
              </div>
            </div>
          ))}

          {/* 伏笔行名列 */}
          {foreshadows.length > 0 && (
            <div style={{ height: foreshadowStripH, width }}>
              <div
                style={{
                  position: 'sticky',
                  left: 0,
                  width: LANE_LABEL_W,
                  height: foreshadowStripH,
                  background: 'var(--ds-surface)',
                  borderRight: '1px solid var(--ds-separator)',
                  zIndex: 5,
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 2,
                }}
              >
                <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>伏笔</span>
                <Text type="secondary" style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }}>
                  未收 {foreshadows.filter((f) => !f.resolved).length}/{foreshadows.length}
                </Text>
              </div>
            </div>
          )}

          <svg
            width={width}
            height={height}
            style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}
            aria-hidden
          >
            <defs>
              {chains.map((c, i) => (
                <marker
                  key={c.branch}
                  id={`tl-arrow-${i}`}
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="4"
                  markerHeight="4"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 0 L 10 5 L 0 10 z" fill={c.color} />
                </marker>
              ))}
            </defs>
            {/* 故事留白带 */}
            {gaps.map((g) => {
              const x1 = unit === 'chapter' ? xOfValue(g.from - 0.45) : xOfValue(valueOf(
                sorted.find((e) => (primaryChapterOf(e) ?? 0) >= g.to + 1) ?? sorted[sorted.length - 1], unit,
              )) - 34;
              const x2 = unit === 'chapter' ? xOfValue(g.to + 0.55) : x1 + 48;
              return (
                <g key={`gap-${g.from}-${g.to}`} data-testid={`timeline-gap-${g.from}-${g.to}`}>
                  <rect
                    x={Math.max(LANE_LABEL_W, x1)}
                    y={TICK_H}
                    width={Math.max(20, x2 - x1)}
                    height={lanesBottom - TICK_H}
                    fill="var(--ds-warning)"
                    opacity={0.04}
                  />
                  <text
                    x={(Math.max(LANE_LABEL_W, x1) + x2) / 2}
                    y={TICK_H + 15}
                    textAnchor="middle"
                    fontSize={10}
                    fill="var(--ds-text-tertiary)"
                  >
                    留白
                  </text>
                </g>
              );
            })}
            {/* 刻度竖线 */}
            {ticks.map((t) => (
              <line
                key={`grid-${t.label}-${t.value}`}
                x1={xOfValue(t.value)}
                y1={TICK_H}
                x2={xOfValue(t.value)}
                y2={lanesBottom}
                stroke="var(--ds-separator)"
                strokeWidth={1}
                strokeDasharray="1 6"
                opacity={0.55}
              />
            ))}
            {/* 各泳道轴线 */}
            {lanes.map((lane) => (
              <line
                key={`axis-${lane.branch}`}
                x1={LANE_LABEL_W}
                y1={lane.axisY}
                x2={width - 14}
                y2={lane.axisY}
                stroke={lane.color}
                strokeWidth={1}
                opacity={0.22}
              />
            ))}
            {/* 同分支链线：轴点串联成链，箭头表先后 */}
            {chains.map((chain, ci) => {
              const lane = laneByBranch.get(chain.branch);
              if (!lane || chain.events.length < 2) return null;
              const pts = chain.events.map((ev) => centerOf(ev));
              return (
                <g key={`chain-${chain.branch}`}>
                  {pts.slice(0, -1).map((x1, i) => (
                    <line
                      key={`${chain.events[i].id}-${chain.events[i + 1].id}`}
                      data-testid="timeline-order-arrow"
                      x1={x1}
                      y1={lane.axisY}
                      x2={pts[i + 1] - 5}
                      y2={lane.axisY}
                      stroke={chain.color}
                      strokeWidth={1.2}
                      opacity={0.55}
                      strokeLinecap="round"
                      markerEnd={`url(#tl-arrow-${ci})`}
                    />
                  ))}
                </g>
              );
            })}
            {/* 卡片连接线 + 轴点/金色菱形 */}
            {shown.map((ev) => {
              const lane = laneByBranch.get(branchOf(ev));
              if (!lane) return null;
              const cx = centerOf(ev);
              const turning = isTurning(ev);
              const p = placement.get(ev.id);
              const cardCx = leftOf(ev) + cardW / 2;
              const edgeY = p
                ? p.side === 'up'
                  ? cardTopOf(ev) + CARD_H
                  : cardTopOf(ev)
                : lane.axisY;
              const midY = (lane.axisY + edgeY) / 2;
              return (
                <g key={`axis-${ev.id}`}>
                  {p && (
                    <path
                      ref={(el) => { if (el) connectorElsRef.current.set(ev.id, el); else connectorElsRef.current.delete(ev.id); }}
                      d={`M ${cx} ${lane.axisY} C ${cx} ${midY}, ${cardCx} ${midY}, ${cardCx} ${edgeY}`}
                      fill="none"
                      stroke={turning ? GOLD : lane.color}
                      strokeWidth={1}
                      strokeDasharray="2 3"
                      opacity={0.4}
                    />
                  )}
                  {turning && <circle cx={cx} cy={lane.axisY} r={8} fill={GOLD_FILL} opacity={0.12} />}
                  {ev.id === selectedId && (
                    <circle cx={cx} cy={lane.axisY} r={8} fill="none" stroke="var(--ds-accent)" strokeWidth={1.2} />
                  )}
                  {turning ? (
                    <rect
                      data-testid={`timeline-axis-dot-${ev.id}`}
                      data-turning-diamond="true"
                      x={cx - 4.5}
                      y={lane.axisY - 4.5}
                      width={9}
                      height={9}
                      transform={`rotate(45 ${cx} ${lane.axisY})`}
                      fill={GOLD_FILL}
                      stroke={GOLD}
                      strokeWidth={1}
                    />
                  ) : (
                    <circle
                      data-testid={`timeline-axis-dot-${ev.id}`}
                      cx={cx}
                      cy={lane.axisY}
                      r={3.5}
                      fill={lane.color}
                      stroke="var(--ds-surface)"
                      strokeWidth={1.5}
                    />
                  )}
                </g>
              );
            })}
            {/* 伏笔埋收条：埋设◆→回收● 连线，点标记跳章 */}
            {foreshadows.length > 0 && (
              <g data-testid="timeline-foreshadow-strip">
                {foreshadowRows.map(({ f, plantX, resolveX, row }) => {
                  const y = foreshadowTop + 15 + row * 20;
                  const target = f.plantChapter ?? f.resolveChapter;
                  return (
                    <g
                      key={f.id}
                      data-testid={`timeline-foreshadow-${f.id}`}
                      style={{ pointerEvents: 'all', cursor: onJumpToChapter && target ? 'pointer' : 'default' }}
                      onClick={(e) => {
                        e.stopPropagation();
                        if (target && onJumpToChapter) onJumpToChapter(target);
                      }}
                    >
                      <title>{`${f.title}：埋于${f.plantChapter ? `第${f.plantChapter}章` : '未定章'}${f.resolved ? `，收于${f.resolveChapter ? `第${f.resolveChapter}章` : '已收'}` : '，未收'}（点跳章）`}</title>
                      {resolveX !== null && (
                        <line
                          x1={plantX}
                          y1={y}
                          x2={resolveX}
                          y2={y}
                          stroke={f.resolved ? 'var(--ds-success)' : GOLD}
                          strokeWidth={1.2}
                          opacity={0.7}
                          strokeDasharray={f.resolved ? undefined : '4 3'}
                          strokeLinecap="round"
                        />
                      )}
                      <rect
                        data-testid={`timeline-foreshadow-marker-${f.id}`}
                        x={plantX - 3.5}
                        y={y - 3.5}
                        width={7}
                        height={7}
                        transform={`rotate(45 ${plantX} ${y})`}
                        fill={GOLD_FILL}
                        stroke={GOLD}
                        strokeWidth={1}
                      />
                      {resolveX !== null && (
                        <circle cx={resolveX} cy={y} r={3.5} fill="var(--ds-success)" stroke="var(--ds-surface)" strokeWidth={1.2} />
                      )}
                      <text x={plantX + 9} y={y + 3.5} fontSize={11} fill="var(--ds-text-secondary)">
                        {f.title}
                        {f.resolved
                          ? ` · 收于${f.resolveChapter ? `第${f.resolveChapter}章` : '已收'}`
                          : ' · 未收'}
                      </text>
                    </g>
                  );
                })}
              </g>
            )}
          </svg>

          {/* 事件卡片 */}
          {shown.map((ev) => {
            const lane = laneByBranch.get(branchOf(ev));
            const p = placement.get(ev.id);
            if (!lane || !p) return null;
            const isSel = ev.id === selectedId;
            const turning = isTurning(ev);
            const assets = parseLinkedAssets(ev);
            const ch = primaryChapterOf(ev);
            const meta = [...assets.characters, ...assets.locations.map((l) => `@${l}`)].join('、');
            return (
              <button
                key={ev.id}
                ref={(el) => { if (el) cardElsRef.current.set(ev.id, el); else cardElsRef.current.delete(ev.id); }}
                type="button"
                data-timeline-card="true"
                data-testid={`timeline-node-${ev.id}`}
                data-side={p.side}
                data-turning={turning ? 'true' : undefined}
                data-chapter={ch ?? undefined}
                onClick={() => {
                  if (Date.now() - suppressClickRef.current < 250) return;
                  setSelectedId(isSel ? null : ev.id);
                }}
                onPointerDown={startDrag(ev)}
                title={onMoveEvent ? '拖动可微调顺序，点开看详情' : '点开看详情'}
                style={{
                  position: 'absolute',
                  left: p.left,
                  // 帧率：屏外事件卡跳过绘制，平移滚动不为全轴卡片买单
                  contentVisibility: 'auto',
                  containIntrinsicSize: `${cardW}px ${CARD_H}px`,
                  willChange: dragState?.id === ev.id ? 'transform' : undefined,
                  top: cardTopOf(ev),
                  width: cardW,
                  height: CARD_H,
                  textAlign: 'left',
                  padding: '5px 8px',
                  borderRadius: 6,
                  border: `1px solid ${isSel ? 'var(--ds-accent)' : 'var(--ds-separator)'}`,
                  boxShadow: isSel ? '0 0 0 2px var(--ds-accent-soft)' : '0 1px 2px rgba(0,0,0,0.04)',
                  background: 'var(--ds-surface)',
                  cursor: onMoveEvent ? 'grab' : 'pointer',
                  overflow: 'hidden',
                  zIndex: dragState?.id === ev.id ? 4 : isSel ? 3 : 2,
                  touchAction: 'none',
                  boxSizing: 'border-box',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 5, whiteSpace: 'nowrap', overflow: 'hidden' }}>
                  <span
                    style={{
                      fontSize: 10,
                      fontWeight: 500,
                      color: 'var(--ds-text-tertiary)',
                      lineHeight: '15px',
                      flexShrink: 0,
                    }}
                  >
                    {ch ? <>第{ch}<span>章</span></> : '未定章'}
                  </span>
                  {!turning && ev.timeLabel && ev.timeLabel !== `第${ch}章` && (
                    <span style={{ fontSize: 10, color: 'var(--ds-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {ev.timeLabel}
                    </span>
                  )}
                  {turning && (
                    <span style={{ fontSize: 10, fontWeight: 500, color: GOLD, marginLeft: 'auto', flexShrink: 0 }}>
                      ◆ 关键转折
                    </span>
                  )}
                </div>
                <div
                  style={{
                    fontSize: 12.5,
                    fontWeight: 550,
                    color: 'var(--ds-text-primary)',
                    whiteSpace: 'nowrap',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    lineHeight: 1.45,
                  }}
                >
                  {ev.title}
                </div>
                <div style={{ fontSize: 10, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {meta || branchOf(ev)}
                </div>
              </button>
            );
          })}

          {/* 密集折叠 +N */}
          {Array.from(clusters.entries())
            .filter(([, arr]) => arr.length >= foldThreshold)
            .map(([key, arr]) => {
              const anchor = arr[Math.min(foldKeep - 1, arr.length - 1)];
              const p = placement.get(anchor.id);
              if (!p) return null;
              const expanded = expandedClusters.has(key);
              const hiddenCount = arr.length - foldKeep;
              return (
                <button
                  key={key}
                  type="button"
                  data-timeline-card="true"
                  data-testid={`timeline-fold-${key}`}
                  onClick={() =>
                    setExpandedClusters((prev) => {
                      const next = new Set(prev);
                      if (expanded) next.delete(key);
                      else next.add(key);
                      return next;
                    })
                  }
                  title={expanded ? '收起同章密集事件' : `展开同章另外 ${hiddenCount} 条事件`}
                  style={{
                    position: 'absolute',
                    left: p.left + cardW - 24,
                    top: p.side === 'up' ? cardTopOf(anchor) - 11 : cardTopOf(anchor) + CARD_H - 11,
                    zIndex: 4,
                    border: '1px solid var(--ds-separator)',
                    background: 'var(--ds-surface)',
                    color: 'var(--ds-text-secondary)',
                    borderRadius: 999,
                    padding: '0 7px',
                    fontSize: 11,
                    fontWeight: 500,
                    cursor: 'pointer',
                    lineHeight: '18px',
                    boxShadow: '0 1px 2px rgba(0,0,0,0.06)',
                  }}
                >
                  {expanded ? '收起' : `+${hiddenCount}`}
                </button>
              );
            })}
        </div>
      </div>

      {/* 伏笔埋收清单：埋于/收于哪章，未收标出，点跳章 */}
      {foreshadows.length > 0 && (
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }} data-testid="timeline-foreshadows">
          <Text type="secondary" style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
            伏笔埋收（{foreshadows.length}，未收 {foreshadows.filter((f) => !f.resolved).length}）
          </Text>
          {foreshadows.map((f) => (
            <button
              key={f.id}
              type="button"
              data-testid={`timeline-foreshadow-chip-${f.id}`}
              onClick={() => {
                const target = f.plantChapter ?? f.resolveChapter;
                if (target && onJumpToChapter) onJumpToChapter(target);
              }}
              style={{
                border: 'none',
                background: 'transparent',
                color: f.resolved ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
                padding: '1px 2px',
                fontSize: 11.5,
                cursor: onJumpToChapter ? 'pointer' : 'default',
                lineHeight: '19px',
                textDecoration: 'underline',
                textDecorationColor: 'var(--ds-separator)',
                textUnderlineOffset: 3,
              }}
              title="点伏笔跳到埋设章节"
            >
              {f.title} · 埋于{f.plantChapter ? `第${f.plantChapter}章` : '未定章'}
              {f.resolved
                ? ` · 收于${f.resolveChapter ? `第${f.resolveChapter}章` : '已收'}`
                : ' · 未收'}
            </button>
          ))}
        </div>
      )}

      {selected && (
        <div
          data-testid="timeline-node-detail"
          style={{
            padding: '9px 12px',
            borderRadius: 8,
            border: '1px solid var(--ds-separator)',
            background: 'var(--ds-surface)',
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <Space size={6} wrap>
              <Tag style={{ margin: 0, fontSize: 11 }}>{branchOf(selected)}</Tag>
              {primaryChapterOf(selected) && (
                <Tag style={{ margin: 0, fontSize: 11 }}>第{primaryChapterOf(selected)}章</Tag>
              )}
              {selected.timeLabel && <Tag style={{ margin: 0, fontSize: 11 }}>{selected.timeLabel}</Tag>}
              {isTurning(selected) && <Tag style={{ margin: 0, fontSize: 11, color: GOLD }}>◆ 关键转折</Tag>}
              <Text strong style={{ fontSize: 13.5 }}>{selected.title}</Text>
            </Space>
            <Space size={4} wrap>
              <Button size="small" data-testid="timeline-toggle-turning" onClick={() => void toggleTurning(selected)}>
                {isTurning(selected) ? '取消关键转折' : '标为关键转折'}
              </Button>
              {onMoveEvent && (
                <>
                  <Button size="small" data-testid="timeline-move-prev" onClick={() => nudge(selected, -1)}>前移</Button>
                  <Button size="small" data-testid="timeline-move-next" onClick={() => nudge(selected, 1)}>后移</Button>
                </>
              )}
              {onEditEvent && (
                <Button size="small" data-testid="timeline-edit-event" onClick={() => onEditEvent(selected)}>编辑</Button>
              )}
              {onDeleteEvent && (
                <Popconfirm title="确定删除该时间线事件？" onConfirm={() => onDeleteEvent(selected)}>
                  <Button size="small" danger data-testid="timeline-delete-event">删除</Button>
                </Popconfirm>
              )}
              {chapterNosOf(selected).map((chNo) => (
                <Button key={chNo} size="small" disabled={!onJumpToChapter} onClick={() => onJumpToChapter?.(chNo)}>
                  跳到第{chNo}章
                </Button>
              ))}
              {onSendToChat && (
                <Button
                  size="small"
                  type="link"
                  onClick={() =>
                    onSendToChat(
                      `[${selected.era}${selected.timeLabel ? ` · ${selected.timeLabel}` : ''}] ${selected.title}：${selected.description || '（无详细描述）'}`,
                    )
                  }
                >
                  发给 AI
                </Button>
              )}
              <Button size="small" type="text" aria-label="关闭详情" onClick={() => setSelectedId(null)}>
                ×
              </Button>
            </Space>
          </div>
          {selected.description ? (
            <Paragraph style={{ margin: 0, fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
              {selected.description}
            </Paragraph>
          ) : (
            <Text type="secondary" style={{ fontSize: 12 }}>暂无描述。</Text>
          )}
          {(() => {
            const assets = parseLinkedAssets(selected);
            const groups: Array<{ label: string; values: string[]; color?: string }> = [
              { label: '角色', values: assets.characters },
              { label: '地点', values: assets.locations },
              { label: '章节', values: assets.chapterNos.map((n) => `第${n}章`) },
              { label: '其他', values: assets.others },
            ];
            const total = groups.reduce((sum, g) => sum + g.values.length, 0);
            return (
              <div data-testid="timeline-linked-assets" style={{ display: 'flex', flexWrap: 'wrap', gap: 4, alignItems: 'center' }}>
                <Text type="secondary" style={{ fontSize: 11.5 }}>
                  关联资产{total > 0 ? `（${total}）` : '：暂无关联角色/地点/章节'}
                </Text>
                {groups
                  .filter((g) => g.values.length > 0)
                  .map((g) => (
                    <span key={g.label} style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                      <Text type="secondary" style={{ fontSize: 11 }}>{g.label}</Text>
                      {g.values.map((v) => (
                        <Tag key={`${g.label}-${v}`} style={{ margin: 0, fontSize: 11 }}>{v}</Tag>
                      ))}
                    </span>
                  ))}
              </div>
            );
          })()}
        </div>
      )}
    </div>
  );
};

export default TimelineLinearView;
